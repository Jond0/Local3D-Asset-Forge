"""Suggestions de pièces par l'IA (« Formes CAO… ») : contrôle des réponses, boîtes → pixels, recalage sur les
pixels, objets séparés, zones, ajout au travail (propositions à confirmer, une étape d'annulation), relance d'une zone
sans toucher au reste, service (IA simulée : aucun ComfyUI nécessaire)."""
import json
import threading
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from app.geometry import design as D
from app.geometry import primitives as G
from app.geometry import suggestions as S
from app.geometry import travail as T
from app.geometry.shape_fit import raster

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "formes"
TRUTH = json.loads((FIX / "synthetique.json").read_text(encoding="utf-8"))
RGB = np.asarray(Image.open(FIX / "synthetique.png").convert("RGB"))
H, W = RGB.shape[:2]


def miou(a, b):
    ma, mb = raster(a, (H, W), (0, 0)), raster(b, (H, W), (0, 0))
    return (ma & mb).sum() / (ma | mb).sum()


def answer(*parts):
    return {"object": "plaque", "cad_suitable": True, "parts": [
        {"name": n, "role": r, "shape": s, "bbox_2d": b, "confidence": 0.9} for n, r, s, b in parts]}


def norm(box, crop=(-0.5, -0.5, W - 0.5, H - 0.5)):
    """Boîte en pixels → coordonnées 0–1000 relatives à la zone montrée à l'IA."""
    x0, y0, x1, y1 = crop
    return [round((box[0] - x0) / (x1 - x0) * 1000), round((box[1] - y0) / (y1 - y0) * 1000),
            round((box[2] - x0) / (x1 - x0) * 1000), round((box[3] - y0) / (y1 - y0) * 1000)]


# ---- réponse de l'IA ------------------------------------------------------------------------------------------------
def test_controle_des_reponses():
    assert S.check_answer(answer(("a", "corps", "rectangle", [0, 0, 10, 10]))) is None
    assert S.check_answer({"object": "x"}) == "pas de liste de pièces"
    assert S.check_answer(answer(("a", "corps", "rectangle", [0, 0, 10]))) == "boîte invalide"
    assert S.check_answer(answer(("a", "corps", "rectangle", [0, 0, 10, 4000]))) == "boîte invalide"
    loop = answer(*[("o", "ouverture", "rectangle", [1, 2, 3, 4])] * 5 + [("b", "corps", "rectangle", [0, 0, 9, 9])])
    assert S.check_answer(loop).startswith("boucle de répétition")


def test_boites_en_pixels_de_l_image_source():
    crop = [99.5, 49.5, 299.5, 149.5]                         # zone de 200 × 100 px montrée à l'IA
    data = answer(("trou", "ouverture", "cercle", [250, 100, 750, 900]), ("vide", "corps", "rectangle", [5, 5, 5, 9]),
                  ("trou", "ouverture", "cercle", [250, 100, 750, 900]), ("x", "inconnu", "libre", [0, 0, 500, 500]))
    out = S.parse_parts(data, crop, (W, H))
    assert len(out) == 2                                      # boîte vide et doublon exact écartés
    assert out[0]["boite_px"] == [149.5, 59.5, 249.5, 139.5] and out[0]["role_ia"] == "ouverture"
    assert out[1]["role_ia"] is None                          # rôle hors liste : non repris


# ---- recalage ---------------------------------------------------------------------------------------------------------
def test_recalage_sur_les_pixels():
    trou = TRUTH["trou"]
    x0, y0, x1, y1 = G.bbox(trou)
    loose = [x0 - 9, y0 + 6, x1 + 5, y1 + 11]                 # boîte de l'IA approximative
    g, prov, info = S.snap(RGB, loose, "cercle")
    assert prov == "derivee_des_pixels" and info["methode"] == "contour_detecte" and g["type"] == "ellipse"
    assert miou(g, trou) > 0.9 > miou(S.from_box(loose, "cercle"), trou)
    rect = TRUTH["rectangle_clair"]
    rb = G.bbox(rect)
    g, prov, _ = S.snap(RGB, [rb[0] + 8, rb[1] - 6, rb[2] + 4, rb[3] + 5], "rectangle")
    assert prov == "derivee_des_pixels" and g["type"] == "rectangle" and miou(g, rect) > 0.9


def test_sans_contour_net_la_boite_de_l_ia_est_gardee_et_marquee_estimee():
    flat = np.full((200, 300, 3), 200, np.uint8)
    g, prov, info = S.snap(flat, [50, 40, 150, 120], "oblong")
    assert prov == "estimee" and info["methode"] == "boite_ia"
    assert g["type"] == "rectangle" and g["rayon_coin"] == pytest.approx(40)      # oblong : demi-hauteur


def test_forme_annoncee_qui_ne_colle_pas_n_est_pas_forcee():
    im = Image.new("RGB", (300, 200), (230, 230, 230))
    ImageDraw.Draw(im).polygon([(60, 150), (150, 30), (240, 150)], fill=(40, 40, 40))   # triangle
    g, prov, _ = S.snap(np.asarray(im), [55, 25, 245, 155], "cercle")
    assert prov == "estimee"                                  # un cercle ne colle pas au triangle : boîte gardée
    g, prov, info = S.snap(np.asarray(im), [55, 25, 245, 155], "polygone")
    assert prov == "derivee_des_pixels" and info["forme_retenue"] == "contour"


# ---- objets séparés, zones, doublons -----------------------------------------------------------------------------------
def test_planche_de_pieces_sur_fond_uni():
    im = Image.new("RGB", (400, 300), (225, 229, 232))
    d = ImageDraw.Draw(im)
    d.rectangle((20, 20, 150, 120), fill=(120, 60, 160))
    d.ellipse((200, 40, 280, 120), fill=(60, 120, 60))
    d.rectangle((40, 180, 360, 260), fill=(30, 30, 30))
    boxes = S.separate_objects(np.asarray(im))
    assert len(boxes) == 3 and boxes[0] == [39.5, 179.5, 360.5, 260.5]


def test_un_seul_objet_n_est_pas_une_planche():
    assert S.separate_objects(RGB) == []                      # une plaque (+ ses formes) : image d'un bloc
    im = Image.new("RGB", (400, 300), (225, 229, 232))
    d = ImageDraw.Draw(im)
    d.rectangle((20, 20, 380, 280), fill=(60, 60, 60))        # grand objet + petit morceau détaché
    d.rectangle((385, 140, 395, 160), fill=(60, 60, 60))
    assert S.separate_objects(np.asarray(im)) == []
    rng = np.random.default_rng(0)                            # fond non uni : pas de séparation
    noisy = rng.integers(0, 255, (300, 400, 3), dtype=np.uint8)
    assert S.separate_objects(noisy) == []


def test_zone_autour_d_une_forme_et_doublons():
    z = S.zone_around(TRUTH["trou"], (W, H))
    assert z == pytest.approx([140.0, 120.0, 360.0, 340.0])  # 100 px × 2,2 autour du centre (250, 230)
    assert S.zone_around({"type": "ellipse", "centre": [2, 2], "rx": 3, "ry": 3, "angle": 0}, (W, H))[0] == -0.5
    formes = [{"id": "A2", "etat": "proposee", "geometrie": TRUTH["trou"]}]
    near = {"nom": "trou", "geometrie": G.ellipse_from_box(203, 182, 302, 281)}
    far = {"nom": "autre", "geometrie": G.ellipse_from_box(600, 50, 650, 100)}
    keep, dup = S.dedupe([near, far, dict(far)], formes)
    assert [k["nom"] for k in keep] == ["autre"] and [d["deja"] for d in dup] == ["A2", "autre"]


# ---- travail : propositions, une étape d'annulation, relance d'une zone -------------------------------------------------
def travail():
    from app.geometry.shape_detection import detect
    det = detect(FIX / "synthetique.png")
    return T.from_analysis(FIX / "synthetique.png", {"fichier_projet": "source/original/s.png", "nature": "originale",
                                                     "selection": "test", "sha256": "x", "dimensions_px": [W, H]}, det)


def result(*items):
    return {"modele": "qwen3vl_4b_fp8_scaled.safetensors", "mode": "zone", "duree_s": 1.0, "objet": "plaque",
            "cao_possible": True, "requetes": [{"type": "zone", "pieces": len(items), "essais": []}],
            "pieces": [{"nom": n, "role_ia": r, "forme_ia": "rectangle", "confiance": 0.8, "boite_px": list(G.bbox(g)),
                        "geometrie": g, "provenance": p, "ajustement": {}} for n, r, g, p in items]}


def test_suggestions_ajoutees_comme_propositions_a_confirmer():
    t = travail()
    w = T.Work(t)
    n0 = len(t["formes"])
    a = G.rectangle_from_box(120, 360, 220, 400)
    b = G.ellipse_from_box(640, 60, 700, 120)
    dup = G.ellipse_from_box(201, 181, 299, 279)              # ≈ le trou déjà proposé par l'analyse
    logo = G.rectangle_from_box(300, 120, 380, 140)
    out = w.apply_suggestions(result(("bande", "relief", a, "derivee_des_pixels"), ("vis", "creux", b, "estimee"),
                                     ("trou", "ouverture", dup, "derivee_des_pixels"),
                                     ("logo", "decor", logo, "estimee")), [100, 40, 720, 450])
    assert out["zone"] == "Z1" and out["ajoutees"] == ["S1", "S2"] and out["deja_presentes"] == 1
    assert out["decors"] == 1 and out["approximatives"] == 1
    s1, s2 = T.forme(t, "S1"), T.forme(t, "S2")
    assert (s1["etat"], s1["role"], s1["role_confirme"], s1["role_provenance"]) == \
        ("proposee", "relief", False, T.SUGGESTION)
    assert s2["role"] == "creux" and s2["geometrie_provenance"] == "estimee"
    assert s1["suggestion"]["zone"] == "Z1" and s1["suggestion"]["nom"] == "bande"
    z = T.zone(t, "Z1")
    assert z["etat"] == "a_verifier" and z["essais"][0]["deja_presentes"][0]["nom"] == "trou"
    assert z["essais"][0]["decors_non_ajoutes"][0]["nom"] == "logo"           # décor : noté, pas ajouté
    doc, rep = T.to_design(t)
    assert not any(c["id"].startswith("S") for c in doc["contours"])             # non validées : non construites
    assert {"S1", "S2"} <= {n["forme"] for n in rep["non_construites"]}
    w.undo()                                                  # une seule étape : tout disparaît d'un coup
    assert len(t["formes"]) == n0 and not T.zones(t)
    w.redo()
    assert T.forme(t, "S1")["etat"] == "proposee"


def test_suggestion_validee_construite_avec_sa_provenance():
    t = travail()
    w = T.Work(t)
    for f in t["formes"]:
        if f["role"] == "volume_principal":
            w.validate_shape(f["id"])
    w.apply_suggestions(result(("bande", "relief", G.rectangle_from_box(120, 360, 220, 400), "derivee_des_pixels"),
                               ("vis", "creux", G.ellipse_from_box(640, 100, 690, 150), "estimee")), [0, 0, 799, 499])
    w.validate_shape("S1")
    w.validate_shape("S2")
    doc, _ = T.to_design(t)
    c = {c["id"]: c for c in doc["contours"]}
    assert c["S1"]["role"] == "relief" and c["S1"]["provenance"] == "derivee_des_pixels"
    assert c["S2"]["role"] == "creux" and c["S2"]["provenance"] == "estimee"
    assert not D.blocking(D.validate_design(doc))


def test_relancer_une_zone_ne_remplace_que_ses_suggestions_intactes():
    t = travail()
    w = T.Work(t)
    box = [100, 40, 720, 450]
    items = [(f"p{i}", "relief", G.rectangle_from_box(110 + 120 * i, 360, 200 + 120 * i, 400), "estimee")
             for i in range(4)]
    w.apply_suggestions(result(*items), box)
    w.validate_shape("S1")                                    # validée
    w.set_role("S2", "creux")                                 # rôle choisi
    w.set_geometry("S3", G.rectangle_from_box(350, 355, 440, 405))   # modifiée
    other = w.add(G.rectangle_from_box(600, 300, 700, 350), "creux")   # forme à la main : jamais touchée
    new = [("q", "ouverture", G.ellipse_from_box(600, 60, 660, 120), "derivee_des_pixels")]
    out = w.apply_suggestions(result(*new), box, zone_id="Z1", hint="les ronds sont des trous", seed=1)
    assert out["remplacees"] == ["S4"] and out["ajoutees"] == ["S5"]
    ids = {f["id"] for f in t["formes"]}
    assert {"S1", "S2", "S3", other, "S5"} <= ids and "S4" not in ids
    z = T.zone(t, "Z1")
    assert len(z["essais"]) == 2 and z["essais"][1]["indication"] == "les ronds sont des trous"
    assert z["essais"][1]["graine"] == 1
    w.set_zone_state("Z1", "verifiee")
    assert T.zone(t, "Z1")["etat"] == "verifiee"
    gone = w.delete_zone("Z1")
    assert gone == ["S5"] and not T.zones(t) and {"S1", "S2", "S3"} <= {f["id"] for f in t["formes"]}


def test_retravailler_une_forme_propose_a_cote_sans_la_bloquer():
    t = travail()
    w = T.Work(t)
    trou = next(f for f in t["formes"] if f["geometrie"]["type"] == "ellipse" and
                abs(f["geometrie"]["centre"][0] - 250) < 5)
    better = G.ellipse_from_box(200, 180, 300, 280)
    out = w.apply_suggestions(result(("trou", "ouverture", better, "derivee_des_pixels")),
                              S.zone_around(trou["geometrie"], (W, H)), cible=trou["id"])
    assert out["ajoutees"] == ["S1"] and T.forme(t, trou["id"])["etat"] == "proposee"      # rien n'est retiré
    assert T.zone(t, out["zone"])["cible"] == trou["id"]


def test_travail_anterieur_sans_zones_et_aller_retour_fichier(tmp_path):
    t = travail()
    t.pop("zones_ia")
    t.pop("next_suggestion")
    w = T.Work(t)
    w.apply_suggestions(result(("bande", "relief", G.rectangle_from_box(120, 360, 220, 400), "estimee")),
                        [0, 0, 799, 499], kind="image")
    w.undo()
    assert not T.zones(t)
    w.redo()

    class PS:
        root = tmp_path
    p = T.save(PS, t)
    back = T.load(p)
    assert back["zones_ia"][0]["type"] == "image" and T.forme(back, "S1")["origine"] == "ia"


# ---- service (IA simulée) ------------------------------------------------------------------------------------------------
@pytest.fixture
def fake_vlm(monkeypatch):
    from app.services import analysis_service as A
    calls = []

    def ask(image, prompt, url, pid, cancel, max_length, free, sampling):
        calls.append({"image": Image.open(image).size, "prompt": prompt, "sampling": sampling, "free": free})
        return calls_answer.pop(0) if calls_answer else json.dumps(answer(("x", "corps", "rectangle", [0, 0, 999, 999])))
    calls_answer: list[str] = []
    monkeypatch.setattr(A, "ask_vlm", ask)
    return calls, calls_answer


def test_service_image_entiere_controle_et_reprise(tmp_path, fake_vlm):
    from app.services import part_suggestion_service as P
    calls, answers = fake_vlm
    trou = norm(G.bbox(TRUTH["trou"]))
    loop = json.dumps(answer(*[("o", "ouverture", "rectangle", [1, 2, 3, 4])] * 8))
    answers += [loop, json.dumps(answer(("plaque", "corps", "rectangle_arrondi", norm(G.bbox(TRUTH["plaque"]))),
                                        ("trou", "ouverture", "cercle", trou)))]
    r = P.suggest(FIX / "synthetique.png", "http://x", "projet", threading.Event())
    assert r["mode"] == "image" and len(calls) == 2
    assert calls[0]["sampling"] is None and calls[0]["free"] is False             # glouton, modèle gardé chargé
    assert calls[1]["sampling"]["sampling_mode"] == "on" and "Extra rules" in calls[1]["prompt"]
    assert calls[0]["image"] == (800, 500)                    # côté long déjà entre 768 et 1024 : envoyée telle quelle
    assert [e["erreur"] is None for e in r["requetes"][0]["essais"]] == [False, True]
    p = {p["nom"]: p for p in r["pieces"]}
    assert p["trou"]["provenance"] == "derivee_des_pixels" and miou(p["trou"]["geometrie"], TRUTH["trou"]) > 0.9


def test_service_zone_indication_et_graine(tmp_path, fake_vlm):
    from app.services import part_suggestion_service as P
    calls, _ = fake_vlm
    r = P.suggest(FIX / "synthetique.png", "http://x", "projet", threading.Event(), zone=[150, 130, 350, 330],
                  objet="plaque", hint="le rond est un trou", seed=2)
    assert r["mode"] == "zone" and len(calls) == 1
    assert "ZONE of a plaque" in calls[0]["prompt"] and "le rond est un trou" in calls[0]["prompt"]
    assert calls[0]["sampling"]["sampling_mode.seed"] == 2 and min(calls[0]["image"]) >= 768 - 1
    assert r["requetes"][0]["zone_px"] == [149.5, 129.5, 350.5, 330.5]


def test_service_planche_objet_par_objet(tmp_path, fake_vlm):
    from app.services import part_suggestion_service as P
    calls, _ = fake_vlm
    im = Image.new("RGB", (400, 300), (225, 229, 232))
    d = ImageDraw.Draw(im)
    d.rectangle((20, 20, 150, 120), fill=(120, 60, 160))
    d.ellipse((200, 40, 280, 120), fill=(60, 120, 60))
    d.rectangle((40, 180, 360, 260), fill=(30, 30, 30))
    p = tmp_path / "planche.png"
    im.save(p)
    r = P.suggest(p, "http://x", "projet", threading.Event())
    assert r["mode"] == "objets" and r["objets_separes"] == 3 and len(calls) == 3
    assert all("crop around ONE object" in c["prompt"] for c in calls)


def test_service_arret(fake_vlm):
    from app.core.errors import L3DError
    from app.services import part_suggestion_service as P
    ev = threading.Event()
    ev.set()
    with pytest.raises(L3DError):
        P.suggest(FIX / "synthetique.png", "http://x", "projet", ev)
