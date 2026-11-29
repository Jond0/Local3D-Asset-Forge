"""Schéma « local3d.cad_design » v1 : validation localisée, révisions immuables, conversion vers le constructeur.

Documents construits à la main (aucune image) : plaque 400 × 300 px avec une ouverture contenant un îlot percé."""
import copy
import json
import math

import pytest

from app.geometry import design as D


def rect(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def make_doc(**over) -> dict:
    doc = {
        "schema": D.SCHEMA, "version": D.VERSION, "design_id": "d" * 32, "revision": 1, "revision_precedente": None,
        "cree_le": "2026-10-17T00:00:00+02:00", "changements": [],
        "source": {"fichier_projet": "source/prepared/x.png", "sha256": "0" * 64, "dimensions_px": [500, 400]},
        "analyse": {"algorithme": "planche_hierarchie", "version": 2, "parametres": {}, "exclusions": {},
                    "ambiguites": []},
        "repere": {"origine": "coin bas-gauche de la boîte de référence", "axes": "x droite, y haut, z avant",
                   "boite_reference_px": [50, 50, 450, 350], "longueur_reference_px": 400, "echelle": 1 / 400,
                   "unite": "relative", "definition_unite": "1 = plus grand côté de la boîte de référence"},
        "calibration": None,
        "epaisseur": {"globale": {"valeur": 0.05, "unite": "relative", "provenance": "estimee",
                                  "regle": "5 % du plus grand côté de la planche"}, "par_piece": {}},
        "pieces": [
            {"id": "P1", "contour_exterieur": "P1.ext", "ouvertures": ["P1.o1"], "inclus_dans": None, "niveau": 0},
            {"id": "P2", "contour_exterieur": "P2.ext", "ouvertures": ["P2.o1"], "inclus_dans": "P1.o1", "niveau": 1},
        ],
        "contours": [
            {"id": "P1.ext", "role": "exterieur", "piece": "P1", "parent": None, "provenance": "mesuree_px",
             "forme": {"type": "polygone", "points_px": rect(50, 50, 450, 350)}},
            {"id": "P1.o1", "role": "ouverture", "piece": "P1", "parent": "P1.ext", "provenance": "mesuree_px",
             "forme": {"type": "polygone", "points_px": rect(100, 100, 300, 300)}},
            {"id": "P2.ext", "role": "exterieur", "piece": "P2", "parent": None, "provenance": "mesuree_px",
             "forme": {"type": "polygone", "points_px": rect(150, 150, 250, 250)}},
            {"id": "P2.o1", "role": "ouverture", "piece": "P2", "parent": "P2.ext", "provenance": "mesuree_px",
             "forme": {"type": "cercle", "centre_px": [200, 200], "rayon_px": 20}},
        ],
    }
    doc.update(over)
    return doc


def codes(issues, level="bloquant"):
    return {(i["code"], i["cible"]) for i in issues if i["niveau"] == level}


def test_valid_document_has_no_blocking_issue_and_says_relative_units():
    issues = D.validate_design(make_doc())
    assert not D.blocking(issues)
    assert ("unite_relative", "repere") in codes(issues, "information")


@pytest.mark.parametrize("mutate,expected", [
    (lambda d: d["contours"][1]["forme"]["points_px"][0].__setitem__(0, math.nan), ("nombre_non_fini", "contours[1].forme.points_px[0][0]")),
    (lambda d: d["epaisseur"]["globale"].__setitem__("valeur", 0), ("epaisseur", "epaisseur.globale")),
    (lambda d: d["epaisseur"]["globale"].__setitem__("unite", "mm"), ("unite", "epaisseur.globale")),
    (lambda d: d["epaisseur"]["par_piece"].__setitem__("P9", {"valeur": 0.1, "unite": "relative", "provenance": "choix_utilisateur"}), ("reference", "epaisseur.par_piece.P9")),
    (lambda d: d["pieces"][0]["ouvertures"].append("P9.o1"), ("reference", "P9.o1")),
    (lambda d: d["pieces"][1].__setitem__("inclus_dans", "P1.ext"), ("reference", "P2")),
    (lambda d: d["contours"][1].__setitem__("provenance", "devinee"), ("provenance", "P1.o1")),
    (lambda d: d["contours"][1]["forme"].__setitem__("points_px", [[0, 0], [1, 1]]), ("contour_degenere", "P1.o1")),
    (lambda d: d["contours"][1]["forme"].__setitem__("points_px", [[0, 0], [10, 0], [20, 0]]), ("contour_degenere", "P1.o1")),
    (lambda d: d["contours"][1]["forme"].__setitem__("points_px", [[100, 100], [300, 300], [300, 100], [100, 300]]), ("auto_intersection", "P1.o1")),
    (lambda d: d["contours"][1]["forme"].__setitem__("points_px", rect(400, 100, 500, 300)), ("ouverture_hors_parent", "P1.o1")),
    (lambda d: d["contours"][3]["forme"].__setitem__("rayon_px", 70), ("ouverture_hors_parent", "P2.o1")),
    (lambda d: d["contours"][2]["forme"].__setitem__("points_px", rect(150, 150, 350, 250)), ("ilot_hors_ouverture", "P2")),
    (lambda d: d.__setitem__("calibration", {"valeur": -1, "unite": "mm", "provenance": "fournie",
                                             "applique_a": {"type": "segment_px", "points_px": [[0, 0], [10, 0]]}}), ("calibration", "calibration")),
    (lambda d: d.__setitem__("calibration", {"valeur": 100, "unite": "mm", "provenance": "estimee",
                                             "applique_a": {"type": "segment_px", "points_px": [[0, 0], [10, 0]]}}), ("calibration", "calibration")),
])
def test_invalid_documents_are_refused_with_a_located_error(mutate, expected):
    doc = make_doc()
    mutate(doc)
    assert expected in codes(D.validate_design(doc))


def test_overlapping_openings_and_cycle_detected():
    doc = make_doc()
    doc["contours"].append({"id": "P1.o2", "role": "ouverture", "piece": "P1", "parent": "P1.ext",
                            "provenance": "mesuree_px", "forme": {"type": "polygone", "points_px": rect(250, 120, 400, 280)}})
    doc["pieces"][0]["ouvertures"].append("P1.o2")
    assert ("ouvertures_chevauchees", "P1.o1") in codes(D.validate_design(doc))
    cyc = make_doc()
    cyc["pieces"][0]["inclus_dans"] = "P2.o1"                     # P1 dans P2, P2 dans P1
    assert any(c == "cycle" for c, _ in codes(D.validate_design(cyc)))


def test_wrong_schema_version_refused():
    assert codes(D.validate_design(make_doc(version=99))) == {("schema", "document")}


def test_design_to_parts_uses_one_frame_one_thickness_and_overrides():
    doc = make_doc()
    doc["epaisseur"]["par_piece"]["P2"] = {"valeur": 0.02, "unite": "relative", "provenance": "choix_utilisateur"}
    parts = {p.name: p for p in D.design_to_parts(doc)}
    assert parts["P1"].z1 == pytest.approx(0.05) and parts["P2"].z1 == pytest.approx(0.02)
    assert parts["P1"].profile.points[0] == pytest.approx((0.0, 1 - 0.25))     # (50,50) px → (0, 0.75) : y vers le haut
    assert parts["P2"].cuts[0].profile.circle == pytest.approx((0.375, 0.375, 0.05))
    assert "îlot dans P1.o1" in parts["P2"].kind


def test_calibration_gives_physical_units_and_provenance_is_kept():
    doc = make_doc(calibration={"valeur": 200.0, "unite": "mm", "provenance": "fournie",
                                "applique_a": {"type": "segment_px", "points_px": [[50, 50], [450, 50]],
                                               "description": "largeur du contour P1.ext"}})
    assert not D.blocking(D.validate_design(doc))
    f, unit = D.scale_factor(doc)
    assert unit == "mm" and f == pytest.approx(200.0)                       # 400 px = 1 unité relative = 200 mm
    p1 = {p.name: p for p in D.design_to_parts(doc)}["P1"]
    assert p1.z1 == pytest.approx(10.0)                                     # 0,05 × 200 mm
    assert max(x for x, _ in p1.profile.points) == pytest.approx(200.0)


def test_revision_is_new_linked_and_never_overwrites(tmp_path):
    doc = make_doc()
    path = D.save_design(doc, tmp_path / "cad_design.json")
    with pytest.raises(FileExistsError):
        D.save_design(doc, path)
    before = copy.deepcopy(doc)
    r2 = D.revise(doc, {"epaisseur.globale": 0.08, "epaisseur.par_piece.P2": {"valeur": 0.03, "unite": "relative"}},
                  parent_run="run_001")
    assert doc == before                                                     # parent inchangé
    assert r2["revision"] == 2 and r2["design_id"] == doc["design_id"]
    assert r2["revision_precedente"] == {"revision": 1, "sha256": D.canonical_sha(doc), "run_id": "run_001"}
    assert [p["id"] for p in r2["pieces"]] == ["P1", "P2"]                   # identifiants conservés
    assert r2["epaisseur"]["globale"]["provenance"] == "choix_utilisateur"
    assert r2["epaisseur"]["par_piece"]["P2"]["provenance"] == "choix_utilisateur"
    assert {c["champ"] for c in r2["changements"]} == {"epaisseur.globale", "epaisseur.par_piece.P2"}
    assert json.loads(path.read_text(encoding="utf-8")) == doc
    with pytest.raises(KeyError):
        D.revise(doc, {"contours": []})
