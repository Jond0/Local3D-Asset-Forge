"""Primitives de l'éditeur « Formes CAO… » en PIXELS DE L'IMAGE SOURCE (x = colonne, y = ligne vers le bas, centres
des pixels aux coordonnées entières). Le zoom ou le déplacement de la vue ne touchent jamais ces valeurs.

Géométries (dictionnaires JSON) :
- ellipse   {type, centre [x, y], rx, ry, angle}       angle en degrés, de l'axe x vers l'axe y (image) ; cercle si rx = ry
- rectangle {type, centre [x, y], largeur, hauteur, angle, rayon_coin}
- contour   {type, points [[x, y], …]}                  contour libre (polygone)

Repris du prototype experiments/formes_simples (gelé) sans changement de comportement.
"""
from __future__ import annotations

import copy
import math

import numpy as np


def _polygon_area(p):
    from app.geometry.design import polygon_area
    return polygon_area(p)


def _points_in_polygon(pts, poly):
    from app.geometry.design import points_in_polygon
    return points_in_polygon(pts, poly)


def _segments_intersect(a, b, same=False):
    from app.geometry.design import segments_intersect
    return segments_intersect(a, b, same=same)


def outline(g: dict, n: int = 96) -> np.ndarray:
    """Sommets (x, y) en pixels du contour de la géométrie (ellipse et coins arrondis échantillonnés)."""
    t = g["type"]
    if t == "contour":
        return np.asarray(g["points"], float)
    cx, cy = g["centre"]
    a = math.radians(g.get("angle", 0.0))
    ca, sa = math.cos(a), math.sin(a)
    if t == "ellipse":
        s = np.linspace(0, 2 * np.pi, n, endpoint=False)
        u, v = g["rx"] * np.cos(s), g["ry"] * np.sin(s)
    elif t == "rectangle":
        w, h = g["largeur"] / 2, g["hauteur"] / 2
        r = min(max(g.get("rayon_coin", 0.0), 0.0), min(w, h))
        if r <= 1e-9:
            u, v = np.array([-w, w, w, -w]), np.array([-h, -h, h, h])
        else:
            k = max(4, n // 4)
            us, vs = [], []
            for (ox, oy, a0) in ((w - r, h - r, 0), (-(w - r), h - r, 90), (-(w - r), -(h - r), 180),
                                 (w - r, -(h - r), 270)):
                s = np.radians(np.linspace(a0, a0 + 90, k))
                us.append(ox + r * np.cos(s))
                vs.append(oy + r * np.sin(s))
            u, v = np.concatenate(us), np.concatenate(vs)
    else:
        raise ValueError(f"type de géométrie inconnu : {t}")
    return np.c_[cx + u * ca - v * sa, cy + u * sa + v * ca]


def area(g: dict) -> float:
    if g["type"] == "ellipse":
        return math.pi * g["rx"] * g["ry"]
    if g["type"] == "rectangle":
        r = min(g.get("rayon_coin", 0.0), g["largeur"] / 2, g["hauteur"] / 2)
        return g["largeur"] * g["hauteur"] - (4 - math.pi) * r * r
    return _polygon_area(outline(g))


def bbox(g: dict) -> tuple[float, float, float, float]:
    p = outline(g, 192)
    return float(p[:, 0].min()), float(p[:, 1].min()), float(p[:, 0].max()), float(p[:, 1].max())


def centre_of(g: dict) -> tuple[float, float]:
    if g["type"] == "contour":
        p = outline(g)
        return float(p[:, 0].mean()), float(p[:, 1].mean())
    return float(g["centre"][0]), float(g["centre"][1])


def contains(g: dict, x: float, y: float) -> bool:
    return bool(_points_in_polygon(np.array([[x, y]]), outline(g, 128))[0])


def translated(g: dict, dx: float, dy: float) -> dict:
    g = copy.deepcopy(g)
    if g["type"] == "contour":
        g["points"] = [[px + dx, py + dy] for px, py in g["points"]]
    else:
        g["centre"] = [g["centre"][0] + dx, g["centre"][1] + dy]
    return g


def mirrored(g: dict, axis_x: float) -> dict:
    """Symétrique par rapport à la verticale x = axis_x (pixels)."""
    g = copy.deepcopy(g)
    if g["type"] == "contour":
        g["points"] = [[2 * axis_x - px, py] for px, py in reversed(g["points"])]
    else:
        g["centre"] = [2 * axis_x - g["centre"][0], g["centre"][1]]
        g["angle"] = -g.get("angle", 0.0)
    return g


def _local(g: dict, x: float, y: float) -> tuple[float, float]:
    a = math.radians(g.get("angle", 0.0))
    dx, dy = x - g["centre"][0], y - g["centre"][1]
    return dx * math.cos(a) + dy * math.sin(a), -dx * math.sin(a) + dy * math.cos(a)


def _world(g: dict, u: float, v: float) -> tuple[float, float]:
    a = math.radians(g.get("angle", 0.0))
    return g["centre"][0] + u * math.cos(a) - v * math.sin(a), g["centre"][1] + u * math.sin(a) + v * math.cos(a)


def handles(g: dict) -> dict[str, tuple[float, float]]:
    """Poignées de manipulation (pixels) : centre ; axes de l'ellipse ; coins et rotation du rectangle."""
    if g["type"] == "contour":
        return {"centre": centre_of(g)}
    out = {"centre": (float(g["centre"][0]), float(g["centre"][1]))}
    if g["type"] == "ellipse":
        out["axe_a"] = _world(g, g["rx"], 0)
        out["axe_b"] = _world(g, 0, g["ry"])
    else:
        w, h = g["largeur"] / 2, g["hauteur"] / 2
        for name, (su, sv) in {"coin_hg": (-1, -1), "coin_hd": (1, -1), "coin_bd": (1, 1), "coin_bg": (-1, 1)}.items():
            out[name] = _world(g, su * w, sv * h)
        out["rotation"] = _world(g, 0, -h - max(12.0, 0.25 * h))
    return out


MIN_SIZE = 1.0   # px


def drag_handle(g: dict, name: str, x: float, y: float) -> dict:
    """Nouvelle géométrie quand la poignée `name` est amenée au point (x, y) de l'image."""
    g = copy.deepcopy(g)
    if name == "centre":
        cx, cy = centre_of(g)
        return translated(g, x - cx, y - cy)
    if g["type"] == "ellipse":
        if name == "axe_a":
            dx, dy = x - g["centre"][0], y - g["centre"][1]
            g["rx"] = max(math.hypot(dx, dy), MIN_SIZE)
            g["angle"] = math.degrees(math.atan2(dy, dx))
        elif name == "axe_b":
            g["ry"] = max(abs(_local(g, x, y)[1]), MIN_SIZE)
        return g
    if g["type"] == "rectangle":
        if name == "rotation":
            dx, dy = x - g["centre"][0], y - g["centre"][1]
            g["angle"] = math.degrees(math.atan2(dy, dx)) + 90.0
            return g
        opposite = {"coin_hg": "coin_bd", "coin_hd": "coin_bg", "coin_bd": "coin_hg", "coin_bg": "coin_hd"}[name]
        fx, fy = handles(g)[opposite]
        fu, fv = _local(g, fx, fy)
        mu, mv = _local(g, x, y)
        w, h = max(abs(mu - fu), MIN_SIZE), max(abs(mv - fv), MIN_SIZE)
        cu, cv = (mu + fu) / 2, (mv + fv) / 2
        g["centre"] = list(_world(g, cu, cv))
        g["largeur"], g["hauteur"] = w, h
        g["rayon_coin"] = min(g.get("rayon_coin", 0.0), w / 2, h / 2)
    return g


def normalize_rectangle(g: dict) -> dict:
    """Même rectangle, angle ramené dans ]−45°, 45°] (largeur et hauteur échangées par quart de tour) : la
    « largeur » est toujours le côté le plus proche de l'horizontale de l'image."""
    if g.get("type") != "rectangle":
        return g
    g = dict(g)
    a = g.get("angle", 0.0) % 180.0                     # un rectangle est invariant par demi-tour
    if a > 135.0:
        a -= 180.0
    elif a > 45.0:                                       # quart de tour : largeur et hauteur échangées
        a -= 90.0
        g["largeur"], g["hauteur"] = g["hauteur"], g["largeur"]
    g["angle"] = 0.0 if abs(a) < 1e-9 else a
    return g


def ellipse_from_box(x0, y0, x1, y1) -> dict:
    return {"type": "ellipse", "centre": [(x0 + x1) / 2, (y0 + y1) / 2], "rx": max(abs(x1 - x0) / 2, MIN_SIZE),
            "ry": max(abs(y1 - y0) / 2, MIN_SIZE), "angle": 0.0}


def rectangle_from_box(x0, y0, x1, y1) -> dict:
    return {"type": "rectangle", "centre": [(x0 + x1) / 2, (y0 + y1) / 2], "largeur": max(abs(x1 - x0), MIN_SIZE),
            "hauteur": max(abs(y1 - y0), MIN_SIZE), "angle": 0.0, "rayon_coin": 0.0}


def geometry_issues(g: dict) -> list[str]:
    t = g.get("type")
    if t == "ellipse":
        bad = [] if g.get("rx", 0) > 0 and g.get("ry", 0) > 0 else ["demi-axe ≤ 0"]
    elif t == "rectangle":
        bad = [] if g.get("largeur", 0) > 0 and g.get("hauteur", 0) > 0 else ["côté ≤ 0"]
        if g.get("rayon_coin", 0) < 0 or g.get("rayon_coin", 0) > min(g.get("largeur", 0), g.get("hauteur", 0)) / 2 + 1e-9:
            bad.append("rayon de coin hors de [0, demi-petit côté]")
    elif t == "contour":
        pts = np.asarray(g.get("points", []), float)
        if len(pts) < 3:
            return ["contour de moins de 3 sommets"]
        bad = ["le contour se recoupe"] if _segments_intersect(pts, pts, same=True) else []
    else:
        return [f"type inconnu : {t}"]
    vals = [v for k, v in g.items() if isinstance(v, (int, float))] + \
        [c for p in ([g["centre"]] if "centre" in g else g.get("points", [])) for c in p]
    if not all(math.isfinite(v) for v in vals):
        bad.append("valeur non finie")
    if not bad and area(g) <= 1e-6:
        bad.append("aire nulle")
    return bad
