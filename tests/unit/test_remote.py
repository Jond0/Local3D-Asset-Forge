"""Accès distant : commande d'écoute (jamais 0.0.0.0) et normalisation d'adresse."""
from app.integrations.remote import normalize_url, shared_launch_command

CMD = ("python_embeded\python.exe -s ComfyUI\main.py --windows-standalone-build "
       "--listen 127.0.0.1 --port 8188 --disable-auto-launch")


def test_shared_listen_tailscale_only():
    out = shared_launch_command(CMD, "100.101.102.103")  # public-check: ok
    assert "--listen 127.0.0.1,100.101.102.103 --port 8188" in out  # public-check: ok
    assert "0.0.0.0" not in out
    assert "--listen 127.0.0.1 --port" in shared_launch_command(CMD, None)      # Tailscale absent : local seul
    assert shared_launch_command("main.py", "100.1.2.3").endswith("--listen 127.0.0.1,100.1.2.3")  # public-check: ok
    assert "--listen 127.0.0.1,100.1.2.3 --port" in shared_launch_command("main.py --listen --port 8188", "100.1.2.3")  # public-check: ok


def test_normalize_url():
    assert normalize_url("pc-fixe") == "http://pc-fixe:8188"
    assert normalize_url(" 100.64.1.2 ") == "http://100.64.1.2:8188"  # public-check: ok
    assert normalize_url("http://pc-fixe:9000/") == "http://pc-fixe:9000"
    assert normalize_url("") == ""


def test_projects_root_falls_back_when_unwritable(tmp_path):
    from app.core.config import load_config, writable_dir
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text('projects_root = "Q:/Local3DProjects"\n', encoding="utf-8")   # lecteur absent  # public-check: ok
    cfg = load_config(cfg_file)
    assert not cfg.projects_root.startswith("Q:")
    assert writable_dir(__import__("pathlib").Path(cfg.projects_root))


def test_use_remote_switches_to_remote_and_keeps_other_settings(tmp_path):
    from app.core.config import load_config, use_remote
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text(f'blender_executable = "C:/B/blender.exe"\nprojects_root = "{tmp_path.as_posix()}"\n',
                        encoding="utf-8")
    use_remote("100.99.1.1", cfg_file)  # public-check: ok
    cfg = load_config(cfg_file)
    assert cfg.comfyui_mode == "remote"
    assert cfg.comfyui_url == cfg.comfyui_remote_url == "http://100.99.1.1:8188"  # public-check: ok
    assert cfg.blender_executable == "C:/B/blender.exe"
