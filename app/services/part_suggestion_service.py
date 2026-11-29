"""Suggestions de pièces par Qwen3-VL 4B (local, ComfyUI) pour « Formes CAO… ».

L'IA reçoit l'image (ou une zone, ou un objet séparé) et répond par une liste JSON : nom, rôle, forme, boîte 0–1000.
Jamais de code, jamais de géométrie précise. Chaque boîte est ensuite recalée sur les pixels
(app.geometry.suggestions.snap). Le résultat ne contient que des PROPOSITIONS : l'éditeur les ajoute comme formes à
vérifier, au rôle à confirmer. Rien ne quitte la machine ; l'image du projet est lue, jamais modifiée.

Réglages issus des essais internes du 2026-10-19 :
- modèle 4B (le 8B n'améliore pas les rôles et sature une carte de 12 Go) ;
- définitions des rôles dans la question ; images de 768 à 1024 px ;
- planche de pièces sur fond uni : un appel par objet séparé géométriquement ;
- contrôle de réponse : décodage glouton (reproductible), puis UNE reprise à graine fixe avec pénalité de répétition
  si la réponse est illisible ou tourne en boucle ;
- « Retravailler » une zone déjà interrogée : graine différente (sinon la même réponse revient) et indication
  facultative de l'utilisateur.
"""
from __future__ import annotations

import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

import numpy as np
from PIL import Image

from app.core.errors import ErrorCategory, L3DError
from app.geometry import suggestions as S
from app.services import analysis_service as A

MODEL = A.MODEL_FILE
MAX_LENGTH = 1800
SCHEMA = """Answer ONLY with one JSON object, no markdown, using exactly these keys:
{
 "object": "short name of the object, in French",
 "cad_suitable": true if the object is manufactured or geometric and can be rebuilt from simple shapes, false if it
   is organic or sculpted (faces, animals, plants, ornaments),
 "parts": [
  {"name": "short name in French",
   "role": one of ["corps", "ouverture", "creux", "relief", "piece_separee", "decor"],
   "shape": one of ["rectangle", "rectangle_arrondi", "cercle", "ellipse", "oblong", "trapeze", "polygone", "revolution", "libre"],
   "bbox_2d": [x1, y1, x2, y2] as integers from 0 to 1000, relative to the image width and height,
   "confidence": number between 0 and 1}
 ]
}"""
ROLES = """Roles: "corps" = the main solid volume of an object; "ouverture" = a hole that goes THROUGH the object (you can
see the background or the inside through it); "creux" = a recessed area that does not go through (pocket, label
recess, screen set back); "relief" = something that protrudes from the surface (knob, button, rim, raised band);
"piece_separee" = a distinct object not attached to the main body; "decor" = printed text, logos, thin lines, texture."""
PROMPT_IMAGE = f"""You prepare a CAD reconstruction of the MAIN object in this image: each part will be modelled
separately with simple shapes, then assembled. List the distinct parts you can SEE.
{SCHEMA}
{ROLES}
Rules: the main body comes first; one entry per instance (two holes = two entries); at most 20 parts, largest first;
if several separate objects are shown, each one is a "piece_separee"."""
PROMPT_OBJECT = f"""This image is a crop around ONE object, for a CAD reconstruction with simple shapes. List the
distinct parts of this object you can SEE.
{SCHEMA}
{ROLES}
Rules: the body of the object comes first; one entry per instance; at most 15 parts, largest first; ignore other
objects cut by the border."""
PROMPT_ZONE = """This image is a zoomed ZONE of a {objet}, to be corrected in a CAD reconstruction with simple shapes.
List only the parts whose outline is visible INSIDE this zone.
{schema}
{roles}
Rules: do not list the surface that fills the whole zone; ignore parts mostly cut by the border; one entry per
instance; at most 8 parts, largest first."""
HINT = "\nIndication from the user (trust it): {hint}"
RETRY_RULES = """
Extra rules: never output two parts with the same or almost the same bbox_2d; never list lines of text, stripes or
printed areas one by one (one "decor" entry at most for a whole label); at most 12 parts."""
SAMPLING = {"sampling_mode": "on", "sampling_mode.temperature": 0.2, "sampling_mode.top_k": 20,
            "sampling_mode.top_p": 0.9, "sampling_mode.min_p": 0.05, "sampling_mode.repetition_penalty": 1.15}
VLM_MIN_SIDE, VLM_MAX_SIDE = 768, 1024


def _sampling(seed: int) -> dict:
    return {**SAMPLING, "sampling_mode.seed": int(seed)}


def vlm_image(im: Image.Image, box, folder: Path) -> tuple[Path, list[float]]:
    """Zone (pixels) → image envoyée à l'IA (côté long ramené entre 768 et 1024 px) ; renvoie aussi la zone exacte."""
    l, t, r, b = S.crop_rect(box, im.size)
    c = im.crop((l, t, r, b))
    long = max(c.size)
    s = VLM_MIN_SIDE / long if long < VLM_MIN_SIDE else (VLM_MAX_SIDE / long if long > VLM_MAX_SIDE else 1.0)
    if s != 1.0:
        c = c.resize((max(1, round(c.width * s)), max(1, round(c.height * s))), Image.LANCZOS)
    p = folder / f"l3d_ia_{uuid.uuid4().hex[:10]}.png"
    c.save(p)
    return p, [l - 0.5, t - 0.5, r - 0.5, b - 0.5]


def ask_checked(image: Path, prompt: str, comfy_url: str, project_id: str, cancel: threading.Event,
                seed: int = 0) -> tuple[dict, list[dict]]:
    """(réponse, essais) : glouton (seed 0) ou tirage à graine `seed` ; une reprise anti-boucles si nécessaire."""
    attempts = [("glouton", "", None)] if seed == 0 else [(f"tirage {seed}", "", _sampling(seed))]
    attempts.append(("reprise anti-boucles", RETRY_RULES, _sampling(seed + 1000)))
    log = []
    for mode, extra, sampling in attempts:
        t0 = time.perf_counter()
        text = A.ask_vlm(image, prompt + extra, comfy_url, project_id, cancel, MAX_LENGTH, False, sampling)
        try:
            data = A._extract_json(text)
            err = S.check_answer(data)
        except Exception as exc:
            data, err = {}, f"réponse illisible ({type(exc).__name__})"
        log.append({"mode": mode, "duree_s": round(time.perf_counter() - t0, 1), "erreur": err})
        if err is None:
            return data, log
    return {}, log


def suggest(image: Path, comfy_url: str, project_id: str, cancel: threading.Event, *, zone=None,
            objet: str | None = None, hint: str | None = None, seed: int = 0,
            progress: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Suggestions pour l'image entière (zone=None) ou une zone (pixels). Renvoie
    {modele, mode, objets_separes, requetes: [...], pieces: [{nom, role_ia, forme_ia, confiance, boite_px,
    geometrie, provenance, ajustement, requete}], objet, cao_possible, duree_s}."""
    t0 = time.perf_counter()
    say = progress or (lambda _m: None)
    im = Image.open(image)
    im.load()
    im = im.convert("RGB")
    rgb = np.asarray(im)
    size = im.size
    jobs = []
    if zone is not None:
        z = S.clamp_box(zone, size)
        if z[2] - z[0] < 4 or z[3] - z[1] < 4:
            raise L3DError(ErrorCategory.INPUT_IMAGE_ERROR, "Zone trop petite pour l'analyse IA.")
        what = objet or "objet"
        prompt = PROMPT_ZONE.format(objet=what, schema=SCHEMA, roles=ROLES) + (HINT.format(hint=hint) if hint else "")
        jobs.append(("zone", z, prompt))
        objects = []
    else:
        objects = S.separate_objects(rgb)
        if objects:
            jobs += [("objet", S.grow(b, 0.06, size), PROMPT_OBJECT) for b in objects]
        else:
            jobs.append(("image", [-0.5, -0.5, size[0] - 0.5, size[1] - 0.5], PROMPT_IMAGE))
    requests, parts = [], []
    first = {}
    with tempfile.TemporaryDirectory(prefix="local3d_ia_") as tmp:
        for i, (kind, box, prompt) in enumerate(jobs):
            if cancel.is_set():
                raise L3DError(ErrorCategory.CANCELLED, "Suggestions IA arrêtées.")
            say(f"{'Objet ' + str(i + 1) + '/' + str(len(jobs)) if kind == 'objet' else kind.capitalize()} : "
                "interrogation de l'IA…")
            img, exact = vlm_image(im, box, Path(tmp))
            data, log = ask_checked(img, prompt, comfy_url, project_id, cancel, seed)
            found = S.parse_parts(data, exact, size) if data else []
            requests.append({"type": kind, "zone_px": [round(v, 2) for v in exact], "essais": log,
                             "pieces": len(found), "objet": data.get("object") if data else None})
            for p in found:
                parts.append({**p, "requete": i})
            if data and not first:
                first = data
    say("Recalage des contours sur les pixels…")
    for p in parts:
        if cancel.is_set():
            raise L3DError(ErrorCategory.CANCELLED, "Suggestions IA arrêtées.")
        g, prov, info = S.snap(rgb, p["boite_px"], p["forme_ia"])
        p.update(geometrie=g, provenance=prov, ajustement=info)
    return {"modele": MODEL, "mode": "zone" if zone is not None else ("objets" if objects else "image"),
            "objets_separes": len(objects), "requetes": requests, "pieces": parts,
            "objet": first.get("object"), "cao_possible": first.get("cad_suitable"),
            "duree_s": round(time.perf_counter() - t0, 1)}


def free(comfy_url: str) -> None:
    """Libère la mémoire vidéo occupée par le modèle (≈ 5,5 Go), sans erreur si ComfyUI est absent."""
    from app.integrations.comfyui.client import ComfyClient
    try:
        c = ComfyClient(comfy_url)
        try:
            c.free_memory()
        finally:
            c.close()
    except Exception:
        pass
