"""« Arrondi des arêtes » du générateur pièces CAO : congés exacts dans le STEP sur le dos, la face avant et le
dessus des reliefs ; rayon plafonné (signalé) ; congés impossibles ajoutés boucle par boucle, refus signalés."""
import pytest

from app.geometry.cad import build_assembly
from app.geometry.parts import Cut, PartSpec, Profile

cq = pytest.importorskip("cadquery")


def plate(adds=(), cuts=()):
    rect = Profile(rect=(0.5, 0.3, 1.0, 0.6, 0.0, 0.0))
    return PartSpec("P", rect, 0.0, 0.1, list(cuts), "rectangle", list(adds))


def fillet_faces(step, z_lo, z_hi):
    shape = cq.importers.importStep(str(step)).val()
    out = 0
    for f in shape.Faces():
        bb = f.BoundingBox()
        if f.geomType() != "PLANE" and bb.zmin >= z_lo - 1e-6 and bb.zmax <= z_hi + 1e-6 and bb.zlen > 1e-6:
            out += 1
    return out, shape


def test_conges_face_avant_dos_et_relief(tmp_path):
    hole = Cut(Profile(circle=(0.25, 0.3, 0.08)))
    pocket = Cut(Profile(rect=(0.7, 0.3, 0.2, 0.2, 0.0, 0.0)), 0.06, 0.1001)
    relief = Cut(Profile(rect=(0.5, 0.15, 0.3, 0.06, 0.0, 0.0)), 0.1, 0.13)
    rep = build_assembly([plate([relief], [hole, pocket])], tmp_path / "o", edge_radius=0.008)
    d = rep["detail"][0]
    assert rep["statut"] == "complet" and d["valide"] and d["conge"]["applique"]
    assert d["conge"]["niveaux"] == [0.0, 0.1, 0.13] and not d["conge"]["plafonne"]
    step = rep["step"]
    front, shape = fillet_faces(step, 0.1 - 0.0081, 0.1)       # face avant : contour, trou, creux, pied du relief
    back, _ = fillet_faces(step, 0.0, 0.0081)                    # dos
    top, _ = fillet_faces(step, 0.13 - 0.0081, 0.13)             # dessus du relief
    assert front >= 4 and back >= 4 and top >= 4
    assert any(f.geomType() == "TORUS" for f in shape.Faces()) and shape.isValid()


def test_rayon_plafonne_et_signale(tmp_path):
    relief = Cut(Profile(rect=(0.5, 0.3, 0.3, 0.2, 0.0, 0.0)), 0.1, 0.11)      # relief de 0,01 : rayon ≤ 0,0045
    rep = build_assembly([plate([relief])], tmp_path / "o", edge_radius=0.03)
    c = rep["detail"][0]["conge"]
    assert c["plafonne"] and c["rayon"] == pytest.approx(0.0045) and c["rayon_demande"] == pytest.approx(0.03)


def test_conges_incompatibles_ajoutes_boucle_par_boucle(tmp_path):
    # relief à 0,004 du bord : son congé de pied et celui du contour se chevauchent
    relief = Cut(Profile(rect=(0.5, 0.054, 0.8, 0.1, 0.0, 0.0)), 0.1, 0.13)
    rep = build_assembly([plate([relief])], tmp_path / "o", edge_radius=0.01)
    d = rep["detail"][0]
    assert d["valide"] and rep["statut"] == "partiel"
    c = d["conge"]
    assert c["applique"] and 0 < c["aretes_arrondies"] < c["aretes"] and c["boucles_refusees"] >= 1
    fail = next(f for f in rep["echecs"] if f["operation"] == "congé")
    assert fail["parametres"]["boucles_refusees"] and "restent vives" in fail["geometrie_conservee"]
