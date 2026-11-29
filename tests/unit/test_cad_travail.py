"""Travail CAO (« Formes CAO… ») et cad_design v3 : reconnaissance, conversion en description, hiérarchie, v3 additif,
aller-retour d'une description existante, changements, import du prototype, effet chiffré d'une correction."""
import copy
import hashlib
import json
import math
import shutil
from pathlib import Path

import pytest

from app.geometry import design as D
from app.geometry import primitives as G
from app.geometry import travail as T
from app.geometry.shape_detection import detect

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "formes"
TRUTH = json.loads((FIX / "synthetique.json").read_text(encoding="utf-8"))
EXAMPLE = Path(__file__).resolve().parents[1] / "fixtures" / "cad" / "exemple_cad_design_cassette.json"
cq = pytest.importorskip("cadquery")


def find(t, centre, tol=6):
    return next(f["id"] for f in t["formes"] if math.dist(G.centre_of(f["geometrie"]), centre) < tol)


@pytest.fixture
def travail(tmp_path):
    img = tmp_path / "synthetique.png"
    shutil.copy(FIX / "synthetique.png", img)
    read = {"fichier_projet": "source/x.png", "nature": "preparee", "selection": "test",
            "sha256": hashlib.sha256(img.read_bytes()).hexdigest(), "dimensions_px": [800, 500]}
    return T.from_analysis(img, read, detect(img))


def corrected(t):
    """Parcours type : plaque (coin corrigé), trou confirmé, ellipse = creux, rectangle = relief, cercle ajouté."""
    w = T.Work(t)
    plaque = t["formes"][0]["id"]
    g = dict(T.forme(t, plaque)["geometrie"])
    g["rayon_coin"] = 30.0
    w.set_geometry(plaque, g)
    w.validate_shape(plaque)
    hole, ell, rect = (find(t, TRUTH[k]["centre"]) for k in ("trou", "ellipse_sombre", "rectangle_clair"))
    w.validate_shape(hole)
    w.set_role(ell, "creux")
    w.validate_shape(ell)
    w.set_role(rect, "relief")
    w.validate_shape(rect)
    added = w.add(G.ellipse_from_box(304, 334, 356, 386), "ouverture_traversante")
    return w, plaque, hole, ell, rect, added


def test_rien_de_construit_sans_validation(travail):
    doc, issues, rep = T.all_issues(travail)
    assert doc["pieces"] == [] and any(i["code"] == "aucune_piece" for i in D.blocking(issues))
    assert {n["raison"] for n in rep["non_construites"]} == {"proposition non validée"}
    assert all(not f["role_confirme"] and f["etat"] == "proposee" for f in travail["formes"])


def test_description_v3_et_volume_exact(travail, tmp_path):
    w, plaque, hole, ell, rect, added = corrected(travail)
    doc, issues, rep = T.all_issues(travail)
    assert not D.blocking(issues) and doc["version"] == 3
    p = doc["pieces"][0]
    assert p["id"] == plaque and set(p["ouvertures"]) == {hole, added} and p["creux"] == [ell] and p["reliefs"] == [rect]
    c = {c["id"]: c for c in doc["contours"]}
    assert c[f"{plaque}.ext"]["forme"]["type"] == "rectangle" and c[ell]["forme"]["type"] == "ellipse"
    assert c[ell]["profondeur"]["provenance"] == "estimee" and c[rect]["hauteur"]["provenance"] == "estimee"
    assert any(i["code"] == "hypothese" and i["cible"] == "epaisseur.globale" for i in issues)
    marks = {n["forme"] for n in rep["non_construites"]}
    assert len(marks) == 4                                         # marques : proposées, non validées
    rep_b = D.build_design(doc, tmp_path / "b")
    det = rep_b["detail"][0]
    assert rep_b["statut"] == "complet" and det["valide"] and det["fermee"] and det["reliefs"] == 1
    # volume analytique : plaque arrondie + relief − creux − deux trous (le trou ajouté ne touche pas le relief)
    L = doc["repere"]["longueur_reference_px"]
    e = D.thickness_of(doc, plaque)
    A = lambda cid: G.area(D.forme_to_geometry(c[cid]["forme"])) / L ** 2      # noqa: E731
    expected = A(f"{plaque}.ext") * e + A(rect) * D.feature_depth(doc, c[rect]) \
        - A(ell) * D.feature_depth(doc, c[ell]) - (A(hole) + A(added)) * e
    assert det["volume"] == pytest.approx(expected, rel=2e-3)      # rel : échantillonnage des aires
    # correction mesurable : rayon du trou ajouté 26 → 40 px
    g = dict(T.forme(travail, added)["geometrie"])
    r0 = g["rx"]
    g.update(rx=40.0, ry=40.0)
    w.set_geometry(added, g)
    rep2 = D.build_design(T.to_design(travail)[0], tmp_path / "c")
    assert det["volume"] - rep2["detail"][0]["volume"] == pytest.approx(math.pi * (40 ** 2 - r0 ** 2) / L ** 2 * e,
                                                                        rel=1e-6)


def test_hierarchie_ilot_et_hors_volume(travail):
    w = T.Work(travail)
    plaque = travail["formes"][0]["id"]
    w.validate_shape(plaque)
    hole = find(travail, TRUTH["trou"]["centre"])
    w.validate_shape(hole)
    isl = w.add(G.ellipse_from_box(230, 210, 270, 250), "volume_principal")   # disque dans le trou : îlot
    out = w.add(G.ellipse_from_box(-60, -60, -10, -10), "creux")             # hors de tout volume
    doc, issues, rep = T.all_issues(travail)
    pieces = {p["id"]: p for p in doc["pieces"]}
    assert pieces[isl]["inclus_dans"] == hole and pieces[isl]["niveau"] == 1
    assert any(i["cible"] == out and i["code"] == "hors_volume" and i["niveau"] == "bloquant" for i in issues)
    w.set_included(plaque, False)                                  # exclusion propagée (règle B2)
    eff = D.effective_inclusion(T.to_design(travail)[0])
    assert not eff[plaque] and not eff[hole] and not eff[isl]


def test_v2_si_aucune_addition(travail):
    w = T.Work(travail)
    plaque = travail["formes"][0]["id"]
    w.set_geometry(plaque, {"type": "contour", "points": [[100, 80], [700, 80], [700, 420], [100, 420]]})
    w.validate_shape(plaque)
    w.validate_shape(find(travail, TRUTH["trou"]["centre"]))       # cercle
    assert T.to_design(travail)[0]["version"] == 2


def test_aller_retour_description_existante_identique():
    doc = D.load_design(EXAMPLE)
    before = hashlib.sha256(EXAMPLE.read_bytes()).hexdigest()
    t = T.from_design(doc, "run_x", "docs/x.json")
    new, rep = T.to_design(t)
    assert D.content_equal(doc, new) and T.changes(doc, new) == [] and new["version"] == 2
    assert t["origine"]["sha256"] == D.canonical_sha(doc)
    assert hashlib.sha256(EXAMPLE.read_bytes()).hexdigest() == before
    rev = T.make_revision(t)
    assert rev["revision"] == doc["revision"] + 1 and rev["design_id"] == doc["design_id"]
    assert rev["revision_precedente"] == {"revision": doc["revision"], "sha256": D.canonical_sha(doc), "run_id": "run_x"}


def test_changements_d_une_description_modifiee():
    doc = D.load_design(EXAMPLE)
    t = T.from_design(doc, "run_x", None)
    w = T.Work(t)
    op = next(f for f in t["formes"] if f["role"] == "ouverture_traversante")
    w.set_role(op["id"], "creux")
    w.set_depth(op["id"], 0.01)
    with pytest.raises(ValueError):
        w.delete(op["id"])                                         # élément de la description : exclure, pas supprimer
    new = T.make_revision(t)
    champs = {c["champ"] for c in new["changements"]}
    assert {f"role.{op['id']}", f"profondeur.{op['id']}"} <= champs and new["version"] == 3
    c = {c["id"]: c for c in new["contours"]}[op["id"]]
    assert c["profondeur"] == {"valeur": 0.01, "unite": "relative", "provenance": "choix_utilisateur"}
    assert op["id"] in next(p for p in new["pieces"] if p["id"] == op["piece"])["creux"]


def test_validation_v3():
    doc = D.load_design(EXAMPLE)
    t = T.from_design(doc, "r", None)
    w = T.Work(t)
    op = next(f for f in t["formes"] if f["role"] == "ouverture_traversante")
    w.set_role(op["id"], "creux")
    w.set_depth(op["id"], 10.0)                                    # plus profond que l'épaisseur
    assert any(i["code"] == "creux_traversant" for i in D.validate_design(T.to_design(t)[0]))
    w.set_depth(op["id"], 0.01, "mm")                              # mm sans calibration
    assert any(i["code"] == "unite" for i in D.validate_design(T.to_design(t)[0]))
    bad = copy.deepcopy(T.to_design(t)[0])
    c = next(c for c in bad["contours"] if c["id"] == op["id"])
    c["forme"] = {"type": "rectangle", "centre_px": [1, 1], "largeur_px": 10, "hauteur_px": 4, "angle_deg": 0,
                  "rayon_coin_px": 3}
    assert any(i["code"] == "contour_degenere" for i in D.validate_design(bad))


def test_import_du_prototype_meme_ebauche(tmp_path):
    """Un travail du prototype importé donne la même géométrie que le constructeur du prototype."""
    pytest.importorskip("experiments.formes_simples")  # prototype absent du depot public
    from experiments.formes_simples import construction as PC
    from experiments.formes_simples import detection as PD
    from experiments.formes_simples import model as PM
    img = tmp_path / "s.png"
    shutil.copy(FIX / "synthetique.png", img)
    before = hashlib.sha256(img.read_bytes()).hexdigest()
    pw = PM.Work(PM.new_document(img, PD.detect(img)))
    props = pw.doc["formes"]
    pw.validate_shape(props[0]["id"])
    for k, role in (("trou", None), ("ellipse_sombre", "creux"), ("rectangle_clair", "relief")):
        fid = next(f["id"] for f in props if math.dist(PM.centre_of(f["geometrie"]), TRUTH[k]["centre"]) < 6)
        if role:
            pw.set_role(fid, role)
        pw.validate_shape(fid)
    pw.set_thickness(0.12)
    path = pw.save(tmp_path / "p.formes.json")
    proto_rep = PC.build(pw.doc, tmp_path / "proto", cross_check=False)
    proto = json.loads(path.read_text(encoding="utf-8"))
    img_path, ok = T.proto_image_ok(proto)
    assert img_path == img.resolve() and ok
    t, notes = T.from_prototype(proto, "source/references/s.png", ok)
    assert t["epaisseur"]["globale"]["provenance"] == "choix_utilisateur" and t["source"]["nature"] == "autre"
    assert any("constructions du prototype" in n for n in notes)
    rep = D.build_design(T.to_design(t)[0], tmp_path / "app")
    assert rep["detail"][0]["volume"] == pytest.approx(proto_rep["resultat"]["volume"], rel=1e-6)
    assert hashlib.sha256(img.read_bytes()).hexdigest() == before and path.read_text(encoding="utf-8") == \
        json.dumps(pw.doc, ensure_ascii=False, indent=1) + "\n"


def test_annuler_retablir_et_sauvegarde(travail, tmp_path):
    class PS:
        root = tmp_path
    w, plaque, *_ = corrected(travail)
    assert w.dirty()
    p = T.save(PS, travail)
    w.mark_saved()
    assert not w.dirty() and p.parent.name == "cad_travaux"
    again = T.load(p)
    assert again["formes"] == travail["formes"] and again["propositions_initiales"] == travail["propositions_initiales"]
    n = len(travail["journal"])
    w.undo()
    assert w.dirty() and travail["journal"][-1]["action"] == "annuler" and len(travail["journal"]) == n + 1
    w.redo()
    assert not w.dirty()
    assert [x[1]["travail_id"] for x in T.list_saved(PS)] == [travail["travail_id"]]
