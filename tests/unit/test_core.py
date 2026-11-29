from pathlib import Path

from app.core.errors import ErrorCategory, L3DError, classify_backend_message
from app.core.logging import EventLog
from app.core.paths import atomic_write_json, from_relative, slugify, to_relative, unique_path


def test_slugify_accents_and_symbols():
    assert slugify("Robot rouillé #01") == "robot_rouille_01"
    assert slugify("  Été — Vase !!  ") == "ete_vase"
    assert slugify("###", fallback="asset") == "asset"


def test_relative_paths_roundtrip(tmp_path: Path):
    root = tmp_path / "projet é"
    f = root / "generated" / "triposr" / "run_001" / "raw.glb"
    f.parent.mkdir(parents=True)
    f.write_bytes(b"x")
    rel = to_relative(f, root)
    assert rel == "generated/triposr/run_001/raw.glb"
    assert from_relative(rel, root) == f.resolve()


def test_unique_path_never_overwrites(tmp_path: Path):
    p = tmp_path / "a.glb"
    assert unique_path(p) == p
    p.write_bytes(b"1")
    assert unique_path(p).name == "a_2.glb"


def test_atomic_write_json(tmp_path: Path):
    p = tmp_path / "x" / "data.json"
    atomic_write_json(p, {"é": 1})
    assert p.read_text(encoding="utf-8").startswith("{")
    assert not list(p.parent.glob("*.tmp"))


def test_error_classification():
    assert classify_backend_message("torch.OutOfMemoryError: CUDA out of memory") == ErrorCategory.OUT_OF_VRAM
    assert classify_backend_message("Error(s) in loading state_dict for TSR") == ErrorCategory.MODEL_MISSING
    assert classify_backend_message("CUDA error: device-side assert") == ErrorCategory.CUDA_ERROR


def test_error_user_text_contains_everything():
    e = L3DError(ErrorCategory.WORKFLOW_MISSING, "La génération TripoSR a échoué.", cause="nœud manquant",
                 job_id="job_1", log_path="logs/comfyui.jsonl")
    t = e.user_text()
    for part in ("Cause probable", "nœud manquant", "Action recommandée", "job_1", "logs/comfyui.jsonl"):
        assert part in t


def test_log_writes_channels_and_masks_home(tmp_path: Path):
    log = EventLog(tmp_path, "pid")
    log.error("comp", "boom", channel="comfyui", data={"path": str(Path.home() / "secret"), "token": "token=abc"})
    assert (tmp_path / "comfyui.jsonl").exists()
    assert (tmp_path / "app.jsonl").exists()
    assert (tmp_path / "errors.jsonl").exists()
    text = (tmp_path / "errors.jsonl").read_text(encoding="utf-8")
    assert str(Path.home()) not in text and "abc" not in text


def test_data_root_redirects_config_and_projects(tmp_path: Path, monkeypatch):
    from app.core import config
    from app.core.paths import data_root
    from app.services.ai_install import default_parent_dir
    d = tmp_path / "Données é"
    monkeypatch.setenv("LOCAL3D_DATA_DIR", str(d))
    assert data_root() == d and d.is_dir()
    assert config.config_path() == d / "config" / "config.toml"
    assert config.projects_root_candidates()[0] == d / "Projets"
    assert default_parent_dir() == d
    assert Path(config.load_config().projects_root) == d / "Projets"


def test_defaults_have_no_drive_letter(tmp_path: Path, monkeypatch):
    from app.core import config
    monkeypatch.delenv("LOCAL3D_DATA_DIR", raising=False)
    monkeypatch.setattr(config, "user_config_dir", lambda *a, **k: str(tmp_path / "cfg"))
    monkeypatch.setattr(config, "projects_root_candidates", lambda: [tmp_path / "docs" / "P"])
    cfg = config.load_config()
    assert not cfg.comfyui_root.upper().startswith("D:")
    assert cfg.comfyui_root == "" and config.comfyui_root_path(cfg) is None
    assert not cfg.projects_root.upper().startswith("D:") and cfg.projects_root


def test_data_root_unwritable_falls_back(tmp_path: Path, monkeypatch):
    from app.core import config
    from app.core.paths import data_root
    blocker = tmp_path / "fichier"
    blocker.write_text("x")
    monkeypatch.setenv("LOCAL3D_DATA_DIR", str(blocker / "sous"))   # impossible à créer
    fake = tmp_path / "appdata"
    monkeypatch.setattr(config, "user_config_dir", lambda *a, **k: str(fake))
    assert data_root() is None
    assert config.config_path() == fake / "config.toml"
