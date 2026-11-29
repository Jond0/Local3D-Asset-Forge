"""Parcours « Formes CAO… » dans l'application : photo sélectionnée → propositions → corrections et ajouts (souris
après zoom) → rôles → validation → ébauche (périmée après modification) → enregistrement sans construire → fermeture
et réouverture → nouveau run → réouverture du résultat, filiation → seconde révision → rejeu sans analyse.

Projet de test : photo originale + préparation enregistrée DIFFÉRENTE (fond transparent) ; l'analyse doit lire celle
que l'étape Image désigne, une seule fois ; la construction et le rejeu ne lisent aucune image."""
import hashlib
import json
import math
import os
import shutil
import threading
import time
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PIL import Image  # noqa: E402
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from app.geometry import design as D  # noqa: E402
from app.geometry import primitives as G  # noqa: E402
from app.geometry import travail as T  # noqa: E402
from app.ui import ui_state  # noqa: E402

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "formes"
TRUTH = json.loads((FIX / "synthetique.json").read_text(encoding="utf-8"))
cq = pytest.importorskip("cadquery")


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def pump(app, ms=50):
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        app.processEvents()


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


@pytest.fixture
def ctx(qapp, tmp_path):
    from app.core.config import MachineConfig
    from app.services import image_service
    from app.services.project_service import ProjectService
    from app.ui.context import AppContext
    ui_state.set_enabled(False)
    ps = ProjectService.create(tmp_path, "Parcours")
    ps.project.source_image = ps.rel(image_service.import_original(FIX / "synthetique.png", ps.root,
                                                                   ps.project.asset_slug))
    rgb = np.asarray(Image.open(FIX / "synthetique.png").convert("RGB"))
    alpha = (np.abs(rgb.astype(int) - [232, 233, 235]).sum(axis=2) > 12).astype(np.uint8) * 255
    prep = ps.root / "source" / "prepared" / "parcours_rgba.png"
    prep.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.dstack([rgb, alpha])).save(prep)
    ps.project.prepared_image = ps.rel(prep)
    ps.project.input_choice = "prepared"
    ps.save()
    c = AppContext(MachineConfig())
    c.persist_config = False
    c.set_project(ProjectService.open(ps.root))
    return c


@pytest.fixture
def detect_calls(monkeypatch):
    import app.geometry.shape_detection as sd
    real, calls = sd.detect, []

    def spy(path, *a, **k):
        calls.append(Path(path))
        return real(path, *a, **k)
    monkeypatch.setattr(sd, "detect", spy)
    return calls


@pytest.fixture
def gv(ctx, monkeypatch):
    import app.ui.views.generation_view as gvm
    monkeypatch.setattr(gvm, "show_error", lambda *a, **k: None)
    v = gvm.GenerationView(ctx)
    v.resize(500, 800)
    return v


def wait_run(gv, qapp):
    deadline = time.monotonic() + 90
    pump(qapp, 200)
    while (gv.task is not None or gv.ctx.busy) and time.monotonic() < deadline:
        pump(qapp)


def vp(dlg, x, y) -> QPoint:
    return dlg.view.mapFromScene(x, y)


def drag(dlg, a, b, steps=6):
    v = dlg.view.viewport()
    pa, pb = vp(dlg, *a), vp(dlg, *b)
    QTest.mousePress(v, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pa)
    for i in range(1, steps + 1):
        QTest.mouseMove(v, pa + (pb - pa) * (i / steps))
    QTest.mouseRelease(v, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pb)


def click(dlg, x, y):
    QTest.mouseClick(dlg.view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, vp(dlg, x, y))


def by_centre(dlg, centre, tol=6):
    return next(f["id"] for f in dlg.t["formes"] if math.dist(G.centre_of(f["geometrie"]), centre) < tol)


def run_doc(ctx, run):
    return D.load_design(ctx.project.abs(run.run_dir) / "cad" / "cad_design.json")


def test_parcours_complet(ctx, gv, qapp, detect_calls, monkeypatch):
    ps = ctx.project
    orig, prep = ps.abs(ps.project.source_image), ps.abs(ps.project.prepared_image)
    h_orig, h_prep = sha(orig), sha(prep)
    n_runs = len(ps.project.runs)
    # 1. analyse de la photo sélectionnée : la PRÉPARATION enregistrée (choix de l'étape Image)
    dlg = gv.analyse_photo(None, modal=False)
    pump(qapp, 100)
    assert detect_calls == [prep] and dlg.t["source"]["nature"] == "preparee"
    assert dlg.t["source"]["fichier_projet"] == ps.project.prepared_image and dlg.t["source"]["sha256"] == h_prep
    assert "préparation enregistrée" in dlg.source_label.text() and dlg.reference == prep
    assert "PARTIELLE" in dlg.banner.text() and "TRELLIS" in dlg.banner.text()
    assert dlg.is_modified() and not dlg.build_btn.isEnabled()          # rien de validé : rien à construire
    plaque = dlg.t["formes"][0]["id"]
    hole = by_centre(dlg, TRUTH["trou"]["centre"])
    # 2. corriger une proposition (coin de la plaque) au champ numérique
    dlg.select(plaque)
    dlg.geom_spins["r"].setValue(30.0)
    assert T.forme(dlg.t, plaque)["geometrie"]["rayon_coin"] == pytest.approx(30.0)
    # 3. zoom, puis ajout à la souris de la forme absente (cercle presque invisible)
    dlg.fit()
    dlg.view.scale(2.5, 2.5)
    dlg.view.centerOn(330, 360)
    pump(qapp)
    dlg.set_tool("ellipse")
    drag(dlg, (304, 334), (356, 386))
    added = dlg._selected
    f = T.forme(dlg.t, added)
    assert f["origine"] == "manuelle" and f["geometrie"]["rx"] == pytest.approx(26, abs=0.6) and dlg.tool == "select"
    # 4. rôle choisi dans la liste, validations par clic dans l'image + bouton
    dlg.role_combo.setCurrentIndex(list(T.ROLES).index("ouverture_traversante"))
    dlg.role_combo.activated.emit(dlg.role_combo.currentIndex())
    assert T.forme(dlg.t, added)["role"] == "ouverture_traversante" and T.forme(dlg.t, added)["role_confirme"]
    dlg.view.centerOn(250, 230)
    pump(qapp)
    click(dlg, 250, 230)
    assert dlg._selected == hole
    QTest.mouseClick(dlg.btn_validate, Qt.MouseButton.LeftButton)
    click(dlg, 160, 300)                                       # dans la plaque, hors des autres formes
    assert dlg._selected == plaque
    QTest.mouseClick(dlg.btn_validate, Qt.MouseButton.LeftButton)
    assert T.forme(dlg.t, hole)["etat"] == "validee" and T.forme(dlg.t, plaque)["etat"] == "validee"
    # 5. poignée après zoom : rayon du trou à 55 px
    dlg.select(hole)
    g0 = dict(T.forme(dlg.t, hole)["geometrie"])
    ax, ay = G.handles(g0)["axe_a"]
    drag(dlg, (ax, ay), (g0["centre"][0] + 55, g0["centre"][1]))
    assert T.forme(dlg.t, hole)["geometrie"]["rx"] == pytest.approx(55, abs=0.6)
    assert dlg.build_btn.isEnabled()
    # 6. ébauche : à jour, puis périmée après modification, puis actualisée
    assert dlg.refresh_preview(wait=True) and not dlg.preview_stale()
    txt = dlg.report.toPlainText()
    assert "Construit" in txt and "Non construit" in txt and "Limites" in txt and "hypothèse" in txt
    assert {d["name"] for d in dlg._preview["rapport"]["detail"]} == {plaque}
    dlg.geom_spins["cx"].setValue(T.forme(dlg.t, added)["geometrie"]["centre"][0] + 5)
    assert dlg.preview_stale() and "PÉRIMÉE" in dlg.preview_state.text()
    assert dlg.refresh_preview(wait=True) and not dlg.preview_stale()
    # 7. enregistrer sans construire
    path = dlg.save_travail()
    assert path.exists() and path.parent == ps.root / "metadata" / "cad_travaux" and len(ps.project.runs) == n_runs
    assert not dlg.is_modified() and dlg.badge.state == "saved"
    saved_formes = json.loads(path.read_text(encoding="utf-8"))["formes"]
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(1) or QMessageBox.StandardButton.No)
    dlg.close()
    assert not asked and not dlg.isVisible()                   # rien à perdre : pas de question
    # 8. réouverture : même travail, aucune analyse
    dlg2 = gv.open_travail(path, modal=False)
    assert dlg2.t["formes"] == saved_formes and not dlg2.is_modified() and len(detect_calls) == 1
    # 9. construire un nouveau run
    assert dlg2.build()
    wait_run(gv, qapp)
    run1 = ps.project.runs[-1]
    assert len(ps.project.runs) == n_runs + 1 and run1.status == "COMPLETED"
    doc1 = run_doc(ctx, run1)
    assert doc1["revision"] == 1 and doc1["travail"]["travail_id"] == dlg2.t["travail_id"]
    assert run1.params["travail_cao"] == dlg2.t["travail_id"] and run1.params.get("replay_of") is None
    meta = json.loads((ps.abs(run1.run_dir) / "generation.json").read_text(encoding="utf-8"))["metadata"]
    assert meta["travail_cao"]["travail_id"] == dlg2.t["travail_id"] and len(detect_calls) == 1
    assert T.load(path)["derniere_construction"]["revision"] == 1
    # 10. rouvrir le résultat : description du run, sans analyse
    ctx.select_run(run1.run_id)
    res = gv.open_shapes_editor(run1.run_id, modal=False)
    assert res.source["revision"] == 1 and not res.is_modified() and "Description du run" in res.source_label.text()
    res.close_without_prompt()
    # 11. reprendre le travail : seconde révision liée à la première
    dlg3 = gv.open_travail(path, modal=False)
    dlg3.set_global_thickness(0.12)
    assert dlg3.build()
    wait_run(gv, qapp)
    run2 = ps.project.runs[-1]
    doc2 = run_doc(ctx, run2)
    assert run2.status == "COMPLETED" and doc2["revision"] == 2 and doc2["design_id"] == doc1["design_id"]
    assert doc2["revision_precedente"]["sha256"] == D.canonical_sha(D.load_design(
        ps.abs(T.load(path)["constructions"][0]["description"])))
    assert {c["champ"] for c in doc2["changements"]} == {"epaisseur.globale"}
    # 12. rejeu sans analyse
    import app.geometry.shape_detection as sd
    monkeypatch.setattr(sd, "detect", lambda *a, **k: (_ for _ in ()).throw(AssertionError("analyse appelée")))
    gv.replay_design(run2.run_id)
    wait_run(gv, qapp)
    run3 = ps.project.runs[-1]
    assert run3.status == "COMPLETED" and run3.params["replay_of"] == run2.run_id
    s2 = json.loads((ps.abs(run2.run_dir) / "generation.json").read_text(encoding="utf-8"))["metadata"]["pieces"]
    s3 = json.loads((ps.abs(run3.run_dir) / "generation.json").read_text(encoding="utf-8"))["metadata"]["pieces"]
    assert not D.compare({d["name"]: d for d in s2}, {d["name"]: d for d in s3})
    assert sha(orig) == h_orig and sha(prep) == h_prep              # sources inchangées


def test_original_selectionne_et_preparation_absente(ctx, gv, qapp, detect_calls, monkeypatch):
    ps = ctx.project
    ps.project.input_choice = "original"
    dlg = gv.analyse_photo(None, modal=False)
    assert detect_calls == [ps.abs(ps.project.source_image)] and dlg.t["source"]["nature"] == "originale"
    dlg.close_without_prompt()
    ps.project.input_choice = "prepared"
    ps.abs(ps.project.prepared_image).unlink()
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: warned.append(a[2]))
    assert gv.analyse_photo(None, modal=False) is None and len(detect_calls) == 1   # pas de repli silencieux
    assert warned and "introuvable" in warned[0]
    cands = {c[0]: c for c in gv.analysis_candidates()}
    assert cands["source de l'étape Image"][3] and not cands["image d'origine du projet"][3]


def test_image_modifiee_puis_construction_sans_lecture(ctx, gv, qapp):
    dlg = gv.analyse_photo(None, modal=False)
    dlg.work.validate_shape(dlg.t["formes"][0]["id"])
    path = dlg.save_travail()
    dlg.close_without_prompt()
    prep = ctx.project.abs(ctx.project.project.prepared_image)
    Image.new("RGBA", (800, 500), (255, 0, 0, 255)).save(prep)          # même nom, autre contenu
    dlg2 = gv.open_travail(path, modal=False)
    assert dlg2.reference is None and "empreinte" in dlg2.ref_note.text() and dlg2._items
    assert dlg2.build()
    wait_run(gv, qapp)
    assert ctx.project.project.runs[-1].status == "COMPLETED"


def test_unites_et_calibration_sur_un_travail(ctx, gv, qapp):
    dlg = gv.analyse_photo(None, modal=False)
    w = dlg.work
    plaque = dlg.t["formes"][0]["id"]
    w.validate_shape(plaque)
    ell = by_centre(dlg, TRUTH["ellipse_sombre"]["centre"])
    w.set_role(ell, "creux")
    w.validate_shape(ell)
    dlg.refresh()
    with pytest.raises(ValueError):
        dlg.set_depth(ell, 2.0, "mm")                              # mm sans calibration : refusé
    cal = dlg.set_calibration((100, 80), (700, 80), 120.0, "mm")    # 600 px = 120 mm
    assert cal["provenance"] == "fournie" and not D.blocking(dlg.issues)
    dlg.set_depth(ell, 2.0, "mm")
    c = next(c for c in dlg.working["contours"] if c["id"] == ell)
    assert D.feature_depth(dlg.working, c) == pytest.approx(2.0)
    assert D.output_units(dlg.working)["step"] == "mm"
    f, _ = D.scale_factor(dlg.working)
    assert dlg.remove_calibration(convert=True)
    d = T.forme(dlg.t, ell)["profondeur"]
    assert d["unite"] == "relative" and d["valeur"] == pytest.approx(2.0 / f) and dlg.working["calibration"] is None
    dlg.close_without_prompt()


def test_echec_de_construction_garde_description_et_travail(ctx, gv, qapp, monkeypatch):
    dlg = gv.analyse_photo(None, modal=False)
    dlg.work.validate_shape(dlg.t["formes"][0]["id"])
    dlg.refresh()

    def boom(self, *a, **k):
        raise RuntimeError("extrusion impossible (test)")
    monkeypatch.setattr(cq.Workplane, "extrude", boom)
    tid = dlg.t["travail_id"]
    assert dlg.build()
    wait_run(gv, qapp)
    run = ctx.project.project.runs[-1]
    assert run.status == "FAILED" and run_doc(ctx, run)["travail"]["travail_id"] == tid
    assert T.load(ctx.project.root / T.FOLDER / f"{tid}.json")["derniere_construction"]["revision"] == 1


def test_annulation_d_une_construction(ctx, gv, qapp, monkeypatch):
    from app.geometry import cad
    real, started = cad.build_assembly, threading.Event()

    def slow(parts, out_dir, **kw):
        started.set()
        time.sleep(0.5)
        return real(parts, out_dir, **kw)
    monkeypatch.setattr(cad, "build_assembly", slow)
    dlg = gv.analyse_photo(None, modal=False)
    dlg.work.validate_shape(dlg.t["formes"][0]["id"])
    dlg.refresh()
    assert dlg.build()
    deadline = time.monotonic() + 10
    while not started.is_set() and time.monotonic() < deadline:
        pump(qapp)
    gv._cancel()
    wait_run(gv, qapp)
    assert ctx.project.project.runs[-1].status == "CANCELLED"


def test_fermeture_d_un_travail_neuf_previent(ctx, gv, qapp, monkeypatch):
    dlg = gv.analyse_photo(None, modal=False)
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.StandardButton.No)
    dlg.close()
    assert asked and "pas enregistrées" in asked[0] and dlg.isVisible()
    dlg.close_without_prompt()


def test_import_d_un_travail_du_prototype(ctx, gv, qapp, tmp_path):
    from experiments.formes_simples import detection as PD
    from experiments.formes_simples import model as PM
    src = tmp_path / "proto_img.png"
    shutil.copy(FIX / "synthetique.png", src)
    pw = PM.Work(PM.new_document(src, PD.detect(src)))
    pw.validate_shape(pw.doc["formes"][0]["id"])
    p = pw.save(tmp_path / "w.formes.json")
    h_file, h_img = sha(p), sha(src)
    dlg = gv.import_prototype(p, modal=False)
    assert dlg.t["origine"]["type"] == "import_prototype" and dlg.t["source"]["nature"] == "autre"
    copied = ctx.project.abs(dlg.t["source"]["fichier_projet"])
    assert copied.exists() and copied.parent.name == "references" and sha(copied) == h_img
    assert dlg.reference == copied and any("constructions du prototype" in n for n in dlg.notes)
    assert sha(p) == h_file and sha(src) == h_img                  # originaux ni déplacés ni modifiés
    assert dlg.build()
    wait_run(gv, qapp)
    assert ctx.project.project.runs[-1].status == "COMPLETED"


def test_ebauche_perimee_la_construction_utilise_l_etat_actuel(ctx, gv, qapp, monkeypatch):
    """Ébauche périmée : la confirmation ne construit JAMAIS l'ébauche affichée ; « Non » ne construit rien ;
    « Oui » construit les formes et paramètres ACTUELS."""
    dlg = gv.analyse_photo(None, modal=False)
    plaque = dlg.t["formes"][0]["id"]
    dlg.work.validate_shape(plaque)
    dlg.refresh()
    g = dict(T.forme(dlg.t, plaque)["geometrie"])
    g["rayon_coin"] = 14.0
    dlg.work.set_geometry(plaque, g)
    dlg.refresh()
    assert dlg.refresh_preview(wait=True)
    g["rayon_coin"] = 20.0
    dlg.work.set_geometry(plaque, g)
    dlg.set_global_thickness(0.13)
    assert dlg.preview_stale()
    n = len(ctx.project.project.runs)
    asked = []
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QMessageBox.StandardButton.No)
    assert dlg.build() is False and len(ctx.project.project.runs) == n and dlg.isVisible()
    assert asked and "ACTUELLES" in asked[0]
    assert not list((ctx.project.root / "metadata").glob("cad_revisions/*.json"))   # rien d'écrit
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    assert dlg.build()
    wait_run(gv, qapp)
    run = ctx.project.project.runs[-1]
    doc = run_doc(ctx, run)
    ext = next(c for c in doc["contours"] if c["id"] == f"{plaque}.ext")
    assert run.status == "COMPLETED" and ext["forme"]["rayon_coin_px"] == 20.0
    assert doc["epaisseur"]["globale"]["valeur"] == 0.13            # paramètres actuels, pas ceux de l'ébauche


def test_arrondi_du_panneau_applique_depuis_formes_cao(ctx, gv, qapp):
    """La valeur « Arrondi des arêtes » affichée dans le panneau du générateur est celle de la construction."""
    gv.backend.setCurrentIndex(gv.backend.findData("cad_parts"))       # « Formes CAO… » n'existe qu'ici
    be = gv.current_backend()
    assert be.id == "cad_parts" and gv.shapes_btn.isVisibleTo(gv)
    gv.form.set_specs(be.param_specs, {**be.default_params(), "edge_round_pct": 5.0})
    dlg = gv.analyse_photo(None, modal=False)
    dlg.work.validate_shape(dlg.t["formes"][0]["id"])
    dlg.refresh()
    assert dlg.build()
    wait_run(gv, qapp)
    run = ctx.project.project.runs[-1]
    meta = json.loads((ctx.project.abs(run.run_dir) / "generation.json").read_text(encoding="utf-8"))["metadata"]
    assert run.status == "COMPLETED" and run.params["edge_round_pct"] == 5.0
    c = meta["pieces"][0]["conge"]
    assert c["applique"] and c["aretes_arrondies"] > 0
