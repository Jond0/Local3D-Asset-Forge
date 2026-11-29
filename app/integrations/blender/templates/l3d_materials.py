"""Matériau Cycles/Eevee lisible : sources (couleur de sommets / textures / constantes) → NG_PBR_<asset>
→ Material Output. Le matériau importé n'est jamais détruit (conservé avec un fake user)."""
from pathlib import Path

import bpy

from l3d_process import ensure_nodes

GROUP_INPUTS = [
    ("Base Color", "NodeSocketColor", (0.8, 0.8, 0.8, 1.0)),
    ("Roughness", "NodeSocketFloat", 0.5),
    ("Metallic", "NodeSocketFloat", 0.0),
    ("Specular IOR Level", "NodeSocketFloat", 0.5),
    ("Alpha", "NodeSocketFloat", 1.0),
    ("Normal", "NodeSocketVector", None),
    ("Emission Color", "NodeSocketColor", (0.0, 0.0, 0.0, 1.0)),
    ("Emission Strength", "NodeSocketFloat", 0.0),
]


def _node_group(name, link_normal):
    ng = bpy.data.node_groups.new(name, "ShaderNodeTree")
    for sock_name, sock_type, default in GROUP_INPUTS:
        s = ng.interface.new_socket(sock_name, in_out="INPUT", socket_type=sock_type)
        if default is not None and hasattr(s, "default_value"):
            s.default_value = default
        if sock_name == "Normal":
            s.hide_value = True
    ng.interface.new_socket("BSDF", in_out="OUTPUT", socket_type="NodeSocketShader")
    gin = ng.nodes.new("NodeGroupInput")
    gin.location = (-500, 0)
    gout = ng.nodes.new("NodeGroupOutput")
    gout.location = (400, 0)
    bsdf = ng.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.name = bsdf.label = "Principled BSDF"
    for sock_name, _, _ in GROUP_INPUTS:
        if sock_name == "Normal" and not link_normal:
            continue  # non relié : un vecteur nul casserait l'ombrage
        ng.links.new(gin.outputs[sock_name], bsdf.inputs[sock_name])
    ng.links.new(bsdf.outputs["BSDF"], gout.inputs["BSDF"])
    return ng


def _trace_image(socket):
    """Remonte un lien jusqu'à une Image Texture (via Normal Map / Separate Color éventuels)."""
    if not socket.is_linked:
        return None, None
    link = socket.links[0]
    node = link.from_node
    if node.type == "TEX_IMAGE":
        return node.image, None
    if node.type == "NORMAL_MAP" and node.inputs["Color"].is_linked:
        return _trace_image(node.inputs["Color"])[0], None
    if node.type in ("SEPRGB", "SEPARATE_COLOR") and node.inputs[0].is_linked:
        return _trace_image(node.inputs[0])[0], link.from_socket.name
    return None, None


def _extract_from_original(original):
    """Cartes du matériau importé (glTF) : base color, metallic/roughness, normal, emission, alpha."""
    found = {}
    if not original or not original.node_tree:
        return found
    bsdf = next((n for n in original.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
    if not bsdf:
        return found
    for key, sock in (("base_color", "Base Color"), ("roughness", "Roughness"), ("metallic", "Metallic"),
                      ("normal", "Normal"), ("emission", "Emission Color"), ("opacity", "Alpha")):
        if sock in bsdf.inputs:
            img, channel = _trace_image(bsdf.inputs[sock])
            if img:
                found[key] = {"image": img, "channel": channel}
    return found


def _save_image(img, textures_dir, name):
    if not textures_dir:
        return None
    path = Path(textures_dir) / f"{name}.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        copy = img.copy()
        copy.filepath_raw = str(path)
        copy.file_format = "PNG"
        copy.save()
        bpy.data.images.remove(copy)
        return str(path)
    except Exception:
        return None


def build(obj, spec, slug, textures_dir, report):
    original = obj.data.materials[0] if obj.data.materials else None
    extracted = _extract_from_original(original) if spec.get("source_color") == "texture" else {}
    maps = dict(spec.get("maps", {}))
    link_normal = "normal" in maps or "normal" in extracted

    ng = _node_group(spec["node_group_name"], link_normal)
    mat = bpy.data.materials.new(spec["material_name"])
    nt = ensure_nodes(mat)
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (500, 0)
    grp = nt.nodes.new("ShaderNodeGroup")
    grp.node_tree = ng
    grp.name = grp.label = spec["node_group_name"]
    grp.location = (150, 0)
    nt.links.new(grp.outputs["BSDF"], out.inputs["Surface"])
    grp.inputs["Base Color"].default_value = (*spec.get("base_color_value", [0.8, 0.8, 0.8]), 1.0)
    grp.inputs["Roughness"].default_value = spec.get("roughness", 0.5)
    grp.inputs["Metallic"].default_value = spec.get("metallic", 0.0)
    grp.inputs["Specular IOR Level"].default_value = spec.get("specular_ior_level", 0.5)

    connected, y = [], 300

    def image_node(img, label, colorspace):
        nonlocal y
        node = nt.nodes.new("ShaderNodeTexImage")
        node.image = img
        node.name = node.label = label
        img.name = label
        img.colorspace_settings.name = colorspace
        node.location = (-450, y)
        y -= 280
        return node

    source = spec.get("source_color")
    if source == "vertex_color":
        attr_name = spec.get("vertex_color_attribute") or ""
        names = [c.name for c in obj.data.color_attributes]
        if attr_name not in names and names:
            attr_name = names[0]
        if attr_name:
            va = nt.nodes.new("ShaderNodeVertexColor")
            va.layer_name = attr_name
            va.name = va.label = f"ATTR_{slug}_Color"
            va.location = (-300, 200)
            nt.links.new(va.outputs["Color"], grp.inputs["Base Color"])
            connected.append(f"Base Color ← Color Attribute « {attr_name} »")
        else:
            report["warnings"].append("Aucun attribut de couleur trouvé : couleur constante utilisée.")

    for key, info in extracted.items():
        if key in maps:
            continue
        img = info["image"]
        label = f"TEX_{slug}_{key.title().replace('_', '')}"
        cs = "sRGB" if key in ("base_color", "emission") else "Non-Color"
        node = image_node(img, label, cs)
        saved = _save_image(img, textures_dir, label)
        if key == "normal":
            nm = nt.nodes.new("ShaderNodeNormalMap")
            nm.location = (-150, y + 280)
            nt.links.new(node.outputs["Color"], nm.inputs["Color"])
            nt.links.new(nm.outputs["Normal"], grp.inputs["Normal"])
        elif key in ("roughness", "metallic"):
            sep = nt.nodes.new("ShaderNodeSeparateColor")
            sep.location = (-150, y + 280)
            nt.links.new(node.outputs["Color"], sep.inputs["Color"])
            nt.links.new(sep.outputs["Green" if key == "roughness" else "Blue"],
                         grp.inputs["Roughness" if key == "roughness" else "Metallic"])
        elif key == "opacity":
            nt.links.new(node.outputs["Alpha"], grp.inputs["Alpha"])
        elif key == "emission":
            nt.links.new(node.outputs["Color"], grp.inputs["Emission Color"])
            grp.inputs["Emission Strength"].default_value = 1.0
        else:
            nt.links.new(node.outputs["Color"], grp.inputs["Base Color"])
            if spec.get("alpha_mode") != "OPAQUE":
                nt.links.new(node.outputs["Alpha"], grp.inputs["Alpha"])
        connected.append(f"{key} ← {label}" + (f" (extrait : {saved})" if saved else ""))

    for key, m in maps.items():
        img = bpy.data.images.load(m["path"], check_existing=True)
        node = image_node(img, m["image_name"], m["colorspace"])
        if key == "normal":
            nm = nt.nodes.new("ShaderNodeNormalMap")
            nm.location = (-150, y + 280)
            nt.links.new(node.outputs["Color"], nm.inputs["Color"])
            nt.links.new(nm.outputs["Normal"], grp.inputs["Normal"])
        elif key == "height" and spec.get("displacement_scale"):
            # vrai displacement au rendu (Cycles) : hauteur cuite depuis le maillage détaillé, 0,5 = surface
            disp = nt.nodes.new("ShaderNodeDisplacement")
            disp.name = disp.label = f"DISP_{slug}"
            disp.location = (250, -250)
            disp.inputs["Midlevel"].default_value = 0.5
            disp.inputs["Scale"].default_value = spec["displacement_scale"]
            nt.links.new(node.outputs["Color"], disp.inputs["Height"])
            nt.links.new(disp.outputs["Displacement"], out.inputs["Displacement"])
            if hasattr(mat, "displacement_method"):
                # BUMP par défaut : relief d'ombrage sans déformer la géométrie (aucune fissure aux coutures UV).
                # BOTH (vrai displacement) seulement à la demande : exige des UV avec peu de coutures (retopologie).
                mat.displacement_method = "BOTH" if spec.get("true_displacement") else "BUMP"
        elif key == "height":
            bump = nt.nodes.new("ShaderNodeBump")
            bump.location = (-150, y + 280)
            nt.links.new(node.outputs["Color"], bump.inputs["Height"])
            nt.links.new(bump.outputs["Normal"], grp.inputs["Normal"])
        else:
            nt.links.new(node.outputs["Color"], grp.inputs[m["socket"]])
        connected.append(f"{key} ← {m['image_name']}")

    if spec.get("alpha_mode") == "BLEND" and hasattr(mat, "surface_render_method"):
        mat.surface_render_method = "BLENDED"

    if original and spec.get("keep_original_material", True):
        original.name = f"ORIG_{slug}_{original.name}"
        original.use_fake_user = True
    obj.data.materials.clear()
    obj.data.materials.append(mat)
    return {"name": mat.name, "node_group": ng.name, "source_color": source, "connections": connected,
            "original_material_kept": original.name if original else None,
            "roughness": spec.get("roughness"), "metallic": spec.get("metallic"),
            "pbr_maps": sorted(set(maps) | set(extracted))}
