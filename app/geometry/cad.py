"""Construction CAO (CadQuery / OpenCascade) des pièces décrites par `app.geometry.parts`.

Sorties : assemblage STEP (CAO éditable, natif) + GLB avec un objet nommé par pièce (pivot pour Blender / export),
maillage soudé sans normales (voir editable_mesh).
Arêtes vives par défaut : l'arrondi éventuel (edge_radius > 0) porte sur les arêtes horizontales du dos, de la face
avant et du dessus des reliefs (contours, trous, creux, pieds des reliefs).

Aucune opération ratée n'est passée sous silence : chaque découpe, congé ou extrusion en échec est relevé (pièce,
opération, paramètres, message, géométrie conservée) et le rapport dit « complet », « partiel » ou « échec ».
L'annulation est vérifiée avant chaque pièce et chaque découpe.
"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import trimesh

from app.geometry.parts import Cut, PartSpec, Profile


def _sketch(wp, prof: Profile):
    if prof.circle:
        cx, cy, r = prof.circle
        return wp.center(cx, cy).circle(r)
    if prof.ellipse:
        cx, cy, rx, ry, ang = prof.ellipse
        return wp.center(cx, cy).ellipse(rx, ry, ang)
    if prof.rect:
        cx, cy, w, h, ang, _r = prof.rect
        return wp.center(cx, cy).transformed(rotate=(0, 0, ang)).rect(w, h)
    return wp.polyline(prof.points).close()


def _solid(cq, prof: Profile, z0: float, z1: float):
    s = _sketch(cq.Workplane("XY").workplane(offset=z0), prof).extrude(max(z1 - z0, 1e-5))
    if prof.rect and prof.rect[5] > 0:            # coins arrondis exacts (congés des arêtes verticales)
        s = s.edges("|Z").fillet(min(prof.rect[5], 0.4999 * min(prof.rect[2], prof.rect[3])))
    return s


def _describe(prof: Profile) -> str:
    if prof.circle:
        return f"cercle r={prof.circle[2]:.5g}"
    if prof.ellipse:
        return f"ellipse {prof.ellipse[2]:.5g} × {prof.ellipse[3]:.5g}"
    if prof.rect:
        return f"rectangle {prof.rect[2]:.5g} × {prof.rect[3]:.5g}" + (f" arrondi r={prof.rect[5]:.5g}"
                                                                       if prof.rect[5] > 0 else "")
    return f"polygone {len(prof.points)} sommets"


def _failure(part: str, operation: str, params: dict, exc: Exception | str, kept: str) -> dict:
    msg = exc if isinstance(exc, str) else f"{type(exc).__name__}: {exc}"
    return {"piece": part, "operation": operation, "parametres": params, "message": msg[:400],
            "geometrie_conservee": kept}


def _check_cancel(cancel) -> None:
    if cancel is not None and cancel.is_set():
        from app.core.errors import ErrorCategory, L3DError
        raise L3DError(ErrorCategory.CANCELLED, "Construction CAO annulée.")


SHARP_ANGLE_DEG = 30.0      # même seuil que le lissage par angle du profil Blender « pièces CAO »


def editable_mesh(points: np.ndarray, tris: np.ndarray) -> tuple[trimesh.Trimesh, dict]:
    """Maillage GLB retouchable dans Blender : sommets SOUDÉS (les faces CAO voisines partagent leurs sommets),
    triangles dégénérés et doublons retirés. Aucune normale n'est écrite : le glTF ne garde qu'une normale par sommet
    et ne sait pas porter d'arêtes vives ; sans normales, les lecteurs ombrent chaque face à plat (exact pour les
    faces planes, facettes visibles sur les surfaces courbes), et Blender importe un maillage relié sur lequel un
    Biseau s'applique directement. Le lissage des surfaces courbes et le marquage des arêtes vives se font par angle
    dans Blender (l'étape Blender de l'application le fait avec le profil « pièces CAO »)."""
    mesh = trimesh.Trimesh(points, tris, process=False)
    n_raw = len(mesh.vertices)
    mesh.merge_vertices()
    mesh.update_faces(mesh.nondegenerate_faces())
    mesh.update_faces(mesh.unique_faces())
    mesh.remove_unreferenced_vertices()
    angles = mesh.face_adjacency_angles
    return mesh, {"sommets": int(len(mesh.vertices)), "sommets_avant_soudure": int(n_raw),
                  "aretes_vives": int((angles > np.radians(SHARP_ANGLE_DEG)).sum()),
                  "orientation_coherente": bool(mesh.is_winding_consistent)}


def _level_edges(cq, levels: list[float], tol: float):
    """Sélecteur CadQuery : arêtes horizontales situées à l'un des niveaux donnés (dos, face avant, dessus des
    reliefs) — contours, bords des trous et des creux, pieds des reliefs."""
    class LevelEdges(cq.Selector):
        def filter(self, objects):
            out = []
            for e in objects:
                bb = e.BoundingBox()
                if bb.zlen <= tol and any(abs(bb.zmin - z) <= tol for z in levels):
                    out.append(e)
            return out
    return LevelEdges()


def _edge_loops(edges: list, tol: float) -> list[list]:
    """Regroupe des arêtes en boucles connexes (sommets communs à `tol` près)."""
    def key(v):
        return tuple(round(c / max(tol, 1e-12)) for c in (v.X, v.Y, v.Z))
    parent = list(range(len(edges)))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    owner: dict = {}
    for i, e in enumerate(edges):
        for v in e.Vertices():
            k = key(v)
            if k in owner:
                parent[find(i)] = find(owner[k])
            else:
                owner[k] = i
    groups: dict[int, list] = {}
    for i, e in enumerate(edges):
        groups.setdefault(find(i), []).append(e)
    return list(groups.values())


def build_part(spec: PartSpec, edge_radius: float = 0.0, failures: list | None = None, cancel=None,
               notes: dict | None = None):
    """Solide de la pièce ; les opérations ratées sont ajoutées à `failures` (la pièce garde la géométrie obtenue
    avant l'opération ratée). Une extrusion impossible lève l'exception (la pièce n'existe pas). `notes` reçoit le
    détail de l'arrondi des arêtes (rayon demandé / effectif, arêtes concernées)."""
    import cadquery as cq
    failures = failures if failures is not None else []
    notes = notes if notes is not None else {}
    body = _solid(cq, spec.profile, spec.z0, spec.z1)
    top = spec.z1
    levels, heights = [spec.z0, spec.z1], [spec.z1 - spec.z0]
    for i, add in enumerate(spec.adds, 1):          # reliefs : fusionnés avant les découpes (traversées ensuite)
        _check_cancel(cancel)
        try:
            body = body.union(_solid(cq, add.profile, add.z0, add.z1)).clean()
            top = max(top, add.z1)
            levels.append(add.z1)
            heights.append(add.z1 - add.z0)
        except Exception as exc:
            failures.append(_failure(spec.name, "ajout", {"index": i, "profil": _describe(add.profile),
                                                          "z0": round(add.z0, 6), "z1": round(add.z1, 6)},
                                     exc, "pièce sans ce relief"))
    for i, cut in enumerate(spec.cuts, 1):
        _check_cancel(cancel)
        z0 = spec.z0 - (spec.z1 - spec.z0) if cut.z0 is None else cut.z0
        z1 = top + (spec.z1 - spec.z0) if cut.z1 is None else cut.z1
        try:
            body = body.cut(_solid(cq, cut.profile, z0, z1))
        except Exception as exc:
            failures.append(_failure(spec.name, "découpe", {"index": i, "profil": _describe(cut.profile),
                                                            "z0": round(z0, 6), "z1": round(z1, 6)},
                                     exc, "pièce sans cette découpe"))
    if edge_radius > 0:
        # congés sur les arêtes horizontales du dos, de la face avant et du dessus des reliefs ; rayon plafonné à
        # 45 % de la plus petite hauteur (épaisseur, relief, profondeur de creux) — le plafonnement est enregistré
        heights += [spec.z1 - c.z0 for c in spec.cuts if c.z0 is not None]
        r = min(edge_radius, 0.45 * min(heights))
        tol = 1e-6 * max(1.0, spec.z1 - spec.z0)
        sel = _level_edges(cq, levels, tol)
        n_edges = len(body.edges(sel).vals())
        notes["conge"] = {"rayon_demande": round(edge_radius, 6), "rayon": round(r, 6), "aretes": n_edges,
                          "niveaux": [round(z, 6) for z in levels],
                          "plafonne": r < edge_radius - 1e-12}
        try:
            body = body.edges(sel).fillet(r)
            notes["conge"].update(applique=True, aretes_arrondies=n_edges, boucles_refusees=0)
        except Exception as exc:
            # échec global (congés voisins qui se chevauchent…) : boucles d'arêtes ajoutées une à une, de la plus
            # longue à la plus courte ; une boucle n'est gardée qu'entière (congés réguliers), les refus sont signalés
            loops = _edge_loops(body.edges(sel).vals(), tol)
            kept, refused = [], []
            for loop in sorted(loops, key=lambda lp: -sum(e.Length() for e in lp)):
                _check_cancel(cancel)
                try:
                    body.newObject(kept + loop).fillet(r)
                    kept += loop
                except Exception:
                    c = cq.Compound.makeCompound(loop).Center()
                    refused.append({"aretes": len(loop), "centre": [round(c.x, 4), round(c.y, 4), round(c.z, 4)]})
            if kept:
                body = body.newObject(kept).fillet(r)
            notes["conge"].update(applique=bool(kept), aretes_arrondies=len(kept), boucles=len(loops),
                                  boucles_refusees=len(refused))
            failures.append(_failure(spec.name, "congé", {"rayon": round(r, 6), "aretes": n_edges,
                                                          "aretes_arrondies": len(kept), "boucles_refusees": refused,
                                                          "niveaux": "dos, face avant, dessus des reliefs"},
                                     exc, f"{len(kept)} arêtes sur {n_edges} arrondies, les autres restent vives"))
    try:
        valid = bool(body.val().isValid())
    except Exception as exc:
        valid, exc_v = False, exc
    else:
        exc_v = "solide invalide selon OpenCascade (BRepCheck)"
    if not valid:
        failures.append(_failure(spec.name, "validité", {}, exc_v, "solide conservé tel quel, à vérifier"))
    return body


def build_assembly(parts: list[PartSpec], out_dir: Path, *, edge_radius: float = 0.0,
                   tolerance: float = 0.0015, cancel=None, mesh_scale: float = 1.0) -> dict:
    """Écrit parts.step + parts.glb dans out_dir ; renvoie le rapport (pièces, faces, temps par étape, échecs,
    statut « complet » | « partiel »). Aucune pièce constructible → L3DError."""
    import cadquery as cq
    out_dir.mkdir(parents=True, exist_ok=True)
    T: dict[str, float] = {}
    t0 = time.perf_counter()
    failures: list[dict] = []
    built = []
    notes: dict[str, dict] = {}
    for p in parts:
        _check_cancel(cancel)
        try:
            notes[p.name] = {}
            built.append((p, build_part(p, edge_radius, failures, cancel, notes[p.name])))
        except Exception as exc:
            if getattr(exc, "category", None) == "CANCELLED":
                raise
            failures.append(_failure(p.name, "extrusion", {"profil": _describe(p.profile), "z0": round(p.z0, 6),
                                                            "z1": round(p.z1, 6)}, exc, "pièce absente"))
    if not built:
        from app.core.errors import ErrorCategory, L3DError
        raise L3DError(ErrorCategory.OUTPUT_FILE_MISSING, "Aucune pièce n'a pu être construite.",
                       cause="; ".join(f["message"] for f in failures[:3]))
    T["solides"] = round(time.perf_counter() - t0, 3)
    t0 = time.perf_counter()
    assy = cq.Assembly()
    for p, wp in built:
        assy.add(wp, name=p.name)
    step_path = out_dir / "parts.step"
    assy.save(str(step_path))
    T["export_step"] = round(time.perf_counter() - t0, 3)
    t0 = time.perf_counter()
    scene = trimesh.Scene()
    detail = []
    for p, wp in built:
        verts, tris = wp.val().tessellate(tolerance, 0.3)
        # mesh_scale : conversion du GLB seulement (ex. mm → m) ; le STEP garde les unités de construction
        mesh, mesh_info = editable_mesh(np.array([(v.x, v.y, v.z) for v in verts]) * mesh_scale, np.array(tris))
        mesh.metadata["name"] = p.name
        scene.add_geometry(mesh, node_name=p.name, geom_name=p.name)
        shape = wp.val()
        bb = shape.BoundingBox()
        c = shape.Center()
        detail.append({"name": p.name, "type": p.kind, "faces": int(len(mesh.faces)), **mesh_info,
                       "fermee": bool(mesh.is_watertight), "percages_poches": len(p.cuts),
                       **({"reliefs": len(p.adds)} if p.adds else {}), **notes.get(p.name, {}),
                       "decoupes_ratees": sum(1 for f in failures if f["piece"] == p.name
                                              and f["operation"] == "découpe"),
                       "valide": bool(shape.isValid()), "volume": round(float(shape.Volume()), 9),
                       "boite": [round(float(v), 9) for v in (bb.xmin, bb.ymin, bb.zmin, bb.xmax, bb.ymax, bb.zmax)],
                       "centre": [round(float(v), 9) for v in (c.x, c.y, c.z)]})
    glb_path = out_dir / "parts.glb"
    scene.export(glb_path, include_normals=False)       # voir editable_mesh : pas de normales, maillage soudé
    T["tessellation_glb"] = round(time.perf_counter() - t0, 3)
    return {"step": step_path, "glb": glb_path, "pieces": len(built),
            "faces_total": sum(d["faces"] for d in detail), "detail": detail, "timings_s": T,
            "statut": "partiel" if failures else "complet", "echecs": failures}


__all__ = ["build_assembly", "build_part", "Cut", "PartSpec", "Profile"]
