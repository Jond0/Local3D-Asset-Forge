"""Relief depuis une carte de profondeur : maillage solide (face avant détaillée + flancs + dos plat), étanche.

La profondeur MoGe est une disparité normalisée (proche = grand). On ne garde que les pixels de l'objet
(alpha de l'image préparée), on normalise, on lisse / renforce éventuellement, puis :
  face avant : une grille de sommets (1 par pixel, ou 1 tous les `step` pixels) ;
  dos : la même grille à plat ; flancs : un quad par arête de bord → maillage fermé.
Repère glTF : X à droite, Y en haut, Z vers l'observateur (face avant vers +Z)."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import trimesh
from PIL import Image
from scipy import ndimage


def read_exr_channel(path: Path) -> np.ndarray:
    import OpenEXR
    with OpenEXR.File(str(path)) as f:
        ch = f.channels()
        key = next(k for k in ("R", "Y", "RGB", "RGBA") if k in ch)
        px = np.asarray(ch[key].pixels, dtype=np.float32)
    return px[..., 0] if px.ndim == 3 else px


def build_relief(depth: np.ndarray, alpha: np.ndarray, out_glb: Path, *, width_m: float = 1.0,
                 relief_ratio: float = 0.08, base_ratio: float = 0.01, smoothing: float = 0.6,
                 detail_boost: float = 0.0, step: int = 1, clip_percent: float = 0.5) -> dict:
    if alpha.shape != depth.shape:
        alpha = np.asarray(Image.fromarray(alpha).resize(depth.shape[::-1], Image.Resampling.BILINEAR))
    mask = alpha > 127
    if step > 1:
        depth, mask = depth[::step, ::step], mask[::step, ::step]
    mask = ndimage.binary_opening(mask, iterations=1)
    if mask.sum() < 16:
        raise ValueError("Objet trop petit ou masque vide.")
    d = depth.astype(np.float64)
    lo, hi = np.percentile(d[mask], [clip_percent, 100 - clip_percent])
    h = np.clip((d - lo) / max(hi - lo, 1e-9), 0.0, 1.0)            # 1 = le plus proche (devant)
    if smoothing > 0:
        filled = np.where(mask, h, ndimage.grey_dilation(np.where(mask, h, 0), size=5))   # évite de lisser vers le fond
        h = ndimage.gaussian_filter(filled, smoothing)
    if detail_boost > 0:
        h = h + detail_boost * (h - ndimage.gaussian_filter(h, 4.0))   # renforce le micro-relief
    h = np.clip(h, 0.0, 1.5)

    rows, cols = mask.shape
    px = width_m / cols                                            # taille d'un pixel en mètres
    depth_m = width_m * relief_ratio
    base_m = width_m * base_ratio
    idx = -np.ones(mask.shape, dtype=np.int64)
    ys, xs = np.nonzero(mask)
    idx[ys, xs] = np.arange(len(xs))
    n = len(xs)
    front = np.column_stack([xs * px, (rows - ys) * px, base_m + h[ys, xs] * depth_m])
    back = np.column_stack([xs * px, (rows - ys) * px, np.zeros(n)])
    verts = np.vstack([front, back])

    q = mask[:-1, :-1] & mask[1:, :-1] & mask[:-1, 1:] & mask[1:, 1:]   # quads complets
    r, c = np.nonzero(q)
    a, b, cc, dd = idx[r, c], idx[r, c + 1], idx[r + 1, c + 1], idx[r + 1, c]
    front_f = np.vstack([np.column_stack([a, dd, b]), np.column_stack([b, dd, cc])])   # normales vers +Z
    back_f = front_f[:, ::-1] + n
    faces = np.vstack([front_f, back_f])
    # flancs : arêtes de bord (utilisées par une seule face avant)
    e = np.vstack([front_f[:, [0, 1]], front_f[:, [1, 2]], front_f[:, [2, 0]]])
    key = np.sort(e, axis=1)
    _, inv, cnt = np.unique(key, axis=0, return_inverse=True, return_counts=True)
    border = e[cnt[inv] == 1]                                       # orientées comme dans la face avant
    u, v = border[:, 0], border[:, 1]
    walls = np.vstack([np.column_stack([v, u, u + n]), np.column_stack([v, u + n, v + n])])
    faces = np.vstack([faces, walls])
    mesh = trimesh.Trimesh(vertices=verts, faces=faces, process=False)
    mesh.remove_unreferenced_vertices()
    out_glb.parent.mkdir(parents=True, exist_ok=True)
    mesh.export(out_glb)
    return {"pixels": int(n), "triangles": int(len(mesh.faces)), "watertight": bool(mesh.is_watertight),
            "width_m": width_m, "relief_depth_m": round(depth_m, 5), "base_m": round(base_m, 5),
            "pixel_size_mm": round(px * 1000, 4), "grid": [int(rows), int(cols)], "step": step}
