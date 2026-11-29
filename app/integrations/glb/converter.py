"""Conversion non destructive du format natif d'un backend vers le GLB pivot."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import trimesh

from app.core.errors import ErrorCategory, L3DError


def srgb_to_linear(c: np.ndarray) -> np.ndarray:
    """c dans [0, 1] (sRGB) → linéaire (définition glTF de COLOR_0)."""
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def obj_vertex_colors_to_glb(obj_path: Path, glb_path: Path, *, colors_are_srgb: bool = True) -> dict:
    """OBJ (v x y z r g b) → GLB avec COLOR_0 linéaire. L'OBJ n'est pas modifié.

    trimesh écrit les couleurs telles quelles ; glTF définit COLOR_0 en linéaire : sans conversion,
    les couleurs apparaissent délavées dans Blender (constaté au Sprint 0)."""
    try:
        mesh = trimesh.load(obj_path, process=False, force="mesh")
    except Exception as exc:
        raise L3DError(ErrorCategory.OUTPUT_FILE_MISSING, "Le fichier OBJ produit est illisible.",
                       original=str(exc)) from exc
    if not isinstance(mesh, trimesh.Trimesh) or len(mesh.faces) == 0:
        raise L3DError(ErrorCategory.INVALID_GLB, "Le mesh généré est vide.",
                       cause="Le seuil de densité est peut-être trop élevé ou l'image ne contient pas d'objet lisible.",
                       suggestion="Baissez le seuil (threshold) ou utilisez une image détourée.")
    info = {"vertex_colors": mesh.visual.kind == "vertex", "srgb_converted": False}
    if mesh.visual.kind == "vertex" and colors_are_srgb:
        vc = np.asarray(mesh.visual.vertex_colors).astype(np.float64) / 255.0
        vc[:, :3] = srgb_to_linear(vc[:, :3])
        mesh.visual.vertex_colors = np.clip(np.round(vc * 255.0), 0, 255).astype(np.uint8)
        info["srgb_converted"] = True
    glb_path.parent.mkdir(parents=True, exist_ok=True)
    mesh.export(glb_path)
    return info
