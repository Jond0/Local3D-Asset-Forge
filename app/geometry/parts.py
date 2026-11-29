"""Pièces d'un objet manufacturé décrites en profils 2D + plages de profondeur (sans dépendance CAO).

Représentation : chaque pièce = profil (polygone redressé ou cercle exact) extrudé entre deux profondeurs, avec
perçages et poches. Repère : x vers la droite, y vers le haut (comme l'image), z vers l'observateur (glTF).
Deux sources :
- planche de pièces (fond uni ou transparent, pièces séparées, vue à plat) → une pièce par zone connexe ;
- photo + maillage IA + masques de pièces (SAM) → coque + pièces, profondeurs MESURÉES sur le maillage.
Tout est vectorisé (numpy / scipy / scikit-image) ; la construction des solides est dans `app.geometry.cad`.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage
from skimage import measure

Point = tuple[float, float]


@dataclass
class Profile:
    """Contour fermé : polygone (sommets), cercle exact, ellipse exacte ou rectangle (coins arrondis) exact."""
    points: list[Point] = field(default_factory=list)
    circle: tuple[float, float, float] | None = None   # (cx, cy, r)
    ellipse: tuple[float, float, float, float, float] | None = None       # (cx, cy, rx, ry, angle °)
    rect: tuple[float, float, float, float, float, float] | None = None   # (cx, cy, largeur, hauteur, angle °, rayon)


@dataclass
class Cut:
    """Enlèvement de matière : perçage (traversant) ou poche (entre z0 et z1)."""
    profile: Profile
    z0: float | None = None   # None = traversant
    z1: float | None = None


@dataclass
class PartSpec:
    name: str
    profile: Profile
    z0: float
    z1: float
    cuts: list[Cut] = field(default_factory=list)
    kind: str = ""
    adds: list[Cut] = field(default_factory=list)   # reliefs : ajoutés (fusionnés) avant les découpes


# ---- contours ---------------------------------------------------------------------------------------------------
def straighten(poly: np.ndarray, angle_deg: float = 4.0) -> np.ndarray:
    """Aligne les segments quasi horizontaux / verticaux (± angle_deg) : lignes droites, angles droits nets.
    poly : sommets (ligne, colonne), fermé (dernier = premier)."""
    p = poly.astype(float).copy()
    for i in range(len(p) - 1):
        (y0, x0), (y1, x1) = p[i], p[i + 1]
        ang = math.degrees(math.atan2(y1 - y0, x1 - x0)) % 180
        if min(ang, 180 - ang) < angle_deg:
            p[i + 1, 0] = y0
        elif abs(ang - 90) < angle_deg:
            p[i + 1, 1] = x0
    p[-1] = p[0]
    return p


def fit_circle(contour: np.ndarray, max_rel_dev: float = 0.04) -> tuple[float, float, float] | None:
    """(ligne, colonne, rayon) si le contour est rond (écart radial relatif < max_rel_dev).

    Le contour est d'abord ré-échantillonné uniformément le long de son tracé : quelques sommets équidistants du
    centre (les 4 coins d'un carré) ne suffisent pas à faire un cercle."""
    closed = np.vstack([contour, contour[:1]])
    seg = np.linalg.norm(np.diff(closed, axis=0), axis=1)
    if len(contour) < 3 or seg.sum() == 0:
        return None
    s = np.r_[0, np.cumsum(seg)]
    t = np.linspace(0, s[-1], 256, endpoint=False)
    pts = np.c_[np.interp(t, s, closed[:, 0]), np.interp(t, s, closed[:, 1])]
    c = pts.mean(axis=0)
    r = np.linalg.norm(pts - c, axis=1)
    return (float(c[0]), float(c[1]), float(r.mean())) if r.mean() > 0 and r.std() / r.mean() < max_rel_dev else None


def _outer_contour(mask: np.ndarray) -> np.ndarray:
    cs = measure.find_contours(np.pad(mask, 2).astype(float), 0.5)
    return max(cs, key=len) - 2


def _profile(contour: np.ndarray, to_xy, tol_px: float, angle_deg: float, scale: float) -> Profile | None:
    circ = fit_circle(contour)
    if circ:
        cy, cx, r = circ
        x, y = to_xy(np.array([[cy, cx]]))[0]
        return Profile(circle=(x, y, r * scale))
    poly = straighten(measure.approximate_polygon(contour, tolerance=tol_px), angle_deg)
    pts = to_xy(poly[:-1])
    # supprime les sommets confondus créés par le redressement
    keep = [pts[0]] + [p for a, p in zip(pts, pts[1:]) if math.dist(a, p) > 1e-9]
    return Profile(points=[(float(x), float(y)) for x, y in keep]) if len(keep) >= 3 else None


ALPHA_MIN_TRANSPARENT = 0.02   # part de pixels transparents à partir de laquelle l'alpha fait foi
ALPHA_THRESHOLD = 127          # pixel retenu si alpha > seuil
BG_DISTANCE = 40               # sinon : pixel retenu si |R−r|+|V−v|+|B−b| > seuil (couleur médiane des bords)
CLOSING_ITERATIONS = 2         # fermeture morphologique du premier plan (planche)
HOLE_MIN_PX = 60               # fond enfermé plus petit : ignoré (pas de perçage)


def mask_method(image: Path) -> str:
    """« alpha » ou « ecart_fond » : règle de premier plan qu'appliquera foreground() (lecture seule, rapide)."""
    im = Image.open(image)
    if im.mode in ("RGBA", "LA") or "transparency" in im.info:
        a = np.asarray(im.convert("RGBA"))[:, :, 3]
        if (a < 128).mean() > ALPHA_MIN_TRANSPARENT:
            return "alpha"
    return "ecart_fond"


def foreground_info(image: Path) -> tuple[np.ndarray, dict]:
    """Premier plan + description du traitement réellement appliqué (enregistrée dans le run)."""
    im = Image.open(image)
    if im.mode in ("RGBA", "LA") or "transparency" in im.info:
        a = np.asarray(im.convert("RGBA"))[:, :, 3]
        transparent = float((a < 128).mean())
        if transparent > ALPHA_MIN_TRANSPARENT:
            return a > ALPHA_THRESHOLD, {"methode": "alpha", "seuil_alpha": ALPHA_THRESHOLD,
                                         "part_transparente": round(transparent, 4)}
    rgb = np.asarray(im.convert("RGB")).astype(np.int16)
    border = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]])
    bg = np.median(border, axis=0)
    mask = np.abs(rgb - bg).sum(axis=2) > BG_DISTANCE
    return mask, {"methode": "ecart_fond", "couleur_fond_rgb": [int(x) for x in bg], "seuil_ecart": BG_DISTANCE,
                  "dispersion_bords": [round(float(x), 1) for x in np.std(border, axis=0)]}


def foreground(image: Path) -> np.ndarray:
    """Pièces : canal alpha s'il y a de la transparence, sinon écart à la couleur de fond (bords de l'image)."""
    return foreground_info(image)[0]


# ---- planche de pièces ------------------------------------------------------------------------------------------
def sheet_parts(image: Path, *, thickness_rel: float = 0.06, tol_px: float = 2.5, angle_deg: float = 4.0,
                min_px: int = 400) -> tuple[list[PartSpec], dict]:
    """Une pièce par zone connexe de la planche, à plat face à l'observateur ; 1 unité = plus grand côté."""
    raw, mask_info = foreground_info(image)
    fg = ndimage.binary_closing(raw, iterations=CLOSING_ITERATIONS)
    H, W = fg.shape
    scale = 1.0 / max(H, W)

    def to_xy(rc: np.ndarray) -> list[Point]:
        return [(float(c * scale), float((H - r) * scale)) for r, c in rc]

    solid = ndimage.binary_fill_holes(fg)
    labels, n = ndimage.label(solid)
    sizes = ndimage.sum(np.ones_like(labels), labels, index=range(1, n + 1))
    parts: list[PartSpec] = []
    small = int((sizes < min_px).sum())
    degenerate = holes_ignored = 0
    for k in np.argsort(-sizes) + 1:            # plus grandes pièces d'abord
        if sizes[k - 1] < min_px:
            continue
        mask = labels == k
        prof = _profile(_outer_contour(mask), to_xy, tol_px, angle_deg, scale)
        if prof is None:
            degenerate += 1
            continue
        ys, xs = np.nonzero(mask)
        th = thickness_rel * max(np.ptp(xs), np.ptp(ys)) * scale
        cuts = []
        hl, hn = ndimage.label(mask & ~fg)      # fond enfermé dans la pièce = perçage
        for h in range(1, hn + 1):
            hm = hl == h
            if hm.sum() < HOLE_MIN_PX:
                holes_ignored += 1
                continue
            hp = _profile(_outer_contour(hm), to_xy, tol_px, angle_deg, scale)
            if hp is not None:
                cuts.append(Cut(hp))
        kind = "disque" if prof.circle else f"profil {len(prof.points)} côtés"
        parts.append(PartSpec(f"piece_{len(parts) + 1:02}", prof, 0.0, th, cuts, kind))
    border = np.concatenate([fg[0], fg[-1], fg[:, 0], fg[:, -1]])
    return parts, {"source": "planche", "image_px": [W, H], "pieces_detectees": len(parts),
                   "masque": {**mask_info, "fermeture_iterations": CLOSING_ITERATIONS, "trous_remplis": True,
                              "part_premier_plan": round(float(raw.mean()), 4),
                              "bords_touches": round(float(border.mean()), 4)},
                   "pretraitement": {"taille_min_piece_px": min_px, "taille_min_trou_px": HOLE_MIN_PX,
                                     "simplification_px": tol_px, "redressement_deg": angle_deg,
                                     "unite": "1 = plus grand côté de l'image lue"},
                   "zones": {"total": int(n), "retenues": len(parts), "trop_petites": small,
                             "profils_degeneres": degenerate, "trous_ignores": holes_ignored}}


# ---- photo + maillage IA + masques ------------------------------------------------------------------------------
def _cube_rotations() -> list[np.ndarray]:
    """Les 24 rotations qui alignent un objet sur les axes (déterminant +1)."""
    import itertools
    mats = []
    for perm in itertools.permutations(range(3)):
        for signs in itertools.product((1, -1), repeat=3):
            m = np.zeros((3, 3))
            for i, (j, s) in enumerate(zip(perm, signs)):
                m[i, j] = s
            if np.isclose(np.linalg.det(m), 1):
                mats.append(m)
    return mats


def silhouette_iou(points_xy: np.ndarray, alpha: np.ndarray, res: int = 128) -> float:
    """IoU entre la projection (x, y) d'un nuage de points et l'alpha, chacun calé sur sa boîte englobante."""
    a = np.asarray(Image.fromarray(alpha).resize((res, res), Image.NEAREST))
    ys, xs = np.nonzero(a)
    if len(xs) == 0:
        return 0.0
    a = a[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    h, w = a.shape
    x, y = points_xy[:, 0], points_xy[:, 1]
    u = ((x - x.min()) / max(np.ptp(x), 1e-12) * (w - 1)).astype(int)
    v = ((y.max() - y) / max(np.ptp(y), 1e-12) * (h - 1)).astype(int)
    sil = np.zeros_like(a)
    sil[v, u] = True
    sil = ndimage.binary_closing(sil, iterations=2)
    # pénalise un rapport largeur / hauteur différent (deux boîtes calées l'une sur l'autre s'étirent sinon)
    aspect_obj = np.ptp(x) / max(np.ptp(y), 1e-12)
    aspect_img = (xs.max() - xs.min() + 1) / (ys.max() - ys.min() + 1)
    ratio = min(aspect_obj, aspect_img) / max(aspect_obj, aspect_img)
    return float((sil & a).sum() / max((sil | a).sum(), 1)) * ratio


def canonical_orientation(samples: np.ndarray, alpha: np.ndarray) -> tuple[np.ndarray, float]:
    """Rotation qui met l'objet « debout, face à l'observateur » (image dans le plan XY, profondeur +Z).

    Les générateurs n'ont pas tous la même convention (TRELLIS.2 pose un objet plat couché, Pixal3D le tourne
    face à −Z) : l'orientation est déduite du maillage lui-même, par la silhouette la plus proche de la photo.
    À silhouette égale (objet symétrique), la rotation la plus simple (identité d'abord) l'emporte."""
    sub = samples[:: max(1, len(samples) // 60000)]
    best, best_score = np.eye(3), -1.0
    for m in _cube_rotations():
        score = silhouette_iou(sub @ m.T, alpha)
        if score > best_score + 1e-3:
            best, best_score = m, score
    return best, best_score



def depth_maps(mesh_vertices: np.ndarray, samples: np.ndarray, alpha: np.ndarray, res: int = 512):
    """Cartes de profondeur avant / arrière calées sur l'alpha de l'image (même calage que la projection)."""
    from scipy.ndimage import maximum_filter, minimum_filter
    a = np.asarray(Image.fromarray(alpha).resize((res, res), Image.NEAREST))
    ys, xs = np.nonzero(a)
    bx0, bx1, by0, by1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
    v = mesh_vertices
    xmin, xmax, ymin, ymax = v[:, 0].min(), v[:, 0].max(), v[:, 1].min(), v[:, 1].max()
    u = np.clip((bx0 + (samples[:, 0] - xmin) / (xmax - xmin) * (bx1 - bx0)).astype(int), 0, res - 1)
    w = np.clip((by1 - (samples[:, 1] - ymin) / (ymax - ymin) * (by1 - by0)).astype(int), 0, res - 1)
    front = np.full((res, res), -np.inf)
    back = np.full((res, res), np.inf)
    np.maximum.at(front, (w, u), samples[:, 2])
    np.minimum.at(back, (w, u), samples[:, 2])
    front, back = maximum_filter(front, 3), minimum_filter(back, 3)
    calib = {"res": res, "bbox_px": (bx0, bx1, by0, by1), "xy_range": (xmin, xmax, ymin, ymax)}
    return front, back, np.isfinite(front) & np.isfinite(back), a, calib


def photo_parts(mesh_vertices: np.ndarray, samples: np.ndarray, image_alpha: np.ndarray,
                masks: dict[str, np.ndarray], *, tol_px: float = 3.0, angle_deg: float = 4.0
                ) -> tuple[list[PartSpec], dict]:
    """Coque = contour de l'alpha extrudé sur l'épaisseur mesurée ; chaque masque = pièce à sa profondeur mesurée.
    mesh_vertices / samples : repère « l'objet regarde +Z » (rotation du générateur déjà appliquée)."""
    front, back, solid, alpha, cal = depth_maps(mesh_vertices, samples, image_alpha)
    res = cal["res"]
    bx0, bx1, by0, by1 = cal["bbox_px"]
    xmin, xmax, ymin, ymax = cal["xy_range"]
    sx, sy = (xmax - xmin) / (bx1 - bx0), (ymax - ymin) / (by1 - by0)

    def to_xy(rc: np.ndarray) -> list[Point]:
        return [(float(xmin + (c - bx0) * sx), float(ymin + (by1 - r) * sy)) for r, c in rc]

    small = {k: np.asarray(Image.fromarray(m).resize((res, res), Image.NEAREST)) for k, m in masks.items()}
    union = np.zeros_like(alpha, dtype=bool)
    for m in small.values():
        union |= m
    shell_region = ndimage.binary_erosion(alpha & ~union, iterations=3) & solid
    if shell_region.sum() < 20:
        shell_region = alpha & solid
    zf, zb = float(np.median(front[shell_region])), float(np.median(back[shell_region]))
    D = zf - zb
    shell_prof = _profile(_outer_contour(alpha), to_xy, tol_px, angle_deg, (sx + sy) / 2)
    shell = PartSpec("coque", shell_prof, zb, zf, [], "coque")
    parts = [shell]
    measures = {"epaisseur": round(D, 5), "z_avant": round(zf, 5), "z_arriere": round(zb, 5), "pieces": {}}
    for name, m in sorted(small.items()):
        sel = m & solid
        if sel.sum() < 5:
            continue
        top = min(float(np.median(front[sel])), zf + 0.02 * D)
        prof = _profile(_outer_contour(m), to_xy, tol_px, angle_deg, (sx + sy) / 2)
        if prof is None:
            continue
        depth_in = zf - top
        if depth_in > 0.03 * D:     # pièce en retrait : logée dans une poche de la coque, sans face commune
            bottom = max(top - max(0.4 * D, depth_in), zb + 0.1 * D)
            parts.append(PartSpec(name, prof, bottom, top, [], "logée"))
            shell.cuts.append(Cut(prof, bottom, zf + 1e-3))
        else:                       # pièce affleurante ou en saillie : posée sur la face
            parts.append(PartSpec(name, prof, zf - 0.002 * D, max(top, zf) + 0.01 * D, [], "en surface"))
        measures["pieces"][name] = round(zf - top, 5)
    return parts, {"source": "photo", "mesures": measures}
