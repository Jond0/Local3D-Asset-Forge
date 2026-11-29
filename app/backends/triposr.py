"""TripoSR — Rapide (ComfyUI-Flowty-TripoSR). Sortie native : OBJ + couleurs de sommets, sans UV ni PBR."""
from __future__ import annotations

from typing import Any

from app.backends.base import (BackendCapabilities, BackendInfo, GenerationContext, GenerationOutput,
                               ParamSpec)
from app.backends.comfy_workflow import ComfyWorkflowBackend
from app.core.errors import ErrorCategory, L3DError
from app.domain.material import AssetMaterialData
from app.integrations.glb.converter import obj_vertex_colors_to_glb


class TriposrBackend(ComfyWorkflowBackend):
    id = "triposr"
    display_name = "TripoSR — Rapide"
    version = "flowty-a0c94ac / stabilityai TripoSR"
    workflow_template = "workflows/triposr_v1.api.json"
    model_input = ("TripoSRModelLoader", "model")
    model_file = "triposr_model_tf5.ckpt"
    required_nodes = ("LoadImage", "InvertMask", "TripoSRModelLoader", "TripoSRSampler", "TripoSRViewer")
    required_files = ("ComfyUI/models/checkpoints/triposr_model_tf5.ckpt",)
    capabilities = BackendCapabilities(vertex_colors=True, outputs_obj=True, supports_seed=False,
                                       minimum_vram_gb=6)
    info = BackendInfo(
        output_type="OBJ → GLB (couleurs de sommets)",
        speed="~5–15 s",
        quality="Prototype : volume, kitbash, décor",
        pbr_label="Non — couleurs de sommets, pas d'UV ni de cartes",
        limitations="Pas de texture UV ; face arrière inventée ; objets fins fragiles ; "
                    "repère de la caméra source (objet incliné si photo en plongée).",
        recommended_profile="vj_leger",
    )
    param_specs = (
        ParamSpec("geometry_resolution", "Résolution géométrie", "choice", 256, choices=(128, 192, 256, 320, 384, 512),
                  help="Résolution du marching cubes. Plus haut = plus de détails, plus de triangles et de VRAM."),
        ParamSpec("threshold", "Seuil de densité", "float", 25.0, minimum=1.0, maximum=60.0, step=0.5,
                  help="Seuil de la surface. Plus bas = objet plus épais ; plus haut = plus fin, risque de trous."),
        ParamSpec("chunk_size", "Taille de lot (chunk)", "int", 8192, minimum=1024, maximum=10000, step=1024,
                  help="Réduire en cas de manque de VRAM.", advanced=True),
        ParamSpec("seed", "Seed", "int", 0, enabled=False,
                  help="Non applicable : TripoSR est déterministe (même image = même résultat)."),
    )

    def run_label(self, params: dict[str, Any]) -> str:
        p = {**self.default_params(), **params}
        return f"res{int(p['geometry_resolution'])}_thr{float(p['threshold']):g}"

    def run(self, ctx: GenerationContext, env: dict[str, Any]) -> GenerationOutput:
        self.ensure_ready(env)
        p = {**self.default_params(), **ctx.params}
        result, _ = self.execute(ctx, env, {
            "L3D_MODEL.model": self.model_file,
            "L3D_MODEL.chunk_size": int(p["chunk_size"]),
            "L3D_SAMPLER.geometry_resolution": int(p["geometry_resolution"]),
            "L3D_SAMPLER.threshold": float(p["threshold"]),
        })
        ctx.on_state("COLLECTING_OUTPUTS", "Récupération de l'OBJ")
        objs = [o for o in result.outputs if o["filename"].lower().endswith(".obj")]
        if not objs:
            raise L3DError(ErrorCategory.OUTPUT_FILE_MISSING, "ComfyUI n'a produit aucun fichier OBJ.",
                           cause="Le nœud TripoSRViewer n'a rien enregistré.", backend=self.id)
        native = env["comfy"].download(objs[0], ctx.run_dir / "raw_native.obj")
        ctx.on_state("POSTPROCESSING", "Conversion OBJ → GLB")
        raw_glb = ctx.run_dir / "raw.glb"
        conv = obj_vertex_colors_to_glb(native, raw_glb)
        material = AssetMaterialData(color_source="vertex_color" if conv["vertex_colors"] else "constant",
                                     vertex_color_attribute="Color", has_uvs=False,
                                     metadata={"backend": self.id, "srgb_converted": conv["srgb_converted"]})
        return GenerationOutput(native, raw_glb, material, prompt_id=result.prompt_id,
                                metadata={"comfyui_output": objs[0], "conversion": conv})
