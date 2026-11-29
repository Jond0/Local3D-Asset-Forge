"""Adaptateurs de matériaux : AssetMaterialData (source de vérité) → section `material` de blender_job.json."""
from __future__ import annotations

import abc
from typing import Any

from app.domain.material import AssetMaterialData


class MaterialAdapter(abc.ABC):
    renderer_id: str = ""
    label: str = ""
    available: bool = True

    @abc.abstractmethod
    def build_spec(self, data: AssetMaterialData, asset_slug: str) -> dict[str, Any]:
        """Spécification lue par le script Blender (noms, cartes, espaces colorimétriques)."""
