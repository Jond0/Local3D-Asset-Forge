"""Corrections d'ergonomie issues de la campagne du 2026-10-19 :
D1 libellé d'état de la Génération remis à zéro au changement de projet ;
D3 zoom à la molette ancré sous le curseur dans « Formes CAO… » ;
D4 rectangle ajusté : largeur = côté le plus horizontal, angle dans ]−45°, 45°], orientation affichée."""
import math
import os
import shutil
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QWheelEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.geometry import primitives as G  # noqa: E402
from app.geometry import travail as T  # noqa: E402
from app.geometry.shape_detection import detect  # noqa: E402
from app.geometry.shape_fit import best_primitive  # noqa: E402
from app.ui import ui_state  # noqa: E402

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "formes"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def project(tmp_path, name):
    from app.services import image_service
    from app.services.project_service import ProjectService
    ps = ProjectService.create(tmp_path, name)
    ps.project.source_image = ps.rel(image_service.import_original(FIX / "synthetique.png", ps.root,
                                                                   ps.project.asset_slug))
    ps.project.selected_backend = "cad_parts"
    ps.save()
    return ps.root


def test_d1_libelle_reinitialise_au_changement_de_projet(qapp, tmp_path):
    from app.core.config import MachineConfig
    from app.services.project_service import ProjectService
    from app.ui.context import AppContext
    from app.ui.views.generation_view import GenerationView
    ui_state.set_enabled(False)
    ctx = AppContext(MachineConfig())
    ctx.persist_config = False
    ctx.set_project(ProjectService.open(project(tmp_path, "un")))
    gv = GenerationView(ctx)
    gv.state.setText("Terminé — rejeu_run_009 en 0,5 s.")       # dernier état d'un autre projet
    gv.progress.setValue(1000)
    ctx.set_project(ProjectService.open(project(tmp_path, "deux")))
    assert gv.state.text() == "Prêt." and gv.progress.value() == 0


def editor(qapp, tmp_path):
    from app.core.config import MachineConfig
    from app.services.project_service import ProjectService
    from app.ui.context import AppContext
    from app.ui.widgets.shapes_editor import ShapesEditor
    ctx = AppContext(MachineConfig())
    ctx.persist_config = False
    ctx.set_project(ProjectService.open(project(tmp_path, "z")))
    img = tmp_path / "s.png"
    shutil.copy(FIX / "synthetique.png", img)
    t = T.from_analysis(img, {"fichier_projet": None, "nature": "originale", "selection": "test",
                              "sha256": None, "dimensions_px": [800, 500]}, detect(img))
    dlg = ShapesEditor(ctx, None, travail=t)
    dlg.resize(1400, 860)
    dlg.show()
    qapp.processEvents()
    dlg.fit()
    qapp.processEvents()
    return dlg


def wheel(view, pos: QPoint, notches: int):
    ev = QWheelEvent(QPointF(pos), QPointF(view.viewport().mapToGlobal(pos)), QPoint(0, 0), QPoint(0, 120 * notches),
                     Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(view.viewport(), ev)


@pytest.mark.parametrize("image_pt,notches", [((387, 283), 3), ((250, 230), 4), ((700, 420), 2), ((60, 60), 3),
                                               ((520, 190), -2)])
def test_d3_zoom_ancre_sous_le_curseur(qapp, tmp_path, image_pt, notches):
    dlg = editor(qapp, tmp_path)
    v = dlg.view
    pos = v.mapFromScene(*image_pt)
    z0 = v.zoom_factor()
    wheel(v, pos, notches)
    qapp.processEvents()
    after = v.mapToScene(pos)
    assert abs(v.zoom_factor() / z0 - 1.2 ** notches) < 1e-6
    tol = 1.0 / v.zoom_factor() + 0.5                              # un pixel d'écran, en pixels de l'image
    assert math.dist((after.x(), after.y()), image_pt) < tol, (after, image_pt)
    dlg.close_without_prompt()


def test_d4_rectangle_ajuste_horizontal_et_oriente(qapp, tmp_path):
    vertical = {"type": "contour", "points": [[500, 240], [540, 240], [540, 330], [500, 330]]}
    g = best_primitive(vertical, "rectangle")
    assert g["angle"] == 0.0 and g["largeur"] < g["hauteur"]        # largeur horizontale (≈ 40), hauteur ≈ 90
    assert abs(g["largeur"] - 40) < 2 and abs(g["hauteur"] - 90) < 2
    tilted = {"type": "rectangle", "centre": [0, 0], "largeur": 10, "hauteur": 4, "angle": 0, "rayon_coin": 0}
    for a in np.linspace(-270, 270, 37):
        r = G.normalize_rectangle({**tilted, "angle": float(a)})
        assert -45 < r["angle"] <= 45
        p, q = G.outline({**tilted, "angle": float(a)}), G.outline(r)
        assert np.allclose(sorted(map(tuple, np.round(p, 6))), sorted(map(tuple, np.round(q, 6))))   # même forme
    props = detect(FIX / "synthetique.png")["propositions"]
    assert all(-45 < p["geometrie"]["angle"] <= 45 for p in props if p["geometrie"]["type"] == "rectangle")
    dlg = editor(qapp, tmp_path)
    rect = next(f for f in dlg.t["formes"] if f["geometrie"]["type"] == "rectangle")
    dlg.select(rect["id"])
    assert "largeur = axe horizontal" in dlg.sel_label.text() and "angle 0.0°" in dlg.sel_label.text()
    dlg.work.set_geometry(rect["id"], {**rect["geometrie"], "angle": 20.0})
    dlg.refresh()
    dlg.select(rect["id"])
    assert "axe incliné de 20.0°" in dlg.sel_label.text()
    dlg.close_without_prompt()
