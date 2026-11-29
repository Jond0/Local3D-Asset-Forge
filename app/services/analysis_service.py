"""Analyse de l'image par un modèle vision-langage local (Qwen3-VL 4B, Apache-2.0, natif ComfyUI).

But : comprendre CE QUI EST REPRÉSENTÉ avant de générer, pour choisir le bon générateur, les bons réglages
et la symétrie. Réponse demandée en JSON strict ; l'application en déduit des recommandations concrètes.
Rien ne quitte la machine."""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path
from typing import Any

from app.backends.comfy_workflow import inject, load_template, node_by_title
from app.core.errors import ErrorCategory, L3DError
from app.core.logging import LOG
from app.integrations.comfyui.client import ComfyClient, combo_choices

WORKFLOW = "workflows/analyze_v1.api.json"
MODEL_FILE = "qwen3vl_4b_fp8_scaled.safetensors"

PROMPT = """You analyse a reference image that will be turned into a 3D model. Look carefully at the main object.
Answer ONLY with one JSON object, no markdown, no comment, using exactly these keys:
{
 "object": "short name of the main object, in French",
 "description": "one sentence in French describing its shape and notable details",
 "category": one of ["ornement", "relief", "statue", "personnage", "animal", "vegetal", "meuble", "mecanique", "vehicule", "architecture", "contenant", "bijou", "autre"],
 "form": "relief" if it is a low/high relief or a mostly flat decorative piece meant to be seen from the front (ornament, medallion, moulding, carving on a panel), otherwise "ronde_bosse" (free-standing object seen from all sides),
 "symmetry": one of ["aucune", "bilaterale", "radiale"],
 "symmetry_axis": "vertical" or "horizontal" or null,
 "thin_parts": true if it has thin elements (stems, rods, legs, wires, fine curls) else false,
 "thin_parts_detail": "which parts are thin, in French, or empty",
 "view": one of ["face", "trois_quarts", "profil", "dessus", "dessous"],
 "background": one of ["transparent", "uni", "complexe"],
 "multiple_objects": true or false,
 "material": "main material in French (pierre, bois, métal, plâtre, plastique, tissu...)",
 "occluded_or_cut": true if parts of the object are hidden or cut by the frame else false,
 "confidence": number between 0 and 1
}"""

CATEGORY_PRESET = {
    "ornement": "ornement_relief", "relief": "ornement_relief", "statue": "organique_sculpture",
    "personnage": "organique_sculpture", "animal": "organique_sculpture", "vegetal": "organique_sculpture",
    "meuble": "objet_dur", "mecanique": "objet_dur", "vehicule": "objet_dur", "architecture": "objet_dur",
    "contenant": "objet_dur", "bijou": "objet_dur",
}


def preset_label(preset_id: str) -> str:
    from app.services import preset_service
    return preset_service.load_presets().get(preset_id, {}).get("label", preset_id)


def is_available(client: ComfyClient) -> tuple[bool, str]:
    info = client.object_info("CLIPLoader")
    if MODEL_FILE not in combo_choices(info, "clip_name"):
        return False, f"{MODEL_FILE} absent de ComfyUI/models/text_encoders"
    if not client.object_info("TextGenerate"):
        return False, "nœud TextGenerate absent (ComfyUI trop ancien)"
    return True, "Qwen3-VL disponible"


def _extract_json(text: str) -> dict[str, Any]:
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        raise ValueError("pas de JSON dans la réponse")
    raw = m.group(0)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return json.loads(re.sub(r",\s*([}\]])", r"\1", raw.replace("'", '"')))   # tolère virgules finales


def recommend(a: dict[str, Any]) -> dict[str, Any]:
    """Recommandations concrètes déduites de l'analyse (jamais appliquées sans clic de l'utilisateur)."""
    form = a.get("form")
    preset = "ornement_relief" if form == "relief" else CATEGORY_PRESET.get(a.get("category", ""), "organique_sculpture")
    if form == "ronde_bosse" and preset == "ornement_relief":
        preset = "ornement_volutes"
    notes: list[str] = []
    params: dict[str, Any] = {}
    mesh: dict[str, Any] = {}
    if form == "relief":
        notes.append("Relief détecté : « Relief depuis l'image » reproduit la face visible au pixel près.")
        mesh["flat_back"] = False
    else:
        notes.append("Objet en ronde-bosse : génération 3D complète (TRELLIS.2), ou multi-vues si vous avez d'autres photos.")
        notes.append("Pour un arrière fidèle, essayez le mode « Avancé » : il dessine le dos de l'objet.")
    if a.get("thin_parts") and form != "relief":   # le relief suit déjà l'image au pixel près
        params["target_resolution"] = 1536
        notes.append(f"Parties fines ({a.get('thin_parts_detail') or 'détails fins'}) : résolution 1536 recommandée.")
    sym = a.get("symmetry")
    if sym == "bilaterale" and a.get("symmetry_axis") in ("vertical", None) and a.get("view") in ("face", None):
        mesh["symmetrize"] = "x"
        notes.append("Symétrie gauche / droite : le modèle peut être symétrisé (la meilleure moitié est conservée).")
    elif sym == "radiale":
        notes.append("Symétrie radiale (objet de révolution) : vérifiez la rondeur du résultat.")
    if a.get("view") in ("trois_quarts", "profil"):
        notes.append("Vue de trois-quarts / profil : bonne lecture du volume pour TRELLIS.2.")
    if a.get("background") == "complexe":
        notes.append("Fond complexe : utilisez le détourage IA (onglet Détourage).")
    if a.get("multiple_objects"):
        notes.append("Plusieurs objets : recadrez sur l'objet voulu (tracez un rectangle sur l'original).")
    if a.get("occluded_or_cut"):
        notes.append("Objet masqué ou coupé : la partie invisible sera inventée ; une autre photo est préférable.")
    return {"preset": preset, "params": params, "mesh": mesh, "notes": notes}


def ask_vlm(image: Path, prompt: str, comfy_url: str, project_id: str, cancel: threading.Event | None = None,
            max_length: int = 700, free: bool = True, sampling: dict[str, Any] | None = None) -> str:
    """Pose une question à Qwen3-VL sur une image ; renvoie le texte brut de la réponse.
    sampling : None = décodage glouton du modèle de workflow (reproductible) ; sinon entrées du tirage du nœud
    TextGenerate (« sampling_mode »: « on », « sampling_mode.temperature »…, graine fixe pour rester reproductible)."""
    client = ComfyClient(comfy_url)
    try:
        ok, detail = is_available(client)
        if not ok:
            raise L3DError(ErrorCategory.MODEL_MISSING, "Analyse IA indisponible.", cause=detail,
                           suggestion="Placez qwen3vl_4b_fp8_scaled.safetensors dans ComfyUI/models/text_encoders "
                                      "(voir docs/installation.md).")
        template, _ = load_template(WORKFLOW)
        ref = client.upload_image(image, subfolder=f"local3d/{project_id[:8]}")
        wf = inject(template, {"L3D_INPUT_IMAGE.image": ref, "L3D_ANALYZE.prompt": prompt,
                               "L3D_ANALYZE.max_length": max_length})
        if sampling:
            node_by_title(wf, "L3D_ANALYZE")["inputs"].update(sampling)   # entrées dynamiques : pas dans le modèle
        pid = client.submit(wf)
        res = client.wait(pid, timeout_s=300, cancel=cancel or threading.Event())
        if free:
            client.free_memory()   # libère les ~5 Go de Qwen3-VL avant la génération 3D
    finally:
        client.close()
    texts = [t for out in res.history.get("outputs", {}).values() for t in out.get("text", []) if isinstance(t, str)]
    if not texts:
        raise L3DError(ErrorCategory.OUTPUT_FILE_MISSING, "Le modèle d'analyse n'a rien répondu.")
    return texts[0]


def ask_vlm_json(image: Path, prompt: str, comfy_url: str, project_id: str, cancel: threading.Event | None = None,
                 max_length: int = 700, free: bool = True, sampling: dict[str, Any] | None = None) -> dict[str, Any]:
    text = ask_vlm(image, prompt, comfy_url, project_id, cancel, max_length, free, sampling)
    try:
        data = _extract_json(text)
    except (ValueError, json.JSONDecodeError) as exc:
        raise L3DError(ErrorCategory.COMFYUI_API_ERROR, "Réponse d'analyse illisible.", original=text[:2000]) from exc
    data["raw_text"] = text[:4000]
    return data


def analyze(image: Path, comfy_url: str, project_id: str, cancel: threading.Event | None = None) -> dict[str, Any]:
    data = ask_vlm_json(image, PROMPT, comfy_url, project_id, cancel)
    data["recommendation"] = recommend(data)
    LOG.info("analysis", "image_analyzed", channel="comfyui",
             data={k: data.get(k) for k in ("object", "category", "form", "symmetry", "confidence")})
    return data
