"""Point d'entrée de l'application desktop."""
from __future__ import annotations

import ssl  # noqa: F401  — avant PySide6 (conflit libcrypto-3 avec Qt WebEngine, voir packaging/launcher.py)
import sys
import traceback
from pathlib import Path

from app.core.config import load_config
from app.core.logging import LOG
from app.core.version import APP_NAME, APP_VERSION, build_label


def main() -> int:
    if "--use-remote" in sys.argv:   # installateur : « utiliser l'IA de l'autre ordinateur », sans ouvrir l'interface
        from app.core.config import use_remote
        args = sys.argv[sys.argv.index("--use-remote") + 1:]
        if not args:
            return 2
        from app.core.config import config_path
        cfg = use_remote(args[0])
        LOG.bind(config_path().parent / "logs")
        LOG.info("app", "remote_configured", data={"url": cfg.comfyui_remote_url})
        return 0
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication, QMessageBox

    QGuiApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    try:
        import PySide6.QtWebEngineWidgets  # noqa: F401  (doit être importé avant QApplication)
    except ImportError:
        pass
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    from PySide6.QtGui import QIcon
    from app.core.paths import ui_resources_dir
    app.setWindowIcon(QIcon(str(ui_resources_dir() / "icon.png")))   # fenêtres + barre des tâches
    from app.ui.theme import apply_theme
    apply_theme(app)
    from app.ui.wheel_guard import install as install_wheel_guard
    install_wheel_guard(app)   # la molette fait défiler, ne modifie jamais un réglage

    def excepthook(exc_type, exc, tb):  # aucune erreur silencieuse
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        LOG.log("CRITICAL", "app", "unhandled_exception", data={"traceback": text})
        QMessageBox.critical(None, APP_NAME, f"Erreur inattendue :\n{exc}\n\n{text[-1500:]}")

    sys.excepthook = excepthook

    from app.core.config import config_path
    from app.ui.app_window import AppWindow
    from app.ui.context import AppContext
    LOG.bind(config_path().parent / "logs")   # journal global tant qu'aucun projet n'est ouvert
    LOG.info("app", "started", data={"version": APP_VERSION, "build": build_label(), "frozen": bool(getattr(sys, "frozen", False))})
    cfg = load_config()
    if "--install-ai" in sys.argv:   # fin de l'installateur : « Installer l'IA sur cet ordinateur »
        from app.ui.ai_install_dialog import AiInstallDialog
        AiInstallDialog(cfg).exec()
    ctx = AppContext(cfg)
    try:   # estimation du temps : historique initial tiré des runs déjà faits sur cette machine (une seule fois)
        from app.services.progress import seed_from_runs
        seed_from_runs(Path(cfg.projects_root))
    except Exception as exc:  # jamais bloquant
        LOG.warning("app", "timings_seed_failed", data={"error": repr(exc)})
    ctx.persist_config = not any(a in sys.argv for a in ("--selftest", "--selftest-cad", "--selftest-formes",
                                                         "--selftest-guide", "--selftest-pieces",
                                                         "--selftest-quick"))
    win = AppWindow(ctx)
    win.show()
    if "--selftest-cad" in sys.argv:   # copie d'un projet existant : rejeu CAO + éditeur, sans génération IA
        from app.selftest_cad import run_cad_selftest
        args = sys.argv[sys.argv.index("--selftest-cad") + 1:]
        run_cad_selftest(app, win, ctx, Path(args[0]), Path(args[1]) if len(args) > 1 else Path(args[0]) / "_captures")
        return app.exec()
    if "--selftest-guide" in sys.argv:   # copie d'un projet avec un solide CAO : TRELLIS.2 guidé par la CAO
        from app.selftest_guide import run_guide_selftest
        args = sys.argv[sys.argv.index("--selftest-guide") + 1:]
        run_guide_selftest(app, win, ctx, Path(args[0]), args[1], Path(args[2]) if len(args) > 2 else Path(args[0]) / "_captures")
        return app.exec()
    if "--selftest-quick" in sys.argv:   # projet neuf : écran Rapide (photo → usage → tout le parcours)
        from app.selftest_quick import run_quick_selftest
        args = sys.argv[sys.argv.index("--selftest-quick") + 1:]
        run_quick_selftest(app, win, ctx, Path(args[0]), Path(args[1]), args[2], Path(args[3]))
        return app.exec()
    if "--selftest-pieces" in sys.argv:   # copie d'un projet avec une version traitée : découpe en pièces (IA)
        from app.selftest_pieces import run_pieces_selftest
        args = sys.argv[sys.argv.index("--selftest-pieces") + 1:]
        run_pieces_selftest(app, win, ctx, Path(args[0]), args[1], args[2],
                            Path(args[3]) if len(args) > 3 else Path(args[0]) / "_captures")
        return app.exec()
    if "--selftest-formes" in sys.argv:   # projet neuf : parcours Formes CAO complet, sans génération IA
        from app.selftest_formes import run_formes_selftest
        args = sys.argv[sys.argv.index("--selftest-formes") + 1:]
        parent = Path(args[1]) if len(args) > 1 else Path(ctx.cfg.projects_root) / "_selftest_formes"
        run_formes_selftest(app, win, ctx, Path(args[0]), parent, Path(args[2]) if len(args) > 2 else parent / "_captures")
        return app.exec()
    if "--selftest" in sys.argv:
        from app.selftest import run_selftest
        args = sys.argv[sys.argv.index("--selftest") + 1:]
        image = Path(args[0])
        parent = Path(args[1]) if len(args) > 1 else Path(ctx.cfg.projects_root) / "_selftest"
        shots = Path(args[2]) if len(args) > 2 else parent / "_captures"
        run_selftest(app, win, ctx, image, parent, shots)
    elif "--install-ai" not in sys.argv:
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, win.propose_ai_install)   # IA pas encore installée : invite, puis démarrage de ComfyUI
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
