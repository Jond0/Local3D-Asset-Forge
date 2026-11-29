"""Transport ComfyUI commun : template API versionné, injection par titre, soumission, collecte."""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

from app.backends.base import BaseModelBackend, Diagnostic, GenerationContext
from app.core.errors import ErrorCategory, L3DError
from app.core.logging import LOG
from app.core.paths import atomic_write_json, config_dir
from app.integrations.comfyui.client import ComfyClient, ComfyState, ExecutionResult, combo_choices


def load_template(rel_path: str) -> tuple[dict[str, Any], str]:
    path = config_dir() / rel_path
    if not path.exists():
        raise L3DError(ErrorCategory.WORKFLOW_MISSING, f"Template de workflow introuvable : {rel_path}")
    raw = path.read_bytes()
    return json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest()


def node_by_title(workflow: dict[str, Any], title: str) -> dict[str, Any]:
    nodes = [n for n in workflow.values() if n.get("_meta", {}).get("title") == title]
    if len(nodes) != 1:
        raise L3DError(ErrorCategory.WORKFLOW_MISSING,
                       f"Le workflow doit contenir exactement un nœud titré {title!r} ({len(nodes)} trouvé(s)).")
    return nodes[0]


def remove_node(workflow: dict[str, Any], title: str) -> dict[str, Any]:
    """Retire un nœud (par titre) et les entrées OPTIONNELLES qui le référencent. Copie ; template intact."""
    wf = copy.deepcopy(workflow)
    nid = next((k for k, n in wf.items() if n.get("_meta", {}).get("title") == title), None)
    if nid is None:
        return wf
    del wf[nid]
    for n in wf.values():
        for key in [k for k, v in n.get("inputs", {}).items() if isinstance(v, list) and v and v[0] == nid]:
            del n["inputs"][key]
    return wf


def inject(workflow: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    """values : {"TITRE.input": valeur}. Retourne une copie ; le template n'est jamais modifié."""
    wf = copy.deepcopy(workflow)
    for key, value in values.items():
        title, field = key.split(".", 1)   # le titre ne contient pas de point ; le champ peut (sign_mode.qef)
        node = node_by_title(wf, title)
        if field not in node.get("inputs", {}):
            raise L3DError(ErrorCategory.WORKFLOW_MISSING, f"Entrée {field!r} absente du nœud {title!r}.")
        node["inputs"][field] = value
    return wf


class ComfyWorkflowBackend(BaseModelBackend):
    workflow_template: str = ""
    model_input: tuple[str, str] | None = None   # (classe du loader, entrée « model »)
    model_file: str = ""

    def validate_environment(self, env: dict[str, Any]) -> list[Diagnostic]:
        client: ComfyClient = env["comfy"]
        status = env.get("status") or client.status()
        if status.state not in (ComfyState.AVAILABLE, ComfyState.BUSY):
            return [Diagnostic(False, "ComfyUI", f"état : {status.state}")]
        diags = [Diagnostic(True, "ComfyUI", f"v{status.version} · {status.gpu_name}")]
        try:
            load_template(self.workflow_template)
            diags.append(Diagnostic(True, "Workflow", self.workflow_template))
        except L3DError as exc:
            diags.append(Diagnostic(False, "Workflow", exc.message))
        for cls in self.required_nodes:
            info = client.object_info(cls)
            diags.append(Diagnostic(info is not None, f"Nœud {cls}", "installé" if info else "absent"))
            if info and self.model_input and cls == self.model_input[0]:
                choices = combo_choices(info, self.model_input[1])
                ok = self.model_file in choices
                diags.append(Diagnostic(ok, "Modèle", self.model_file if ok else
                                        f"{self.model_file} absent (trouvés : {', '.join(choices[:5]) or 'aucun'})"))
        if status.vram_total_gb is not None:
            ok = status.vram_total_gb + 0.5 >= self.capabilities.minimum_vram_gb
            diags.append(Diagnostic(ok, "VRAM", f"{status.vram_total_gb} Go (minimum recommandé "
                                                f"{self.capabilities.minimum_vram_gb:g} Go)"))
        return diags

    def ensure_ready(self, env: dict[str, Any]) -> None:
        for d in self.validate_environment(env):
            if not d.ok:
                cat = {"ComfyUI": ErrorCategory.COMFYUI_OFFLINE, "Modèle": ErrorCategory.MODEL_MISSING,
                       "VRAM": ErrorCategory.OUT_OF_VRAM}.get(d.label, ErrorCategory.WORKFLOW_MISSING)
                if d.label == "VRAM":
                    LOG.warning("backend", "low_vram", channel="comfyui", data={"detail": d.detail})
                    continue  # avertir, ne pas bloquer
                raise L3DError(cat, f"Configuration incomplète : {d.label} — {d.detail}", backend=self.id,
                               step="validation")

    def transform_workflow(self, workflow: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
        """Point d'extension : retirer / modifier des nœuds selon les paramètres (ex. étapes optionnelles)."""
        return workflow

    def execute(self, ctx: GenerationContext, env: dict[str, Any], values: dict[str, Any],
                image_title: str = "L3D_INPUT_IMAGE") -> tuple[ExecutionResult, dict[str, Any]]:
        client: ComfyClient = env["comfy"]
        template, sha = load_template(self.workflow_template)
        ctx.on_state("UPLOADING", "Envoi de l'image à ComfyUI")
        image_ref = client.upload_image(ctx.input_image, subfolder=f"local3d/{ctx.project_id[:8]}")
        workflow = inject(template, {f"{image_title}.image": image_ref, **values})
        workflow = self.transform_workflow(workflow, {**self.default_params(), **ctx.params})
        atomic_write_json(ctx.run_dir / "workflow.api.json", workflow)
        ctx.workflow = workflow
        (ctx.run_dir / "workflow_template.sha256").write_text(f"{sha}  {self.workflow_template}\n", encoding="utf-8")
        ctx.on_state("SUBMITTED", "Workflow soumis")
        prompt_id = client.submit(workflow)
        LOG.info("comfyui_client", "workflow_submitted", channel="comfyui", job_id=ctx.job_id,
                 data={"backend": self.id, "prompt_id": prompt_id, "workflow_sha256": sha})
        ctx.on_state("RUNNING", "Génération en cours")
        result = client.wait(prompt_id, timeout_s=ctx.timeout_s, cancel=ctx.cancel, on_event=ctx.on_event)
        atomic_write_json(ctx.run_dir / "comfyui_history.json", result.history)
        LOG.info("comfyui_client", "execution_finished", channel="comfyui", job_id=ctx.job_id,
                 data={"prompt_id": prompt_id, "outputs": [o["filename"] for o in result.outputs]})
        return result, workflow
