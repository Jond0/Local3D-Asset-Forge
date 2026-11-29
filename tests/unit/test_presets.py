from pathlib import Path

from app.backends.registry import BackendRegistry
from app.domain.image import PrepSettings
from app.services import preset_service
from app.services.blender_service import MESH_KEYS, load_profiles


def test_builtin_presets_are_consistent():
    presets = preset_service.load_presets()
    assert "ornement_volutes" in presets and len(presets) >= 7
    reg, profiles = BackendRegistry(), load_profiles()
    for pid, p in presets.items():
        be = reg.get(p["backend"])
        keys = {s.key for s in be.param_specs}
        assert set(p["params"]) <= keys, (pid, set(p["params"]) - keys)
        assert p["blender_profile"] in profiles, pid
        PrepSettings.model_validate(p["image"])                       # réglages image valides
        assert set(p["mesh"]) <= set(MESH_KEYS), (pid, set(p["mesh"]) - set(MESH_KEYS))


def test_user_preset_roundtrip(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(preset_service, "user_presets_path", lambda: tmp_path / "presets.toml")
    pid = preset_service.save_user_preset("Mes volutes #2", {"backend": "triposr", "blender_profile": "standard",
                                                             "image": {"margin": 0.1, "manual_crop": None},
                                                             "params": {"threshold": 22.0}, "mesh": {}})
    assert pid == "user_mes_volutes_2"
    p = preset_service.load_presets()[pid]
    assert p["user"] and p["params"]["threshold"] == 22.0 and "manual_crop" not in p["image"]
    preset_service.delete_user_preset(pid)
    assert pid not in preset_service.load_presets()
