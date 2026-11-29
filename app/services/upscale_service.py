"""Agrandissement IA local de l'image source (Real-ESRGAN ×4, BSD-3) via ComfyUI. Résultat mis en cache.

×2 = ×4 puis réduction Lanczos (plus net qu'un simple ×2). Le côté le plus long est plafonné à 4096 px."""
from __future__ import annotations

import threading
from pathlib import Path

from PIL import Image

from app.backends.comfy_workflow import inject, load_template
from app.core.errors import ErrorCategory, L3DError
from app.core.logging import LOG
from app.integrations.comfyui.client import ComfyClient, combo_choices

WORKFLOW = "workflows/upscale_v1.api.json"
MODEL_FILE = "RealESRGAN_x4plus.pth"
MAX_SIDE = 4096


def cache_path(source: Path, cache_dir: Path, factor: int) -> Path:
    return cache_dir / f"{source.stem}.upscaled_x{factor}.png"


def effective_factor(source: Path, factor: int) -> int:
    """Facteur réellement appliqué (réduit si l'image dépasserait MAX_SIDE)."""
    with Image.open(source) as im:
        side = max(im.size)
    while factor > 1 and side * factor > MAX_SIDE:
        factor //= 2
    return factor


def upscale(source: Path, cache_dir: Path, factor: int, comfy_url: str, project_id: str,
            cancel: threading.Event | None = None) -> Path:
    factor = effective_factor(source, factor)
    if factor <= 1:
        return source
    target = cache_path(source, cache_dir, factor)
    if target.exists():
        return target
    client = ComfyClient(comfy_url)
    try:
        if MODEL_FILE not in combo_choices(client.object_info("UpscaleModelLoader"), "model_name"):
            raise L3DError(ErrorCategory.MODEL_MISSING, "Agrandissement IA indisponible.",
                           cause=f"{MODEL_FILE} absent de ComfyUI/models/upscale_models.",
                           suggestion="Voir docs/installation.md (Real-ESRGAN).")
        template, _ = load_template(WORKFLOW)
        ref = client.upload_image(source, subfolder=f"local3d/{project_id[:8]}")
        pid = client.submit(inject(template, {"L3D_INPUT_IMAGE.image": ref}))
        res = client.wait(pid, timeout_s=600, cancel=cancel or threading.Event())
        imgs = [o for o in res.outputs if o["kind"] == "images"]
        if not imgs:
            raise L3DError(ErrorCategory.OUTPUT_FILE_MISSING, "ComfyUI n'a pas renvoyé d'image agrandie.")
        x4 = cache_dir / f"{source.stem}.esrgan_raw.png"
        client.download(imgs[0], x4)
    finally:
        client.close()
    with Image.open(x4) as im, Image.open(source) as orig:
        size = (orig.width * factor, orig.height * factor)
        out = im.convert("RGB").resize(size, Image.Resampling.LANCZOS) if im.size != size else im.convert("RGB")
        if orig.mode in ("RGBA", "LA") or "transparency" in orig.info:   # Real-ESRGAN ignore l'alpha
            out = out.convert("RGBA")
            out.putalpha(orig.convert("RGBA").getchannel("A").resize(size, Image.Resampling.LANCZOS))
        out.save(target)
    x4.unlink(missing_ok=True)
    LOG.info("upscale", "image_upscaled", channel="comfyui", data={"source": source.name, "factor": factor})
    return target
