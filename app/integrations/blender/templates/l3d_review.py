"""Comparaison RAW / CLEAN (phase 2) : analyse avant / après, nettoyage conservateur opération par opération,
aperçus comparables, RAW exporté dans le même repère que le CLEAN. N'utilise que bpy, bmesh et la stdlib.

Repère : toutes les mesures et tolérances sont calculées dans le repère de PRÉSENTATION (après normalisation :
plus grande dimension = échelle cible, objet posé au sol), le même pour RAW et CLEAN. Cette normalisation est une
mise en forme pour la comparaison et le travail dans Blender, pas une mesure physique.
"""
import json
import math
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector

import l3d_process
import l3d_repair


# ---- analyse ------------------------------------------------------------------------------------------------------
def _coincident_vertices(me):
    """Sommets à positions identiques (diagnostic seulement : ce n'est pas une autorisation de souder)."""
    seen, dup = set(), 0
    for v in me.vertices:
        key = (round(v.co.x, 9), round(v.co.y, 9), round(v.co.z, 9))
        if key in seen:
            dup += 1
        else:
            seen.add(key)
    return dup


def components(me):
    """Composants (îlots de faces) : taille, fermé ou non, boîte. « interne » = fermé et entièrement dans la boîte du
    plus grand composant (indice de cavité possible ; nature non déterminée)."""
    import bmesh as _bm
    bm = _bm.new()
    bm.from_mesh(me)
    bm.faces.ensure_lookup_table()
    seen, comps = set(), []
    for f in bm.faces:
        if f.index in seen:
            continue
        stack, faces = [f], []
        seen.add(f.index)
        while stack:
            x = stack.pop()
            faces.append(x)
            for e in x.edges:
                for nf in e.link_faces:
                    if nf.index not in seen:
                        seen.add(nf.index)
                        stack.append(nf)
        verts = {v for x in faces for v in x.verts}
        co = [v.co for v in verts]
        closed = all(len(e.link_faces) == 2 for x in faces for e in x.edges)
        comps.append({"faces": len(faces), "closed": closed,
                      "lo": [min(c[i] for c in co) for i in range(3)], "hi": [max(c[i] for c in co) for i in range(3)]})
    bm.free()
    if not comps:
        return {"count": 0, "internal_closed": 0, "internal_faces": []}
    main = max(comps, key=lambda c: c["faces"])
    internal = [c for c in comps if c is not main and c["closed"]
                and all(main["lo"][i] <= c["lo"][i] and c["hi"][i] <= main["hi"][i] for i in range(3))]
    return {"count": len(comps), "internal_closed": len(internal),
            "internal_faces": sorted((c["faces"] for c in internal), reverse=True)}


def identity_check(raw, clean):
    """CLEAN comparé au RAW dans le même repère de présentation : positions, faces, orientation des faces, attributs.
    Le GLB CLEAN réexporté n'est pas comparé octet par octet (export différent) ; c'est l'empreinte du RAW source
    qui est contrôlée par l'application."""
    a, b = raw.data, clean.data
    out = {"frame": "présentation (même transformation)", "binary_glb_identity": "non mesurée (non exigée)"}
    same_v = len(a.vertices) == len(b.vertices)
    out["same_vertex_positions"] = same_v and all((va.co - vb.co).length <= 1e-9
                                                  for va, vb in zip(a.vertices, b.vertices))
    same_f = len(a.polygons) == len(b.polygons) and all(tuple(pa.vertices) == tuple(pb.vertices)
                                                         for pa, pb in zip(a.polygons, b.polygons))
    out["same_faces"] = same_f
    out["same_face_orientation"] = same_f and all(pa.normal.dot(pb.normal) > 0 for pa, pb in zip(a.polygons, b.polygons))
    skip = {"material_index"}   # lié au matériau de présentation, déclaré à part
    na = {x.name for x in a.attributes if not x.name.startswith(".")} - skip
    nb = {x.name for x in b.attributes if not x.name.startswith(".")} - skip
    out["attributes_only_raw"], out["attributes_only_clean"] = sorted(na - nb), sorted(nb - na)
    out["same_attributes"] = na == nb and [u.name for u in a.uv_layers] == [u.name for u in b.uv_layers]
    out["same_smooth_flags"] = len(a.polygons) == len(b.polygons) and all(
        pa.use_smooth == pb.use_smooth for pa, pb in zip(a.polygons, b.polygons))
    out["materials"] = {"raw": [m.name for m in a.materials if m], "clean": [m.name for m in b.materials if m]}
    out["identical"] = all(out[k] for k in ("same_vertex_positions", "same_faces", "same_face_orientation",
                                            "same_attributes", "same_smooth_flags"))
    out["note"] = ("matériau : le CLEAN reçoit le matériau neutre de présentation (attribut material_index et "
                   "emplacements de matériau) ; non compté dans « identical »")
    return out


def analyse(obj, evaluated=False):
    """Diagnostic (ne modifie rien) : sommets, faces, composants, bords ouverts, arêtes à plus de deux faces,
    éléments dégénérés, géométrie sans faces, sommets superposés, UV et attributs ; sur le maillage tel qu'exporté
    si evaluated."""
    target, tmp = obj, None
    if evaluated and obj.modifiers:
        dg = bpy.context.evaluated_depsgraph_get()
        tmp = bpy.data.objects.new("TMP_eval", bpy.data.meshes.new_from_object(obj.evaluated_get(dg)))
        target = tmp
    out = l3d_repair.metrics(target)
    me = target.data
    out["edges_over_2_faces"] = out["non_manifold_edges"]   # catégorie distincte des bords ouverts
    out["coincident_vertices"] = _coincident_vertices(me)
    out["uv_layers"] = [uv.name for uv in me.uv_layers]
    out["color_attributes"] = [c.name for c in me.color_attributes]
    out["attributes"] = sorted(a.name for a in me.attributes if not a.name.startswith((".", "position")))
    out["components_detail"] = components(me)
    if tmp is not None:
        bpy.data.objects.remove(tmp, do_unlink=True)
        bpy.data.meshes.remove(me)
    bpy.context.view_layer.update()
    out["dimensions_m"] = [round(d, 5) for d in obj.dimensions]
    return out


def _counts(bm):
    """Mesures rapides entre deux opérations (sans les composants)."""
    return {"vertices": len(bm.verts), "edges": len(bm.edges), "faces": len(bm.faces),
            "loose_vertices": sum(1 for v in bm.verts if not v.link_faces),
            "wire_edges": sum(1 for e in bm.edges if e.is_wire),
            "boundary_edges": sum(1 for e in bm.edges if e.is_boundary),
            "edges_over_2_faces": sum(1 for e in bm.edges if len(e.link_faces) > 2)}


def _key(co):
    return (round(co.x, 7), round(co.y, 7), round(co.z, 7))


def defect_keys(bm):
    """Défauts repérés par la POSITION de leurs sommets (pas des compteurs globaux) : une baisse du total ne peut
    pas masquer l'apparition d'un défaut à un autre endroit."""
    out = {"boundary_edges": set(), "edges_over_2_faces": set(), "wire_edges": set(), "loose_vertices": set()}
    for e in bm.edges:
        n = len(e.link_faces)
        if n == 1:
            cat = "boundary_edges"
        elif n > 2:
            cat = "edges_over_2_faces"
        elif n == 0:
            cat = "wire_edges"
        else:
            continue
        out[cat].add(frozenset((_key(e.verts[0].co), _key(e.verts[1].co))))
    out["loose_vertices"] = {_key(v.co) for v in bm.verts if not v.link_faces}
    return out


def largest_dimension(obj):
    """Plus grande dimension calculée sur les sommets (obj.dimensions peut rester celle d'avant la normalisation
    tant que Blender n'a pas mis la scène à jour : constaté, 1,89 m au lieu de 1 m)."""
    co = [obj.matrix_world @ v.co for v in obj.data.vertices]
    if not co:
        return 1.0
    return max(max(c[i] for c in co) - min(c[i] for c in co) for i in range(3)) or 1.0


# ---- nettoyage conservateur ---------------------------------------------------------------------------------------
def run_operation(bm, ops, report, name, enabled, explicit, params, fn):
    """Une opération contrôlée. Défauts repérés par position avant / après ; opération automatique (non explicite)
    qui en crée : ANNULÉE (état d'avant restauré) ; opération explicite : gardée et signalée. Renvoie le bmesh
    courant (le même, ou la copie d'avant si annulation)."""
    if not enabled:
        ops.append({"op": name, "requested": False, "executed": False, "status": "ignorée",
                    "reason": "non demandée (désactivée)", "explicit": explicit, "params": params, "changed": False,
                    "warning": None})
        return bm
    snapshot = bm.copy()
    keys0, before = defect_keys(bm), _counts(bm)
    extra = fn(bm) or {}
    keys1, after = defect_keys(bm), _counts(bm)
    new = {cat: len(keys1[cat] - keys0[cat]) for cat in keys1}
    new = {cat: n for cat, n in new.items() if n}
    entry = {"op": name, "requested": True, "explicit": explicit, "params": params, "before": before,
             "after": after, "new_defects": new, "warning": None, **extra}
    if new and not explicit:
        bm.free()
        bm = snapshot
        what = ", ".join(f"{n} {c}" for c, n in new.items())
        warning = (f"{name} : opération annulée, elle aurait créé des défauts ({what}). Le mesh reste tel quel "
                   "pour cette opération.")
        entry.update(status="annulée", executed=False, changed=False, reason="aurait créé des défauts : " + what,
                     warning=warning)
        report["warnings"].append(warning)
    else:
        snapshot.free()
        changed = before != after or bool(extra.get("flipped_faces"))
        entry.update(status="exécutée" if changed else "exécutée — aucun changement", executed=True, changed=changed)
        if new:
            what = ", ".join(f"{n} {c}" for c, n in new.items())
            entry["status"] = "exécutée — défauts introduits"
            entry["warning"] = (f"{name} (explicite) : défauts introduits ({what}). Version à examiner ; elle n'est "
                                "jamais validée automatiquement.")
            report["warnings"].append(entry["warning"])
    ops.append(entry)
    return bm


DEFAULT_OPTIONS = {"delete_loose": True, "dissolve_degenerate": False, "merge": False, "merge_ratio": 1e-6,
                   "reorient_normals": False}


def conservative_clean(obj, options, report):
    """Nettoyage conservateur, opération par opération, chacune contrôlée.

    Par défaut : seule la suppression de la géométrie SANS faces (arêtes et sommets isolés) ; elle ne touche aucune
    face. Opérations explicites (désactivées par défaut) : fusion des sommets proches, dissolution des éléments
    dégénérés, réorientation des faces. Contrôle : défauts repérés par position avant / après chaque opération ;
    une opération automatique qui en crée est ANNULÉE ; une opération explicite est gardée mais signalée (jamais
    validée automatiquement). Un CLEAN identique au RAW est un résultat valide."""
    opts = {**DEFAULT_OPTIONS, **{k: v for k, v in options.items() if v is not None}}
    largest = largest_dimension(obj)
    dist = largest * float(opts["merge_ratio"])
    ops = []
    bm = bmesh.new()
    bm.from_mesh(obj.data)

    def attempt(name, enabled, explicit, params, fn):
        nonlocal bm
        bm = run_operation(bm, ops, report, name, enabled, explicit, params, fn)

    attempt("merge_by_distance", opts["merge"], True,
            {"relative_tolerance": opts["merge_ratio"], "reference_dimension_m": round(largest, 6), "distance_m": dist,
             "frame": "présentation (après normalisation)"},
            lambda b: bmesh.ops.remove_doubles(b, verts=b.verts, dist=dist) and None)
    attempt("dissolve_degenerate", opts["dissolve_degenerate"], True, {"distance_m": dist},
            lambda b: bmesh.ops.dissolve_degenerate(b, dist=dist, edges=b.edges) and None)

    def delete_loose(b):
        wires = [e for e in b.edges if e.is_wire]
        if wires:
            bmesh.ops.delete(b, geom=wires, context="EDGES")
        loose = [v for v in b.verts if not v.link_faces]
        if loose:
            bmesh.ops.delete(b, geom=loose, context="VERTS")
    attempt("delete_loose", opts["delete_loose"], False, {"what": "arêtes et sommets sans face (aucune face touchée)"},
            delete_loose)

    def reorient(b):
        before = [f.normal.copy() for f in b.faces]
        bmesh.ops.recalc_face_normals(b, faces=b.faces)
        return {"flipped_faces": sum(1 for f, n in zip(b.faces, before) if f.normal.dot(n) < 0)}
    attempt("reorient_normals", opts["reorient_normals"], True,
            {"what": "retourne des faces pour une orientation cohérente vers l'extérieur ; aucun sommet déplacé"},
            reorient)
    if any(o.get("changed") for o in ops):
        attrs0 = {x.name for x in obj.data.attributes if not x.name.startswith(".")}
        bm.to_mesh(obj.data)
        obj.data.update()
        lost = sorted(attrs0 - {x.name for x in obj.data.attributes if not x.name.startswith(".")})
        if lost:
            report["warnings"].append("Attributs perdus lors de la réécriture du maillage modifié : " + ", ".join(lost))
            report["attributes_lost"] = lost
    # aucun changement : le maillage n'est pas réécrit (aucun attribut perdu, CLEAN = RAW)
    bm.free()
    report["operations"] = ops
    report["normals"] = {
        "normals_update": "normales de rendu recalculées par Blender après toute modification (aucun effet sur "
                          "l'orientation des faces)",
        "reorientation": next((f"{o.get('flipped_faces', 0)} faces retournées" for o in ops
                               if o["op"] == "reorient_normals" and o["status"] != "ignorée"), "désactivée")}
    report["conservative_clean"] = {"options": opts, "reference_dimension_m": round(largest, 6),
                                    "merge_distance_m": dist, "changed": any(o.get("changed") for o in ops)}


def findings(after, operations):
    """Constats de fin, précis (défaut, catégorie, modifié ou non, limite du diagnostic) ; aucune suggestion de
    traitement destructif dans le résultat. Les pistes avancées sont rendues à part."""
    touched = {o["op"] for o in operations if o.get("changed")}
    msgs, advanced = [], []
    if after.get("boundary_edges"):
        msgs.append(f"{after['boundary_edges']} arêtes de bord (catégorie : bords ouverts) — non modifiées par le "
                    "nettoyage conservateur. Limite : le compte ne dit pas si une ouverture est voulue (surface "
                    "ouverte, trou traversant) ou accidentelle."
                    + (f" {after['coincident_vertices']} sommets sont superposés : une partie de ces bords peut être "
                       "des coutures (sommets dupliqués à l'import), pas des trous." if after.get("coincident_vertices")
                       else ""))
    if after.get("edges_over_2_faces"):
        msgs.append(f"{after['edges_over_2_faces']} arêtes partagées par plus de deux faces (catégorie : "
                    "non-manifold) — " + ("présentes après les opérations explicites appliquées"
                                          if touched & {"merge_by_distance", "dissolve_degenerate"}
                                          else "non modifiées") + ". Limite : peut correspondre à des surfaces "
                    "distinctes qui se touchent.")
        advanced.append("Arêtes à plus de deux faces : "
                        + ("un remaillage sur une copie peut être essayé" if "merge_by_distance" in touched else
                           "une fusion explicite ou un remaillage sur une copie peuvent être essayés")
                        + " dans une NOUVELLE version, avec comparaison ; non appliqué ici.")
    if after.get("degenerate_faces"):
        msgs.append(f"{after['degenerate_faces']} faces dégénérées (aire quasi nulle) — "
                    + ("dissolution explicite appliquée" if "dissolve_degenerate" in touched else "non modifiées")
                    + ". Limite : seuil d'aire fixe, sans jugement visuel.")
    internal = (after.get("components_detail") or {}).get("internal_closed")
    if internal:
        sizes = ", ".join(str(n) for n in after["components_detail"]["internal_faces"][:8])
        msgs.append(f"{internal} composants fermés situés à l'intérieur du composant principal ({sizes} faces) — "
                    "nature indéterminée : cavités possibles ou artefacts. Non supprimés, non réorientés.")
    if after.get("coincident_vertices"):
        msgs.append(f"{after['coincident_vertices']} sommets à positions identiques — non soudés (aucune soudure "
                    "automatique). Limite : peut être voulu (coutures UV, arêtes vives, pièces distinctes).")
    return msgs, advanced


# ---- organisation du .blend ---------------------------------------------------------------------------------------
def organise(raw, clean, slug, version, info):
    """RAW (masqué) et CLEAN (visible) nommés, chacun dans sa collection, alignés (même transformation),
    avec leur provenance en propriétés personnalisées."""
    for obj, kind in ((raw, "RAW"), (clean, "CLEAN")):
        name = f"OBJ_{slug}_{kind}" + (f"_{version}" if kind == "CLEAN" else "")
        obj.name = name
        obj.data.name = "ME_" + name[4:]
        col_name = f"COL_{slug}_{kind}"
        col = bpy.data.collections.get(col_name) or bpy.data.collections.new(col_name)
        if col.name not in bpy.context.scene.collection.children:
            bpy.context.scene.collection.children.link(col)
        for c in list(obj.users_collection):
            c.objects.unlink(obj)
        col.objects.link(obj)
        obj["l3d_kind"] = kind
        obj["l3d_info"] = json.dumps(info, ensure_ascii=False)
    raw.hide_set(True)
    raw.hide_render = True
    clean.hide_set(False)
    clean.hide_render = False
    # collections vides laissées par l'import (COL_<slug>)
    for col in list(bpy.data.collections):
        if col.name.startswith(f"COL_{slug}") and not col.objects and not col.children:
            bpy.data.collections.remove(col)


# ---- aperçus comparables ------------------------------------------------------------------------------------------
def _grey_material():
    mat = bpy.data.materials.get("MAT_l3d_controle_gris") or bpy.data.materials.new("MAT_l3d_controle_gris")
    bsdf = l3d_process.ensure_nodes(mat).nodes.get("Principled BSDF")
    if bsdf:
        bsdf.inputs["Base Color"].default_value = (0.6, 0.6, 0.6, 1)
        bsdf.inputs["Roughness"].default_value = 0.6
        bsdf.inputs["Metallic"].default_value = 0.0
    return mat


def comparable_previews(raw, clean, paths, resolution, report):
    """Même caméra standard (trois-quarts), mêmes lumières, même matériau gris (override de calque), mêmes réglages
    de rendu pour RAW puis CLEAN. La caméra est cadrée sur l'union des deux boîtes : aucun recadrage par version.
    Ce n'est PAS la caméra de la photo de référence."""
    scene = bpy.context.scene
    pts = [o.matrix_world @ Vector(c) for o in (raw, clean) for c in o.bound_box]
    lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
    hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
    center, radius = (lo + hi) / 2, max(hi - lo) * 0.5 or 0.5
    cam = bpy.data.objects.new("CAM_controle", bpy.data.cameras.new("CAM_controle"))
    cam.data.lens = 50
    scene.collection.objects.link(cam)
    direction = Vector((0.55, -1.0, 0.45)).normalized()
    cam.location = center + direction * radius * 4.2
    cam.rotation_euler = (center - cam.location).to_track_quat("-Z", "Y").to_euler()
    lights = []
    for name, rot, energy in (("LGT_controle_cle", (50, 0, -40), 3.0), ("LGT_controle_fill", (60, 0, 140), 1.2)):
        light = bpy.data.objects.new(name, bpy.data.lights.new(name, "SUN"))
        light.data.energy = energy
        light.rotation_euler = [math.radians(a) for a in rot]
        scene.collection.objects.link(light)
        lights.append(light)
    prev = {"camera": scene.camera, "engine": scene.render.engine, "override": scene.view_layers[0].material_override,
            "transform": scene.view_settings.view_transform, "world": scene.world,
            "vis": {o.name: (o.hide_render, o.hide_get()) for o in scene.objects}}
    scene.camera = cam
    scene.render.engine = "BLENDER_EEVEE"
    scene.view_settings.view_transform = "Standard"
    scene.view_layers[0].material_override = _grey_material()
    world = bpy.data.worlds.new("WRL_controle")
    bg = l3d_process.ensure_nodes(world).nodes.get("Background")
    if bg:
        bg.inputs["Color"].default_value = (0.05, 0.055, 0.06, 1)
        bg.inputs["Strength"].default_value = 0.4
    scene.world = world
    done = {}
    try:
        for key, shown in (("raw", raw), ("clean", clean)):
            if not paths.get(key):
                continue
            for o in scene.objects:
                if o.type == "MESH":
                    o.hide_render = o is not shown
            try:
                l3d_process.render_preview(paths[key], resolution)
                done[key] = paths[key]
            except Exception as exc:   # aperçu facultatif : signalé, ne fait pas échouer le traitement
                report["warnings"].append(f"Aperçu de contrôle {key.upper()} non produit : {exc}")
    finally:
        for o in scene.objects:
            if o.name in prev["vis"]:
                o.hide_render = prev["vis"][o.name][0]
        scene.camera, scene.render.engine = prev["camera"], prev["engine"]
        scene.view_layers[0].material_override = prev["override"]
        scene.view_settings.view_transform = prev["transform"]
        scene.world = prev["world"]
        for o in [cam, *lights]:
            bpy.data.objects.remove(o, do_unlink=True)
        bpy.data.worlds.remove(world)
    report["control_previews"] = {"files": done, "camera": "standard trois-quarts (0.55, -1, 0.45), objectif 50 mm, "
                                  "cadrée sur l'union RAW + CLEAN", "material": "gris neutre identique (override)",
                                  "engine": "EEVEE", "resolution": resolution,
                                  "note": "caméra standard, pas celle de la photo de référence"}


def export_raw_view(raw, path, report):
    """RAW dans le repère de présentation (même transformation que le CLEAN) pour la comparaison dans le viewer."""
    hidden = raw.hide_get()
    raw.hide_set(False)
    try:
        report["raw_view_export"] = l3d_process.export_glb(raw, path, report)
    finally:
        raw.hide_set(hidden)


def transform_record(norm_matrix, report):
    """Transformation de présentation appliquée (identique pour RAW et CLEAN), lisible et réutilisable."""
    n = report.get("normalization", {})
    report["presentation_transform"] = {
        "matrix_row_major": [[round(v, 9) for v in row] for row in norm_matrix],
        "original_size": n.get("original_size"), "scale_factor": n.get("scale_factor"),
        "target_largest_dimension_m": n.get("target_largest_dimension_m"),
        "note": "mise en forme de présentation (plus grande dimension = échelle cible, posé au sol), pas une mesure "
                "physique ; appliquée une seule fois, au RAW importé ; RAW et CLEAN la partagent",
    }


def path_or_none(p):
    return str(Path(p).resolve()) if p else None
