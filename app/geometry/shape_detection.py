"""Étape 1 (« Formes CAO… », reprise du prototype gelé) — détection de régions fermées dans la photo, puis enchaînement approximation (étape 2) et interprétation
(étape 3). Assistance PARTIELLE : quelques candidats tirés des bords visibles, rien de plus.

Contours : niveaux de gris → Canny (σ = max(1, L/500)) → bords épaissis de r = max(1, round(L/400)) px → régions
entièrement entourées de bords (remplissage des trous). L = plus grand côté de l'image.
- Silhouette : canal alpha s'il existe (`app.geometry.parts.foreground_info`), sinon plus grande région fermée,
  ouverte morphologiquement (disque L/100) pour couper les fuites d'ombre, puis ramenée de r px (épaississement).
- Régions intérieures : composantes fermées dans la silhouette, regonflées de r px, trous remplis (on décrit leur
  bord extérieur). Écartées et comptées : trop petites, non compactes (anneaux, bandes), doublons d'une autre région
  (IoU > 0,85 : deux bords pour un même relief). Au plus MAX_CANDIDATES, les plus grandes d'abord.
Les seuils sont relatifs à l'image ou à la silhouette ; aucune coordonnée propre à un objet.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage
from skimage import color, feature, morphology

from app.geometry import shape_fit as approximation
from app.geometry import shape_roles as interpretation

ALGORITHM = {"algorithme": "regions_fermees_canny", "version": 1}
PARAMS = {"canny_bas": 0.02, "canny_haut": 0.05, "sigma_rel": 1 / 500, "epaississement_rel": 1 / 400,
          "ouverture_silhouette_rel": 1 / 100, "aire_min_rel_silhouette": 0.0004, "aire_min_px": 15,
          "compacite_min": 0.75, "doublon_iou": 0.85, "max_candidats": 30}
MAX_CANDIDATES = PARAMS["max_candidats"]


def _largest(mask: np.ndarray) -> np.ndarray:
    lab, n = ndimage.label(mask)
    if n == 0:
        return mask
    a = np.bincount(lab.ravel())[1:]
    return lab == (a.argmax() + 1)


def _iou(a: np.ndarray, b: np.ndarray) -> float:
    u = (a | b).sum()
    return float((a & b).sum() / u) if u else 0.0


def _iou_at(a: np.ndarray, oa: tuple[int, int], b: np.ndarray, ob: tuple[int, int]) -> float:
    """IoU de deux masques placés dans l'image à leurs décalages (ligne, colonne)."""
    r0, c0 = min(oa[0], ob[0]), min(oa[1], ob[1])
    r1 = max(oa[0] + a.shape[0], ob[0] + b.shape[0])
    c1 = max(oa[1] + a.shape[1], ob[1] + b.shape[1])
    A = np.zeros((r1 - r0, c1 - c0), bool)
    B = np.zeros_like(A)
    A[oa[0] - r0:oa[0] - r0 + a.shape[0], oa[1] - c0:oa[1] - c0 + a.shape[1]] = a
    B[ob[0] - r0:ob[0] - r0 + b.shape[0], ob[1] - c0:ob[1] - c0 + b.shape[1]] = b
    return _iou(A, B)


def detect(image: Path, params: dict | None = None) -> dict:
    """Image → {image_px, propositions[], statistiques, avertissements, parametres, algorithme, version}.
    Lit l'image (jamais écrite)."""
    prm = {**PARAMS, **(params or {})}
    im = Image.open(image)
    im.load()
    rgba = np.asarray(im.convert("RGBA"))
    rgb = rgba[:, :, :3].astype(float) / 255.0
    H, W = rgb.shape[:2]
    L = max(H, W)
    gray = color.rgb2gray(rgb)
    sigma = max(1.0, L * prm["sigma_rel"])
    r = max(1, int(round(L * prm["epaississement_rel"])))
    edges = feature.canny(gray, sigma=sigma, low_threshold=prm["canny_bas"], high_threshold=prm["canny_haut"])
    thick = ndimage.binary_dilation(edges, morphology.disk(r))
    closed = ndimage.binary_fill_holes(thick)
    warn = []
    stats = {"sigma_px": round(sigma, 2), "epaississement_px": r}
    alpha = rgba[:, :, 3]
    if im.mode in ("RGBA", "LA", "P") and (alpha < 128).mean() > 0.02:
        sil = _largest(ndimage.binary_fill_holes(alpha > 127))
        stats["silhouette"] = "canal alpha (> 127)"
    else:
        sil = _largest(closed)
        k = max(2, int(round(L * prm["ouverture_silhouette_rel"])))
        sil = _largest(ndimage.binary_opening(sil, morphology.disk(k)))
        sil = ndimage.binary_erosion(sil, morphology.disk(r))
        sil = _largest(ndimage.binary_fill_holes(sil))
        stats["silhouette"] = f"plus grande région fermée par les bords, ouverture {k} px"
    if not sil.any():
        raise ValueError("aucune région fermée détectée dans l'image")
    border = np.concatenate([sil[0], sil[-1], sil[:, 0], sil[:, -1]]).mean()
    if border > 0.01:
        warn.append(f"la silhouette touche le bord de l'image ({border:.0%} du bord) : objet coupé ou fond non uni ?")
    sil_area = int(sil.sum())
    min_area = max(prm["aire_min_px"], prm["aire_min_rel_silhouette"] * sil_area)
    inner = closed & ~thick & ndimage.binary_dilation(sil, morphology.disk(r))
    lab, n = ndimage.label(inner)
    objs = ndimage.find_objects(lab)
    counts = {"regions_brutes": int(n), "trop_petites": 0, "hors_silhouette": 0, "non_compactes": 0, "doublons": 0,
              "au_dela_du_maximum": 0}
    regions = []
    for k in range(1, n + 1):
        rs, cs = objs[k - 1]
        sl = (slice(max(rs.start - r - 2, 0), min(rs.stop + r + 2, H)),
              slice(max(cs.start - r - 2, 0), min(cs.stop + r + 2, W)))
        m = lab[sl] == k
        if m.sum() + 2 * r * math.sqrt(m.sum()) < min_area:
            counts["trop_petites"] += 1
            continue
        m = ndimage.binary_fill_holes(ndimage.binary_dilation(m, morphology.disk(r)))
        a = int(m.sum())
        if a < min_area:
            counts["trop_petites"] += 1
            continue
        if (m & ~sil[sl]).sum() > 0.05 * a:
            counts["hors_silhouette"] += 1
            continue
        hull = morphology.convex_hull_image(m)
        solidity = a / max(int(hull.sum()), 1)
        if solidity < prm["compacite_min"]:
            counts["non_compactes"] += 1
            continue
        regions.append({"mask": m, "off": (sl[0].start, sl[1].start), "aire": a, "compacite": round(solidity, 3)})
    # doublons : même région vue par deux bords (garde la plus grande) ; et la silhouette elle-même
    regions.sort(key=lambda d: -d["aire"])
    kept = []
    for reg in regions:
        sl = (slice(reg["off"][0], reg["off"][0] + reg["mask"].shape[0]),
              slice(reg["off"][1], reg["off"][1] + reg["mask"].shape[1]))
        inter = int((reg["mask"] & sil[sl]).sum())
        if inter / (reg["aire"] + sil_area - inter) > prm["doublon_iou"]:
            counts["doublons"] += 1
            continue
        dup = any(other["aire"] <= reg["aire"] / prm["doublon_iou"] and
                  _iou_at(reg["mask"], reg["off"], other["mask"], other["off"]) > prm["doublon_iou"]
                  for other in kept)
        if dup:
            counts["doublons"] += 1
            continue
        kept.append(reg)
    if len(kept) > MAX_CANDIDATES:
        counts["au_dela_du_maximum"] = len(kept) - MAX_CANDIDATES
        kept = kept[:MAX_CANDIDATES]
    border_rgb = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]])
    bg = np.median(border_rgb, axis=0)
    ctx = {"fond_rgb": bg, "aire_silhouette": sil_area, "image": rgb}
    props = []
    # silhouette en premier
    rows, cols = np.nonzero(sil)
    sl = (slice(rows.min(), rows.max() + 1), slice(cols.min(), cols.max() + 1))
    all_regions = [{"mask": sil[sl], "off": (sl[0].start, sl[1].start), "aire": sil_area, "silhouette": True,
                    "compacite": round(sil_area / max(int(morphology.convex_hull_image(sil[sl]).sum()), 1), 3)}] + kept
    for i, reg in enumerate(all_regions):
        fit = approximation.fit(reg["mask"], reg["off"])
        interp = interpretation.suggest(reg, fit, ctx)
        props.append({"id": f"A{i + 1}", "geometrie": fit["geometrie"],
                      "approximation": {"retenue": fit["retenue"], "raison": fit["raison"],
                                        "candidates": {k: v["iou"] for k, v in fit["candidates"].items()}},
                      "interpretation": interp,
                      "region": {"source": "silhouette" if reg.get("silhouette") else "contour fermé (Canny)",
                                 "aire_px": reg["aire"], "compacite": reg["compacite"],
                                 "boite_px": [reg["off"][1], reg["off"][0], reg["off"][1] + reg["mask"].shape[1] - 1,
                                              reg["off"][0] + reg["mask"].shape[0] - 1]}})
    stats.update(counts)
    stats["propositions"] = len(props)
    stats["aire_min_px"] = round(min_area, 1)
    warn.append("assistance partielle : candidats tirés des bords visibles ; formes manquantes, en trop ou rôles "
                "faux attendus — à vérifier une par une")
    return _plain({**ALGORITHM, "parametres": prm, "image_px": [W, H], "propositions": props, "statistiques": stats,
                   "avertissements": warn})


def _plain(o):
    """Types JSON natifs (numpy → int / float / list)."""
    if isinstance(o, dict):
        return {k: _plain(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_plain(v) for v in o]
    if isinstance(o, np.bool_):
        return bool(o)
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.floating):
        return float(o)
    return o
