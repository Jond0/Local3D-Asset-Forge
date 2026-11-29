"""Réparation légère d'un mesh IA (profil « Réparation organique IA »), sans remaillage.

Séquence (équivalent des outils Mesh → Clean Up de Blender, appliqués sur la copie CLEAN) :
  Merge by Distance (seuil relatif très faible) → Delete Loose → Dissolve Degenerate →
  suppression des petits éléments (fait en amont) → bouchage des petits trous → Recalculate Outside.
Les couleurs de sommets et les UV sont conservées (aucune reconstruction de la géométrie).
"""
import bmesh
import bpy


def metrics(obj):
    """Mesures topologiques du mesh (sert au rapport avant / après)."""
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    boundary = sum(1 for e in bm.edges if e.is_boundary)
    non_manifold = sum(1 for e in bm.edges if not e.is_manifold and not e.is_boundary and not e.is_wire)
    wire = sum(1 for e in bm.edges if e.is_wire)
    loose = sum(1 for v in bm.verts if not v.link_faces)
    degenerate = sum(1 for f in bm.faces if f.calc_area() < 1e-12)
    # îlots de faces
    seen, islands = set(), 0
    for f in bm.faces:
        if f.index in seen:
            continue
        islands += 1
        stack = [f]
        seen.add(f.index)
        while stack:
            cur = stack.pop()
            for e in cur.edges:
                for nf in e.link_faces:
                    if nf.index not in seen:
                        seen.add(nf.index)
                        stack.append(nf)
    out = {"vertices": len(bm.verts), "faces": len(bm.faces), "non_manifold_edges": non_manifold,
           "boundary_edges": boundary, "wire_edges": wire, "loose_vertices": loose,
           "degenerate_faces": degenerate, "islands": islands}
    bm.free()
    return out


def keep_copy(obj, name, collection_name, hidden=True):
    """Copie intacte (RAW, CLEAN…) rangée dans sa collection, masquée et exclue du rendu."""
    dup = obj.copy()
    dup.data = obj.data.copy()
    dup.modifiers.clear()
    dup.name = name
    dup.data.name = "ME_" + name[4:] if name.startswith("OBJ_") else name
    col = bpy.data.collections.get(collection_name) or bpy.data.collections.new(collection_name)
    if col.name not in bpy.context.scene.collection.children:
        bpy.context.scene.collection.children.link(col)
    col.objects.link(dup)
    dup.hide_render = hidden
    dup.hide_set(hidden)
    return dup


def repair(obj, merge_ratio, fill_max_sides, report, cut_non_manifold=False):
    largest = max(obj.dimensions) or 1.0
    before = metrics(obj)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    v0 = len(bm.verts)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=largest * merge_ratio)
    merged = v0 - len(bm.verts)
    wires = [e for e in bm.edges if e.is_wire]
    if wires:
        bmesh.ops.delete(bm, geom=wires, context="EDGES")
    loose = [v for v in bm.verts if not v.link_faces]
    if loose:
        bmesh.ops.delete(bm, geom=loose, context="VERTS")
    bmesh.ops.dissolve_degenerate(bm, dist=largest * merge_ratio, edges=bm.edges)
    cut = 0
    if cut_non_manifold:
        # Lambeaux / surfaces doubles : on retire les faces qui touchent une arête non-manifold,
        # puis le bouchage referme proprement les petites ouvertures créées.
        nm_edges = [e for e in bm.edges if not e.is_manifold and not e.is_boundary and not e.is_wire]
        faces = {f for e in nm_edges for f in e.link_faces}
        cut = len(faces)
        if faces:
            bmesh.ops.delete(bm, geom=list(faces), context="FACES")
            # les lambeaux détachés par la découpe deviennent des îlots minuscules : on les retire
            bm.faces.ensure_lookup_table()
            bm.faces.index_update()
            total, seen, tiny = len(bm.faces), set(), []
            for f in bm.faces:
                if f.index in seen:
                    continue
                island, stack = [f], [f]
                seen.add(f.index)
                while stack:
                    cur = stack.pop()
                    for e in cur.edges:
                        for nf in e.link_faces:
                            if nf.index not in seen:
                                seen.add(nf.index)
                                island.append(nf)
                                stack.append(nf)
                if len(island) < max(1, total * 0.002):
                    tiny.extend(island)
            if tiny:
                bmesh.ops.delete(bm, geom=tiny, context="FACES")
            loose = [v for v in bm.verts if not v.link_faces]
            if loose:
                bmesh.ops.delete(bm, geom=loose, context="VERTS")
            fill_max_sides = max(fill_max_sides or 0, 160)
    filled = 0
    if fill_max_sides:
        boundary = [e for e in bm.edges if e.is_boundary]
        if boundary:
            filled = len(bmesh.ops.holes_fill(bm, edges=boundary, sides=int(fill_max_sides))["faces"])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    after = metrics(obj)
    report["repair"] = {
        "merge_distance": round(largest * merge_ratio, 8), "merged_vertices": merged,
        "deleted_wire_edges": len(wires), "deleted_loose_vertices": len(loose), "filled_hole_faces": filled,
        "non_manifold_faces_cut": cut,
        "before": before, "after": after,
    }


def final_check(obj, remeshed, report):
    """Mesure du maillage final ; avertit si des défauts subsistent."""
    final = metrics(obj)
    report["topology_final"] = final
    if final["non_manifold_edges"] > 0:
        hint = ("augmentez la résolution voxel" if remeshed else
                "un remaillage voxel (sur la copie) peut les supprimer, au prix des détails les plus fins")
        report["warnings"].append(f"{final['non_manifold_edges']} arêtes non-manifold subsistent : {hint}.")
    if final["boundary_edges"] > 0:
        report["warnings"].append(f"{final['boundary_edges']} arêtes de bord : le maillage final a des trous.")
