"""B2 — fenêtre « Formes CAO… » : copie en mémoire, arbre ↔ aperçu, zoom, exclusions propagées, épaisseurs,
calibration, fermeture, nouvelle révision, échec, annulation, image absente ou remplacée, rejeu sans analyse.

Fixture : la planche imbriquée de B1 (plaque > ouverture > îlot > ouverture ronde > îlot, plus un disque), construite
par le vrai générateur CAO (rapide, sans ComfyUI) ; l'analyse d'image est interdite dès que l'éditeur est ouvert."""
import hashlib
import math
import os
import shutil
import threading
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from app.geometry import design as D  # noqa: E402
from app.ui import ui_state  # noqa: E402
from tests.unit.test_cad_hierarchy import NEST, sheet  # noqa: E402

cq = pytest.importorskip("cadquery")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def pump(app, ms=50):
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        app.processEvents()


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


@pytest.fixture
def ctx(qapp, tmp_path):
    from app.backends.registry import BackendRegistry
    from app.core.config import MachineConfig
    from app.services import image_service
    from app.services.generation_service import GenerationService
    from app.services.project_service import ProjectService
    from app.ui.context import AppContext
    ui_state.set_enabled(False)
    ps = ProjectService.create(tmp_path, "Formes")
    ps.project.source_image = ps.rel(image_service.import_original(sheet(tmp_path / "n.png", draw=NEST), ps.root,
                                                                   ps.project.asset_slug))
    ps.project.input_choice = "original"
    ps.save()
    run = GenerationService(ps, MachineConfig()).generate(BackendRegistry().get("cad_parts"),
                                                          {"image_read": "source de l'étape Image"}, "",
                                                          threading.Event(), on_state=lambda *a: None)
    c = AppContext(MachineConfig())
    c.persist_config = False
    c.set_project(ProjectService.open(ps.root))
    c.select_run(run.run_id)
    c.test_run = run.run_id
    return c


@pytest.fixture
def no_analysis(monkeypatch):
    import app.geometry.parts as pm
    import app.geometry.sheet_analysis as sa

    def forbidden(*a, **k):
        raise AssertionError("analyse d'image appelée")
    for mod, name in ((sa, "analyze_sheet"), (pm, "foreground_info"), (pm, "sheet_parts")):
        monkeypatch.setattr(mod, name, forbidden)


def editor(ctx, on_build=lambda d: None):
    from app.ui.widgets.shapes_editor import ShapesEditor
    dlg = ShapesEditor(ctx, ctx.project.project.run(ctx.test_run), on_build=on_build)
    dlg.show()
    return dlg


def ids(dlg):
    """Rôles des pièces de la fixture : plaque, îlot, îlot², disque, ouverture de la plaque, ouverture de l'îlot."""
    pieces = {p["id"]: p for p in dlg.working["pieces"]}
    plate = next(p["id"] for p in pieces.values() if p["niveau"] == 0 and p["ouvertures"])
    disc = next(p["id"] for p in pieces.values() if p["niveau"] == 0 and not p["ouvertures"])
    island = next(p["id"] for p in pieces.values() if p["niveau"] == 1)
    deep = next(p["id"] for p in pieces.values() if p["niveau"] == 2)
    return plate, island, deep, disc, pieces[plate]["ouvertures"][0], pieces[island]["ouvertures"][0]


def test_opening_writes_nothing_and_is_not_modified(ctx, qapp, no_analysis):
    """Aucun fichier du projet n'est écrit (description, images, project.json, runs). logs/ est exclu : le journal
    global de l'application peut y recevoir à tout moment des événements d'autres tâches ; l'éditeur, lui,
    n'émet aucun événement (vérifié par un écouteur)."""
    from app.core.logging import LOG

    def project_files():
        return sorted(p for p in ctx.project.root.rglob("*") if p.is_file() and "logs" not in p.parts)
    files = project_files()
    before = {p: sha(p) for p in files}
    events = []
    LOG.listeners.append(events.append)
    try:
        dlg = editor(ctx)
        pump(qapp)
        assert not dlg.is_modified() and dlg.badge.state == "saved"
        dlg.set_global_thickness(0.1)
        pump(qapp)
        assert dlg.badge.state == "unsaved" and dlg.badge.width() >= dlg.badge.sizeHint().width()   # texte entier
        assert dlg.ov_value.value() == pytest.approx(0.1)                                         # rien de sélectionné
        dlg.close_without_prompt()
    finally:
        LOG.listeners.remove(events.append)
    assert {p: sha(p) for p in files} == before and project_files() == files
    assert not [e for e in events if e.get("component") in ("shapes_editor", "design", "cad_parts")]


def test_tree_and_preview_select_the_same_element(ctx, qapp, no_analysis):
    dlg = editor(ctx)
    plate, island, deep, disc, o_plate, o_island = ids(dlg)
    dlg.tree.setCurrentItem(dlg._tree[island])
    assert dlg._selected == island and dlg.selected_graphics() == [f"{island}.ext"]
    dlg.fit()
    pump(qapp)
    pt = dlg.view.mapFromScene(270, 250)          # dans l'îlot de niveau 2 (250..290 × 230..270)
    QTest.mouseClick(dlg.view.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(pt.x(), pt.y()))
    assert dlg._selected == deep and dlg.tree.currentItem().data(0, 256) == deep
    pt = dlg.view.mapFromScene(100, 250)          # dans l'ouverture de la plaque, hors de l'îlot
    QTest.mouseClick(dlg.view.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(pt.x(), pt.y()))
    assert dlg._selected == o_plate
    dlg.close_without_prompt()


def test_zoom_and_pan_do_not_move_stored_coordinates(ctx, qapp, no_analysis):
    dlg = editor(ctx)
    before = D.canonical_sha(dlg.working)
    paths = {k: v.path().boundingRect() for k, v in dlg._items.items()}
    dlg.view.scale(3.0, 3.0)
    dlg.view.horizontalScrollBar().setValue(dlg.view.horizontalScrollBar().value() + 40)
    pump(qapp)
    p = dlg.view.mapToScene(dlg.view.mapFromScene(123.0, 77.0))
    assert abs(p.x() - 123.0) < 0.5 and abs(p.y() - 77.0) < 0.5       # scène = pixels de l'image source
    assert D.canonical_sha(dlg.working) == before and not dlg.is_modified()
    assert {k: v.path().boundingRect() for k, v in dlg._items.items()} == paths
    dlg.close_without_prompt()


def test_exclusion_propagates_and_reinclusion_keeps_own_choices(ctx, qapp, no_analysis):
    dlg = editor(ctx)
    plate, island, deep, disc, o_plate, o_island = ids(dlg)
    dlg.set_included(plate, False)
    eff = D.effective_inclusion(dlg.working)
    assert not eff[plate] and not eff[island] and not eff[deep] and not eff[o_plate] and eff[disc]
    assert D.exclusion_cause(dlg.working, deep) == plate and "exclu par" in dlg._tree[deep].text(1)
    assert {p["id"]: p.get("inclus", True) for p in dlg.working["pieces"]}[island] is True   # choix propre intact
    dlg.set_included(plate, True)
    assert all(D.effective_inclusion(dlg.working).values()) and not dlg.is_modified()
    dlg.set_included(island, False)
    dlg.set_included(plate, False)
    dlg.set_included(plate, True)
    eff = D.effective_inclusion(dlg.working)
    assert eff[plate] and not eff[island] and not eff[deep]
    assert D.exclusion_cause(dlg.working, island) == "choix" and D.exclusion_cause(dlg.working, deep) == island
    # ouverture exclue : rebouchée, ses îlots retirés ; rien n'est supprimé du document
    dlg.set_included(island, True)
    dlg.set_included(o_plate, False)
    parts = {p.name: p for p in D.design_to_parts(dlg.working)}
    assert set(parts) == {plate, disc} and parts[plate].cuts == []
    assert len(dlg.working["pieces"]) == 4 and len(dlg.working["contours"]) == 6
    dlg.close_without_prompt()


def test_thickness_global_override_and_back_to_inheritance(ctx, qapp, no_analysis):
    dlg = editor(ctx)
    plate, island, deep, disc, o_plate, _ = ids(dlg)
    dlg.set_global_thickness(0.09)
    assert dlg.working["epaisseur"]["globale"] == {"valeur": 0.09, "unite": "relative",
                                                   "provenance": "choix_utilisateur", "regle": "valeur choisie"}
    dlg.set_override(island, 0.02)
    th = {p.name: p.z1 for p in D.design_to_parts(dlg.working)}
    assert th[island] == pytest.approx(0.02) and th[plate] == pytest.approx(0.09)
    dlg.select(island)
    assert "Surcharge" in dlg.sel_thick.text() and dlg.ov_clear.isEnabled()
    dlg.clear_override(island)
    assert island not in dlg.working["epaisseur"]["par_piece"]
    dlg.select(island)
    assert "Héritée" in dlg.sel_thick.text()
    with pytest.raises(KeyError):
        dlg.set_override(o_plate, 0.05)          # une ouverture n'a pas d'épaisseur propre
    dlg.select(o_plate)
    assert "pas d'épaisseur propre" in dlg.sel_thick.text() and not dlg.ov_apply.isEnabled()
    dlg.close_without_prompt()


@pytest.mark.parametrize("p1,p2,val,unit,msg", [
    ((20, 20), (20, 20), 100, "mm", "confondus"),
    ((20, 20), (520, 20), math.nan, "mm", "non finie"),
    ((20, 20), (520, 20), 0, "mm", "strictement positive"),
    ((20, 20), (520, 20), -5, "mm", "strictement positive"),
    ((20, 20), (520, 20), 10, "pieds", "unité inconnue"),
])
def test_invalid_calibration_refused_without_change(ctx, qapp, no_analysis, p1, p2, val, unit, msg):
    dlg = editor(ctx)
    with pytest.raises(ValueError, match=msg):
        dlg.set_calibration(p1, p2, val, unit)
    assert dlg.working.get("calibration") is None and not dlg.is_modified()
    dlg.close_without_prompt()


def test_calibration_records_everything_and_changes_follow_the_rule(ctx, qapp, no_analysis):
    dlg = editor(ctx)
    plate, island, *_ = ids(dlg)
    assert not dlg.g_unit.model().item(1).isEnabled()                # mm seulement avec calibration
    cal = dlg.set_calibration((20, 20), (520, 20), 250.0, "mm")       # 500 px de l'image = 250 mm
    L = dlg.working["repere"]["longueur_reference_px"]
    assert cal["applique_a"]["points_px"] == [[20.0, 20.0], [520.0, 20.0]] and cal["applique_a"]["distance_px"] == 500
    assert cal["provenance"] == "fournie" and cal["facteur_mm_par_unite"] == pytest.approx(250 / 500 * L)
    assert "perspective" in cal["portee"] and not D.blocking(D.validate_design(dlg.working))
    assert dlg.g_unit.model().item(1).isEnabled()
    f1, _ = D.scale_factor(dlg.working)
    dlg.set_override(island, 2.0, "mm")
    t_rel1 = D.thickness_of(dlg.working, plate)                       # globale relative : 0,06 · f1 mm
    dlg.set_calibration((20, 20), (520, 20), 500.0, "mm")             # changement de calibration
    f2, _ = D.scale_factor(dlg.working)
    assert D.thickness_of(dlg.working, plate) == pytest.approx(t_rel1 * f2 / f1)   # proportion conservée
    assert D.thickness_of(dlg.working, island) == pytest.approx(2.0)               # valeur physique conservée
    assert dlg.working["epaisseur"]["globale"]["valeur"] == 0.06                   # aucune conversion implicite
    assert not dlg.remove_calibration(convert=False) and dlg.working.get("calibration")   # mm présents : gardée
    assert dlg.remove_calibration(convert=True)
    ov = dlg.working["epaisseur"]["par_piece"][island]
    assert dlg.working.get("calibration") is None and ov["unite"] == "relative" and ov["valeur"] == pytest.approx(2.0 / f2)
    assert not D.blocking(D.validate_design(dlg.working))
    dlg.close_without_prompt()


def test_build_output_units_and_blender_warning_with_calibration(ctx, qapp, no_analysis, tmp_path):
    dlg = editor(ctx)
    dlg.set_calibration((20, 20), (520, 20), 250.0, "mm")
    rep = D.build_design(dlg.working, tmp_path / "out")
    assert rep["unites_sorties"]["step"] == "mm" and rep["unites_sorties"]["glb"] == "m"
    assert "pas conservée dans le .blend" in rep["unites_sorties"]["blender"]
    import trimesh
    scene = trimesh.load(rep["glb"], force="scene")
    width_mm = max(d["boite"][3] for d in rep["detail"]) - min(d["boite"][0] for d in rep["detail"])
    assert scene.extents[0] == pytest.approx(width_mm / 1000, rel=1e-3)     # GLB en mètres, STEP en mm
    assert "pas conservée dans le .blend" in dlg.cal_label.text()
    dlg.close_without_prompt()


def test_closing_with_changes_asks_before_discarding(ctx, qapp, no_analysis, monkeypatch):
    dlg = editor(ctx)
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(1) or QMessageBox.StandardButton.No)
    dlg.close()
    assert not asked and not dlg.isVisible()                          # rien à perdre : pas de question
    dlg = editor(ctx)
    dlg.set_global_thickness(0.1)
    dlg.close()
    assert asked and dlg.isVisible()                                  # « Non » : on reste
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    dlg.close()
    assert not dlg.isVisible()


def test_blocking_error_prevents_build(ctx, qapp, no_analysis):
    built = []
    dlg = editor(ctx, on_build=built.append)
    for p in dlg.working["pieces"]:
        dlg.set_included(p["id"], False)
    assert any(i["code"] == "aucune_piece" for i in D.blocking(dlg.issues))
    assert not dlg.build_btn.isEnabled() and dlg.build() is False and not built
    dlg.close_without_prompt()


def _wait(gv, qapp):
    deadline = time.monotonic() + 60
    pump(qapp, 200)
    while (gv.task is not None or gv.ctx.busy) and time.monotonic() < deadline:
        pump(qapp)


def test_build_creates_a_linked_revision_in_a_new_run(ctx, qapp, no_analysis):
    from app.ui.views.generation_view import GenerationView
    gv = GenerationView(ctx)
    parent = ctx.project.project.run(ctx.test_run)
    parent_design = ctx.project.abs(parent.run_dir) / "cad" / "cad_design.json"
    h = sha(parent_design)
    dlg = gv.open_shapes_editor(parent.run_id, modal=False)
    plate, island, deep, disc, o_plate, _ = ids(dlg)
    dlg.set_included(disc, False)
    dlg.set_override(island, 0.03)
    assert dlg.build()
    _wait(gv, qapp)
    new = ctx.project.project.runs[-1]
    assert new.run_id != parent.run_id and new.status == "COMPLETED" and new.params["replay_of"] == parent.run_id
    doc = D.load_design(ctx.project.abs(new.run_dir) / "cad" / "cad_design.json")
    assert doc["revision"] == 2 and doc["version"] == 2 and doc["design_id"] == D.load_design(parent_design)["design_id"]
    assert doc["revision_precedente"] == {"revision": 1, "sha256": D.canonical_sha(D.load_design(parent_design)),
                                         "run_id": parent.run_id}
    assert {c["champ"] for c in doc["changements"]} == {f"inclusion.{disc}", f"epaisseur.par_piece.{island}"}
    assert sha(parent_design) == h                                    # parent jamais écrasé
    import json
    meta = json.loads((ctx.project.abs(new.run_dir) / "generation.json").read_text(encoding="utf-8"))["metadata"]
    assert {d["name"] for d in meta["pieces"]} == {plate, island, deep} and disc in meta["exclus"]
    ctx.select_run(new.run_id)                                        # le résultat se rouvre
    again = gv.open_shapes_editor(new.run_id, modal=False)
    assert again.source["revision"] == 2 and not again.is_modified()
    again.close_without_prompt()


def test_failed_build_keeps_revision_and_diagnostic(ctx, qapp, no_analysis, monkeypatch):
    import app.ui.views.generation_view as gvm
    monkeypatch.setattr(gvm, "show_error", lambda *a, **k: None)

    def boom(self, *a, **k):
        raise RuntimeError("extrusion impossible (test)")
    monkeypatch.setattr(cq.Workplane, "extrude", boom)
    gv = gvm.GenerationView(ctx)
    dlg = gv.open_shapes_editor(ctx.test_run, modal=False)
    dlg.set_global_thickness(0.08)
    assert dlg.build()
    _wait(gv, qapp)
    new = ctx.project.project.runs[-1]
    rd = ctx.project.abs(new.run_dir) / "cad"
    assert new.status == "FAILED" and D.load_design(rd / "cad_design.json")["revision"] == 2
    assert (rd / "validation.json").exists() and "Aucune pièce" in (new.error or {}).get("message", "")


def test_cancelled_build_alters_no_previous_version(ctx, qapp, no_analysis, monkeypatch):
    import app.ui.views.generation_view as gvm
    from app.geometry import cad
    monkeypatch.setattr(gvm, "show_error", lambda *a, **k: None)
    real = cad.build_assembly
    started = threading.Event()

    def slow(parts, out_dir, **kw):
        started.set()
        time.sleep(0.5)                         # le temps d'annuler : la construction vérifie l'annulation
        return real(parts, out_dir, **kw)
    monkeypatch.setattr(cad, "build_assembly", slow)
    gv = gvm.GenerationView(ctx)
    parent_design = ctx.project.abs(ctx.project.project.run(ctx.test_run).run_dir) / "cad" / "cad_design.json"
    h = sha(parent_design)
    dlg = gv.open_shapes_editor(ctx.test_run, modal=False)
    dlg.set_global_thickness(0.07)
    assert dlg.build()
    deadline = time.monotonic() + 10
    while not started.is_set() and time.monotonic() < deadline:
        pump(qapp)
    gv._cancel()
    _wait(gv, qapp)
    new = ctx.project.project.runs[-1]
    assert new.status == "CANCELLED" and sha(parent_design) == h
    assert D.load_design(ctx.project.abs(new.run_dir) / "cad" / "cad_design.json")["revision"] == 2


def test_missing_or_replaced_reference_image(ctx, qapp, no_analysis, tmp_path):
    from app.ui.widgets.shapes_editor import reference_status
    src = ctx.project.abs(ctx.project.project.source_image)
    doc = D.load_design(ctx.project.abs(ctx.project.project.run(ctx.test_run).run_dir) / "cad" / "cad_design.json")
    assert reference_status(ctx.project, doc)[0] == src
    backup = tmp_path / "copie.png"
    shutil.copy2(src, backup)
    sheet(src, draw=[("r", (10, 10, 100, 100), (255, 0, 0, 255))])   # autre image, même nom
    dlg = editor(ctx)
    assert dlg.reference is None and "empreinte" in dlg.ref_note.text()
    dlg.close_without_prompt()
    src.unlink()
    dlg = editor(ctx)
    assert dlg.reference is None and "absente" in dlg.ref_note.text() and dlg.build_btn.isEnabled()
    assert dlg._items                                                  # contours toujours affichés
    dlg.close_without_prompt()
    shutil.copy2(backup, src)
