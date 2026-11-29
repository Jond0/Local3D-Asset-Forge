"""Étape 2 (« Formes CAO… », reprise du prototype gelé) — approximation d'une région par une forme simple (ellipse, rectangle, rectangle arrondi) ou contour libre.

Chaque candidate est notée par son IoU (intersection / union) avec la région en pixels ; tous les scores sont
renvoyés. La primitive la mieux notée est retenue si IoU ≥ PRIMITIVE_MIN_IOU, sinon un contour libre (polygone
simplifié). Aucune connaissance de l'objet : seulement la géométrie du masque.
"""
from __future__ import annotations

import math

import numpy as np
from skimage import draw, measure

from app.geometry import primitives as M

PRIMITIVE_MIN_IOU = 0.90
SIMPLER_MARGIN = 0.002    # à ±0,2 % d'IoU près, la forme la plus simple l'emporte (rectangle vif avant arrondi)
SNAP_ANGLE_DEG = 2.0      # angle ramené à 0 / 90° s'il en est plus proche
CIRCLE_REL = 0.03         # demi-axes à 3 % près → cercle


def raster(g: dict, shape: tuple[int, int], off: tuple[int, int]) -> np.ndarray:
    p = M.outline(g, 128)
    rr, cc = draw.polygon(p[:, 1] - off[0], p[:, 0] - off[1], shape)
    m = np.zeros(shape, bool)
    m[rr, cc] = True
    return m


def iou(g: dict, mask: np.ndarray, off: tuple[int, int]) -> float:
    m = raster(g, mask.shape, off)
    u = (m | mask).sum()
    return float((m & mask).sum() / u) if u else 0.0


def _snap(angle: float) -> float:
    a = (angle + 90.0) % 180.0 - 90.0
    for target in (-90.0, 0.0, 90.0):
        if abs(a - target) < SNAP_ANGLE_DEG:
            return 0.0 if target == 0.0 else 90.0
    return a


def fit(mask: np.ndarray, off: tuple[int, int] = (0, 0)) -> dict:
    """mask : région (booléen) dans une fenêtre dont le coin haut-gauche est `off` = (ligne, colonne) dans l'image.
    Renvoie {retenue, geometrie, candidates: {nom: {geometrie, iou}}, raison}."""
    pad = 4
    m = np.pad(mask, pad)
    off2 = (off[0] - pad, off[1] - pad)
    props = measure.regionprops(m.astype(np.uint8))[0]
    r0, c0 = props.centroid
    cx, cy = c0 + off2[1], r0 + off2[0]
    o = props.orientation                       # angle (rad) entre l'axe des lignes et le grand axe
    angle = math.degrees(math.atan2(math.cos(o), math.sin(o)))   # repère image (x droite, y bas)
    a, b = props.axis_major_length / 2, props.axis_minor_length / 2
    cands = {}
    ell = {"type": "ellipse", "centre": [cx, cy], "rx": max(a, 0.5), "ry": max(b, 0.5), "angle": _snap(angle)}
    if a > 0 and abs(a - b) / a < CIRCLE_REL:
        ell.update(rx=(a + b) / 2, ry=(a + b) / 2, angle=0.0)
    cands["ellipse"] = ell
    ys, xs = np.nonzero(m)
    xs, ys = xs + off2[1], ys + off2[0]
    for name, ang in (("rectangle", _snap(angle)), ("rectangle_droit", 0.0)):
        t = math.radians(ang)
        u = (xs - cx) * math.cos(t) + (ys - cy) * math.sin(t)
        v = -(xs - cx) * math.sin(t) + (ys - cy) * math.cos(t)
        u0, u1 = np.percentile(u, [0.2, 99.8])
        v0, v1 = np.percentile(v, [0.2, 99.8])
        w, h = u1 - u0 + 1, v1 - v0 + 1
        mu, mv = (u0 + u1) / 2, (v0 + v1) / 2
        ccx, ccy = cx + mu * math.cos(t) - mv * math.sin(t), cy + mu * math.sin(t) + mv * math.cos(t)
        cands[name] = {"type": "rectangle", "centre": [ccx, ccy], "largeur": w, "hauteur": h, "angle": ang,
                       "rayon_coin": 0.0}
        deficit = max(w * h - props.area, 0.0)
        r = min(math.sqrt(deficit / (4 - math.pi)), min(w, h) / 2)
        if r >= 1.0:
            cands[name + "_arrondi"] = {**cands[name], "rayon_coin": r}
    cands = {k: M.normalize_rectangle(g) for k, g in cands.items()}     # largeur = côté le plus horizontal
    scores = {k: {"geometrie": _rounded(g), "iou": round(iou(g, m, off2), 4)} for k, g in cands.items()}
    order = ["ellipse", "rectangle_droit", "rectangle", "rectangle_droit_arrondi", "rectangle_arrondi"]
    best = max(scores.values(), key=lambda s: s["iou"])["iou"]
    chosen = next(k for k in order if k in scores and scores[k]["iou"] >= best - SIMPLER_MARGIN)
    if scores[chosen]["iou"] >= PRIMITIVE_MIN_IOU:
        return {"retenue": chosen, "geometrie": scores[chosen]["geometrie"], "candidates": scores,
                "raison": f"meilleure forme simple (IoU {scores[chosen]['iou']:.3f} ≥ {PRIMITIVE_MIN_IOU})"}
    cs = measure.find_contours(np.pad(m, 1).astype(float), 0.5)
    c = max(cs, key=len) - 1
    tol = max(1.0, 0.01 * math.sqrt(props.area))
    poly = measure.approximate_polygon(c, tolerance=tol)[:-1]
    pts = [[round(float(x + off2[1]), 2), round(float(y + off2[0]), 2)] for y, x in poly]
    g = {"type": "contour", "points": pts}
    scores["contour"] = {"geometrie": g, "iou": round(iou(g, m, off2), 4)}
    return {"retenue": "contour", "geometrie": g, "candidates": scores,
            "raison": f"aucune forme simple suffisante (meilleure IoU {best:.3f} < {PRIMITIVE_MIN_IOU}) : contour libre "
                      f"simplifié à {tol:.1f} px"}


def _rounded(g: dict) -> dict:
    out = {}
    for k, v in g.items():
        if isinstance(v, float):
            out[k] = round(float(v), 3)
        elif isinstance(v, list):
            out[k] = [round(float(x), 3) for x in v]
        else:
            out[k] = v
    return out


def best_primitive(g: dict, kind: str) -> dict:
    """Remplace une géométrie (souvent un contour irrégulier) par la primitive `kind` (« ellipse » ou « rectangle »)
    ajustée sur sa surface. Utilisé par l'action manuelle « Remplacer par… »."""
    x0, y0, x1, y1 = M.bbox(g)
    off = (int(math.floor(y0)) - 2, int(math.floor(x0)) - 2)
    shape = (int(math.ceil(y1 - y0)) + 5, int(math.ceil(x1 - x0)) + 5)
    mask = raster(g, shape, off)
    if not mask.any():
        raise ValueError("forme trop petite pour être remplacée")
    res = fit(mask, off)["candidates"]
    if kind == "ellipse":
        return res["ellipse"]["geometrie"]
    rects = {k: v for k, v in res.items() if k.startswith("rectangle")}
    return max(rects.values(), key=lambda s: s["iou"])["geometrie"]
