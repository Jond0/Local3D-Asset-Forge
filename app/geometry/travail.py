"""Travail CAO modifiable (`local3d.cad_travail` v1) : ce que l'utilisateur prépare dans « Formes CAO… » avant de
construire. Distinct de la description immuable (`cad_design.json`) et du run construit.

Un travail naît de trois façons, toujours explicites :
- `from_analysis` : analyse de la photo choisie (seule voie qui lit et analyse une image) → propositions figées +
  formes à vérifier ;
- `from_design` : description d'un run existant (aucune lecture ni analyse d'image) → formes validées, hiérarchie,
  inclusions, épaisseurs et calibration reprises telles quelles ;
- `from_prototype` : import d'un travail du prototype « Formes simples » (fichier d'origine seulement lu).

`to_design` produit la description à construire : seules les formes VALIDÉES dont le rôle est confirmé et construit
(volume principal → pièce, ouverture traversante → ouverture, creux, relief) y entrent ; une forme exclue y reste
avec `inclus: false` (règle B2 : exclusion propagée, rien n'est supprimé). Détail à ignorer, indéterminé et
proposition non validée sont listés « non construits ». Une description issue d'un run et non modifiée est
reproduite à l'identique (même contenu constructif).

Géométries en pixels de l'image source (app.geometry.primitives). Repère et calibration : ceux de la description
d'origine, sinon la boîte de la silhouette proposée (nouveau travail) ou du volume principal validé (import).

Suggestions de l'IA (« Suggestions IA », zones IA) : formes `S<n>` d'origine « ia », toujours PROPOSÉES au rôle à
confirmer (provenance du rôle « suggestion_ia ») ; géométrie recalée sur les pixels (« dérivée des pixels ») ou boîte
de l'IA (« estimée »). Chaque demande est rattachée à une zone `Z<n>` (`zones_ia` : boîte, type image / zone, état à
vérifier / vérifiée / à retravailler, historique des essais). Relancer une zone ne remplace que ses suggestions
intactes ; tout le reste du travail est conservé. Les « décors » proposés (texte, motifs) ne sont pas ajoutés : ils
sont seulement notés dans l'historique de la zone. Clés absentes des travaux antérieurs : lues comme vides.
"""
from __future__ import annotations

import copy
import json
import uuid
from pathlib import Path
from typing import Any, Callable

from app.geometry import design as D
from app.geometry import primitives as G

SCHEMA = "local3d.cad_travail"
VERSION = 1
FOLDER = Path("metadata") / "cad_travaux"
ROLES = {
    "volume_principal": "volume principal",
    "ouverture_traversante": "ouverture traversante",
    "creux": "creux",
    "relief": "relief",
    "detail_ignore": "détail d'apparence à ignorer",
    "indetermine": "indéterminé",
}
ROLE_TO_DESIGN = {"ouverture_traversante": "ouverture", "creux": "creux", "relief": "relief"}
DESIGN_TO_ROLE = {v: k for k, v in ROLE_TO_DESIGN.items()}
BUILT_ROLES = ("volume_principal", "ouverture_traversante", "creux", "relief")
ETATS = {"proposee": "proposée (à vérifier)", "validee": "validée", "exclue": "exclue"}
ZONE_ETATS = {"a_verifier": "à vérifier", "verifiee": "vérifiée", "a_retravailler": "à retravailler"}
SUGGESTION = "suggestion_ia"          # provenance du rôle d'une suggestion de l'IA (toujours à confirmer)
TYPES = {"ellipse": "ellipse", "rectangle": "rectangle", "contour": "contour libre"}
NATURES = {"originale": "photo originale", "preparee": "préparation enregistrée",
           "autre": "autre source explicitement choisie"}
DEFAULT_THICKNESS = 0.10          # × L : hypothèse à confirmer, jamais une cote
DEFAULT_DEPTH = {"creux": 0.5, "relief": 0.25}      # × épaisseur de la pièce
CHOIX = "choix_utilisateur"
LIMITS = ("Ébauche = profils extrudés à plat depuis une seule vue : ni parties cachées, ni perspective corrigée, ni "
          "mécanisme interne. Épaisseurs, profondeurs et hauteurs ne sont pas mesurées sur la photo.")


def now_iso() -> str:
    return D.now_iso()


def _round(v: float) -> float:
    return round(float(v), 4)


def _blank(source: dict, origine: dict, repere: dict) -> dict:
    return {"schema": SCHEMA, "version": VERSION, "travail_id": uuid.uuid4().hex[:12], "nom": "",
            "cree_le": now_iso(), "modifie_le": now_iso(), "origine": origine, "source": source,
            "detection": None, "propositions_initiales": [], "repere": repere,
            "epaisseur": {"globale": {"valeur": DEFAULT_THICKNESS, "unite": "relative", "provenance": "estimee",
                                      "regle": f"{DEFAULT_THICKNESS:g} × L proposé par défaut, non mesuré sur la "
                                               "photo (hypothèse à confirmer)"}, "par_piece": {}},
            "calibration": None, "formes": [], "base_design": None, "design_id": D.new_design_id(),
            "derniere_construction": None, "constructions": [], "journal": [], "next_manual": 1,
            "zones_ia": [], "next_suggestion": 1}


def repere_from_box(x0: float, y0: float, x1: float, y1: float, what: str) -> dict:
    L = float(max(x1 - x0, y1 - y0, 1e-6))
    return {"origine": f"coin bas-gauche de la boîte {what}", "axes": "x droite, y haut, z vers l'observateur",
            "boite_reference_px": [float(x0), float(y0), float(x1), float(y1)], "longueur_reference_px": L,
            "echelle": 1.0 / L, "unite": "relative", "definition_unite": f"1 = L, plus grand côté de la boîte {what}",
            "transformation": "X = (x_px − x0)·échelle·f ; Y = (y1 − y_px)·échelle·f ; f = 1 sans calibration"}


def _forme(fid: str, g: dict, *, origine: str, role: str, etat: str, confirmed: bool, role_prov: str,
           geom_prov: str, proposition: str | None = None) -> dict:
    return {"id": fid, "origine": origine, "proposition": proposition, "etat": etat, "role": role,
            "role_confirme": confirmed, "role_provenance": role_prov, "geometrie": copy.deepcopy(g),
            "geometrie_provenance": geom_prov, "modifiee": False, "profondeur": None, "note": "",
            "piece": None, "inclus_dans": None, "b2": None}


# ---- création ---------------------------------------------------------------------------------------------------
def from_analysis(image: Path, read: dict, detection: dict) -> dict:
    """Nouveau travail depuis l'analyse de `image` (read : fichier_projet, nature, selection, sha256, dimensions)."""
    props = detection["propositions"]
    if props:
        box = G.bbox(props[0]["geometrie"])
        rep = repere_from_box(*box, "de la silhouette proposée à l'analyse (fixée à la création)")
    else:
        w, h = detection["image_px"]
        rep = repere_from_box(-0.5, -0.5, w - 0.5, h - 0.5, "de l'image")
    t = _blank({**read, "lecture": "lecture seule (jamais modifiée)"},
               {"type": "analyse_photo", "quand": now_iso(), "image": read.get("fichier_projet")}, rep)
    t["detection"] = {k: detection[k] for k in ("algorithme", "version", "parametres", "statistiques",
                                                 "avertissements")}
    t["propositions_initiales"] = copy.deepcopy(props)
    for p in props:
        t["formes"].append(_forme(p["id"], p["geometrie"], origine="automatique", proposition=p["id"],
                                  role=p["interpretation"]["role"], etat="proposee", confirmed=False,
                                  role_prov="proposition_automatique", geom_prov="derivee_des_pixels"))
    return t


def from_design(doc: dict, run_id: str | None, design_rel: str | None) -> dict:
    """Travail depuis une description enregistrée : AUCUNE image n'est lue. Tout est validé (choix antérieurs)."""
    original = copy.deepcopy(doc)                      # empreinte du parent = document tel qu'enregistré
    doc = D.upgrade(doc)
    src = doc.get("source", {})
    t = _blank({"fichier_projet": src.get("fichier_projet"), "fichier": src.get("fichier"),
                "sha256": src.get("sha256"), "dimensions_px": src.get("dimensions_px"),
                "selection": src.get("selection"), "nature": None},
               {"type": "description_run", "run_id": run_id, "description": design_rel,
                "revision": doc.get("revision"), "sha256": D.canonical_sha(original)}, copy.deepcopy(doc["repere"]))
    t["design_id"] = doc["design_id"]
    t["epaisseur"] = copy.deepcopy(doc["epaisseur"])
    t["calibration"] = copy.deepcopy(doc.get("calibration"))
    t["base_design"] = {"doc": original, "run_id": run_id, "description": design_rel}
    contours = {c["id"]: c for c in doc["contours"]}
    for p in doc["pieces"]:
        ext = contours[p["contour_exterieur"]]
        f = _forme(p["id"], D.forme_to_geometry(ext["forme"]), origine="description", role="volume_principal",
                   etat="validee" if p.get("inclus", True) else "exclue", confirmed=True, role_prov="description",
                   geom_prov=ext.get("provenance", "mesuree_px"))
        f["inclus_dans"] = p.get("inclus_dans")
        f["b2"] = {"piece": copy.deepcopy(p), "contour": copy.deepcopy(ext)}
        if not p.get("inclus", True):
            f["etat_avant_exclusion"] = "validee"
        t["formes"].append(f)
        for role, key in D.FEATURE_LIST.items():
            for cid in p.get(key, []):
                c = contours[cid]
                g = _forme(cid, D.forme_to_geometry(c["forme"]), origine="description", role=DESIGN_TO_ROLE[role],
                           etat="validee" if c.get("inclus", True) else "exclue", confirmed=True,
                           role_prov="description", geom_prov=c.get("provenance", "mesuree_px"))
                g["piece"] = p["id"]
                g["b2"] = {"contour": copy.deepcopy(c)}
                if role in D.DEPTH_KEY:
                    g["profondeur"] = copy.deepcopy(c[D.DEPTH_KEY[role]])
                if not c.get("inclus", True):
                    g["etat_avant_exclusion"] = "validee"
                t["formes"].append(g)
    return t


def from_prototype(proto: dict, copied_rel: str, sha_ok: bool) -> tuple[dict, list[str]]:
    """Import d'un travail du prototype (local3d.formes_simples v1). Renvoie (travail, limites de conversion)."""
    if proto.get("schema") != "local3d.formes_simples" or proto.get("version") != 1:
        raise ValueError("fichier non reconnu (attendu local3d.formes_simples v1)")
    notes = []
    src = proto["source"]
    vols = [f for f in proto["formes"] if f["role"] == "volume_principal" and f["etat"] == "validee"]
    if vols:
        box, what = G.bbox(vols[0]["geometrie"]), "du volume principal validé dans le prototype (repère du prototype)"
    else:
        box = (-0.5, -0.5, src["largeur_px"] - 0.5, src["hauteur_px"] - 0.5)
        what = "de l'image (aucun volume principal validé dans le prototype)"
        notes.append("aucun volume principal validé : repère = image entière (unités relatives différentes)")
    t = _blank({"fichier_projet": copied_rel, "fichier": src["nom"], "sha256": src["sha256"],
                "dimensions_px": [src["largeur_px"], src["hauteur_px"]], "nature": "autre",
                "selection": "image du travail importé du prototype, copiée dans le projet", "lecture": "copie"},
               {"type": "import_prototype", "quand": now_iso(), "chemin": proto.get("_chemin"),
                "image_d_origine": src["chemin"]}, repere_from_box(*box, what))
    if not sha_ok:
        notes.append("image d'origine introuvable ou différente : formes importées sans image")
    t["detection"] = proto.get("detection")
    t["propositions_initiales"] = copy.deepcopy(proto.get("propositions_initiales", []))
    th = proto["profondeur"]["epaisseur"]
    t["epaisseur"]["globale"] = {"valeur": th["valeur"], "unite": "relative",
                                 "provenance": CHOIX if th.get("provenance") == CHOIX else "estimee",
                                 "regle": th.get("regle", "")}
    for f in proto["formes"]:
        g = _forme(f["id"], f["geometrie"], origine=f["origine"], proposition=f.get("proposition"), role=f["role"],
                   etat=f["etat"], confirmed=f["role_confirme"], role_prov=f["role_provenance"],
                   geom_prov=f["geometrie_provenance"])
        g["modifiee"], g["note"] = f.get("modifiee", False), f.get("note", "")
        if f.get("etat_avant_exclusion"):
            g["etat_avant_exclusion"] = f["etat_avant_exclusion"]
        if f.get("profondeur"):
            g["profondeur"] = {"valeur": f["profondeur"]["valeur"], "unite": "relative",
                               "provenance": CHOIX if f["profondeur"].get("provenance") == CHOIX else "estimee"}
        t["formes"].append(g)
    t["next_manual"] = proto.get("next_manual", 1)
    t["journal"] = [{"n": 1, "quand": now_iso(), "action": "import_prototype", "forme": None,
                     "detail": {"journal_du_prototype": len(proto.get("journal", [])),
                                "constructions_du_prototype": [c.get("dossier") for c in proto.get("constructions", [])]}}]
    if len(vols) > 1:
        notes.append("plusieurs volumes validés : acceptés ici (plusieurs pièces), refusés par le prototype")
    notes.append("constructions du prototype non importées (elles restent dans leur dossier d'origine)")
    return t, notes


# ---- conversion vers la description -----------------------------------------------------------------------------
def in_design(f: dict) -> bool:
    """La forme entre dans la description : rôle construit et confirmé, validée (ou exclue après validation)."""
    if f["role"] not in BUILT_ROLES or not f.get("role_confirme"):
        return False
    return f["etat"] == "validee" or (f["etat"] == "exclue" and f.get("etat_avant_exclusion") == "validee")


def why_not_built(f: dict) -> str | None:
    if f["etat"] == "exclue":
        return "exclue"
    if f["etat"] != "validee":
        return "proposition non validée"
    if not f.get("role_confirme"):
        return "rôle non confirmé"
    if f["role"] == "detail_ignore":
        return "détail d'apparence ignoré (choix)"
    if f["role"] == "indetermine":
        return "rôle indéterminé : rien n'est construit"
    return None


def _prov(f: dict) -> str:
    if f["origine"] in ("description", "ia") and not f["modifiee"]:
        return f["geometrie_provenance"]       # IA : contour recalé (dérivé des pixels) ou boîte (estimée)
    return CHOIX if f["origine"] == "manuelle" or f["modifiee"] else "derivee_des_pixels"


def _thickness_dict(t: dict, pid: str) -> dict:
    return t["epaisseur"].get("par_piece", {}).get(pid) or t["epaisseur"]["globale"]


def resolved_depth(t: dict, f: dict, host: str | None) -> dict | None:
    """Profondeur (creux) / hauteur (relief) : valeur choisie, sinon règle par défaut × épaisseur (hypothèse)."""
    if f["role"] not in ("creux", "relief"):
        return None
    if f.get("profondeur"):
        return copy.deepcopy(f["profondeur"])
    th = _thickness_dict(t, host) if host else t["epaisseur"]["globale"]
    k = DEFAULT_DEPTH[f["role"]]
    return {"valeur": _round(k * th["valeur"]), "unite": th.get("unite", "relative"), "provenance": "estimee",
            "regle": f"{k:g} × épaisseur de la pièce, non mesurée sur la photo (hypothèse à confirmer)"}


def to_design(t: dict) -> tuple[dict, dict]:
    """(description, rapport) : rapport = {non_construites, constats (travail), rattachements}."""
    formes = [f for f in t["formes"]]
    cand = [f for f in formes if in_design(f)]
    vols = [f for f in cand if f["role"] == "volume_principal"]
    feats = [f for f in cand if f["role"] != "volume_principal"]
    pts = {f["id"]: G.outline(f["geometrie"], 128) for f in cand}
    issues: list[dict] = []
    vol_ids = {v["id"] for v in vols}

    def smallest(cands):
        return min(cands, key=lambda v: G.area(v["geometrie"]))["id"] if cands else None
    host: dict[str, str] = {}
    for f in feats:
        if f.get("piece") in vol_ids:
            host[f["id"]] = f["piece"]
            continue
        h = smallest([v for v in vols if D.inside(pts[f["id"]], pts[v["id"]])])
        if h is None:
            issues.append({"niveau": "bloquant", "code": "hors_volume", "cible": f["id"],
                           "message": f"{ROLES[f['role']]} hors de tout volume principal validé : à déplacer, ou "
                                      "valider le volume qui la contient"})
        else:
            host[f["id"]] = h
    openings = [f for f in feats if f["role"] == "ouverture_traversante" and f["id"] in host]
    inc: dict[str, str | None] = {}
    for v in vols:
        exp = v.get("inclus_dans")
        if exp and any(o["id"] == exp for o in openings):
            inc[v["id"]] = exp
            continue
        o = smallest([o for o in openings if host[o["id"]] != v["id"] and D.inside(pts[v["id"]], pts[o["id"]])])
        inc[v["id"]] = o
        if o is None:
            outer = [u for u in vols if u["id"] != v["id"] and D.inside(pts[v["id"]], pts[u["id"]])]
            if outer:
                issues.append({"niveau": "bloquant", "code": "volume_dans_volume", "cible": v["id"],
                               "message": f"volume principal à l'intérieur de {outer[0]['id']} sans être dans une de "
                                          "ses ouvertures : choisir « relief », ou ajouter l'ouverture qui le contient"})
    owner_of_opening = {o["id"]: host[o["id"]] for o in openings}

    def level(vid: str, seen=()) -> int:
        o = inc.get(vid)
        if o is None or vid in seen or owner_of_opening.get(o) not in inc:
            return 0
        return 1 + level(owner_of_opening[o], seen + (vid,))
    pieces, contours = [], []
    for v in vols:
        pid = v["id"]
        b2 = v.get("b2") or {}
        piece = copy.deepcopy(b2.get("piece")) if b2.get("piece") else {"id": pid}
        piece.update({"id": pid, "inclus": v["etat"] == "validee", "contour_exterieur": f"{pid}.ext",
                      "inclus_dans": inc[pid], "niveau": level(pid)})
        mine = [f for f in feats if host.get(f["id"]) == pid]
        for role, key in D.FEATURE_LIST.items():
            ids_ = [f["id"] for f in mine if ROLE_TO_DESIGN[f["role"]] == role]
            prev = [i for i in piece.get(key, []) if i in ids_]
            lst = prev + [i for i in ids_ if i not in prev]
            if lst or key == "ouvertures":
                piece[key] = lst
            else:
                piece.pop(key, None)
        if not (b2.get("piece") and not v["modifiee"]):
            x0, y0, x1, y1 = t["repere"]["boite_reference_px"]
            L = t["repere"]["longueur_reference_px"]
            cx, cy = G.centre_of(v["geometrie"])
            piece["signature"] = f"{(cx - x0) / L:.3f},{(y1 - cy) / L:.3f},{G.area(v['geometrie']) / (L * L):.5f}"
            piece.pop("mesures_px", None)
        pieces.append(piece)
        if b2.get("contour") and not v["modifiee"]:
            ext = copy.deepcopy(b2["contour"])
        else:
            ext = {k: val for k, val in copy.deepcopy(b2.get("contour") or {}).items() if k not in ("aire_px",)}
            ext.update({"id": f"{pid}.ext", "role": "exterieur", "piece": pid, "parent": None,
                        "provenance": _prov(v), "forme": D.geometry_to_forme(v["geometrie"])})
        ext.setdefault("inclus", True)
        contours.append(ext)
        for f in mine:
            role = ROLE_TO_DESIGN[f["role"]]
            fb2 = (f.get("b2") or {}).get("contour")
            c = copy.deepcopy(fb2) if fb2 else {}
            if not fb2 or f["modifiee"]:
                c.pop("aire_px", None)
                c.update({"provenance": _prov(f), "forme": D.geometry_to_forme(f["geometrie"])})
            c.update({"id": f["id"], "inclus": f["etat"] == "validee", "role": role, "piece": pid,
                      "parent": f"{pid}.ext"})
            for k in D.DEPTH_KEY.values():
                c.pop(k, None)
            d = resolved_depth(t, f, pid)
            if d is not None:
                c[D.DEPTH_KEY[role]] = d
            contours.append(c)
    base = (t.get("base_design") or {}).get("doc")
    if base:
        doc = copy.deepcopy(base)
    else:
        src = t["source"]
        det = t.get("detection") or {}
        doc = {"schema": D.SCHEMA, "design_id": t["design_id"], "revision": 1, "revision_precedente": None,
               "cree_le": now_iso(), "changements": [],
               "source": {k: src.get(k) for k in ("fichier_projet", "fichier", "sha256", "dimensions_px", "mode",
                                                  "selection", "nature")},
               "analyse": {"algorithme": det.get("algorithme", "formes_validees"), "version": det.get("version", 1),
                           "parametres": det.get("parametres", {}), "exclusions": {}, "ambiguites": [],
                           "zones": {}, "note": "description issue des formes validées dans « Formes CAO… »"},
               "construction": D.BUILDER, "moteur_a_la_creation": D.engine_versions()}
    doc.update({"repere": copy.deepcopy(t["repere"]), "calibration": copy.deepcopy(t.get("calibration")),
                "epaisseur": copy.deepcopy(t["epaisseur"]), "pieces": pieces, "contours": contours})
    doc["version"] = max(D.VERSION, int(doc.get("version", 1)), D.required_version(doc))
    roots = [p for p in pieces if p["inclus_dans"] is None]
    groups = []
    for r in roots:
        members, todo = [r["id"]], [r["id"]]
        while todo:
            cur = todo.pop()
            kids = [p["id"] for p in pieces if p["inclus_dans"] and owner_of_opening.get(p["inclus_dans"]) == cur]
            members += kids
            todo += kids
        if len(members) > 1:
            groups.append({"id": f"G{len(groups) + 1}", "racine": r["id"], "pieces": members,
                           "raison": "pièces imbriquées : îlots situés dans des ouvertures"})
    if not base or (base.get("assemblage", {}).get("groupes") != groups):
        doc["assemblage"] = {"groupes": groups}
    non_built = [{"forme": f["id"], "role": ROLES.get(f["role"], f["role"]), "raison": why_not_built(f)
                  or ("hors de tout volume" if f["id"] not in host and f in feats else "")}
                 for f in formes if not (in_design(f) and f["etat"] == "validee" and (f in vols or f["id"] in host))]
    for n in non_built:
        issues.append({"niveau": "information", "code": "non_construit", "cible": n["forme"],
                       "message": f"non construite : {n['raison']}"})
    if doc["version"] < 3 and t["epaisseur"]["globale"].get("provenance") == "estimee" and not base:
        issues.append({"niveau": "avertissement", "code": "hypothese", "cible": "epaisseur.globale",
                       "message": f"épaisseur {t['epaisseur']['globale']['valeur']:g} : hypothèse à confirmer, "
                                  "non mesurée sur la photo"})
    return doc, {"non_construites": non_built, "constats": issues, "rattachements": host, "ilots": inc}


def all_issues(t: dict) -> tuple[dict, list[dict], dict]:
    """(description, constats du travail + de la description, rapport)."""
    doc, rep = to_design(t)
    return doc, rep["constats"] + D.validate_design(doc), rep


def changes(old: dict, new: dict) -> list[dict]:
    """Différences constructives entre deux descriptions (champ, ancienne, nouvelle valeur)."""
    a, b = D.upgrade(old), D.upgrade(new)
    out = []
    ia = {i["id"]: i for i in a["pieces"] + a["contours"]}
    ib = {i["id"]: i for i in b["pieces"] + b["contours"]}
    for k in ia.keys() | ib.keys():
        x, y = ia.get(k), ib.get(k)
        if x is None:
            out.append({"champ": f"ajout.{k}", "ancienne": None, "nouvelle": y.get("role", "piece")})
        elif y is None:
            out.append({"champ": f"retrait.{k}", "ancienne": x.get("role", "piece"), "nouvelle": None})
        else:
            if x.get("inclus", True) != y.get("inclus", True) and not k.endswith(".ext"):
                out.append({"champ": f"inclusion.{k}", "ancienne": x.get("inclus", True), "nouvelle": y.get("inclus", True)})
            for fld in ("forme", "role") + tuple(D.DEPTH_KEY.values()):
                if x.get(fld) != y.get(fld):
                    out.append({"champ": f"{fld}.{k}", "ancienne": x.get(fld), "nouvelle": y.get(fld)})
    if a["epaisseur"]["globale"] != b["epaisseur"]["globale"]:
        out.append({"champ": "epaisseur.globale", "ancienne": a["epaisseur"]["globale"],
                    "nouvelle": b["epaisseur"]["globale"]})
    pa, pb = a["epaisseur"].get("par_piece", {}), b["epaisseur"].get("par_piece", {})
    for pid in pa.keys() | pb.keys():
        if pa.get(pid) != pb.get(pid):
            out.append({"champ": f"epaisseur.par_piece.{pid}", "ancienne": pa.get(pid), "nouvelle": pb.get(pid)})
    if a.get("calibration") != b.get("calibration"):
        out.append({"champ": "calibration", "ancienne": a.get("calibration"), "nouvelle": b.get("calibration")})
    return sorted(out, key=lambda c: c["champ"])


def previous_design(t: dict, ps=None) -> tuple[dict | None, dict | None]:
    """(description parente, lien) : dernière construction de ce travail, sinon description d'origine."""
    last = t.get("derniere_construction")
    if last and ps is not None and last.get("description"):
        p = ps.abs(last["description"])
        if p is not None and p.exists():
            doc = D.load_design(p)
            return doc, {"revision": doc.get("revision", 1), "sha256": D.canonical_sha(doc),
                         "run_id": last.get("run_id"), "description": last["description"]}
    base = t.get("base_design")
    if base:
        doc = base["doc"]
        return doc, {"revision": doc.get("revision", 1), "sha256": D.canonical_sha(doc), "run_id": base.get("run_id")}
    return None, None


def make_revision(t: dict, ps=None, travail_rel: str | None = None) -> dict:
    """Description immuable à construire : révision N+1 liée à la précédente (ou révision 1 d'un nouveau design)."""
    doc, _ = to_design(t)
    parent, link = previous_design(t, ps)
    if parent is not None:
        doc["design_id"] = parent["design_id"]
        doc["revision"] = int(parent.get("revision", 1)) + 1
        doc["revision_precedente"] = link
        doc["changements"] = changes(parent, doc)
    else:
        doc["design_id"], doc["revision"], doc["revision_precedente"] = t["design_id"], 1, None
        doc["changements"] = []
    doc["cree_le"] = now_iso()
    doc["travail"] = {"travail_id": t["travail_id"], "fichier": travail_rel, "origine": t["origine"]["type"]}
    return doc


# ---- persistance --------------------------------------------------------------------------------------------------
def path_for(ps, t: dict) -> Path:
    return ps.root / FOLDER / f"{t['travail_id']}.json"


def save(ps, t: dict) -> Path:
    from app.core.paths import atomic_write_json
    t["modifie_le"] = now_iso()
    p = path_for(ps, t)
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(p, t)
    return p


def load(path: Path) -> dict:
    t = json.loads(Path(path).read_text(encoding="utf-8"))
    if t.get("schema") != SCHEMA or t.get("version") != VERSION:
        raise ValueError(f"travail non reconnu : {t.get('schema')} v{t.get('version')}")
    return t


def list_saved(ps) -> list[tuple[Path, dict]]:
    out = []
    folder = ps.root / FOLDER
    for p in sorted(folder.glob("*.json")) if folder.exists() else []:
        try:
            out.append((p, load(p)))
        except Exception:
            continue
    return sorted(out, key=lambda x: x[1].get("modifie_le", ""), reverse=True)


def describe(t: dict) -> str:
    o = t["origine"]
    what = {"analyse_photo": f"analyse de {t['source'].get('fichier')}",
            "description_run": f"description de {o.get('run_id')} · révision {o.get('revision')} ({o.get('run_id')})",
            "import_prototype": f"import du prototype ({t['source'].get('fichier')})"}.get(o["type"], o["type"])
    n = sum(1 for f in t["formes"] if f["etat"] == "validee")
    return f"{t.get('nom') or t['travail_id']} — {what} — {n} validée(s) / {len(t['formes'])} — modifié le " \
           f"{t.get('modifie_le', '')[:16].replace('T', ' ')}"


# ---- édition : annuler / rétablir, journal ------------------------------------------------------------------------
def forme(t: dict, fid: str) -> dict:
    for f in t["formes"]:
        if f["id"] == fid:
            return f
    raise KeyError(fid)


STATE_KEYS = ("formes", "epaisseur", "calibration", "next_manual", "nom", "zones_ia", "next_suggestion")


def zones(t: dict) -> list[dict]:
    return t.get("zones_ia") or []


def zone(t: dict, zid: str) -> dict:
    for z in zones(t):
        if z["id"] == zid:
            return z
    raise KeyError(zid)


def untouched_suggestion(f: dict) -> bool:
    """Suggestion de l'IA que l'utilisateur n'a ni validée, ni exclue, ni modifiée, ni dont il a choisi le rôle : seule
    une telle forme peut être remplacée quand on relance l'IA sur sa zone."""
    return (f["origine"] == "ia" and f["etat"] == "proposee" and not f.get("modifiee")
            and not f.get("role_confirme"))


def zone_formes(t: dict, zid: str) -> list[dict]:
    return [f for f in t["formes"] if (f.get("suggestion") or {}).get("zone") == zid]


class Work:
    """Travail en cours d'édition : chaque modification passe par `mutate` (ou begin / end pour un glisser) ;
    instantané pour annuler / rétablir ; entrée de journal (jamais effacée, même après annulation)."""

    def __init__(self, t: dict) -> None:
        self.t = t
        self._undo: list[dict] = []
        self._redo: list[dict] = []
        self.saved_state = self._state()

    def _state(self) -> dict:
        return copy.deepcopy({k: self.t.get(k) for k in STATE_KEYS})

    def _restore(self, s: dict) -> None:
        for k, v in copy.deepcopy(s).items():
            self.t[k] = v

    def dirty(self) -> bool:
        return self._state() != self.saved_state

    def mark_saved(self) -> None:
        self.saved_state = self._state()

    def _log(self, action: str, fid: str | None, detail: Any = None) -> None:
        self.t["journal"].append({"n": len(self.t["journal"]) + 1, "quand": now_iso(), "action": action,
                                  "forme": fid, "detail": detail})

    def begin(self) -> dict:
        return self._state()

    def end(self, before: dict, action: str, fid: str | None, detail: Any = None) -> bool:
        if self._state() == before:
            return False
        self._undo.append(before)
        self._redo.clear()
        self._log(action, fid, detail)
        return True

    def mutate(self, action: str, fid: str | None, fn: Callable[[dict], Any], detail: Any = None) -> bool:
        before = self.begin()
        fn(self.t)
        return self.end(before, action, fid, detail)

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> bool:
        if not self._undo:
            return False
        self._redo.append(self._state())
        self._restore(self._undo.pop())
        self._log("annuler", None)
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._undo.append(self._state())
        self._restore(self._redo.pop())
        self._log("retablir", None)
        return True

    # -- opérations nommées --
    def set_geometry(self, fid: str, g: dict, action: str = "geometrie") -> bool:
        def fn(t):
            f = forme(t, fid)
            f["geometrie"], f["modifiee"], f["geometrie_provenance"] = copy.deepcopy(g), True, CHOIX
        return self.mutate(action, fid, fn, {"geometrie": g})

    def set_role(self, fid: str, role: str) -> bool:
        if role not in ROLES:
            raise ValueError(role)

        def fn(t):
            f = forme(t, fid)
            if f["role"] != role and f["role"] in ("creux", "relief") and role not in ("creux", "relief"):
                f["profondeur"] = None
            f["role"], f["role_confirme"], f["role_provenance"] = role, True, CHOIX
        return self.mutate("role", fid, fn, {"role": role})

    def validate_shape(self, fid: str) -> bool:
        def fn(t):
            f = forme(t, fid)
            f.pop("etat_avant_exclusion", None)
            f["etat"], f["role_confirme"] = "validee", True
        return self.mutate("valider", fid, fn)

    def set_included(self, fid: str, on: bool) -> bool:
        def fn(t):
            f = forme(t, fid)
            if not on and f["etat"] != "exclue":
                f["etat_avant_exclusion"], f["etat"] = f["etat"], "exclue"
            elif on and f["etat"] == "exclue":
                f["etat"] = f.pop("etat_avant_exclusion", "proposee")
        return self.mutate("exclure" if not on else "reinclure", fid, fn)

    def delete(self, fid: str) -> bool:
        if forme(self.t, fid)["origine"] == "description":
            raise ValueError("élément de la description d'origine : l'exclure plutôt que le supprimer")

        def fn(t):
            t["formes"] = [f for f in t["formes"] if f["id"] != fid]
        return self.mutate("supprimer", fid, fn)

    def add(self, g: dict, role: str = "indetermine", derived_from: str | None = None,
            role_confirmed: bool | None = None) -> str:
        n = self.t.get("next_manual", 1)
        used = {f["id"] for f in self.t["formes"]}
        while f"M{n}" in used:
            n += 1
        fid = f"M{n}"

        def fn(t):
            t["next_manual"] = n + 1
            f = _forme(fid, g, origine="manuelle", role=role, etat="validee",
                       confirmed=(role != "indetermine") if role_confirmed is None else bool(role_confirmed),
                       role_prov=CHOIX, geom_prov=CHOIX)
            f["note"] = f"symétrique de {derived_from} (à vérifier)" if derived_from else ""
            t["formes"].append(f)
        self.mutate("ajouter", fid, fn, {"geometrie": g, "role": role, "derivee_de": derived_from})
        return fid

    def set_depth(self, fid: str, value: float | None, unit: str = "relative") -> bool:
        def fn(t):
            forme(t, fid)["profondeur"] = None if value is None else \
                {"valeur": float(value), "unite": unit, "provenance": CHOIX}
        return self.mutate("profondeur", fid, fn, {"valeur": value, "unite": unit})

    def set_epaisseur(self, ep: dict, action: str = "epaisseur") -> bool:
        def fn(t):
            t["epaisseur"] = copy.deepcopy(ep)
        return self.mutate(action, None, fn, ep)

    def set_calibration(self, cal: dict | None, ep: dict | None = None, depths: dict | None = None) -> bool:
        def fn(t):
            t["calibration"] = copy.deepcopy(cal)
            if ep is not None:
                t["epaisseur"] = copy.deepcopy(ep)
            for fid, d in (depths or {}).items():
                forme(t, fid)["profondeur"] = copy.deepcopy(d)
        return self.mutate("calibration", None, fn, cal)

    def rename(self, name: str) -> bool:
        def fn(t):
            t["nom"] = name
        return self.mutate("nom", None, fn, name)

    # -- suggestions de l'IA et zones (une seule étape d'annulation par demande) --
    def apply_suggestions(self, result: dict, box, *, zone_id: str | None = None, kind: str = "zone",
                          cible: str | None = None, hint: str | None = None, seed: int = 0) -> dict:
        """Ajoute les pièces suggérées (`result` de part_suggestion_service.suggest) comme formes PROPOSÉES, au rôle à
        confirmer. zone_id : relance sur une zone existante — ses suggestions intactes (ni validées, ni exclues, ni
        modifiées, ni rôle choisi) sont remplacées ; tout le reste du travail est conservé tel quel.
        Une suggestion qui recouvre une forme existante n'est pas ajoutée (comptée « déjà présente »).
        Renvoie {zone, ajoutees, deja_presentes, remplacees, approximatives}."""
        from app.geometry import suggestions as S
        out: dict = {}

        def fn(t):
            if t.get("zones_ia") is None:                  # travail antérieur : clé absente (ou None après annuler)
                t["zones_ia"] = []
            zs = t["zones_ia"]
            if zone_id is None:
                n = len(zs) + 1
                used = {z["id"] for z in zs}
                while f"Z{n}" in used:
                    n += 1
                z = {"id": f"Z{n}", "type": kind, "boite_px": [round(float(v), 2) for v in box], "etat": "a_verifier",
                     "cible": cible, "cree_le": now_iso(), "essais": []}
                zs.append(z)
            else:
                z = next(z for z in zs if z["id"] == zone_id)
                z["boite_px"] = [round(float(v), 2) for v in box]
                z["etat"] = "a_verifier"
            replaced = [f["id"] for f in zone_formes(t, z["id"]) if untouched_suggestion(f)]
            t["formes"] = [f for f in t["formes"] if f["id"] not in replaced]
            items = [p for p in result.get("pieces", []) if p.get("geometrie")]
            # décor (texte, logos, motifs) : jamais construit, n'encombre pas le travail ; noté dans l'historique
            decors = [p for p in items if p.get("role_ia") == "decor"]
            items = [p for p in items if p.get("role_ia") != "decor"]
            # « Retravailler » une forme : elle ne bloque pas une meilleure proposition à sa place (l'utilisateur choisit)
            keep, dup = S.dedupe(items, [f for f in t["formes"] if f["id"] != cible])
            added = []
            n = t.get("next_suggestion") or 1
            used = {f["id"] for f in t["formes"]}
            for p in keep:
                while f"S{n}" in used:
                    n += 1
                fid = f"S{n}"
                used.add(fid)
                role = S.ROLE_FROM_IA.get(p.get("role_ia")) or "indetermine"
                f = _forme(fid, p["geometrie"], origine="ia", role=role, etat="proposee", confirmed=False,
                           role_prov=SUGGESTION, geom_prov=p.get("provenance", "estimee"))
                f["suggestion"] = {"zone": z["id"], "nom": p.get("nom", ""), "role_ia": p.get("role_ia"),
                                   "forme_ia": p.get("forme_ia"), "confiance": p.get("confiance"),
                                   "boite_px": p.get("boite_px"), "ajustement": p.get("ajustement"),
                                   "modele": result.get("modele"), "quand": now_iso()}
                f["note"] = f"IA : « {p.get('nom', '')} »" if p.get("nom") else "suggestion de l'IA"
                t["formes"].append(f)
                added.append(fid)
            t["next_suggestion"] = n + 1 if added else n
            z["essais"].append({"quand": now_iso(), "modele": result.get("modele"), "mode": result.get("mode"),
                                "duree_s": result.get("duree_s"), "objet": result.get("objet"),
                                "cao_possible": result.get("cao_possible"), "indication": hint or None,
                                "graine": seed, "ajoutees": added, "remplacees": replaced,
                                "deja_presentes": [{"nom": d.get("nom"), "forme": d["deja"]} for d in dup],
                                "decors_non_ajoutes": [{"nom": p.get("nom"), "boite_px": p.get("boite_px")}
                                                       for p in decors],
                                "requetes": [{"type": q.get("type"), "pieces": q.get("pieces"),
                                              "essais": q.get("essais")} for q in result.get("requetes", [])]})
            out.update(zone=z["id"], ajoutees=added, deja_presentes=len(dup), remplacees=replaced,
                       approximatives=sum(1 for p in keep if p.get("provenance") == "estimee"),
                       decors=len(decors))
        self.mutate("suggestions_ia", zone_id, fn, {"boite_px": list(box), "type": kind, "cible": cible,
                                                     "indication": hint, "graine": seed})
        return out

    def set_zone_state(self, zid: str, etat: str) -> bool:
        if etat not in ZONE_ETATS:
            raise ValueError(etat)

        def fn(t):
            zone(t, zid)["etat"] = etat
        return self.mutate("zone_etat", zid, fn, {"etat": etat})

    def delete_zone(self, zid: str) -> list[str]:
        """Retire la zone et ses suggestions intactes ; les formes validées, exclues ou modifiées restent."""
        gone = [f["id"] for f in zone_formes(self.t, zid) if untouched_suggestion(f)]

        def fn(t):
            t["zones_ia"] = [z for z in zones(t) if z["id"] != zid]
            t["formes"] = [f for f in t["formes"] if f["id"] not in gone]
        self.mutate("zone_supprimee", zid, fn, {"suggestions_retirees": gone})
        return gone


def proto_image_ok(proto: dict) -> tuple[Path | None, bool]:
    """Image d'un travail du prototype : (chemin, empreinte conforme)."""
    import hashlib
    p = Path(proto["source"]["chemin"])
    if not p.exists():
        return None, False
    return p, hashlib.sha256(p.read_bytes()).hexdigest() == proto["source"]["sha256"]

