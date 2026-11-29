"""Incrément UI Image : état d'enregistrement, source de la prochaine génération, sections repliées, aperçu.

Aucune IA : détourage « fond uni », pas d'agrandissement ; ui_state désactivé (rien n'est mémorisé)."""
import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PIL import Image  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.ui import ui_state  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def view(qapp, tmp_path):
    from app.core.config import MachineConfig
    from app.services import image_service
    from app.services.project_service import ProjectService
    from app.ui.context import AppContext
    from app.ui.views.image_view import ImageView
    ui_state.set_enabled(False)
    img = tmp_path / "carre.png"
    im = Image.new("RGB", (200, 160), (255, 255, 255))
    for x in range(60, 140):
        for y in range(40, 120):
            im.putpixel((x, y), (180, 60, 30))
    im.save(img)
    ps = ProjectService.create(tmp_path, "Image UI")
    ps.project.source_image = ps.rel(image_service.import_original(img, ps.root, ps.project.asset_slug))
    ps.save()
    ctx = AppContext(MachineConfig())
    ctx.persist_config = False
    v = ImageView(ctx)
    ctx.set_project(ps)
    return v, ps


def test_state_not_saved_then_saved_then_modified(view):
    v, ps = view
    assert v.state_badge.state == "unsaved" and "Pas encore" in v.state_badge.text()
    assert "originale" in v.source_note.text()                 # rien d'enregistré : la génération prend l'original
    v.save_btn.click()
    assert v.state_badge.state == "saved" and ps.project.prepared_image
    assert "à jour" in v.source_note.text() and v.saved_label.text().startswith("Enregistrée : source/prepared/")
    v.margin.setValue(0.05)
    assert v.state_badge.state == "unsaved" and "non enregistrée" in v.state_badge.text()
    assert "dernière image préparée enregistrée" in v.source_note.text()
    v.margin.setValue(ps.project.prep_settings.margin)        # retour aux valeurs enregistrées
    assert v.state_badge.state == "saved"


def test_collapsed_sections_stay_active_and_summarize(view):
    v, ps = view
    assert not v.sec_mask.is_expanded() and v.tolerance.isEnabled()
    v.tolerance.setValue(40)                                  # replié, toujours lu par settings()
    assert v.settings().plain_tolerance == 40
    assert "tolérance 40" in v.sec_mask.summary.text() and not v.sec_mask.summary.isHidden()
    v.rotation.setValue(90)
    assert "rotation 90°" in v.sec_orient.summary.text()
    v.save_btn.click()
    saved = json.loads((ps.root / "project.json").read_text(encoding="utf-8"))["prep_settings"]
    assert saved["plain_tolerance"] == 40 and saved["rotation"] == 90


def test_preview_modes_and_sections_do_not_change_settings(view):
    v, _ = view
    v.margin.setValue(0.2)
    before = v.settings().model_dump(mode="json")
    for mode in ("original", "compare", "prepared", "original"):
        v._set_mode(mode)
    for sec in (v.sec_cutout, v.sec_framing, v.sec_mask, v.sec_orient, v.sec_colors, v.sec_views, v.sec_analysis):
        sec.set_expanded(not sec.is_expanded())
        sec.set_expanded(not sec.is_expanded())
    assert v.settings().model_dump(mode="json") == before
    v._set_mode("compare")
    assert not v.orig.isHidden() and not v.prep.isHidden()
    v._set_mode("original")
    assert v.prep.isHidden() and not v.view_mode.isEnabled()


def test_source_choice_is_saved_and_described(view):
    v, ps = view
    v.save_btn.click()
    v._set_choice_key("original")
    assert ps.project.input_choice == "original" and "réglages de préparation non appliqués" in v.source_note.text()
    v._set_choice_key("prepared")
    assert ps.project.input_choice == "prepared"


def test_reset_marks_modified_without_saving(view):
    v, ps = view
    v.margin.setValue(0.3)
    v.save_btn.click()
    v._reset()
    assert v.settings().margin == 0.15 and v.state_badge.state == "unsaved"
    assert ps.project.prep_settings.margin == 0.3              # rien n'est écrit sans « Enregistrer »
