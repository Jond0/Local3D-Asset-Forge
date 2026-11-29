"""Étape 3 (« Formes CAO… », reprise du prototype gelé) — suggestion de rôle pour une région approximée. Toujours « à confirmer » : la photo seule ne dit pas si
un contour fermé est un trou, un creux, un relief ou un simple décor.

Règles (prudentes, toutes justifiées dans la proposition) :
- silhouette → volume principal ? (la plus grande région fermée) ;
- région très petite par rapport à la silhouette → détail d'apparence ? (texte, marque) ;
- intérieur de couleur proche du fond de la photo ET différente de son pourtour → ouverture traversante ? ;
- sinon → indéterminé. Une zone sombre n'est jamais déduite comme creux (ombre, matière ou décor possibles).
Note « cercle vu en perspective possible » pour une ellipse modérément aplatie.
"""
from __future__ import annotations

import numpy as np
from scipy import ndimage

SMALL_REL = 0.003           # aire < 0,3 % de la silhouette → détail ?
BG_CLOSE = 0.10             # écart moyen RVB (0..1) à la couleur de fond
SURROUND_DIFF = 0.10        # écart minimal au pourtour pour parler d'ouverture
DARK = 0.25                 # luminance moyenne sous laquelle la zone est dite sombre


def _mean(img: np.ndarray, sl, mask: np.ndarray) -> np.ndarray:
    return img[sl][mask].mean(axis=0) if mask.any() else np.zeros(3)


def suggest(reg: dict, fit: dict, ctx: dict) -> dict:
    notes = []
    g = fit["geometrie"]
    if g["type"] == "ellipse" and g["rx"] != g["ry"]:
        q = min(g["rx"], g["ry"]) / max(g["rx"], g["ry"])
        if q > 0.55:
            notes.append(f"ellipse (rapport {q:.2f}) : peut être un cercle vu en perspective")
    if reg.get("silhouette"):
        return {"role": "volume_principal", "confiance": "moyenne", "a_confirmer": True,
                "raison": "plus grande région fermée de l'image (silhouette)", "notes": notes}
    img = ctx["image"]
    m = reg["mask"]
    o0, o1 = reg["off"]
    sl = (slice(o0, o0 + m.shape[0]), slice(o1, o1 + m.shape[1]))
    inside = _mean(img, sl, m)
    ring = ndimage.binary_dilation(m, iterations=3) & ~m
    surround = _mean(img, sl, ring)
    d_bg = float(np.abs(inside - ctx["fond_rgb"]).mean())
    d_sur = float(np.abs(inside - surround).mean())
    lum = float(inside @ [0.2126, 0.7152, 0.0722])
    rel = reg["aire"] / ctx["aire_silhouette"]
    mesures = {"ecart_fond": round(d_bg, 3), "ecart_pourtour": round(d_sur, 3), "luminance": round(lum, 3),
               "aire_relative": round(rel, 5)}
    if rel < SMALL_REL:
        return {"role": "detail_ignore", "confiance": "faible", "a_confirmer": True,
                "raison": f"très petite ({rel:.2%} de la silhouette) : marque, texte ou petit détail ?",
                "notes": notes, "mesures": mesures}
    if d_bg < BG_CLOSE and d_sur > SURROUND_DIFF:
        return {"role": "ouverture_traversante", "confiance": "faible", "a_confirmer": True,
                "raison": "intérieur de couleur proche du fond de la photo et différente de son pourtour : "
                          "on voit peut-être au travers", "notes": notes, "mesures": mesures}
    why = "contour fermé : ouverture, creux, relief ou décor ? non déduit de la photo"
    if lum < DARK:
        why += " ; zone sombre : creux, ombre ou matière sombre possibles"
    return {"role": "indetermine", "confiance": "aucune", "a_confirmer": True, "raison": why, "notes": notes,
            "mesures": mesures}
