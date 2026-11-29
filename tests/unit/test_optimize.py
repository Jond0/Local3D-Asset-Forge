"""Bouton « Optimiser » : plan des variantes, juge, ré-extraction depuis la surface IA."""
import trimesh

from app.backends.comfy_workflow import inject, load_template, node_by_title
from app.backends.registry import BackendRegistry
from app.services import optimize
from app.services.progress import regime

SURFACE = {"model_file": "local3d_surface/trellis2_00001_.glb [output]", "resolution": 1536}


def _plan(params, meta, budget, seconds=100.0, used=frozenset()):
    return optimize.plan(params, meta, supports_seed=True, generation_s=seconds, budget_s=budget, used_seeds=set(used))


def test_plan_tries_only_sharper_extractions_then_seeds():
    p = _plan({"seed": 42, "sharpness": "net"}, {"surface": SURFACE, "extraction": {"sharpness": "net"}}, 180)
    kinds = [(c.kind, c.params.get("sharpness"), c.params.get("seed")) for c in p.candidates]
    assert kinds == [("extraction", "très net", 42), ("extraction", "brut", 42), ("seed", "net", 43)]
    ext = p.candidates[0].params
    assert ext["surface_source"] == SURFACE["model_file"] and ext["surface_resolution"] == 1536
    assert "surface_source" not in p.candidates[2].params           # une seed relance toute la génération
    assert p.seconds <= 180


def test_plan_never_rounds_and_skips_used_seeds():
    p = _plan({"seed": 1, "sharpness": "brut"}, {"surface": SURFACE, "extraction": {"sharpness": "brut"}}, 600,
              used={2, 3})
    assert all(c.kind == "seed" for c in p.candidates)              # « brut » : rien de plus net
    assert [c.params["seed"] for c in p.candidates[:2]] == [4, 5]


def test_plan_without_surface_or_with_textures_explains():
    p = _plan({"seed": 1, "sharpness": "net"}, {}, 60, seconds=300)
    assert not p.candidates and len(p.notes) == 2                   # pas de surface, génération trop longue
    p = _plan({"seed": 1, "sharpness": "net", "with_textures": True}, {"surface": SURFACE}, 60, seconds=300)
    assert "textures" in p.notes[0]


def test_judge_prefers_clean_mesh_at_equal_silhouette():
    clean = {"silhouette": 0.94, "defauts": 119.0, "lignes_pct": 15.8}
    messy = {"silhouette": 0.94, "defauts": 251.0, "lignes_pct": 29.1}   # mesures réelles (cassette, seeds 4 / 1)
    ranked = optimize.rank([{"run_id": "a", "label": "", "measures": messy},
                            {"run_id": "b", "label": "", "measures": clean}])
    assert ranked[0]["run_id"] == "b"
    assert set(ranked[0]["score"]) == {"silhouette", "proprete", "total", "aretes_vives"}


def test_sharp_lines_on_a_box():
    box = trimesh.creation.box()
    s = optimize.sharp_lines(box)
    assert s["lignes_pct"] > 50 and s["isolees_pct"] == 0           # 12 arêtes à 90°, reliées


def test_reextraction_workflow_keeps_only_extraction():
    be = BackendRegistry().get("trellis2")
    wf, _ = load_template("workflows/trellis2_v1.api.json")
    params = {**be.default_params(), "surface_source": SURFACE["model_file"], "surface_resolution": 1536}
    out = be.transform_workflow(inject(wf, {"L3D_REMESH.project_back": 1.0}), params)
    titles = {n["_meta"]["title"] for n in out.values()}
    assert titles == {"L3D_LOAD_SURFACE", "L3D_SURFACE_MESH", "L3D_REMESH", "L3D_DECIMATE", "L3D_SMOOTH_NORMALS",
                      "L3D_FINAL_NORMALS", "L3D_OUTPUT", "L3D_OUTPUT_HD"}
    assert node_by_title(out, "L3D_LOAD_SURFACE")["inputs"]["model_file"] == SURFACE["model_file"]
    assert node_by_title(out, "L3D_REMESH")["inputs"]["project_back"] == 1.0
    for nid, n in out.items():
        for v in n["inputs"].values():
            if isinstance(v, list) and len(v) == 2 and isinstance(v[0], str):
                assert v[0] in out, (nid, v)
    assert regime("L3D_REMESH", out).startswith("r1536_")          # même estimation que la génération
    # génération normale : la surface est enregistrée, sauf si l'option est coupée
    normal = be.transform_workflow(inject(wf, {}), be.default_params())
    assert "L3D_OUTPUT_SURFACE" in {n["_meta"]["title"] for n in normal.values()}
    off = be.transform_workflow(inject(wf, {}), {**be.default_params(), "keep_surface": False})
    assert "L3D_OUTPUT_SURFACE" not in {n["_meta"]["title"] for n in off.values()}


def test_pixal3d_reextraction_drops_views():
    be = BackendRegistry().get("pixal3d_mv")
    wf, _ = load_template("workflows/trellis2_v1.api.json")
    be._view_refs = {"left": "l.png"}
    out = be.transform_workflow(inject(wf, {}), {**be.default_params(), "surface_source": SURFACE["model_file"]})
    be._view_refs = {}
    assert not any(n["_meta"]["title"].startswith(("L3D_VIEW", "L3D_CONDITIONING")) for n in out.values())


def test_prune_surfaces_keeps_most_recent(tmp_path):
    import os
    from app.core.config import MachineConfig
    folder = tmp_path / "ComfyUI" / "output" / "local3d_surface"
    folder.mkdir(parents=True)
    for i in range(8):
        f = folder / f"trellis2_{i:05}_.glb"
        f.write_bytes(b"x")
        os.utime(f, (1000 + i, 1000 + i))
    cfg = MachineConfig(comfyui_root=str(tmp_path))
    assert optimize.prune_surfaces(cfg, keep=3) == 5
    assert sorted(p.name for p in folder.iterdir()) == ["trellis2_00005_.glb", "trellis2_00006_.glb",
                                                        "trellis2_00007_.glb"]
    assert optimize.surface_available(cfg, "local3d_surface/trellis2_00007_.glb [output]") is True
    assert optimize.prune_surfaces(MachineConfig(comfyui_root=str(tmp_path), comfyui_mode="remote")) == 0
