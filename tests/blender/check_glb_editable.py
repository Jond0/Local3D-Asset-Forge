"""Contrôle dans Blender (bpy requis) qu'un GLB « pièces CAO » est retouchable SANS nettoyage préalable :
    blender -b --factory-startup --python tests/blender/check_glb_editable.py -- <parts.glb> <sortie.json> [dossier_rendus]

Import glTF avec les réglages PAR DÉFAUT (aucune fusion de sommets demandée), puis, sans toucher au maillage :
- maillage relié : chaque arête a exactement deux faces (variété fermée), aucun sommet confondu ;
- modificateur Biseau (réglages par défaut, largeur adaptée à la taille) : il agit (faces ajoutées) et le résultat
  reste une variété fermée ;
- lissage par angle comme l'étape Blender de l'application (shade_smooth + set_sharp_from_angle 30°) : arêtes vives
  marquées, surfaces courbes lissées.
Rendus avant / après biseau si un dossier est donné."""
import json
import math
import sys

import bmesh
import bpy
from mathutils import Vector

args = sys.argv[sys.argv.index("--") + 1:]
glb, out_json = args[0], args[1]
shots = args[2] if len(args) > 2 else None
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=glb)                      # réglages par défaut
objs = [o for o in bpy.data.objects if o.type == "MESH"]
res = {"glb": glb, "objets": []}


def manifold(me) -> dict:
    bm = bmesh.new()
    bm.from_mesh(me)
    bad = sum(1 for e in bm.edges if len(e.link_faces) != 2)
    n_v = len(bm.verts)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-7)
    doubles = n_v - len(bm.verts)
    bm.free()
    return {"aretes_non_variete": bad, "sommets_confondus": doubles}


size = max(max(o.dimensions) for o in objs)
for o in objs:
    me = o.data
    before = {"sommets": len(me.vertices), "faces": len(me.polygons), **manifold(me)}
    mod = o.modifiers.new("Biseau", "BEVEL")
    mod.width = size * 0.02
    dg = bpy.context.evaluated_depsgraph_get()
    ev = o.evaluated_get(dg)
    tmp = bpy.data.meshes.new_from_object(ev)
    after = {"faces": len(tmp.polygons), **manifold(tmp)}
    bpy.data.meshes.remove(tmp)
    mod.use_clamp_overlap = False                              # seul réglage changé : largeur pleine
    ev = o.evaluated_get(bpy.context.evaluated_depsgraph_get())
    tmp = bpy.data.meshes.new_from_object(ev)
    free = {"faces": len(tmp.polygons), **manifold(tmp)}
    bpy.data.meshes.remove(tmp)
    mod.use_clamp_overlap = True
    res["objets"].append({"nom": o.name, "avant": before, "avec_biseau": after, "biseau_sans_limite": free,
                          "biseau_actif": after["faces"] > before["faces"],
                          "biseau_limite": mod.limit_method, "biseau_largeur": mod.width})

if shots:
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_WORKBENCH"
    scene.display.shading.light = "STUDIO"
    scene.display.shading.color_type = "MATERIAL"           # faces du biseau en rouge (matériau n° 2 du biseau)
    grey, red = bpy.data.materials.new("gris"), bpy.data.materials.new("biseau")
    grey.diffuse_color, red.diffuse_color = (0.75, 0.75, 0.78, 1), (0.85, 0.12, 0.1, 1)
    for o in objs:
        o.data.materials.clear()
        o.data.materials.append(grey)
        o.data.materials.append(red)
        o.modifiers["Biseau"].material = 1
    scene.render.resolution_x, scene.render.resolution_y = 900, 650
    scene.world = bpy.data.worlds.new("w")
    mn = Vector((min(min((o.matrix_world @ Vector(c))[i] for c in o.bound_box) for o in objs) for i in range(3)))
    mx = Vector((max(max((o.matrix_world @ Vector(c))[i] for c in o.bound_box) for o in objs) for i in range(3)))
    centre = (mn + mx) / 2
    cam_data = bpy.data.cameras.new("cam")
    cam_data.type = "PERSP"
    cam_data.lens = 50
    cam = bpy.data.objects.new("cam", cam_data)
    scene.collection.objects.link(cam)
    views = {"ensemble": (centre, Vector((0.55, -1.0, 0.45)), 1.7),
             "coin": (Vector((mx.x, mn.y, mx.z)) + Vector((-0.04, 0.03, -0.04)) * size,
                      Vector((0.9, -1.0, 0.7)), 0.07)}
    scene.camera = cam
    def render(name, view):
        target, direction, dist = views[view]
        cam.location = target + direction.normalized() * size * dist * 2.2
        cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
        scene.render.filepath = f"{shots}/{name}_{view}.png"
        bpy.ops.render.render(write_still=True)
    for view in views:
        for o in objs:
            o.modifiers["Biseau"].show_render = False
        render("biseau_avant", view)
        for o in objs:
            o.modifiers["Biseau"].show_render = True
        render("biseau_apres", view)
        for o in objs:
            o.modifiers["Biseau"].use_clamp_overlap = False
        render("biseau_sans_limite", view)
        for o in objs:
            o.modifiers["Biseau"].use_clamp_overlap = True

# lissage par angle (étape Blender de l'application) : marque les arêtes vives sur le maillage soudé
for o, r in zip(objs, res["objets"]):
    o.data.shade_smooth()
    o.data.set_sharp_from_angle(angle=math.radians(30))
    sharp = o.data.attributes.get("sharp_edge")
    r["aretes_vives_marquees"] = sum(1 for v in sharp.data if v.value) if sharp else 0
    r["aretes"] = len(o.data.edges)
if shots:
    render("biseau_apres_lissage_par_angle", "ensemble")
with open(out_json, "w", encoding="utf-8") as f:
    json.dump(res, f, indent=1, ensure_ascii=False)
print("RESULTAT " + json.dumps(res, ensure_ascii=False))
