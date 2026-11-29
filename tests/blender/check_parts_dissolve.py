"""Passe « faces planes en polygones » de l'étape Blender pièces CAO (l3d_parts.dissolve_planar), dans Blender :
    blender -b --factory-startup --python tests/blender/check_parts_dissolve.py -- <parts.glb> <sortie.json>
Import par défaut → dissolution limitée (1°) → lissage par angle (30°) → Biseau LIBRE (sans « éviter les
chevauchements ») : moins de polygones, arêtes vives marquées, largeur obtenue = largeur demandée, variété fermée."""
import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
import mathutils

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "app" / "integrations" / "blender" / "templates"))
import l3d_parts  # noqa: E402
import l3d_process  # noqa: E402

glb, out = sys.argv[sys.argv.index("--") + 1:]
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.import_scene.gltf(filepath=glb)
o = next(x for x in bpy.data.objects if x.type == "MESH")
me = o.data
size = max(o.dimensions)


def free_bevel(obj) -> dict:
    """Biseau libre (largeur 1 % de la taille) évalué sans l'appliquer : faces, variété, décalages obtenus."""
    m = obj.data
    v0 = {tuple(round(c, 6) for c in v.co) for v in m.vertices}
    kd = mathutils.kdtree.KDTree(len(m.vertices))
    for i, v in enumerate(m.vertices):
        kd.insert(v.co, i)
    kd.balance()
    mod = obj.modifiers.new("Biseau", "BEVEL")
    mod.width = size * 0.01
    mod.use_clamp_overlap = False
    ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    m2 = bpy.data.meshes.new_from_object(ev)
    bm = bmesh.new()
    bm.from_mesh(m2)
    bad = sum(1 for e in bm.edges if len(e.link_faces) != 2)
    bm.free()
    d = sorted(kd.find(v.co)[2] / size for v in m2.vertices if tuple(round(c, 6) for c in v.co) not in v0)
    obj.modifiers.remove(mod)
    n = len(m2.polygons)
    bpy.data.meshes.remove(m2)
    return {"faces": n, "non_variete": bad, "largeur_demandee": 0.01,
            "decalage_median": d[len(d) // 2] if d else 0.0, "decalage_max": d[-1] if d else 0.0,
            "decalages_sup_2x": sum(1 for x in d if x > 0.02)}


res = {"biseau_libre_triangles": free_bevel(o), "dissolution": l3d_parts.dissolve_planar(o, 1.0)}
l3d_process.shade(o, True, 30.0)
sharp = me.attributes.get("sharp_edge")
res["aretes_vives"] = sum(1 for v in sharp.data if v.value) if sharp else 0
res["biseau_libre"] = free_bevel(o)
json.dump(res, open(out, "w", encoding="utf-8"), indent=1)
print("RESULTAT " + json.dumps(res))
