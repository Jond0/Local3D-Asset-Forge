"""Détourage IA local : BiRefNet via le nœud natif RemoveBackground de ComfyUI (aucun envoi hors machine).

Le masque est mis en cache à côté de l'image source : source/prepared/<image>.ai_mask.png."""
from __future__ import annotations

import threading
from pathlib import Path

from app.backends.comfy_workflow import inject, load_template
from app.core.errors import ErrorCategory, L3DError
from app.core.logging import LOG
from app.integrations.comfyui.client import ComfyClient, combo_choices

WORKFLOW = "workflows/bg_removal_v1.api.json"
MODEL_FILE = "birefnet.safetensors"


def mask_cache_path(source: Path, prepared_dir: Path) -> Path:
    return prepared_dir / f"{source.stem}.ai_mask.png"


def is_available(client: ComfyClient) -> tuple[bool, str]:
    info = client.object_info("LoadBackgroundRemovalModel")
    if not info:
        return False, "nœud LoadBackgroundRemovalModel absent (ComfyUI trop ancien ?)"
    if MODEL_FILE not in combo_choices(info, "bg_removal_name"):
        return False, f"modèle {MODEL_FILE} absent de ComfyUI/models/background_removal"
    return True, "BiRefNet disponible"


def compute_mask(source: Path, prepared_dir: Path, comfy_url: str, project_id: str,
                 cancel: threading.Event | None = None, force: bool = False) -> Path:
    target = mask_cache_path(source, prepared_dir)
    if target.exists() and not force:
        return target
    client = ComfyClient(comfy_url)
    try:
        ok, detail = is_available(client)
        if not ok:
            raise L3DError(ErrorCategory.MODEL_MISSING, "Détourage IA indisponible.", cause=detail,
                           suggestion="Placez birefnet.safetensors dans ComfyUI/models/background_removal "
                                      "(voir docs/installation.md) ou utilisez le détourage « fond uni ».")
        template, _ = load_template(WORKFLOW)
        ref = client.upload_image(source, subfolder=f"local3d/{project_id[:8]}")
        wf = inject(template, {"L3D_INPUT_IMAGE.image": ref})
        pid = client.submit(wf)
        res = client.wait(pid, timeout_s=300, cancel=cancel or threading.Event())
        imgs = [o for o in res.outputs if o["kind"] == "images"]
        if not imgs:
            raise L3DError(ErrorCategory.OUTPUT_FILE_MISSING, "ComfyUI n'a pas renvoyé de masque.")
        client.download(imgs[0], target)
        LOG.info("bg_removal", "mask_computed", channel="comfyui", data={"source": source.name, "mask": target.name})
        return target
    finally:
        client.close()
