"""Description de construction CAO persistée : `cad_design.json` (schéma « local3d.cad_design », version 2).

Version 2 (B2) = version 1 + choix d'inclusion par pièce et par ouverture (`inclus`, vrai par défaut) + calibration
détaillée (distance en pixels, facteur). Les documents v1 restent lus (tout y est inclus). Inclusion EFFECTIVE :
ouverture = son choix ET pièce propriétaire effective ; pièce = son choix ET ouverture contenante effective (s'il y
en a une). Rien n'est supprimé du document ; le constructeur ne reçoit que les éléments effectifs.

Chaîne : analyse de l'image (app.geometry.sheet_analysis) → description → validation (ici) → construction CadQuery
(app.geometry.cad.build_assembly, inchangé dans son principe) → STEP / GLB → Blender existant.
Le rejeu part de la description ENREGISTRÉE : aucune lecture ni analyse d'image (voir `replay`).

Le document se suffit à lui-même : toutes les coordonnées nécessaires au rejeu y sont (contours en pixels de l'image
lue, transformation pixels → construction, épaisseurs, calibration). Aucun fichier temporaire n'est référencé.

Repère de construction : x à droite, y en haut, z vers l'observateur ; origine au coin bas-gauche de la boîte de
référence (boîte englobante de la planche, en pixels de l'image lue) ; X = (x_px − x0)·s·f, Y = (y1 − y_px)·s·f,
s = 1 / longueur de référence (px), f = facteur de calibration (1 sans calibration : unité « relative », 1 = plus
grand côté de la boîte de référence).

Provenances : mesuree_px (coordonnées dans l'image lue), derivee_des_pixels (proportions, ajustements), estimee
(règle par défaut), choix_utilisateur, fournie (cote de référence saisie), calculee_par_calibration (dimension
physique obtenue avec une calibration fournie). Sans calibration, aucune valeur n'est une cote physique.

Un document enregistré est immuable : `revise` produit une révision N+1 liée à la précédente (empreinte),
`save_design` refuse d'écraser un fichier.

Version 3 (2026-10-18, « Formes CAO… » intégrant le prototype formes simples) = version 2 + ADDITIONS seulement :
formes « ellipse » {centre_px, rx_px, ry_px, angle_deg} et « rectangle » {centre_px, largeur_px, hauteur_px,
angle_deg, rayon_coin_px} (primitives exactes, angle dans le repère de l'image) ; contours de rôle « creux » (poche
depuis la face avant, `profondeur`) et « relief » (ajout sur la face avant, `hauteur`), listés dans les champs
`creux` / `reliefs` de leur pièce, avec valeur, unité (relative, ou mm si calibré) et provenance. Un document n'est
écrit en v3 que s'il utilise une de ces additions (`required_version`) ; v1 / v2 sont relus et produits à l'identique.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np

SCHEMA = "local3d.cad_design"
VERSION = 2                       # version écrite par défaut (planche, B2) ; 3 seulement si nécessaire
SUPPORTED_VERSIONS = (1, 2, 3)
FEATURE_LIST = {"ouverture": "ouvertures", "creux": "creux", "relief": "reliefs"}
DEPTH_KEY = {"creux": "profondeur", "relief": "hauteur"}
CALIBRATION_SCOPE = ("échelle dans le plan de référence de l'image ; ne corrige pas la perspective et ne mesure pas "
                     "les profondeurs cachées")
BUILDER = {"nom": "extrusion_profils", "version": 2}
PROVENANCES = {"mesuree_px", "derivee_des_pixels", "estimee", "choix_utilisateur", "fournie",
               "calculee_par_calibration"}
UNITS_MM = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4}
CIRCLE_SAMPLES = 48
MESH_TOLERANCE = 0.0015   # tessellation, en unités relatives (× facteur de calibration : même finesse en mm)


def engine_versions() -> dict[str, str]:
    """Versions de CadQuery et d'OpenCascade (OCP) réellement chargées (aussi dans l'exécutable)."""
    out = {}
    try:
        import cadquery
        out["cadquery"] = str(cadquery.__version__)
    except Exception:
        out["cadquery"] = "non déterminé"
    try:
        import OCP
        out["ocp"] = str(getattr(OCP, "__version__", "non déterminé"))
    except Exception:
        out["ocp"] = "non déterminé"
    return out


def canonical_sha(doc: dict) -> str:
    return hashlib.sha256(json.dumps(doc, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def new_design_id() -> str:
    return uuid.uuid4().hex


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---- persistance -----------------------------------------------------------------------------------------------
def save_design(doc: dict, path: Path) -> Path:
    """Écrit le document ; refuse d'écraser (immuabilité). Renvoie le chemin."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "x", encoding="utf-8") as f:
        json.dump(doc, f, indent=1, ensure_ascii=False)
        f.write("\n")
    return path


def load_design(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def upgrade(doc: dict) -> dict:
    """Copie au format v2 : choix d'inclusion explicites (vrai si absents). Le contenu géométrique ne change pas."""
    new = copy.deepcopy(doc)
    new["version"] = max(VERSION, int(doc.get("version", 1)))
    for item in new.get("pieces", []) + new.get("contours", []):
        item.setdefault("inclus", True)
    return new


def apply_changes(doc: dict, changes: dict[str, Any], provenance: str = "choix_utilisateur") -> tuple[dict, list]:
    """Applique des changements à une COPIE (le document reçu n'est jamais modifié) ; renvoie (copie, journal).

    Clés : « inclusion.<id> » (bool, pièce ou ouverture) ; « epaisseur.globale » (valeur relative, ou {valeur,
    unite}) ; « epaisseur.par_piece.<id> » ({valeur, unite}, ou None pour revenir à l'épaisseur globale) ;
    « calibration » (dict de make_calibration, ou None). Aucune conversion d'unité n'est faite ici."""
    new = upgrade(doc)
    items = {i["id"]: i for i in new["pieces"] + new["contours"]}
    log = []
    for key, value in changes.items():
        if key.startswith("inclusion."):
            iid = key.split(".", 1)[1]
            item = items.get(iid)
            if item is None or (item.get("role") == "exterieur"):
                raise KeyError(f"inclusion : élément inconnu ou contour extérieur (inclure la pièce) : {iid}")
            old = item.get("inclus", True)
            item["inclus"] = bool(value)
            log.append({"champ": key, "ancienne": old, "nouvelle": bool(value)})
        elif key == "epaisseur.globale":
            old = doc["epaisseur"]["globale"]
            val = value if isinstance(value, dict) else {"valeur": value, "unite": old.get("unite", "relative")}
            new["epaisseur"]["globale"] = {"valeur": val["valeur"], "unite": val.get("unite", "relative"),
                                           "provenance": provenance,
                                           "regle": "valeur choisie" if provenance == "choix_utilisateur"
                                           else val.get("regle", old.get("regle", ""))}
            log.append({"champ": key, "ancienne": old, "nouvelle": new["epaisseur"]["globale"]})
        elif key.startswith("epaisseur.par_piece."):
            pid = key.split(".", 2)[2]
            old = doc["epaisseur"].get("par_piece", {}).get(pid)
            new["epaisseur"].setdefault("par_piece", {})
            if value is None:
                new["epaisseur"]["par_piece"].pop(pid, None)
            else:
                new["epaisseur"]["par_piece"][pid] = {"valeur": value["valeur"],
                                                      "unite": value.get("unite", "relative"),
                                                      "provenance": provenance}
            log.append({"champ": key, "ancienne": old, "nouvelle": new["epaisseur"]["par_piece"].get(pid)})
        elif key == "calibration":
            log.append({"champ": key, "ancienne": doc.get("calibration"), "nouvelle": value})
            new["calibration"] = copy.deepcopy(value)
        else:
            raise KeyError(f"changement non pris en charge : {key}")
    return new, log


def revise(doc: dict, changes: dict[str, Any], provenance: str = "choix_utilisateur",
           parent_run: str | None = None) -> dict:
    """Nouvelle révision (N+1) : même design_id, mêmes identifiants, changements listés, lien au parent (empreinte du
    document parent et run). Le parent n'est pas modifié."""
    new, log = apply_changes(doc, changes, provenance)
    new["revision"] = int(doc.get("revision", 1)) + 1
    new["revision_precedente"] = {"revision": doc.get("revision", 1), "sha256": canonical_sha(doc),
                                  "run_id": parent_run}
    new["cree_le"] = now_iso()
    new["changements"] = log
    return new


def content_equal(a: dict, b: dict) -> bool:
    """Même contenu constructif (pièces, contours, inclusions, épaisseurs, calibration), métadonnées ignorées."""
    ua, ub = upgrade(a), upgrade(b)
    return all(ua.get(k) == ub.get(k) for k in ("pieces", "contours", "epaisseur", "calibration"))


def make_calibration(doc: dict, p1, p2, valeur, unite: str, description: str = "") -> dict:
    """Calibration par deux points (pixels de l'image source) et une cote fournie. ValueError si invalide."""
    try:
        pts = [[float(p1[0]), float(p1[1])], [float(p2[0]), float(p2[1])]]
        valeur = float(valeur)
    except (TypeError, ValueError, IndexError):
        raise ValueError("points ou cote illisibles") from None
    if not all(math.isfinite(v) for v in (*pts[0], *pts[1], valeur)):
        raise ValueError("valeur non finie")
    if unite not in UNITS_MM:
        raise ValueError(f"unité inconnue : {unite} (mm, cm, m, in)")
    if valeur <= 0:
        raise ValueError("la cote doit être strictement positive")
    d_px = math.hypot(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
    if d_px <= 1e-9:
        raise ValueError("les deux points sont confondus")
    factor = valeur * UNITS_MM[unite] / (d_px * doc["repere"]["echelle"])
    return {"valeur": valeur, "unite": unite, "provenance": "fournie",
            "applique_a": {"type": "segment_px", "points_px": pts, "distance_px": round(d_px, 6),
                           "description": description},
            "facteur_mm_par_unite": factor, "portee": CALIBRATION_SCOPE}


def effective_inclusion(doc: dict) -> dict[str, bool]:
    """Inclusion effective de chaque pièce et contour (règle du module) ; un contour extérieur suit sa pièce."""
    pieces = {p["id"]: p for p in doc["pieces"]}
    contours = {c["id"]: c for c in doc["contours"]}
    memo: dict[str, bool] = {}

    def piece(pid: str, depth: int = 0) -> bool:
        if pid in memo:
            return memo[pid]
        memo[pid] = False                       # garde contre un cycle (refusé par la validation)
        p = pieces[pid]
        inc = p.get("inclus_dans")
        ok = bool(p.get("inclus", True)) and (inc is None or (inc in contours and opening(inc, depth + 1)))
        memo[pid] = ok
        return ok

    def opening(cid: str, depth: int) -> bool:
        c = contours[cid]
        return bool(c.get("inclus", True)) and c.get("piece") in pieces and piece(c["piece"], depth)
    out = {pid: piece(pid) for pid in pieces}
    for cid, c in contours.items():
        out[cid] = out.get(c.get("piece"), False) if c.get("role") == "exterieur" else \
            (c.get("piece") in pieces and opening(cid, 0))
    return out


def exclusion_cause(doc: dict, iid: str) -> str | None:
    """Pourquoi un élément est exclu : « choix » (le sien) ou l'identifiant de l'ancêtre exclu ; None s'il est inclus."""
    eff = effective_inclusion(doc)
    if eff.get(iid, True):
        return None
    items = {i["id"]: i for i in doc["pieces"] + doc["contours"]}
    item = items[iid]
    if not item.get("inclus", True) and item.get("role") != "exterieur":
        return "choix"
    parent = item.get("piece") if "role" in item else item.get("inclus_dans")
    while parent is not None:
        it = items[parent]
        if not it.get("inclus", True):
            return parent
        parent = it.get("piece") if "role" in it else it.get("inclus_dans")
    return "choix"


# ---- géométrie 2D (numpy, sans dépendance) ---------------------------------------------------------------------
def forme_to_geometry(f: dict) -> dict:
    """Forme de la description → géométrie de l'éditeur (app.geometry.primitives), en pixels."""
    t = f["type"]
    if t == "cercle":
        return {"type": "ellipse", "centre": list(f["centre_px"]), "rx": f["rayon_px"], "ry": f["rayon_px"],
                "angle": 0.0}
    if t == "ellipse":
        return {"type": "ellipse", "centre": list(f["centre_px"]), "rx": f["rx_px"], "ry": f["ry_px"],
                "angle": f.get("angle_deg", 0.0)}
    if t == "rectangle":
        return {"type": "rectangle", "centre": list(f["centre_px"]), "largeur": f["largeur_px"],
                "hauteur": f["hauteur_px"], "angle": f.get("angle_deg", 0.0), "rayon_coin": f.get("rayon_coin_px", 0.0)}
    return {"type": "contour", "points": [list(p) for p in f["points_px"]]}


def geometry_to_forme(g: dict) -> dict:
    """Géométrie de l'éditeur → forme de la description (cercle si rx = ry ; polygone pour un contour libre)."""
    if g["type"] == "ellipse":
        if g["rx"] == g["ry"]:
            return {"type": "cercle", "centre_px": list(g["centre"]), "rayon_px": g["rx"]}
        return {"type": "ellipse", "centre_px": list(g["centre"]), "rx_px": g["rx"], "ry_px": g["ry"],
                "angle_deg": g.get("angle", 0.0)}
    if g["type"] == "rectangle":
        return {"type": "rectangle", "centre_px": list(g["centre"]), "largeur_px": g["largeur"],
                "hauteur_px": g["hauteur"], "angle_deg": g.get("angle", 0.0),
                "rayon_coin_px": g.get("rayon_coin", 0.0)}
    return {"type": "polygone", "points_px": [list(p) for p in g["points"]]}


def contour_points(c: dict) -> np.ndarray:
    """Sommets (x, y) en pixels de l'image lue ; cercle, ellipse et coins arrondis sont échantillonnés pour les
    contrôles (la construction, elle, garde les primitives exactes)."""
    f = c["forme"]
    if f["type"] == "cercle":
        (cx, cy), r = f["centre_px"], f["rayon_px"]
        t = np.linspace(0, 2 * np.pi, CIRCLE_SAMPLES, endpoint=False)
        return np.c_[cx + r * np.cos(t), cy + r * np.sin(t)]
    if f["type"] in ("ellipse", "rectangle"):
        from app.geometry.primitives import outline
        return outline(forme_to_geometry(f), 2 * CIRCLE_SAMPLES)
    return np.asarray(f["points_px"], dtype=float)


def required_version(doc: dict) -> int:
    """3 si le document utilise une addition v3 (ellipse, rectangle, creux, relief), sinon 2."""
    for c in doc.get("contours", []):
        if c.get("role") in ("creux", "relief") or (c.get("forme") or {}).get("type") in ("ellipse", "rectangle"):
            return 3
    return 2


def polygon_area(p: np.ndarray) -> float:
    x, y = p[:, 0], p[:, 1]
    return float(0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))


def points_in_polygon(pts: np.ndarray, poly: np.ndarray) -> np.ndarray:
    """Test pair-impair (rayon horizontal), vectorisé."""
    x, y = pts[:, 0][:, None], pts[:, 1][:, None]
    x1, y1 = poly[:, 0][None, :], poly[:, 1][None, :]
    x2, y2 = np.roll(poly[:, 0], -1)[None, :], np.roll(poly[:, 1], -1)[None, :]
    cond = (y1 > y) != (y2 > y)
    with np.errstate(divide="ignore", invalid="ignore"):
        xin = (x2 - x1) * (y - y1) / (y2 - y1) + x1
    return (cond & (x < xin)).sum(axis=1) % 2 == 1


def _segments(p: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    return p, np.roll(p, -1, axis=0)


def _cross(ax, ay, bx, by):
    return ax * by - ay * bx


def segments_intersect(a: np.ndarray, b: np.ndarray, same: bool = False, chunk: int = 256) -> bool:
    """Vrai si un segment du contour a coupe un segment du contour b (intersection propre). same=True : a = b,
    les segments voisins (qui partagent un sommet) sont ignorés."""
    a0, a1 = _segments(a)
    b0, b1 = _segments(b)
    n, m = len(a0), len(b0)
    for s in range(0, n, chunk):
        p, p2 = a0[s:s + chunk][:, None, :], a1[s:s + chunk][:, None, :]
        q, q2 = b0[None, :, :], b1[None, :, :]
        r, d = p2 - p, q2 - q
        den = _cross(r[..., 0], r[..., 1], d[..., 0], d[..., 1])
        qp = q - p
        with np.errstate(divide="ignore", invalid="ignore"):
            t = _cross(qp[..., 0], qp[..., 1], d[..., 0], d[..., 1]) / den
            u = _cross(qp[..., 0], qp[..., 1], r[..., 0], r[..., 1]) / den
        eps = 1e-9
        hit = (np.abs(den) > 1e-12) & (t > eps) & (t < 1 - eps) & (u > eps) & (u < 1 - eps)
        if same:
            i = np.arange(s, min(s + chunk, n))[:, None]
            j = np.arange(m)[None, :]
            hit &= (np.abs(i - j) > 1) & ~((i == 0) & (j == m - 1)) & ~((i == n - 1) & (j == 0))
        if hit.any():
            return True
    return False


def inside(child: np.ndarray, parent: np.ndarray) -> bool:
    """child strictement dans parent : tous ses sommets dedans et aucun croisement de bords."""
    return bool(points_in_polygon(child, parent).all()) and not segments_intersect(child, parent)


def overlap(a: np.ndarray, b: np.ndarray) -> bool:
    return segments_intersect(a, b) or bool(points_in_polygon(a[:1], b).any()) or \
        bool(points_in_polygon(b[:1], a).any())


# ---- validation ------------------------------------------------------------------------------------------------
def _issue(level: str, code: str, cible: str, message: str) -> dict:
    return {"niveau": level, "code": code, "cible": cible, "message": message}


def _numbers(node: Any, path: str = "") -> list[str]:
    bad = []
    if isinstance(node, bool):
        return bad
    if isinstance(node, (int, float)):
        if not math.isfinite(node):
            bad.append(path or "racine")
    elif isinstance(node, dict):
        for k, v in node.items():
            bad += _numbers(v, f"{path}.{k}" if path else str(k))
    elif isinstance(node, list):
        for i, v in enumerate(node):
            bad += _numbers(v, f"{path}[{i}]")
    return bad


def scale_factor(doc: dict) -> tuple[float, str]:
    """(facteur f, unité de construction) : f = 1 et « relative » sans calibration."""
    cal = doc.get("calibration")
    if not cal:
        return 1.0, "relative"
    (x1, y1), (x2, y2) = cal["applique_a"]["points_px"]
    d_rel = math.hypot(x2 - x1, y2 - y1) * doc["repere"]["echelle"]
    return cal["valeur"] * UNITS_MM[cal["unite"]] / d_rel, "mm"


def thickness_of(doc: dict, piece_id: str) -> float:
    """Épaisseur de la pièce dans l'unité de construction (surcharge éventuelle, sinon globale)."""
    f, unit = scale_factor(doc)
    t = doc["epaisseur"].get("par_piece", {}).get(piece_id) or doc["epaisseur"]["globale"]
    if t.get("unite", "relative") == "relative":
        return float(t["valeur"]) * f
    return float(t["valeur"]) * UNITS_MM[t["unite"]]


def feature_depth(doc: dict, c: dict) -> float:
    """Profondeur (creux) ou hauteur (relief) dans l'unité de construction : relative × facteur, ou mm."""
    f, _unit = scale_factor(doc)
    d = c[DEPTH_KEY[c["role"]]]
    if d.get("unite", "relative") == "relative":
        return float(d["valeur"]) * f
    return float(d["valeur"]) * UNITS_MM[d["unite"]]


def validate_design(doc: dict) -> list[dict]:
    """Erreurs localisées (pièce, contour, champ) : niveau « bloquant », « avertissement » ou « information ».

    Ne corrige rien. La validité du solide par OpenCascade reste un contrôle distinct (après construction)."""
    out: list[dict] = []
    if doc.get("schema") != SCHEMA or doc.get("version") not in SUPPORTED_VERSIONS:
        return [_issue("bloquant", "schema", "document",
                       f"schéma {doc.get('schema')!r} version {doc.get('version')!r} non pris en charge "
                       f"(attendu {SCHEMA} v{'/'.join(map(str, SUPPORTED_VERSIONS))})")]
    for key in ("design_id", "revision", "source", "analyse", "repere", "epaisseur", "pieces", "contours"):
        if key not in doc:
            out.append(_issue("bloquant", "structure", "document", f"champ obligatoire absent : {key}"))
    if out:
        return out
    for p in _numbers(doc):
        out.append(_issue("bloquant", "nombre_non_fini", p, "valeur numérique non finie (NaN ou infini)"))
    if out:
        return out
    rep = doc["repere"]
    if not rep.get("echelle", 0) > 0 or not rep.get("longueur_reference_px", 0) > 0:
        out.append(_issue("bloquant", "repere", "repere", "échelle et longueur de référence doivent être > 0"))
    if rep.get("unite") != "relative":
        out.append(_issue("bloquant", "unite", "repere", "l'unité du repère doit être « relative » "
                                                          "(une calibration éventuelle se déclare à part)"))
    cal = doc.get("calibration")
    if cal is not None:
        try:
            pts = cal["applique_a"]["points_px"]
            ok = cal["valeur"] > 0 and cal["unite"] in UNITS_MM and len(pts) == 2 and pts[0] != pts[1] \
                and cal.get("provenance") == "fournie" and cal["applique_a"].get("type") == "segment_px"
        except (KeyError, TypeError):
            ok = False
        if not ok:
            out.append(_issue("bloquant", "calibration", "calibration",
                              "calibration incohérente : valeur > 0, unité mm/cm/m/in, deux points distincts "
                              "(segment_px), provenance « fournie »"))
        else:
            d_px = math.hypot(pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
            stored = cal["applique_a"].get("distance_px")
            if stored is not None and abs(stored - d_px) > 1e-4 * max(d_px, 1):
                out.append(_issue("bloquant", "calibration", "calibration",
                                  f"distance enregistrée {stored} px ≠ distance des deux points {d_px:.4f} px"))
            f_stored = cal.get("facteur_mm_par_unite")
            f_calc = cal["valeur"] * UNITS_MM[cal["unite"]] / (d_px * rep["echelle"])
            if f_stored is not None and abs(f_stored - f_calc) > 1e-6 * f_calc:
                out.append(_issue("bloquant", "calibration", "calibration",
                                  "facteur enregistré incohérent avec la cote et les points"))
    ep = doc["epaisseur"]
    g = ep.get("globale") or {}
    if not (isinstance(g.get("valeur"), (int, float)) and g["valeur"] > 0):
        out.append(_issue("bloquant", "epaisseur", "epaisseur.globale", "épaisseur globale absente ou ≤ 0"))
    if g.get("provenance") not in PROVENANCES:
        out.append(_issue("bloquant", "provenance", "epaisseur.globale", f"provenance inconnue : {g.get('provenance')}"))
    if g.get("unite", "relative") != "relative" and cal is None:
        out.append(_issue("bloquant", "unite", "epaisseur.globale",
                          f"épaisseur en {g.get('unite')} sans calibration : unité relative seulement"))
    pieces = {p.get("id"): p for p in doc["pieces"]}
    contours = {c.get("id"): c for c in doc["contours"]}
    for item in doc["pieces"] + doc["contours"]:
        if "inclus" in item and not isinstance(item["inclus"], bool):
            out.append(_issue("bloquant", "inclusion", item.get("id", "?"), "« inclus » doit être vrai ou faux"))
    if len(pieces) != len(doc["pieces"]) or None in pieces:
        out.append(_issue("bloquant", "identifiant", "pieces", "identifiants de pièces absents ou en double"))
    if len(contours) != len(doc["contours"]) or None in contours:
        out.append(_issue("bloquant", "identifiant", "contours", "identifiants de contours absents ou en double"))
    for pid, t in (ep.get("par_piece") or {}).items():
        if pid not in pieces:
            out.append(_issue("bloquant", "reference", f"epaisseur.par_piece.{pid}", "pièce inconnue"))
        elif not (isinstance(t.get("valeur"), (int, float)) and t["valeur"] > 0):
            out.append(_issue("bloquant", "epaisseur", f"epaisseur.par_piece.{pid}", "épaisseur ≤ 0"))
        elif t.get("unite", "relative") != "relative" and cal is None:
            out.append(_issue("bloquant", "unite", f"epaisseur.par_piece.{pid}",
                              f"épaisseur en {t.get('unite')} sans calibration"))
        elif t.get("provenance") not in PROVENANCES:
            out.append(_issue("bloquant", "provenance", f"epaisseur.par_piece.{pid}", "provenance inconnue"))
    if any(i["niveau"] == "bloquant" for i in out):
        return out

    pts: dict[str, np.ndarray] = {}
    for cid, c in contours.items():
        f = c.get("forme") or {}
        if c.get("provenance") not in PROVENANCES:
            out.append(_issue("bloquant", "provenance", cid, f"provenance inconnue : {c.get('provenance')}"))
        if c.get("piece") not in pieces:
            out.append(_issue("bloquant", "reference", cid, f"pièce inconnue : {c.get('piece')}"))
        if f.get("type") == "cercle":
            if not (f.get("rayon_px", 0) > 0 and len(f.get("centre_px", [])) == 2):
                out.append(_issue("bloquant", "contour_degenere", cid, "cercle sans centre ou de rayon ≤ 0"))
                continue
        elif f.get("type") == "polygone":
            if len(f.get("points_px", [])) < 3:
                out.append(_issue("bloquant", "contour_degenere", cid, "polygone de moins de 3 sommets"))
                continue
        elif f.get("type") == "ellipse":
            if not (f.get("rx_px", 0) > 0 and f.get("ry_px", 0) > 0 and len(f.get("centre_px", [])) == 2):
                out.append(_issue("bloquant", "contour_degenere", cid, "ellipse sans centre ou de demi-axe ≤ 0"))
                continue
        elif f.get("type") == "rectangle":
            if not (f.get("largeur_px", 0) > 0 and f.get("hauteur_px", 0) > 0 and len(f.get("centre_px", [])) == 2):
                out.append(_issue("bloquant", "contour_degenere", cid, "rectangle sans centre ou de côté ≤ 0"))
                continue
            if not 0 <= f.get("rayon_coin_px", 0) <= min(f["largeur_px"], f["hauteur_px"]) / 2 + 1e-9:
                out.append(_issue("bloquant", "contour_degenere", cid, "rayon de coin hors de [0, demi-petit côté]"))
                continue
        else:
            out.append(_issue("bloquant", "forme", cid, f"type de forme inconnu : {f.get('type')}"))
            continue
        p = contour_points(c)
        if f["type"] == "polygone" and segments_intersect(p, p, same=True):
            out.append(_issue("bloquant", "auto_intersection", cid, "le contour se recoupe lui-même"))
            continue
        if polygon_area(p) <= 1e-6:
            out.append(_issue("bloquant", "contour_degenere", cid, "aire nulle"))
            continue
        pts[cid] = p
    for pid, p in pieces.items():
        ext = contours.get(p.get("contour_exterieur"))
        if ext is None or ext.get("role") != "exterieur" or ext.get("piece") != pid:
            out.append(_issue("bloquant", "reference", pid, "contour extérieur absent ou incohérent"))
        for role, key in FEATURE_LIST.items():
            for oid in p.get(key, []):
                o = contours.get(oid)
                if o is None or o.get("role") != role or o.get("piece") != pid or \
                        o.get("parent") != p.get("contour_exterieur"):
                    msg = "ouverture absente ou non rattachée" if role == "ouverture" else f"{role} absent ou non rattaché"
                    out.append(_issue("bloquant", "reference", oid, f"{msg} à {pid}"))
        inc = p.get("inclus_dans")
        if inc is not None and (inc not in contours or contours[inc].get("role") != "ouverture"):
            out.append(_issue("bloquant", "reference", pid, f"« inclus_dans » ne désigne pas une ouverture : {inc}"))
    # hiérarchie sans cycle : pièce → ouverture contenante → pièce propriétaire → …
    for pid in pieces:
        seen, cur = set(), pid
        while cur is not None:
            if cur in seen:
                out.append(_issue("bloquant", "cycle", pid, "hiérarchie circulaire des pièces"))
                break
            seen.add(cur)
            inc = pieces[cur].get("inclus_dans")
            cur = contours[inc]["piece"] if inc in contours else None
    for cid, c in contours.items():
        if c.get("role") not in DEPTH_KEY:
            continue
        name = DEPTH_KEY[c["role"]]
        d = c.get(name) or {}
        if not (isinstance(d.get("valeur"), (int, float)) and d["valeur"] > 0):
            out.append(_issue("bloquant", name, cid, f"{name} absente ou ≤ 0"))
        elif d.get("unite", "relative") != "relative" and (d.get("unite") not in UNITS_MM or cal is None):
            out.append(_issue("bloquant", "unite", cid, f"{name} en {d.get('unite')} sans calibration"))
        elif d.get("provenance") not in PROVENANCES:
            out.append(_issue("bloquant", "provenance", cid, f"provenance inconnue : {d.get('provenance')}"))
        elif c["role"] == "creux" and c.get("piece") in pieces and \
                feature_depth(doc, c) >= thickness_of(doc, c["piece"]) - 1e-12:
            out.append(_issue("bloquant", "creux_traversant", cid, "creux aussi profond que l'épaisseur de la pièce : "
                                                                  "choisir « ouverture traversante »"))
    if any(i["niveau"] == "bloquant" for i in out):
        return out
    eff = effective_inclusion(doc)
    if not any(eff[pid] for pid in pieces):
        out.append(_issue("bloquant", "aucune_piece", "pieces", "aucune pièce incluse : rien à construire"))
    # cohérence géométrique (en pixels de l'image lue), éléments effectifs seulement
    for pid, p in pieces.items():
        if not eff[pid]:
            out.append(_issue("information", "exclu", pid, "pièce exclue : non construite"
                              + ("" if p.get("inclus", True) else " (choix)")))
            continue
        ext = pts.get(p["contour_exterieur"])
        if ext is None:
            continue
        ops = [(oid, pts[oid]) for oid in p.get("ouvertures", []) if oid in pts and eff.get(oid)]
        for oid in p.get("ouvertures", []):
            if not eff.get(oid):
                out.append(_issue("information", "exclu", oid, "ouverture exclue : rebouchée (pas de découpe)"))
        for oid, o in ops:
            if not inside(o, ext):
                out.append(_issue("bloquant", "ouverture_hors_parent", oid,
                                  f"l'ouverture n'est pas strictement à l'intérieur du contour de {pid}"))
        for i, (oa, a) in enumerate(ops):
            for ob, b in ops[i + 1:]:
                if overlap(a, b):
                    out.append(_issue("bloquant", "ouvertures_chevauchees", oa, f"chevauche {ob}"))
        feats = [(oid, pts[oid]) for key in ("creux", "reliefs") for oid in p.get(key, []) if oid in pts]
        live = [(oid, o) for oid, o in feats if eff.get(oid)]
        for oid, o in feats:
            role = contours[oid]["role"]
            if not eff.get(oid):
                out.append(_issue("information", "exclu", oid, f"{role} exclu : non construit"))
                continue
            if not inside(o, ext):
                out.append(_issue("bloquant", f"{role}_hors_parent", oid,
                                  f"le {role} n'est pas strictement à l'intérieur du contour de {pid}"))
            d = contours[oid][DEPTH_KEY[role]]
            if d.get("provenance") == "estimee":
                out.append(_issue("avertissement", "hypothese", oid,
                                  f"{DEPTH_KEY[role]} {d['valeur']:g} {d.get('unite', 'relative')} : hypothèse à "
                                  f"confirmer, non mesurée sur la photo ({d.get('regle', 'règle par défaut')})"))
        for i, (oa, a) in enumerate(live):
            for ob, b in live[i + 1:] + ops:
                if overlap(a, b):
                    out.append(_issue("avertissement", "chevauchement", oa,
                                      f"{contours[oa]['role']} chevauche {ob} : résultat combiné à vérifier"))
        inc = p.get("inclus_dans")
        if inc in pts and not inside(ext, pts[inc]):
            out.append(_issue("bloquant", "ilot_hors_ouverture", pid, f"la pièce n'est pas à l'intérieur de {inc}"))
    for a in doc["analyse"].get("ambiguites", []):
        out.append(_issue("avertissement", a.get("code", "ambiguite"), a.get("cible", "?"), a.get("message", "")))
    excl = doc["analyse"].get("exclusions", {})
    for e in excl.get("ilots", []):
        out.append(_issue("information", "ilot_exclu", e.get("dans", "?"),
                          f"îlot de {e['aire_px']} px exclu ({e['regle']})"))
    if doc.get("version") == 3 and ep["globale"].get("provenance") == "estimee":
        out.append(_issue("avertissement", "hypothese", "epaisseur.globale",
                          f"épaisseur {ep['globale']['valeur']:g} {ep['globale'].get('unite', 'relative')} : "
                          "hypothèse à confirmer, non mesurée sur la photo"))
    if cal is None:
        out.append(_issue("information", "unite_relative", "repere",
                          "aucune calibration : dimensions en unités relatives (1 = plus grand côté de la planche), "
                          "pas des cotes physiques"))
    return out


def blocking(issues: list[dict]) -> list[dict]:
    return [i for i in issues if i["niveau"] == "bloquant"]


# ---- vers le constructeur --------------------------------------------------------------------------------------
def design_to_parts(doc: dict) -> list:
    """PartSpec (app.geometry.parts) dans le repère de construction, SANS lire d'image. Nom de pièce = identifiant."""
    from app.geometry.parts import Cut, PartSpec, Profile
    rep = doc["repere"]
    x0, _y0, _x1, y1 = rep["boite_reference_px"]
    s = rep["echelle"]
    f, _unit = scale_factor(doc)
    contours = {c["id"]: c for c in doc["contours"]}

    def profile(c: dict) -> Profile:
        fo = c["forme"]
        if fo["type"] == "cercle":
            (cx, cy), r = fo["centre_px"], fo["rayon_px"]
            return Profile(circle=((cx - x0) * s * f, (y1 - cy) * s * f, r * s * f))
        if fo["type"] in ("ellipse", "rectangle"):   # angle de l'image (y vers le bas) → construction : −angle
            cx, cy = fo["centre_px"]
            X, Y, ang = (cx - x0) * s * f, (y1 - cy) * s * f, -fo.get("angle_deg", 0.0)
            if fo["type"] == "ellipse":
                return Profile(ellipse=(X, Y, fo["rx_px"] * s * f, fo["ry_px"] * s * f, ang))
            return Profile(rect=(X, Y, fo["largeur_px"] * s * f, fo["hauteur_px"] * s * f, ang,
                                 fo.get("rayon_coin_px", 0.0) * s * f))
        return Profile(points=[((x - x0) * s * f, (y1 - y) * s * f) for x, y in fo["points_px"]])
    eff = effective_inclusion(doc)
    parts = []
    for p in doc["pieces"]:
        if not eff[p["id"]]:
            continue
        ext = contours[p["contour_exterieur"]]
        prof = profile(ext)
        t = thickness_of(doc, p["id"])
        cuts = [Cut(profile(contours[o])) for o in p.get("ouvertures", []) if eff.get(o)]
        cuts += [Cut(profile(contours[o]), t - feature_depth(doc, contours[o]), t + 1e-3 * t)
                 for o in p.get("creux", []) if eff.get(o)]
        adds = [Cut(profile(contours[o]), t, t + feature_depth(doc, contours[o]))
                for o in p.get("reliefs", []) if eff.get(o)]
        shape = "disque" if prof.circle else "ellipse" if prof.ellipse else "rectangle" if prof.rect else \
            f"profil {len(prof.points)} côtés"
        kind = shape + (f", îlot dans {p['inclus_dans']}" if p.get("inclus_dans") else "")
        parts.append(PartSpec(p["id"], prof, 0.0, t, cuts, kind, adds))
    return parts


def output_units(doc: dict) -> dict[str, Any]:
    """Unités des sorties : STEP en mm si calibré (sinon relatif) ; GLB converti en mètres si calibré."""
    _f, unit = scale_factor(doc)
    if unit == "mm":
        return {"step": "mm", "glb": "m", "glb_echelle": 0.001,
                "blender": "le traitement Blender ramène la plus grande dimension à l'échelle cible : "
                           "l'échelle physique n'est pas conservée dans le .blend"}
    return {"step": "relative (1 = L)", "glb": "relative (1 = L)", "glb_echelle": 1.0,
            "blender": "le traitement Blender ramène la plus grande dimension à l'échelle cible"}


def build_design(doc: dict, out_dir: Path, cancel=None, edge_radius: float = 0.0) -> dict:
    """Valide puis construit (CadQuery). Lève ValueError si la description a des erreurs bloquantes."""
    from app.geometry.cad import build_assembly
    issues = validate_design(doc)
    bad = blocking(issues)
    if bad:
        raise ValueError("description invalide : " + " ; ".join(f"{i['cible']} : {i['message']}" for i in bad[:5]))
    units = output_units(doc)
    f, unit = scale_factor(doc)
    rep = build_assembly(design_to_parts(doc), out_dir, edge_radius=edge_radius, cancel=cancel,
                         mesh_scale=units["glb_echelle"], tolerance=MESH_TOLERANCE * f)
    rep.update({"validation": issues, "moteur": engine_versions(), "constructeur": BUILDER, "unite": unit,
                "unites_sorties": units,
                "design": {"design_id": doc["design_id"], "revision": doc["revision"], "sha256": canonical_sha(doc)}})
    return rep


def summary(rep: dict) -> dict[str, dict]:
    """Résumé comparable d'une construction : par pièce, volume, boîte, centre, ouvertures, validité."""
    return {d["name"]: {k: d.get(k) for k in ("volume", "boite", "centre", "percages_poches", "valide")}
            for d in rep["detail"]}


def compare(a: dict[str, dict], b: dict[str, dict], rel_tol: float = 1e-6, abs_tol: float = 1e-9) -> list[str]:
    """Écarts entre deux résumés (mêmes pièces, mêmes ouvertures, mesures égales aux tolérances près)."""
    diffs = []
    if set(a) != set(b):
        return [f"pièces différentes : {sorted(set(a) ^ set(b))}"]
    for k in a:
        for key in ("percages_poches", "valide"):
            if a[k][key] != b[k][key]:
                diffs.append(f"{k}.{key} : {a[k][key]} ≠ {b[k][key]}")
        for key in ("volume", "boite", "centre"):
            va, vb = np.atleast_1d(np.asarray(a[k][key], float)), np.atleast_1d(np.asarray(b[k][key], float))
            if va.shape != vb.shape or not np.allclose(va, vb, rtol=rel_tol, atol=abs_tol):
                diffs.append(f"{k}.{key} : {a[k][key]} ≠ {b[k][key]}")
    return diffs


def replay(design_path: Path, out_dir: Path, cancel=None) -> dict:
    """Point d'entrée du rejeu : charger → valider → construire. N'appelle aucune fonction d'analyse d'image."""
    doc = load_design(design_path)
    rep = build_design(doc, out_dir, cancel=cancel)
    rep["source_description"] = str(design_path)
    return rep


def _main(argv: list[str]) -> int:
    """python -m app.geometry.design rejouer <cad_design.json> <dossier_sortie>"""
    if len(argv) != 3 or argv[0] != "rejouer":
        print(_main.__doc__)
        return 2
    try:
        rep = replay(Path(argv[1]), Path(argv[2]))
    except ValueError as exc:
        print(json.dumps({"ok": False, "erreur": str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, "statut": rep["statut"], "pieces": summary(rep), "moteur": rep["moteur"],
                      "validation": rep["validation"], "step": str(rep["step"]), "glb": str(rep["glb"])},
                     ensure_ascii=False, indent=1, default=str))
    return 0


if __name__ == "__main__":
    import sys
    raise SystemExit(_main(sys.argv[1:]))
