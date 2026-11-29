"""Projection de l'image source sur la face avant (détails nets de la photo d'origine).

L'objet regarde la caméra (−Y). Un jeu d'UV « UV_SOURCE » est calculé par projection orthographique
avant, calée sur la boîte de l'objet dans l'image préparée (canal alpha), puis ajustable :
décalage X / Y, échelle, angle de couverture, intensité. La couleur finale est cuite sur les UV
principales : mélange (photo sur les faces tournées vers l'avant, texture générée ailleurs).
"""
import math
from pathlib import Path

import bpy
import numpy as np


def _alpha_bbox(img):
    """Boîte de l'objet dans l'image (coordonnées normalisées 0–1, origine en bas à gauche)."""
    w, h = img.size
    px = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(px)
    a = px[3::4].reshape(h, w)
    ys, xs = np.nonzero(a > 0.5)
    if len(xs) == 0:
        return 0.0, 0.0, 1.0, 1.0
    return xs.min() / w, ys.min() / h, (xs.max() + 1) / w, (ys.max() + 1) / h


def _source_uvs(obj, img, offset_x, offset_y, scale):
    me = obj.data
    co = np.empty(len(me.vertices) * 3, dtype=np.float32)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    xmin, xmax = co[:, 0].min(), co[:, 0].max()
    zmin, zmax = co[:, 2].min(), co[:, 2].max()
    bx0, by0, bx1, by1 = _alpha_bbox(img)
    u = bx0 + (co[:, 0] - xmin) / max(xmax - xmin, 1e-9) * (bx1 - bx0)
    v = by0 + (co[:, 2] - zmin) / max(zmax - zmin, 1e-9) * (by1 - by0)
    cu, cv = (bx0 + bx1) / 2, (by0 + by1) / 2
    u = cu + (u - cu) * scale + offset_x
    v = cv + (v - cv) * scale + offset_y
    layer = me.uv_layers.get("UV_SOURCE") or me.uv_layers.new(name="UV_SOURCE")
    loop_v = np.empty(len(me.loops), dtype=np.int32)
    me.loops.foreach_get("vertex_index", loop_v)
    uv = np.stack([u[loop_v], v[loop_v]], axis=1).astype(np.float32).ravel()
    layer.data.foreach_set("uv", uv)
    return {"image_bbox": [round(float(x), 4) for x in (bx0, by0, bx1, by1)]}


def project_source(obj, mat, slug, image_path, params, textures_dir, size, report):
    nt = mat.node_tree
    grp = next(n for n in nt.nodes if n.type == "GROUP")
    out = next(n for n in nt.nodes if n.type == "OUTPUT_MATERIAL")
    if not grp.inputs["Base Color"].is_linked:
        report["warnings"].append("Projection de l'image : aucune couleur source à mélanger.")
        return
    main_uv = obj.data.uv_layers[0].name
    src_img = bpy.data.images.load(str(image_path), check_existing=True)
    src_img.colorspace_settings.name = "sRGB"
    info = _source_uvs(obj, src_img, params.get("proj_offset_x", 0.0), params.get("proj_offset_y", 0.0),
                       params.get("proj_scale", 1.0))
    obj.data.uv_layers[main_uv].active = True
    obj.data.uv_layers[main_uv].active_render = True

    base_socket = grp.inputs["Base Color"].links[0].from_socket
    tmp = []

    def node(kind):
        n = nt.nodes.new(kind)
        tmp.append(n)
        return n

    uvn = node("ShaderNodeUVMap"); uvn.uv_map = "UV_SOURCE"
    tex = node("ShaderNodeTexImage"); tex.image = src_img; tex.extension = "CLIP"
    nt.links.new(uvn.outputs["UV"], tex.inputs["Vector"])
    geo = node("ShaderNodeNewGeometry")
    dot = node("ShaderNodeVectorMath"); dot.operation = "DOT_PRODUCT"
    dot.inputs[1].default_value = (0.0, -1.0, 0.0)
    nt.links.new(geo.outputs["Normal"], dot.inputs[0])
    facing = node("ShaderNodeMapRange")
    facing.inputs["From Min"].default_value = math.cos(math.radians(params.get("proj_angle", 60.0)))
    facing.inputs["From Max"].default_value = 1.0
    facing.clamp = True
    nt.links.new(dot.outputs["Value"], facing.inputs["Value"])
    m1 = node("ShaderNodeMath"); m1.operation = "MULTIPLY"
    nt.links.new(facing.outputs["Result"], m1.inputs[0])
    nt.links.new(tex.outputs["Alpha"], m1.inputs[1])
    m2 = node("ShaderNodeMath"); m2.operation = "MULTIPLY"; m2.use_clamp = True
    nt.links.new(m1.outputs["Value"], m2.inputs[0])
    m2.inputs[1].default_value = params.get("proj_strength", 1.0)
    mix = node("ShaderNodeMix"); mix.data_type = "RGBA"
    nt.links.new(m2.outputs["Value"], mix.inputs["Factor"])
    nt.links.new(base_socket, mix.inputs[6])
    nt.links.new(tex.outputs["Color"], mix.inputs[7])
    emit = node("ShaderNodeEmission")
    nt.links.new(mix.outputs[2], emit.inputs["Color"])

    surface_link = out.inputs["Surface"].links[0].from_socket
    disp_link = out.inputs["Displacement"].links[0].from_socket if out.inputs["Displacement"].is_linked else None
    if disp_link:
        nt.links.remove(out.inputs["Displacement"].links[0])
    subdiv = [m for m in obj.modifiers if m.type == "SUBSURF"]
    for m in subdiv:
        m.show_render = False
    nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])

    target = bpy.data.images.new(f"TEX_{slug}_BaseColorProjected", width=size, height=size, alpha=False)
    target.colorspace_settings.name = "sRGB"
    tnode = nt.nodes.new("ShaderNodeTexImage")
    tnode.image = target
    tnode.name = tnode.label = target.name
    tnode.location = (-450, 500)
    nt.nodes.active = tnode
    scene = bpy.context.scene
    engine = scene.render.engine
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 1
    scene.render.bake.use_selected_to_active = False
    scene.render.bake.margin = 8
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.bake(type="EMIT")
    path = Path(textures_dir) / f"{slug}_basecolor_projected.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    target.filepath_raw = str(path)
    target.file_format = "PNG"
    target.save()
    scene.render.engine = engine

    # matériau final : la couleur projetée remplace la couleur d'origine (nœud d'origine conservé, déconnecté)
    nt.links.new(surface_link, out.inputs["Surface"])
    if disp_link:
        nt.links.new(disp_link, out.inputs["Displacement"])
    for m in subdiv:
        m.show_render = True
    for n in tmp:
        nt.nodes.remove(n)
    nt.links.new(tnode.outputs["Color"], grp.inputs["Base Color"])
    obj.data.uv_layers.remove(obj.data.uv_layers["UV_SOURCE"])
    report["source_projection"] = {**info, "image": Path(image_path).name, "texture": path.name,
                                   **{k: v for k, v in params.items() if k.startswith("proj_")}}
