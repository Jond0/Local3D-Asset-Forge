"""Objet manufacturé — pièces CAO à angles vifs (CadQuery / OpenCascade, local, CPU).

Représentation : assemblage B-rep, une pièce = un solide (profil redressé extrudé, perçages, poches). Sorties :
STEP (CAO éditable, sortie native) + GLB pivot avec un objet nommé par pièce (séparées pour l'export et Blender).
Deux sources :
- « planche de pièces » : chaque zone séparée de l'image devient une pièce extrudée à plat (épaisseur par règle).
  Un objet seul photographié à plat donne ainsi un profil extrudé ; un objet assemblé donne une plaque, jamais une
  reconstruction de l'objet. Aucune détection automatique du type d'image, aucune bascule de mode.
- « photo + maillage IA » : contour de la photo, pièces repérées par SAM 3.1 (ComfyUI), épaisseur et profondeurs
  MESURÉES sur le dernier maillage IA du projet (TRELLIS.2 / Pixal3D / TripoSR / relief).
- futur : objet paramétrique assisté (docs/plan_cao_evolution.md, étapes B et C).

Image lue (planche) : par défaut la source choisie à l'étape Image (image préparée enregistrée ou originale), comme
les autres générateurs ; « image d'origine du projet » sur choix explicite (comportement antérieur au 2026-10-16).
Le run enregistre le fichier lu, son empreinte, ses dimensions, le mode de sélection et le traitement du masque.

Planche (depuis le 2026-10-17, B1) : analyse « planche_hierarchie » v2 (app/geometry/sheet_analysis.py) →
cad/cad_design.json (schéma local3d.cad_design v1, immuable) → validation (cad/validation.json, erreurs bloquantes
= DESIGN_INVALID, rien de construit) → build_assembly. Le prétraitement (masque, boîte et longueur de référence L,
seuils relatifs, hiérarchie des contours, épaisseur globale) est décrit dans sheet_analysis et enregistré dans le
document. Rejeu : paramètre replay_design = cad_design.json d'un run → construction sans lire ni analyser d'image.
Les runs antérieurs (analyse v1, parts.sheet_parts, épaisseur par pièce, seuils en px) ne sont ni relus ni modifiés.
« Formes CAO… » (2026-10-18) construit par ce même rejeu une description issue d'un travail validé par l'utilisateur
(cad_design v3 si ellipses, rectangles, creux ou reliefs) ; le lien au travail est gardé (metadata › travail_cao).

Garde-fou (planche) : avant la construction OpenCascade, une entrée trop complexe (seuils provisoires
COMPLEXITY_LIMITS) arrête le run avec COMPLEXITY_LIMIT ; « Construire quand même » relance CE run avec
force_build=True (journalisé, enregistré dans ses paramètres, jamais mémorisé dans le formulaire). Les indices
d'adéquation de l'image (bords touchés, poussière de zones) sont des avertissements, pas un verdict.
Arêtes vives par défaut : les arrondis se font ensuite dans Blender (choix de l'utilisateur)."""
from __future__ import annotations

import hashlib
import shutil
import threading
from pathlib import Path
from typing import Any

import numpy as np

from app.backends.base import (BackendCapabilities, BackendInfo, BaseModelBackend, Diagnostic, GenerationContext,
                               GenerationOutput, ParamSpec)
from app.backends.comfy_workflow import inject, load_template
from app.core.errors import ErrorCategory, L3DError
from app.core.logging import LOG
from app.core.version import SAM_GUIDE_URL
from app.geometry import design as D
from app.domain.material import AssetMaterialData

SOURCES = ("planche de pièces", "photo + maillage IA")
IMAGE_READ = ("source de l'étape Image", "image d'origine du projet")
# Seuils PROVISOIRES (2026-10-16) : au-delà, la construction s'arrête avant OpenCascade et demande confirmation.
# Calés sur la cassette (62 zones, 512 découpes, contour de 2 988 sommets → 1 489 s) ; une vraie planche plus grande
# n'est pas incorrecte pour autant : « Construire quand même ».
COMPLEXITY_LIMITS = {"pieces": 40, "decoupes": 150, "sommets_contour": 1500}
# Indices d'adéquation (avertissements seulement)
BORDER_TOUCH_WARN = 0.05      # part des pixels de bord dans le premier plan
DUST_ZONES_WARN = 500         # zones trop petites (grains, texture du fond)
BORDER_SPREAD_WARN = 12.0     # écart type de la couleur des bords (fond non uni), sans alpha
AI_BACKENDS = ("trellis2", "pixal3d_mv", "triposr", "relief")
SAM_MODEL = "sam3.1_multiplex_fp16.safetensors"


def parse_prompts(text: str) -> list[str]:
    """« tape reel:2, label:1 » → ["tape reel:2", "label:1"] (syntaxe SAM 3 : objet:nombre)."""
    return [p.strip() for p in (text or "").split(",") if p.strip()]


class CadPartsBackend(BaseModelBackend):
    id = "cad_parts"
    display_name = "Objet manufacturé — pièces CAO (angles vifs)"
    version = "CadQuery 2.8 · OpenCascade"
    capabilities = BackendCapabilities(image_to_3d=True, outputs_glb=True, supports_seed=False, requires_cuda=False,
                                       minimum_vram_gb=0)
    info = BackendInfo(
        output_type="Pièces séparées : STEP (CAO éditable) + GLB (un objet nommé par pièce)",
        speed="planche ~5 s · photo ~30 s (dont SAM)",
        quality="Lignes droites, angles saillants, cercles exacts ; pas de relief fin",
        pbr_label="Non (géométrie seule)",
        limitations="Objets manufacturés seulement. Planche : chaque zone séparée = une pièce extrudée à plat, "
                    "épaisseur par règle, pièces qui se touchent fusionnées ; un objet assemblé photographié donne "
                    "une plaque, pas une reconstruction. Photo : nécessite un maillage IA du même objet dans le projet "
                    "et SAM 3.1 dans ComfyUI.",
        recommended_profile="pieces_cao",
    )
    param_specs = (
        ParamSpec("source", "Source", "choice", SOURCES[0], choices=SOURCES,
                  help="Planche de pièces : chaque zone séparée de l'image devient une pièce extrudée à plat "
                       "(un objet seul à plat = un profil extrudé ; un objet assemblé donne une plaque, pas une "
                       "reconstruction). Photo + maillage IA : la photo de l'objet + son dernier maillage IA "
                       "(TRELLIS.2…) pour mesurer épaisseur et profondeurs. Objet paramétrique assisté : à venir."),
        ParamSpec("image_read", "Image lue (planche)", "choice", IMAGE_READ[0], choices=IMAGE_READ,
                  help="Source de l'étape Image : l'image préparée enregistrée (détourage, cadrage) ou l'originale, "
                       "selon le choix fait à l'étape Image. Image d'origine du projet : toujours la photo importée, "
                       "sans détourage (comportement des runs antérieurs au 2026-10-16)."),
        ParamSpec("edge_round_pct", "Arrondi des arêtes (% de l'épaisseur)", "float", 0.0, minimum=0.0, maximum=45.0,
                  step=1.0, help="0 = arêtes vives (à arrondir dans Blender)."),
        ParamSpec("thickness_pct", "Épaisseur de la planche (% de sa longueur)", "float", 6.0, minimum=0.5,
                  maximum=50.0, step=0.5,
                  help="Planche : une seule épaisseur pour toutes les pièces, en % de L (plus grand côté de la boîte "
                       "englobante de la planche). Photo : l'épaisseur est mesurée sur le maillage IA."),
        ParamSpec("parts_prompt", "Pièces à repérer (photo)", "text", "screw:4",
                  help="Mode photo : pièces à séparer, en anglais, « objet:nombre » séparés par des virgules "
                       "(ex. « tape reel:2, label:1, screw:4 »). Le reste devient la coque."),
        ParamSpec("flip_front", "Retourner face / dos (photo)", "bool", False, advanced=True,
                  help="Objet symétrique : si la face avant est sortie du mauvais côté, cochez et relancez."),
        ParamSpec("straighten_deg", "Redressement des lignes (°)", "float", 4.0, minimum=0.0, maximum=15.0, step=0.5,
                  advanced=True, help="Segments à moins de cet angle de l'horizontale / verticale : alignés."),
        ParamSpec("tolerance_pct", "Simplification du contour (% de L)", "float", 0.25, minimum=0.02, maximum=2.0,
                  step=0.05, advanced=True,
                  help="Longueur : écart toléré entre le contour simplifié et le contour de l'image, en % de L. "
                       "Plus haut = moins de sommets, lignes plus droites. Valeur en pixels enregistrée dans le run."),
        ParamSpec("min_part_pct", "Aire minimale d'une pièce (% de L²)", "float", 0.04, minimum=0.0005, maximum=5.0,
                  step=0.01, advanced=True,
                  help="Aire : une zone plus petite est exclue (et rapportée, les îlots un par un)."),
        ParamSpec("min_hole_pct", "Aire minimale d'une ouverture (% de L²)", "float", 0.006, minimum=0.0005,
                  maximum=5.0, step=0.001, advanced=True,
                  help="Aire de la région de l'ouverture (îlots compris) : plus petite, l'ouverture est ignorée "
                       "(et rapportée)."),
    )

    def default_params(self) -> dict[str, Any]:
        return {p.key: p.default for p in self.param_specs if p.enabled}

    def run_label(self, params: dict[str, Any]) -> str:
        p = {**self.default_params(), **params}
        src = "planche" if p["source"] == SOURCES[0] else "photo"
        return f"cao_{src}_ar{int(p['edge_round_pct'])}"

    # ---- environnement ------------------------------------------------------------------------------------------
    def validate_environment(self, env: dict[str, Any]) -> list[Diagnostic]:
        diags = []
        try:
            import cadquery  # noqa: F401
            diags.append(Diagnostic(True, "CadQuery / OpenCascade", "disponible"))
        except Exception as exc:   # dépendance absente du build
            diags.append(Diagnostic(False, "CadQuery / OpenCascade", f"indisponible : {exc}"))
        client = env.get("comfy")
        if client is not None:
            try:
                from app.integrations.comfyui.client import combo_choices
                ok = SAM_MODEL in combo_choices(client.object_info("CheckpointLoaderSimple"), "ckpt_name")
                diags.append(Diagnostic(True, "SAM 3.1 (mode photo)",
                                        "présent" if ok else "absent : mode cadres seuls ; installation manuelle (facultative) : "
                                        f"{SAM_GUIDE_URL}"))
            except Exception:
                diags.append(Diagnostic(True, "SAM 3.1 (mode photo)", "ComfyUI injoignable : mode « planche » seul"))
        return diags

    # ---- génération ---------------------------------------------------------------------------------------------
    def run(self, ctx: GenerationContext, env: dict[str, Any]) -> GenerationOutput:
        from app.geometry.cad import build_assembly
        p = {**self.default_params(), **ctx.params}
        ctx.on_state("RUNNING", "Analyse des pièces")
        warnings: list[str] = []
        input_used = None
        if p["source"] == SOURCES[0]:
            parts, meta, input_used = self._sheet_design(ctx, env, p, warnings)
        else:
            parts, meta = self._photo_parts(ctx, env, p)
        if not parts:
            raise L3DError(ErrorCategory.OUTPUT_FILE_MISSING, "Aucune pièce détectée dans l'image.", backend=self.id,
                           suggestion="Planche : fond uni et pièces séparées. Photo : vérifiez les pièces à repérer.")
        ctx.on_state("RUNNING", f"Construction CAO de {len(parts)} pièce(s)")
        thick = min(pt.z1 - pt.z0 for pt in parts)
        rep = build_assembly(parts, ctx.run_dir / "cad", edge_radius=float(p["edge_round_pct"]) / 100 * thick,
                             cancel=ctx.cancel if isinstance(ctx.cancel, threading.Event) else None,
                             mesh_scale=meta.get("unites_sorties", {}).get("glb_echelle", 1.0),
                             tolerance=D.MESH_TOLERANCE * meta.get("facteur_calibration", 1.0))
        if rep["echecs"]:
            ops = ", ".join(f"{f['piece']} {f['operation']}" for f in rep["echecs"][:4])
            more = f" et {len(rep['echecs']) - 4} autre(s)" if len(rep["echecs"]) > 4 else ""
            warnings.append(f"Résultat partiel : {len(rep['echecs'])} opération(s) CAO n'ont pas abouti ({ops}{more}). "
                            "Le détail (paramètres, message, géométrie conservée) est dans generation.json › "
                            "construction.")
        ctx.on_state("COLLECTING_OUTPUTS", "Écriture STEP + GLB")
        native = ctx.run_dir / "raw_native.step"
        shutil.copy2(rep["step"], native)
        raw = ctx.run_dir / "raw.glb"
        shutil.copy2(rep["glb"], raw)
        material = AssetMaterialData(color_source="constant", has_uvs=False,
                                     metadata={"backend": self.id, "geometry_only": True, "parts": rep["pieces"]})
        meta.update({"pieces": rep["detail"], "faces_total": rep["faces_total"], "timings_s": rep["timings_s"],
                     "keep_parts": True, "construction": {"statut": rep["statut"], "echecs": rep["echecs"],
                                                          "constructeur": D.BUILDER, "moteur": D.engine_versions()},
                     "construire_quand_meme": bool(ctx.params.get("force_build"))})
        return GenerationOutput(native, raw, material, extra_files={"step": native}, metadata=meta,
                                input_used=input_used, warnings=warnings)

    # ---- planche : description de construction ---------------------------------------------------------------
    def _sheet_design(self, ctx: GenerationContext, env: dict[str, Any], p: dict[str, Any], warnings: list[str]):
        """Analyse (ou description enregistrée, en rejeu) → cad_design.json du run → validation → pièces.

        Rejeu (paramètre « replay_design » = chemin, relatif au projet, d'un cad_design.json) : la description est
        lue telle quelle ; AUCUNE image n'est lue ni analysée."""
        from app.core.paths import atomic_write_json
        from app.geometry.sheet_analysis import analyze_sheet
        ps = env.get("project")
        cad_dir = ctx.run_dir / "cad"
        cad_dir.mkdir(parents=True, exist_ok=True)
        replay_rel = ctx.params.get("replay_design")
        input_used = None
        if replay_rel:
            src_path = ps.abs(replay_rel) if ps is not None else Path(replay_rel)
            if src_path is None or not src_path.exists():
                raise L3DError(ErrorCategory.INPUT_IMAGE_ERROR, "Description CAO à rejouer introuvable.",
                               cause=str(replay_rel))
            doc = D.load_design(src_path)
            src = doc.get("source", {})
            read = {"selection": f"rejeu de la description {replay_rel} (aucune image lue ni analysée)",
                    **{k: src.get(k) for k in ("fichier_projet", "fichier", "sha256", "dimensions_px", "mode")},
                    "masque": src.get("masque")}
            orig = ps.abs(src.get("fichier_projet")) if ps is not None and src.get("fichier_projet") else None
            input_used = orig if orig is not None and orig.exists() else None
            indicators = {"masque": src.get("masque") or {}, "zones": doc["analyse"].get("zones", {})}
            extra = {"rejeu": {"description": replay_rel, "sha256": D.canonical_sha(doc), "design_id":
                               doc.get("design_id"), "revision": doc.get("revision"),
                               "run_source": ctx.params.get("replay_of")}}
            if doc.get("travail"):           # description issue d'un travail « Formes CAO… » (filiation)
                extra["travail_cao"] = doc["travail"]
        else:
            sheet, read = self.planned_input(ps, ctx.params, ctx.input_image)
            if sheet != ctx.input_image:
                input_used = sheet
            read = {**read, **image_identity(sheet)}
            default_t = next(s.default for s in self.param_specs if s.key == "thickness_pct")
            doc, indicators = analyze_sheet(
                sheet, read=read, provenance_epaisseur="estimee" if float(p["thickness_pct"]) == default_t
                else "choix_utilisateur",
                params={"thickness_rel": float(p["thickness_pct"]) / 100, "tol_rel": float(p["tolerance_pct"]) / 100,
                        "min_piece_rel": float(p["min_part_pct"]) / 100, "min_hole_rel": float(p["min_hole_pct"]) / 100,
                        "straighten_deg": float(p["straighten_deg"])})
            warnings += adequacy_warnings(indicators)
            extra = {}
        D.save_design(doc, cad_dir / "cad_design.json")      # immuable : jamais réécrit
        issues = D.validate_design(doc)
        atomic_write_json(cad_dir / "validation.json", {"design_id": doc.get("design_id"),
                                                         "revision": doc.get("revision"), "constats": issues})
        bad = D.blocking(issues)
        parts = D.design_to_parts(doc) if not bad else []
        cx = complexity(parts) if parts else {}
        atomic_write_json(cad_dir / "analyse.json", {"image_lue": read, "masque": indicators.get("masque"),
                                                     "zones": indicators.get("zones"), "complexite": cx,
                                                     "avertissements": list(warnings), **extra})
        if bad:
            raise L3DError(ErrorCategory.DESIGN_INVALID,
                           f"Description CAO invalide : {len(bad)} erreur(s) bloquante(s), rien n'a été construit.",
                           cause=" ; ".join(f"{i['cible']} : {i['message']}" for i in bad[:5]), backend=self.id,
                           suggestion="Détail dans cad/validation.json du run. Ajustez l'image ou les réglages "
                                      "(simplification, aires minimales) ; aucune correction n'est faite d'office.")
        warnings += [f"{i['cible']} : {i['message']}" for i in issues if i["niveau"] == "avertissement"]
        units = D.output_units(doc)
        factor, unit = D.scale_factor(doc)
        if unit == "mm":
            warnings.append(f"Calibration : STEP en mm, GLB en m ; {units['blender']} (profils Blender inchangés).")
        self._guard(cx, warnings, bool(ctx.params.get("force_build")), ctx)
        meta = {"source": "planche", "image": str(input_used or ctx.input_image) if not replay_rel else None,
                "image_lue": read, "masque": indicators.get("masque"), "zones": indicators.get("zones"),
                "pieces_detectees": len(parts), "complexite": cx, "analyse": {k: doc["analyse"].get(k) for k in
                                                                               ("algorithme", "version")},
                "cad_design": {"fichier": "cad/cad_design.json", "design_id": doc["design_id"],
                               "revision": doc["revision"], "schema": f"{doc['schema']}/{doc['version']}"},
                "validation": {"bloquant": 0, "avertissements": sum(i["niveau"] == "avertissement" for i in issues),
                               "informations": sum(i["niveau"] == "information" for i in issues)},
                "assemblage": doc.get("assemblage", {}), "unites_sorties": units, "facteur_calibration": factor,
                "exclus": sorted(k for k, v in D.effective_inclusion(doc).items() if not v), **extra}
        return parts, meta, input_used

    # ---- image lue, garde-fou ------------------------------------------------------------------------------------
    @staticmethod
    def planned_input(ps, params: dict[str, Any], step_image: Path | None = None) -> tuple[Path, dict[str, str]]:
        """Image que lira le mode planche et comment elle a été choisie (même règle pour l'écran et le run).

        step_image : copie de l'entrée de l'étape Image fournie au run (None : prévision pour l'écran)."""
        choice = params.get("image_read")
        proj = ps.project if ps is not None else None
        if choice == IMAGE_READ[1]:
            src = ps.abs(proj.source_image) if proj and proj.source_image else None
            if src is None or not src.exists():
                raise L3DError(ErrorCategory.INPUT_IMAGE_ERROR, "Image d'origine du projet introuvable.",
                               suggestion="Importez une image à l'étape « Image » ou choisissez « source de "
                                          "l'étape Image ».")
            return src, {"selection": "image d'origine du projet (choix explicite)",
                         "fichier_projet": ps.rel(src)}
        step_rel = None
        if proj is not None:
            step_rel = proj.prepared_image if proj.input_choice == "prepared" and proj.prepared_image                 else proj.source_image
        prepared = bool(proj and step_rel and step_rel == proj.prepared_image and proj.input_choice == "prepared")
        how = "source de l'étape Image" + ((" (image préparée)" if prepared else " (image originale)") if step_rel else "")
        if choice is None:
            how += " — réglage « Image lue » absent de la requête : défaut des nouveaux runs appliqué"
        path = step_image or (ps.abs(step_rel) if ps is not None and step_rel else None)
        if path is None:
            raise L3DError(ErrorCategory.INPUT_IMAGE_ERROR, "Aucune image source dans le projet.")
        return path, {"selection": how, "fichier_projet": step_rel or str(path)}

    def _guard(self, cx: dict[str, int], warnings: list[str], forced: bool, ctx: GenerationContext) -> None:
        over = {k: v for k, v in cx.items() if k in COMPLEXITY_LIMITS and v > COMPLEXITY_LIMITS[k]}
        if not over:
            return
        if forced:
            LOG.warning("cad_parts", "complexity_override", job_id=ctx.job_id,
                        data={"complexite": cx, "limites": COMPLEXITY_LIMITS})
            warnings.append(f"Construction lancée malgré la limite de complexité ({cx['pieces']} zones, "
                            f"{cx['decoupes']} découpes) : choix explicite « Construire quand même » pour ce run.")
            return
        hint = (" Indices : " + " ".join(warnings)) if warnings else ""
        raise L3DError(ErrorCategory.COMPLEXITY_LIMIT,
                       f"Cette entrée produit {cx['pieces']} zones et {cx['decoupes']} découpes (contour le plus "
                       f"détaillé : {cx['sommets_contour']} sommets). La construction risque d'être longue ou "
                       "inadaptée. Vérifiez le masque et les contours avant de continuer.",
                       cause=f"Seuils provisoires dépassés : {', '.join(f'{k} > {COMPLEXITY_LIMITS[k]}' for k in over)}."
                             + hint, backend=self.id,
                       suggestion="« Construire quand même » lance la construction pour ce run seulement (elle "
                                  "reste annulable). Sinon : détourez l'image à l'étape Image et lisez la source "
                                  "de l'étape Image, ou augmentez la taille minimale d'une pièce.")

    def _photo_parts(self, ctx: GenerationContext, env: dict[str, Any], p: dict[str, Any]):
        import trimesh
        from PIL import Image

        from app.geometry.parts import canonical_orientation, photo_parts
        ps = env.get("project")
        ref = self._reference_run(ps)
        mesh_path = ps.abs(ref.raw_output)
        image_path = ps.abs(ref.input_image)
        ctx.on_state("RUNNING", f"Mesures sur le maillage IA ({ref.run_id})")
        mesh = trimesh.load(mesh_path, force="mesh", process=False)
        samples, _ = trimesh.sample.sample_surface(mesh, 2_500_000, seed=4)
        rgba = Image.open(image_path).convert("RGBA")
        alpha = np.asarray(rgba)[:, :, 3] > 127
        read = {"selection": f"image d'entrée du run IA de référence {ref.run_id} (même image que le maillage)",
                "fichier_projet": ref.input_image, **image_identity(image_path),
                "masque": {"methode": "alpha", "seuil_alpha": 127}}
        # orientation déduite du maillage (les générateurs n'ont pas la même convention) : debout, face à +Z
        rot, iou = canonical_orientation(samples, alpha)
        if p.get("flip_front"):
            rot = np.diag([-1.0, 1.0, -1.0]) @ rot      # demi-tour : la face devient le dos
        verts = np.asarray(mesh.vertices) @ rot.T
        samples = samples @ rot.T
        prompts = parse_prompts(p["parts_prompt"])
        masks = self._sam_masks(rgba, prompts, ctx, env) if prompts else {}
        parts, meta = photo_parts(verts, samples, alpha, masks, tol_px=float(p["tolerance_px"]),
                                  angle_deg=float(p["straighten_deg"]))
        meta.update({"reference_run": ref.run_id, "prompts": prompts, "orientation": rot.tolist(),
                     "silhouette_iou": round(iou, 3), "yaw_deg": 0.0, "image_lue": read})
        return parts, meta

    @staticmethod
    def _reference_run(ps):
        if ps is None:
            raise L3DError(ErrorCategory.CONFIGURATION_ERROR, "Projet indisponible pour le mode photo.")
        runs = [r for r in reversed(ps.project.visible_runs())
                if r.backend_id in AI_BACKENDS and r.status == "COMPLETED" and r.raw_output and r.input_image
                and ps.abs(r.raw_output).exists()]
        sel = ps.project.selected_run_id
        chosen = next((r for r in runs if r.run_id == sel), runs[0] if runs else None)
        if chosen is None:
            raise L3DError(ErrorCategory.CONFIGURATION_ERROR,
                           "Mode photo : aucun maillage IA terminé dans ce projet.",
                           suggestion="Générez d'abord l'objet avec TRELLIS.2 (ou Pixal3D), puis relancez la CAO "
                                      "en mode photo ; ou utilisez une planche de pièces.")
        return chosen

    def _sam_masks(self, rgba, prompts: list[str], ctx: GenerationContext, env: dict[str, Any]) -> dict[str, np.ndarray]:
        from PIL import Image
        client = env["comfy"]
        flat = Image.new("RGB", rgba.size, (255, 255, 255))
        flat.paste(rgba, mask=rgba.split()[3])
        src = ctx.run_dir / "sam_input.png"
        flat.save(src)
        name = client.upload_image(src, "local3d/parts")
        base, _ = load_template("workflows/sam3_parts_v1.api.json")
        masks: dict[str, np.ndarray] = {}
        mask_dir = ctx.run_dir / "masks"
        for prompt in prompts:
            label = prompt.split(":")[0].strip().replace(" ", "_")
            ctx.on_state("RUNNING", f"Repérage des pièces : {prompt}")
            wf = inject(base, {"L3D_INPUT_IMAGE.image": name, "L3D_SAM_PROMPT.text": prompt,
                               "L3D_OUTPUT.filename_prefix": f"local3d/parts/{label}"})
            pid = client.submit(wf)
            res = client.wait(pid, cancel=ctx.cancel if isinstance(ctx.cancel, threading.Event) else threading.Event())
            for i, o in enumerate(x for x in res.outputs if x["filename"].lower().endswith(".png")):
                dst = client.download(o, mask_dir / f"{label}_{i + 1}.png")
                m = np.asarray(Image.open(dst).convert("L").resize(rgba.size)) > 127
                if m.sum() > 10:
                    masks[f"{label}_{i + 1}"] = m
        return masks


def image_identity(path: Path) -> dict[str, Any]:
    """Empreinte et dimensions du fichier réellement lu."""
    from PIL import Image
    with Image.open(path) as im:
        size, mode = im.size, im.mode
    return {"fichier": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "dimensions_px": list(size), "mode": mode}


def complexity(parts: list) -> dict[str, int]:
    """Volume de travail de la construction (avant OpenCascade)."""
    cuts = [len(pt.cuts) for pt in parts]
    verts = [len(pt.profile.points) for pt in parts] + [len(c.profile.points) for pt in parts for c in pt.cuts]
    return {"pieces": len(parts), "decoupes": sum(cuts), "decoupes_max_piece": max(cuts, default=0),
            "sommets_contour": max(verts, default=0)}


def adequacy_warnings(meta: dict[str, Any]) -> list[str]:
    """Indices que l'image ne se prête pas au mode planche : avertissements, jamais un verdict."""
    out = []
    m, z = meta.get("masque", {}), meta.get("zones", {})
    if m.get("bords_touches", 0) > BORDER_TOUCH_WARN:
        out.append(f"Le premier plan touche les bords de l'image ({m['bords_touches']:.0%} des pixels de bord) : "
                   "fond non uni ou objet coupé ?")
    if z.get("trop_petites", 0) > DUST_ZONES_WARN:
        out.append(f"{z['trop_petites']} zones trop petites ignorées : la texture ou l'éclairage du fond est "
                   "peut-être pris pour des pièces.")
    if m.get("methode") == "ecart_fond" and max(m.get("dispersion_bords") or [0]) > BORDER_SPREAD_WARN:
        out.append("Bords de l'image de couleur irrégulière : le masque par écart à la couleur des bords (sans "
                   "alpha) peut souder une partie du fond aux pièces.")
    return out
