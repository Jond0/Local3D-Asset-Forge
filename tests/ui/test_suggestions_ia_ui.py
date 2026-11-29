"""« Suggestions IA » et zones IA dans la fenêtre « Formes CAO… » (IA remplacée par une réponse fixe) : propositions
en pointillés à confirmer, zone tracée à la souris, « Retravailler (IA) » autour d'une forme, relance d'une zone
(indication, autre tirage) qui ne touche que ses suggestions intactes, états de zone, annulation en une étape,
erreurs affichées sans rien changer, IA indisponible sans image de référence, construction des seules formes
validées."""
import os
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtGui import QPen  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.geometry import primitives as G  # noqa: E402
from app.geometry import travail as T  # noqa: E402
from app.ui import ui_state  # noqa: E402

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "formes"


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def pump(app, ms=50):
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        app.processEvents()


@pytest.fixture
def ctx(qapp, tmp_path):
    from app.core.config import MachineConfig
    from app.services import image_service
    from app.services.project_service import ProjectService
    from app.ui.context import AppContext
    ui_state.set_enabled(False)
    ps = ProjectService.create(tmp_path, "Suggestions")
    ps.project.source_image = ps.rel(image_service.import_original(FIX / "synthetique.png", ps.root,
                                                                   ps.project.asset_slug))
    ps.save()
    c = AppContext(MachineConfig())
    c.persist_config = False
    c.set_project(ProjectService.open(ps.root))
    return c


def piece(nom, role, g, prov="derivee_des_pixels"):
    return {"nom": nom, "role_ia": role, "forme_ia": "rectangle" if g["type"] == "rectangle" else "cercle",
            "confiance": 0.9, "boite_px": list(G.bbox(g)), "geometrie": g, "provenance": prov,
            "ajustement": {"forme_retenue": g["type"], "iou_forme": 0.97}}


class Stub:
    """IA simulée : enregistre les demandes, renvoie des pièces selon la zone demandée."""

    def __init__(self):
        self.calls = []
        self.error = None

    def __call__(self, image, cancel, **kw):
        self.calls.append({"image": Path(image), **kw})
        if self.error:
            raise self.error
        z = kw.get("zone")
        if z is None:                                        # toute l'image
            items = [piece("bande", "relief", G.rectangle_from_box(120, 360, 220, 400)),
                     piece("vis", "creux", G.ellipse_from_box(640, 100, 690, 150), "estimee"),
                     piece("trou", "ouverture", G.ellipse_from_box(201, 181, 299, 279))]   # ≈ A4 : déjà présent
        else:
            cx, cy = (z[0] + z[2]) / 2, (z[1] + z[3]) / 2
            r = 10 + 5 * kw.get("seed", 0)
            items = [piece(f"rond {len(self.calls)}", "ouverture", G.ellipse_from_box(cx - r, cy - r, cx + r, cy + r))]
        return {"modele": "qwen3vl_4b_fp8_scaled.safetensors", "mode": "image" if z is None else "zone",
                "objets_separes": 0, "duree_s": 0.1, "objet": "plaque", "cao_possible": True,
                "requetes": [{"type": "zone", "pieces": len(items), "essais": [{"mode": "glouton", "duree_s": 0.1,
                                                                                 "erreur": None}]}],
                "pieces": items}


@pytest.fixture
def editor(ctx, qapp):
    from app.backends.cad_parts import image_identity
    from app.geometry.shape_detection import detect
    from app.ui.widgets.shapes_editor import ShapesEditor
    ps = ctx.project
    path = ps.abs(ps.project.source_image)
    read = {"fichier_projet": ps.project.source_image, "nature": "originale", "selection": "test",
            **image_identity(path)}
    t = T.from_analysis(path, read, detect(path))
    stub = Stub()
    built = []
    dlg = ShapesEditor(ctx, None, on_build=lambda doc: built.append(doc) or "desc.json", travail=t, suggester=stub)
    dlg.resize(1440, 880)
    dlg.show()
    pump(qapp, 150)
    dlg.fit()
    pump(qapp, 50)
    yield dlg, stub, built
    dlg.close_without_prompt()


def vp(dlg, x, y) -> QPoint:
    return dlg.view.mapFromScene(x, y)


def drag(dlg, a, b, steps=6):
    v = dlg.view.viewport()
    pa, pb = vp(dlg, *a), vp(dlg, *b)
    QTest.mousePress(v, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pa)
    for i in range(1, steps + 1):
        QTest.mouseMove(v, pa + (pb - pa) * (i / steps))
    QTest.mouseRelease(v, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, pb)


def wait_ia(dlg, qapp, limit=10):
    end = time.monotonic() + limit
    while dlg._ia_job is not None and time.monotonic() < end:
        pump(qapp, 30)


def test_suggestions_image_entiere_en_propositions_a_confirmer(editor, qapp):
    dlg, stub, built = editor
    n0 = len(dlg.t["formes"])
    QTest.mouseClick(dlg.ia_btn, Qt.MouseButton.LeftButton)
    wait_ia(dlg, qapp)
    assert stub.calls[0]["zone"] is None and stub.calls[0]["image"] == dlg.reference
    assert {f["id"] for f in dlg.t["formes"]} - {f["id"] for f in dlg.t["formes"][:n0]} == {"S1", "S2"}
    assert "2 suggestion(s) ajoutée(s)" in dlg.ia_state.text() and "1 déjà présente" in dlg.ia_state.text()
    assert dlg._items["S1"].pen().style() == Qt.PenStyle.DashLine                # pointillés : à vérifier
    assert dlg._tree["S1"].text(2).endswith("(à confirmer)")
    assert dlg.zones_list.count() == 1 and "Z1" in dlg.zones_list.item(0).text()
    dlg.select("S2")
    assert "APPROXIMATIVE" in dlg.reason.toPlainText() and "« vis »" in dlg.reason.toPlainText()
    # construction : seules les formes validées
    vols = [f["id"] for f in dlg.t["formes"] if f["role"] == "volume_principal"]
    for v in vols:
        dlg.work.validate_shape(v)
    dlg.select("S1")
    QTest.mouseClick(dlg.btn_validate, Qt.MouseButton.LeftButton)
    ids = {c["id"] for c in dlg.working["contours"]}
    assert "S1" in ids and "S2" not in ids
    # une seule étape d'annulation pour la demande
    dlg.undo()
    assert T.forme(dlg.t, "S1")["etat"] == "proposee"
    for _v in vols:
        dlg.undo()
    assert T.zones(dlg.t)
    dlg.undo()
    assert not any(f["id"].startswith("S") for f in dlg.t["formes"]) and not T.zones(dlg.t)


def test_zone_tracee_a_la_souris_puis_relancee_et_etats(editor, qapp):
    dlg, stub, _ = editor
    QTest.mouseClick(dlg.tool_btns["zone"], Qt.MouseButton.LeftButton)
    assert dlg.tool == "zone"
    drag(dlg, (420, 130), (620, 260))
    wait_ia(dlg, qapp)
    z = stub.calls[0]["zone"]
    assert z == pytest.approx([420, 130, 620, 260], abs=3) and stub.calls[0]["seed"] == 0
    assert dlg.tool == "select" and T.zones(dlg.t)[0]["id"] == "Z1" and dlg._zone_selected == "Z1"
    assert any(it.pen().style() == Qt.PenStyle.DashDotLine for it in dlg._zone_items if hasattr(it, "pen"))
    first = [f["id"] for f in T.zone_formes(dlg.t, "Z1")]
    dlg.select(first[0])
    dlg.work.set_role(first[0], "creux")                     # rôle choisi : la forme est conservée
    dlg.request_zone([100, 380, 250, 440])                   # autre zone : jamais touchée par la relance de Z1
    wait_ia(dlg, qapp)
    other = [f["id"] for f in T.zone_formes(dlg.t, "Z2")]
    assert dlg.rerun_zone("Z1", hint="le rond est un trou", wait=True, ask=False)
    call = stub.calls[-1]
    assert call["hint"] == "le rond est un trou" and call["seed"] == 1 and call["zone"] == pytest.approx(z, abs=3)
    ids = {f["id"] for f in dlg.t["formes"]}
    assert first[0] in ids and set(other) <= ids
    QTest.mouseClick(dlg.zone_ok, Qt.MouseButton.LeftButton)
    assert T.zone(dlg.t, "Z1")["etat"] == "verifiee" and not dlg.zone_ok.isEnabled()
    QTest.mouseClick(dlg.zone_todo, Qt.MouseButton.LeftButton)
    assert T.zone(dlg.t, "Z1")["etat"] == "a_retravailler" and "à retravailler" in dlg.zones_list.item(0).text()
    QTest.mouseClick(dlg.zone_del, Qt.MouseButton.LeftButton)
    assert [z["id"] for z in T.zones(dlg.t)] == ["Z2"] and first[0] in {f["id"] for f in dlg.t["formes"]}


def test_retravailler_une_forme(editor, qapp):
    dlg, stub, _ = editor
    a4 = next(f for f in dlg.t["formes"] if f["geometrie"]["type"] == "ellipse" and
              abs(f["geometrie"]["centre"][0] - 250) < 5)
    dlg.select(a4["id"])
    QTest.mouseClick(dlg.btn_rework, Qt.MouseButton.LeftButton)
    wait_ia(dlg, qapp)
    z = T.zones(dlg.t)[0]
    assert z["cible"] == a4["id"] and z["boite_px"] == pytest.approx([140, 120, 360, 340], abs=2)
    assert "autour de " + a4["id"] in dlg.zones_list.item(0).text()
    assert T.forme(dlg.t, a4["id"])["etat"] == "proposee"         # la forme retravaillée reste : on choisit


def test_erreur_affichee_sans_rien_changer_et_ia_indisponible_sans_image(editor, qapp, ctx):
    from app.core.errors import ErrorCategory, L3DError
    dlg, stub, _ = editor
    before = [dict(f) for f in dlg.t["formes"]]
    stub.error = L3DError(ErrorCategory.COMFYUI_OFFLINE, "ComfyUI ne répond pas.")
    assert not dlg.request_suggestions(wait=True)
    assert "ComfyUI ne répond pas" in dlg.ia_state.text() and dlg.t["formes"] == before and not T.zones(dlg.t)
    assert dlg.ia_btn.isEnabled() and dlg.build_btn.isEnabled() == dlg.build_btn.isEnabled()
    dlg.reference = None                                     # image absente ou différente : rien à montrer à l'IA
    dlg.refresh()
    assert not dlg.ia_btn.isEnabled() and not dlg.tool_btns["zone"].isEnabled()
    assert "Indisponible" in dlg.ia_btn.toolTip()


def test_pendant_une_demande_construction_et_annulation_bloquees(editor, qapp):
    import threading
    dlg, stub, _ = editor
    gate = threading.Event()
    real = stub.__call__

    def slow(image, cancel, **kw):
        gate.wait(5)
        return real(image, cancel, **kw)
    dlg.suggester = slow
    dlg.request_suggestions()
    pump(qapp, 50)
    assert dlg._ia_job is not None and not dlg.build_btn.isEnabled() and dlg.ia_stop.isVisible()
    assert not dlg.ia_btn.isEnabled() and not dlg.undo_btn.isEnabled()
    gate.set()
    wait_ia(dlg, qapp)
    assert dlg._ia_job is None and not dlg.ia_stop.isVisible() and any(f["origine"] == "ia" for f in dlg.t["formes"])


def test_enregistrer_et_rouvrir_garde_zones_et_suggestions(editor, qapp, ctx):
    from app.ui.widgets.shapes_editor import ShapesEditor
    dlg, stub, _ = editor
    dlg.request_suggestions(wait=True)
    p = dlg.save_travail()
    t = T.load(p)
    again = ShapesEditor(ctx, None, travail=t, travail_path=p, saved=True, suggester=stub)
    try:
        assert again.zones_list.count() == 1 and "S1" in again._tree and not again.is_modified()
    finally:
        again.close_without_prompt()
