"""Remaillage, UV et cuisson de textures (Blender 5.2, Cycles).

Principe « high-poly → low-poly » :
  1. le mesh IA d'origine est dupliqué en OBJ_<asset>_highpoly (collection COL_<asset>_source, exclue du rendu
     et de l'export) — il n'est jamais modifié ;
  2. le mesh de travail est remaillé (voxel ou quads QuadriFlow), lissé, ses trous bouchés ;
  3. il reçoit des UV (Smart UV Project) si demandé ou si la cuisson l'exige ;
  4. la couleur (couleurs de sommets ou texture) et le relief du high-poly sont cuits en textures sur le
     low-poly : basecolor.png (sRGB) et normal.png (Non-Color, espace tangent).
Sans cuisson, les couleurs de sommets sont transférées du high-poly (modificateur Data Transfer appliqué).
"""
import math
import time
from pathlib import Path

import bmesh
import bpy


def _select_only(objs, active):
    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = active


def tri_count(obj):
    return sum(len(p.vertices) - 2 for p in obj.data.polygons)


def keep_highpoly(obj, slug):
    """Copie intacte du mesh d'origine, masquée et exclue du rendu (référence pour la cuisson)."""
    high = obj.copy()
    high.data = obj.data.copy()
    high.name = f"OBJ_{slug}_highpoly"
    high.data.name = f"ME_{slug}_highpoly"
    col = bpy.data.collections.new(f"COL_{slug}_source")
    bpy.context.scene.collection.children.link(col)
    col.objects.link(high)
    high.hide_render = True
    return high, col


def fill_holes(obj, max_sides, report):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    edges = [e for e in bm.edges if e.is_boundary]
    res = bmesh.ops.holes_fill(bm, edges=edges, sides=max_sides) if edges else {"faces": []}
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    report["fill_holes"] = {"boundary_edges": len(edges), "faces_added": len(res["faces"])}


_QF_ENFANT = '''
import sys, numpy as np, bpy
from mathutils import Matrix
src, dst, cible, echelle = sys.argv[-4], sys.argv[-3], int(sys.argv[-2]), float(sys.argv[-1])
d = np.load(src)
me = bpy.data.meshes.new("QF")
me.vertices.add(len(d["co"]) // 3)
me.vertices.foreach_set("co", d["co"])
me.loops.add(len(d["lv"]))
me.loops.foreach_set("vertex_index", d["lv"])
me.polygons.add(len(d["lt"]))
me.polygons.foreach_set("loop_start", d["ls"])
me.update(calc_edges=True)
me.transform(Matrix.Scale(echelle, 4))
ob = bpy.data.objects.new("QF", me)
bpy.context.scene.collection.objects.link(ob)
bpy.context.view_layer.objects.active = ob
ob.select_set(True)
res = bpy.ops.object.quadriflow_remesh(target_faces=cible, use_mesh_symmetry=False, use_preserve_sharp=True,
                                       use_preserve_boundary=True, seed=0)
if "FINISHED" not in res:
    print("L3D_QF CANCELLED")
    sys.exit(0)
me = ob.data
me.transform(Matrix.Scale(1.0 / echelle, 4))
co = np.empty(len(me.vertices) * 3, np.float32); me.vertices.foreach_get("co", co)
lv = np.empty(len(me.loops), np.int32); me.loops.foreach_get("vertex_index", lv)
ls = np.empty(len(me.polygons), np.int32); me.polygons.foreach_get("loop_start", ls)
lt = np.empty(len(me.polygons), np.int32); me.polygons.foreach_get("loop_total", lt)
np.savez(dst, co=co, lv=lv, ls=ls, lt=lt)
print("L3D_QF OK")
'''


QF_ECHELLES = (100.0, 61.8, 161.8)


def _quadriflow_isole(obj, target_faces, largest, timeout_s):
    """QuadriFlow dans des Blender séparés, avec délai : un opérateur ne peut pas être interrompu depuis le script,
    et QuadriFlow ne termine parfois jamais. Le maillage est agrandi pendant le calcul : QuadriFlow refuse
    (CANCELLED, sans exception) toute arête < 1e-4 en absolu, et le voxel en produit sur un objet de 1 m.
    Mesuré (2026-11-02, fenêtre 400 k faces) : ×100, ×50, ×200 → 15–19 s ; ×101 → ne termine pas. Le blocage dépend
    donc de l'échelle exacte : trois échelles en parallèle, la première qui aboutit gagne, les autres sont arrêtées.
    Renvoie (réussi, cause de l'échec)."""
    import subprocess
    import tempfile

    import numpy as np
    me = obj.data
    co = np.empty(len(me.vertices) * 3, np.float32)
    me.vertices.foreach_get("co", co)
    lv = np.empty(len(me.loops), np.int32)
    me.loops.foreach_get("vertex_index", lv)
    ls = np.empty(len(me.polygons), np.int32)
    me.polygons.foreach_get("loop_start", ls)
    lt = np.empty(len(me.polygons), np.int32)
    me.polygons.foreach_get("loop_total", lt)
    with tempfile.TemporaryDirectory(prefix="l3d_qf_") as tmp:
        src, script = Path(tmp) / "in.npz", Path(tmp) / "qf.py"
        np.savez(src, co=co, lv=lv, ls=ls, lt=lt)
        script.write_text(_QF_ENFANT, encoding="utf-8")
        procs = []
        for i, k in enumerate(QF_ECHELLES):
            dst, log = Path(tmp) / f"out{i}.npz", Path(tmp) / f"log{i}.txt"
            cmd = [bpy.app.binary_path, "--background", "--factory-startup", "--python", str(script), "--",
                   str(src), str(dst), str(target_faces), str(max(1.0, k / largest))]
            fh = open(log, "w", encoding="utf-8")
            procs.append((subprocess.Popen(cmd, stdout=fh, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)), dst, log, fh))
        gagnant, refus = None, 0
        fin = time.monotonic() + timeout_s
        while gagnant is None and time.monotonic() < fin and refus < len(procs):
            time.sleep(0.5)
            refus = 0
            for p, dst, log, fh in procs:
                if p.poll() is None:
                    continue
                fh.flush()
                sortie = log.read_text(encoding="utf-8", errors="replace")
                if "L3D_QF OK" in sortie and dst.exists():
                    gagnant = dst
                    break
                refus += 1
        for p, _, _, fh in procs:
            if p.poll() is None:
                p.kill()
                p.wait()
            fh.close()
        if gagnant is None:
            return False, (f"pas de résultat en {int(timeout_s)} s" if refus < len(procs)
                           else "maillage refusé (non manifold)")
        with np.load(gagnant) as z:   # fermé tout de suite : sinon Windows refuse d'effacer le dossier temporaire
            d = {k: z[k] for k in z.files}
        new = bpy.data.meshes.new(me.name)
        new.vertices.add(len(d["co"]) // 3)
        new.vertices.foreach_set("co", d["co"])
        new.loops.add(len(d["lv"]))
        new.loops.foreach_set("vertex_index", d["lv"])
        new.polygons.add(len(d["lt"]))
        new.polygons.foreach_set("loop_start", d["ls"])
        new.update(calc_edges=True)
    for m in me.materials:
        new.materials.append(m)
    new.remesh_voxel_size = me.remesh_voxel_size
    obj.data = new
    bpy.data.meshes.remove(me)
    return True, ""


def remesh(obj, mode, resolution, target_faces, report, timeout_s=120):
    before = tri_count(obj)
    _select_only([obj], obj)
    largest = max(obj.dimensions) or 1.0
    if mode in ("voxel", "quadriflow"):
        # Voxel d'abord : rend le mesh manifold (indispensable à QuadriFlow sur les sorties IA).
        obj.data.remesh_voxel_size = largest / max(16, resolution)
        if hasattr(obj.data, "use_remesh_fix_poles"):
            obj.data.use_remesh_fix_poles = True
        bpy.ops.object.voxel_remesh()
    quadriflow_ok, qf_s = None, None
    if mode == "quadriflow":
        t0 = time.perf_counter()
        quadriflow_ok, cause = _quadriflow_isole(obj, int(target_faces), largest, timeout_s)
        qf_s = round(time.perf_counter() - t0, 1)
        if not quadriflow_ok:
            report.setdefault("warnings_mesh", []).append(
                f"QuadriFlow a échoué ({cause}) : remaillage voxel décimé au budget de polygones.")
    report["remesh"] = {"mode": mode, "voxel_size": round(obj.data.remesh_voxel_size, 6),
                        "quadriflow_ok": quadriflow_ok, "quadriflow_s": qf_s,
                        "target_faces": target_faces if mode == "quadriflow" else None,
                        "triangles_before": before, "triangles_after": tri_count(obj),
                        "quads": sum(1 for p in obj.data.polygons if len(p.vertices) == 4)}


def smooth(obj, iterations, factor=0.5):
    if iterations <= 0:
        return
    mod = obj.modifiers.new("L3D_Smooth", "SMOOTH")
    mod.factor = factor
    mod.iterations = int(iterations)


def transfer_vertex_colors(high, low, report):
    """Recopie les couleurs de sommets du high-poly sur le low-poly remaillé (sans UV ni cuisson)."""
    if not high.data.color_attributes:
        return
    name = high.data.color_attributes[0].name
    if name not in low.data.color_attributes:
        low.data.color_attributes.new(name, "BYTE_COLOR", "CORNER")
    mod = low.modifiers.new("L3D_TransferColors", "DATA_TRANSFER")
    mod.object = high
    mod.use_loop_data = True
    mod.data_types_loops = {"COLOR_CORNER"}
    mod.loop_mapping = "POLYINTERP_NEAREST"
    _select_only([low], low)
    for m in list(low.modifiers):            # Data Transfer doit être appliqué avant les autres
        if m.name != "L3D_TransferColors":
            continue
        bpy.ops.object.modifier_move_to_index(modifier=m.name, index=0)
        bpy.ops.object.modifier_apply(modifier=m.name)
    report["color_transfer"] = {"from": high.name, "attribute": name}


def uv_unwrap(obj, angle_deg, margin, report):
    had = [uv.name for uv in obj.data.uv_layers]
    if not obj.data.uv_layers:
        obj.data.uv_layers.new(name="UVMap")
    _select_only([obj], obj)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(angle_deg), island_margin=margin,
                             area_weight=0.0, correct_aspect=True, scale_to_bounds=False)
    bpy.ops.object.mode_set(mode="OBJECT")
    report["uv"] = {"existing_before": had, "generated": True, "method": "Smart UV Project",
                    "angle_limit_deg": angle_deg, "island_margin": margin}


def _use_gpu(report):
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    device = "CPU"
    try:
        prefs = bpy.context.preferences.addons["cycles"].preferences
        for backend in ("OPTIX", "CUDA"):
            try:
                prefs.compute_device_type = backend
            except TypeError:
                continue
            prefs.get_devices()
            gpus = [d for d in prefs.devices if d.type == backend]
            if gpus:
                for d in prefs.devices:
                    d.use = d.type == backend
                scene.cycles.device = "GPU"
                device = f"GPU {backend} ({gpus[0].name})"
                break
    except Exception as exc:  # noqa: BLE001 — repli CPU
        report.setdefault("warnings_mesh", []).append(f"GPU indisponible pour la cuisson : {exc}")
    scene.cycles.device = "GPU" if device != "CPU" else "CPU"
    report["bake_device"] = device


def _emission_from_color(src_obj):
    """Matériau temporaire : émission = couleur de sommets (ou base color texturée) → cuisson EMIT fidèle."""
    mat = bpy.data.materials.new("TMP_bake_emission")
    nt = mat.node_tree
    for n in list(nt.nodes):
        nt.nodes.remove(n)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    emit = nt.nodes.new("ShaderNodeEmission")
    nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
    original = src_obj.data.materials[0] if src_obj.data.materials else None
    linked = False
    if original and original.node_tree:
        bsdf = next((n for n in original.node_tree.nodes if n.type == "BSDF_PRINCIPLED"), None)
        if bsdf and bsdf.inputs["Base Color"].is_linked:
            tex = bsdf.inputs["Base Color"].links[0].from_node
            if tex.type == "TEX_IMAGE":
                t2 = nt.nodes.new("ShaderNodeTexImage")
                t2.image = tex.image
                nt.links.new(t2.outputs["Color"], emit.inputs["Color"])
                linked = True
    if not linked and src_obj.data.color_attributes:
        va = nt.nodes.new("ShaderNodeVertexColor")
        va.layer_name = src_obj.data.color_attributes[0].name
        nt.links.new(va.outputs["Color"], emit.inputs["Color"])
    return mat


def _target_image(low, name, size, colorspace):
    img = bpy.data.images.new(name, width=size, height=size, alpha=False, float_buffer=False)
    img.colorspace_settings.name = colorspace
    mat = low.data.materials[0] if low.data.materials else None
    if mat is None:
        mat = bpy.data.materials.new(f"TMP_bake_target_{low.name}")
        low.data.materials.append(mat)
    nt = mat.node_tree
    node = nt.nodes.new("ShaderNodeTexImage")
    node.image = img
    nt.nodes.active = node
    return img, node, mat


def bake_textures(high, low, slug, textures_dir, size, bake_normal, report, cage=None, normal_source=None,
                  bake_height=False, bake_color=True):
    """Cuit basecolor (+ normal) du high-poly vers les UV du low-poly. Retourne {clé: chemin}."""
    textures_dir = Path(textures_dir)
    textures_dir.mkdir(parents=True, exist_ok=True)
    _use_gpu(report)
    scene = bpy.context.scene
    scene.cycles.samples = 1
    bake = scene.render.bake
    bake.use_selected_to_active = high is not low
    # Cage : quelques voxels au-delà de la surface. Trop grande sur un objet mince, les rayons touchent
    # la face opposée (taches sombres) ; on la borne aussi par l'épaisseur de l'objet.
    thin = min(d for d in low.dimensions if d > 0) if any(low.dimensions) else 1.0
    cage = cage or max(low.dimensions) * 0.01
    bake.cage_extrusion = min(cage, thin * 0.15)
    bake.max_ray_distance = min(cage * 2.5, thin * 0.4)
    bake.margin = 8
    results = {}

    src_mats = list(high.data.materials)
    tmp_emit = _emission_from_color(high)
    high.hide_render = False
    high.hide_set(False)
    high.data.materials.clear()
    high.data.materials.append(tmp_emit)
    low_mats = list(low.data.materials)
    low.data.materials.clear()

    img, node, target_mat = _target_image(low, f"TEX_{slug}_BaseColor", size, "sRGB")
    if bake_color:
        if high is low:
            low.data.materials.clear()
            low.data.materials.append(tmp_emit)
            tmp_emit.node_tree.nodes.active = tmp_emit.node_tree.nodes.new("ShaderNodeTexImage")
            tmp_emit.node_tree.nodes.active.image = img
        _select_only([high, low] if high is not low else [low], low)
        bpy.ops.object.bake(type="EMIT")
        path = textures_dir / f"{slug}_basecolor.png"
        img.filepath_raw = str(path)
        img.file_format = "PNG"
        img.save()
        results["base_color"] = str(path)

    relief_src = normal_source or (high if high is not low else None)
    if relief_src is not None and (bake_normal or bake_height):
        if relief_src is not high:
            relief_src.hide_render = False
            relief_src.hide_set(False)
        if bake_normal:
            nimg, nnode, _ = _target_image(low, f"TEX_{slug}_Normal", size, "Non-Color")
            _select_only([relief_src, low], low)
            bpy.ops.object.bake(type="NORMAL", normal_space="TANGENT")
            npath = textures_dir / f"{slug}_normal.png"
            nimg.filepath_raw = str(npath)
            nimg.file_format = "PNG"
            nimg.save()
            results["normal"] = str(npath)
        if bake_height:
            hpath, h_range = _bake_height(relief_src, low, slug, textures_dir, size)
            results["height"] = str(hpath)
            report["height_map"] = {"file": hpath.name, "range_m": round(h_range, 6),
                                    "displacement_scale": round(2 * h_range, 6), "midlevel": 0.5}
        if relief_src is not high:
            relief_src.hide_render = True
            relief_src.hide_set(True)

    # nettoyage : matériaux temporaires retirés, high-poly remis dans son état d'origine (caché)
    low.data.materials.clear()
    for m in low_mats:
        low.data.materials.append(m)
    if target_mat.name.startswith("TMP_"):
        bpy.data.materials.remove(target_mat)
    if high is not low:
        high.data.materials.clear()
        for m in src_mats:
            high.data.materials.append(m)
        high.hide_render = True
        high.hide_set(True)
    bpy.data.materials.remove(tmp_emit)
    scene.render.engine = "BLENDER_EEVEE"
    report["bake"] = {"resolution": size, "maps": {k: Path(v).name for k, v in results.items()},
                      "selected_to_active": high is not low, "cage_extrusion": round(bake.cage_extrusion, 5)}
    return results


def flat_back(obj, depth_ratio, report):
    """Dos plat (relief) : l'objet regarde la caméra (−Y) ; tout ce qui dépasse le plan situé à
    `depth_ratio` de l'épaisseur depuis l'avant est supprimé, puis la coupe est fermée par une face plane."""
    co = [v.co for v in obj.data.vertices]
    y_front, y_back = min(c.y for c in co), max(c.y for c in co)
    plane_y = y_front + (y_back - y_front) * max(0.05, min(1.0, depth_ratio))
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    geom = bm.verts[:] + bm.edges[:] + bm.faces[:]
    res = bmesh.ops.bisect_plane(bm, geom=geom, plane_co=(0, plane_y, 0), plane_no=(0, 1, 0), clear_outer=True)
    cut_edges = [e for e in res["geom_cut"] if isinstance(e, bmesh.types.BMEdge)]
    filled = 0
    if cut_edges:
        out = bmesh.ops.triangle_fill(bm, use_beauty=True, use_dissolve=True, edges=cut_edges)
        filled = len(out["geom"])
    # contours restés ouverts dans le plan (maillage d'origine non fermé) : bouchage simple
    eps = (y_back - y_front) * 0.01 + 1e-6
    open_plane = [e for e in bm.edges if e.is_boundary and all(abs(v.co.y - plane_y) < eps for v in e.verts)]
    if open_plane:
        filled += len(bmesh.ops.holes_fill(bm, edges=open_plane, sides=0)["faces"])
    remaining = sum(1 for e in bm.edges if e.is_boundary)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    report["flat_back"] = {"depth_ratio": depth_ratio, "plane_y": round(plane_y, 5),
                           "thickness_before": round(y_back - y_front, 5), "fill_elements": filled,
                           "boundary_edges_after": remaining}
    if remaining:
        report["warnings"].append("Dos plat : le maillage d'origine n'était pas fermé, quelques ouvertures subsistent. "
                                  "Activez le remaillage voxel pour un dos parfaitement fermé.")


def _bake_height(src, low, slug, textures_dir, size):
    """Carte de hauteur : distance signée (maillage détaillé − surface finale), cuite en EXR flottant.

    Geometry Nodes sur la source : Geometry Proximity vers le low-poly → distance, signe par la normale ;
    stockée en attribut, émise par un matériau temporaire puis cuite (EMIT, selected-to-active).
    Valeur 0,5 = surface ; échelle de displacement = 2 × range."""
    h_range = max(low.dimensions) * 0.006
    ng = bpy.data.node_groups.new("TMP_l3d_height", "GeometryNodeTree")
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    n = ng.nodes
    gin, gout = n.new("NodeGroupInput"), n.new("NodeGroupOutput")
    info = n.new("GeometryNodeObjectInfo")
    info.inputs["Object"].default_value = low
    info.transform_space = "RELATIVE"
    prox = n.new("GeometryNodeProximity")
    prox.target_element = "FACES"
    pos, nor = n.new("GeometryNodeInputPosition"), n.new("GeometryNodeInputNormal")
    sub = n.new("ShaderNodeVectorMath"); sub.operation = "SUBTRACT"
    dot = n.new("ShaderNodeVectorMath"); dot.operation = "DOT_PRODUCT"
    sign = n.new("ShaderNodeMath"); sign.operation = "SIGN"
    mul = n.new("ShaderNodeMath"); mul.operation = "MULTIPLY"
    norm = n.new("ShaderNodeMapRange")
    norm.inputs["From Min"].default_value, norm.inputs["From Max"].default_value = -h_range, h_range
    norm.inputs["To Min"].default_value, norm.inputs["To Max"].default_value = 0.0, 1.0
    store = n.new("GeometryNodeStoreNamedAttribute")
    store.data_type = "FLOAT"
    store.domain = "POINT"
    store.inputs["Name"].default_value = "l3d_height"
    L = ng.links
    L.new(info.outputs["Geometry"], prox.inputs[0])
    L.new(pos.outputs["Position"], sub.inputs[0])
    L.new(prox.outputs["Position"], sub.inputs[1])
    L.new(sub.outputs["Vector"], dot.inputs[0])
    L.new(nor.outputs["Normal"], dot.inputs[1])
    L.new(dot.outputs["Value"], sign.inputs[0])
    L.new(sign.outputs["Value"], mul.inputs[0])
    L.new(prox.outputs["Distance"], mul.inputs[1])
    # mesure aberrante (au-delà de la plage) → hauteur neutre plutôt qu'écrêtée (évite les cratères)
    ok = n.new("ShaderNodeMath"); ok.operation = "LESS_THAN"
    L.new(prox.outputs["Distance"], ok.inputs[0])
    ok.inputs[1].default_value = h_range
    keep = n.new("ShaderNodeMath"); keep.operation = "MULTIPLY"
    L.new(mul.outputs["Value"], keep.inputs[0])
    L.new(ok.outputs["Value"], keep.inputs[1])
    L.new(keep.outputs["Value"], norm.inputs["Value"])
    L.new(gin.outputs["Geometry"], store.inputs["Geometry"])
    L.new(norm.outputs["Result"], store.inputs["Value"])
    L.new(store.outputs["Geometry"], gout.inputs["Geometry"])
    mod = src.modifiers.new("TMP_l3d_height", "NODES")
    mod.node_group = ng

    src_mats = list(src.data.materials)
    mat = bpy.data.materials.new("TMP_bake_height")
    nt = mat.node_tree
    for x in list(nt.nodes):
        nt.nodes.remove(x)
    out, emit, attr = (nt.nodes.new("ShaderNodeOutputMaterial"), nt.nodes.new("ShaderNodeEmission"),
                       nt.nodes.new("ShaderNodeAttribute"))
    attr.attribute_name = "l3d_height"
    nt.links.new(attr.outputs["Fac"], emit.inputs["Color"])
    nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])
    src.data.materials.clear()
    src.data.materials.append(mat)

    img = bpy.data.images.new(f"TEX_{slug}_Height", width=size, height=size, alpha=False, float_buffer=True)
    img.generated_color = (0.5, 0.5, 0.5, 1.0)   # neutre = surface (texels non cuits sans effet)
    img.colorspace_settings.name = "Non-Color"
    low_mats = list(low.data.materials)
    low.data.materials.clear()
    _, _, target_mat = _target_image(low, img.name, size, "Non-Color")
    target_mat.node_tree.nodes.active.image = img
    _select_only([src, low], low)
    bpy.ops.object.bake(type="EMIT")
    path = Path(textures_dir) / f"{slug}_height.exr"
    img.filepath_raw = str(path)
    img.file_format = "OPEN_EXR"
    img.save()

    low.data.materials.clear()
    for m in low_mats:
        low.data.materials.append(m)
    bpy.data.materials.remove(target_mat)
    src.data.materials.clear()
    for m in src_mats:
        src.data.materials.append(m)
    bpy.data.materials.remove(mat)
    src.modifiers.remove(mod)
    bpy.data.node_groups.remove(ng)
    return path, h_range


def add_render_subdivision(obj, levels):
    """Subdivision active seulement au rendu (displacement) ; l'export GLB reste au niveau 0."""
    if levels <= 0:
        return
    mod = obj.modifiers.new("L3D_RenderSubdiv", "SUBSURF")
    mod.levels = 0
    mod.render_levels = int(levels)
    mod.subdivision_type = "SIMPLE"


def apply_budget(obj, budget, report):
    """Décimation ADAPTATIVE (Collapse, erreur quadrique) appliquée vers un budget de triangles :
    les polygones restent concentrés dans les zones courbes et détaillées, les zones plates sont allégées."""
    tris = tri_count(obj)
    info = {"budget_triangles": int(budget), "triangles_before": tris}
    if budget > 0 and tris > budget:
        mod = obj.modifiers.new("L3D_Budget", "DECIMATE")
        mod.decimate_type = "COLLAPSE"
        mod.ratio = max(0.0005, budget / tris)
        mod.use_collapse_triangulate = True
        _select_only([obj], obj)
        bpy.ops.object.modifier_move_to_index(modifier=mod.name, index=0)
        bpy.ops.object.modifier_apply(modifier=mod.name)
    info["triangles_after"] = tri_count(obj)
    report["budget"] = info


def measure_deviation(reference, obj, report, samples=20000):
    """Écart géométrique (mm) entre la référence (maillage HD / RAW) et le maillage final :
    distance de points de la référence à la surface finale (moyenne, 95e centile, max)."""
    import numpy as np
    from mathutils.bvhtree import BVHTree
    dg = bpy.context.evaluated_depsgraph_get()
    tree = BVHTree.FromObject(obj, dg)
    me = reference.data
    n = len(me.vertices)
    if n == 0 or tree is None:
        return
    co = np.empty(n * 3, dtype=np.float64)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    pick = np.random.default_rng(0).choice(n, size=min(samples, n), replace=False)
    mw = reference.matrix_world
    d = []
    for i in pick:
        hit = tree.find_nearest(mw @ __import__("mathutils").Vector(co[i]))
        if hit[0] is not None:
            d.append(hit[3])
    if not d:
        return
    d = np.asarray(d) * 1000.0
    report["deviation_mm"] = {"reference": reference.name, "samples": len(d), "mean": round(float(d.mean()), 3),
                              "p95": round(float(np.percentile(d, 95)), 3), "max": round(float(d.max()), 3)}


def symmetrize(obj, mode, report):
    """Symétrie gauche / droite (plan X = 0, centre de l'objet) : la moitié gardée est recopiée en miroir.
    mode : "x" garde +X (droite vue de face), "x_neg" garde −X (gauche)."""
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    before = len(bm.faces)
    direction = "X" if mode == "x" else "-X"
    bmesh.ops.symmetrize(bm, input=bm.verts[:] + bm.edges[:] + bm.faces[:], direction=direction,
                         dist=(max(obj.dimensions) or 1.0) * 1e-4)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()
    report["symmetrize"] = {"kept_half": "+X (droite)" if mode == "x" else "−X (gauche)",
                            "faces_before": before, "faces_after": len(obj.data.polygons)}
