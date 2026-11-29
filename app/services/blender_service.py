"""Traitement Blender versionné : blender_job.json → headless → .blend + GLB nettoyé + aperçus + rapport.

Contrat 1.1 (docs/plan_phase2_blender.md) : source (run, RAW et son empreinte), version, opérations prévues,
transformation de présentation, sorties obligatoires / facultatives, délai. Une version n'est « terminée » que si
Blender a fini sans erreur, que le rapport est valide, que chaque sortie obligatoire existe, n'est pas vide et se
relit, et que le RAW est inchangé. Sinon : échouée ou annulée, fichiers partiels laissés dans SA version, versions
antérieures intactes."""
from __future__ import annotations

import hashlib
import json
import shutil
import threading
import tomllib
from pathlib import Path
from typing import Any, Callable

from app.core.config import MachineConfig
from app.core.errors import ErrorCategory, L3DError
from app.core.logging import LOG
from app.core.paths import atomic_write_json, blender_templates_dir, config_dir
from app.domain.material import AssetMaterialData
from app.domain.project import JobState, ProcessingRecord, RunRecord
from app.integrations.blender.runner import run_headless
from app.integrations.glb.analyzer import analyze_glb
from app.renderers.cycles_eevee import CyclesEeveeAdapter
from app.services.fidelity import fixed_comparison
from app.services.project_service import ProjectService, new_job_id

JOB_SCHEMA = "1.1"


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(8 << 20):
            h.update(chunk)
    return h.hexdigest()


def _same_pixels(a: str | None, b: str | None) -> bool | None:
    """Aperçus de contrôle RAW / CLEAN identiques au pixel près (None si l'un manque)."""
    if not a or not b or not Path(a).exists() or not Path(b).exists():
        return None
    from PIL import Image, ImageChops
    with Image.open(a) as ia, Image.open(b) as ib:
        return ia.size == ib.size and ImageChops.difference(ia.convert("RGB"), ib.convert("RGB")).getbbox() is None


def planned_operations(profile: dict[str, Any]) -> list[dict[str, Any]]:
    """Opérations prévues, dans l'ordre (le rapport donne ce qui a réellement été fait, avec ses mesures)."""
    ops: list[dict[str, Any]] = [{"op": "normalize_presentation",
                                  "target_largest_dimension_m": profile.get("target_scale_meters", 1.0),
                                  "ground": True}, {"op": "analyse_before"}]
    if profile.get("conservative_clean"):   # désactivées : notées « ignorées » dans le rapport
        if profile.get("conservative_merge"):
            ops.append({"op": "merge_by_distance", "relative_tolerance": float(profile.get("merge_ratio", 1e-6)),
                        "explicit": True})
        if profile.get("conservative_dissolve"):
            ops.append({"op": "dissolve_degenerate", "explicit": True})
        if profile.get("conservative_delete_loose", True):
            ops.append({"op": "delete_loose", "guarded": "annulée si elle crée un défaut"})
        if profile.get("conservative_reorient"):
            ops.append({"op": "reorient_normals", "explicit": True})
    for key, op in (("remove_small_components", "remove_small_components"), ("repair", "repair"),
                    ("fill_holes", "fill_holes"), ("smooth_iterations", "smooth")):
        if profile.get(key):
            ops.append({"op": op, "value": profile[key]})
    if profile.get("remesh_mode", "none") != "none":
        ops.append({"op": "remesh", "mode": profile["remesh_mode"]})
    if int(profile.get("poly_budget") or 0) > 0:
        ops.append({"op": "poly_budget", "triangles": int(profile["poly_budget"]),
                    "method": profile.get("budget_method")})
    elif profile.get("decimation_enabled"):
        ops.append({"op": "decimation", "triangles": profile.get("decimation_target_triangles")})
    ops.append({"op": "analyse_after"})
    return ops

TEMPLATE_FILES = ("l3d_entry.py", "l3d_process.py", "l3d_materials.py", "l3d_mesh.py", "l3d_repair.py",
                  "l3d_project.py", "l3d_parts.py", "l3d_review.py")


MESH_KEYS = ("conservative_delete_loose", "conservative_merge", "conservative_dissolve", "conservative_reorient",
             "symmetrize", "poly_budget", "budget_method", "use_hd_source", "bake_color", "true_displacement", "project_source", "proj_angle", "proj_offset_x", "proj_offset_y", "proj_scale", "proj_strength",
             "bake_height", "render_subdiv", "upright_relief", "flat_back", "flat_back_depth", "repair", "preserve_attributes", "merge_ratio", "cut_non_manifold", "decimation_enabled",
             "decimation_target_triangles", "remesh_mode", "remesh_resolution",
             "quad_target_faces", "fill_holes", "smooth_iterations", "uv_unwrap", "bake_textures",
             "bake_resolution", "bake_normal")


def apply_budget_method(profile: dict[str, Any]) -> None:
    """Budget de polygones → réglages concrets (le script Blender applique ensuite le budget).
    adaptive : décimation adaptative (QEM) ; voxel_adaptive : voxel fermé puis adaptative ; quad : QuadriFlow."""
    budget = int(profile.get("poly_budget") or 0)
    method = profile.get("budget_method", "adaptive")
    if budget <= 0 or method == "none":
        profile["poly_budget"] = 0
        return
    profile["decimation_enabled"] = False          # le budget remplace l'ancienne décimation
    if method == "adaptive":
        profile["remesh_mode"] = "none"
    elif method == "voxel_adaptive":
        profile["remesh_mode"] = "voxel"
    elif method == "quad":
        profile["remesh_mode"] = "quadriflow"
        profile["quad_target_faces"] = max(500, budget // 2)   # 1 quad ≈ 2 triangles


def load_profiles() -> dict[str, dict[str, Any]]:
    """Profils avec les valeurs [defaults] fusionnées (chaque profil peut les surcharger)."""
    data = tomllib.loads((config_dir() / "profiles.toml").read_text(encoding="utf-8"))
    defaults = data.get("defaults", {})
    return {pid: {**defaults, **p} for pid, p in data["profiles"].items()}


class BlenderService:
    def __init__(self, project: ProjectService, cfg: MachineConfig) -> None:
        self.ps = project
        self.cfg = cfg

    def process(self, run: RunRecord, profile_id: str, *, mode: str = "full", target_scale: float = 1.0,
                ground: bool | None = None, cancel: threading.Event,
                overrides: dict[str, Any] | None = None,
                on_line: Callable[[str], None] = lambda l: None) -> ProcessingRecord:
        if not self.cfg.blender_executable or not Path(self.cfg.blender_executable).exists():
            raise L3DError(ErrorCategory.BLENDER_NOT_FOUND, "Blender n'est pas configuré.")
        raw = self.ps.abs(run.raw_output)
        if not raw or not raw.exists():
            raise L3DError(ErrorCategory.OUTPUT_FILE_MISSING, f"GLB brut introuvable pour {run.run_id}.")
        profiles = load_profiles()
        if profile_id not in profiles:
            raise L3DError(ErrorCategory.CONFIGURATION_ERROR, f"Profil inconnu : {profile_id}")
        profile = {"id": profile_id, **profiles[profile_id], "target_scale_meters": target_scale,
                   "normalize_largest_dimension": True}
        if ground is not None:
            profile["create_ground_plane"] = ground
        if overrides:   # réglages « Maillage avancé » choisis dans l'interface (enregistrés dans blender_job.json)
            profile.update({k: v for k, v in overrides.items() if k in MESH_KEYS})
            profile["overridden"] = sorted(k for k in overrides if k in MESH_KEYS)
        apply_budget_method(profile)

        slug = self.ps.project.asset_slug
        version, vdir = self.ps.allocate_processing_version(run)
        stem = f"{slug}_{run.run_id}_{version}"
        root = self.ps.root
        scripts_dir = root / "blender" / "scripts" / f"{run.run_id}_{version}"
        scripts_dir.mkdir(parents=True, exist_ok=True)
        for name in TEMPLATE_FILES:   # snapshot des scripts réellement exécutés (reproductibilité)
            shutil.copy2(blender_templates_dir() / name, scripts_dir / name)

        report_data = json.loads(self.ps.abs(run.mesh_report).read_text(encoding="utf-8")) if run.mesh_report else {}
        material = AssetMaterialData.model_validate(report_data.get("material_data", {}))
        out = {
            "blend_path": str(root / "blender" / "scenes" / f"{stem}.blend"),
            "glb_path": str(root / "blender" / "exports" / f"{stem}_clean.glb"),
            "report_path": str(vdir / "postprocess_report.json"),
            "preview_path": str(vdir / "previews" / f"{stem}_preview.png"),
            "textures_dir": str(vdir / "textures"),
            "raw_view_glb": str(vdir / "raw_view.glb"),
        }
        if mode == "full":
            out["preview_raw_path"] = str(vdir / "previews" / "controle_raw.png")
            out["preview_clean_path"] = str(vdir / "previews" / "controle_clean.png")
        raw_sha = file_sha256(raw)
        required = {"blend": out["blend_path"], "clean_glb": out["glb_path"], "report": out["report_path"]}
        optional = {k: out[v] for k, v in (("preview", "preview_path"), ("preview_raw", "preview_raw_path"),
                                           ("preview_clean", "preview_clean_path"), ("raw_view_glb", "raw_view_glb"))
                    if v in out}
        job = {
            "schema_version": JOB_SCHEMA, "job_id": new_job_id(), "project_id": self.ps.project.project_id,
            "source": {"run_id": run.run_id, "backend": run.backend_id, "raw_glb": str(raw), "raw_sha256": raw_sha},
            "operations": planned_operations(profile),
            "transforms": {"normalize_largest_dimension_m": target_scale, "ground": True,
                           "yaw_deg": self._generation_meta(run).get("yaw_deg", 0.0),
                           "note": "présentation commune RAW / CLEAN, appliquée une fois à l'import du RAW"},
            "expected_outputs": {"required": required, "optional": optional},
            "timeout_s": self.cfg.blender_timeout_s,
            "asset_slug": slug, "source_backend": run.backend_id, "source_run_id": run.run_id,
            "processing_version": version, "mode": mode,
            "input": {"mesh_path": str(raw), "color_source": material.color_source,
                      "source_image": self._source_image(run), "highpoly_path": self._highpoly(run),
                      "yaw_deg": self._generation_meta(run).get("yaw_deg", 0.0),
                      "keep_parts": bool(self._generation_meta(run).get("keep_parts", False)),
                      "has_uvs": material.has_uvs, "has_pbr_maps": material.color_source == "texture"},
            "output": out, "profile": profile,
            "material": CyclesEeveeAdapter().build_spec(material, slug),
            "preview_resolution": 768,
        }
        if profile.get("bake_textures") or profile.get("remesh_mode", "none") != "none":
            self._free_comfy_vram()   # la cuisson Cycles utilise le GPU : on libère les modèles IA d'abord
        job_file = vdir / "blender_job.json"
        atomic_write_json(job_file, job)
        rec = ProcessingRecord(version=version, job_id=job["job_id"], profile_id=profile_id,
                               job_file=self.ps.rel(job_file), status=JobState.RUNNING)
        run.processings.append(rec)
        self.ps.save()
        LOG.info("blender_service", "processing_started", channel="blender", job_id=rec.job_id,
                 data={"run_id": run.run_id, "version": version, "profile": profile_id,
                       "job_file": self.ps.rel(job_file)})

        def relay(line: str) -> None:
            if line.startswith(("L3D_", "Traceback", "Error", "  File")) or "Error" in line:
                LOG.info("blender_process", "stdout", channel="blender", job_id=rec.job_id, data={"line": line[:500]})
            try:
                on_line(line)
            except Exception:
                pass  # l'affichage ne doit jamais interrompre Blender

        try:
            code, lines = run_headless(self.cfg.blender_executable, scripts_dir / "l3d_entry.py", job_file,
                                       timeout_s=self.cfg.blender_timeout_s, cancel=cancel, on_line=relay)
            (vdir / "blender_stdout.log").write_text("\n".join(lines), encoding="utf-8")
            rp = Path(out["report_path"])
            try:
                report = json.loads(rp.read_text(encoding="utf-8")) if rp.exists() else {}
            except (ValueError, OSError):
                report = {"status": "failed", "error": {"message": "rapport Blender illisible"}}
            if code != 0 or report.get("status") != "completed":
                err = report.get("error", {})
                raise L3DError(ErrorCategory.MATERIAL_PROCESSING_FAILED if "material" in str(err.get("traceback", ""))
                               else ErrorCategory.BLENDER_PROCESS_FAILED,
                               "Le traitement Blender a échoué.", cause=err.get("message", f"code de sortie {code}"),
                               original=err.get("traceback", "\n".join(lines[-40:])),
                               request=f"blender --background --factory-startup --python l3d_entry.py -- --job {job_file.name}",
                               step=(report.get("steps") or [{}])[-1].get("name", ""),
                               log_path=self.ps.rel(vdir / "blender_stdout.log"))
            missing = [Path(p).name for p in required.values() if not Path(p).exists() or Path(p).stat().st_size == 0]
            if missing:
                raise L3DError(ErrorCategory.EXPORT_FAILED, "Sorties obligatoires absentes ou vides : "
                               + ", ".join(missing), log_path=self.ps.rel(vdir / "blender_stdout.log"))
            if file_sha256(raw) != raw_sha:
                raise L3DError(ErrorCategory.BLENDER_PROCESS_FAILED, "Le RAW a été modifié pendant le traitement.",
                               cause=str(raw))
            clean = analyze_glb(Path(out["glb_path"]), profile_id)   # relecture : lève si le GLB est corrompu
            rec.warnings = list(report.get("warnings", []))
            for name, opt in optional.items():
                if not Path(opt).exists() or Path(opt).stat().st_size == 0:
                    rec.warnings.append(f"Sortie facultative non produite : {name} ({Path(opt).name})")
            if Path(out["raw_view_glb"]).exists():
                rec.raw_view_glb = self.ps.rel(Path(out["raw_view_glb"]))
                try:
                    comp = fixed_comparison(Path(out["raw_view_glb"]), Path(out["glb_path"]), vdir / "comparaison")
                    comp.update(before=report.get("before"), after=report.get("after"),
                                operations=report.get("operations"), identity=report.get("identity"),
                                presentation_transform=report.get("presentation_transform"),
                                renders_identical=_same_pixels(out.get("preview_raw_path"),
                                                               out.get("preview_clean_path")),
                                raw_source_sha256_unchanged=True)
                    atomic_write_json(vdir / "comparaison" / "comparaison.json", comp)
                    rec.comparison = self.ps.rel(vdir / "comparaison" / "comparaison.json")
                except Exception as exc:   # comparaison facultative : signalée, ne fait pas échouer la version
                    rec.warnings.append(f"Comparaison RAW / CLEAN non produite : {exc!r}"[:300])
            for attr, key in (("preview_raw", "preview_raw_path"), ("preview_clean", "preview_clean_path")):
                if key in out and Path(out[key]).exists():
                    setattr(rec, attr, self.ps.rel(Path(out[key])))
            atomic_write_json(vdir / "clean_mesh_report.json", clean)
            if material.color_source == "vertex_color" and not clean["has_vertex_colors"]:
                LOG.warning("blender_service", "export_lost_vertex_colors", channel="blender", job_id=rec.job_id)
            rec.status = JobState.COMPLETED
            rec.blend = self.ps.rel(Path(out["blend_path"]))
            rec.clean_glb = self.ps.rel(Path(out["glb_path"]))
            rec.preview = self.ps.rel(Path(out["preview_path"])) if Path(out["preview_path"]).exists() else None
            rec.report = self.ps.rel(rp)
            self.ps.project.blender_version = report.get("blender_version", "")
            self._write_manifest(run, rec, clean)
            self.ps.save()
            LOG.info("blender_service", "processing_completed", channel="blender", job_id=rec.job_id,
                     data={"blend": rec.blend, "glb": rec.clean_glb, "duration_s": report.get("duration_s")})
            return rec
        except L3DError as exc:
            exc.job_id = rec.job_id
            exc.log_path = exc.log_path or "logs/blender.jsonl"
            rec.status = JobState.CANCELLED if exc.category == ErrorCategory.CANCELLED else JobState.FAILED
            rec.error = exc.to_dict()
            self.ps.save()
            LOG.error("blender_service", "processing_failed", channel="blender", job_id=rec.job_id, data=exc.to_dict())
            raise

    def import_manual(self, run: RunRecord, glb: Path, parent: ProcessingRecord | None) -> ProcessingRecord:
        """« Importer un mesh retouché comme nouvelle version » : le GLB fourni est copié tel quel dans une nouvelle
        version (empreinte, provenance manuelle), analysé, comparé au RAW à transformation fixe. Aucun nettoyage,
        aucune simplification, aucune renormalisation : l'échelle et l'orientation sont seulement vérifiées par
        rapport à la version d'origine. Ce n'est pas une synchronisation du document Blender."""
        glb = Path(glb)
        if glb.suffix.lower() != ".glb" or not glb.exists() or glb.stat().st_size == 0:
            raise L3DError(ErrorCategory.INVALID_GLB, "Fichier GLB introuvable ou vide.", cause=str(glb))
        analysis = analyze_glb(glb, "standard")   # lève si illisible : rien n'est créé
        version, vdir = self.ps.allocate_processing_version(run)
        dest = vdir / f"import_{glb.name}"
        shutil.copy2(glb, dest)
        sha = file_sha256(dest)
        rec = ProcessingRecord(version=version, job_id=new_job_id(), profile_id="import_manuel",
                               status=JobState.COMPLETED, source="manual_import",
                               parent_version=parent.version if parent else None, source_file=glb.name,
                               source_sha256=sha, clean_glb=self.ps.rel(dest))
        atomic_write_json(vdir / "clean_mesh_report.json", analysis)
        rec.warnings = self._check_scale(parent, analysis)
        raw_view = self.ps.abs(parent.raw_view_glb) if parent and parent.raw_view_glb else None
        if raw_view and raw_view.exists():
            rec.raw_view_glb = parent.raw_view_glb
            try:
                comp = fixed_comparison(raw_view, dest, vdir / "comparaison")
                atomic_write_json(vdir / "comparaison" / "comparaison.json", comp)
                rec.comparison = self.ps.rel(vdir / "comparaison" / "comparaison.json")
            except Exception as exc:
                rec.warnings.append(f"Comparaison RAW / import non produite : {exc!r}"[:300])
        else:
            rec.warnings.append("Pas de RAW dans le repère de présentation pour comparer (version d'origine "
                                "antérieure à la phase 2) : comparaison non produite.")
        atomic_write_json(vdir / "import_manuel.json", {
            "source_file": str(glb), "copied_to": self.ps.rel(dest), "sha256": sha, "parent_version": rec.parent_version,
            "note": "mesh retouché importé tel quel ; modificateurs non appliqués, organisation et réglages du .blend "
                    "ne font pas partie de ce contrat", "warnings": rec.warnings})
        rec.report = self.ps.rel(vdir / "import_manuel.json")
        run.processings.append(rec)
        self.ps.save()
        LOG.info("blender_service", "manual_import", data={"run_id": run.run_id, "version": version, "sha256": sha,
                                                          "parent": rec.parent_version})
        return rec

    def _check_scale(self, parent: ProcessingRecord | None, analysis: dict[str, Any]) -> list[str]:
        """Échelle et orientation comparées à la version d'origine (aucune correction appliquée)."""
        ref_path = self.ps.abs(parent.clean_glb) if parent and parent.clean_glb else None
        if not ref_path or not ref_path.exists():
            return ["Échelle et orientation non vérifiées : pas de version d'origine lisible."]
        ref = analyze_glb(ref_path, "standard")
        a = [float(v) for v in (analysis.get("bounds") or {}).values()]
        b = [float(v) for v in (ref.get("bounds") or {}).values()]
        if len(a) != 3 or len(b) != 3 or not max(b):
            return []
        warnings = []
        ratio = max(a) / max(b) if max(b) else 1.0
        if abs(ratio - 1) > 0.02:
            warnings.append(f"Échelle différente de {parent.version} : plus grande dimension × {ratio:.3f} "
                            "(aucune renormalisation appliquée).")
        if sorted(range(3), key=lambda i: a[i]) != sorted(range(3), key=lambda i: b[i]):
            warnings.append(f"Orientation probablement différente de {parent.version} : l'ordre des dimensions "
                            f"a changé ({[round(x, 3) for x in b]} → {[round(x, 3) for x in a]}).")
        return warnings

    def _source_image(self, run: RunRecord) -> str | None:
        """Image exacte envoyée au générateur (copiée dans le dossier du run)."""
        rd = self.ps.abs(run.run_dir)
        hits = sorted(rd.glob("input.*")) if rd else []
        return str(hits[0]) if hits else None

    def _generation_meta(self, run: RunRecord) -> dict:
        gen = self.ps.abs(run.run_dir) / "generation.json" if run.run_dir else None
        try:
            return json.loads(gen.read_text(encoding="utf-8")).get("metadata", {}) if gen and gen.exists() else {}
        except (json.JSONDecodeError, OSError):
            return {}

    def _highpoly(self, run: RunRecord) -> str | None:
        p = self.ps.abs(getattr(run, "highpoly_output", None))
        return str(p) if p and p.exists() else None

    def _free_comfy_vram(self) -> None:
        try:
            from app.integrations.comfyui.client import ComfyClient
            client = ComfyClient(self.cfg.comfyui_url, timeout=5)
            client.free_memory()
            client.close()
            LOG.info("blender_service", "comfyui_vram_freed_before_bake", channel="blender")
        except Exception:  # ComfyUI arrêté : rien à libérer
            pass

    def _write_manifest(self, run: RunRecord, rec: ProcessingRecord, clean: dict[str, Any]) -> None:
        p = self.ps.project
        atomic_write_json(self.ps.root / "metadata" / "asset_manifest.json", {
            "asset_slug": p.asset_slug, "project_name": p.project_name, "run_id": run.run_id,
            "backend_id": run.backend_id, "processing_version": rec.version, "profile": rec.profile_id,
            "blend": rec.blend, "clean_glb": rec.clean_glb, "preview": rec.preview,
            "raw_glb": run.raw_output, "native_output": run.native_output,
            "triangles": clean["triangle_count"], "dimensions_m": clean["bounds"],
            "color_source": clean["color_source"], "pbr": clean["pbr_status"],
        })
