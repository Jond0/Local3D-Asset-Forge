"""Contrôle et préparation des images source (Pillow + numpy, sans modèle IA)."""
from __future__ import annotations

import shutil
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import json

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from scipy import ndimage

from app.core.errors import ErrorCategory, L3DError
from app.core.paths import config_dir, slugify, unique_path
from app.domain.image import PrepSettings

ACCEPTED_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}


def image_settings() -> dict:
    f = config_dir() / "defaults.toml"
    return tomllib.loads(f.read_text(encoding="utf-8")).get("image", {}) if f.exists() else {}


@dataclass
class ImageReport:
    width: int
    height: int
    file_size_kb: float
    mode: str
    has_alpha: bool
    transparent_background: bool
    object_bbox: tuple[int, int, int, int] | None   # x0, y0, x1, y1
    coverage: float                                  # surface objet / surface image
    touches_border: bool
    blob_count: int
    mean_luminance: float
    sharpness: float
    warnings: list[str] = field(default_factory=list)


def load_image(path: Path) -> Image.Image:
    if Path(path).suffix.lower() not in ACCEPTED_EXTENSIONS:
        raise L3DError(ErrorCategory.INPUT_IMAGE_ERROR, f"Format non pris en charge : {Path(path).suffix}",
                       suggestion="Utilisez PNG, JPG, JPEG ou WEBP.")
    try:
        img = Image.open(path)
        img.load()
        return ImageOps.exif_transpose(img)
    except Exception as exc:
        raise L3DError(ErrorCategory.INPUT_IMAGE_ERROR, "Image illisible.", original=str(exc)) from exc


def _object_mask(img: Image.Image) -> tuple[np.ndarray, bool]:
    """Masque de l'objet : alpha si transparente, sinon écart à la couleur des bords."""
    rgba = np.asarray(img.convert("RGBA")).astype(np.float32)
    alpha = rgba[..., 3]
    if img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info:
        if (alpha < 250).mean() > 0.01:
            return alpha > 127, True
    rgb = rgba[..., :3]
    border = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]])
    bg = np.median(border, axis=0)
    dist = np.linalg.norm(rgb - bg, axis=-1)
    return dist > 30, False


def plain_background_alpha(img: Image.Image, tolerance: float = 28.0) -> np.ndarray | None:
    """Détourage SANS IA d'un fond uni : alpha = 0 sur les pixels proches de la couleur des bords ET reliés
    aux bords (flood fill). Les zones claires enfermées dans l'objet restent opaques.

    Renvoie un tableau alpha uint8, ou None si le fond n'est pas assez uniforme."""
    rgb = np.asarray(img.convert("RGB")).astype(np.float32)
    border = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]])
    bg_color = np.median(border, axis=0)
    if (np.linalg.norm(border - bg_color, axis=-1) < tolerance).mean() < 0.9:
        return None   # bords hétérogènes : pas un fond uni
    close = np.linalg.norm(rgb - bg_color, axis=-1) < tolerance
    labels, _ = ndimage.label(close)
    edge_labels = np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]]))
    background = np.isin(labels, edge_labels[edge_labels > 0])
    fg = ndimage.binary_opening(~background, iterations=1)
    fg = ndimage.binary_fill_holes(fg) if fg.mean() < 0.02 else fg
    if fg.mean() < 0.005:
        return None
    alpha = ndimage.gaussian_filter(fg.astype(np.float32), 0.8)   # bord légèrement adouci
    return np.clip(alpha * 255, 0, 255).astype(np.uint8)


def analyze(path: Path) -> ImageReport:
    s = image_settings()
    img = load_image(path)
    w, h = img.size
    mask, transparent = _object_mask(img)
    ys, xs = np.nonzero(mask)
    bbox = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1) if len(xs) else None
    coverage = float(mask.mean())
    touches = bool(mask[0].any() or mask[-1].any() or mask[:, 0].any() or mask[:, -1].any())
    labels, n = ndimage.label(ndimage.binary_opening(mask, iterations=2))
    sizes = np.bincount(labels.ravel())[1:] if n else np.array([])
    blobs = int((sizes > 0.02 * mask.sum()).sum()) if n else 0
    flat = Image.new("RGBA", img.size, (255, 255, 255, 255))
    flat.alpha_composite(img.convert("RGBA"))
    gray = np.asarray(flat.convert("L")).astype(np.float32)
    lum = float(gray[mask].mean()) if mask.any() else float(gray.mean())
    # Netteté = intensité des contours les plus marqués (percentile 99,5 du gradient de Sobel).
    # Calibré au Sprint 1 : net ≈ 380–475, flou gaussien 2 px ≈ 230, 4 px ≈ 140.
    sharp = float(np.percentile(np.hypot(ndimage.sobel(gray, 0), ndimage.sobel(gray, 1)), 99.5))
    has_alpha = img.mode in ("RGBA", "LA", "PA") or "transparency" in img.info

    rep = ImageReport(w, h, round(Path(path).stat().st_size / 1024, 1), img.mode, has_alpha, transparent,
                      bbox, round(coverage, 4), touches, blobs, round(lum, 1), round(sharp, 1))
    if min(w, h) < s.get("min_resolution", 256):
        rep.warnings.append(f"La résolution est faible ({w}×{h}).")
    if max(w, h) / max(1, min(w, h)) > 2.5:
        rep.warnings.append("Le ratio de l'image est très allongé : l'objet sera petit après mise au carré.")
    if not transparent and plain_background_alpha(img) is not None:
        rep.warnings.append("Pas de transparence, mais fond uni détecté : il sera détouré automatiquement "
                            "à la préparation (option « Détourer un fond uni »).")
    elif not transparent:
        rep.warnings.append("La transparence alpha est absente : le backend est plus fiable avec un objet "
                            "isolé sur fond transparent. Importez de préférence un PNG RGBA détouré.")
        if np.asarray(img.convert("L")).std() > 60 and coverage > 0.6:
            rep.warnings.append("Le fond est complexe : le résultat 3D peut être moins fiable.")
    if bbox is None:
        rep.warnings.append("Aucun objet détecté dans l'image.")
    elif coverage < s.get("low_coverage_ratio", 0.25) * 0.5 or \
            ((bbox[2] - bbox[0]) * (bbox[3] - bbox[1])) / (w * h) < s.get("low_coverage_ratio", 0.25):
        rep.warnings.append(f"L'objet occupe moins de {int(s.get('low_coverage_ratio', 0.25) * 100)} % de l'image "
                            "(le recadrage automatique corrigera ce point).")
    if touches:
        rep.warnings.append("L'objet est coupé par les bords de l'image.")
    if bbox is not None and min(bbox[2] - bbox[0], bbox[3] - bbox[1]) < 600:
        rep.warnings.append(f"L'objet est petit ({bbox[2] - bbox[0]}×{bbox[3] - bbox[1]} px) : activez l'agrandissement "
                            "IA ×2 ou ×4 (onglet Sortie) pour gagner en détails.")
    if blobs > 1:
        rep.warnings.append(f"L'image contient plusieurs objets détectables ({blobs}).")
    if lum < s.get("dark_mean_threshold", 40):
        rep.warnings.append("L'image est très sombre.")
    if sharp < s.get("blur_edge_threshold", 150.0):
        rep.warnings.append("L'image semble floue.")
    return rep


def import_original(src: Path, project_root: Path, asset_slug: str) -> Path:
    """Copie l'image source dans source/original sans jamais écraser."""
    load_image(src)  # validation
    dst = unique_path(project_root / "source" / "original" / f"{asset_slug}{Path(src).suffix.lower()}")
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return dst


def _adjust_colors(rgb: Image.Image, s: PrepSettings) -> Image.Image:
    if s.denoise >= 3:
        rgb = rgb.filter(ImageFilter.MedianFilter(s.denoise | 1))
    if s.auto_contrast:
        rgb = ImageOps.autocontrast(rgb, cutoff=1)
    if s.brightness != 1.0:
        rgb = ImageEnhance.Brightness(rgb).enhance(s.brightness)
    if s.contrast != 1.0:
        rgb = ImageEnhance.Contrast(rgb).enhance(s.contrast)
    if s.saturation != 1.0:
        rgb = ImageEnhance.Color(rgb).enhance(s.saturation)
    if s.gamma != 1.0:
        lut = [min(255, int(round(255 * (i / 255) ** (1 / s.gamma)))) for i in range(256)]
        rgb = rgb.point(lut * 3)
    if s.sharpen > 0:
        rgb = rgb.filter(ImageFilter.UnsharpMask(radius=2, percent=int(150 * s.sharpen), threshold=2))
    return rgb


def _refine_alpha(alpha: np.ndarray, s: PrepSettings) -> np.ndarray:
    """Seuil, dilatation/érosion, trous, plus grand objet, adoucissement du bord."""
    mask = alpha > s.alpha_threshold
    if s.mask_grow > 0:
        mask = ndimage.binary_dilation(mask, iterations=s.mask_grow)
    elif s.mask_grow < 0:
        mask = ndimage.binary_erosion(mask, iterations=-s.mask_grow)
    if s.fill_holes:
        mask = ndimage.binary_fill_holes(mask)
    if s.keep_largest and mask.any():
        labels, n = ndimage.label(mask)
        if n > 1:
            sizes = np.bincount(labels.ravel())[1:]
            mask = labels == (int(np.argmax(sizes)) + 1)
    soft = mask.astype(np.float32)
    if s.edge_feather > 0:
        soft = ndimage.gaussian_filter(soft, s.edge_feather)
    return np.clip(soft * 255, 0, 255).astype(np.uint8)


def render_prepared(src: Path, s: PrepSettings, ai_alpha: Path | None = None) -> tuple[Image.Image, dict]:
    """Applique les réglages et renvoie (image RGBA carrée, infos). N'écrit rien : sert aussi à l'aperçu."""
    img = load_image(src)
    roi = None
    if s.manual_crop:   # zone d'intérêt, en pixels de l'ORIGINAL (avant miroir / rotation)
        x0, y0, x1, y1 = s.manual_crop
        roi = (max(0, x0), max(0, y0), min(img.width, x1), min(img.height, y1))
        if roi[2] - roi[0] > 4 and roi[3] - roi[1] > 4:
            img = img.crop(roi)
        else:
            roi = None
    ai_img = None
    if s.bg_mode == "ai" and ai_alpha and Path(ai_alpha).exists():
        ai_img = Image.open(ai_alpha).convert("L").resize(load_image(src).size, Image.Resampling.BILINEAR)
        ai_img = ai_img.crop(roi) if roi else ai_img
    if s.flip_h:
        img = ImageOps.mirror(img)
        ai_img = ImageOps.mirror(ai_img) if ai_img else None
    rgba = img.convert("RGBA")
    info: dict = {"bg_mode_applied": "none", "roi": list(roi) if roi else None}
    has_alpha = (np.asarray(rgba)[..., 3] < 250).mean() > 0.01
    alpha: np.ndarray | None = np.asarray(rgba)[..., 3].copy() if has_alpha else None
    if ai_img is not None:
        alpha = np.asarray(ai_img)
        info["bg_mode_applied"] = "ai"
    elif s.bg_mode == "plain" and not has_alpha:
        a = plain_background_alpha(img, s.plain_tolerance)
        if a is not None:
            alpha = a
            info["bg_mode_applied"] = "plain"
        else:
            info["warning"] = "Fond non uniforme : détourage simple impossible (essayez le détourage IA)."
    elif has_alpha:
        info["bg_mode_applied"] = "alpha"
    rgb = _adjust_colors(rgba.convert("RGB"), s)
    rgba = rgb.convert("RGBA")
    transparent = alpha is not None
    if transparent:
        rgba.putalpha(Image.fromarray(_refine_alpha(alpha, s)))
    if s.rotation:
        rgba = rgba.rotate(-s.rotation, expand=True, resample=Image.Resampling.BICUBIC,
                           fillcolor=(0, 0, 0, 0) if transparent else (255, 255, 255, 255))
    if transparent:
        mask = np.asarray(rgba)[..., 3] > s.alpha_threshold
    else:
        mask, _ = _object_mask(rgba.convert("RGB"))
    if s.auto_crop and mask.any():
        ys, xs = np.nonzero(mask)
        box = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)
    else:
        box = (0, 0, rgba.width, rgba.height)
    obj = rgba.crop(box)
    side = max(1, int(max(obj.size) / max(0.05, 1 - 2 * s.margin)))
    canvas = Image.new("RGBA", (side, side), (0, 0, 0, 0) if transparent else (255, 255, 255, 255))
    canvas.paste(obj, ((side - obj.width) // 2, (side - obj.height) // 2), obj)
    canvas = canvas.resize((s.size, s.size), Image.Resampling.LANCZOS)
    if s.background != "transparent":
        color = tuple(int(s.background.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
        flat = Image.new("RGBA", canvas.size, (*color, 255))
        flat.alpha_composite(canvas)
        canvas = flat
    a = np.asarray(canvas)[..., 3]
    info.update({"crop_box": list(box), "coverage": round(float((a > 127).mean()), 4), "transparent": transparent})
    return canvas, info


def prepare(src: Path, out_dir: Path, settings: PrepSettings | None = None, *, ai_alpha: Path | None = None,
            **overrides) -> Path:
    """Écrit l'image préparée (PNG RGBA, jamais d'écrasement) + <nom>.prep.json (réglages, reproductibilité)."""
    s = (settings or PrepSettings()).model_copy(update=overrides)
    canvas, info = render_prepared(src, s, ai_alpha)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = unique_path(out_dir / f"{slugify(Path(src).stem)}_rgba_{s.size}.png")
    canvas.save(out)
    out.with_suffix(".prep.json").write_text(
        json.dumps({"source": Path(src).name, "settings": s.model_dump(), "result": info}, indent=2,
                   ensure_ascii=False), encoding="utf-8")
    return out


def mask_preview(img: Image.Image) -> Image.Image:
    """Visualisation du masque : objet en blanc, fond en noir."""
    return img.getchannel("A").convert("RGB")


def checker_composite(img: Image.Image, cell: int = 16) -> Image.Image:
    """Image RGBA posée sur un damier (pour voir la transparence)."""
    w, h = img.size
    yy, xx = np.mgrid[0:h, 0:w]
    board = np.where(((xx // cell) + (yy // cell)) % 2 == 0, 70, 50).astype(np.uint8)
    bg = Image.fromarray(np.stack([board] * 3 + [np.full_like(board, 255)], axis=-1), "RGBA")
    bg.alpha_composite(img.convert("RGBA"))
    return bg
