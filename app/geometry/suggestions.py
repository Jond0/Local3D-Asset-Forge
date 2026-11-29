"""Suggestions de pièces par l'IA d'analyse (Qwen3-VL) pour « Formes CAO… » — partie géométrique, sans IA ni Qt.

L'IA ne fournit qu'une LISTE structurée (nom, rôle, forme, boîte 0–1000 relative à l'image qu'elle a vue), jamais du
code ni une géométrie précise (essai du 2026-10-19 : pièces bien repérées, boîtes approximatives, rôles incertains).
Ici :
- `parse_parts` : contrôle de la réponse (liste, boîtes valides, pas de boucle de doublons) et passage des boîtes en
  pixels de l'image source ;
- `snap` : recalage d'une boîte sur le contour fermé trouvé dans les pixels de la zone (Canny, comme l'analyse de la
  photo) puis ajustement d'une forme simple ; à défaut, forme simple inscrite dans la boîte, marquée approximative ;
- `separate_objects` : objets séparés sur fond uni (planche de pièces) pour interroger l'IA objet par objet ;
- `zone_around` : zone de travail autour d'une forme (« Retravailler ») ;
- `dedupe` : une suggestion qui recouvre une forme existante n'est pas ajoutée (elle est comptée).
Rien n'est validé ici : les suggestions deviennent des formes PROPOSÉES au rôle à confirmer (app.geometry.travail).
"""
from __future__ import annotations

import math

import numpy as np
from scipy import ndimage
from skimage import color, feature, morphology

from app.geometry import primitives as G
from app.geometry import shape_fit

ROLE_FROM_IA = {"corps": "volume_principal", "piece_separee": "volume_principal",
                "ouverture": "ouverture_traversante", "creux": "creux", "relief": "relief", "decor": "detail_ignore"}
ELLIPTIC = {"cercle", "ellipse"}
ROUNDED = {"rectangle_arrondi", "oblong"}
SNAP_MIN_IOU = 0.55          # boîte du contour trouvé / boîte de l'IA : en dessous, la boîte de l'IA est gardée
DUPLICATE_IOU = 0.6          # suggestion ≈ forme existante (boîtes) : non ajoutée
ZONE_FACTOR = 2.2            # « Retravailler » : zone = boîte de la forme × 2,2 (même règle que l'essai)
ZONE_MIN_PX = 48
OBJECT_MIN_REL = 0.003       # objet séparé : au moins 0,3 % de l'image et 5 px de côté
OBJECT_MAX = 16
OBJECT_MAX_SHARE = 0.5       # le plus grand objet d'une planche occupe au plus la moitié de la boîte d'ensemble
BG_TOLERANCE = 25            # écart (0..255) à la couleur du bord pour être « objet »
BG_UNIFORM_MAD = 12          # écart médian des pixels du bord : au-delà, fond non uni (pas de séparation)


def box_iou(a, b) -> float:
    ix = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    inter = ix * iy
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


# ---- réponse de l'IA ------------------------------------------------------------------------------------------------
def check_answer(data: dict) -> str | None:
    """None si la réponse est exploitable, sinon la raison (liste absente, boîte invalide, boucle de doublons)."""
    parts = data.get("parts") if isinstance(data, dict) else None
    if not isinstance(parts, list):
        return "pas de liste de pièces"
    boxes = [tuple(p.get("bbox_2d") or ()) if isinstance(p, dict) else () for p in parts]
    if any(len(b) != 4 or not all(isinstance(v, (int, float)) and -5 <= v <= 1005 for v in b) for b in boxes):
        return "boîte invalide"
    if len(boxes) >= 4 and len(set(boxes)) < 0.75 * len(boxes):
        return f"boucle de répétition ({len(boxes) - len(set(boxes))} doublons sur {len(boxes)})"
    return None


def parse_parts(data: dict, crop_box, image_size) -> list[dict]:
    """Pièces de la réponse → boîtes en pixels de l'image source (crop_box = zone montrée à l'IA, en pixels).
    Écarte les boîtes vides et les doublons exacts ; garde nom, rôle, forme et confiance tels que donnés."""
    x0, y0, x1, y1 = crop_box
    W, H = image_size
    out, seen = [], set()
    for p in data.get("parts", []):
        b = p.get("bbox_2d") if isinstance(p, dict) else None
        if not (isinstance(b, list) and len(b) == 4 and all(isinstance(v, (int, float)) for v in b)):
            continue
        key = tuple(round(v) for v in b)
        if key in seen:
            continue
        seen.add(key)
        bx = [x0 + min(b[0], b[2]) / 1000 * (x1 - x0), y0 + min(b[1], b[3]) / 1000 * (y1 - y0),
              x0 + max(b[0], b[2]) / 1000 * (x1 - x0), y0 + max(b[1], b[3]) / 1000 * (y1 - y0)]
        bx = [min(max(bx[0], -0.5), W - 0.5), min(max(bx[1], -0.5), H - 0.5),
              min(max(bx[2], -0.5), W - 0.5), min(max(bx[3], -0.5), H - 0.5)]
        if bx[2] - bx[0] < 2 or bx[3] - bx[1] < 2:
            continue
        role = p.get("role") if p.get("role") in ROLE_FROM_IA else None
        conf = p.get("confidence")
        out.append({"nom": str(p.get("name") or "")[:60], "role_ia": role, "forme_ia": str(p.get("shape") or ""),
                    "confiance": float(conf) if isinstance(conf, (int, float)) else None,
                    "boite_px": [round(v, 2) for v in bx]})
    return out


# ---- zones ----------------------------------------------------------------------------------------------------------
def zone_around(g: dict, image_size, k: float = ZONE_FACTOR, min_side: float = ZONE_MIN_PX) -> list[float]:
    x0, y0, x1, y1 = G.bbox(g)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    w, h = max((x1 - x0) * k, min_side), max((y1 - y0) * k, min_side)
    return clamp_box([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], image_size)


def clamp_box(box, image_size) -> list[float]:
    W, H = image_size
    x0, y0, x1, y1 = box
    return [max(-0.5, min(x0, x1)), max(-0.5, min(y0, y1)), min(W - 0.5, max(x0, x1)), min(H - 0.5, max(y0, y1))]


def crop_rect(box, image_size) -> tuple[int, int, int, int]:
    """Rectangle entier (gauche, haut, droite exclue, bas exclu) couvrant la zone, dans l'image."""
    W, H = image_size
    x0, y0, x1, y1 = box
    return (max(0, int(math.floor(x0 + 0.5))), max(0, int(math.floor(y0 + 0.5))),
            min(W, int(math.ceil(x1 + 0.5))), min(H, int(math.ceil(y1 + 0.5))))


def separate_objects(rgb: np.ndarray) -> list[list[float]]:
    """Objets séparés sur fond uni (couleur du bord) : boîtes (x0, y0, x1, y1) en pixels, les plus grands d'abord.
    Liste vide si le fond n'est pas uni ou s'il y a moins de deux objets (l'image est alors traitée d'un bloc)."""
    a = rgb.astype(int)
    border = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
    bg = np.median(border, axis=0)
    if np.median(np.abs(border - bg).max(axis=1)) > BG_UNIFORM_MAD:
        return []
    mask = ndimage.binary_fill_holes(np.abs(a - bg).max(axis=2) > BG_TOLERANCE)
    lab, _n = ndimage.label(mask)
    out = []
    for i, sl in enumerate(ndimage.find_objects(lab), 1):
        if sl is None:
            continue
        box = (sl[1].start, sl[0].start, sl[1].stop, sl[0].stop)
        area = int((lab[sl] == i).sum())
        if area >= OBJECT_MIN_REL * mask.size and min(box[2] - box[0], box[3] - box[1]) >= 5:
            out.append((area, [box[0] - 0.5, box[1] - 0.5, box[2] - 0.5, box[3] - 0.5]))
    out.sort(key=lambda t: -t[0])
    boxes = [b for _a, b in out]
    if len(boxes) < 2 or len(boxes) > OBJECT_MAX:
        return []
    # morceaux d'UN objet (objet clair sur fond clair, reflets) : boîtes qui se chevauchent, ou un morceau qui occupe
    # à lui seul plus de la moitié de la boîte d'ensemble → pas une planche de pièces
    if any(box_iou(a, b) > 0 or _inside(a, b) or _inside(b, a) for i, a in enumerate(boxes) for b in boxes[i + 1:]):
        return []
    ux0, uy0 = min(b[0] for b in boxes), min(b[1] for b in boxes)
    ux1, uy1 = max(b[2] for b in boxes), max(b[3] for b in boxes)
    big = max((b[2] - b[0]) * (b[3] - b[1]) for b in boxes)
    if big > OBJECT_MAX_SHARE * (ux1 - ux0) * (uy1 - uy0):
        return []
    return boxes


def _inside(a, b) -> bool:
    return a[0] >= b[0] and a[1] >= b[1] and a[2] <= b[2] and a[3] <= b[3]


def grow(box, pct: float, image_size) -> list[float]:
    x0, y0, x1, y1 = box
    dx, dy = (x1 - x0) * pct, (y1 - y0) * pct
    return clamp_box([x0 - dx, y0 - dy, x1 + dx, y1 + dy], image_size)


# ---- recalage sur les pixels -----------------------------------------------------------------------------------------
def from_box(box, shape_hint: str) -> dict:
    """Forme simple inscrite dans la boîte, selon la forme annoncée par l'IA (approximative)."""
    x0, y0, x1, y1 = box
    if shape_hint in ELLIPTIC:
        g = G.ellipse_from_box(x0, y0, x1, y1)
        if shape_hint == "cercle":
            r = min(g["rx"], g["ry"])
            g.update(rx=r, ry=r)
        return g
    g = G.rectangle_from_box(x0, y0, x1, y1)
    if shape_hint in ROUNDED:
        g["rayon_coin"] = min(g["largeur"], g["hauteur"]) / (2 if shape_hint == "oblong" else 6)
    return g


PRIMITIVE_HINTS = ELLIPTIC | ROUNDED | {"rectangle"}
COMPACT_MIN = 0.75           # même seuil que l'analyse de la photo : écarte croissants, anneaux et bandes
HINT_MIN_IOU = 0.8           # forme simple annoncée par l'IA : elle doit coller à la région trouvée


def _candidates(gray: np.ndarray, target) -> list[tuple[float, np.ndarray, tuple[int, int]]]:
    """Régions fermées par les bords d'une fenêtre (formes pleines, bord compris, et intérieurs regonflés) dont la
    boîte englobante recouvre la cible (IoU ≥ SNAP_MIN_IOU) : [(IoU, masque, décalage (ligne, colonne))]."""
    L = max(gray.shape)
    sigma = max(1.0, L / 250)
    r = max(1, int(round(L / 200)))
    edges = feature.canny(gray, sigma=sigma, low_threshold=0.02, high_threshold=0.05)
    thick = ndimage.binary_dilation(edges, morphology.disk(r))
    closed = ndimage.binary_fill_holes(thick)
    out = []
    for base, inner in ((closed, False), (closed & ~thick, True)):
        lab, _n = ndimage.label(base)
        for k, sl in enumerate(ndimage.find_objects(lab), 1):
            if sl is None:
                continue
            if inner:                                       # intérieur : regonflé de l'épaisseur du bord
                sl = (slice(max(sl[0].start - r - 1, 0), min(sl[0].stop + r + 1, gray.shape[0])),
                      slice(max(sl[1].start - r - 1, 0), min(sl[1].stop + r + 1, gray.shape[1])))
            rb = [sl[1].start - 0.5, sl[0].start - 0.5, sl[1].stop - 0.5, sl[0].stop - 0.5]
            v = box_iou(rb, target)
            if v < SNAP_MIN_IOU:
                continue
            m = lab[sl] == k
            if inner:
                m = ndimage.binary_fill_holes(ndimage.binary_dilation(m, morphology.disk(r)))
            if m.sum() < 12:
                continue
            solidity = m.sum() / max(int(morphology.convex_hull_image(m).sum()), 1)
            if solidity >= COMPACT_MIN:
                out.append((v, m, (sl[0].start, sl[1].start)))
    return sorted(out, key=lambda t: -t[0])


def snap(rgb: np.ndarray, box, shape_hint: str = "") -> tuple[dict, str, dict]:
    """Boîte de l'IA (pixels) → (géométrie, provenance, détail). Cherche, dans la boîte élargie, une région fermée par
    les bords, compacte, dont la boîte englobante recouvre celle de l'IA (IoU ≥ 0,55), et y ajuste une forme :
    - forme simple annoncée par l'IA (cercle, ellipse, rectangle, arrondi, oblong) : retenue seulement si elle colle à
      la région (IoU ≥ 0,8) ;
    - autre forme annoncée : meilleure forme simple, sinon contour libre (règle de l'analyse de la photo).
    Sinon : forme annoncée inscrite dans la boîte de l'IA, provenance « estimée » (approximative, à ajuster)."""
    H, W = rgb.shape[:2]
    x0, y0, x1, y1 = box
    m = 0.2 * max(x1 - x0, y1 - y0) + 4
    cx0, cy0, cx1, cy1 = crop_rect([x0 - m, y0 - m, x1 + m, y1 + m], (W, H))
    info = {"methode": "boite_ia", "iou_boite": None, "forme_retenue": None}
    if cx1 - cx0 >= 8 and cy1 - cy0 >= 8:
        win = rgb[cy0:cy1, cx0:cx1, :3].astype(float) / 255.0
        target = [x0 - cx0, y0 - cy0, x1 - cx0, y1 - cy0]
        for v, mask, (r0, c0) in _candidates(color.rgb2gray(win), target):
            fit = shape_fit.fit(mask, (cy0 + r0, cx0 + c0))
            cands = fit["candidates"]
            if shape_hint in PRIMITIVE_HINTS:
                elliptic = shape_hint in ELLIPTIC
                keys = [k for k in cands if k != "contour" and (k == "ellipse") == elliptic]
                k = max(keys, key=lambda k: cands[k]["iou"], default=None)
                if k is None or cands[k]["iou"] < HINT_MIN_IOU:
                    continue
                chosen = k
            else:
                chosen = fit["retenue"]
            info = {"methode": "contour_detecte", "iou_boite": round(float(v), 3), "forme_retenue": chosen,
                    "iou_forme": cands[chosen]["iou"]}
            return cands[chosen]["geometrie"], "derivee_des_pixels", info
    return from_box(box, shape_hint), "estimee", info


def dedupe(items: list[dict], formes: list[dict]) -> tuple[list[dict], list[dict]]:
    """(à ajouter, déjà présentes) : une suggestion dont la boîte recouvre (IoU > 0,6) une forme non exclue du travail,
    ou une suggestion déjà retenue, n'est pas ajoutée."""
    boxes = [(f["id"], G.bbox(f["geometrie"])) for f in formes if f.get("etat") != "exclue"]
    keep, dup = [], []
    for it in items:
        b = G.bbox(it["geometrie"])
        hit = next((fid for fid, fb in boxes if box_iou(b, fb) > DUPLICATE_IOU), None)
        if hit is None:
            hit = next((k["nom"] or "suggestion" for k in keep
                        if box_iou(b, G.bbox(k["geometrie"])) > DUPLICATE_IOU), None)
        if hit is None:
            keep.append(it)
        else:
            dup.append({**it, "deja": hit})
    return keep, dup
