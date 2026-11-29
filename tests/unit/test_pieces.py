"""Découpe en pièces : fonctions pures du vote (sans Blender ni IA)."""
import numpy as np
from PIL import Image

from app.services.pieces_service import (diffuser, lire_identifiants, nettoyer, normaliser, part_dans, voter)


def bande(nf: int):
    """Faces 0..nf-1 en bande, chacune voisine de la suivante, normales identiques."""
    paires = np.stack([np.arange(nf - 1), np.arange(1, nf)], 1)
    return {"paires": paires, "cos_paires": np.ones(nf - 1), "centre": np.c_[np.arange(nf), np.zeros(nf), np.zeros(nf)]}


def test_normaliser_pluriels():
    labels = ["roof", "wall", "stair", "lamp"]
    assert normaliser("Walls", labels) == "wall"
    assert normaliser(" stairs ", labels) == "stair"
    assert normaliser("roof", labels) == "roof"
    assert normaliser("chimney", labels) is None


def test_lire_identifiants(tmp_path):
    a = np.zeros((2, 2, 3), np.uint8)
    a[0, 1] = (0, 0, 1)              # face 0
    a[1, 0] = (0, 1, 0)              # face 255
    Image.fromarray(a).save(tmp_path / "id.png")
    ids = lire_identifiants(tmp_path / "id.png")
    assert ids.tolist() == [[-1, 0], [255, -1]]


def test_part_dans():
    face = np.array([0, 0, 1, 1, -1])
    region = np.array([True, False, True, True, True])
    pixels = np.bincount(face[face >= 0], minlength=3)
    assert part_dans(face, region, pixels, 3).tolist() == [0.5, 1.0, 0.0]


def test_diffuser_remplit_les_faces_sans_vote():
    votes = np.zeros((6, 2))
    votes[0, 0] = 1
    votes[5, 1] = 1
    etiq = diffuser(votes, bande(6), 6)
    assert etiq[0] == 0 and etiq[5] == 1
    assert etiq[1] == 0 and etiq[4] == 1


def test_diffuser_freinee_par_arete_vive():
    g = bande(4)
    g["cos_paires"] = np.array([1.0, -1.0, 1.0])   # arête vive entre 1 et 2
    votes = np.zeros((4, 2))
    votes[0, 0] = 1
    votes[3, 1] = 1
    assert diffuser(votes, g, 4).tolist() == [0, 0, 1, 1]


def test_nettoyer_absorbe_les_petits_morceaux():
    etiq = np.array([0] * 10 + [1] + [0] * 10)
    out, n = nettoyer(etiq, bande(21)["paires"], 21, seuil=3)
    assert n == 1 and set(out.tolist()) == {0}


def test_voter_surface_et_detail(tmp_path):
    """Masque SAM d'un type « détail » limité au cadre Qwen du même type ; masque géant rejeté."""
    ids = np.full((10, 10), -1)
    ids[:, :5] = 0                     # face 0 à gauche
    ids[:, 5:] = 1                     # face 1 à droite
    rgb = np.zeros((10, 10, 3), np.uint8)
    rgb[..., 2] = (ids + 1).astype(np.uint8)
    Image.fromarray(rgb).save(tmp_path / "v_id.png")
    porte = np.zeros((10, 10), np.uint8)
    porte[:, :] = 255                  # SAM « door » couvre tout : rejeté (> 50 %)
    Image.fromarray(porte).save(tmp_path / "porte.png")
    mur = np.zeros((10, 10), np.uint8)
    mur[:, :5] = 255
    Image.fromarray(mur).save(tmp_path / "mur.png")
    vues = [{"image": "v.png", "identifiants": "v_id.png"}]
    boites = [{"vue": "v.png", "erreur": None, "boites": [
        {"label": "wall", "bbox_2d": [0, 0, 1000, 1000]},
        {"label": "door", "bbox_2d": [500, 0, 1000, 1000]}]}]
    masques = {("v.png", "wall"): tmp_path / "mur.png", ("v.png", "door"): tmp_path / "porte.png"}
    votes, info = voter(vues, boites, masques, ["wall", "door"], 2, tmp_path)
    assert info["masques_rejetes"] == 1    # le masque « door » couvre toute l'image
    assert votes[0].argmax() == 0          # face gauche : mur (masque SAM)
    assert votes[1].argmax() == 1          # face droite : porte (cadre Qwen plus petit)
