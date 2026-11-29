"""Réglages de préparation d'image — enregistrés dans project.json et à côté de chaque image préparée."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class PrepSettings(BaseModel):
    # Détourage
    bg_mode: Literal["keep", "plain", "ai"] = "plain"   # garder l'alpha / fond uni sans IA / BiRefNet (ComfyUI)
    plain_tolerance: float = 28.0         # distance RVB à la couleur des bords considérée comme fond
    alpha_threshold: int = 127            # seuil de l'alpha pour le masque objet
    mask_grow: int = 0                    # px : > 0 dilate, < 0 érode le masque (supprime les franges)
    edge_feather: float = 0.8             # flou du bord de l'alpha (px)
    fill_holes: bool = False              # rend opaques les trous enfermés dans l'objet
    keep_largest: bool = False            # ne garde que le plus grand objet (supprime les éléments isolés)
    # Cadrage
    auto_crop: bool = True
    manual_crop: tuple[int, int, int, int] | None = None   # x0, y0, x1, y1 en pixels de l'original
    margin: float = 0.15                  # fraction du côté laissée vide autour de l'objet
    rotation: float = 0.0                 # degrés (sens horaire)
    flip_h: bool = False
    # Corrections
    auto_contrast: bool = False
    brightness: float = 1.0
    contrast: float = 1.0
    saturation: float = 1.0
    gamma: float = 1.0
    sharpen: float = 0.0                  # 0 = aucun ; 1 = renforcement standard (masque flou)
    denoise: int = 0                      # 0 = aucun ; 3 / 5 = filtre médian
    # Agrandissement IA (Real-ESRGAN) avant tout le reste : 1 = désactivé, 2 ou 4
    upscale: int = 1
    # Sortie
    size: int = 512
    background: str = "transparent"       # « transparent » ou « #rrggbb »
