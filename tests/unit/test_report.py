"""Rapport « Signaler un problème » : zip local anonymisé, jamais envoyé."""
import json
import zipfile
from pathlib import Path

import pytest

from app.services import report_service as rs


@pytest.fixture()
def logs(tmp_path):
    g = tmp_path / "gl"
    g.mkdir()
    (g / "app.log").write_text(f"ouvert {Path.home()}/x.glb par {Path.home().name} via 100.99.1.1\n", encoding="utf-8")  # public-check: ok
    return g


def _names_and_text(zpath):
    with zipfile.ZipFile(zpath) as z:
        return z.namelist(), "\n".join(z.read(n).decode("utf-8", "replace") for n in z.namelist() if not n.endswith(".png"))


def _project(tmp_path):
    p = tmp_path / "proj"
    (p / "logs").mkdir(parents=True)
    (p / "logs" / "errors.jsonl").write_text("x" * 10, encoding="utf-8")
    (p / "source" / "original").mkdir(parents=True)
    (p / "source" / "original" / "a.png").write_bytes(b"\x89PNG-fake")
    return p


def test_report_has_no_user_name(tmp_path, logs):
    z = rs.build_report(tmp_path / "out", global_logs=logs)
    names, text = _names_and_text(z)
    assert "rapport.json" in names
    assert str(Path.home()) not in text and Path.home().name not in text
    assert "100.99.1.1" not in text  # public-check: ok
    assert "%USERPROFILE%" in text


def test_report_no_images_by_default(tmp_path, logs):
    names, _ = _names_and_text(rs.build_report(tmp_path / "out", _project(tmp_path), global_logs=logs))
    assert not any(n.endswith(".png") for n in names)
    assert any(n.startswith("logs_projet/") for n in names)


def test_report_images_when_asked(tmp_path, logs):
    names, _ = _names_and_text(rs.build_report(tmp_path / "out", _project(tmp_path), include_images=True, global_logs=logs))
    assert any(n.endswith("a.png") for n in names)


def test_sanitize_tailscale_ip():
    assert rs.sanitize("http://100.101.5.7:8188 et 127.0.0.1") == "http://<ip>:8188 et 127.0.0.1"  # public-check: ok


def test_report_path_with_accents(tmp_path, logs):
    z = rs.build_report(tmp_path / "Élodie Martin", global_logs=logs)
    assert z.exists() and z.name.startswith("local3d_rapport_") and z.suffix == ".zip"


def test_logs_truncated_to_tail(tmp_path):
    g = tmp_path / "gl"
    g.mkdir()
    (g / "app.log").write_bytes(b"a" * (3 * 2**20) + b"FIN")
    with zipfile.ZipFile(rs.build_report(tmp_path / "o", global_logs=g)) as zf:
        data = zf.read("logs_global/app.log")
    assert len(data) <= 2 * 2**20 + 10 and data.endswith(b"FIN")


def test_rapport_json_content(tmp_path, logs):
    z = rs.build_report(tmp_path / "o", global_logs=logs)
    with zipfile.ZipFile(z) as zf:
        d = json.loads(zf.read("rapport.json"))
    assert {"version", "build", "materiel", "composants", "config"} <= set(d)


def _fake_home(monkeypatch, name):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: Path("C:/Users") / name))


def test_sanitize_short_user_keeps_words(monkeypatch):
    _fake_home(monkeypatch, "al")
    out = rs.sanitize(r"total al.py C:\Users\al\x.glb")
    assert "total" in out and "al.py" in out and "%USERPROFILE%" in out and "<utilisateur>" not in out


def test_sanitize_user_name_on_word_boundary(monkeypatch):
    _fake_home(monkeypatch, "admin")
    out = rs.sanitize("administrator admin: erreur")
    assert "administrator" in out and out == "administrator <utilisateur>: erreur"


def test_support_url():
    from app.services.report_service import SUPPORT_URL
    assert SUPPORT_URL == "https://buymeacoffee.com/jond0"


# ---- anonymisation complète (échantillons neutres) -----------------------------------------------------------------
def test_sanitize_masks_absolute_paths_keeps_final_name():
    out = rs.sanitize(r"ouvert E:\Clients\Exemple Martin\maison.glb puis F:/Photos/Exemple/vase.jpg")
    assert out == r"ouvert <chemin>\maison.glb puis <chemin>/vase.jpg"
    assert rs.sanitize(r"partage \\nas-exemple\photos\Exemple\a.jpg fin") == r"partage <chemin>\a.jpg fin"
    assert rs.sanitize('File "G:\\Outils\\Exemple\\x.py", line 3') == 'File "<chemin>\\x.py", line 3'
    assert rs.sanitize("file:///E:/Exemple/a.png") == "file:///<chemin>/a.png"
    assert rs.sanitize("12:30 erreur:/x http://127.0.0.1:8188/prompt") == "12:30 erreur:/x http://127.0.0.1:8188/prompt"


def test_sanitize_keeps_json_lines_valid():
    line = json.dumps({"path": "E:\\Clients\\Exemple\\x.glb", "unc": "\\\\nas-exemple\\photos\\b.jpg", "n": 3})
    assert json.loads(rs.sanitize(line)) == {"path": "<chemin>\\x.glb", "unc": "<chemin>\\b.jpg", "n": 3}


def test_sanitize_masks_home_subfolders(monkeypatch):
    _fake_home(monkeypatch, "exemple")
    out = rs.sanitize(r"C:\Users\exemple\Documents\Clients\Martin\x.glb et C:\Users\exemple\y.glb")
    assert out == r"%USERPROFILE%\<chemin>\x.glb et %USERPROFILE%\y.glb"


def test_sanitize_masks_private_addresses_and_host_names(monkeypatch):
    import socket
    monkeypatch.setattr(socket, "gethostname", lambda: "POSTE-EXEMPLE")
    out = rs.sanitize("192.168.1.20 10.0.0.5 172.20.1.2 172.40.1.1 127.0.0.1 "
                      "http://atelier-pc:8188/x atelier-pc.tail0000.ts.net poste-exemple ATELIER-PC",
                      hosts=("ATELIER-PC",))
    assert out == ("<ip> <ip> <ip> 172.40.1.1 127.0.0.1 "
                   "http://<hôte>:8188/x <hôte> <hôte> <hôte>")
    assert "huggingface.co" in rs.sanitize("https://huggingface.co/Comfy-Org/x")   # adresse publique gardée


def test_clean_masks_dictionary_keys():
    assert rs._clean({"E:\\Clients\\Exemple\\a.glb": {"192.168.1.2": 1}}) == {"<chemin>\\a.glb": {"<ip>": 1}}


def test_report_config_without_paths_projects_or_remote_name(tmp_path, monkeypatch):
    import socket

    from app.core import config
    monkeypatch.setattr(socket, "gethostname", lambda: "POSTE-EXEMPLE")
    cfg = config.MachineConfig(comfyui_mode="remote", comfyui_remote_url="http://atelier-pc:8188",
                               comfyui_url="http://atelier-pc:8188", projects_root="E:/Clients/Exemple",
                               comfyui_root="F:/IA/ComfyUI_windows_portable",
                               blender_executable="G:/Logiciels/Blender/blender.exe",
                               recent_projects=["E:/Clients/Exemple/Maison Martin", "E:/Clients/Autre/Vase"])
    monkeypatch.setattr(config, "load_config", lambda *a, **k: cfg)
    g = tmp_path / "gl"
    g.mkdir()
    (g / "app.log").write_text('{"msg": "connexion", "url": "http://atelier-pc:8188", "poste": "POSTE-EXEMPLE"}\n',
                               encoding="utf-8")
    names, text = _names_and_text(rs.build_report(tmp_path / "out", global_logs=g))
    with zipfile.ZipFile(rs.build_report(tmp_path / "out2", global_logs=g)) as zf:
        conf = json.loads(zf.read("rapport.json"))["config"]
        log = json.loads(zf.read("logs_global/app.log").decode("utf-8").splitlines()[0])
    assert conf["recent_projects"] == ["Maison Martin", "Vase"]
    assert conf["projects_root"] == "<chemin>/Exemple" and conf["blender_executable"] == "<chemin>/blender.exe"
    assert conf["comfyui_remote_url"] == "http://<hôte>:8188"
    assert log == {"msg": "connexion", "url": "http://<hôte>:8188", "poste": "<hôte>"}
    for secret in ("Clients", "Logiciels", "atelier-pc", "POSTE-EXEMPLE", "E:/", "F:/", "G:/"):
        assert secret not in text, secret
