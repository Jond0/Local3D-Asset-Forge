"""Installation de l'IA locale : contrôle du matériel, composants, téléchargement reprenable et vérifié."""
import hashlib
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.core.errors import L3DError
from app.services.ai_install import (COMPONENTS, GB, AiInstaller, Download, HardwareReport, evaluate, needed_bytes,
                                     resolve)

PAYLOAD = bytes(range(256)) * 4096   # 1 Mio


class _RangeHandler(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        start = 0
        rng = self.headers.get("Range")
        if rng:
            start = int(rng.split("=")[1].split("-")[0])
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{len(PAYLOAD) - 1}/{len(PAYLOAD)}")
        else:
            self.send_response(200)
        body = PAYLOAD[start:]
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _RangeHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/f.bin"
    srv.shutdown()


def test_hardware_rules():
    assert not evaluate(HardwareReport()).ok                                          # pas de carte NVIDIA
    assert not evaluate(HardwareReport(gpu="GTX 1650", vram_gb=4, driver="581.1")).ok
    r = evaluate(HardwareReport(gpu="RTX 3070", vram_gb=8, driver="581.1", ram_gb=32))
    assert r.ok and r.warnings                                                         # 8 Go : limité
    assert evaluate(HardwareReport(gpu="RTX 4070", vram_gb=11.99, driver="581.57", ram_gb=32)).warnings == []
    assert not evaluate(HardwareReport(gpu="RTX 4070", vram_gb=12, driver="560.94")).ok   # CUDA 13 : pilote 580+
    full = evaluate(HardwareReport(gpu="RTX 4070", vram_gb=12, driver="581.1", disk_free_gb=10), 30 * GB)
    assert any("Place insuffisante" in m for m in full.blocking)


def test_resolve_adds_required_and_dependencies():
    assert resolve([]) == ["base", "analysis"]   # l'analyse IA est incluse depuis 0.12
    assert resolve(["multiview"]) == ["base", "multiview", "analysis"]
    assert "advanced" not in {c.id for c in COMPONENTS}   # dos dessiné par Flux supprimé en 0.11
    # catalogue complet : le générateur retiré en 0.12.0 (licence excluant l'UE) n'est plus proposé
    assert [c.id for c in COMPONENTS] == ["base", "multiview", "analysis", "triposr"]
    assert all(len(f.sha256) == 64 for c in COMPONENTS for f in c.files)


def test_needed_bytes_counts_comfyui_when_absent(tmp_path):
    base = sum(f.size for f in COMPONENTS[0].files)
    assert needed_bytes(["base"], tmp_path / "ComfyUI_windows_portable") > base + 4 * GB


def test_fetch_resumes_and_verifies(tmp_path, server):
    d = Download(server, "", len(PAYLOAD), hashlib.sha256(PAYLOAD).hexdigest())
    dest = tmp_path / "f.bin"
    (tmp_path / "f.bin.part").write_bytes(PAYLOAD[:300_000])   # téléchargement interrompu
    seen = []
    inst = AiInstaller(tmp_path, [], lambda f, m: seen.append(m))
    inst._fetch(d, dest)
    assert dest.read_bytes() == PAYLOAD and not (tmp_path / "f.bin.part").exists()
    assert any("vérification" in m for m in seen)


def test_fetch_rejects_corrupt_file(tmp_path, server):
    d = Download(server, "", len(PAYLOAD), "0" * 64)
    with pytest.raises(L3DError, match="corrompu"):
        AiInstaller(tmp_path, [], lambda f, m: None)._fetch(d, tmp_path / "f.bin")
    assert not (tmp_path / "f.bin").exists() and not (tmp_path / "f.bin.part").exists()


def test_base_installs_structure_node_and_encoder(tmp_path, monkeypatch):
    """« Guider TRELLIS.2 par la CAO » : encodeur (révision figée, SHA-256) dans le composant de base, nœud copié ;
    la base n'est « installée » qu'avec le nœud."""
    from app.services import ai_install
    enc = ai_install.STRUCTURE_ENCODER
    assert enc in ai_install.COMPONENTS_BY_ID["base"].files
    assert "/resolve/25e0d31ffbebe4b5a97464dd851910efc3002d96/" in enc.url and len(enc.sha256) == 64
    assert enc.dest == "ComfyUI/models/local3d/ss_enc_conv3d_16l8_fp16.safetensors"
    root = tmp_path / "ComfyUI_windows_portable"
    (root / "python_embeded").mkdir(parents=True)
    for f in ai_install.COMPONENTS_BY_ID["base"].files:
        (root / f.dest).parent.mkdir(parents=True, exist_ok=True)
        (root / f.dest).write_bytes(b"")
    monkeypatch.setattr(ai_install, "_present", lambda path, d: path.exists())
    assert "base" not in ai_install.installed_components(root)              # nœud absent
    AiInstaller(tmp_path, ["base"], lambda f, m: None)._install_structure()
    node = root / ai_install.STRUCTURE_NODE_DIR
    assert (node / "__init__.py").exists() and not list(node.rglob("__pycache__"))
    assert "base" in ai_install.installed_components(root)


def test_every_component_has_license():
    from app.core.paths import resource_root
    doc = (resource_root() / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8")
    for c in COMPONENTS:
        assert c.license != "", c.id
        assert f"## {c.id}" in doc, c.id
