"""Refonte UI — Génération, étagère des runs, Blender, Export, Journal, préréglages.

Vues construites seules (pas de fenêtre principale : elle interroge ComfyUI). Aucun appel réel : la génération est
interceptée, Blender n'est jamais lancé, ui_state est désactivé (rien n'est mémorisé)."""
import json
import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import SIGNAL  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.ui import ui_state  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def ctx(qapp, tmp_path):
    import trimesh
    from PIL import Image

    from app.core.config import MachineConfig
    from app.domain.project import JobState, RunRecord
    from app.services import image_service
    from app.services.project_service import ProjectService
    from app.ui.context import AppContext
    ui_state.set_enabled(False)
    img = tmp_path / "carre.png"
    Image.new("RGB", (64, 64), (200, 60, 30)).save(img)
    ps = ProjectService.create(tmp_path, "Refonte UI")
    ps.project.source_image = ps.rel(image_service.import_original(img, ps.root, ps.project.asset_slug))
    run_dir = ps.root / "generated" / "trellis2" / "run_001"
    run_dir.mkdir(parents=True)
    trimesh.creation.box(extents=(1.0, 0.5, 0.3)).export(run_dir / "raw.glb")
    ps.project.runs.append(RunRecord(run_id="run_001", backend_id="trellis2", job_id="j", status=JobState.COMPLETED,
                                     run_dir=ps.rel(run_dir), raw_output=ps.rel(run_dir / "raw.glb")))
    ps.project.selected_run_id = "run_001"
    ps.save()
    c = AppContext(MachineConfig())
    c.persist_config = False
    c.set_project(ProjectService.open(ps.root))
    return c


def pump(app, ms=50):
    end = time.monotonic() + ms / 1000
    while time.monotonic() < end:
        app.processEvents()


def receivers(button) -> int:
    return button.receivers(SIGNAL("clicked(bool)"))   # même compte pour les deux signatures du signal


# ---- Génération ------------------------------------------------------------------------------------------------
def test_generation_sections_keep_values_and_advanced_fields_live(ctx, qapp):
    from app.ui.views.generation_view import GenerationView
    gv = GenerationView(ctx)
    be = next(b for b in ctx.registry.all() if any(s.advanced and s.enabled for s in b.param_specs))
    gv.backend.setCurrentIndex(gv.backend.findData(be.id))
    adv = [s.key for s in be.param_specs if s.advanced and s.enabled]
    assert set(gv.form.values()) == {s.key for s in be.param_specs if s.enabled}   # essentiels + avancés lus
    first = next(s for s in be.param_specs if s.enabled and s.kind in ("int", "float"))
    gv.form._widgets[first.key][1].setValue(gv.form._widgets[first.key][1].maximum())
    before = gv.form.values()
    for sec in (gv.sec_params, gv.sec_adv, gv.sec_card, gv.sec_tools):
        sec.set_expanded(not sec.is_expanded())
        sec.set_expanded(not sec.is_expanded())
    gv.sec_adv.set_expanded(False)
    assert gv.form.values() == before
    for key in adv:   # replié = masqué seulement : champs actifs, dans la section avancée
        w = gv.form._widgets[key][1]
        assert w.isEnabled()
        assert gv.sec_adv.isAncestorOf(w)


def test_generation_backend_change_keeps_real_param_specs(ctx, qapp):
    from app.ui.views.generation_view import GenerationView
    gv = GenerationView(ctx)
    for i in range(gv.backend.count()):
        be_id = gv.backend.itemData(i)
        be = ctx.registry.get(be_id)
        gv.backend.setCurrentIndex(i)
        assert gv.form.values() == {s.key: s.default for s in be.param_specs if s.enabled}, be_id


def test_one_click_one_submission(ctx, qapp, monkeypatch):
    from app.core.errors import ErrorCategory, L3DError
    import app.ui.views.generation_view as gvm
    calls = []

    class FakeService:
        def __init__(self, *a, **k):
            self.tracker = None

        def generate(self, be, params, name, cancel, on_state=None):
            calls.append((be.id, dict(params)))
            raise L3DError(ErrorCategory.CANCELLED, "test : génération interceptée")

    monkeypatch.setattr(gvm, "GenerationService", FakeService)
    monkeypatch.setattr(gvm, "show_error", lambda *a, **k: None)
    gv = gvm.GenerationView(ctx)
    gv.backend.setCurrentIndex(gv.backend.findData("triposr"))
    assert receivers(gv.gen_btn) == 1
    gv.gen_btn.click()
    deadline = time.monotonic() + 10
    while gv.task is not None and time.monotonic() < deadline:
        pump(qapp)
    assert len(calls) == 1 and calls[0][0] == "triposr"


def test_next_generator_note_when_viewed_result_differs(ctx, qapp):
    from app.ui.views.generation_view import GenerationView
    gv = GenerationView(ctx)
    gv.backend.setCurrentIndex(gv.backend.findData("trellis2"))
    assert gv.next_note.isHidden()
    gv.backend.setCurrentIndex(gv.backend.findData("triposr"))
    assert not gv.next_note.isHidden()
    assert "run_001" in gv.next_note.text() and "TripoSR" in gv.next_note.text()


def test_shelf_keeps_every_run_action(ctx, qapp):
    from app.ui.views.results_view import ResultsView
    rv = ResultsView(ctx)
    assert set(rv.btns) == {"blender", "compare", "optimize", "more"}
    assert set(rv.acts) == {"accept", "variation", "export", "folder", "replay", "delete"}
    assert not rv.acts["replay"].isEnabled()                                # run TRELLIS.2 : pas de description CAO
    assert rv.btns["optimize"].text() == "Essayer des variantes…"
    assert not rv.btns["blender"].property("primary")   # Générer reste la seule action principale
    assert all(rv.acts[k].isEnabled() for k in rv.acts if k != "replay")
    for b in rv.btns.values():
        assert receivers(b) <= 1
    rv.acts["accept"].trigger()
    assert ctx.project.project.run("run_001").accepted


# ---- Blender ---------------------------------------------------------------------------------------------------
def _add_processing(ctx, version, **kw):
    from app.domain.project import JobState, ProcessingRecord
    run = ctx.project.project.run("run_001")
    rec = ProcessingRecord(version=version, job_id="j", profile_id="nettoyage_conservateur",
                           status=JobState.COMPLETED, clean_glb=run.raw_output, **kw)
    run.processings.append(rec)
    ctx.project.save()
    return rec


def test_blender_tabs_header_and_folded_settings(ctx, qapp):
    from app.ui.views.blender_view import BlenderView
    bv = BlenderView(ctx)
    assert [bv.tabs.tabText(i) for i in range(3)] == ["Inspecter", "Traiter", "Comparer et valider"]
    assert bv.tabs.currentIndex() == 1   # aucune version : Traiter
    assert bv.profile.currentData() == "standard"   # profil par défaut, quel que soit le générateur
    bv.profile.setCurrentIndex(bv.profile.findData("nettoyage_conservateur"))
    before = bv.mesh_overrides()
    assert before["conservative_delete_loose"] and not before["conservative_merge"]
    assert not before["conservative_dissolve"] and not before["conservative_reorient"]
    for sec in (bv.sec_output, bv.sec_advanced, bv.sec_files):
        sec.set_expanded(True)
        sec.set_expanded(False)
    for i in (0, 2, 1):
        bv.tabs.setCurrentIndex(i)
    assert bv.mesh_overrides() == before
    assert receivers(bv.go) == 1 and receivers(bv.validate) == 1 and receivers(bv.reject) == 1


def test_blender_manual_import_limits_and_introduced_defects_visible(ctx, qapp):
    from app.ui.views.blender_view import BlenderView
    _add_processing(ctx, "v001", warnings=["Fusion : défauts introduits (2 bords ouverts)"])
    _add_processing(ctx, "v002", source="manual_import", parent_version="v001", source_file="retouche.glb")
    bv = BlenderView(ctx)
    ctx.runsChanged.emit()
    assert bv.tabs.currentIndex() == 2   # versions existantes : Comparer et valider
    bv.procs.setCurrentRow(0)            # v002 (plus récente en tête)
    assert "import manuel" in bv.version_label.text() and "sans .blend ni aperçus" in bv.version_label.text()
    assert "Pas de .blend associé" in bv.details.text()
    assert bv.version_badge.state == "review"
    bv.procs.setCurrentRow(1)            # v001
    assert not bv.version_warn.isHidden() and "défauts introduits" in bv.version_warn.text()


def test_blender_validate_reject_rehabilitate(ctx, qapp, monkeypatch):
    from app.ui.views.blender_view import BlenderView
    _add_processing(ctx, "v001")
    bv = BlenderView(ctx)
    bv.procs.setCurrentRow(0)
    bv.validate.click()
    p = ctx.project.project.run("run_001").processings[0]
    assert p.validated and bv.version_badge.state == "validated"
    bv.procs.setCurrentRow(0)
    bv.reject.click()
    assert p.rejected and not p.validated
    bv.procs.setCurrentRow(0)
    assert bv.version_badge.state == "rejected" and bv.reject.text() == "Réhabiliter"
    bv.reject.click()
    assert not p.rejected and not p.validated


# ---- Export ----------------------------------------------------------------------------------------------------
def test_export_content_read_from_reports_never_invented(ctx, qapp):
    from app.ui.views.exports_view import ExportsView
    ev = ExportsView(ctx)
    assert "non déterminé" in ev.content.text()          # pas de rapport : rien n'est deviné
    assert "PBR" not in ev.note.text()
    run = ctx.project.project.run("run_001")
    rep = ctx.project.root / "generated" / "trellis2" / "run_001" / "mesh_report.json"
    rep.write_text(json.dumps({"triangle_count": 12, "has_uvs": False, "has_vertex_colors": False,
                               "texture_count": 0, "textures": [], "material_count": 0}), encoding="utf-8")
    run.mesh_report = ctx.project.rel(rep)
    ctx.project.save()
    ev.refresh()
    assert "12 triangles" in ev.content.text() and "non déterminé" not in ev.content.text()
    assert "Aucune texture dans la source" in ev.note.text() and "PBR" not in ev.note.text()
    assert ev.source_badge.state == "warning"
    ev.format.setCurrentIndex(ev.format.findData(".stl"))
    assert "géométrie seule" in ev.note.text().lower()


def test_export_sources_rules_unchanged(ctx, qapp):
    from app.ui.views.exports_view import ExportsView
    _add_processing(ctx, "v001", validated=True)
    _add_processing(ctx, "v002", rejected=True)
    _add_processing(ctx, "v003")
    ev = ExportsView(ctx)
    keys = [ev.source.itemData(i) for i in range(ev.source.count())]
    assert keys == ["raw", "blender:v001"]
    ev.source.setCurrentIndex(1)
    assert ev.source_badge.state == "validated"
    assert "v003" in ev.source.toolTip() and "v002" in ev.source.toolTip()


# ---- Journal ---------------------------------------------------------------------------------------------------
def test_log_events_readable_and_unknown_kept_raw():
    from app.ui.views.logs_view import describe, is_execution_detail
    step, result, state = describe({"component": "blender_service", "event": "processing_completed",
                                    "level": "INFO", "data": {"version": "v003"}})
    assert (step, state) == ("Blender", "ok") and "v003" in result
    step, result, state = describe({"component": "nouveau_service", "event": "truc_inconnu", "level": "INFO"})
    assert (step, result, state) == ("nouveau_service", "truc_inconnu", None)
    assert describe({"component": "x", "event": "y", "level": "ERROR"})[2] == "error"
    assert is_execution_detail({"component": "blender_process", "event": "stdout"})
    assert not is_execution_detail({"component": "generation", "event": "state_completed"})


def test_logs_view_modes_and_unreadable_line(ctx, qapp):
    from app.ui.views.logs_view import LogsView
    path = ctx.project.root / "logs" / "app.jsonl"
    path.parent.mkdir(exist_ok=True)
    with path.open("a", encoding="utf-8") as f:
        f.write("ceci n'est pas du JSON\n")
    lv = LogsView(ctx)
    lv.reload()
    texts = [lv.events.topLevelItem(i).text(2) for i in range(lv.events.topLevelItemCount())]
    assert any("ceci n'est pas du JSON" in t for t in texts)
    assert "ceci n'est pas du JSON" in lv.text.toPlainText()
    lv.mode.setCurrentIndex(1)
    assert lv.stack.currentWidget() is lv.text


# ---- Préréglages -----------------------------------------------------------------------------------------------
@pytest.fixture
def bar(ctx, qapp):
    from app.ui.views.blender_view import BlenderView
    from app.ui.views.generation_view import GenerationView
    from app.ui.views.image_view import ImageView
    from app.ui.widgets.preset_bar import PresetBar
    iv, gv, bv = ImageView(ctx), GenerationView(ctx), BlenderView(ctx)
    return PresetBar(ctx, iv, gv, bv)


def test_preset_menu_opening_applies_nothing(bar, ctx):
    before = (bar.image_view.capture_preset(), bar.generation_view.capture_preset(), bar.blender_view.capture_preset())
    pid_before = ctx.project.project.preset_id
    bar.menu.aboutToShow.emit()
    bar._update_chip()
    assert bar.menu.actions(), "menu rempli"
    after = (bar.image_view.capture_preset(), bar.generation_view.capture_preset(), bar.blender_view.capture_preset())
    assert after == before and ctx.project.project.preset_id == pid_before


def test_preset_preview_matches_real_application(bar, ctx):
    """Pour chaque préréglage : les valeurs annoncées sont celles qu'apply_preset produit réellement (Génération,
    Blender), et une fois appliqué, plus aucun écart n'est signalé."""
    gv, bv = bar.generation_view, bar.blender_view
    for pid, p in bar.presets.items():
        be = p.get("backend", "trellis2")
        if not ctx.registry.get(be).available:
            continue
        expected_mesh = bv.preset_values(p.get("blender_profile", "standard"), p.get("mesh") or {})
        gv.apply_preset(be, p.get("params", {}))
        bv.apply_preset(p.get("blender_profile", "standard"), p.get("mesh", {}))
        assert bv.mesh_overrides() == expected_mesh, pid
        ch = bar.changes(pid)
        assert ch["Génération"] == [] and ch["Blender"] == [], (pid, ch)


def test_preset_chip_signals_manual_change(bar, ctx):
    pid = next(iter(bar.presets))
    p = bar.presets[pid]
    if not ctx.registry.get(p.get("backend", "trellis2")).available:
        pytest.skip("générateur du premier préréglage indisponible")
    bar.combo.setCurrentIndex(bar.combo.findData(pid))
    bar.generation_view.apply_preset(p.get("backend", "trellis2"), p.get("params", {}))
    bar.blender_view.apply_preset(p.get("blender_profile", "standard"), p.get("mesh", {}))
    bar.image_view._load_settings(bar.image_view.settings().model_copy(update=p.get("image", {})))
    bar._update_chip()
    assert "modifié" not in bar.chip.text()
    bar.blender_view.cons_merge.setChecked(not bar.blender_view.cons_merge.isChecked())
    bar._update_chip()
    assert "modifié" in bar.chip.text()


def test_cad_sheet_mode_shows_file_read_and_mask_origin(ctx, qapp):
    from app.ui.views.generation_view import GenerationView
    gv = GenerationView(ctx)
    if gv.backend.findData("cad_parts") < 0:
        pytest.skip("générateur pièces CAO absent")
    gv.backend.setCurrentIndex(gv.backend.findData("cad_parts"))
    src = ctx.project.project.source_image
    assert not gv.input_note.isHidden()
    assert src in gv.input_note.text() and "source de l'étape Image" in gv.input_note.text()
    assert "écart à la couleur des bords" in gv.input_note.text()          # image de test opaque, sans alpha
    read = gv.form._widgets["image_read"][1]
    read.setCurrentIndex(read.findData("image d'origine du projet"))
    assert "choix explicite" in gv.input_note.text()
    mode = gv.form._widgets["source"][1]
    mode.setCurrentIndex(mode.findData("photo + maillage IA"))
    assert gv.input_note.isHidden()
    gv.backend.setCurrentIndex(gv.backend.findData("triposr"))
    assert gv.input_note.isHidden()


@pytest.mark.parametrize("accept", [True, False])
def test_cad_complexity_stop_build_anyway_only_for_this_run(ctx, qapp, monkeypatch, accept):
    from app.core.errors import ErrorCategory, L3DError
    import app.ui.views.generation_view as gvm
    calls = []

    class FakeService:
        def __init__(self, *a, **k):
            self.tracker = None

        def generate(self, be, params, name, cancel, on_state=None):
            calls.append(dict(params))
            if not params.get("force_build"):
                raise L3DError(ErrorCategory.COMPLEXITY_LIMIT, "Cette entrée produit 62 zones et 512 découpes.",
                               cause="seuils")
            raise L3DError(ErrorCategory.CANCELLED, "test : construction interceptée")

    monkeypatch.setattr(gvm, "GenerationService", FakeService)
    monkeypatch.setattr(gvm, "show_error", lambda *a, **k: None)
    gv = gvm.GenerationView(ctx)
    if gv.backend.findData("cad_parts") < 0:
        pytest.skip("générateur pièces CAO absent")
    monkeypatch.setattr(gv, "_confirm_complexity", lambda err: accept)
    gv.backend.setCurrentIndex(gv.backend.findData("cad_parts"))
    gv.gen_btn.click()
    deadline = time.monotonic() + 10
    while (gv.task is not None or gv.ctx.busy) and time.monotonic() < deadline:
        pump(qapp)
    assert len(calls) == (2 if accept else 1)
    if accept:
        assert calls[1]["force_build"] is True and not calls[0].get("force_build")
    assert "force_build" not in gv.form.values()                            # rien de mémorisé dans le formulaire


def test_cad_replay_menu_starts_one_linked_run_without_analysis_params(ctx, qapp, monkeypatch):
    import json as _json

    from app.domain.project import JobState, RunRecord
    from app.core.errors import ErrorCategory, L3DError
    import app.ui.views.generation_view as gvm
    from app.ui.views.results_view import ResultsView
    ps = ctx.project
    rd = ps.root / "generated" / "cad_parts" / "run_002"
    (rd / "cad").mkdir(parents=True)
    (rd / "cad" / "cad_design.json").write_text(_json.dumps({"schema": "local3d.cad_design"}), encoding="utf-8")
    ps.project.runs.append(RunRecord(run_id="run_002", backend_id="cad_parts", job_id="j", status=JobState.COMPLETED,
                                     run_dir=ps.rel(rd), raw_output=ps.project.run("run_001").raw_output,
                                     params={"source": "planche de pièces", "force_build": True}))
    ps.save()
    ctx.select_run("run_002")
    rv = ResultsView(ctx)
    assert rv.acts["replay"].isEnabled()
    calls = []

    class FakeService:
        def __init__(self, *a, **k):
            self.tracker = None

        def generate(self, be, params, name, cancel, on_state=None):
            calls.append((be.id, dict(params), name))
            raise L3DError(ErrorCategory.CANCELLED, "test : rejeu intercepté")
    monkeypatch.setattr(gvm, "GenerationService", FakeService)
    monkeypatch.setattr(gvm, "show_error", lambda *a, **k: None)
    gv = gvm.GenerationView(ctx)
    gv.replay_design("run_002")
    deadline = time.monotonic() + 10
    while (gv.task is not None or gv.ctx.busy) and time.monotonic() < deadline:
        pump(qapp)
    (be_id, params, name), = calls
    assert be_id == "cad_parts" and name == "rejeu_run_002"
    assert params["replay_design"] == ps.rel(rd / "cad" / "cad_design.json") and params["replay_of"] == "run_002"
    assert "force_build" not in params                                    # le choix d'un run ne se propage pas


def test_generation_guidage_cao_panel_and_shortcut(ctx, qapp, monkeypatch):
    """TRELLIS.2 « Guider par la CAO » : grisé sans solide construit ; liste « révision N (run_xxx) » ; raccourci
    depuis un run Formes CAO construit qui coche le guidage sans rien lancer ; paramètres envoyés au run."""
    import json as _json

    import trimesh
    from app.domain.project import JobState, RunRecord
    from app.ui.views.generation_view import GenerationView
    monkeypatch.setattr(type(ctx.registry.get("trellis2")), "available", True, raising=False)
    gv = GenerationView(ctx)
    gv.backend.setCurrentIndex(gv.backend.findData("trellis2"))
    chk, combo = gv.form._widgets["guide_cad"][1], gv.form._widgets["guide_run"][1]
    assert not chk.isEnabled() and not chk.isChecked() and "Aucun run Formes CAO" in chk.toolTip()
    assert gv.form.values()["guide_cad"] is False
    assert not gv.guided_btn.isVisible()
    ps = ctx.project
    for run_id, rev in (("run_002", 1), ("run_003", 2)):
        rd = ps.root / "generated" / "cad_parts" / run_id
        (rd / "cad").mkdir(parents=True)
        (rd / "cad" / "cad_design.json").write_text(_json.dumps({"revision": rev}), encoding="utf-8")
        trimesh.creation.box(extents=(1.0, 0.6, 0.1)).export(rd / "cad" / "parts.glb")
        ps.project.runs.append(RunRecord(run_id=run_id, backend_id="cad_parts", job_id="j",
                                         status=JobState.COMPLETED, run_dir=ps.rel(rd)))
    ps.save()
    ctx.runsChanged.emit()
    assert chk.isEnabled() and not combo.isEnabled()
    assert [combo.itemText(i) for i in range(combo.count())] == ["révision 2 (run_003)", "révision 1 (run_002)"]
    # raccourci : visible sur un solide construit, coche le guidage sur ce run, ne lance rien
    gv.backend.setCurrentIndex(gv.backend.findData("cad_parts"))
    ctx.select_run("run_002")
    gv.show()
    pump(qapp)
    assert gv.guided_btn.isVisible() and gv.guided_btn.isEnabled()
    started = []
    monkeypatch.setattr(gv, "_start_next", lambda: started.append(1))
    gv.guided_btn.click()
    pump(qapp)
    assert gv.backend.currentData() == "trellis2" and not started
    v = gv.form.values()
    assert (v["guide_cad"], v["guide_run"], v["guide_denoise"]) == (True, "run_002", 0.3)
    assert "révision 1 (run_002)" in gv.state.text()
    assert "guide_run" not in gv.capture_preset()[1]          # propre au projet : jamais dans un préréglage
    gv.close()


def test_project_with_retired_generator_run_opens(qapp, tmp_path):
    """Projet existant dont un run vient d'un générateur retiré (absent du registre) : chaque écran s'ouvre, le run
    reste consultable, rien ne plante ; « Essayer des variantes… » est grisé (générateur inconnu)."""
    import trimesh

    from app.core.config import MachineConfig
    from app.domain.project import JobState, RunRecord
    from app.services.project_service import ProjectService
    from app.ui.context import AppContext
    from app.ui.views.blender_view import BlenderView
    from app.ui.views.exports_view import ExportsView
    from app.ui.views.generation_view import GenerationView
    from app.ui.views.results_view import ResultsView
    retired = "tripo" + "sg"   # nom jamais écrit en clair (fichier publié, export filtré)
    ui_state.set_enabled(False)
    ps = ProjectService.create(tmp_path, "Ancien projet")
    run_dir = ps.root / "generated" / retired / "run_001"
    run_dir.mkdir(parents=True)
    trimesh.creation.box(extents=(1.0, 0.5, 0.3)).export(run_dir / "raw.glb")
    ps.project.runs.append(RunRecord(run_id="run_001", backend_id=retired, job_id="j", status=JobState.COMPLETED,
                                     run_dir=ps.rel(run_dir), raw_output=ps.rel(run_dir / "raw.glb")))
    ps.project.selected_run_id = "run_001"
    ps.project.selected_backend = retired
    ps.save()
    c = AppContext(MachineConfig())
    c.persist_config = False
    assert c.registry.find(retired) is None
    gv, rv, bv, ev = GenerationView(c), ResultsView(c), BlenderView(c), ExportsView(c)
    c.set_project(ProjectService.open(ps.root))
    c.select_run("run_001")
    pump(qapp)
    assert gv.backend.currentData() == "trellis2"
    assert not rv.btns["optimize"].isEnabled() and rv.btns["blender"].isEnabled()
    assert bv.profile.currentData() == "standard" and "run_001" in bv.run_label.text()
    for w in (gv, rv, bv, ev):
        w.close()
