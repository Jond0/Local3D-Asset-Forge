"""Capture du flux ComfyUI qu'envoie TRELLIS.2 (sans ComfyUI) : sert au test de non-régression du mode libre."""
import threading
from pathlib import Path

from app.backends.base import GenerationContext
from app.backends.registry import BackendRegistry

CASES = {
    "defaut": {},
    "textures": {"with_textures": True, "bake_ao": True},
    "doux_1536": {"sharpness": "doux", "target_resolution": 1536, "remesh_resolution": 1024, "seed": 7},
    "variante_surface": {"surface_source": "local3d_surface/trellis2_00001_.glb [output]", "surface_resolution": 1024},
}


class _Captured(Exception):
    def __init__(self, wf):
        self.wf = wf


class _FakeClient:
    def upload_image(self, path, subfolder):
        return f"{subfolder}/{Path(path).name}"

    def submit(self, wf):
        raise _Captured(wf)


def capture(params: dict, tmp: Path, env_extra: dict | None = None) -> dict:
    be = BackendRegistry().get("trellis2")
    be.ensure_ready = lambda env: None
    img = tmp / "input.png"
    img.write_bytes(b"")
    ctx = GenerationContext(input_image=img, run_dir=tmp, params=params, project_id="0123456789abcdef", job_id="j",
                            timeout_s=None, cancel=threading.Event(), on_state=lambda s, m: None)
    try:
        be.run(ctx, {"comfy": _FakeClient(), **(env_extra or {})})
    except _Captured as c:
        return c.wf
    raise AssertionError("workflow non soumis")
