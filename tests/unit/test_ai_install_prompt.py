from app.core.config import MachineConfig
from app.services.ai_install import COMPONENTS_BY_ID, needs_ai_install_prompt


def test_prompt_only_when_local_and_not_installed():
    assert needs_ai_install_prompt(MachineConfig(comfyui_mode="local", comfyui_root=""))
    assert not needs_ai_install_prompt(MachineConfig(comfyui_mode="local", comfyui_root="C:/IA"))
    assert not needs_ai_install_prompt(MachineConfig(comfyui_mode="remote", comfyui_root=""))


def test_analysis_is_required():
    assert COMPONENTS_BY_ID["analysis"].required


def test_unusable_data_dir_logs_warning(tmp_path, monkeypatch):
    from app.core import paths
    from app.core.logging import LOG
    blocker = tmp_path / "fichier"
    blocker.write_text("x")
    monkeypatch.setenv("LOCAL3D_DATA_DIR", str(blocker / "sous"))
    seen = []
    monkeypatch.setattr(LOG, "warning", lambda *a, **k: seen.append(a))
    assert paths.data_root() is None
    assert seen and seen[0][1] == "data_dir_unusable"
