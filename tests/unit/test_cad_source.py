"""Correctif A du générateur pièces CAO (2026-10-16) : image lue, traçabilité, garde-fou de complexité,
opérations ratées signalées, annulation. Aucun appel à ComfyUI."""
import hashlib
import json
import threading

import pytest
from PIL import Image, ImageDraw

from app.backends.base import GenerationContext
from app.backends.registry import BackendRegistry
from app.core.errors import L3DError

cq = pytest.importorskip("cadquery")


def _draw(path, mode="RGB", bg=(236, 237, 239), holes=True):
    """Plaque percée + disque, sur fond uni (RGB) ou transparent (RGBA)."""
    im = Image.new(mode, (600, 400), bg if mode == "RGB" else (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    fill = (120, 80, 200) if mode == "RGB" else (120, 80, 200, 255)
    d.rectangle((40, 60, 340, 300), fill=fill)
    if holes:
        d.ellipse((150, 140, 230, 220), fill=bg if mode == "RGB" else (0, 0, 0, 0))
    d.ellipse((420, 120, 540, 240), fill=(240, 180, 60) if mode == "RGB" else (240, 180, 60, 255))
    im.save(path)
    return path


@pytest.fixture
def project(tmp_path):
    from app.services import image_service
    from app.services.project_service import ProjectService
    ps = ProjectService.create(tmp_path, "CAO source")
    orig = _draw(tmp_path / "orig.png", "RGB", holes=False)            # l'original n'a PAS de perçage
    ps.project.source_image = ps.rel(image_service.import_original(orig, ps.root, ps.project.asset_slug))
    prep = ps.root / "source" / "prepared" / "prep.png"
    prep.parent.mkdir(parents=True, exist_ok=True)
    _draw(prep, "RGBA")                                                 # la préparée a un perçage
    ps.project.prepared_image = ps.rel(prep)
    ps.project.input_choice = "prepared"
    ps.save()
    return ps


def _run(ps, params, tmp_path, cancel=None):
    be = BackendRegistry().get("cad_parts")
    step = ps.abs(ps.project.prepared_image if ps.project.input_choice == "prepared" else ps.project.source_image)
    run_dir = tmp_path / "run"
    run_dir.mkdir(exist_ok=True)
    local = run_dir / "input.png"
    local.write_bytes(step.read_bytes())          # comme GenerationService : copie de l'entrée de l'étape Image
    ctx = GenerationContext(input_image=local, run_dir=run_dir, params=params, project_id="p", job_id="j",
                            timeout_s=None, cancel=cancel or threading.Event(), on_state=lambda s, m: None)
    return be.run(ctx, {"comfy": None, "project": ps}), local


def test_default_reads_step_source_prepared_with_alpha(project, tmp_path):
    out, local = _run(project, {"image_read": "source de l'étape Image"}, tmp_path)
    read, m = out.metadata["image_lue"], out.metadata
    assert out.input_used is None                                        # l'entrée fournie est bien celle lue
    assert read["fichier_projet"] == project.project.prepared_image and "image préparée" in read["selection"]
    assert read["sha256"] == hashlib.sha256(local.read_bytes()).hexdigest()
    assert read["dimensions_px"] == [600, 400] and read["mode"] == "RGBA"
    assert m["masque"]["methode"] == "alpha" and m["masque"]["seuil_alpha"] == 127
    assert len(m["pieces"]) == 2 and m["pieces"][0]["percages_poches"] == 1   # perçage de la préparée


def test_original_on_explicit_choice(project, tmp_path):
    out, _ = _run(project, {"image_read": "image d'origine du projet"}, tmp_path)
    orig = project.abs(project.project.source_image)
    assert out.input_used == orig
    assert out.metadata["image_lue"]["fichier_projet"] == project.project.source_image
    assert "choix explicite" in out.metadata["image_lue"]["selection"]
    assert out.metadata["masque"]["methode"] == "ecart_fond"             # fond uni sans alpha
    assert out.metadata["pieces"][0]["percages_poches"] == 0             # l'original n'a pas de perçage
    assert not out.warnings                                              # fond uni : aucun indice d'inadéquation


def test_step_source_original_already_cut_out_png(tmp_path):
    """Image déjà détourée importée comme original (PNG avec alpha), source « originale » à l'étape Image."""
    from app.services import image_service
    from app.services.project_service import ProjectService
    ps = ProjectService.create(tmp_path, "Détourée")
    ps.project.source_image = ps.rel(image_service.import_original(_draw(tmp_path / "a.png", "RGBA"), ps.root,
                                                                   ps.project.asset_slug))
    ps.project.input_choice = "original"
    ps.save()
    out, _ = _run(ps, {"image_read": "source de l'étape Image"}, tmp_path)
    assert out.metadata["masque"]["methode"] == "alpha"
    assert "image originale" in out.metadata["image_lue"]["selection"]


def test_missing_setting_is_recorded_not_silent(project, tmp_path):
    out, _ = _run(project, {}, tmp_path)
    assert "absent de la requête" in out.metadata["image_lue"]["selection"]


def test_service_records_the_image_actually_read(project, tmp_path):
    from app.core.config import MachineConfig
    from app.services.generation_service import GenerationService
    be = BackendRegistry().get("cad_parts")
    run = GenerationService(project, MachineConfig()).generate(
        be, {"image_read": "image d'origine du projet"}, "", threading.Event(), on_state=lambda *a: None)
    assert run.input_image == project.project.source_image             # et non l'image préparée
    gen = json.loads((project.abs(run.run_dir) / "generation.json").read_text(encoding="utf-8"))
    assert gen["input_image"] == project.project.source_image
    c = gen["metadata"]["construction"]
    assert c["statut"] == "complet" and c["echecs"] == [] and c["moteur"]["cadquery"] and c["constructeur"]["version"] == 2


def test_old_run_described_from_what_it_recorded(project, tmp_path):
    """Run antérieur : seul metadata.image existe ; ni modifié ni réinterprété comme le nouveau défaut."""
    from app.domain.project import JobState, RunRecord
    from app.ui.views.results_view import run_construction_status, run_image_read
    rd = project.root / "generated" / "cad_parts" / "run_001"
    rd.mkdir(parents=True)
    gen = rd / "generation.json"
    gen.write_text(json.dumps({"params": {"source": "planche de pièces"},
                               "metadata": {"source": "planche", "image": "D:\\x\\original.jpg"}}), encoding="utf-8")
    before = gen.read_bytes()
    run = RunRecord(run_id="run_001", backend_id="cad_parts", job_id="j", status=JobState.COMPLETED,
                    run_dir=project.rel(rd), params={"source": "planche de pièces"})

    class Ctx:
        def abs(self, rel):
            return project.abs(rel)
    text = run_image_read(Ctx(), run)
    assert "original.jpg" in text and "run antérieur" in text and "non enregistrés" in text
    assert run_construction_status(Ctx(), run) == ""                   # pas « complet » par défaut
    assert gen.read_bytes() == before and "image_read" not in run.params


def test_guard_stops_before_construction(project, tmp_path, monkeypatch):
    import app.backends.cad_parts as cp
    monkeypatch.setattr(cp, "COMPLEXITY_LIMITS", {"pieces": 1, "decoupes": 150, "sommets_contour": 1500})
    with pytest.raises(L3DError) as e:
        _run(project, {"image_read": "source de l'étape Image"}, tmp_path)
    assert e.value.category == "COMPLEXITY_LIMIT"
    assert "2 zones et 1 découpes" in e.value.message and "Vérifiez le masque" in e.value.message
    assert "Construire quand même" in e.value.suggestion
    assert not (tmp_path / "run" / "cad" / "parts.step").exists()       # rien de construit
    trace = json.loads((tmp_path / "run" / "cad" / "analyse.json").read_text(encoding="utf-8"))
    assert trace["complexite"]["pieces"] == 2 and trace["image_lue"]["sha256"]


def test_build_anyway_applies_to_this_run_and_is_logged(project, tmp_path, monkeypatch):
    import app.backends.cad_parts as cp
    from app.core.logging import LOG
    monkeypatch.setattr(cp, "COMPLEXITY_LIMITS", {"pieces": 1, "decoupes": 150, "sommets_contour": 1500})
    seen = []
    LOG.listeners.append(seen.append)
    try:
        out, _ = _run(project, {"image_read": "source de l'étape Image", "force_build": True}, tmp_path)
    finally:
        LOG.listeners.remove(seen.append)
    assert out.metadata["construire_quand_meme"] is True
    assert any("Construire quand même" in w for w in out.warnings)
    assert any(e.get("event") == "complexity_override" for e in seen)
    assert "force_build" not in {s.key for s in BackendRegistry().get("cad_parts").param_specs}   # jamais un réglage


def test_cancel_stops_construction(project, tmp_path):
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(L3DError) as e:
        _run(project, {"image_read": "source de l'étape Image"}, tmp_path, cancel=cancel)
    assert e.value.category == "CANCELLED"


def test_failed_cut_and_fillet_reported_partial(project, tmp_path, monkeypatch):
    def boom_cut(self, *a, **k):
        raise RuntimeError("découpe impossible (test)")

    def boom_fillet(self, *a, **k):
        raise RuntimeError("congé impossible (test)")
    monkeypatch.setattr(cq.Workplane, "cut", boom_cut)
    monkeypatch.setattr(cq.Workplane, "fillet", boom_fillet)
    out, _ = _run(project, {"image_read": "source de l'étape Image", "edge_round_pct": 10.0}, tmp_path)
    c = out.metadata["construction"]
    assert c["statut"] == "partiel"
    ops = {(f["piece"], f["operation"]) for f in c["echecs"]}
    assert ops == {("P1", "découpe"), ("P1", "congé"), ("P2", "congé")}      # P1 = plaque percée, P2 = disque
    cut = next(f for f in c["echecs"] if f["operation"] == "découpe")
    assert cut["parametres"]["profil"].startswith("cercle") and "découpe impossible" in cut["message"]
    assert cut["geometrie_conservee"] == "pièce sans cette découpe"
    assert any(w.startswith("Résultat partiel : 3 opération(s)") for w in out.warnings)
    assert out.raw_glb.exists()                                          # résultat conservé, mais pas « complet »


def test_guard_messages_are_warnings_not_verdicts():
    from app.backends.cad_parts import adequacy_warnings
    w = adequacy_warnings({"masque": {"methode": "ecart_fond", "dispersion_bords": [30, 28, 31],
                                      "bords_touches": 0.2}, "zones": {"trop_petites": 900}})
    assert len(w) == 3 and not any("n'est pas une planche" in x for x in w)
