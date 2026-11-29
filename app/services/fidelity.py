"""Silhouettes : comparaison 2D de contours, jamais une fidélité 3D globale.

1. `silhouette_fidelity` — « IoU de silhouette optimisée sur 24 orientations, après recadrage et normalisation à
   160 px » : le maillage est projeté (orthographique) selon les 3 axes × 4 rotations × miroir ; chaque masque est
   recadré sur sa boîte puis ramené dans un carré de 160 px ; la meilleure IoU avec le masque de l'image est
   retenue. Sert à repérer une forme très éloignée de la photo ; ne choisit jamais un générateur.
2. `fixed_comparison` — RAW / CLEAN à caméra et transformation FIXES : mêmes vues (face, côté, dessus), même
   boîte englobante commune, aucun réalignement par version (un changement de proportions ou d'orientation reste
   visible). Les éléments de chaque mesure (masques, superposition, paramètres) sont enregistrés."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import trimesh
from PIL import Image, ImageDraw
from scipy import ndimage

SIZE = 160          # résolution de comparaison (px)
MAX_FACES = 120_000


def _fit_square(mask: np.ndarray, size: int = SIZE) -> np.ndarray:
    """Recadre sur la boîte de l'objet, centre dans un carré (plus grand côté = size − 4 px)."""
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return np.zeros((size, size), bool)
    crop = mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1].astype(np.uint8) * 255
    h, w = crop.shape
    s = (size - 4) / max(h, w)
    im = Image.fromarray(crop).resize((max(1, round(w * s)), max(1, round(h * s))), Image.Resampling.BILINEAR)
    canvas = Image.new("L", (size, size), 0)
    canvas.paste(im, ((size - im.width) // 2, (size - im.height) // 2))
    return np.asarray(canvas) > 127


def image_mask(image_path: Path) -> np.ndarray:
    img = Image.open(image_path)
    if "A" in img.getbands():
        a = np.asarray(img.getchannel("A")) > 127
        if a.mean() < 0.995:
            return a
    from app.services.image_service import plain_background_alpha   # image opaque sur fond uni
    alpha = plain_background_alpha(img.convert("RGB"))
    return (alpha > 127) if alpha is not None else np.ones(img.size[::-1], bool)


def _project(mesh: trimesh.Trimesh, axis: int, size: int = SIZE * 2) -> np.ndarray:
    """Silhouette orthographique le long de `axis` (rastérisation des triangles)."""
    keep = [i for i in range(3) if i != axis]
    v = mesh.vertices[:, keep]
    lo, hi = v.min(axis=0), v.max(axis=0)
    span = max((hi - lo).max(), 1e-9)
    p = (v - lo) / span * (size - 1)
    p[:, 1] = (size - 1) - p[:, 1]            # image : y vers le bas
    faces = mesh.faces
    if len(faces) > MAX_FACES:
        faces = faces[np.random.default_rng(0).choice(len(faces), MAX_FACES, replace=False)]
    canvas = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(canvas)
    tri = p[faces]
    for t in tri:
        draw.polygon([tuple(t[0]), tuple(t[1]), tuple(t[2])], fill=255)
    m = np.asarray(canvas) > 0
    return ndimage.binary_closing(m, iterations=1) if len(faces) == MAX_FACES else m


BASIS = "IoU de silhouette optimisée sur 24 orientations, après recadrage et normalisation à 160 px"


def _overlay(a: np.ndarray, b: np.ndarray) -> Image.Image:
    """Superposition : blanc = commun, rouge = seulement A (référence / RAW), bleu = seulement B."""
    rgb = np.zeros((*a.shape, 3), np.uint8)
    rgb[a & b] = (235, 235, 235)
    rgb[a & ~b] = (230, 70, 60)
    rgb[~a & b] = (60, 130, 240)
    return Image.fromarray(rgb)


def _save_mask(mask: np.ndarray, path: Path) -> None:
    Image.fromarray(mask.astype(np.uint8) * 255).save(path)


def silhouette_fidelity(glb_path: Path, image_path: Path, save_dir: Path | None = None) -> dict[str, Any]:
    target = _fit_square(image_mask(image_path))
    scene = trimesh.load(glb_path, force="scene", process=False)
    meshes = [g for g in scene.dump() if isinstance(g, trimesh.Trimesh)] if hasattr(scene, "dump") else []
    mesh = trimesh.util.concatenate(meshes) if meshes else trimesh.load(glb_path, force="mesh", process=False)
    best = {"iou": -1.0}
    best_mask = None
    for axis in range(3):
        sil = _fit_square(_project(mesh, axis))
        for mirror in (False, True):
            base = np.fliplr(sil) if mirror else sil
            for k in range(4):
                cand = np.rot90(base, k)
                inter = np.logical_and(cand, target).sum()
                union = np.logical_or(cand, target).sum()
                iou = inter / union if union else 0.0
                if iou > best["iou"]:
                    best = {"iou": float(iou), "axis": "XYZ"[axis], "rotation_deg": 90 * k, "mirror": mirror}
                    best_mask = cand
    best["score"] = round(100 * best["iou"])
    best["iou"] = round(best["iou"], 4)
    best["basis"] = BASIS
    best["params"] = {"projection": "orthographique selon l'axe retenu", "orientations": 24,
                      "normalisation": f"recadrage sur la boîte englobante, carré de {SIZE} px (plus grand côté "
                                       f"{SIZE - 4} px), centré", "faces_max": MAX_FACES,
                      "masque_reference": "alpha de l'image (sinon fond uni détouré)", "image": Path(image_path).name}
    if save_dir is not None and best_mask is not None:
        save_dir = Path(save_dir)
        save_dir.mkdir(parents=True, exist_ok=True)
        _save_mask(target, save_dir / "masque_reference.png")
        _save_mask(best_mask, save_dir / "silhouette_retenue.png")
        _overlay(target, best_mask).save(save_dir / "superposition.png")
        best["files"] = {"masque_reference": "masque_reference.png", "silhouette_retenue": "silhouette_retenue.png",
                         "superposition": "superposition.png"}
        (save_dir / "silhouette.json").write_text(json.dumps(best, indent=2, ensure_ascii=False), encoding="utf-8")
    return best


VIEWS = {"face": (0, 2, False), "cote": (1, 2, False), "dessus": (0, 1, True)}   # axes (u, v) du repère Blender Z-up


def _load_mesh(glb: Path) -> trimesh.Trimesh:
    scene = trimesh.load(glb, force="scene", process=False)
    meshes = [g for g in scene.dump() if isinstance(g, trimesh.Trimesh)] if hasattr(scene, "dump") else []
    m = trimesh.util.concatenate(meshes) if meshes else trimesh.load(glb, force="mesh", process=False)
    v = m.vertices.copy()
    m.vertices = np.column_stack([v[:, 0], -v[:, 2], v[:, 1]])   # glTF Y-up → Z-up (repère de Blender)
    return m


def _raster(mesh: trimesh.Trimesh, u: int, w: int, lo: np.ndarray, span: float, size: int, flip_v: bool,
            dense: bool) -> np.ndarray:
    """Silhouette orthographique sans échantillonnage aléatoire (sinon RAW et CLEAN seraient tirés différemment).
    dense : toutes les faces sont représentées par leurs sommets et leur centre, splattés puis refermés d'un pixel ;
    sinon chaque triangle est rempli. La même méthode est utilisée pour les deux maillages d'une comparaison."""
    def to_px(pts):
        q = (pts[:, [u, w]] - lo) / span * (size - 1)
        q[:, 1] = (size - 1) - q[:, 1] if not flip_v else q[:, 1]
        return q
    if dense:
        pts = to_px(np.vstack([mesh.vertices, mesh.triangles_center]))
        ij = np.clip(np.rint(pts).astype(int), 0, size - 1)
        m = np.zeros((size, size), bool)
        m[ij[:, 1], ij[:, 0]] = True
        return ndimage.binary_closing(ndimage.binary_dilation(m, iterations=1), iterations=1)
    p = to_px(mesh.vertices)
    canvas = Image.new("L", (size, size), 0)
    draw = ImageDraw.Draw(canvas)
    for tri in p[mesh.faces]:
        draw.polygon([tuple(tri[0]), tuple(tri[1]), tuple(tri[2])], fill=255)
    return np.asarray(canvas) > 0


def fixed_comparison(raw_glb: Path, clean_glb: Path, save_dir: Path, size: int = 320) -> dict[str, Any]:
    """IoU RAW / CLEAN à transformation fixe : trois vues orthographiques, boîte englobante commune, aucun
    recadrage ni réalignement par version. Fichiers : masques et superposition par vue + comparaison.json."""
    a, b = _load_mesh(raw_glb), _load_mesh(clean_glb)
    allv = np.vstack([a.vertices, b.vertices])
    lo3, hi3 = allv.min(axis=0), allv.max(axis=0)
    dense = max(len(a.faces), len(b.faces)) > MAX_FACES
    save_dir = Path(save_dir)
    save_dir.mkdir(parents=True, exist_ok=True)
    out: dict[str, Any] = {"raster": "points (sommets + centres de faces), sans échantillonnage" if dense
                           else "triangles remplis, sans échantillonnage", "basis": "IoU de silhouette RAW / CLEAN à caméra et transformation fixes (orthographique, "
                                    "boîte commune, sans réalignement)", "size_px": size, "views": {}}
    for name, (u, w, flip) in VIEWS.items():
        lo = lo3[[u, w]]
        span = float(max((hi3 - lo3)[[u, w]].max(), 1e-9))
        ma, mb = (_raster(a, u, w, lo, span, size, flip, dense), _raster(b, u, w, lo, span, size, flip, dense))
        union = np.logical_or(ma, mb).sum()
        iou = float(np.logical_and(ma, mb).sum() / union) if union else 1.0
        _save_mask(ma, save_dir / f"{name}_raw.png")
        _save_mask(mb, save_dir / f"{name}_clean.png")
        _overlay(ma, mb).save(save_dir / f"{name}_superposition.png")
        out["views"][name] = {"iou": round(iou, 5), "axes": "XYZ"[u] + "XYZ"[w]}
    out["dimensions"] = {"raw": [round(float(x), 5) for x in a.extents], "clean": [round(float(x), 5) for x in b.extents]}
    (save_dir / "comparaison.json").write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    return out
