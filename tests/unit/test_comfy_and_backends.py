"""Client ComfyUI et backend TripoSR contre les réponses réelles enregistrées au Sprint 0."""
import json
import threading
from pathlib import Path

import httpx
import pytest

from app.backends.comfy_workflow import inject, load_template, node_by_title
from app.backends.registry import BackendRegistry
from app.core.errors import ErrorCategory, L3DError
from app.integrations.comfyui.client import ComfyClient, ComfyState
from tests.conftest import RECORDINGS


def rec(name):
    return json.loads((RECORDINGS / name).read_text(encoding="utf-8"))


def client_with(handler) -> ComfyClient:
    c = ComfyClient("http://127.0.0.1:8188")
    c.http = httpx.Client(base_url=c.base_url, transport=httpx.MockTransport(handler))
    return c


def test_template_titles_and_injection():
    wf, sha = load_template("workflows/triposr_v1.api.json")
    assert len(sha) == 64
    out = inject(wf, {"L3D_SAMPLER.geometry_resolution": 320, "L3D_INPUT_IMAGE.image": "x.png"})
    assert node_by_title(out, "L3D_SAMPLER")["inputs"]["geometry_resolution"] == 320
    assert node_by_title(wf, "L3D_SAMPLER")["inputs"]["geometry_resolution"] == 256  # template intact
    # InvertMask obligatoire (MASK de LoadImage = 1 - alpha)
    assert node_by_title(out, "L3D_SAMPLER")["inputs"]["reference_mask"][0] == \
        next(k for k, n in out.items() if n["class_type"] == "InvertMask")
    with pytest.raises(L3DError):
        inject(wf, {"L3D_SAMPLER.inexistant": 1})


def test_status_available_and_offline():
    def ok(req):
        if req.url.path == "/system_stats":
            return httpx.Response(200, json=rec("system_stats.json"))
        return httpx.Response(200, json={"queue_running": [], "queue_pending": []})
    st = client_with(ok).status()
    assert st.state == ComfyState.AVAILABLE and st.version == "0.38.0" and st.vram_total_gb == 12.9

    def down(req):
        raise httpx.ConnectError("refused")
    assert client_with(down).status().state == ComfyState.OFFLINE


def test_submit_missing_node_is_workflow_missing():
    c = client_with(lambda req: httpx.Response(400, json=rec("prompt_error_missing_node.json")))
    with pytest.raises(L3DError) as e:
        c.submit({})
    assert e.value.category == ErrorCategory.WORKFLOW_MISSING


def test_submit_bad_input_lists_node_errors():
    c = client_with(lambda req: httpx.Response(400, json=rec("prompt_error_bad_input.json")))
    with pytest.raises(L3DError) as e:
        c.submit({})
    assert "absent.png" in e.value.cause


def test_wait_collects_outputs_from_history_without_websocket(monkeypatch):
    history = rec("history_success_triposr.json")
    pid = next(iter(history))

    def handler(req):
        return httpx.Response(200, json=history)
    c = client_with(handler)
    monkeypatch.setattr("websocket.create_connection", lambda *a, **k: (_ for _ in ()).throw(OSError("no ws")))
    monkeypatch.setattr("time.sleep", lambda s: None)
    res = c.wait(pid, timeout_s=5, cancel=threading.Event())
    assert res.outputs and res.outputs[0]["filename"].endswith(".obj") and res.outputs[0]["kind"] == "mesh"


def test_registry_has_triposr_and_coming_soon():
    reg = BackendRegistry()
    tri = reg.get("triposr")
    assert tri.available and not tri.capabilities.supports_seed and tri.capabilities.vertex_colors
    assert not next(p for p in tri.param_specs if p.key == "seed").enabled
    soon = [b for b in reg.all() if not b.available]
    assert {b.id for b in soon} == {"instantmesh", "spar3d"}   # aucun modèle sous licence excluant l'UE
    t2 = reg.get("trellis2")
    assert t2.available and t2.capabilities.pbr_textures and t2.capabilities.supports_seed
    assert [b.id for b in reg.all()][:2] == ["triposr", "trellis2"]
    assert reg.find("trellis2") is t2 and reg.find("generateur_inconnu") is None


def test_triposr_validate_detects_missing_model():
    oi = rec("object_info_triposr.json")

    def handler(req):
        p = req.url.path
        if p == "/system_stats":
            return httpx.Response(200, json=rec("system_stats.json"))
        if p == "/queue":
            return httpx.Response(200, json={"queue_running": [], "queue_pending": []})
        cls = p.rsplit("/", 1)[-1]
        return httpx.Response(200, json={cls: oi.get(cls)} if cls in oi else {})
    tri = BackendRegistry().get("triposr")
    diags = tri.validate_environment({"comfy": client_with(handler)})
    assert all(d.ok for d in diags), diags
    tri.model_file = "absent.ckpt"
    diags = tri.validate_environment({"comfy": client_with(handler)})
    assert any(d.label == "Modèle" and not d.ok for d in diags)
    tri.model_file = "triposr_model_tf5.ckpt"


def test_trellis2_template_injection():
    wf, _ = load_template("workflows/trellis2_v1.api.json")
    out = inject(wf, {"L3D_UPSAMPLE.target_resolution": 1536, "L3D_DECIMATE.target_face_count": 50000})
    assert node_by_title(out, "L3D_UPSAMPLE")["inputs"]["target_resolution"] == 1536
    # toutes les références de liens pointent vers des nœuds existants
    for nid, n in wf.items():
        for v in n["inputs"].values():
            if isinstance(v, list) and len(v) == 2 and isinstance(v[0], str):
                assert v[0] in wf, (nid, v)


def test_inject_dynamic_combo_subinput():
    wf, _ = load_template("workflows/trellis2_v1.api.json")
    out = inject(wf, {"L3D_REMESH.sign_mode.drop_inverted_components": True, "L3D_REMESH.smooth_iters": 5})
    assert node_by_title(out, "L3D_REMESH")["inputs"]["sign_mode.drop_inverted_components"] is True
    assert node_by_title(out, "L3D_REMESH")["inputs"]["smooth_iters"] == 5


def test_trellis2_ao_optional():
    from app.backends.comfy_workflow import remove_node
    wf, _ = load_template("workflows/trellis2_v1.api.json")
    out = remove_node(wf, "L3D_BAKE_AO")
    assert not any(n["_meta"]["title"] == "L3D_BAKE_AO" for n in out.values())
    assert "occlusion" not in node_by_title(out, "L3D_APPLY_TEXTURES")["inputs"]
    assert "base_color" in node_by_title(out, "L3D_APPLY_TEXTURES")["inputs"]
    assert any(n["_meta"]["title"] == "L3D_BAKE_AO" for n in wf.values())   # template intact


def test_pixal3d_multiview_workflow():
    from app.backends.comfy_workflow import inject
    be = BackendRegistry().get("pixal3d_mv")
    assert be.capabilities.multi_view_input and be.available
    wf, _ = load_template("workflows/trellis2_v1.api.json")
    be._view_refs = {"left": "l.png", "back": "b.png"}
    out = be.transform_workflow(inject(wf, {}), {**be.default_params()})
    cond = node_by_title(out, "L3D_CONDITIONING")
    assert cond["class_type"] == "Pixal3DMultiViewConditioning"
    assert set(cond["inputs"]) >= {"front", "left", "back", "clip_vision_model", "fov"} and "right" not in cond["inputs"]
    for nid, n in out.items():                       # tous les liens pointent vers des nœuds existants
        for v in n["inputs"].values():
            if isinstance(v, list) and len(v) == 2 and isinstance(v[0], str):
                assert v[0] in out, (nid, v)
    be._view_refs = {}


def test_trellis2_geometry_only_removes_texture_branch():
    from app.backends.comfy_workflow import inject
    be = BackendRegistry().get("trellis2")
    wf, _ = load_template("workflows/trellis2_v1.api.json")
    out = be.transform_workflow(inject(wf, {}), be.default_params())   # défaut : sans textures
    titles = {n["_meta"]["title"] for n in out.values()}
    assert not titles & set(be.TEXTURE_NODES)
    assert node_by_title(out, "L3D_FINAL_NORMALS")["inputs"]["mesh"][0] in out
    for nid, n in out.items():
        for v in n["inputs"].values():
            if isinstance(v, list) and len(v) == 2 and isinstance(v[0], str):
                assert v[0] in out, (nid, v)
    full = be.transform_workflow(inject(wf, {}), {**be.default_params(), "with_textures": True})
    assert "L3D_BAKE_PBR" in {n["_meta"]["title"] for n in full.values()}


def test_trellis2_sharpness_levels():
    from app.backends.trellis2 import SHARPNESS, extraction_settings
    be = BackendRegistry().get("trellis2")
    p = be.default_params()
    assert p["sharpness"] == "net"
    net = extraction_settings(p)
    assert net == {"sharpness": "net", "smooth_iters": 2, "qef": True, "project_back": 0.0, "crease_angle": 35.0,
                   "precluster": 2_000_000}
    assert extraction_settings({**p, "sharpness": "doux"})["smooth_iters"] == 8
    # les réglages fins ne comptent qu'en « personnalisé »
    assert extraction_settings({**p, "remesh_smooth": 15})["smooth_iters"] == 2
    perso = extraction_settings({**p, "sharpness": "personnalisé", "remesh_smooth": 15, "remesh_qef": False,
                                 "remesh_project_back": 0.3, "crease_angle": 60.0})
    assert perso == {"sharpness": "personnalisé", "smooth_iters": 15, "qef": False, "project_back": 0.3,
                     "crease_angle": 60.0, "precluster": 2_000_000}
    assert be.run_label({**p, "sharpness": "très net"}).endswith("_tresnet")
    assert set(SHARPNESS) < set(next(s for s in be.param_specs if s.key == "sharpness").choices)


def test_trellis2_extraction_injects_in_both_modes():
    from app.backends.comfy_workflow import inject
    from app.backends.trellis2 import extraction_settings
    be = BackendRegistry().get("trellis2")
    wf, _ = load_template("workflows/trellis2_v1.api.json")
    ext = extraction_settings({"sharpness": "brut"})
    values = {"L3D_REMESH.smooth_iters": ext["smooth_iters"], "L3D_REMESH.sign_mode.qef": ext["qef"],
              "L3D_REMESH.project_back": ext["project_back"], "L3D_SMOOTH_NORMALS.crease_angle": ext["crease_angle"],
              "L3D_FINAL_NORMALS.crease_angle": ext["crease_angle"]}
    for textures in (False, True):
        out = inject(be.transform_workflow(wf, {**be.default_params(), "with_textures": textures}), values)
        remesh = node_by_title(out, "L3D_REMESH")["inputs"]
        assert (remesh["smooth_iters"], remesh["sign_mode.qef"], remesh["project_back"]) == (0, True, 1.0)
        assert node_by_title(out, "L3D_FINAL_NORMALS")["inputs"]["crease_angle"] == 35.0


def test_legacy_user_preset_keeps_its_smoothing(tmp_path, monkeypatch):
    from app.services import preset_service
    path = tmp_path / "presets.toml"
    path.write_text('[presets.user_vieux]\nlabel = "Vieux"\nbackend = "trellis2"\n'
                    '[presets.user_vieux.params]\nremesh_smooth = 6\n', encoding="utf-8")
    monkeypatch.setattr(preset_service, "user_presets_path", lambda: path)
    presets = preset_service.load_presets()
    assert presets["user_vieux"]["params"]["sharpness"] == "personnalisé"
    assert all("remesh_smooth" not in p["params"] for p in presets.values() if not p["user"])


# ---- attente sans limite de durée : surveillance de ComfyUI à la place --------------------------------------------
class _Clock:
    """Horloge simulée : chaque sleep avance le temps, sans attendre réellement."""
    def __init__(self):
        self.t = 1000.0

    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.t += s


def _no_ws_client(monkeypatch, handler):
    from app.integrations.comfyui import client as mod
    clock = _Clock()
    monkeypatch.setattr(mod.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(mod.time, "sleep", clock.sleep)
    monkeypatch.setattr(mod.websocket, "create_connection", lambda *a, **k: (_ for _ in ()).throw(OSError("no ws")))
    return client_with(handler), clock


def test_wait_without_limit_finishes_long_job(monkeypatch):
    calls = {"n": 0}

    def handler(req):
        if req.url.path == "/queue":
            return httpx.Response(200, json={"queue_running": [[1, "p1", {}, {}, []]], "queue_pending": []})
        calls["n"] += 1
        done = calls["n"] > 1200            # ~40 min simulées : bien au-delà de l'ancienne limite de 900 s
        return httpx.Response(200, json={"p1": {"status": {"completed": True}, "outputs": {}}} if done else {})
    c, clock = _no_ws_client(monkeypatch, handler)
    res = c.wait("p1", cancel=threading.Event())
    assert res.prompt_id == "p1" and clock.t - 1000 > 2000


def test_wait_stops_when_comfyui_unreachable(monkeypatch):
    def handler(req):
        raise httpx.ConnectError("refused")
    c, clock = _no_ws_client(monkeypatch, handler)
    with pytest.raises(L3DError) as e:
        c.wait("p1", cancel=threading.Event())
    assert e.value.category == ErrorCategory.COMFYUI_OFFLINE
    assert clock.t - 1000 <= ComfyClient.UNREACHABLE_LIMIT_S + 10


def test_wait_stops_when_task_disappears(monkeypatch):
    def handler(req):
        if req.url.path == "/queue":
            return httpx.Response(200, json={"queue_running": [], "queue_pending": []})
        return httpx.Response(200, json={})
    c, clock = _no_ws_client(monkeypatch, handler)
    with pytest.raises(L3DError) as e:
        c.wait("p1", cancel=threading.Event())
    assert e.value.category == ErrorCategory.COMFYUI_API_ERROR and "disparu" in e.value.message


def test_trellis2_remesh_fallback_768_to_512():
    """Manque de mémoire au remaillage à 768 (défaut) : nouvel essai à 512 au lieu d'un échec (mesuré sur c5)."""
    be = BackendRegistry().get("trellis2")
    err = "La génération a échoué dans ComfyUI (RemeshMesh (nœud 50)). OutOfMemoryError: Allocation on device 0"
    assert be.fallback_params({"remesh_resolution": 768}, err)["remesh_resolution"] == 512
    assert be.fallback_params({"remesh_resolution": 1024}, err)["remesh_resolution"] == 768
    assert be.fallback_params({"remesh_resolution": 512}, err) is None        # plus rien à alléger
    other = "La génération a échoué dans ComfyUI (KSampler (nœud 33)). OutOfMemoryError"
    assert be.fallback_params({"remesh_resolution": 768}, other) is None     # échec ailleurs : pas ce repli


# ---- « Guider TRELLIS.2 par la CAO » --------------------------------------------------------------------------------
_FIXTURES = __import__("pathlib").Path(__file__).resolve().parents[1] / "fixtures" / "trellis2_libre"


def test_trellis2_free_mode_workflow_unchanged(tmp_path):
    """Case « Guider par la CAO » décochée : flux soumis identique, octet pour octet, à celui d'avant le guidage
    (flux figés avant la modification, tests/fixtures/trellis2_libre)."""
    import json

    from tests.unit._trellis2_capture import CASES, capture
    for name, params in CASES.items():
        for extra in ({}, {"guide_cad": False, "guide_run": "run_003", "guide_denoise": 0.5}):
            d = tmp_path / f"{name}_{len(extra)}"
            d.mkdir()
            wf = capture({**params, **extra}, d)
            got = json.dumps(wf, indent=1, ensure_ascii=False, sort_keys=True)
            assert got == (_FIXTURES / f"{name}.json").read_text(encoding="utf-8"), name


def test_trellis2_guided_workflow():
    from app.backends.comfy_workflow import load_template
    from app.backends.trellis2 import guided_workflow
    wf, _ = load_template("workflows/trellis2_v1.api.json")
    out = guided_workflow(wf, "local3d/0123/structure_cao.npy", 0.3)
    assert not any(n["class_type"] == "EmptyTrellis2LatentStructure" for n in out.values())
    assert out["950"] == {"class_type": "L3DLoadStructure", "_meta": {"title": "L3D_STRUCTURE_GRID"},
                          "inputs": {"grid": "local3d/0123/structure_cao.npy"}}
    assert out["951"]["inputs"] == {"voxel": ["950", 0], "encoder_name": "ss_enc_conv3d_16l8_fp16.safetensors"}
    s = node_by_title(out, "L3D_SAMPLER_STRUCTURE")["inputs"]
    assert s["latent_image"] == ["951", 0] and s["denoise"] == 0.3
    changed = {k for k in wf if k in out and wf[k] != out[k]}
    assert changed == {"24"} and set(wf) - set(out) == {"23"}          # rien d'autre ne bouge
    assert node_by_title(wf, "L3D_SAMPLER_STRUCTURE")["inputs"]["denoise"] == 1.0   # modèle non modifié


def test_trellis2_guided_run_uploads_grid_and_traces(tmp_path):
    """Run guidé : grille du solide calculée, envoyée comme la photo, branchée sur le KSampler de structure ;
    paramètres enregistrés inchangés."""
    import numpy as np
    import trimesh
    from types import SimpleNamespace

    from tests.unit._trellis2_capture import capture
    proj = tmp_path / "proj"
    cad = proj / "generated" / "cad_parts" / "run_002" / "cad"
    cad.mkdir(parents=True)
    trimesh.creation.box((1.0, 0.6, 0.1)).export(cad / "parts.glb")
    (cad / "cad_design.json").write_text('{"revision": 2}', encoding="utf-8")
    runrec = SimpleNamespace(backend_id="cad_parts", run_dir="generated/cad_parts/run_002")
    ps = SimpleNamespace(project=SimpleNamespace(run=lambda rid: runrec if rid == "run_002" else None),
                         abs=lambda rel: proj / rel, rel=lambda p: str(p.relative_to(proj)).replace("\\", "/"))
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    params = {"guide_cad": True, "guide_run": "run_002", "guide_denoise": 0.25}
    wf = capture(params, run_dir, {"project": ps})
    assert node_by_title(wf, "L3D_STRUCTURE_GRID")["inputs"]["grid"] == "local3d/01234567/structure_cao.npy"
    assert node_by_title(wf, "L3D_SAMPLER_STRUCTURE")["inputs"]["denoise"] == 0.25
    g = np.load(run_dir / "structure_cao.npy")
    assert g.shape == (64, 64, 64) and g.any()
    assert "guide_grid_ref" not in params                               # dict d'origine intact


def test_trellis2_guided_errors(tmp_path):
    from types import SimpleNamespace

    import pytest
    from tests.unit._trellis2_capture import capture
    ps = SimpleNamespace(project=SimpleNamespace(run=lambda rid: None), abs=lambda rel: tmp_path / rel)
    with pytest.raises(L3DError, match="Solide CAO introuvable"):
        capture({"guide_cad": True, "guide_run": "run_009"}, tmp_path, {"project": ps})
    be = BackendRegistry().get("trellis2")
    assert be.run_label({"guide_cad": True, "guide_run": "run_002"}).endswith("_cao0.3")
    assert "_cao" not in be.run_label({"guide_cad": False, "guide_run": "run_002"})
