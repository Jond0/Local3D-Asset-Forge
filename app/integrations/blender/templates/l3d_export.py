"""Conversion d'un GLB vers un autre format (Blender headless, textures copiées / embarquées).

    blender --background --factory-startup --python l3d_export.py -- --in <src.glb> --out <cible.ext>
Formats : .gltf (fichiers séparés), .obj (+ .mtl + textures), .fbx (textures embarquées), .usdz, .stl, .ply.
"""
import json
import sys
import traceback
from pathlib import Path

import bpy


def main():
    argv = sys.argv[sys.argv.index("--") + 1:]
    src = Path(argv[argv.index("--in") + 1])
    out = Path(argv[argv.index("--out") + 1])
    geometry_only = "--geometry-only" in argv
    out.parent.mkdir(parents=True, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(src))
    meshes = [o for o in bpy.context.scene.objects if o.type == "MESH"]
    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes:
        o.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    for o in list(bpy.context.scene.objects):          # jamais de caméra ni de lumière
        if o.type in ("CAMERA", "LIGHT"):
            bpy.data.objects.remove(o, do_unlink=True)
    if geometry_only:                                    # géométrie seule : ni matériaux, ni textures, ni couleurs
        for o in meshes:
            o.data.materials.clear()
            for ca in list(o.data.color_attributes):
                o.data.color_attributes.remove(ca)
        for img in list(bpy.data.images):
            bpy.data.images.remove(img)
    ext = out.suffix.lower()
    if ext in (".obj", ".fbx") and not geometry_only:
        # Les textures du GLB sont empaquetées : on les écrit à côté du fichier pour que l'export les retrouve.
        tex_dir = out.parent if ext == ".obj" else out.parent / f"{out.stem}_textures"
        tex_dir.mkdir(parents=True, exist_ok=True)
        for img in bpy.data.images:
            if img.packed_file is None or img.size[0] == 0:
                continue
            name = "".join(c if c.isalnum() or c in "-_" else "_" for c in img.name) or "texture"
            target = tex_dir / f"{name}.png"
            img.filepath_raw = str(target)
            img.file_format = "PNG"
            img.save()
            img.unpack(method="REMOVE") if img.packed_file else None
            img.filepath = str(target)
    if ext == ".glb":
        bpy.ops.export_scene.gltf(filepath=str(out), export_format="GLB", use_selection=True,
                                  export_materials="NONE" if geometry_only else "EXPORT")
    elif ext == ".gltf":
        bpy.ops.export_scene.gltf(filepath=str(out), export_format="GLTF_SEPARATE", use_selection=True)
    elif ext == ".obj":
        bpy.ops.wm.obj_export(filepath=str(out), export_selected_objects=True, export_materials=not geometry_only,
                              path_mode="COPY", export_colors=not geometry_only)
    elif ext == ".fbx":
        bpy.ops.export_scene.fbx(filepath=str(out), use_selection=True, path_mode="COPY", embed_textures=True)
    elif ext in (".usdz", ".usd", ".usdc"):
        try:
            bpy.ops.wm.usd_export(filepath=str(out), selected_objects_only=True, export_textures=True)
        except TypeError:   # Blender 5.x : option renommée / gérée automatiquement pour .usdz
            bpy.ops.wm.usd_export(filepath=str(out), selected_objects_only=True)
    elif ext == ".stl":
        bpy.ops.wm.stl_export(filepath=str(out), export_selected_objects=True)
    elif ext == ".ply":
        bpy.ops.wm.ply_export(filepath=str(out), export_selected_objects=True, export_colors="SRGB")
    else:
        raise ValueError(f"Format non pris en charge : {ext}")
    print("L3D_EXPORT " + json.dumps({"status": "ok", "out": str(out), "size": out.stat().st_size}), flush=True)


try:
    main()
except Exception as exc:  # noqa: BLE001
    print("L3D_EXPORT " + json.dumps({"status": "failed", "error": str(exc), "traceback": traceback.format_exc()}),
          flush=True)
    sys.exit(1)
