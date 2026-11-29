"""Générateur « Objet manufacturé — pièces CAO » : planche → pièces séparées, angles vifs, perçages, STEP + GLB."""
import threading

import numpy as np
import pytest
import trimesh
from PIL import Image, ImageDraw

from app.backends.base import GenerationContext
from app.backends.registry import BackendRegistry
from app.geometry.parts import fit_circle, sheet_parts, straighten

cq = pytest.importorskip("cadquery")


def _sheet(path, transparent=False):
    """Planche synthétique : plaque rectangulaire percée d'un trou rond + disque séparé, fond uni."""
    bg = (0, 0, 0, 0) if transparent else (236, 237, 239, 255)
    im = Image.new("RGBA", (600, 400), bg)
    d = ImageDraw.Draw(im)
    d.rectangle((40, 60, 340, 300), fill=(120, 80, 200, 255))
    d.ellipse((150, 140, 230, 220), fill=bg)                     # perçage rond
    d.ellipse((420, 120, 540, 240), fill=(240, 180, 60, 255))    # disque séparé
    im.save(path)
    return path


def test_straighten_aligns_nearly_horizontal_and_vertical_edges():
    poly = np.array([[0, 0], [1.5, 100], [101, 98], [100, -1], [0, 0]], float)   # (ligne, colonne)
    s = straighten(poly, 4.0)
    assert s[1, 0] == s[0, 0]                 # quasi horizontal → aligné
    assert s[2, 1] == s[1, 1]                 # quasi vertical → aligné
    assert (s[-1] == s[0]).all()


def test_fit_circle_recognises_circles_only():
    t = np.linspace(0, 2 * np.pi, 200)
    circle = np.c_[50 + 20 * np.sin(t), 80 + 20 * np.cos(t)]
    assert fit_circle(circle)[2] == pytest.approx(20, rel=0.02)
    square = np.array([[0, 0], [0, 40], [40, 40], [40, 0]], float)
    assert fit_circle(square) is None


@pytest.mark.parametrize("transparent", [False, True])
def test_sheet_parts_detects_plate_with_hole_and_disc(tmp_path, transparent):
    parts, meta = sheet_parts(_sheet(tmp_path / "s.png", transparent))
    assert meta["pieces_detectees"] == 2
    plate, disc = parts                        # plus grande pièce d'abord
    assert plate.profile.points and len(plate.profile.points) == 4      # rectangle redressé : 4 coins
    assert len(plate.cuts) == 1 and plate.cuts[0].profile.circle        # perçage rond exact
    assert disc.profile.circle and disc.kind == "disque"


def test_build_assembly_writes_step_and_separate_closed_parts(tmp_path):
    from app.geometry.cad import build_assembly
    parts, _ = sheet_parts(_sheet(tmp_path / "s.png"))
    rep = build_assembly(parts, tmp_path / "out")
    assert rep["step"].exists() and rep["glb"].exists()
    scene = trimesh.load(rep["glb"], force="scene")
    assert len(scene.geometry) == 2                                       # pièces séparées
    for g in scene.geometry.values():
        assert g.is_watertight and g.is_winding_consistent                # solide fermé, orientation cohérente
        merged = g.copy()
        merged.merge_vertices()
        assert len(merged.vertices) == len(g.vertices)                    # déjà soudé : maillage relié (Blender)
    import pygltflib
    gltf = pygltflib.GLTF2().load(str(rep["glb"]))
    assert all(pr.attributes.NORMAL is None for m in gltf.meshes for pr in m.primitives)   # pas de normales
    assert all(d["fermee"] and d["orientation_coherente"] for d in rep["detail"])
    assert all(d["sommets"] < d["sommets_avant_soudure"] and d["aretes_vives"] > 0 for d in rep["detail"])
    assert rep["faces_total"] < 2000                                      # maillages simples
    assert set(rep["timings_s"]) == {"solides", "export_step", "tessellation_glb"}


def test_backend_registered_and_runs_sheet_mode(tmp_path):
    be = BackendRegistry().get("cad_parts")
    assert be.available and not be.capabilities.requires_cuda
    states = []
    ctx = GenerationContext(input_image=_sheet(tmp_path / "s.png"), run_dir=tmp_path, params={},
                            project_id="p", job_id="j", timeout_s=None, cancel=threading.Event(),
                            on_state=lambda s, m: states.append(s))
    out = be.run(ctx, {"comfy": None, "project": None})
    assert out.native_output.suffix == ".step" and out.raw_glb.name == "raw.glb"
    assert out.metadata["keep_parts"] is True and len(out.metadata["pieces"]) == 2
    assert be.run_label({}) == "cao_planche_ar0"
    assert "COLLECTING_OUTPUTS" in states


def test_photo_mode_without_ai_mesh_explains_what_to_do(tmp_path):
    from app.core.errors import L3DError
    be = BackendRegistry().get("cad_parts")
    ctx = GenerationContext(input_image=_sheet(tmp_path / "s.png"), run_dir=tmp_path,
                            params={"source": "photo + maillage IA"}, project_id="p", job_id="j", timeout_s=None,
                            cancel=threading.Event(), on_state=lambda s, m: None)
    with pytest.raises(L3DError) as e:
        be.run(ctx, {"comfy": None, "project": None})
    assert "Projet indisponible" in e.value.message or "maillage IA" in e.value.message


def test_canonical_orientation_stands_a_lying_object_up():
    from app.geometry.parts import canonical_orientation
    import trimesh as tm
    # plaque couchée comme TRELLIS.2 : largeur X 0.5, épaisseur Y 0.1, hauteur Z 1.0 ; photo : portrait 1:2
    box = tm.creation.box(extents=(0.5, 0.1, 1.0))
    pts, _ = tm.sample.sample_surface(box, 50000, seed=0)
    alpha = np.zeros((400, 400), bool)
    alpha[100:300, 150:250] = True
    rot, iou = canonical_orientation(pts, alpha)
    ext = np.ptp(pts @ rot.T, axis=0)
    assert iou > 0.8
    assert ext[2] == pytest.approx(0.1, abs=1e-3)       # épaisseur vers l'observateur
    assert ext[1] == pytest.approx(1.0, abs=1e-3)       # debout
