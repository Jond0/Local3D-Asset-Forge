"""Orchestration d'une génération : run alloué → backend → GLB pivot → analyse → project.json."""
from __future__ import annotations

import shutil
import threading
import time
import traceback
from pathlib import Path
from typing import Any, Callable

from app.backends.base import BaseModelBackend, GenerationContext
from app.core.config import MachineConfig
from app.core.formatting import fmt_duration
from app.core.errors import ErrorCategory, L3DError
from app.core.logging import LOG
from app.core.paths import atomic_write_json
from app.core.version import APP_VERSION
from app.domain.project import JobState, RunRecord
from app.integrations.comfyui.client import ComfyClient
from app.integrations.glb.analyzer import analyze_glb
from app.services.fidelity import silhouette_fidelity
from app.services.optimize import prune_surfaces
from app.services.progress import ProgressTracker
from app.services.project_service import ProjectService


class GenerationService:
    def __init__(self, project: ProjectService, cfg: MachineConfig) -> None:
        self.ps = project
        self.cfg = cfg
        self.tracker: ProgressTracker | None = None

    def input_image(self) -> Path:
        p = self.ps.project
        rel = p.prepared_image if p.input_choice in ("prepared",) and p.prepared_image else p.source_image
        path = self.ps.abs(rel)
        if not path or not path.exists():
            raise L3DError(ErrorCategory.INPUT_IMAGE_ERROR, "Aucune image source dans le projet.",
                           suggestion="Importez une image à l'étape « Image ».")
        return path

    def generate(self, backend: BaseModelBackend, params: dict[str, Any], run_name: str,
                 cancel: threading.Event, on_state: Callable[[RunRecord, str, str], None],
                 on_event: Callable[[dict[str, Any]], None] = lambda e: None) -> RunRecord:
        """`self.tracker` (ProgressTracker) est disponible pendant l'exécution pour afficher l'avancement."""
        image = self.input_image()
        run = self.ps.allocate_run(backend.id, run_name, params, label=backend.run_label(params))
        run_dir = self.ps.abs(run.run_dir)
        assert run_dir is not None
        t0 = time.perf_counter()

        def set_state(state: str, message: str) -> None:
            run.status = JobState(state)
            self.ps.save()
            LOG.info("generation", f"state_{state.lower()}", channel="comfyui", job_id=run.job_id,
                     data={"run_id": run.run_id, "message": message})
            try:
                on_state(run, state, message)
            except Exception as exc:  # un problème d'affichage ne doit jamais faire échouer le job
                LOG.warning("generation", "state_callback_failed", job_id=run.job_id, data={"error": repr(exc)})

        client = ComfyClient(self.cfg.comfyui_url)
        try:
            set_state("PREPARING_INPUT", "Préparation de l'entrée")
            local_input = run_dir / f"input{image.suffix}"
            shutil.copy2(image, local_input)
            run.input_image = self.ps.rel(image)
            def track(event: dict[str, Any]) -> None:
                if self.tracker is None and ctx.workflow is not None:
                    self.tracker = ProgressTracker(ctx.workflow, backend.id)
                if self.tracker is not None:
                    self.tracker.on_event(event)
                on_event(event)

            extra: dict[str, Path] = {}
            for view, rel in self.ps.project.extra_views.items():   # vues supplémentaires, copiées dans le run
                src = self.ps.abs(rel)
                if src and src.exists():
                    extra[view] = run_dir / f"input_{view}{src.suffix}"
                    shutil.copy2(src, extra[view])
            ctx = GenerationContext(input_image=local_input, run_dir=run_dir, params=params, extra_images=extra,
                                    project_id=self.ps.project.project_id, job_id=run.job_id,
                                    timeout_s=None,   # aucune limite de durée (surveillance de ComfyUI à la place)
                                    cancel=cancel, on_state=set_state,
                                    on_event=track)
            out = backend.run(ctx, {"comfy": client, "project": self.ps})
            run.native_output = self.ps.rel(out.native_output)
            run.raw_output = self.ps.rel(out.raw_glb)
            if out.extra_files.get("highpoly"):
                run.highpoly_output = self.ps.rel(out.extra_files["highpoly"])
            run.comfyui_prompt_id = out.prompt_id
            if out.input_used is not None:   # le générateur a lu une autre image que l'entrée fournie
                run.input_image = self.ps.rel(out.input_used)
            set_state("POSTPROCESSING", "Analyse du GLB")
            report = analyze_glb(out.raw_glb, self.ps.project.settings.postprocess_profile)
            report["material_data"] = out.material.model_dump()
            set_state("POSTPROCESSING", "Silhouette comparée à l'image")
            try:
                report["fidelity"] = silhouette_fidelity(out.raw_glb, out.input_used or local_input,
                                                         save_dir=run_dir / "silhouette")
                if report["fidelity"]["score"] < 60:
                    report["warnings"].append(
                        f"Silhouette éloignée de l'image (IoU {report['fidelity']['iou']:.2f}, optimisée sur 24 "
                        "orientations) : le contour diffère de la photo. "
                        "Essayez plusieurs essais, le multi-vues, ou « Relief depuis l'image » pour un objet en relief.")
            except Exception as exc:  # le score est indicatif : il ne doit jamais faire échouer un run
                LOG.warning("generation", "fidelity_failed", job_id=run.job_id, data={"error": repr(exc)})
            report["warnings"].extend(out.warnings)
            atomic_write_json(run_dir / "mesh_report.json", report)
            run.mesh_report = self.ps.rel(run_dir / "mesh_report.json")
            run.duration_s = round(time.perf_counter() - t0, 2)
            atomic_write_json(run_dir / "generation.json", {
                "run_id": run.run_id, "job_id": run.job_id, "backend_id": backend.id,
                "backend_version": backend.version, "app_version": APP_VERSION, "params": params,
                "effective_params": {**backend.default_params(), **params}, "input_image": run.input_image,
                "prompt_id": out.prompt_id, "duration_s": run.duration_s, "outputs": {
                    "native": run.native_output, "raw_glb": run.raw_output}, "metadata": out.metadata,
            })
            atomic_write_json(self.ps.root / "metadata" / "quality_report.json",
                              {"run_id": run.run_id, **report["quality"], "warnings": report["warnings"]})
            if self.tracker is not None:
                timings = self.tracker.finish()
                atomic_write_json(run_dir / "timings.json", {"total_s": run.duration_s, "nodes_s": timings,
                                                             "events": self.tracker.events})
            set_state("COMPLETED", f"Terminé en {fmt_duration(run.duration_s)}")
            if (out.metadata or {}).get("surface"):
                prune_surfaces(self.cfg)   # surfaces IA (bouton « Optimiser ») : seules les plus récentes restent
            if self.cfg.free_vram_after_generation:
                client.free_memory()
            return run
        except L3DError as exc:
            exc.job_id, exc.backend = run.job_id, backend.id
            exc.step = exc.step or run.status.value
            exc.log_path = "logs/comfyui.jsonl"
            run.error = exc.to_dict()
            if exc.category == ErrorCategory.OUT_OF_VRAM:
                client.free_memory()   # VRAM fragmentée après un OOM : la vider avant un nouvel essai (mesuré ×3 plus lent sinon)
            final = "CANCELLED" if exc.category == ErrorCategory.CANCELLED else "FAILED"
            LOG.error("generation", "generation_failed", channel="comfyui", job_id=run.job_id, data=exc.to_dict())
            set_state(final, exc.message)
            raise
        except Exception as exc:
            err = L3DError(ErrorCategory.UNKNOWN_ERROR, "Erreur inattendue pendant la génération.",
                           original=repr(exc), job_id=run.job_id, backend=backend.id, step=run.status.value,
                           log_path="logs/errors.jsonl")
            run.error = err.to_dict()
            # trace complète au journal (diagnostic du PermissionError intermittent) ; comportement inchangé
            LOG.error("generation", "generation_crashed", channel="comfyui", job_id=run.job_id,
                      data={**err.to_dict(), "trace": traceback.format_exc()[-4000:]})
            set_state("FAILED", err.message)
            raise err from exc
        finally:
            client.close()
