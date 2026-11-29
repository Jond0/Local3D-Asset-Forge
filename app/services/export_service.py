"""Exports vers exports/<format>/ dans le format choisi (copies, jamais d'écrasement).

Source : le GLB brut d'une génération ou le GLB nettoyé d'une version Blender. Le GLB est copié tel quel ;
les autres formats sont convertis par Blender en arrière-plan (textures copiées / embarquées)."""
from __future__ import annotations

import json
import shutil
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

from app.core.errors import ErrorCategory, L3DError
from app.core.logging import LOG
from app.core.paths import blender_templates_dir, subprocess_env, unique_path
from app.domain.project import RunRecord
from app.services.project_service import ProjectService


@dataclass(frozen=True)
class ExportFormat:
    ext: str
    label: str
    note: str


FORMATS = (
    ExportFormat(".glb", "GLB — glTF binaire", "Un seul fichier, textures PBR incluses. Recommandé (Blender, Godot, Unreal, web)."),
    ExportFormat(".gltf", "glTF — fichiers séparés", ".gltf + .bin + textures, éditables à la main."),
    ExportFormat(".fbx", "FBX", "Textures embarquées. Unreal, Unity, Cinema 4D, 3ds Max, Maya."),
    ExportFormat(".obj", "OBJ + MTL", "Universel ; textures copiées à côté ; couleurs de sommets conservées."),
    ExportFormat(".usdz", "USDZ", "Apple / AR Quick Look, Omniverse."),
    ExportFormat(".stl", "STL", "Impression 3D : géométrie seule, sans couleur."),
    ExportFormat(".ply", "PLY", "Géométrie + couleurs de sommets (MeshLab, CloudCompare)."),
)


def sources(run: RunRecord) -> list[tuple[str, str, str]]:
    """[(clé, libellé, chemin relatif du GLB source)] disponibles pour ce run."""
    out = []
    if run.raw_output:
        out.append(("raw", f"RAW — génération brute, non nettoyée ({run.run_id})", run.raw_output))
    for p in reversed(run.processings):   # seules les versions Blender validées sont exportables
        if p.clean_glb and p.status == "COMPLETED" and p.validated and not p.rejected:
            out.append((f"blender:{p.version}", f"Version Blender {p.version} — {p.profile_id} ✓", p.clean_glb))
    return out


def export(ps: ProjectService, run: RunRecord, source_key: str, ext: str, blender_exe: str | None,
           cancel: threading.Event | None = None, geometry_only: bool = False) -> Path:
    """geometry_only : maillage seul (sans matériaux, textures ni couleurs). Caméras et lumières : jamais exportées."""
    src_map = {k: rel for k, _, rel in sources(run)}
    if source_key not in src_map:
        raise L3DError(ErrorCategory.EXPORT_FAILED, "Source d'export introuvable pour ce run.")
    src = ps.abs(src_map[source_key])
    if not src or not src.exists():
        raise L3DError(ErrorCategory.EXPORT_FAILED, f"Fichier source absent : {src_map[source_key]}")
    tag = "raw" if source_key == "raw" else source_key.split(":", 1)[1]
    name = f"{ps.project.asset_slug}_{run.run_id}_{tag}" + ("_geo" if geometry_only else "")
    fmt_dir = ps.root / "exports" / ext.lstrip(".")
    if ext in (".gltf", ".obj"):          # plusieurs fichiers : un sous-dossier par export
        target = unique_path(fmt_dir / name) / f"{name}{ext}"
    else:
        target = unique_path(fmt_dir / f"{name}{ext}")
    target.parent.mkdir(parents=True, exist_ok=True)
    if ext == ".glb" and not geometry_only:
        shutil.copy2(src, target)
    else:
        if not blender_exe or not Path(blender_exe).exists():
            raise L3DError(ErrorCategory.BLENDER_NOT_FOUND, f"Blender est nécessaire pour convertir en {ext}.")
        cmd = [blender_exe, "--background", "--factory-startup", "--python",
               str(blender_templates_dir() / "l3d_export.py"), "--", "--in", str(src), "--out", str(target)]
        if geometry_only:
            cmd.append("--geometry-only")
        try:
            cp = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
                                env=subprocess_env(), creationflags=subprocess.CREATE_NO_WINDOW)
        except subprocess.TimeoutExpired as exc:
            raise L3DError(ErrorCategory.EXPORT_FAILED, "La conversion dépasse 10 minutes.", original=str(exc)) from exc
        line = next((l for l in cp.stdout.splitlines() if l.startswith("L3D_EXPORT ")), None)
        result = json.loads(line[len("L3D_EXPORT "):]) if line else {"status": "failed", "error": cp.stdout[-1500:]}
        if result.get("status") != "ok" or not target.exists():
            raise L3DError(ErrorCategory.EXPORT_FAILED, f"La conversion en {ext} a échoué.",
                           cause=result.get("error", ""), original=result.get("traceback", cp.stderr[-2000:]),
                           request=" ".join(cmd))
    LOG.info("export_service", "exported", data={"source": src_map[source_key], "target": ps.rel(target), "format": ext,
                                                  "geometry_only": geometry_only})
    return target
