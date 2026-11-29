"""GLB « pièces CAO » retouchable dans Blender (D5 de la campagne du 2026-10-19) : sommets soudés, sans normales,
orientation cohérente ; dans Blender 5.x, import par défaut puis Biseau appliqué directement (sans nettoyage)."""
import json
import shutil
import subprocess
from pathlib import Path

import pygltflib
import pytest
import trimesh

from app.geometry import design as D
from app.geometry import travail as T
from app.geometry import primitives as G

ROOT = Path(__file__).resolve().parents[2]
EXAMPLE = ROOT / "tests" / "fixtures" / "cad" / "exemple_cad_design_cassette.json"
cq = pytest.importorskip("cadquery")


def cassette_v3() -> dict:
    """Cassette d'exemple + coins arrondis, ouverture ronde, creux et relief (formes de la campagne)."""
    t = T.from_design(D.load_design(EXAMPLE), "r", None)
    w = T.Work(t)
    vol = next(f for f in t["formes"] if f["role"] == "volume_principal")
    x0, y0, x1, y1 = G.bbox(vol["geometrie"])
    w.set_geometry(vol["id"], G.rectangle_from_box(x0, y0, x1, y1) | {"rayon_coin": 0.03 * (x1 - x0)})
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    w.add(G.rectangle_from_box(cx - 0.3 * (x1 - x0), cy - 0.25 * (y1 - y0), cx + 0.3 * (x1 - x0), cy),
          "creux")
    w.add(G.rectangle_from_box(cx - 0.3 * (x1 - x0), cy + 0.2 * (y1 - y0), cx + 0.3 * (x1 - x0),
                               cy + 0.35 * (y1 - y0)), "relief")
    return T.to_design(t)[0]


def test_glb_soude_sans_normales(tmp_path):
    rep = D.build_design(cassette_v3(), tmp_path / "b")
    scene = trimesh.load(rep["glb"], force="scene")
    for g in scene.geometry.values():
        assert g.is_watertight and g.is_winding_consistent
        m = g.copy()
        m.merge_vertices()
        assert len(m.vertices) == len(g.vertices)                        # aucun sommet confondu
    gltf = pygltflib.GLTF2().load(str(rep["glb"]))
    assert all(pr.attributes.NORMAL is None for m in gltf.meshes for pr in m.primitives)
    d = rep["detail"][0]
    assert d["sommets"] < d["sommets_avant_soudure"] and d["aretes_vives"] > 0 and d["fermee"]


def _blender() -> str | None:
    for c in (shutil.which("blender"), r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"):
        if c and Path(c).exists():
            return c
    return None


@pytest.mark.skipif(_blender() is None, reason="Blender absent")
def test_biseau_direct_dans_blender(tmp_path):
    rep = D.build_design(cassette_v3(), tmp_path / "b")
    out = tmp_path / "res.json"
    subprocess.run([_blender(), "-b", "--factory-startup", "--python",
                    str(ROOT / "tests" / "blender" / "check_glb_editable.py"), "--", str(rep["glb"]), str(out)],
                   check=True, capture_output=True, timeout=300)
    r = json.loads(out.read_text(encoding="utf-8"))["objets"][0]
    assert r["avant"]["aretes_non_variete"] == 0 and r["avant"]["sommets_confondus"] == 0   # relié tel qu'importé
    assert r["biseau_actif"] and r["avec_biseau"]["aretes_non_variete"] == 0                 # Biseau direct, propre
    assert r["aretes_vives_marquees"] > 0                                                     # lissage par angle


@pytest.mark.skipif(_blender() is None, reason="Blender absent")
def test_etape_blender_faces_planes_en_polygones(tmp_path):
    """Étape Blender pièces CAO : dissolution limitée → Biseau libre de la largeur demandée, maillage fermé,
    nettement moins de pointes qu'en triangles."""
    rep = D.build_design(cassette_v3(), tmp_path / "b")
    out = tmp_path / "res.json"
    subprocess.run([_blender(), "-b", "--factory-startup", "--python",
                    str(ROOT / "tests" / "blender" / "check_parts_dissolve.py"), "--", str(rep["glb"]), str(out)],
                   check=True, capture_output=True, timeout=300)
    r = json.loads(out.read_text(encoding="utf-8"))
    assert r["dissolution"]["faces_apres"] < r["dissolution"]["faces_avant"] / 2
    assert r["aretes_vives"] > 0
    b, t = r["biseau_libre"], r["biseau_libre_triangles"]
    assert b["non_variete"] == 0 and b["decalage_median"] == pytest.approx(0.01, rel=0.05)
    # pointes (sommets décalés de plus de 2 × la largeur) : au moins deux fois moins nombreuses qu'en triangles ;
    # il en reste aux coins aigus des contours polygonaux (étirement normal d'un biseau non bridé)
    assert b["decalages_sup_2x"] <= t["decalages_sup_2x"] / 2


def test_profil_pieces_cao_active_la_dissolution():
    from app.services.blender_service import load_profiles
    assert load_profiles()["pieces_cao"]["planar_dissolve_deg"] == 1.0
