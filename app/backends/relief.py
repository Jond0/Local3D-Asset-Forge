"""Relief depuis l'image — MoGe-3 (estimation de profondeur, MIT, natif ComfyUI).

Pour les ornements, bas-reliefs, médaillons, moulures : la précision suit la RÉSOLUTION DE L'IMAGE
(1 sommet par pixel), pas une grille de voxels. Résultat 2,5D : face avant détaillée, flancs, dos plat,
maillage fermé (prêt pour le budget de polygones, l'impression 3D ou le rendu). Géométrie seule."""
from __future__ import annotations

import shutil
from typing import Any

import numpy as np
from PIL import Image

from app.backends.base import (BackendCapabilities, BackendInfo, GenerationContext, GenerationOutput,
                               ParamSpec)
from app.backends.comfy_workflow import ComfyWorkflowBackend
from app.core.errors import ErrorCategory, L3DError
from app.domain.material import AssetMaterialData
from app.integrations.glb.relief import build_relief, read_exr_channel


class ReliefBackend(ComfyWorkflowBackend):
    id = "relief"
    display_name = "Relief depuis l'image — Précision pixel"
    version = "MoGe-3 ViT-L (Comfy-Org) · nœuds natifs ComfyUI"
    workflow_template = "workflows/relief_v1.api.json"
    model_input = ("LoadMoGeModel", "model_name")
    model_file = "moge_3_vitl_fp16.safetensors"
    required_nodes = ("LoadImage", "LoadMoGeModel", "MoGeInference", "MoGeRender", "SaveImageAdvanced")
    required_files = ("models/geometry_estimation/moge_3_vitl_fp16.safetensors",)
    capabilities = BackendCapabilities(outputs_glb=True, supports_seed=False, minimum_vram_gb=4)
    info = BackendInfo(
        output_type="GLB géométrie seule — relief fermé (face avant + flancs + dos plat)",
        speed="~10–30 s",
        quality="Très fine sur reliefs : 1 sommet par pixel de l'image",
        pbr_label="Non (géométrie seule)",
        limitations="2,5D : seule la face visible est reconstruite (pas l'arrière ni les contre-dépouilles). "
                    "Pour un objet en ronde-bosse, utilisez TRELLIS.2 ou le multi-vues.",
        recommended_profile="relief_fin",
    )
    param_specs = (
        ParamSpec("relief_depth", "Profondeur du relief (% de la largeur)", "float", 8.0, minimum=0.5, maximum=60.0,
                  step=0.5, help="Saillie maximale de la face avant au-dessus du fond."),
        ParamSpec("base_thickness", "Épaisseur du fond (% de la largeur)", "float", 1.0, minimum=0.0, maximum=20.0,
                  step=0.5, help="Plaque de fond sous le relief (0 = le relief commence au dos plat)."),
        ParamSpec("smoothing", "Lissage du bruit", "float", 0.6, minimum=0.0, maximum=4.0, step=0.1,
                  help="Atténue le grain de l'estimation de profondeur (en pixels)."),
        ParamSpec("detail_boost", "Renforcement du micro-relief", "float", 0.0, minimum=0.0, maximum=3.0, step=0.1,
                  help="Accentue les petits détails (ciselures, nervures)."),
        ParamSpec("mesh_step", "Densité (1 sommet tous les N pixels)", "choice", 1, choices=(1, 2, 3, 4),
                  help="1 = densité maximale ; le budget de polygones du profil Blender réduit ensuite intelligemment."),
        ParamSpec("width_m", "Largeur de l'objet (m)", "float", 1.0, minimum=0.01, maximum=100.0, step=0.05,
                  advanced=True),
        ParamSpec("resolution_level", "Finesse MoGe (0–9)", "int", 9, minimum=0, maximum=9, advanced=True),
        ParamSpec("refine_steps", "Passes d'affinage MoGe-3", "int", 3, minimum=0, maximum=8, advanced=True,
                  help="Plus de passes = arêtes plus nettes (coût linéaire)."),
    )

    def run_label(self, params: dict[str, Any]) -> str:
        p = {**self.default_params(), **params}
        return f"relief_d{p['relief_depth']:g}_s{int(p['mesh_step'])}"

    def run(self, ctx: GenerationContext, env: dict[str, Any]) -> GenerationOutput:
        self.ensure_ready(env)
        p = {**self.default_params(), **ctx.params}
        result, _ = self.execute(ctx, env, {
            "L3D_MOGE_MODEL.model_name": self.model_file,
            "L3D_MOGE.resolution_level": int(p["resolution_level"]),
            "L3D_MOGE.refine_steps": int(p["refine_steps"]),
        })
        ctx.on_state("COLLECTING_OUTPUTS", "Récupération de la profondeur")
        exrs = [o for o in result.outputs if o["filename"].lower().endswith(".exr")]
        if not exrs:
            raise L3DError(ErrorCategory.OUTPUT_FILE_MISSING, "ComfyUI n'a pas produit de carte de profondeur.",
                           backend=self.id)
        depth_file = env["comfy"].download(exrs[-1], ctx.run_dir / "depth.exr")
        ctx.on_state("POSTPROCESSING", "Construction du relief")
        depth = read_exr_channel(depth_file)
        img = Image.open(ctx.input_image)
        alpha = np.asarray(img.convert("RGBA").getchannel("A")) if "A" in img.getbands() or img.mode == "P" \
            else np.full(img.size[::-1], 255, np.uint8)
        raw = ctx.run_dir / "raw.glb"
        try:
            info = build_relief(depth, alpha, raw, width_m=float(p["width_m"]), relief_ratio=float(p["relief_depth"]) / 100,
                                base_ratio=float(p["base_thickness"]) / 100, smoothing=float(p["smoothing"]),
                                detail_boost=float(p["detail_boost"]), step=int(p["mesh_step"]))
        except ValueError as exc:
            raise L3DError(ErrorCategory.INVALID_GLB, "Relief impossible à construire.", cause=str(exc),
                           suggestion="Vérifiez le détourage (l'objet doit être sur fond transparent).") from exc
        shutil.copy2(raw, ctx.run_dir / "raw_native.glb")
        return GenerationOutput(ctx.run_dir / "raw_native.glb", raw, AssetMaterialData(color_source="constant"),
                                prompt_id=result.prompt_id, metadata={"relief": info, "geometry_only": True})
