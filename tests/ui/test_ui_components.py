"""Incrément UI 1 : composants communs, navigation étapes / utilitaires, résumés de l'écran Projet.

Aucun test ne lance de génération ni Blender ; l'état d'affichage (ui_state) est désactivé ou redirigé vers tmp."""
import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QDoubleSpinBox, QSpinBox  # noqa: E402

from app.ui import ui_state  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def state_file(tmp_path, monkeypatch):
    """ui_state actif, mais dans un fichier temporaire (jamais celui de l'utilisateur)."""
    from PySide6.QtCore import QSettings
    monkeypatch.setattr(ui_state, "_settings", QSettings(str(tmp_path / "ui_state.ini"), QSettings.Format.IniFormat))
    ui_state.set_enabled(True)
    yield tmp_path / "ui_state.ini"
    ui_state.set_enabled(False)


# ---- section repliable -------------------------------------------------------------------------------------------
def test_collapsed_section_keeps_values_and_widgets_enabled(qapp):
    from app.ui.widgets.collapsible import CollapsibleSection
    ui_state.set_enabled(False)
    sec = CollapsibleSection("Avancé", key="test_a", summary="2 réglages")
    spin, dspin = QSpinBox(), QDoubleSpinBox()
    spin.setRange(0, 100)
    spin.setValue(42)
    dspin.setValue(0.25)
    sec.add(spin)
    sec.add(dspin)
    sec.set_expanded(False)
    assert not sec.is_expanded() and sec.body.isHidden()
    assert spin.value() == 42 and dspin.value() == 0.25
    assert spin.isEnabled() and dspin.isEnabled()        # replié = masqué, pas désactivé
    spin.setValue(43)                                     # toujours modifiable par le code qui le lit
    sec.set_expanded(True)
    assert spin.value() == 43 and not sec.body.isHidden()


def test_collapsed_summary_only_when_collapsed(qapp):
    from app.ui.widgets.collapsible import CollapsibleSection
    ui_state.set_enabled(False)
    sec = CollapsibleSection("Avancé", summary="⚠ réglage modifié")
    assert sec.summary.isHidden()
    sec.set_expanded(False)
    assert not sec.summary.isHidden()


def test_section_state_persisted_and_reset(qapp, state_file):
    from app.ui.widgets.collapsible import CollapsibleSection
    sec = CollapsibleSection("Avancé", key="persist", expanded=True)
    sec.set_expanded(False)
    assert CollapsibleSection("Avancé", key="persist", expanded=True).is_expanded() is False
    ui_state.reset()
    assert CollapsibleSection("Avancé", key="persist", expanded=True).is_expanded() is True


def test_ui_state_disabled_reads_defaults_and_writes_nothing(qapp, state_file):
    ui_state.set_enabled(False)
    ui_state.put("layout/workspace", [1, 2])
    assert ui_state.get("layout/workspace", "défaut") == "défaut"
    assert not state_file.exists() or "workspace" not in state_file.read_text(encoding="utf-8")


# ---- badges ------------------------------------------------------------------------------------------------------
def test_badge_states_distinct(qapp):
    from app.ui.widgets.status_badge import STATES, StatusBadge
    texts = {STATES[k][1] for k in STATES}
    assert len(texts) == len(STATES)
    for k in ("result", "processed", "review", "validated", "rejected", "failed"):
        b = StatusBadge(k)
        assert b.text().startswith(STATES[k][0])      # symbole + mot, jamais la couleur seule
    assert "Valid" not in STATES["result"][1] and "Valid" not in STATES["processed"][1]


# ---- navigation --------------------------------------------------------------------------------------------------
def test_navigation_steps_and_utilities(qapp):
    from app.ui.app_window import STEPS, UTILITIES, Navigation
    nav = Navigation()
    assert nav.tabs.count() == len(STEPS) == 5 and len(nav.utilities) == len(UTILITIES) == 3
    seen = []
    nav.currentRowChanged.connect(seen.append)
    nav.setCurrentRow(2)
    assert nav.currentRow() == 2 and seen[-1] == 2
    nav.setCurrentRow(5)                                # Journal
    assert nav.currentRow() == 5 and nav.utilities[0].isChecked() and not nav.utilities[1].isChecked()
    nav.utilities[1].click()                            # Paramètres
    assert nav.currentRow() == 6 and nav.utilities[1].isChecked() and not nav.utilities[0].isChecked()
    nav.tabs.tabBarClicked.emit(2)                      # clic sur l'onglet déjà courant : retour à l'étape
    assert nav.currentRow() == 2 and not any(b.isChecked() for b in nav.utilities)
    nav.setCurrentRow(6)
    nav.setCurrentRow(2)                                # même onglet par le code
    assert nav.currentRow() == 2 and seen[-1] == 2
    nav.setCurrentRow(4)
    assert nav.currentRow() == 4
    nav.utilities[2].click()                            # ⚡ Rapide
    assert nav.currentRow() == 7 and nav.utilities[2].isChecked()


# ---- résumés de l'écran Projet ------------------------------------------------------------------------------------
def _write(root, runs, **extra):
    root.mkdir(parents=True, exist_ok=True)
    (root / "project.json").write_text(json.dumps({"project_name": "Cassette", "runs": runs, **extra}),
                                       encoding="utf-8")
    return root


def test_project_summary_states(tmp_path):
    from app.ui.views.project_view import project_summary
    run = {"run_id": "run_1", "backend_id": "trellis2", "status": "COMPLETED", "created_at": "2026-10-14T10:00:00"}
    assert project_summary(tmp_path / "absent")["state"][0] == "warning"
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "project.json").write_text("{", encoding="utf-8")
    assert project_summary(bad)["state"] == ("warning", "Illisible")
    assert project_summary(_write(tmp_path / "vide", []))["state"][0] == "none"
    s = project_summary(_write(tmp_path / "res", [run]))
    assert s["state"][0] == "result" and s["name"] == "Cassette"
    assert s["line"] == "1 run · dernier : run_1 · trellis2 · 2026-10-14"
    proc = {"version": "v001", "status": "COMPLETED"}
    assert project_summary(_write(tmp_path / "rev", [{**run, "processings": [proc]}]))["state"][0] == "review"
    s = project_summary(_write(tmp_path / "val", [{**run, "processings": [{**proc, "validated": True}]}]))
    assert s["state"] == ("validated", "Validée v001")
    s = project_summary(_write(tmp_path / "rej", [{**run, "processings": [{**proc, "rejected": True}]}]))
    assert s["state"][0] == "rejected"
    s = project_summary(_write(tmp_path / "del", [{**run, "deleted": True}]))
    assert s["state"][0] == "none" and s["line"] == "0 run"


def test_project_summary_reads_without_writing(tmp_path):
    from app.ui.views.project_view import project_summary
    root = _write(tmp_path / "p", [])
    before = (root / "project.json").stat().st_mtime_ns, (root / "project.json").read_bytes()
    project_summary(root)
    assert ((root / "project.json").stat().st_mtime_ns, (root / "project.json").read_bytes()) == before


def test_project_view_never_rereads_the_open_project_file(tmp_path, monkeypatch):
    """Le fichier du projet ouvert est remplacé pendant une génération : la vue Projet ne doit pas le lire
    (lecture simultanée = PermissionError au remplacement sous Windows)."""
    from pathlib import Path

    from PySide6.QtWidgets import QApplication
    QApplication.instance() or QApplication([])
    from app.core.config import MachineConfig
    from app.services.project_service import ProjectService
    from app.ui.context import AppContext
    from app.ui.views.project_view import ProjectView
    ui_state.set_enabled(False)
    ps = ProjectService.create(tmp_path, "Ouvert")
    other = ProjectService.create(tmp_path, "Autre")
    ctx = AppContext(MachineConfig())
    ctx.persist_config = False
    ctx.cfg.recent_projects = [str(ps.root), str(other.root)]
    ctx.set_project(ProjectService.open(ps.root))
    view = ProjectView(ctx)
    read = []
    original = Path.read_text

    def spy(self, *a, **k):
        if self.name == "project.json":
            read.append(self.parent.resolve())
        return original(self, *a, **k)
    monkeypatch.setattr(Path, "read_text", spy)
    view.refresh()
    assert ps.root.resolve() not in read and other.root.resolve() in read
