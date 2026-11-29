"""Cycles / Eevee : Principled BSDF encapsulé dans un Node Group NG_PBR_<asset>."""
from __future__ import annotations

from typing import Any

from app.domain.material import AssetMaterialData
from app.renderers.base import MaterialAdapter

# Carte → (entrée du Node Group, espace colorimétrique) — conventions §17 du cahier des charges.
MAP_CONVENTIONS = {
    "base_color": ("Base Color", "sRGB"),
    "roughness": ("Roughness", "Non-Color"),
    "metallic": ("Metallic", "Non-Color"),
    "normal": ("Normal", "Non-Color"),
    "height": ("Height", "Non-Color"),
    "opacity": ("Alpha", "Non-Color"),
    "emission": ("Emission Color", "sRGB"),
}


class CyclesEeveeAdapter(MaterialAdapter):
    renderer_id = "cycles_eevee"
    label = "Cycles / Eevee (Principled BSDF)"

    def build_spec(self, data: AssetMaterialData, asset_slug: str) -> dict[str, Any]:
        maps = {}
        for key, (socket, colorspace) in MAP_CONVENTIONS.items():
            path = getattr(data, key)
            if path:
                maps[key] = {"path": path, "socket": socket, "colorspace": colorspace,
                             "image_name": f"TEX_{asset_slug}_{socket.replace(' ', '')}"}
        return {
            "renderer": self.renderer_id,
            "material_name": f"MAT_{asset_slug}_CyclesEevee",
            "node_group_name": f"NG_PBR_{asset_slug}",
            "source_color": data.color_source,
            "vertex_color_attribute": data.vertex_color_attribute,
            "base_color_value": list(data.base_color_value),
            "roughness": data.roughness_value,
            "metallic": data.metallic_value,
            "specular_ior_level": data.specular_ior_level,
            "alpha_mode": data.alpha_mode,
            "maps": maps,
            "keep_original_material": True,   # le matériau importé est conservé (fake user), jamais détruit
        }
