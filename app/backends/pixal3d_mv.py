"""Pixal3D multi-vues — Qualité PBR (nœuds natifs ComfyUI, MIT).

Même pipeline que TRELLIS.2 (structure → forme → haute résolution → texture → remaillage → UV → cuisson),
mais conditionné par jusqu'à 4 vues : face (image préparée), gauche, dos, droite (étape Image).
Les vues absentes sont simplement omises. Chaque vue est détourée (BiRefNet) et recadrée comme la face."""
from __future__ import annotations

from typing import Any

from app.backends.base import BackendCapabilities, BackendInfo, GenerationContext, GenerationOutput, ParamSpec
from app.backends.comfy_workflow import node_by_title
from app.backends.trellis2 import Trellis2Backend

VIEWS = ("left", "back", "right")
VIEW_LABELS = {"left": "gauche", "back": "dos", "right": "droite"}


class Pixal3DMultiViewBackend(Trellis2Backend):
    id = "pixal3d_mv"
    display_name = "Pixal3D multi-vues — Qualité PBR"
    version = "Pixal3D multiview int8 (Comfy-Org) · nœuds natifs ComfyUI"
    model_file = "pixal3d_multiview_int8_convrot.safetensors"
    required_nodes = tuple(n for n in Trellis2Backend.required_nodes if n != "Trellis2Conditioning") + \
        ("Pixal3DMultiViewConditioning",)
    required_files = ("models/diffusion_models/pixal3d_multiview_int8_convrot.safetensors",) + \
        Trellis2Backend.required_files[1:]
    capabilities = BackendCapabilities(pbr_textures=True, outputs_glb=True, supports_seed=True,
                                       multi_view_input=True, minimum_vram_gb=12)
    info = BackendInfo(
        output_type="GLB, conditionné par 1 à 4 vues ; forme seule par défaut, UV + textures PBR avec « Générer les "
                    "textures »",
        speed="~2–5 min selon la résolution",
        quality="Élevée ; arrière et profondeurs fidèles quand les vues sont fournies",
        pbr_label="En option (« Générer les textures (couleur / PBR) ») — cartes PBR cuites, UV dépliées",
        limitations="Vues cohérentes requises : même objet, même échelle, même éclairage, cadrage carré. "
                    "Importez les vues gauche / dos / droite dans l'étape Image.",
        recommended_profile="rendu_blender",
    )
    param_specs = Trellis2Backend.param_specs + (
        ParamSpec("fov", "Champ de vision des vues (°)", "float", 20.0, minimum=1.0, maximum=170.0, step=1.0,
                  advanced=True, help="20 pour des rendus / générateurs multi-vues ; plus grand pour des photos "
                                      "prises de près."),
    )

    def __init__(self) -> None:
        self._view_refs: dict[str, str] = {}

    def _transform(self, workflow: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
        workflow = super()._transform(workflow, params)
        cond_id = next(k for k, n in workflow.items() if n["_meta"]["title"] == "L3D_CONDITIONING")
        inputs = {"clip_vision_model": ["5", 0], "fov": float(params.get("fov", 20.0)), "front": ["4", 0]}
        bg_model = next(k for k, n in workflow.items() if n["_meta"]["title"] == "L3D_BG_MODEL")
        pad = node_by_title(workflow, "L3D_CROP")["inputs"]["pad_factor"]
        for i, (view, ref) in enumerate(self._view_refs.items()):
            base = 100 + i * 3
            lid, rid, cid = str(base), str(base + 1), str(base + 2)
            tag = view.upper()
            workflow[lid] = {"class_type": "LoadImage", "_meta": {"title": f"L3D_VIEW_{tag}"}, "inputs": {"image": ref}}
            workflow[rid] = {"class_type": "RemoveBackground", "_meta": {"title": f"L3D_VIEW_{tag}_BG"},
                             "inputs": {"bg_removal_model": [bg_model, 0], "image": [lid, 0]}}
            workflow[cid] = {"class_type": "ImageCropToMask", "_meta": {"title": f"L3D_VIEW_{tag}_CROP"},
                             "inputs": {"images": [lid, 0], "masks": [rid, 0], "width": 1024, "height": 1024,
                                        "pad_factor": pad, "grow_mask": 0, "background": "#000000"}}
            inputs[view] = [cid, 0]
        workflow[cond_id] = {"class_type": "Pixal3DMultiViewConditioning", "_meta": {"title": "L3D_CONDITIONING"},
                             "inputs": inputs}
        return workflow

    def run_label(self, params: dict[str, Any]) -> str:
        return super().run_label(params).replace("seed", f"mv{1 + len(self._view_refs)}_seed", 1)

    def run(self, ctx: GenerationContext, env: dict[str, Any]) -> GenerationOutput:
        client = env["comfy"]
        self._view_refs = {}
        for view in VIEWS:
            path = ctx.extra_images.get(view)
            if path and path.exists():
                self._view_refs[view] = client.upload_image(path, subfolder=f"local3d/{ctx.project_id[:8]}")
        try:
            out = super().run(ctx, env)
        finally:
            views = sorted(self._view_refs)
            self._view_refs = {}
        out.metadata["views"] = ["front"] + views
        out.metadata["yaw_deg"] = 180.0   # mesuré : Pixal3D pose la vue de face vers +Y (Blender) → demi-tour
        return out
