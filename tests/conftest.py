import sys
from pathlib import Path

import numpy as np
import pytest
import trimesh

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
RECORDINGS = ROOT / "tests" / "recordings" / "comfyui"


@pytest.fixture
def vc_obj(tmp_path: Path) -> Path:
    """OBJ avec couleurs de sommets (rouge sRGB pur sur la moitié haute) + 2 petits fragments."""
    m = trimesh.creation.icosphere(3)
    colors = np.tile([200, 30, 30, 255], (len(m.vertices), 1)).astype(np.uint8)
    m.visual.vertex_colors = colors
    frag = trimesh.creation.box(extents=(0.05, 0.05, 0.05))
    frag.apply_translation((2, 0, 0))
    frag.visual.vertex_colors = np.tile([0, 0, 255, 255], (len(frag.vertices), 1)).astype(np.uint8)
    combined = trimesh.util.concatenate([m, frag])
    path = tmp_path / "mesh.obj"
    combined.export(path)
    return path


@pytest.fixture
def rgba_png(tmp_path: Path) -> Path:
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (400, 400), (0, 0, 0, 0))
    ImageDraw.Draw(img).ellipse((120, 140, 260, 300), fill=(200, 40, 40, 255))
    p = tmp_path / "objet.png"
    img.save(p)
    return p
