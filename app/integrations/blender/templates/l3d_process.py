"""Opérations géométriques et de scène (Blender 5.2, bpy + bmesh). Non destructives par défaut :
la décimation reste un modificateur dans le .blend et n'est appliquée qu'au GLB exporté."""
import math
import os
from collections import deque
from pathlib import Path

import bmesh
import bpy
from mathutils import Matrix, Vector


def ensure_nodes(idblock):
    """Blender 5.x : les nœuds sont actifs par défaut ; `use_nodes` disparaîtra en 6.0."""
    if getattr(idblock, "node_tree", None) is None and hasattr(idblock, "use_nodes"):
        idblock.use_nodes = True
    return idblock.node_tree


def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.name = "SCN_asset"
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0


def _select_only(objs):
    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]


def import_mesh(path, slug, report):
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Mesh d'entrée introuvable : {path}")
    before = set(bpy.data.objects)
    if path.suffix.lower() in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=str(path))
    elif path.suffix.lower() == ".obj":
        bpy.ops.wm.obj_import(filepath=str(path))
    else:
        raise ValueError(f"Format non pris en charge : {path.suffix}")
    new = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in new if o.type == "MESH"]
    if not meshes:
        raise RuntimeError("Aucun mesh importé : le fichier est vide ou illisible pour Blender.")
    # Détache les parents (empties glTF) en conservant la transformation, puis supprime les non-mesh.
    for o in meshes:
        if o.parent:
            mw = o.matrix_world.copy()
            o.parent = None
            o.matrix_world = mw
    for o in new:
        if o.type != "MESH":
            bpy.data.objects.remove(o, do_unlink=True)
    if len(meshes) > 1:
        _select_only(meshes)
        bpy.ops.object.join()
        report["warnings"].append(f"{len(meshes)} objets importés ont été joints en un seul.")
    obj = bpy.context.view_layer.objects.active if len(meshes) > 1 else meshes[0]
    col = bpy.data.collections.new(f"COL_{slug}")
    bpy.context.scene.collection.children.link(col)
    for c in list(obj.users_collection):
        c.objects.unlink(obj)
    col.objects.link(obj)
    return obj


def mesh_stats(obj, evaluated=False):
    if evaluated:
        dg = bpy.context.evaluated_depsgraph_get()
        eo = obj.evaluated_get(dg)
        me = eo.to_mesh()
        tris = sum(len(p.vertices) - 2 for p in me.polygons)
        stats = {"vertices": len(me.vertices), "triangles": tris}
        eo.to_mesh_clear()
    else:
        me = obj.data
        stats = {"vertices": len(me.vertices), "triangles": sum(len(p.vertices) - 2 for p in me.polygons)}
    stats.update({
        "object": obj.name,
        "dimensions_m": [round(d, 4) for d in obj.dimensions],
        "color_attributes": [{"name": c.name, "domain": c.domain, "type": c.data_type}
                             for c in obj.data.color_attributes],
        "uv_layers": [uv.name for uv in obj.data.uv_layers],
        "materials": [m.name for m in obj.data.materials if m],
    })
    return stats


def rename(obj, slug):
    obj.name = f"OBJ_{slug}"
    obj.data.name = f"ME_{slug}"


def normalize(obj, target, normalize_size, report, upright_relief=False, yaw_deg=0.0):
    """Applique rotation/échelle, place l'origine au centre bas, pose l'objet au sol (z = 0).

    upright_relief : objet plat (relief, ornement) redressé, son axe le plus mince tourné vers -Y (caméra)."""
    obj.data.transform(obj.matrix_world)
    obj.matrix_world = Matrix.Identity(4)
    total = Matrix.Identity(4)      # transformation appliquée APRÈS import (réutilisée pour le maillage HD)
    if yaw_deg:                     # convention d'orientation propre au générateur (face vers −Y)
        yaw = Matrix.Rotation(math.radians(yaw_deg), 4, "Z")
        obj.data.transform(yaw)
        total = yaw @ total
    if upright_relief:
        co = [v.co for v in obj.data.vertices]
        size = [max(c[i] for c in co) - min(c[i] for c in co) for i in range(3)]
        thin_axis = size.index(min(size))
        rot = Matrix.Identity(4)
        if thin_axis == 2:      # couché (épaisseur selon Z) → debout face à -Y
            rot = Matrix.Rotation(math.radians(90), 4, "X")
        elif thin_axis == 0:    # épaisseur selon X → tourner autour de Z
            rot = Matrix.Rotation(math.radians(90), 4, "Z")
        obj.data.transform(rot)
        total = rot @ total
        report["orientation"] = {"upright_relief": True, "thin_axis_before": "XYZ"[thin_axis]}
    co = [v.co for v in obj.data.vertices]
    if not co:
        raise RuntimeError("Mesh vide après import.")
    mn = Vector((min(c.x for c in co), min(c.y for c in co), min(c.z for c in co)))
    mx = Vector((max(c.x for c in co), max(c.y for c in co), max(c.z for c in co)))
    size = mx - mn
    largest = max(size)
    scale = (target / largest) if (normalize_size and largest > 0) else 1.0
    pivot = Vector(((mn.x + mx.x) / 2, (mn.y + mx.y) / 2, mn.z))
    m = Matrix.Scale(scale, 4) @ Matrix.Translation(-pivot)
    obj.data.transform(m)
    obj.data.update()
    total = m @ total
    report["normalization"] = {"original_size": [round(s, 4) for s in size], "scale_factor": round(scale, 6),
                               "target_largest_dimension_m": target if normalize_size else None}
    return total


def import_highpoly(path, slug, transform, report):
    """Maillage haute définition (avant décimation) : même repère que l'objet de travail, caché, exclu
    de l'export ; sert de référence pour la cuisson du relief (normal map, hauteur)."""
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(path))
    new = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in new if o.type == "MESH"]
    for o in meshes:
        o.data.transform(o.matrix_world)
        o.matrix_world = Matrix.Identity(4)
    for o in new:
        if o.type != "MESH":
            bpy.data.objects.remove(o, do_unlink=True)
    if len(meshes) > 1:
        _select_only(meshes)
        bpy.ops.object.join()
    high = bpy.context.view_layer.objects.active if len(meshes) > 1 else meshes[0]
    high.data.transform(transform)
    high.data.update()
    high.name = f"OBJ_{slug}_HD"
    col = bpy.data.collections.new(f"COL_{slug}_HD")
    bpy.context.scene.collection.children.link(col)
    for c in list(high.users_collection):
        c.objects.unlink(high)
    col.objects.link(high)
    high.hide_render = True
    high.hide_set(True)
    report["highpoly"] = {"object": high.name, "faces": len(high.data.polygons)}
    return high


def remove_small_components(obj, ratio, report):
    """Supprime les îlots de faces dont la taille est < ratio × nombre total de faces."""
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    # L'import glTF découpe le maillage aux coutures UV / arêtes vives : sans ce recollage, des morceaux de
    # SURFACE seraient pris pour des fragments et supprimés (trous). Les UV (par coin) sont conservées.
    welded = len(bm.verts)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=(max(obj.dimensions) or 1.0) * 1e-6)
    welded -= len(bm.verts)
    bm.faces.ensure_lookup_table()
    bm.faces.index_update()
    total = len(bm.faces)
    seen, islands = set(), []
    for f in bm.faces:
        if f.index in seen:
            continue
        island, queue = [], deque([f])
        seen.add(f.index)
        while queue:
            cur = queue.popleft()
            island.append(cur)
            for e in cur.edges:
                for nf in e.link_faces:
                    if nf.index not in seen:
                        seen.add(nf.index)
                        queue.append(nf)
        islands.append(island)
    threshold = max(1, int(total * ratio))
    largest = max(len(i) for i in islands)
    doomed = [f for i in islands if len(i) < threshold and len(i) != largest for f in i]
    removed = sum(1 for i in islands if len(i) < threshold and len(i) != largest)
    if doomed:
        bmesh.ops.delete(bm, geom=doomed, context="FACES")
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    report["components"] = {"before": len(islands), "removed": removed, "faces_removed": len(doomed),
                            "threshold_faces": threshold, "welded_seam_vertices": welded}


def recalc_normals(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()


def shade(obj, auto_smooth, angle_deg):
    me = obj.data
    if hasattr(me, "shade_smooth"):
        me.shade_smooth()
    else:
        for p in me.polygons:
            p.use_smooth = True
    if auto_smooth and hasattr(me, "set_sharp_from_angle"):
        me.set_sharp_from_angle(angle=math.radians(angle_deg))


def add_decimation(obj, target_tris, report):
    tris = sum(len(p.vertices) - 2 for p in obj.data.polygons)
    if not target_tris or tris <= target_tris:
        report["decimation"] = {"applied": False, "triangles": tris, "target": target_tris}
        return
    mod = obj.modifiers.new("L3D_Decimate", "DECIMATE")
    mod.decimate_type = "COLLAPSE"
    mod.ratio = max(0.01, target_tris / tris)
    mod.use_collapse_triangulate = True
    report["decimation"] = {"applied": True, "modifier": mod.name, "ratio": round(mod.ratio, 4),
                            "triangles_before": tris, "target": target_tris,
                            "note": "Modificateur non appliqué dans le .blend ; appliqué au GLB exporté."}


def apply_modifier(obj, name):
    if name in obj.modifiers:
        _select_only([obj])
        bpy.ops.object.modifier_apply(modifier=name)


def preview_scene(obj, slug, ground):
    scene = bpy.context.scene
    col = bpy.data.collections.new("COL_preview")
    scene.collection.children.link(col)
    dims = obj.dimensions
    radius = max(dims) * 0.5 or 0.5
    center = Vector((0, 0, dims.z / 2))
    cam = bpy.data.objects.new(f"CAM_preview_{slug}", bpy.data.cameras.new(f"CAM_preview_{slug}"))
    cam.data.lens = 50
    col.objects.link(cam)
    direction = Vector((0.55, -1.0, 0.45)).normalized()
    cam.location = center + direction * radius * 4.2
    cam.rotation_euler = (center - cam.location).to_track_quat("-Z", "Y").to_euler()
    scene.camera = cam
    for name, loc, energy, size in (("LGT_key_preview", (2.5, -2.5, 3.0), 600, 2.0),
                                    ("LGT_fill_preview", (-3.0, -1.5, 1.5), 200, 3.0),
                                    ("LGT_rim_preview", (0.0, 3.0, 2.5), 350, 1.5)):
        light = bpy.data.objects.new(name, bpy.data.lights.new(name, "AREA"))
        light.data.energy = energy * max(radius * 2, 0.2) ** 2
        light.data.size = size * max(radius * 2, 0.2)
        light.location = Vector(loc) * max(radius * 2, 0.2) + Vector((0, 0, center.z))
        light.rotation_euler = (center - light.location).to_track_quat("-Z", "Y").to_euler()
        col.objects.link(light)
    if ground:
        bpy.ops.mesh.primitive_plane_add(size=max(radius * 12, 2.0), location=(0, 0, 0))
        plane = bpy.context.active_object
        plane.name = "OBJ_ground_preview"
        for c in list(plane.users_collection):
            c.objects.unlink(plane)
        col.objects.link(plane)
        mat = bpy.data.materials.new("MAT_ground_preview")
        bsdf = ensure_nodes(mat).nodes.get("Principled BSDF")
        if bsdf:
            bsdf.inputs["Base Color"].default_value = (0.18, 0.18, 0.18, 1)
            bsdf.inputs["Roughness"].default_value = 0.8
        plane.data.materials.append(mat)
    world = bpy.data.worlds.new("WRL_preview")
    bg = ensure_nodes(world).nodes.get("Background")
    if bg:
        bg.inputs["Color"].default_value = (0.05, 0.05, 0.055, 1)
        bg.inputs["Strength"].default_value = 1.0
    scene.world = world
    scene.render.engine = "BLENDER_EEVEE"
    scene.view_settings.view_transform = "AgX"


def render_preview(path, resolution):
    scene = bpy.context.scene
    scene.render.resolution_x = scene.render.resolution_y = int(resolution)
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = str(Path(path).resolve())
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.render.render(write_still=True)
    if not Path(path).exists():
        raise RuntimeError(f"Le rendu d'aperçu n'a pas été écrit : {path}")


def save_blend(path):
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.stem + ".tmp.blend")
    bpy.ops.wm.save_as_mainfile(filepath=str(tmp), relative_remap=True, compress=True)
    os.replace(tmp, path)
    tmp1 = Path(str(tmp) + "1")  # fichier de sauvegarde .blend1 éventuel
    if tmp1.exists():
        tmp1.unlink()


def export_glb(obj, path, report):
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    _select_only([obj])
    base = dict(filepath=str(path), export_format="GLB", use_selection=True, export_apply=True, export_yup=True)
    attempts = [dict(export_vertex_color="ACTIVE"), dict(export_colors=True), {}]
    last = None
    for extra in attempts:
        try:
            bpy.ops.export_scene.gltf(**base, **extra)
            return {"path": str(path), "size_kb": round(path.stat().st_size / 1024, 1), "options": extra}
        except TypeError as exc:   # option inconnue dans cette version de l'exporteur
            last = exc
    raise RuntimeError(f"Export GLB impossible : {last}")
