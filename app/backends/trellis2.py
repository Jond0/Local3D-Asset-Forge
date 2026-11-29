"""TRELLIS.2 — Qualité PBR (Microsoft, MIT ; nœuds natifs ComfyUI ≥ 0.38).

Sortie : GLB avec UV dépliées et textures PBR cuites (base color, metallic, roughness, normal map, AO),
maillage remaillé (dual contouring) puis décimé. Détourage BiRefNet intégré au workflow."""
from __future__ import annotations

import copy
import hashlib
import json
import shutil
from typing import Any

from app.backends.base import (BackendCapabilities, BackendInfo, GenerationContext, GenerationOutput,
                               ParamSpec)
from app.backends.comfy_workflow import ComfyWorkflowBackend, node_by_title, remove_node
from app.core.errors import ErrorCategory, L3DError
from app.domain.material import AssetMaterialData

# Extraction du maillage (RemeshMesh + MeshSmoothNormals). Mesuré sur l'ornement (même seed, 200 k faces) :
# arêtes > 60° : doux ≈ 3,0 % · net 4,8 % · brut 8,2 % (docs/plan_v0.11_ui_nettete.md).
# Pré-réduction de l'entrée à 2 M sommets (precluster) : mesuré sur la cassette à 1536, remaillage « très net »
# 995 s → 21 s, « net » 20 s → 12 s, écart à la surface décodée égal ou meilleur (docs/research/remaillage-rapide.md).
PRECLUSTER = 2_000_000
SHARPNESS = {
    "doux":     {"smooth_iters": 8, "qef": False, "project_back": 0.0, "crease_angle": 180.0, "precluster": PRECLUSTER},
    "net":      {"smooth_iters": 2, "qef": True,  "project_back": 0.0, "crease_angle": 35.0, "precluster": PRECLUSTER},
    "très net": {"smooth_iters": 2, "qef": True,  "project_back": 0.5, "crease_angle": 35.0, "precluster": PRECLUSTER},
    "brut":     {"smooth_iters": 0, "qef": True,  "project_back": 1.0, "crease_angle": 35.0, "precluster": PRECLUSTER},
}
SHARPNESS_CHOICES = (*SHARPNESS, "personnalisé")
SURFACE_DIR = "local3d_surface"   # surfaces IA enregistrées (sortie ComfyUI) pour la ré-extraction

# « Guider TRELLIS.2 par la CAO » : la structure part de la coque d'un solide Formes CAO, bruitée jusqu'à `denoise`
# (0,3 mesuré comme meilleur compromis sur c1, c5, c8 ; docs/research/essai-structure-trellis2.md).
GUIDE_NODES = ("L3DLoadStructure", "L3DEncodeStructure")
GUIDE_ENCODER = "ss_enc_conv3d_16l8_fp16.safetensors"
GUIDE_GRID_FILE = "structure_cao.npy"


def guided_workflow(workflow: dict[str, Any], grid_ref: str, denoise: float) -> dict[str, Any]:
    """Le latent vide de la structure est remplacé par la grille du solide encodée ; seul le KSampler de structure
    change (denoise). Tout le reste du flux est identique au mode libre."""
    wf = copy.deepcopy(workflow)
    wf["950"] = {"class_type": "L3DLoadStructure", "_meta": {"title": "L3D_STRUCTURE_GRID"},
                 "inputs": {"grid": grid_ref}}
    wf["951"] = {"class_type": "L3DEncodeStructure", "_meta": {"title": "L3D_STRUCTURE_ENCODE"},
                 "inputs": {"voxel": ["950", 0], "encoder_name": GUIDE_ENCODER}}
    sampler = node_by_title(wf, "L3D_SAMPLER_STRUCTURE")
    sampler["inputs"] = {**sampler["inputs"], "latent_image": ["951", 0], "denoise": float(denoise)}
    return remove_node(wf, "L3D_EMPTY_LATENT")


def reextraction_workflow(workflow: dict[str, Any], model_file: str, resolution: int = 0) -> dict[str, Any]:
    """Même extraction, mais depuis une surface IA enregistrée (Load3D « … [output] ») : seuls remaillage,
    décimation, normales et écriture s'exécutent (≈ 25–35 s, mesuré ; docs/research/remaillage-rapide.md)."""
    wf = remove_node(workflow, "L3D_OUTPUT_SURFACE")
    if any(n["_meta"]["title"] in ("L3D_BAKE_PBR", "L3D_UNWRAP") for n in wf.values()):
        raise L3DError(ErrorCategory.WORKFLOW_MISSING, "La ré-extraction ne refait pas les textures.",
                       suggestion="Désactivez « Générer les textures » pour optimiser la géométrie.")
    wf["900"] = {"class_type": "Load3D", "_meta": {"title": "L3D_LOAD_SURFACE", "resolution": resolution},
                 "inputs": {"model_file": model_file, "width": 64, "height": 64,
                            "image": {"image": "example.png", "mask": "example.png", "normal": "example.png",
                                      "recording": "", "camera_info": {}, "model_3d_info": []}}}
    wf["901"] = {"class_type": "Get3DComponents", "_meta": {"title": "L3D_SURFACE_MESH"},
                 "inputs": {"model_3d": ["900", 6]}}
    node_by_title(wf, "L3D_REMESH")["inputs"]["mesh"] = ["901", 0]
    return prune(wf)


def prune(workflow: dict[str, Any]) -> dict[str, Any]:
    """Garde seulement les nœuds dont dépend une sortie (SaveGLB)."""
    keep: set[str] = set()
    todo = [k for k, n in workflow.items() if n["class_type"] == "SaveGLB"]
    while todo:
        nid = todo.pop()
        if nid in keep or nid not in workflow:
            continue
        keep.add(nid)
        todo += [v[0] for v in workflow[nid]["inputs"].values() if isinstance(v, list) and len(v) == 2
                 and isinstance(v[0], str)]
    return {k: n for k, n in workflow.items() if k in keep}


def extraction_settings(params: dict[str, Any]) -> dict[str, Any]:
    """Réglages d'extraction effectifs : ceux du niveau de netteté, ou les réglages fins en « personnalisé »."""
    level = params.get("sharpness", "net")
    if level in SHARPNESS:
        return {"sharpness": level, **SHARPNESS[level]}
    return {"sharpness": "personnalisé", "smooth_iters": int(params.get("remesh_smooth", 2)),
            "qef": bool(params.get("remesh_qef", True)), "project_back": float(params.get("remesh_project_back", 0.0)),
            "crease_angle": float(params.get("crease_angle", 35.0)), "precluster": PRECLUSTER}


class Trellis2Backend(ComfyWorkflowBackend):
    id = "trellis2"
    display_name = "TRELLIS.2 — Qualité PBR"
    version = "TRELLIS.2-4B int8 (Comfy-Org) · nœuds natifs ComfyUI"
    workflow_template = "workflows/trellis2_v1.api.json"
    model_input = ("UNETLoader", "unet_name")
    model_file = "trellis_2_int8_convrot.safetensors"
    required_nodes = ("LoadImage", "LoadBackgroundRemovalModel", "RemoveBackground", "ImageCropToMask",
                      "CLIPVisionLoader", "Trellis2Conditioning", "UNETLoader", "VAELoader", "KSampler",
                      "EmptyTrellis2LatentStructure", "VaeDecodeStructureTrellis2", "Trellis2ShapeStage",
                      "Trellis2UpsampleStage", "VaeDecodeShapeTrellis", "Trellis2TextureStage",
                      "VaeDecodeTextureTrellis", "RemeshMesh", "DecimateMesh", "UnwrapMesh", "BakeTextureFromVoxel",
                      "BakeNormalMapFromMesh", "BakeAmbientOcclusion", "ApplyTextureToMesh", "SaveGLB")
    required_files = ("models/diffusion_models/trellis_2_int8_convrot.safetensors",
                      "models/vae/trellis_2_shape_vae_bf16.safetensors",
                      "models/vae/trellis_2_texture_vae_bf16.safetensors",
                      "models/clip_vision/dino_v3_L_naf_fp32.safetensors",
                      "models/background_removal/birefnet.safetensors")
    capabilities = BackendCapabilities(pbr_textures=True, outputs_glb=True, supports_seed=True, minimum_vram_gb=12)
    info = BackendInfo(
        output_type="GLB : forme seule par défaut ; UV + textures PBR (base color, metallic, roughness, normal, AO) "
                    "avec « Générer les textures »",
        speed="~1–4 min selon la résolution",
        quality="Élevée : géométrie détaillée, matériaux PBR",
        pbr_label="En option (« Générer les textures (couleur / PBR) ») — cartes PBR cuites, UV dépliées",
        limitations="Lourd en VRAM (1536 peut dépasser 12 Go) ; objets fins/transparents parfois fermés ; "
                    "le détourage BiRefNet du workflow remplace celui de l'application.",
        recommended_profile="rendu_blender",
    )
    param_specs = (
        ParamSpec("guide_cad", "Guider par la CAO (expérimental)", "bool", False,
                  help="Expérimental : peut échouer ; vos retours aident. La forme suit un solide Formes CAO du projet (proportions, profondeur, ouvertures) ; le relief "
                       "et la texture suivent la photo. La profondeur et les ouvertures viennent du solide."),
        ParamSpec("guide_run", "Solide CAO", "choice", "", choices=("",),
                  help="Run Formes CAO construit dont le solide guide la forme."),
        ParamSpec("guide_denoise", "Liberté laissée à l'IA", "float", 0.3, minimum=0.1, maximum=0.5, step=0.05,
                  advanced=True,
                  help="Guidage CAO seulement. Bas = suit le solide ; haut = suit davantage la photo (utile si la CAO "
                       "a simplifié des arcs ou des ornements). Mesuré : 0,3 meilleur compromis ; au-delà de 0,5 la "
                       "géométrie se salit."),
        ParamSpec("seed", "Seed", "int", 42, minimum=0, maximum=2**31 - 1, help="Même seed + mêmes réglages = même résultat."),
        ParamSpec("target_resolution", "Résolution géométrie", "choice", 1024, choices=(1024, 1280, 1536),
                  help="Mesuré sur RTX 4070 12 Go : 1024 ≈ 1 min 40 ; 1536 (+ remaillage 1024) ≈ 3 min 30. "
                       "En cas de manque de VRAM, repli automatique sur la résolution inférieure."),
        ParamSpec("quality", "Étapes d'échantillonnage", "choice", "standard", choices=("rapide", "standard", "élevée"),
                  help="rapide 8/12/8/8 · standard 12/20/12/12 · élevée 20/30/16/16 (structure/forme/upsample/texture)."),
        ParamSpec("texture_size", "Taille des textures", "choice", 2048, choices=(1024, 2048, 4096)),
        ParamSpec("target_faces", "Faces après décimation", "int", 200000, minimum=5000, maximum=2000000, step=5000,
                  help="Densité du maillage final (avant le traitement Blender)."),
        ParamSpec("sharpness", "Netteté des formes", "choice", "net", choices=SHARPNESS_CHOICES,
                  help="doux : formes arrondies · net : crêtes et rainures préservées · très net : surface recollée "
                       "à la forme générée · brut : détail maximal mais maillage souvent cassé (cassette à 1024, mesuré : "
                       "10 400 arêtes non-manifold, 1 264 fragments contre 197 et 34 en « net ») · personnalisé : "
                       "réglages « Avancé ». Remaillage ≈ 10–25 s à 1536 quel que soit le niveau (mesuré)."),
        ParamSpec("remesh_resolution", "Résolution du remaillage", "choice", 768, choices=(512, 768, 1024), advanced=True,
                  help="Dual contouring : plus haut = surface plus fidèle. Mesuré sur 12 Go : 1024 OK, 1536 manque de VRAM."),
        ParamSpec("crop_padding", "Marge de recadrage", "float", 1.1, minimum=1.0, maximum=1.6, step=0.05, advanced=True),
        ParamSpec("remesh_smooth", "Lissage du remaillage", "int", 2, minimum=0, maximum=20, advanced=True,
                  help="Netteté « personnalisé » seulement. Passes de lissage Taubin : 2–3 effacent l'effet d'escalier ; "
                       "au-delà, les arêtes s'arrondissent."),
        ParamSpec("remesh_qef", "Arêtes vives (QEF)", "bool", True, advanced=True,
                  help="Netteté « personnalisé » seulement. Place les sommets sur les arêtes vives au lieu du centre "
                       "des voxels."),
        ParamSpec("remesh_project_back", "Recollage à la forme générée", "float", 0.0, minimum=0.0, maximum=1.0,
                  step=0.1, advanced=True,
                  help="Netteté « personnalisé » seulement. 0 = surface remaillée ; 1 = sommets ramenés sur la forme "
                       "sortie de l'IA (plus fidèle, peut montrer du bruit)."),
        ParamSpec("crease_angle", "Angle des arêtes vives (normales)", "float", 35.0, minimum=0.0, maximum=180.0,
                  step=5.0, advanced=True,
                  help="Netteté « personnalisé » seulement. Ombrage : au-delà de cet angle l'arête reste vive ; "
                       "180 = tout lissé. Ne change pas la géométrie."),
        ParamSpec("decimation_mode", "Décimation", "choice", "qem", choices=("qem", "midpoint"), advanced=True,
                  help="qem : préserve arêtes vives et crêtes (recommandé pour les détails) ; midpoint : uniforme."),
        ParamSpec("with_textures", "Générer les textures (couleur / PBR)", "bool", False,
                  help="Désactivé : géométrie seule, ~1 min de moins par génération."),
        ParamSpec("save_hd", "Conserver le maillage HD (référence de cuisson)", "bool", True, advanced=True,
                  help="Maillage remaillé avant décimation : Blender y cuit normal map et hauteur (détail maximal)."),
        ParamSpec("bake_ao", "Cuire l'occlusion ambiante (AO)", "bool", False, advanced=True,
                  help="Carte AO (~20 s de plus). Non utilisée par le matériau Blender ; utile pour les moteurs temps réel."),
        ParamSpec("drop_inner_shells", "Supprimer les coques internes", "bool", False, advanced=True,
                  help="Retire les coques inversées que le mode UDF crée autour des parties minces (volutes, feuilles)."),
        ParamSpec("keep_surface", "Garder la surface IA (« Essayer des variantes… »)", "bool", True, advanced=True,
                  help="Enregistre la surface sortie de l'IA dans le dossier de sortie de ComfyUI : « Essayer des variantes… » "
                       "peut alors refaire l'extraction sans relancer l'IA (≈ 25–35 s par variante). Coût mesuré : "
                       "2 s / 220 Mo à 1024, 6 s / 620 Mo à 1536 ; seules les plus récentes sont gardées."),
    )

    STEPS = {"rapide": (8, 12, 8, 8), "standard": (12, 20, 12, 12), "élevée": (20, 30, 16, 16)}

    TEXTURE_NODES = ("L3D_TEXTURE_STAGE", "L3D_SAMPLER_TEXTURE", "L3D_DECODE_TEXTURE", "L3D_TEXTURE_VAE",
                     "L3D_UNWRAP", "L3D_BAKE_PBR", "L3D_BAKE_NORMAL", "L3D_BAKE_AO", "L3D_APPLY_TEXTURES")

    def _transform(self, workflow: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
        if not params.get("with_textures", False):
            # Géométrie seule : toute la branche texture est retirée (≈ 1 min de moins, mesh plus léger).
            final = node_by_title(workflow, "L3D_FINAL_NORMALS")
            smooth_id = next(k for k, n in workflow.items() if n["_meta"]["title"] == "L3D_SMOOTH_NORMALS")
            for title in self.TEXTURE_NODES:
                workflow = remove_node(workflow, title)
            final = node_by_title(workflow, "L3D_FINAL_NORMALS")
            final["inputs"]["mesh"] = [smooth_id, 0]
            return self._geometry_options(workflow, params)
        if not params.get("bake_ao"):
            workflow = remove_node(workflow, "L3D_BAKE_AO")   # « occlusion » est une entrée optionnelle
        return self._geometry_options(workflow, params)

    def transform_workflow(self, workflow: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
        workflow = self._transform(workflow, params)
        if params.get("guide_cad") and params.get("guide_grid_ref") and not params.get("surface_source"):
            workflow = guided_workflow(workflow, params["guide_grid_ref"], float(params.get("guide_denoise", 0.3)))
        if params.get("surface_source"):   # ré-extraction : la surface IA enregistrée remplace toute la génération
            workflow = reextraction_workflow(workflow, params["surface_source"],
                                             int(params.get("surface_resolution") or 0))
        elif not params.get("keep_surface", True):
            workflow = remove_node(workflow, "L3D_OUTPUT_SURFACE")
        return workflow

    def _geometry_options(self, workflow: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
        if params.get("decimation_mode", "qem") == "qem":
            dec = node_by_title(workflow, "L3D_DECIMATE")["inputs"]
            dec.update({"placement_mode": "qem", "placement_mode.line_quadric_weight": 1.0,
                        "placement_mode.feature_edge_quadric_weight": 20.0,
                        "placement_mode.feature_edge_min_dihedral_deg": 30.0, "placement_mode.clamp_v_to_edge": True})
        if not params.get("save_hd", True):
            workflow = remove_node(workflow, "L3D_OUTPUT_HD")
        return workflow

    def fallback_params(self, params: dict[str, Any], error: str = "") -> dict[str, Any] | None:
        p = {**self.default_params(), **params}
        if "RemeshMesh" in error and int(p["remesh_resolution"]) > 768:   # mesuré : remaillage 1536 > 12 Go
            return {**p, "remesh_resolution": 768 if int(p["remesh_resolution"]) <= 1024 else 1024}
        if "RemeshMesh" in error and int(p["remesh_resolution"]) == 768:   # mesuré : téléviseur c5, 768 > 12 Go
            return {**p, "remesh_resolution": 512}
        if "DecimateMesh" in error and int(p["remesh_resolution"]) > 512:   # mesuré : maison, 768 > 12 Go
            return {**p, "remesh_resolution": 512}
        if int(p["target_resolution"]) > 1024:
            steps = [r for r in (1024, 1280, 1536) if r < int(p["target_resolution"])]
            return {**p, "target_resolution": steps[-1]}
        if int(p["remesh_resolution"]) > 768:
            return {**p, "remesh_resolution": 768}
        if int(p["texture_size"]) > 2048:
            return {**p, "texture_size": 2048}
        return None

    def run_label(self, params: dict[str, Any]) -> str:
        p = {**self.default_params(), **params}
        sharp = extraction_settings(p)["sharpness"].replace("très net", "tresnet").replace("personnalisé", "perso")
        guide = f"_cao{float(p['guide_denoise']):g}" if p.get("guide_cad") and p.get("guide_run") else ""
        return (f"seed{int(p['seed'])}_r{int(p['target_resolution'])}_{p['quality']}_f{int(p['target_faces']) // 1000}k"
                f"_{sharp}{guide}")

    def prepare_guide(self, ctx: GenerationContext, env: dict[str, Any], p: dict[str, Any]) -> dict[str, Any] | None:
        """Guidage CAO : grille de la coque du solide choisi (calculée ici), envoyée dans ComfyUI comme la photo.
        Renvoie la traçabilité du run, ou None en mode libre."""
        if not p.get("guide_cad") or p.get("surface_source"):
            return None
        from app.geometry.structure_grid import cad_shell_grid, write_grid
        client = env["comfy"]
        if hasattr(client, "object_info") and any(client.object_info(n) is None for n in GUIDE_NODES):
            raise L3DError(ErrorCategory.WORKFLOW_MISSING, "Guidage CAO non installé dans ComfyUI.", backend=self.id,
                           step="validation", suggestion="Installez l'IA locale (composant de base) puis redémarrez "
                                                         "ComfyUI, ou décochez « Guider par la CAO ».")
        ps = env.get("project")
        run_id = str(p.get("guide_run") or "")
        run = ps.project.run(run_id) if ps and run_id else None
        glb = ps.abs(run.run_dir) / "cad" / "parts.glb" if run and run.run_dir else None
        if run is None or run.backend_id != "cad_parts" or glb is None or not glb.exists():
            raise L3DError(ErrorCategory.CONFIGURATION_ERROR, "Solide CAO introuvable pour le guidage.",
                           backend=self.id, step="validation", cause=f"run « {run_id or 'aucun'} »",
                           suggestion="Choisissez un run Formes CAO construit, ou décochez « Guider par la CAO ».")
        ctx.on_state("PREPARING_INPUT", "Grille du solide CAO")
        grid_path = ctx.run_dir / GUIDE_GRID_FILE
        grid_sha = write_grid(cad_shell_grid(glb), grid_path)
        ref = client.upload_image(grid_path, subfolder=f"local3d/{ctx.project_id[:8]}")
        design = glb.parent / "cad_design.json"
        revision = None
        if design.exists():
            try:
                revision = json.loads(design.read_text(encoding="utf-8")).get("revision")
            except ValueError:
                revision = None
        return {"run_id": run_id, "revision": revision, "parts_glb": ps.rel(glb),
                "parts_sha256": hashlib.sha256(glb.read_bytes()).hexdigest(), "grid": GUIDE_GRID_FILE,
                "grid_sha256": grid_sha, "grid_ref": ref, "denoise": float(p.get("guide_denoise", 0.3)),
                "encoder": GUIDE_ENCODER, "nodes": "local3d_structure"}

    def run(self, ctx: GenerationContext, env: dict[str, Any]) -> GenerationOutput:
        self.ensure_ready(env)
        p = {**self.default_params(), **ctx.params}
        seed = int(p["seed"])
        s_struct, s_shape, s_up, s_tex = self.STEPS.get(p["quality"], self.STEPS["standard"])
        res = int(p["texture_size"])
        ext = extraction_settings(p)
        guide = self.prepare_guide(ctx, env, p)
        if guide:     # nouveau dict : les paramètres enregistrés du run ne changent pas
            ctx.params = {**ctx.params, "guide_grid_ref": guide["grid_ref"]}
        result, _ = self.execute(ctx, env, {
            "L3D_UNET.unet_name": self.model_file,
            "L3D_CROP.pad_factor": float(p["crop_padding"]),
            "L3D_SAMPLER_STRUCTURE.seed": seed, "L3D_SAMPLER_STRUCTURE.steps": s_struct,
            "L3D_SAMPLER_SHAPE.seed": seed, "L3D_SAMPLER_SHAPE.steps": s_shape,
            "L3D_SAMPLER_UPSAMPLE.seed": seed, "L3D_SAMPLER_UPSAMPLE.steps": s_up,
            "L3D_SAMPLER_TEXTURE.seed": seed + 1, "L3D_SAMPLER_TEXTURE.steps": s_tex,
            "L3D_UPSAMPLE.target_resolution": int(p["target_resolution"]),
            "L3D_REMESH.resolution": int(p["remesh_resolution"]),
            "L3D_REMESH.smooth_iters": ext["smooth_iters"],
            "L3D_REMESH.sign_mode.qef": ext["qef"],
            "L3D_REMESH.project_back": ext["project_back"],
            "L3D_REMESH.precluster_max_verts": ext["precluster"],
            "L3D_SMOOTH_NORMALS.crease_angle": ext["crease_angle"],
            "L3D_FINAL_NORMALS.crease_angle": ext["crease_angle"],
            "L3D_REMESH.sign_mode.drop_inverted_components": bool(p["drop_inner_shells"]),
            "L3D_DECIMATE.target_face_count": int(p["target_faces"]),
            "L3D_UNWRAP.resolution": res, "L3D_BAKE_PBR.texture_size": res, "L3D_BAKE_NORMAL.resolution": res,
            "L3D_BAKE_AO.resolution": max(512, res // 2),
        })
        ctx.on_state("COLLECTING_OUTPUTS", "Récupération du GLB")
        all_glbs = [o for o in result.outputs if o["filename"].lower().endswith(".glb")]
        hd = [o for o in all_glbs if "trellis2_hd" in o["filename"]]
        surface = [o for o in all_glbs if o.get("subfolder", "").startswith(SURFACE_DIR)]
        glbs = [o for o in all_glbs if "trellis2_hd" not in o["filename"] and o not in surface]
        if not glbs:
            raise L3DError(ErrorCategory.OUTPUT_FILE_MISSING, "ComfyUI n'a produit aucun GLB.", backend=self.id,
                           cause=f"Sorties reçues : {[o['filename'] for o in result.outputs] or 'aucune'}")
        native = env["comfy"].download(glbs[-1], ctx.run_dir / "raw_native.glb")
        raw = ctx.run_dir / "raw.glb"
        shutil.copy2(native, raw)   # déjà au format pivot ; copie séparée = natif jamais modifié
        if p.get("with_textures"):
            material = AssetMaterialData(color_source="texture", has_uvs=True, roughness_value=0.5,
                                         metadata={"backend": self.id, "maps": "base_color, metallic, roughness, normal, AO"})
        else:
            material = AssetMaterialData(color_source="constant", has_uvs=False, metadata={"backend": self.id,
                                                                                            "geometry_only": True})
        extra = {}
        if hd:
            ctx.on_state("COLLECTING_OUTPUTS", "Récupération du maillage HD")
            extra["highpoly"] = env["comfy"].download(hd[-1], ctx.run_dir / "raw_hd.glb")
        meta = {"comfyui_output": glbs[-1], "seed": seed, "steps": [s_struct, s_shape, s_up, s_tex], "extraction": ext}
        if guide:
            meta["guidage_cao"] = guide
        if p.get("surface_source"):
            meta["surface"] = {"model_file": p["surface_source"], "resolution": p.get("surface_resolution")}
            meta["reextracted"] = True
        elif surface:
            s = surface[-1]
            meta["surface"] = {"model_file": f"{s['subfolder']}/{s['filename']} [output]".lstrip("/"),
                               "resolution": int(p["target_resolution"])}
        return GenerationOutput(native, raw, material, prompt_id=result.prompt_id, extra_files=extra, metadata=meta)
