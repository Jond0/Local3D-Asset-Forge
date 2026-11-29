"""Adaptateur Octane — NON IMPLÉMENTÉ en V1.

Objectif V2 : à partir du même AssetMaterialData (cartes PBR = source de vérité), créer un
matériau Octane Universal, connecter Base Color / Roughness / Metallic / Normal / Bump-Displacement /
Opacity / Emission, produire un fallback Principled si l'add-on Octane est absent, et un rapport
d'incompatibilités. Ne jamais convertir arbitrairement des graphes Cycles existants.

L'add-on `octane` est présent dans le profil Blender 5.2 de la machine de développement ; le script
Blender V1 tourne en `--factory-startup` et ne le charge pas.
"""
from __future__ import annotations

from typing import Any

from app.domain.material import AssetMaterialData
from app.renderers.base import MaterialAdapter


class OctaneAdapter(MaterialAdapter):
    renderer_id = "octane"
    label = "Octane (prochainement)"
    available = False

    def build_spec(self, data: AssetMaterialData, asset_slug: str) -> dict[str, Any]:
        raise NotImplementedError("Adaptateur Octane prévu en V2.")
