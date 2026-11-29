"""Menu Aide : l'entrée « Soutenir le projet » existe ; rien n'est ouvert tant qu'on ne clique pas."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.ui import ui_state  # noqa: E402


def test_help_menu_has_support_entry(monkeypatch):
    app = QApplication.instance() or QApplication([])
    from app.core.config import load_config
    from app.ui import app_window
    from app.ui.context import AppContext
    ui_state.set_enabled(False)
    opened = []
    monkeypatch.setattr(app_window.QDesktopServices, "openUrl", lambda u: opened.append(u.toString()) or True)
    ctx = AppContext(load_config())
    ctx.persist_config = False
    win = app_window.AppWindow(ctx)
    try:
        help_menu = next(a.menu() for a in win.menuBar().actions() if a.text().replace("&", "") == "Aide")
        support = [a for a in help_menu.actions() if a.text().startswith("Soutenir le projet")]
        assert len(support) == 1 and "facultatif" in support[0].toolTip()
        assert opened == []
        support[0].trigger()
        assert opened == ["https://buymeacoffee.com/jond0"]
    finally:
        win.close()
        app.processEvents()
