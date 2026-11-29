"""Grille de structure TRELLIS.2 tirée d'un solide Formes CAO (« Guider TRELLIS.2 par la CAO »).

TRELLIS.2 commence par décider quelles cases d'une grille 64³ la surface traverse. On lui donne celle du solide CAO,
encodée puis bruitée côté ComfyUI (nœuds `local3d_structure`) : la forme suit le solide, le relief et la texture
suivent la photo. Réglages mesurés (docs/research/essai-structure-trellis2.md) :
- coque seulement (cases traversées par la surface), jamais le volume plein : c'est la forme des grilles du modèle ;
- repère : grille [axe 0, 1, 2] ← GLB (x, -z, y) — le modèle travaille en z vers le haut, le GLB en y vers le haut ;
  la face avant de la photo est vers +z, comme les solides CAO (z vers l'observateur) ;
- cadrage : boîte englobante centrée, plus grande dimension = grille entière (comme les tirages libres).
"""
from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import trimesh

GRID_RES = 64
AXES = ((0, 1.0), (2, -1.0), (1, 1.0))   # (axe du GLB, signe) pour chaque axe de la grille
FIT = 1.0
STEP = 0.25                               # pas d'échantillonnage des triangles, en cases


def grid_coords(vertices: np.ndarray, res: int = GRID_RES, fit: float = FIT) -> np.ndarray:
    """Sommets du GLB → coordonnées de grille (case i = [i, i+1[), centrés, plus grande dimension = fit × res."""
    v = np.stack([s * vertices[:, a] for a, s in AXES], axis=1).astype(np.float64)
    lo, hi = v.min(0), v.max(0)
    extent = float((hi - lo).max())
    if extent <= 0:
        raise ValueError("solide dégénéré (étendue nulle)")
    return (v - (lo + hi) / 2) * (fit * res / extent) + res / 2


def shell_grid(vertices: np.ndarray, faces: np.ndarray, res: int = GRID_RES, fit: float = FIT) -> np.ndarray:
    """Cases traversées par la surface : chaque triangle est échantillonné au pas STEP (vectorisé par groupe de
    triangles de même finesse d'échantillonnage)."""
    tris = grid_coords(np.asarray(vertices), res, fit)[np.asarray(faces)]
    e1, e2 = tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0]
    longest = np.max(np.linalg.norm(np.stack([e1, e2, tris[:, 2] - tris[:, 1]], 1), axis=2), axis=1)
    n_per = np.ceil(longest / STEP).astype(int) + 1
    occ = np.zeros((res, res, res), dtype=bool)
    for n in np.unique(n_per):
        sel = n_per == n
        u, v = np.meshgrid(np.linspace(0, 1, n), np.linspace(0, 1, n), indexing="ij")
        keep = (u + v) <= 1.0
        u, v = u[keep], v[keep]
        pts = tris[sel, 0][:, None] + u[None, :, None] * e1[sel][:, None] + v[None, :, None] * e2[sel][:, None]
        ijk = np.clip(np.floor(pts.reshape(-1, 3)).astype(int), 0, res - 1)
        occ[ijk[:, 0], ijk[:, 1], ijk[:, 2]] = True
    return occ


def cad_shell_grid(glb: Path) -> np.ndarray:
    """Grille 64³ (booléens) de la coque d'un solide CAO (GLB d'un run Formes CAO, toutes pièces réunies)."""
    mesh = trimesh.load(str(glb), force="mesh", process=False)
    if len(mesh.faces) == 0:
        raise ValueError(f"aucune face dans {glb}")
    return shell_grid(mesh.vertices, mesh.faces)


def write_grid(grid: np.ndarray, path: Path) -> str:
    """Écrit la grille (.npy) ; renvoie son SHA-256 (traçabilité du run)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    np.save(path, grid.astype(bool))
    return hashlib.sha256(path.read_bytes()).hexdigest()
