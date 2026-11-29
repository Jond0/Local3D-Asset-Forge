"""Analyse d'une planche → description `cad_design.json` (algorithme « planche_hierarchie », version 2).

Remplace, pour les nouveaux runs, l'analyse v1 (`parts.sheet_parts`, conservée pour comparer avec les anciens runs).

Règles (toutes enregistrées dans le document, `analyse.parametres` et `analyse.exclusions`) :
- premier plan : `parts.foreground_info` (alpha > 127 si > 2 % de transparence, sinon écart > 40 aux bords) ;
- **boîte de référence** : boîte englobante des composantes du premier plan brut dont l'aire ≥ 0,1 % de l'aire
  totale du premier plan (la poussière n'agrandit pas la boîte) ; **L** = son plus grand côté (px) ;
  unité relative : 1 = L ; même repère et même échelle pour toutes les pièces ;
- seuils relatifs, chacun avec sa grandeur de référence :
  tolérance de contour (longueur) = tol_rel · L ; fermeture morphologique (longueur) = round(closing_rel · L)
  itérations ; aire minimale d'une pièce = min_piece_rel · L² ; aire minimale d'une ouverture = min_hole_rel · L²
  (aire de la région de l'ouverture, îlots compris) ; bornes indiquées dans le document ;
- **pièce** = composante 8-connexe du premier plan ; **ouverture** = région de fond entièrement entourée par une
  pièce (trous remplis : les îlots qu'elle contient en font partie) ; **îlot** = pièce située dans l'ouverture d'une
  autre (« inclus_dans » = l'ouverture la plus intérieure qui la contient) ; niveaux d'imbrication illimités ;
  **groupe d'assemblage** = une pièce racine et ses îlots ;
- une pièce ou une ouverture sous son aire minimale est exclue **et rapportée** (les îlots un par un) ;
- **épaisseur globale** = thickness_rel · L, identique pour toutes les pièces (surcharges par pièce dans le document) ;
- ambiguïtés **signalées, jamais réparées** : pièce formée de parties distinctes réunies par la fermeture
  morphologique, reliée par un coin ou par un col de ≤ 2 px (deux pièces qui se touchent ?), pièce touchant le
  bord de l'image, contour simplifié qui se recoupe. Deux pièces jointives sur toute une arête restent
  indiscernables d'une seule pièce.
  Des contours qui se croisent dans l'image forment une seule zone du raster : ce cas n'est pas détectable ici.
- identifiants : pièces triées par niveau puis par position (haut → bas, gauche → droite, centres arrondis à 0,01 L)
  → P1, P2… ; ouvertures Pk.o1… ; signature (centre, aire relative) pour aider un rapprochement futur. Aucune
  correspondance n'est promise entre deux analyses d'images différentes.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from scipy import ndimage
from skimage import measure

from app.geometry import design as D
from app.geometry.parts import fit_circle, foreground_info, straighten

ALGORITHM = {"algorithme": "planche_hierarchie", "version": 2}
DEFAULTS = {"thickness_rel": 0.06, "tol_rel": 0.0025, "closing_rel": 0.002, "min_piece_rel": 0.0004,
            "min_hole_rel": 0.00006, "straighten_deg": 4.0}
SIGNIFICANT_FRACTION = 0.001        # composantes prises en compte pour la boîte de référence
EIGHT = np.ones((3, 3), bool)
LIST_CAP = 50                       # entrées détaillées par type d'exclusion (le nombre total est toujours donné)


def _bounded(value: float, lo: float, hi: float) -> float:
    return float(min(max(value, lo), hi))


def _largest_contour(mask: np.ndarray) -> np.ndarray | None:
    cs = measure.find_contours(np.pad(mask, 1).astype(float), 0.5)
    return (max(cs, key=len) - 1) if cs else None


def _shape(contour_rc: np.ndarray | None, off: tuple[int, int], tol_px: float, angle: float) -> dict | None:
    """Forme en pixels de l'image (x = colonne, y = ligne) : cercle exact ou polygone simplifié et redressé."""
    if contour_rc is None or len(contour_rc) < 4:
        return None
    rc = contour_rc + np.array(off, float)
    circ = fit_circle(rc)
    if circ:
        r0, c0, rad = circ
        return {"type": "cercle", "centre_px": [round(c0, 3), round(r0, 3)], "rayon_px": round(rad, 3)}
    poly = straighten(measure.approximate_polygon(rc, tolerance=tol_px), angle)[:-1]
    pts = [[round(float(c), 3), round(float(r), 3)] for r, c in poly]
    keep = [pts[0]] + [b for a, b in zip(pts, pts[1:]) if a != b]
    if len(keep) > 1 and keep[-1] == keep[0]:
        keep.pop()
    return {"type": "polygone", "points_px": keep} if len(keep) >= 3 else None


def analyze_sheet(image: Path, *, read: dict[str, Any], params: dict[str, float] | None = None,
                  provenance_epaisseur: str = "estimee") -> tuple[dict, dict]:
    """Image → (document cad_design v1, indicateurs pour le rapport et le garde-fou). Lit l'image une fois."""
    prm = {**DEFAULTS, **(params or {})}
    raw, mask_info = foreground_info(image)
    H, W = raw.shape
    if not raw.any():
        raise ValueError("aucun premier plan dans l'image lue")
    lab0, n0 = ndimage.label(raw, structure=EIGHT)
    area0 = np.bincount(lab0.ravel())[1:]
    sig = np.flatnonzero(area0 >= max(1, SIGNIFICANT_FRACTION * raw.sum())) + 1
    objs0 = ndimage.find_objects(lab0)
    r0 = min(objs0[k - 1][0].start for k in sig)
    r1 = max(objs0[k - 1][0].stop for k in sig) - 1
    c0 = min(objs0[k - 1][1].start for k in sig)
    c1 = max(objs0[k - 1][1].stop for k in sig) - 1
    L = float(max(c1 - c0 + 1, r1 - r0 + 1))
    box = [c0 - 0.5, r0 - 0.5, c1 + 0.5, r1 + 0.5]       # en coordonnées de contour (pixels au centre entier)
    tol_px = _bounded(prm["tol_rel"] * L, 0.5, 50.0)
    closing = int(_bounded(round(prm["closing_rel"] * L), 0, 10))
    min_piece = _bounded(prm["min_piece_rel"] * L * L, 4, 1e12)
    min_hole = _bounded(prm["min_hole_rel"] * L * L, 4, 1e12)
    # fermeture sur une image élargie : sans marge, scipy érode les pixels du bord (une pièce coupée par le bord
    # ne le toucherait plus) — défaut de l'analyse v1, corrigé ici
    if closing:
        fg = ndimage.binary_closing(np.pad(raw, closing), iterations=closing)[closing:-closing, closing:-closing]
    else:
        fg = raw
    lab, n = ndimage.label(fg, structure=EIGHT)
    areas = np.bincount(lab.ravel())[1:]
    objs = ndimage.find_objects(lab)

    def crop(k: int) -> tuple[tuple[slice, slice], tuple[int, int]]:
        rs, cs = objs[k - 1]
        sl = (slice(max(rs.start - 1, 0), min(rs.stop + 1, H)), slice(max(cs.start - 1, 0), min(cs.stop + 1, W)))
        return sl, (sl[0].start, sl[1].start)

    kept = [k for k in range(1, n + 1) if areas[k - 1] >= min_piece]
    pieces: dict[int, dict] = {}
    holes: list[dict] = []
    excl = {"pieces_trop_petites": {"nombre": 0, "regle": f"aire < {min_piece:.0f} px (min_piece_rel · L²)",
                                    "plus_grandes_px": []},
            "ilots": [], "ilots_nombre": 0, "ouvertures_ignorees": [], "ouvertures_ignorees_nombre": 0,
            "contours_degeneres": []}
    ambig: list[dict] = []
    for k in kept:
        sl, off = crop(k)
        comp = lab[sl] == k
        shape = _shape(_largest_contour(comp), off, tol_px, prm["straighten_deg"])
        if shape is None:
            excl["contours_degeneres"].append({"zone": int(k), "aire_px": int(areas[k - 1]),
                                               "raison": "contour inexploitable (moins de 3 sommets)"})
            continue
        filled = ndimage.binary_fill_holes(comp)
        hl, hn = ndimage.label(filled & ~comp)
        own = []
        for h in range(1, hn + 1):
            hm = hl == h
            a = int(hm.sum())
            if a < min_hole:
                excl["ouvertures_ignorees_nombre"] += 1
                if len(excl["ouvertures_ignorees"]) < LIST_CAP:
                    excl["ouvertures_ignorees"].append({"zone": int(k), "aire_px": a,
                                                        "regle": f"aire < {min_hole:.0f} px (min_hole_rel · L²)"})
                continue
            hs = _shape(_largest_contour(hm), off, tol_px, prm["straighten_deg"])
            if hs is None:
                excl["contours_degeneres"].append({"zone": int(k), "aire_px": a, "raison": "ouverture inexploitable"})
                continue
            rr, cc = np.nonzero(hm)
            holes.append({"zone": int(k), "aire": a, "forme": hs, "sl": sl, "mask": hm,
                          "centre": (cc.mean() + off[1], rr.mean() + off[0])})
            own.append(len(holes) - 1)
        rr, cc = np.nonzero(comp)
        sample = (int(rr[0] + off[0]), int(cc[0] + off[1]))
        pieces[k] = {"zone": int(k), "aire": int(areas[k - 1]), "forme": shape, "trous": own, "sample": sample,
                     "centre": (cc.mean() + off[1], rr.mean() + off[0]),
                     "bord": rr.min() + off[0] <= 0 or cc.min() + off[1] <= 0 or rr.max() + off[0] >= H - 1
                     or cc.max() + off[1] >= W - 1}
        # ambiguïtés (signalées seulement)
        lr, nr = ndimage.label(raw[sl] & comp, structure=EIGHT)
        bigr = int((np.bincount(lr.ravel())[1:] >= min_piece).sum()) if nr > 1 else nr
        l4, n4 = ndimage.label(comp)
        big4 = int((np.bincount(l4.ravel())[1:] >= min_piece).sum()) if n4 > 1 else n4
        if bigr >= 2:
            pieces[k]["ambigu"] = (f"{bigr} parties distinctes réunies par la fermeture morphologique (écart ≤ "
                                   f"{2 * closing} px) : pièces qui se touchent ?")
        elif big4 >= 2:
            pieces[k]["ambigu"] = "reliée par un coin seulement : deux pièces qui se touchent ?"
        else:
            le, ne = ndimage.label(ndimage.binary_erosion(comp))
            if ne > 1 and int((np.bincount(le.ravel())[1:] >= min_piece / 2).sum()) >= 2:
                pieces[k]["ambigu"] = "reliée par un col de 2 px au plus : deux pièces qui se touchent ?"
    # carte des ouvertures (la plus intérieure gagne) → îlots
    hole_map = np.full((H, W), -1, np.int32)
    for i in sorted(range(len(holes)), key=lambda j: -holes[j]["aire"]):
        sl = holes[i]["sl"]
        hole_map[sl][holes[i]["mask"]] = i
    for p in pieces.values():
        h = int(hole_map[p["sample"]])
        p["dans"] = h if h >= 0 else None
    small = [k for k in range(1, n + 1) if areas[k - 1] < min_piece]
    excl["pieces_trop_petites"]["nombre"] = len(small)
    excl["pieces_trop_petites"]["plus_grandes_px"] = sorted((int(areas[k - 1]) for k in small), reverse=True)[:10]
    small_islands = []
    for k in small:
        rs, cs = objs[k - 1]
        sub = lab[rs, cs] == k
        rr, cc = np.nonzero(sub)
        h = int(hole_map[rr[0] + rs.start, cc[0] + cs.start])
        if h >= 0:
            small_islands.append((h, int(areas[k - 1])))
    # niveaux, tri, identifiants
    owner = {i: hole["zone"] for i, hole in enumerate(holes)}

    def level(k: int, seen=()) -> int:
        d = pieces[k]["dans"]
        if d is None or owner[d] not in pieces or k in seen:
            return 0
        return 1 + level(owner[d], seen + (k,))
    x0, _y0, _x1, y1 = box

    def rel(xy):
        return ((xy[0] - x0) / L, (y1 - xy[1]) / L)
    order = sorted(pieces, key=lambda k: (level(k), -round(rel(pieces[k]["centre"])[1], 2),
                                           round(rel(pieces[k]["centre"])[0], 2)))
    pid = {k: f"P{i + 1}" for i, k in enumerate(order)}
    hole_id: dict[int, str] = {}
    for k in order:
        hs = sorted(pieces[k]["trous"], key=lambda i: (-round(rel(holes[i]["centre"])[1], 2),
                                                       round(rel(holes[i]["centre"])[0], 2)))
        for j, i in enumerate(hs, 1):
            hole_id[i] = f"{pid[k]}.o{j}"
        pieces[k]["trous"] = hs
    doc_pieces, doc_contours = [], []
    for k in order:
        p = pieces[k]
        cx, cy = rel(p["centre"])
        inc = hole_id.get(p["dans"]) if p["dans"] is not None else None
        doc_pieces.append({"id": pid[k], "inclus": True, "contour_exterieur": f"{pid[k]}.ext",
                           "ouvertures": [hole_id[i] for i in p["trous"]], "inclus_dans": inc, "niveau": level(k),
                           "signature": f"{cx:.3f},{cy:.3f},{p['aire'] / (L * L):.5f}",
                           "mesures_px": {"aire": p["aire"]}})
        doc_contours.append({"id": f"{pid[k]}.ext", "role": "exterieur", "piece": pid[k], "parent": None,
                             "provenance": "mesuree_px", "forme": p["forme"], "aire_px": p["aire"]})
        for i in p["trous"]:
            doc_contours.append({"id": hole_id[i], "inclus": True, "role": "ouverture", "piece": pid[k],
                                 "parent": f"{pid[k]}.ext",
                                 "provenance": "mesuree_px", "forme": holes[i]["forme"], "aire_px": holes[i]["aire"]})
        if p.get("ambigu"):
            ambig.append({"code": "contact_possible", "cible": pid[k], "message": p["ambigu"]})
        if p["bord"]:
            ambig.append({"code": "bord_image", "cible": pid[k],
                          "message": "la pièce touche le bord de l'image : objet coupé ou fond non uni ?"})
        if p["forme"]["type"] == "polygone":
            pts = np.asarray(p["forme"]["points_px"], float)
            if D.segments_intersect(pts, pts, same=True):
                ambig.append({"code": "auto_intersection_apres_simplification", "cible": f"{pid[k]}.ext",
                              "message": f"le contour simplifié (tolérance {tol_px:.2f} px) se recoupe"})
    for h, a in small_islands:
        excl["ilots_nombre"] += 1
        if len(excl["ilots"]) < LIST_CAP:
            excl["ilots"].append({"dans": hole_id.get(h, f"ouverture de la zone {owner[h]}"), "aire_px": a,
                                  "regle": f"aire < {min_piece:.0f} px (min_piece_rel · L²)"})
    groups = []
    roots = [p for p in doc_pieces if p["inclus_dans"] is None]
    by_hole = {c["id"]: c["piece"] for c in doc_contours if c["role"] == "ouverture"}
    for root in roots:
        members, todo = [root["id"]], [root["id"]]
        while todo:
            cur = todo.pop()
            kids = [p["id"] for p in doc_pieces if p["inclus_dans"] and by_hole.get(p["inclus_dans"]) == cur]
            members += kids
            todo += kids
        if len(members) > 1:
            groups.append({"id": f"G{len(groups) + 1}", "racine": root["id"], "pieces": members,
                           "raison": "pièces imbriquées : îlots situés dans des ouvertures"})
    pct = prm["thickness_rel"] * 100
    eff = {
        "tolerance_contour": {"valeur_relative": prm["tol_rel"], "reference": "L (longueur)",
                              "formule": "tol_rel · L", "valeur_effective_px": round(tol_px, 3), "bornes_px": [0.5, 50]},
        "fermeture": {"valeur_relative": prm["closing_rel"], "reference": "L (longueur)",
                      "formule": "round(closing_rel · L) itérations", "valeur_effective_px": closing,
                      "bornes_px": [0, 10]},
        "aire_min_piece": {"valeur_relative": prm["min_piece_rel"], "reference": "L² (aire)",
                           "formule": "min_piece_rel · L²", "valeur_effective_px": round(min_piece, 1),
                           "bornes_px": [4, None]},
        "aire_min_ouverture": {"valeur_relative": prm["min_hole_rel"], "reference": "L² (aire de la région de "
                               "l'ouverture, îlots compris)", "formule": "min_hole_rel · L²",
                               "valeur_effective_px": round(min_hole, 1), "bornes_px": [4, None]},
        "redressement_deg": {"valeur": prm["straighten_deg"], "reference": "angle (sans échelle)"},
        "connexite": "8 (pièces) ; ouvertures = trous remplis (fond 4-connexe)",
        "boite_reference": f"composantes du premier plan brut d'aire ≥ {SIGNIFICANT_FRACTION:.1%} du premier plan",
    }
    doc = {
        "schema": D.SCHEMA, "version": D.VERSION, "design_id": D.new_design_id(), "revision": 1,
        "revision_precedente": None, "cree_le": D.now_iso(), "changements": [],
        "source": {**read, "masque": mask_info},
        "analyse": {**ALGORITHM, "parametres": eff, "exclusions": excl, "ambiguites": ambig,
                    "zones": {"total": int(n), "pieces": len(doc_pieces), "ouvertures": len(hole_id)}},
        "repere": {"origine": "coin bas-gauche de la boîte de référence", "axes": "x droite, y haut, z vers "
                   "l'observateur", "boite_reference_px": [float(v) for v in box], "longueur_reference_px": L,
                   "echelle": 1.0 / L, "unite": "relative",
                   "definition_unite": "1 = L, plus grand côté de la boîte de référence de la planche",
                   "transformation": "X = (x_px − x0)·échelle·f ; Y = (y1 − y_px)·échelle·f ; f = 1 sans calibration"},
        "calibration": None,
        "epaisseur": {"globale": {"valeur": prm["thickness_rel"], "unite": "relative",
                                  "provenance": provenance_epaisseur,
                                  "regle": f"{pct:g} % de L, identique pour toutes les pièces"}, "par_piece": {}},
        "pieces": doc_pieces, "contours": doc_contours, "assemblage": {"groupes": groups},
        "construction": D.BUILDER, "moteur_a_la_creation": D.engine_versions(),
    }
    border = np.concatenate([fg[0], fg[-1], fg[:, 0], fg[:, -1]])
    indicators = {"masque": {**mask_info, "bords_touches": round(float(border.mean()), 4),
                             "part_premier_plan": round(float(raw.mean()), 4)},
                  "zones": {"total": int(n), "retenues": len(doc_pieces),
                            "trop_petites": excl["pieces_trop_petites"]["nombre"],
                            "ouvertures_ignorees": excl["ouvertures_ignorees_nombre"],
                            "ilots_exclus": excl["ilots_nombre"]},
                  "image_px": [W, H]}
    return doc, indicators
