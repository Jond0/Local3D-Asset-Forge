"""Pièces séparées (générateur CAO) : un objet Blender par pièce, sans fusion ni remaillage.

Les pièces CAO sont déjà propres : on les place (échelle cible, origine du groupe au centre bas, au sol), on
ombre avec arêtes vives (lissage seulement sous l'angle choisi), on donne à chacune un matériau éditable, puis
aperçu, .blend et GLB (toutes les pièces, séparées). N'utilise que bpy + stdlib.
"""
import math
from pathlib import Path
from types import SimpleNamespace

import bpy
from mathutils import Matrix, Vector

import l3d_process


def import_parts(path, slug, report):
    before = set(bpy.data.objects)
    bpy.ops.import_scene.gltf(filepath=str(path))
    new = [o for o in bpy.data.objects if o not in before]
    meshes = [o for o in new if o.type == "MESH"]
    if not meshes:
        raise RuntimeError("Aucune pièce importée : le fichier est vide ou illisible pour Blender.")
    for o in meshes:   # détache des empties glTF en conservant la position
        if o.parent:
            mw = o.matrix_world.copy()
            o.parent = None
            o.matrix_world = mw
    for o in new:
        if o.type != "MESH":
            bpy.data.objects.remove(o, do_unlink=True)
    col = bpy.data.collections.new(f"COL_{slug}")
    bpy.context.scene.collection.children.link(col)
    used = set()
    for o in sorted(meshes, key=lambda x: x.name):
        base = "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in o.name.split(".")[0]) or "piece"
        name, i = f"OBJ_{slug}_{base}", 2
        while name in used:
            name, i = f"OBJ_{slug}_{base}_{i}", i + 1
        used.add(name)
        o.name, o.data.name = name, name.replace("OBJ_", "ME_", 1)
        for c in list(o.users_collection):
            c.objects.unlink(o)
        col.objects.link(o)
    report["parts"] = {"count": len(meshes), "names": sorted(used)}
    return meshes


def normalize_group(parts, target, yaw_deg, report):
    """Échelle et position communes à toutes les pièces (l'assemblage reste cohérent)."""
    for o in parts:
        o.data.transform(o.matrix_world)
        o.matrix_world = Matrix.Identity(4)
        if yaw_deg:
            o.data.transform(Matrix.Rotation(math.radians(yaw_deg), 4, "Z"))
    co = [v.co for o in parts for v in o.data.vertices]
    mn = Vector((min(c.x for c in co), min(c.y for c in co), min(c.z for c in co)))
    mx = Vector((max(c.x for c in co), max(c.y for c in co), max(c.z for c in co)))
    size = mx - mn
    scale = target / max(size) if max(size) > 0 else 1.0
    pivot = Vector(((mn.x + mx.x) / 2, (mn.y + mx.y) / 2, mn.z))
    m = Matrix.Scale(scale, 4) @ Matrix.Translation(-pivot)
    for o in parts:
        o.data.transform(m)
        o.data.update()
    report["normalization"] = {"original_size": [round(s, 4) for s in size], "scale_factor": round(scale, 6),
                               "final_size": [round(s * scale, 4) for s in size]}
    return size * scale


def dissolve_planar(obj, angle_deg):
    """Nettoyage léger : les triangles coplanaires (écart < angle_deg) sont regroupés en polygones (Dissolution
    limitée) ; surfaces courbes et arêtes vives inchangées (leurs angles dépassent le seuil). Un Biseau manuel n'est
    alors plus bridé par les diagonales des faces planes triangulées."""
    import bmesh
    me = obj.data
    before = len(me.polygons)
    bm = bmesh.new()
    bm.from_mesh(me)
    bmesh.ops.dissolve_limit(bm, angle_limit=math.radians(angle_deg), use_dissolve_boundaries=False,
                             verts=bm.verts, edges=bm.edges)
    bm.to_mesh(me)
    bm.free()
    me.update()
    return {"objet": obj.name, "faces_avant": before, "faces_apres": len(me.polygons), "angle_deg": angle_deg}


def part_material(obj, index):
    """Un matériau par pièce (teinte douce distincte) : pièces reconnaissables, chacune éditable séparément."""
    import colorsys
    name = obj.name.replace("OBJ_", "MAT_", 1)
    mat = bpy.data.materials.new(name)
    tree = l3d_process.ensure_nodes(mat)
    bsdf = tree.nodes.get("Principled BSDF")
    r, g, b = colorsys.hsv_to_rgb((index * 0.618) % 1.0, 0.55, 0.72) if index else (0.62, 0.63, 0.66)
    if bsdf:
        bsdf.inputs["Base Color"].default_value = (r, g, b, 1)
        bsdf.inputs["Roughness"].default_value = 0.45
    mat.diffuse_color = (r, g, b, 1)   # même teinte dans la vue 3D « Solid »
    return mat


def export_parts(parts, path):
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.object.select_all(action="DESELECT")
    for o in parts:
        o.select_set(True)
    bpy.context.view_layer.objects.active = parts[0]
    bpy.ops.export_scene.gltf(filepath=str(path), export_format="GLB", use_selection=True, export_apply=True,
                              export_yup=True)
    return {"path": str(path), "size_kb": round(path.stat().st_size / 1024, 1), "objects": len(parts)}


def run(job, report, step):
    profile, slug, out = job["profile"], job["asset_slug"], job["output"]
    step(report, "import_parts")
    parts = import_parts(job["input"]["mesh_path"], slug, report)
    step(report, "normalize_group")
    size = normalize_group(parts, profile.get("target_scale_meters", 1.0), float(job["input"].get("yaw_deg", 0.0)),
                           report)
    dissolve = float(profile.get("planar_dissolve_deg", 0.0))
    if dissolve > 0:
        step(report, "planar_dissolve")
        report["planar_dissolve"] = [dissolve_planar(o, dissolve) for o in parts]
    step(report, "shading_sharp_edges")
    angle = float(profile.get("auto_smooth_angle_deg", 30.0))
    for o in parts:   # arêtes vives : seules les faces à moins de `angle` sont lissées (cylindres, arrondis)
        l3d_process.shade(o, True, angle)
    step(report, "material")
    big_first = sorted(parts, key=lambda o: -len(o.data.polygons) * max(o.dimensions))
    for i, o in enumerate(big_first):   # la plus grande pièce (coque) reste grise
        o.data.materials.clear()
        o.data.materials.append(part_material(o, i))
    report["material"] = {"per_part": True, "note": "un matériau Principled BSDF éditable par pièce"}
    if profile.get("create_preview_scene", True) and job.get("mode", "full") == "full":
        step(report, "preview_scene")
        l3d_process.preview_scene(SimpleNamespace(dimensions=size), slug, profile.get("create_ground_plane", False))
        if profile.get("render_preview", True) and out.get("preview_path"):
            step(report, "render_preview")
            l3d_process.render_preview(out["preview_path"], job.get("preview_resolution", 768))
            report["preview"] = out["preview_path"]
    step(report, "save_blend")
    l3d_process.save_blend(out["blend_path"])
    report["blend"] = out["blend_path"]
    step(report, "export_glb")
    report["export"] = export_parts(parts, out["glb_path"])
    tris = sum(sum(len(p.vertices) - 2 for p in o.data.polygons) for o in parts)
    report["output"] = {"objects": len(parts), "triangles": tris}
    report["status"] = "completed"
