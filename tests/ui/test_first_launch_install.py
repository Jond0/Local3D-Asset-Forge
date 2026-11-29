"""Premier lancement : IA installée depuis l'invite de démarrage → Paramètres à jour, ComfyUI démarré, et
« Démarrer ComfyUI maintenant » n'efface plus la configuration (dossier ComfyUI vide réécrit par des champs périmés).

Données isolées (LOCAL3D_DATA_DIR), rien n'est écrit dans la vraie configuration, aucun ComfyUI n'est lancé
(démarrage intercepté)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from app.ui import ui_state  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def ctx(qapp, monkeypatch, tmp_path):
    from app.core.config import MachineConfig
    from app.ui.context import AppContext
    monkeypatch.setenv("LOCAL3D_DATA_DIR", str(tmp_path / "donnees"))
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok))
    ui_state.set_enabled(False)
    c = AppContext(MachineConfig())          # IA locale, pas encore installée
    c.persist_config = False
    c.started = []
    monkeypatch.setattr(c.comfy_process, "start", lambda root, cmd, log_dir: c.started.append(root))
    return c


def _installed(cfg, root):
    """Effet de l'assistant sur la configuration (apply_to_config, sans écrire de fichier)."""
    cfg.comfyui_root = root.as_posix()
    cfg.comfyui_mode = "local"
    cfg.comfyui_url = cfg.comfyui_local_url
    cfg.comfyui_launch_enabled = True


def test_start_button_does_not_erase_ai_installed_elsewhere(ctx, tmp_path):
    from app.ui.views.settings_view import SettingsView
    sv = SettingsView(ctx)
    assert sv.root.text() == "" and not sv.launch.isChecked()
    root = tmp_path / "IA" / "ComfyUI_windows_portable"
    _installed(ctx.cfg, root)                # installée ailleurs : les champs affichent encore l'ancienne config
    sv._start_comfy()
    assert ctx.cfg.comfyui_root == root.as_posix() and ctx.cfg.comfyui_launch_enabled
    assert ctx.started == [root]
    assert sv.root.text() == root.as_posix() and sv.launch.isChecked()   # champs rechargés après l'enregistrement


def test_save_still_writes_fields_edited_by_the_user(ctx):
    from app.ui.views.settings_view import SettingsView
    sv = SettingsView(ctx)
    sv.root.setText("E:/IA/ComfyUI_windows_portable")
    sv.launch.setChecked(True)
    sv.save(quiet=True)
    assert ctx.cfg.comfyui_root == "E:/IA/ComfyUI_windows_portable" and ctx.cfg.comfyui_launch_enabled
    sv.root.setText("")                       # vider le champ volontairement reste possible
    sv.save(quiet=True)
    assert ctx.cfg.comfyui_root == ""


def test_reload_from_cfg_shows_new_config(ctx, tmp_path):
    from app.ui.views.settings_view import SettingsView
    sv = SettingsView(ctx)
    root = tmp_path / "IA" / "ComfyUI_windows_portable"
    _installed(ctx.cfg, root)
    sv.reload_from_cfg()
    assert sv.root.text() == root.as_posix() and sv.launch.isChecked() and sv.mode_local.isChecked()


def test_startup_prompt_install_refreshes_settings_and_starts_comfy(ctx, qapp, monkeypatch, tmp_path):
    from app.ui import ai_install_dialog, app_window
    root = tmp_path / "IA" / "ComfyUI_windows_portable"

    class FakeDialog:                         # assistant réussi : configuration appliquée, exec() → accepté
        def __init__(self, cfg, parent=None):
            self.cfg = cfg

        def exec(self):
            _installed(self.cfg, root)
            return 1

    monkeypatch.setattr(ai_install_dialog, "AiInstallDialog", FakeDialog)
    monkeypatch.setattr(app_window.AppWindow, "_ask_install_ai", lambda self: True)
    win = app_window.AppWindow(ctx)
    try:
        win.propose_ai_install()
        assert ctx.started == [root]                                   # ComfyUI démarré après l'installation
        assert win.settings_view.root.text() == root.as_posix()       # Paramètres à jour
        win.settings_view._start_comfy()                               # le bouton du tutoriel 1, encore « hors ligne »
        assert ctx.cfg.comfyui_root == root.as_posix() and ctx.cfg.comfyui_launch_enabled
        assert ctx.started == [root, root]
    finally:
        win.close()
        qapp.processEvents()


def test_startup_prompt_declined_changes_nothing(ctx, qapp, monkeypatch):
    from app.ui import app_window
    monkeypatch.setattr(app_window.AppWindow, "_ask_install_ai", lambda self: False)
    win = app_window.AppWindow(ctx)
    try:
        win.propose_ai_install()
        assert ctx.started == [] and ctx.cfg.comfyui_root == ""
    finally:
        win.close()
        qapp.processEvents()
