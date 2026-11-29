"""CAO B1 : analyse hiérarchique (planche_hierarchie v2), épaisseur globale, seuils relatifs, rejeu sans analyse.

Remplace les tests de caractérisation des défauts v1 (îlot perdu, hiérarchie aplatie, épaisseur par pièce, seuils
en pixels) : ces défauts sont corrigés, les tests décrivent maintenant le comportement voulu."""
import json
import threading

import numpy as np
import pytest
from PIL import Image, ImageDraw

from app.geometry import design as D
from app.geometry.sheet_analysis import analyze_sheet

cq = pytest.importorskip("cadquery")
CLEAR = (0, 0, 0, 0)
INK = (200, 100, 50, 255)


def sheet(path, size=(700, 500), draw=None):
    """Planche RGBA dessinée dans un repère 700 × 500 puis mise à l'échelle de `size` (même géométrie)."""
    sx, sy = size[0] / 700, size[1] / 500
    im = Image.new("RGBA", size, CLEAR)
    d = ImageDraw.Draw(im)
    for kind, box, fill in draw:
        b = (box[0] * sx, box[1] * sy, box[2] * sx, box[3] * sy)
        (d.rectangle if kind == "r" else d.ellipse)(b, fill=fill)
    im.save(path)
    return path


NEST = [("r", (20, 20, 520, 480), INK), ("r", (80, 80, 460, 420), CLEAR), ("r", (130, 130, 410, 370), INK),
        ("e", (200, 180, 340, 320), CLEAR), ("r", (250, 230, 290, 270), INK), ("e", (560, 60, 680, 180), INK)]


def analyze(path, **params):
    return analyze_sheet(path, read={"fichier": path.name}, params=params or None)


def by_id(doc):
    return {p["id"]: p for p in doc["pieces"]}


def test_plate_with_opening(tmp_path):
    doc, _ = analyze(sheet(tmp_path / "a.png", draw=[("r", (50, 50, 450, 350), INK), ("e", (150, 120, 250, 220), CLEAR)]))
    (p,) = doc["pieces"]
    o = next(c for c in doc["contours"] if c["role"] == "ouverture")
    assert p["ouvertures"] == [o["id"]] and o["parent"] == p["contour_exterieur"] and o["forme"]["type"] == "cercle"
    assert not D.blocking(D.validate_design(doc))


def test_island_and_three_nesting_levels_are_kept(tmp_path):
    doc, _ = analyze(sheet(tmp_path / "n.png", draw=NEST))
    pieces = by_id(doc)
    levels = sorted((p["niveau"], p["inclus_dans"] is not None, len(p["ouvertures"])) for p in pieces.values())
    assert levels == [(0, False, 0), (0, False, 1), (1, True, 1), (2, True, 0)]   # disque, plaque, îlot, îlot²
    island = next(p for p in pieces.values() if p["niveau"] == 1)
    deep = next(p for p in pieces.values() if p["niveau"] == 2)
    plate = next(p for p in pieces.values() if p["niveau"] == 0 and p["ouvertures"])
    assert island["inclus_dans"] == plate["ouvertures"][0] and deep["inclus_dans"] == island["ouvertures"][0]
    assert doc["assemblage"]["groupes"] == [{"id": "G1", "racine": plate["id"],
                                             "pieces": [plate["id"], island["id"], deep["id"]],
                                             "raison": "pièces imbriquées : îlots situés dans des ouvertures"}]
    rep = D.build_design(doc, tmp_path / "out")
    assert rep["statut"] == "complet" and len(rep["detail"]) == 4 and all(d["valide"] for d in rep["detail"])


def test_disjoint_pieces_of_different_sizes_share_one_thickness(tmp_path):
    doc, _ = analyze(sheet(tmp_path / "t.png", draw=[("r", (20, 20, 320, 320), INK), ("r", (400, 100, 450, 150), INK)]))
    parts = D.design_to_parts(doc)
    assert len(parts) == 2 and {round(p.z1 - p.z0, 9) for p in parts} == {0.06}   # 6 % de L pour toutes
    assert "identique pour toutes les pièces" in doc["epaisseur"]["globale"]["regle"]


def test_thickness_override_through_a_revision(tmp_path):
    doc, _ = analyze(sheet(tmp_path / "t.png", draw=[("r", (20, 20, 320, 320), INK), ("r", (400, 100, 450, 150), INK)]))
    small = min(doc["pieces"], key=lambda p: p["mesures_px"]["aire"])["id"]
    r2 = D.revise(doc, {f"epaisseur.par_piece.{small}": {"valeur": 0.02, "unite": "relative"}})
    th = {p.name: p.z1 - p.z0 for p in D.design_to_parts(r2)}
    assert th[small] == pytest.approx(0.02) and sorted(th.values())[-1] == pytest.approx(0.06)
    assert r2["epaisseur"]["par_piece"][small]["provenance"] == "choix_utilisateur"


def test_same_geometry_at_three_resolutions(tmp_path):
    """Tolérances de comparaison : boîtes et centres à 1,5 % de L, aires à 4 % (rastérisation), ouvertures et
    imbrication identiques, épaisseur exactement égale."""
    docs = {s: analyze(sheet(tmp_path / f"r{s}.png", size=(int(700 * s), int(500 * s)), draw=NEST))[0]
            for s in (0.5, 1.0, 2.0)}
    ref = D.design_to_parts(docs[1.0])
    for s, doc in docs.items():
        assert [(p["id"], p["niveau"], len(p["ouvertures"])) for p in doc["pieces"]] == \
               [(p["id"], p["niveau"], len(p["ouvertures"])) for p in docs[1.0]["pieces"]], s
        for a, b in zip(D.design_to_parts(doc), ref):
            pa = np.array(a.profile.points or [a.profile.circle[:2]]).reshape(-1, 2)
            pb = np.array(b.profile.points or [b.profile.circle[:2]]).reshape(-1, 2)
            assert np.allclose(pa.min(0), pb.min(0), atol=0.015) and np.allclose(pa.max(0), pb.max(0), atol=0.015)
            assert a.z1 - a.z0 == b.z1 - b.z0
        eff = doc["analyse"]["parametres"]["aire_min_ouverture"]["valeur_effective_px"]
        assert eff == pytest.approx(0.00006 * doc["repere"]["longueur_reference_px"] ** 2, abs=0.05)   # arrondi à 0,1 px


def test_small_island_exclusion_is_reported(tmp_path):
    doc, ind = analyze(sheet(tmp_path / "s.png", draw=[("r", (20, 20, 520, 480), INK), ("r", (100, 100, 400, 400), CLEAR),
                                                       ("r", (240, 240, 245, 245), INK)]))
    (e,) = doc["analyse"]["exclusions"]["ilots"]
    assert e["dans"] == doc["pieces"][0]["ouvertures"][0] and e["aire_px"] == 36 and "aire <" in e["regle"]
    assert ind["zones"]["ilots_exclus"] == 1
    assert any(i["code"] == "ilot_exclu" for i in D.validate_design(doc) if i["niveau"] == "information")


@pytest.mark.parametrize("draw,code", [
    ([("r", (50, 50, 200, 200), INK), ("r", (201, 201, 350, 350), INK)], "contact_possible"),     # coin commun
    ([("r", (50, 50, 200, 200), INK), ("r", (200, 120, 230, 121), INK), ("r", (230, 50, 380, 200), INK)],
     "contact_possible"),                                                                          # col de 2 px
    ([("r", (0, 100, 300, 300), INK)], "bord_image"),
    ([("r", (50, 50, 200, 350), INK), ("r", (202, 50, 260, 350), INK)], "contact_possible"),     # écart de 1 px
])
def test_ambiguous_contacts_are_reported_not_repaired(tmp_path, draw, code):
    doc, _ = analyze(sheet(tmp_path / "c.png", draw=draw))
    assert len(doc["pieces"]) == 1                                     # rien n'est séparé d'office
    assert code in {a["code"] for a in doc["analyse"]["ambiguites"]}
    assert code in {i["code"] for i in D.validate_design(doc) if i["niveau"] == "avertissement"}


def test_crossing_shapes_form_one_zone_and_this_limit_is_documented(tmp_path):
    doc, _ = analyze(sheet(tmp_path / "x.png", draw=[("r", (50, 150, 450, 200), INK), ("r", (225, 20, 275, 330), INK)]))
    assert len(doc["pieces"]) == 1 and not D.blocking(D.validate_design(doc))
    import app.geometry.sheet_analysis as sa
    assert "se croisent" in sa.__doc__ and "pas détectable" in sa.__doc__


def test_identifiers_are_deterministic_and_survive_parameter_changes(tmp_path):
    img = sheet(tmp_path / "n.png", draw=NEST)
    a, _ = analyze(img)
    b, _ = analyze(img, thickness_rel=0.1)
    assert [(p["id"], p["signature"]) for p in a["pieces"]] == [(p["id"], p["signature"]) for p in b["pieces"]]
    assert [c["id"] for c in a["contours"]] == [c["id"] for c in b["contours"]]


# ---- générateur : description enregistrée, rejeu sans analyse ---------------------------------------------------
def _ctx(run_dir, params, image):
    from app.backends.base import GenerationContext
    run_dir.mkdir(parents=True, exist_ok=True)
    return GenerationContext(input_image=image, run_dir=run_dir, params=params, project_id="p", job_id="j",
                             timeout_s=None, cancel=threading.Event(), on_state=lambda s, m: None)


def test_run_saves_design_and_replay_reads_no_image(tmp_path, monkeypatch):
    from app.backends.registry import BackendRegistry
    be = BackendRegistry().get("cad_parts")
    img = sheet(tmp_path / "n.png", draw=NEST)
    out1 = be.run(_ctx(tmp_path / "run1", {"image_read": "source de l'étape Image"}, img), {"comfy": None, "project": None})
    design = tmp_path / "run1" / "cad" / "cad_design.json"
    doc = D.load_design(design)
    assert out1.metadata["cad_design"]["design_id"] == doc["design_id"] and doc["revision"] == 1
    assert json.loads((tmp_path / "run1" / "cad" / "validation.json").read_text(encoding="utf-8"))["constats"]

    def forbidden(*a, **k):
        raise AssertionError("analyse d'image appelée pendant le rejeu")
    import app.backends.cad_parts as cp
    import app.geometry.parts as parts_mod
    import app.geometry.sheet_analysis as sa
    monkeypatch.setattr(sa, "analyze_sheet", forbidden)
    monkeypatch.setattr(parts_mod, "foreground_info", forbidden)
    monkeypatch.setattr(parts_mod, "sheet_parts", forbidden)
    monkeypatch.setattr(cp, "image_identity", forbidden)
    monkeypatch.setattr(Image, "open", forbidden)
    # 1. point d'entrée isolé
    rep = D.replay(design, tmp_path / "rejeu")
    assert D.compare(D.summary(rep), {d["name"]: {k: d.get(k) for k in ("volume", "boite", "centre", "percages_poches",
                                                                           "valide")} for d in out1.metadata["pieces"]}) == []
    # 2. par le générateur : la description est relue, copiée telle quelle dans le nouveau run
    out2 = be.run(_ctx(tmp_path / "run2", {"replay_design": str(design), "replay_of": "run1"}, img),
                  {"comfy": None, "project": None})
    assert D.load_design(tmp_path / "run2" / "cad" / "cad_design.json") == doc
    assert out2.metadata["rejeu"]["sha256"] == D.canonical_sha(doc) and out2.metadata["rejeu"]["run_source"] == "run1"
    assert "aucune image lue" in out2.metadata["image_lue"]["selection"]
    assert D.compare({d["name"]: d for d in out2.metadata["pieces"]}, {d["name"]: d for d in out1.metadata["pieces"]}) == []


def test_replay_of_an_invalid_description_builds_nothing(tmp_path):
    from app.backends.registry import BackendRegistry
    from app.core.errors import L3DError
    img = sheet(tmp_path / "n.png", draw=NEST)
    doc, _ = analyze(img)
    doc["epaisseur"]["globale"]["valeur"] = -1.0
    bad = D.save_design(doc, tmp_path / "bad" / "cad_design.json")
    with pytest.raises(L3DError) as e:
        BackendRegistry().get("cad_parts").run(_ctx(tmp_path / "run", {"replay_design": str(bad)}, img),
                                               {"comfy": None, "project": None})
    assert e.value.category == "DESIGN_INVALID" and "epaisseur.globale" in e.value.cause
    assert not (tmp_path / "run" / "cad" / "parts.step").exists()
    v = json.loads((tmp_path / "run" / "cad" / "validation.json").read_text(encoding="utf-8"))
    assert any(i["cible"] == "epaisseur.globale" and i["niveau"] == "bloquant" for i in v["constats"])
    with pytest.raises(ValueError):
        D.replay(bad, tmp_path / "rejeu")


def test_revision_replay_changes_thickness_and_keeps_ids(tmp_path):
    img = sheet(tmp_path / "n.png", draw=NEST)
    doc, _ = analyze(img)
    r1 = D.build_design(doc, tmp_path / "r1")
    r2doc = D.revise(doc, {"epaisseur.globale": 0.12})
    path = D.save_design(r2doc, tmp_path / "r2" / "cad_design.json")
    r2 = D.replay(path, tmp_path / "r2" / "out")
    s1, s2 = D.summary(r1), D.summary(r2)
    assert set(s1) == set(s2)
    for k in s1:
        assert s2[k]["volume"] == pytest.approx(2 * s1[k]["volume"], rel=1e-6)    # épaisseur ×2, même contour
    assert r2["design"]["revision"] == 2


def test_service_replay_creates_a_new_linked_run_and_keeps_the_original(tmp_path):
    import hashlib

    from app.backends.registry import BackendRegistry
    from app.core.config import MachineConfig
    from app.services import image_service
    from app.services.generation_service import GenerationService
    from app.services.project_service import ProjectService
    ps = ProjectService.create(tmp_path, "Rejeu")
    ps.project.source_image = ps.rel(image_service.import_original(sheet(tmp_path / "n.png", draw=NEST), ps.root,
                                                                   ps.project.asset_slug))
    ps.project.input_choice = "original"
    ps.save()
    be, svc = BackendRegistry().get("cad_parts"), GenerationService(ps, MachineConfig())
    r1 = svc.generate(be, {"image_read": "source de l'étape Image"}, "", threading.Event(), on_state=lambda *a: None)
    d1 = ps.abs(r1.run_dir) / "cad" / "cad_design.json"
    h1 = hashlib.sha256(d1.read_bytes()).hexdigest()
    r2 = svc.generate(be, {"replay_design": ps.rel(d1), "replay_of": r1.run_id}, "", threading.Event(),
                      on_state=lambda *a: None)
    d2 = ps.abs(r2.run_dir) / "cad" / "cad_design.json"
    assert r2.run_id != r1.run_id and D.load_design(d2) == D.load_design(d1)
    assert hashlib.sha256(d1.read_bytes()).hexdigest() == h1                      # original intact
    gen2 = json.loads((ps.abs(r2.run_dir) / "generation.json").read_text(encoding="utf-8"))
    assert gen2["metadata"]["rejeu"]["run_source"] == r1.run_id
    assert r2.input_image == ps.project.source_image                               # image d'origine du design
