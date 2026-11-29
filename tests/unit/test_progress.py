"""Estimation du temps de génération : régimes de réglages, médiane, étape plus longue que prévu."""
import json

from app.backends.comfy_workflow import inject, load_template
from app.services import progress
from app.services.progress import ProgressTracker, expected_seconds, regime, save_timings, seed_from_runs


def _wf(pb: float, res: int = 1536):
    wf, _ = load_template("workflows/trellis2_v1.api.json")
    return inject(wf, {"L3D_REMESH.project_back": pb, "L3D_UPSAMPLE.target_resolution": res})


def test_remesh_estimate_depends_on_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(progress, "timings_path", lambda: tmp_path / "t.json")
    net, tres = _wf(0.0, 1024), _wf(0.5, 1536)
    assert regime("L3D_REMESH", net) != regime("L3D_REMESH", tres)
    assert regime("L3D_CONDITIONING", net) == ""
    save_timings("trellis2", {"L3D_REMESH": 15.0}, net)
    save_timings("trellis2", {"L3D_REMESH": 430.0}, tres)
    assert expected_seconds("trellis2", "L3D_REMESH", regime("L3D_REMESH", net)) == 15.0
    assert expected_seconds("trellis2", "L3D_REMESH", regime("L3D_REMESH", tres)) == 430.0


def test_median_ignores_one_slowed_run(tmp_path, monkeypatch):
    monkeypatch.setattr(progress, "timings_path", lambda: tmp_path / "t.json")
    wf = _wf(0.5)
    for s in (420, 430, 1194, 426):          # 1194 s : run ralenti par un autre calcul sur la carte
        save_timings("trellis2", {"L3D_REMESH": s}, wf)
    assert expected_seconds("trellis2", "L3D_REMESH", regime("L3D_REMESH", wf)) == 428.0
    for s in range(10):
        save_timings("trellis2", {"L3D_REMESH": 400 + s}, wf)
    hist = json.loads((tmp_path / "t.json").read_text())["trellis2"]["L3D_REMESH"][regime("L3D_REMESH", wf)]
    assert len(hist) == progress.HISTORY


def test_overrunning_step_extends_estimate(tmp_path, monkeypatch):
    monkeypatch.setattr(progress, "timings_path", lambda: tmp_path / "t.json")
    clock = {"t": 100.0}
    monkeypatch.setattr(progress.time, "monotonic", lambda: clock["t"])
    wf = _wf(0.5)
    tr = ProgressTracker(wf, "trellis2")
    remesh = next(k for k, n in wf.items() if n["_meta"]["title"] == "L3D_REMESH")
    for nid in wf:
        if nid != remesh:
            tr.expected[nid] = 0.0
    tr.expected[remesh] = 100.0
    tr.on_event({"type": "executing", "data": {"node": remesh}})
    clock["t"] += 300                         # trois fois plus long que prévu
    pct, label, remaining = tr.snapshot()
    assert label == "Remaillage" and pct < 99
    assert tr.expected[remesh] >= 300 / 0.9 - 1e-6
    assert remaining is not None and remaining > 0


def test_seed_from_existing_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(progress, "timings_path", lambda: tmp_path / "t.json")
    run = tmp_path / "projets" / "p1" / "generated" / "trellis2" / "run_001"
    run.mkdir(parents=True)
    wf = _wf(0.0, 1024)
    (run / "workflow.api.json").write_text(json.dumps(wf), encoding="utf-8")
    # format réel de timings.json : temps par titre d'étape
    (run / "timings.json").write_text(json.dumps({"total_s": 60, "nodes_s": {"L3D_REMESH": 17.0}}), encoding="utf-8")
    assert seed_from_runs(tmp_path / "projets") == 1
    assert expected_seconds("trellis2", "L3D_REMESH", regime("L3D_REMESH", wf)) == 17.0
    assert seed_from_runs(tmp_path / "projets") == 0          # une seule fois
