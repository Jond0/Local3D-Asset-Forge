from pathlib import Path

import numpy as np
import pytest
import trimesh
from PIL import Image

from app.core.errors import L3DError
from app.integrations.glb.analyzer import analyze_glb, quality_score
from app.integrations.glb.converter import obj_vertex_colors_to_glb, srgb_to_linear
from app.services import image_service


def test_srgb_to_linear_reference_values():
    assert srgb_to_linear(np.array([0.0]))[0] == 0.0
    assert abs(srgb_to_linear(np.array([1.0]))[0] - 1.0) < 1e-9
    assert abs(srgb_to_linear(np.array([0.5]))[0] - 0.2140) < 1e-3


def test_obj_to_glb_keeps_vertex_colors_and_linearizes(vc_obj: Path, tmp_path: Path):
    glb = tmp_path / "raw.glb"
    info = obj_vertex_colors_to_glb(vc_obj, glb)
    assert info == {"vertex_colors": True, "srgb_converted": True}
    m = trimesh.load(glb, force="mesh", process=False)
    vc = np.asarray(m.visual.vertex_colors)
    assert vc[0, 0] == round(srgb_to_linear(np.array([200 / 255]))[0] * 255)  # 200 sRGB → ~147 linéaire
    assert vc_obj.read_bytes()  # l'OBJ natif n'est pas modifié


def test_obj_empty_raises(tmp_path: Path):
    p = tmp_path / "empty.obj"
    p.write_text("# vide\n")
    with pytest.raises(L3DError):
        obj_vertex_colors_to_glb(p, tmp_path / "x.glb")


def test_analyzer_report(vc_obj: Path, tmp_path: Path):
    glb = tmp_path / "raw.glb"
    obj_vertex_colors_to_glb(vc_obj, glb)
    r = analyze_glb(glb, "vj_leger")
    assert r["has_vertex_colors"] and not r["has_uvs"]
    assert r["connected_components"] == 2
    assert r["color_source"] == "vertex_color"
    assert any("UV" in w for w in r["warnings"])
    assert 0 <= r["quality"]["quality_score"] <= 100
    assert quality_score(r) == r["quality"]   # déterministe


def test_analyzer_rejects_missing_file(tmp_path: Path):
    with pytest.raises(L3DError):
        analyze_glb(tmp_path / "absent.glb")


def test_image_analysis_and_prepare(rgba_png: Path, tmp_path: Path):
    rep = image_service.analyze(rgba_png)
    assert rep.transparent_background and rep.blob_count == 1
    assert rep.object_bbox == (120, 140, 261, 301)
    assert any("occupe moins" in w for w in rep.warnings)
    out = image_service.prepare(rgba_png, tmp_path / "prepared", size=256, margin=0.15)
    img = Image.open(out)
    assert img.size == (256, 256) and img.mode == "RGBA"
    a = np.asarray(img)[..., 3]
    ys, xs = np.nonzero(a > 127)
    assert abs((xs.min() + xs.max()) / 2 - 128) < 4 and abs((ys.min() + ys.max()) / 2 - 128) < 4  # centré


def test_opaque_image_warns(tmp_path: Path):
    p = tmp_path / "opaque.jpg"
    Image.new("RGB", (100, 100), (255, 255, 255)).save(p)
    rep = image_service.analyze(p)
    assert any("alpha est absente" in w for w in rep.warnings)
    assert any("résolution est faible" in w for w in rep.warnings)


def test_reject_unknown_format(tmp_path: Path):
    p = tmp_path / "x.bmp"
    Image.new("RGB", (10, 10)).save(p)
    with pytest.raises(L3DError):
        image_service.load_image(p)


def test_plain_background_removed_but_inner_holes_kept(tmp_path: Path):
    from PIL import ImageDraw
    img = Image.new("RGB", (300, 300), (255, 255, 255))
    d = ImageDraw.Draw(img)
    d.ellipse((50, 50, 250, 250), fill=(90, 90, 90))
    d.ellipse((120, 120, 180, 180), fill=(255, 255, 255))   # zone blanche ENFERMÉE dans l'objet
    src = tmp_path / "fond_blanc.jpg"
    img.save(src, quality=95)
    alpha = image_service.plain_background_alpha(Image.open(src))
    assert alpha is not None
    assert alpha[5, 5] == 0 and alpha[100, 100] > 200 and alpha[150, 150] > 200
    out = image_service.prepare(src, tmp_path / "p", size=256)
    a = np.asarray(Image.open(out))[..., 3]
    assert a[0, 0] == 0 and a[128, 128] > 200


def test_relief_builder_is_watertight_with_inner_hole(tmp_path: Path):
    from app.integrations.glb.relief import build_relief
    yy, xx = np.mgrid[0:120, 0:120]
    r = np.hypot(xx - 60, yy - 60)
    depth = np.clip(1 - r / 50, 0, 1).astype(np.float32)
    alpha = ((r < 50) & (r > 15)).astype(np.uint8) * 255        # anneau : le trou central doit rester ouvert
    info = build_relief(depth, alpha, tmp_path / "r.glb", width_m=0.5, relief_ratio=0.1)
    m = trimesh.load(tmp_path / "r.glb", force="mesh")
    assert info["watertight"] and info["pixel_size_mm"] == round(0.5 / 120 * 1000, 4)
    ext = m.extents
    assert abs(ext[0] - 0.5 * 100 / 120) < 0.02 and ext[2] <= 0.5 * (0.1 + 0.01) + 1e-6
    centre = np.array([60 * 0.5 / 120, (120 - 60) * 0.5 / 120])
    dist = np.linalg.norm(m.vertices[:, :2] - centre, axis=1)
    assert dist.min() > 0.05                                         # trou central (r = 15 px ≈ 62 mm) : vide


def test_silhouette_fidelity_detects_match_and_mismatch(tmp_path: Path):
    from app.integrations.glb.relief import build_relief
    from app.services.fidelity import silhouette_fidelity
    yy, xx = np.mgrid[0:160, 0:160]
    alpha = (((xx - 80) / 70) ** 2 + ((yy - 80) / 35) ** 2 < 1).astype(np.uint8) * 255   # ellipse horizontale
    img = Image.fromarray(np.dstack([np.full((160, 160, 3), 128, np.uint8), alpha]), "RGBA")
    img.save(tmp_path / "in.png")
    build_relief(np.ones((160, 160), np.float32), alpha, tmp_path / "ok.glb")
    good = silhouette_fidelity(tmp_path / "ok.glb", tmp_path / "in.png")
    trimesh.creation.box(extents=(1, 1, 1)).export(tmp_path / "cube.glb")            # carré ≠ ellipse
    bad = silhouette_fidelity(tmp_path / "cube.glb", tmp_path / "in.png")
    assert good["score"] >= 90 and good["axis"] == "Z" and bad["score"] < good["score"] - 15
