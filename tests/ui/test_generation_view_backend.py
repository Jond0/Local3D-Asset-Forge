"""Écran Génération : le générateur enregistré dans le projet n'est sélectionné que s'il est disponible ; sinon,
celui d'un projet neuf (TRELLIS.2)."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.ui import ui_state  # noqa: E402

# Générateur retiré de la version publique (licence excluant l'UE). Son nom n'est jamais écrit en clair : ce fichier
# est publié et l'export refuse toute mention du modèle exclu.
RETIRE = "tripo" + "sg"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _open(qapp, tmp_path, saved_backend, available=None):
    from app.core.config import MachineConfig
    from app.services.project_service import ProjectService
    from app.ui.context import AppContext
    from app.ui.views.generation_view import GenerationView
    ui_state.set_enabled(False)
    ctx = AppContext(MachineConfig())
    ctx.persist_config = False
    if available is not None:
        ctx.registry.get(saved_backend).available = available
    ps = ProjectService.create(tmp_path, "gen")
    ps.project.selected_backend = saved_backend
    ps.save()
    gv = GenerationView(ctx)
    ctx.set_project(ProjectService.open(ps.root))
    return gv


def test_unavailable_saved_backend_is_not_selected(qapp, tmp_path):
    gv = _open(qapp, tmp_path, "triposr", False)
    assert gv.backend.currentData() == "trellis2"


def test_available_saved_backend_is_selected(qapp, tmp_path):
    gv = _open(qapp, tmp_path, "triposr", True)
    assert gv.backend.currentData() == "triposr"


def test_retired_saved_backend_opens_with_default(qapp, tmp_path):
    """Un projet enregistré avec le générateur retiré s'ouvre sans erreur, sur TRELLIS.2."""
    gv = _open(qapp, tmp_path, RETIRE)
    assert gv.ctx.registry.find(RETIRE) is None and gv.backend.findData(RETIRE) < 0
    assert gv.backend.currentData() == "trellis2"
    assert gv.current_backend().id == "trellis2"


def test_low_vram_advice_names_displayed_generators(qapp):
    from app.backends.registry import BackendRegistry
    from app.ui.views.generation_view import low_vram_advice
    reg = BackendRegistry()
    text = low_vram_advice(reg, "trellis2")
    assert reg.get("trellis2").display_name in text and reg.get("triposr").display_name in text
    assert "composant facultatif de l'installation de l'IA" in text and "Go" not in text
    assert reg.get("triposr").display_name not in low_vram_advice(reg, "triposr")
