"""Création, ouverture, sauvegarde des projets ; allocation des identifiants (jamais réutilisés)."""
from __future__ import annotations

import json
import re
import shutil
import threading
import uuid
from datetime import datetime
from pathlib import Path

from pydantic import ValidationError

from app.core.errors import ErrorCategory, L3DError
from app.core.logging import LOG
from app.core.paths import atomic_write_json, slugify, to_relative, unique_path
from app.domain.project import Project, RunRecord, now_iso

PROJECT_FILE = "project.json"
PROJECT_DIRS = [
    "source/original", "source/prepared", "source/references",
    "generated", "processed",
    "blender/scenes", "blender/exports", "blender/scripts",
    "exports/glb", "exports/obj", "exports/fbx", "exports/textures",
    "logs", "metadata",
]


def find_project_root(path: Path) -> Path:
    """Dossier contenant project.json : le dossier choisi, ou un sous-dossier (≤ 2 niveaux).

    Un projet copié via Google Drive / un zip arrive souvent emballé (« test1-2026…-001\\test1\\project.json »).
    """
    path = Path(path).resolve()
    if path.is_file():
        path = path.parent
    if (path / PROJECT_FILE).exists():
        return path
    found = sorted({p.parent for p in [*path.glob(f"*/{PROJECT_FILE}"), *path.glob(f"*/*/{PROJECT_FILE}")]})
    if len(found) == 1:
        return found[0]
    if found:
        raise L3DError(ErrorCategory.CONFIGURATION_ERROR, f"Plusieurs projets dans {path}.",
                       cause="\n".join(str(p) for p in found[:10]),
                       suggestion="Choisissez directement le dossier de l'un de ces projets.")
    raise L3DError(ErrorCategory.CONFIGURATION_ERROR, f"Aucun {PROJECT_FILE} dans {path}.",
                   cause="Ni dans ce dossier, ni dans ses sous-dossiers.",
                   suggestion="Choisissez le dossier d'un projet Local3D existant. Si le projet vient d'un "
                              "zip (Google Drive…), extrayez-le d'abord ; s'il a été découpé en plusieurs zips "
                              "(-001, -002…), extrayez-les tous dans le même dossier.")


_job_lock = threading.Lock()
_job_counter = 0


def new_job_id() -> str:
    """job_AAAAMMJJ_HHMMSS_NNN — horodatage + compteur de processus."""
    global _job_counter
    with _job_lock:
        _job_counter += 1
        return f"job_{datetime.now():%Y%m%d_%H%M%S}_{_job_counter:03d}"


class ProjectService:
    """Un projet ouvert. Les écritures de project.json sont atomiques et protégées par un verrou."""

    def __init__(self, root: Path, project: Project) -> None:
        self.root = Path(root).resolve()
        self.project = project
        self._lock = threading.RLock()

    # ---- cycle de vie -------------------------------------------------------------
    @classmethod
    def create(cls, parent_dir: Path, name: str) -> "ProjectService":
        name = name.strip()
        if not name:
            raise L3DError(ErrorCategory.CONFIGURATION_ERROR, "Le nom du projet est vide.")
        slug = slugify(name, fallback="projet")
        root = unique_path(Path(parent_dir) / slug)
        try:
            for d in PROJECT_DIRS:
                (root / d).mkdir(parents=True, exist_ok=True)
        except PermissionError as exc:
            raise L3DError(ErrorCategory.PERMISSION_DENIED, f"Impossible de créer le dossier projet {root}.",
                           original=str(exc)) from exc
        project = Project(project_id=str(uuid.uuid4()), project_name=name, asset_slug=slug)
        svc = cls(root, project)
        svc.save()
        LOG.bind(root / "logs", project.project_id)
        LOG.info("project_service", "project_created", data={"name": name, "slug": slug})
        return svc

    @classmethod
    def open(cls, root: Path) -> "ProjectService":
        root = find_project_root(Path(root))
        pfile = root / PROJECT_FILE
        try:
            data = json.loads(pfile.read_text(encoding="utf-8"))
            project = Project.model_validate(migrate(data))
        except (json.JSONDecodeError, ValidationError) as exc:
            raise L3DError(ErrorCategory.CONFIGURATION_ERROR, f"{PROJECT_FILE} est invalide.",
                           cause="Le fichier a peut-être été modifié à la main.", original=str(exc),
                           suggestion="Corrigez le JSON ou restaurez une sauvegarde.") from exc
        for d in PROJECT_DIRS:
            (root / d).mkdir(parents=True, exist_ok=True)
        svc = cls(root, project)
        LOG.bind(root / "logs", project.project_id)
        LOG.info("project_service", "project_opened", data={"name": project.project_name})
        svc._recover_interrupted()
        return svc

    def save(self) -> None:
        with self._lock:
            self.project.updated_at = now_iso()
            atomic_write_json(self.root / PROJECT_FILE, self.project.model_dump(mode="json"))
            atomic_write_json(self.root / "metadata" / "runs.json",
                              [r.model_dump(mode="json") for r in self.project.runs])

    def _recover_interrupted(self) -> None:
        """Un job non terminé au redémarrage est marqué FAILED (interrompu) ; ses fichiers restent."""
        changed = False
        for run in self.project.runs:
            if not run.status.terminal:
                run.status = run.status.FAILED
                run.error = {"category": "UNKNOWN_ERROR", "message": "Génération interrompue (application fermée)."}
                changed = True
            for proc in run.processings:
                if not proc.status.terminal:
                    proc.status = proc.status.FAILED
                    proc.error = {"category": "UNKNOWN_ERROR", "message": "Traitement interrompu (application fermée)."}
                    changed = True
        if changed:
            self.save()

    # ---- chemins ------------------------------------------------------------------
    def rel(self, path: Path) -> str:
        return to_relative(path, self.root)

    def abs(self, rel: str | None) -> Path | None:
        return (self.root / rel).resolve() if rel else None

    # ---- allocation ---------------------------------------------------------------
    def allocate_run(self, backend_id: str, run_name: str, params: dict, label: str = "") -> RunRecord:
        """Alloue run_NNN (maximum existant + 1, dossiers compris) et crée son dossier."""
        with self._lock:
            used = {int(m.group(1)) for r in self.project.runs if (m := re.match(r"run_(\d+)$", r.run_id))}
            gen = self.root / "generated"
            for d in gen.glob("*/run_*"):
                if m := re.match(r"run_(\d+)$", d.name):
                    used.add(int(m.group(1)))
            for d in (gen / "_trash").glob("*run_*") if (gen / "_trash").exists() else []:
                if m := re.search(r"run_(\d+)", d.name):
                    used.add(int(m.group(1)))
            n = max(used, default=0) + 1
            run_id = f"run_{n:03d}"
            run_dir = gen / backend_id / run_id
            run_dir.mkdir(parents=True, exist_ok=False)
            run = RunRecord(run_id=run_id, run_name=run_name or (f"{run_id}_{label}" if label else run_id),
                            backend_id=backend_id,
                            job_id=new_job_id(), params=params, run_dir=self.rel(run_dir))
            self.project.runs.append(run)
            self.project.selected_run_id = run_id
            self.project.selected_backend = backend_id
            self.save()
            return run

    def allocate_processing_version(self, run: RunRecord) -> tuple[str, Path]:
        with self._lock:
            base = self.root / "processed" / run.run_id
            existing = {p.version for p in run.processings}
            if base.exists():
                existing |= {d.name for d in base.iterdir() if d.is_dir()}
            n = max((int(v[1:]) for v in existing if re.fullmatch(r"v\d+", v)), default=0) + 1
            version = f"v{n:03d}"
            vdir = base / version
            vdir.mkdir(parents=True, exist_ok=False)
            return version, vdir

    # ---- runs ---------------------------------------------------------------------
    def soft_delete_run(self, run: RunRecord) -> None:
        """Déplace le dossier du run dans generated/_trash (récupérable) et le masque."""
        with self._lock:
            src = self.abs(run.run_dir)
            if src and src.exists():
                trash = self.root / "generated" / "_trash"
                trash.mkdir(parents=True, exist_ok=True)
                shutil.move(str(src), str(unique_path(trash / f"{run.backend_id}_{run.run_id}")))
            run.deleted = True
            if self.project.selected_run_id == run.run_id:
                visible = self.project.visible_runs()
                self.project.selected_run_id = visible[-1].run_id if visible else None
            self.save()
            LOG.info("project_service", "run_deleted", data={"run_id": run.run_id})


def migrate(data: dict) -> dict:
    """Migrations de schéma explicites. 1.0 = schéma courant."""
    version = data.get("schema_version", "1.0")
    if version != "1.0":
        raise L3DError(ErrorCategory.CONFIGURATION_ERROR,
                       f"Version de schéma {version!r} non prise en charge par cette version de l'application.")
    return data
