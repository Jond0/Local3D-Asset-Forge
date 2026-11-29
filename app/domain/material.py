"""Données matériau neutres : les cartes PBR (ou la couleur de sommets) sont la source de vérité.

Les adaptateurs (Cycles/Eevee, Octane futur) consomment la même structure."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class AssetMaterialData(BaseModel):
    color_source: Literal["vertex_color", "texture", "constant"] = "constant"
    vertex_color_attribute: str = "Color"
    base_color: str | None = None             # chemins absolus des cartes (si textures)
    metallic: str | None = None
    roughness: str | None = None
    normal: str | None = None
    height: str | None = None
    opacity: str | None = None
    emission: str | None = None
    base_color_value: tuple[float, float, float] = (0.8, 0.8, 0.8)
    roughness_value: float = 0.62
    metallic_value: float = 0.0
    specular_ior_level: float = 0.5
    alpha_mode: Literal["OPAQUE", "MASK", "BLEND"] = "OPAQUE"
    has_uvs: bool = False
    metadata: dict = Field(default_factory=dict)
