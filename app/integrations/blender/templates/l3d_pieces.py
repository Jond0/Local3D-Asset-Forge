"""Local3D Asset Forge — découpe en pièces (Blender headless), deux passes autour de l'IA.

    blender.exe --background --factory-startup --python l3d_pieces.py -- --job <pieces_job.json>

job["passe"] == "rendus" : importe le GLB, réunit ses maillages en un seul objet (mêmes faces, même ordre dans les deux
passes), écrit pour chaque vue un rendu gris (pour l'IA) et une image d'identifiants (chaque face peinte d'une
couleur unique, sans lumière ni anticrénelage : un pixel donne la face visible), plus geometrie.npz (aire, centre,
normale, adjacence des faces).
job["passe"] == "decoupe" : lit etiquettes.npz (rôle de chaque face), un objet par rôle (et par exemplaire pour les
détails), une collection par rôle ; matériaux d'origine conservés ; rendus de contrôle colorés ; .blend et GLB.
Aucune face n'est ajoutée ni supprimée, sauf « murs plans » (job["murs"]) : chaque façade d'un mur devient un seul
polygone plat, le relief (pierres) est cuit en normal map, les parties saillantes (poutres) restent en surcouche ; le
mur découpé d'origine reste dans le .blend, masqué, collection « <rôle>_origine » (absent du GLB). N'utilise que bpy, numpy et la stdlib. « L3D_STEP » / « L3D_RESULT ».
"""
import json
import math
import sys
import time
import traceback
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector

VUES = [(az, 25) for az in range(0, 360, 45)] + [(45, 65), (225, 65)]   # (azimut, élévation) en degrés
COULEURS = [(0.80, 0.30, 0.20), (0.90, 0.85, 0.70), (0.45, 0.25, 0.10), (0.25, 0.55, 0.90), (0.60, 0.60, 0.60),
            (1.00, 0.85, 0.20), (0.40, 0.75, 0.35), (0.75, 0.40, 0.75), (0.30, 0.80, 0.80), (0.95, 0.55, 0.15)]


def step(report, name):
    print(f"L3D_STEP {name}", flush=True)
    report["steps"].append({"name": name, "t": round(time.perf_counter() - report["_t0"], 2)})


def importer(glb):
    """Scène vide, import du GLB, un seul objet maillage (transformations appliquées)."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(glb))
    maillages = sorted((o for o in bpy.data.objects if o.type == "MESH"), key=lambda o: o.name)
    if not maillages:
        raise RuntimeError("Aucun maillage dans le GLB.")
    for o in bpy.data.objects:
        o.select_set(o in maillages)
    bpy.context.view_layer.objects.active = maillages[0]
    if len(maillages) > 1:
        bpy.ops.object.join()
    obj = bpy.context.view_layer.objects.active
    for o in [o for o in bpy.data.objects if o is not obj]:
        bpy.data.objects.remove(o, do_unlink=True)
    obj.parent = None
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    return obj


def cible_et_distance(obj):
    co = np.empty(len(obj.data.vertices) * 3)
    obj.data.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    bmin, bmax = co.min(0), co.max(0)
    cible = Vector(((bmin + bmax) / 2).tolist())
    rayon = float(np.linalg.norm(bmax - bmin)) / 2
    return cible, rayon / math.sin(math.atan(18 / 50)) * 1.08   # objectif 50 mm, capteur 36 mm, petite marge


def placer(cam, cible, dist, az, el):
    a, e = math.radians(az), math.radians(el)
    cam.location = cible + Vector((math.cos(e) * math.cos(a), math.cos(e) * math.sin(a), math.sin(e))) * dist
    cam.rotation_euler = (cible - cam.location).to_track_quat("-Z", "Y").to_euler()
    bpy.context.view_layer.update()


def scene_rendu(res):
    sc = bpy.context.scene
    sc.render.engine = "BLENDER_WORKBENCH"
    sc.render.resolution_x = sc.render.resolution_y = res
    sc.render.resolution_percentage = 100
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGB"
    sc.render.image_settings.color_depth = "8"
    if sc.world is None:
        sc.world = bpy.data.worlds.new("World")
    cam = bpy.data.objects.new("CAM_pieces", bpy.data.cameras.new("CAM_pieces"))
    sc.collection.objects.link(cam)
    sc.camera = cam
    cam.data.lens = 50
    return sc, cam


def mode_gris(sc):
    sc.display.shading.light = "STUDIO"
    sc.display.shading.color_type = "SINGLE"
    sc.display.shading.single_color = (0.8, 0.8, 0.8)
    sc.display.shading.show_cavity = True
    sc.display.shading.cavity_type = "BOTH"
    sc.display.render_aa = "8"
    sc.view_settings.view_transform = "Standard"
    sc.world.color = (0.05, 0.05, 0.05)


def mode_identifiants(sc):
    """Couleur de face brute : pas de lumière, d'ombre, de cavité, d'anticrénelage ni de transformation de couleur."""
    sc.display.shading.light = "FLAT"
    sc.display.shading.color_type = "VERTEX"     # « Attribut » : la couleur active du maillage (ici par face)
    sc.display.shading.show_cavity = False
    sc.display.shading.show_shadows = False
    sc.display.shading.show_specular_highlight = False
    sc.display.render_aa = "OFF"
    sc.view_settings.view_transform = "Raw"   # la liste des choix est vide sans interface, la valeur est acceptée
    sc.view_settings.look = "None"
    sc.view_settings.exposure = 0
    sc.view_settings.gamma = 1
    sc.render.dither_intensity = 0
    sc.world.color = (0, 0, 0)


def ecrire_identifiants(me):
    """Attribut de couleur par coin de face (Workbench n'affiche pas le domaine « face ») : identifiant de la face
    + 1 sur 24 bits (0 = fond)."""
    nf = len(me.polygons)
    lt = np.empty(nf, np.int64)
    me.polygons.foreach_get("loop_total", lt)
    ident = np.repeat(np.arange(1, nf + 1, dtype=np.int64), lt)
    rgba = np.empty((len(ident), 4), np.float32)
    rgba[:, 0] = ((ident >> 16) & 255) / 255
    rgba[:, 1] = ((ident >> 8) & 255) / 255
    rgba[:, 2] = (ident & 255) / 255
    rgba[:, 3] = 1
    attr = me.color_attributes.new("L3D_ID", "FLOAT_COLOR", "CORNER")
    attr.data.foreach_set("color", rgba.ravel())
    me.color_attributes.active_color = attr
    me.color_attributes.render_color_index = me.color_attributes.active_color_index


def soudure(me):
    """Identifiant de position de chaque sommet (sommets confondus à 1e-6 de la taille près → même identifiant)."""
    co = np.empty(len(me.vertices) * 3)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    pas = max(float(np.ptp(co, 0).max()), 1e-9) * 1e-6
    _, ident = np.unique(np.round(co / pas).astype(np.int64), axis=0, return_inverse=True)
    return ident.ravel()


def geometrie(me, path):
    nf = len(me.polygons)
    aire = np.empty(nf)
    me.polygons.foreach_get("area", aire)
    centre = np.empty(nf * 3)
    me.polygons.foreach_get("center", centre)
    normale = np.empty(nf * 3)
    me.polygons.foreach_get("normal", normale)
    normale = normale.reshape(-1, 3)
    lt = np.empty(nf, np.int64)
    me.polygons.foreach_get("loop_total", lt)
    ls = np.empty(nf, np.int64)
    me.polygons.foreach_get("loop_start", ls)
    lv = np.empty(len(me.loops), np.int64)
    me.loops.foreach_get("vertex_index", lv)
    # Adjacence par POSITION des sommets : un GLB dédouble les sommets aux coutures d'UV et de normales, ce qui
    # couperait la diffusion des votes le long de chaque couture. Le maillage lui-même n'est pas modifié.
    pos = soudure(me)[lv]
    face = np.repeat(np.arange(nf), lt)
    suivant = np.arange(len(lv)) + 1
    fin_face = ls + lt
    suivant[fin_face - 1] = ls                      # dernier coin d'une face → premier
    a, b = pos, pos[suivant]
    cle = np.minimum(a, b) * (int(pos.max()) + 1) + np.maximum(a, b)
    ordre = np.argsort(cle, kind="stable")
    cle, face = cle[ordre], face[ordre]
    debut = np.r_[True, cle[1:] != cle[:-1]]
    compte = np.diff(np.r_[np.nonzero(debut)[0], len(cle)])
    i = np.nonzero(debut)[0][compte == 2]          # arêtes partagées par exactement deux faces
    paires = np.stack([face[i], face[i + 1]], 1)
    cos_paires = (normale[paires[:, 0]] * normale[paires[:, 1]]).sum(1)
    np.savez(path, aire=aire, centre=centre.reshape(-1, 3), normale=normale, paires=paires, cos_paires=cos_paires)
    return nf


def passe_rendus(job, report):
    out = Path(job["dossier"])
    (out / "vues").mkdir(parents=True, exist_ok=True)
    step(report, "import")
    obj = importer(job["glb"])
    me = obj.data
    step(report, "geometrie")
    nf = geometrie(me, out / "geometrie.npz")
    ecrire_identifiants(me)
    sc, cam = scene_rendu(int(job.get("resolution", 768)))
    cible, dist = cible_et_distance(obj)
    vues = []
    step(report, "rendus")
    for i, (az, el) in enumerate(VUES):
        placer(cam, cible, dist, az, el)
        mode_gris(sc)
        sc.render.filepath = str(out / "vues" / f"v{i:02}.png")
        bpy.ops.render.render(write_still=True)
        mode_identifiants(sc)
        sc.render.filepath = str(out / "vues" / f"v{i:02}_id.png")
        bpy.ops.render.render(write_still=True)
        vues.append({"image": f"vues/v{i:02}.png", "identifiants": f"vues/v{i:02}_id.png", "azimut": az,
                     "elevation": el})
    (out / "vues.json").write_text(json.dumps({"faces": nf, "vues": vues}), encoding="utf-8")
    report["faces"] = nf


def _racine(parent, i):
    while parent[i] != i:
        parent[i] = parent[parent[i]]
        i = parent[i]
    return i


def morceaux(me, ecart):
    """Exemplaires d'un rôle : composantes connexes par arêtes de POSITION (sommets soudés virtuellement, comme pour
    l'adjacence), puis regroupement de celles dont les boîtes englobantes sont à moins de `ecart`."""
    nf = len(me.polygons)
    lt = np.empty(nf, np.int64)
    me.polygons.foreach_get("loop_total", lt)
    ls = np.empty(nf, np.int64)
    me.polygons.foreach_get("loop_start", ls)
    lv = np.empty(len(me.loops), np.int64)
    me.loops.foreach_get("vertex_index", lv)
    pos = soudure(me)[lv]
    face = np.repeat(np.arange(nf), lt)
    suivant = np.arange(len(lv)) + 1
    suivant[ls + lt - 1] = ls
    a, b = pos, pos[suivant]
    cle = np.minimum(a, b) * (int(pos.max()) + 1) + np.maximum(a, b)
    ordre = np.argsort(cle, kind="stable")
    cle, face = cle[ordre], face[ordre]
    meme = np.nonzero(cle[1:] == cle[:-1])[0]
    parent = list(range(nf))
    for i in meme:
        ra, rb = _racine(parent, int(face[i])), _racine(parent, int(face[i + 1]))
        if ra != rb:
            parent[rb] = ra
    comps = {}
    for f in range(nf):
        comps.setdefault(_racine(parent, f), []).append(f)
    comps = list(comps.values())
    co = np.empty(len(me.vertices) * 3)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    boites = []
    for c in comps:
        sommets = lv[np.concatenate([np.arange(ls[f], ls[f] + lt[f]) for f in c])]
        boites.append((co[sommets].min(0), co[sommets].max(0)))
    groupe = list(range(len(comps)))
    for i in range(len(comps)):
        for j in range(i + 1, len(comps)):
            d = np.maximum(0, np.maximum(boites[i][0] - boites[j][1], boites[j][0] - boites[i][1]))
            if np.linalg.norm(d) < ecart:
                groupe[_racine(groupe, j)] = _racine(groupe, i)
    groupes = {}
    for i, c in enumerate(comps):
        groupes.setdefault(_racine(groupe, i), []).extend(c)
    return sorted(groupes.values(), key=len, reverse=True)


def passe_decoupe(job, report):
    out = Path(job["dossier"])
    step(report, "import")
    src = importer(job["glb"])
    et = np.load(out / "etiquettes.npz")
    lab = et["face_label"]
    noms = job["noms"]
    detail = job["detail"]
    if len(lab) != len(src.data.polygons):
        raise RuntimeError("Le maillage ne correspond pas aux étiquettes (nombre de faces différent).")
    step(report, "decoupe")
    racine_col = bpy.data.collections.new(job["collection"])
    bpy.context.scene.collection.children.link(racine_col)
    taille = max(src.dimensions) or 1.0
    objets = []
    for k, nom in enumerate(noms):
        faces = np.nonzero(lab == k)[0]
        if len(faces) == 0:
            continue
        col = bpy.data.collections.new(nom)
        racine_col.children.link(col)
        bm = bmesh.new()
        bm.from_mesh(src.data)
        bm.faces.ensure_lookup_table()
        garder = np.zeros(len(bm.faces), bool)
        garder[faces] = True
        bmesh.ops.delete(bm, geom=[f for f in bm.faces if not garder[f.index]], context="FACES")
        tmp = bpy.data.meshes.new(f"ME_{nom}_tmp")
        bm.to_mesh(tmp)
        bm.free()
        groupes = morceaux(tmp, job.get("ecart_exemplaire", 0.03) * taille) if detail[k] else [None]
        for m in src.data.materials:
            tmp.materials.append(m)
        for j, g in enumerate(groupes):
            nom_obj = nom if len(groupes) == 1 else f"{nom}_{j + 1:02}"
            if g is None:
                me = tmp.copy()
            else:
                b3 = bmesh.new()
                b3.from_mesh(tmp)
                b3.faces.ensure_lookup_table()
                dans = np.zeros(len(b3.faces), bool)
                dans[g] = True
                bmesh.ops.delete(b3, geom=[f for f in b3.faces if not dans[f.index]], context="FACES")
                me = tmp.copy()
                b3.to_mesh(me)
                b3.free()
            me.name = nom_obj
            ob = bpy.data.objects.new(nom_obj, me)
            ob["l3d_role"] = nom
            col.objects.link(ob)
            objets.append({"nom": nom_obj, "role": nom, "faces": len(me.polygons)})
        bpy.data.meshes.remove(tmp)
    bpy.data.objects.remove(src)
    report["objets"] = objets

    if job.get("murs"):
        step(report, "murs")
        report["murs_plans"] = [remplacer_mur(ob, out, racine_col) for ob in list(bpy.data.objects)
                                if ob.type == "MESH" and ob.get("l3d_role") in job["murs"]]

    step(report, "export")
    for o in bpy.data.objects:
        o.select_set(o.type == "MESH" and not o.hide_render)
    report["exportes"] = sum(1 for o in bpy.data.objects if o.select_get())
    bpy.ops.export_scene.gltf(filepath=job["glb_pieces"], use_selection=True, export_extras=True)

    step(report, "controle")
    rendus_controle(job, noms)
    step(report, "save_blend")
    for o in [o for o in bpy.data.objects if o.type != "MESH"]:
        bpy.data.objects.remove(o)
    bpy.ops.wm.save_as_mainfile(filepath=job["blend"])


# ---- murs plans ------------------------------------------------------------------------------------------------
def _enveloppe(p):
    """Enveloppe convexe 2D (chaîne monotone), sens trigonométrique."""
    p = sorted(set(map(tuple, np.round(p, 6))))
    if len(p) < 3:
        return p

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    bas, haut = [], []
    for q in p:
        while len(bas) >= 2 and cross(bas[-2], bas[-1], q) <= 0:
            bas.pop()
        bas.append(q)
    for q in reversed(p):
        while len(haut) >= 2 and cross(haut[-2], haut[-1], q) <= 0:
            haut.pop()
        haut.append(q)
    return bas[:-1] + haut[:-1]


def _couper(poly, umin, umax):
    """Polygone 2D (u, z) limité à umin ≤ u ≤ umax (Sutherland-Hodgman sur deux droites verticales)."""
    for borne, signe in ((umin, 1), (umax, -1)):
        if borne is None or len(poly) < 3:
            continue
        out = []
        for i, p in enumerate(poly):
            q = poly[(i + 1) % len(poly)]
            dp, dq = signe * (p[0] - borne), signe * (q[0] - borne)
            if dp >= 0:
                out.append(p)
            if dp * dq < 0:
                t = dp / (dp - dq)
                out.append((p[0] + t * (q[0] - p[0]), p[1] + t * (q[1] - p[1])))
        poly = out
    return poly


def facades(ob, tol_rel=0.012):
    """Façades verticales d'un mur : orientation dominante (modulo 90°), puis pour chaque direction le plan de la
    surface EXTÉRIEURE (pic d'aire le plus éloigné : un mur généré a une épaisseur) et son contour (enveloppe des
    faces de cette direction). Renvoie (polygones, faces d'origine à retirer, infos). Faces retirées : celles à
    moins de tol devant un plan (ou derrière), et celles enfermées derrière toutes les façades (intérieur)."""
    me = ob.data
    me.calc_loop_triangles()
    nt = len(me.loop_triangles)
    co = np.empty(len(me.vertices) * 3)
    me.vertices.foreach_get("co", co)
    co = co.reshape(-1, 3)
    tri = np.empty(nt * 3, np.int64)
    me.loop_triangles.foreach_get("vertices", tri)
    tri = tri.reshape(-1, 3)
    tpoly = np.empty(nt, np.int64)
    me.loop_triangles.foreach_get("polygon_index", tpoly)
    a, b, c = co[tri[:, 0]], co[tri[:, 1]], co[tri[:, 2]]
    n = np.cross(b - a, c - a)
    aire = np.linalg.norm(n, axis=1) / 2
    n = n / np.maximum(2 * aire, 1e-12)[:, None]
    tol = tol_rel * float(np.ptp(co, 0).max())
    vert = np.abs(n[:, 2]) < 0.35
    if aire[vert].sum() < 0.2 * aire.sum():
        return [], None, {}
    ang = np.arctan2(n[vert, 1], n[vert, 0]) % (np.pi / 2)
    theta = float(np.angle((aire[vert] * np.exp(4j * ang)).sum()) / 4)
    rot = np.array([[math.cos(theta), math.sin(theta), 0], [-math.sin(theta), math.cos(theta), 0], [0, 0, 1]])
    nl, col = n @ rot.T, co @ rot.T
    dirs = np.array([[1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0]], float)
    proj = nl @ dirs.T
    lab, bon = np.argmax(proj, 1), proj.max(1) > math.cos(math.radians(30))
    retirer = np.zeros(nt, bool)
    polys, plans, info = [], [], {"theta_deg": round(math.degrees(theta), 1), "facades": []}
    for k, d in enumerate(dirs):
        m = bon & (lab == k)
        if aire[m].sum() < 0.02 * aire.sum():
            continue
        idx = np.nonzero(m)[0]
        off = ((a[idx] + b[idx] + c[idx]) / 3) @ rot.T @ d
        bins = np.arange(off.min(), off.max() + 2 * tol, tol)
        hist, _ = np.histogram(off, bins=bins, weights=aire[idx])
        i = int(np.max(np.nonzero(hist >= 0.3 * hist.max())[0]))
        sel = (off >= bins[max(i - 1, 0)]) & (off <= bins[min(i + 2, len(bins) - 1)])
        pl = float((off[sel] * aire[idx][sel]).sum() / aire[idx][sel].sum())
        devant = (col[tri[idx]] @ d - pl).max(1)
        retirer[idx[devant < tol]] = True
        proches = idx[np.abs(devant) < 3 * tol]          # contour : faces proches du plan seulement
        plans.append((k, d, pl, proches if len(proches) >= 3 else idx, int((devant < tol).sum())))
    if not plans:
        return [], None, info
    offs = {k: pl for k, _d, pl, _p, _n in plans}
    for k, d, pl, proches, n_ret in plans:
        u, ez = np.array([-d[1], d[0], 0.0]), np.array([0.0, 0.0, 1.0])
        pts = col[np.unique(tri[proches])]
        h = _enveloppe(np.c_[pts @ u, pts @ ez])
        # limité aux façades voisines (sinon le contour déborde aux angles : escalier, avancées)
        ku, kmu = [j for j in range(4) if np.allclose(dirs[j], u)], [j for j in range(4) if np.allclose(dirs[j], -u)]
        umax = offs.get(ku[0]) if ku else None
        umin = -offs[kmu[0]] if kmu and kmu[0] in offs else None
        h = _couper(h, umin, umax)
        if len(h) < 3:
            continue
        if np.cross(u, ez) @ d < 0:
            h = h[::-1]
        polys.append([(pl * d + q[0] * u + q[1] * ez) @ rot for q in h])
        info["facades"].append({"faces_remplacees": n_ret, "sommets": len(h)})
    if not polys:
        return [], None, info
    plans = [(d, pl) for _k, d, pl, _p, _n in plans]
    dedans = np.ones(nt, bool)
    for d, pl in plans:
        dedans &= (col @ d - pl)[tri].max(1) < tol
    zmax = max(float(np.array(p)[:, 2].max()) for p in polys)
    dedans &= col[tri][:, :, 2].max(1) <= zmax + 1e-9
    retirer |= dedans
    garder = np.zeros(len(me.polygons), bool)
    np.logical_or.at(garder, tpoly, ~retirer)
    return polys, ~garder, info


def remplacer_mur(ob, out, racine_col):
    """Mur → « <nom>_plans » (une face par façade, relief cuit en normal map) + « <nom>_reliefs » (saillies)."""
    avant = len(ob.data.polygons)
    polys, retirer, info = facades(ob)
    if not polys:
        return {"nom": ob.name, "avant": avant, "ignore": "pas assez de surfaces verticales"}
    role = ob["l3d_role"]
    col = ob.users_collection[0]
    me = bpy.data.meshes.new(f"{ob.name}_plans")
    verts, faces = [], []
    for p in polys:
        faces.append(list(range(len(verts), len(verts) + len(p))))
        verts += [tuple(float(x) for x in v) for v in p]
    me.from_pydata(verts, [], faces)
    me.update()
    plans = bpy.data.objects.new(f"{ob.name}_plans", me)
    plans["l3d_role"] = role
    col.objects.link(plans)
    bm = bmesh.new()
    bm.from_mesh(ob.data)
    bm.faces.ensure_lookup_table()
    bmesh.ops.delete(bm, geom=[f for f in bm.faces if retirer[f.index]], context="FACES")
    total = sum(p.area for p in ob.data.polygons) or 1.0
    bm.faces.ensure_lookup_table()
    vu = set()
    debris = []
    for f in bm.faces:   # débris : îlots de moins de 0,3 % de l'aire du mur
        if f.index in vu:
            continue
        pile, ilot = [f], []
        vu.add(f.index)
        while pile:
            g = pile.pop()
            ilot.append(g)
            for e in g.edges:
                for h in e.link_faces:
                    if h.index not in vu:
                        vu.add(h.index)
                        pile.append(h)
        if sum(g.calc_area() for g in ilot) < 0.003 * total:
            debris += ilot
    bmesh.ops.delete(bm, geom=debris, context="FACES")
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if not v.link_faces], context="VERTS")
    bmesh.ops.dissolve_limit(bm, angle_limit=math.radians(5), verts=bm.verts, edges=bm.edges)
    rme = bpy.data.meshes.new(f"{ob.name}_reliefs")
    bm.to_mesh(rme)
    bm.free()
    for m in ob.data.materials:
        rme.materials.append(m)
    if len(rme.polygons):
        reliefs = bpy.data.objects.new(f"{ob.name}_reliefs", rme)
        reliefs["l3d_role"] = role
        col.objects.link(reliefs)
    image = cuire_relief(ob, plans, out / "textures", 0.03 * max(ob.dimensions))
    origine = bpy.data.collections.new(f"{role}_origine")
    racine_col.children.link(origine)
    for c in list(ob.users_collection):
        c.objects.unlink(ob)
    origine.objects.link(ob)
    ob.hide_render = True
    origine.hide_render = True
    origine.hide_viewport = True
    return {"nom": ob.name, "avant": avant, "plans": len(me.polygons), "reliefs": len(rme.polygons),
            "normal_map": image, **info}


def cuire_relief(source, plans, dossier, marge):
    """Normal map (tangente) du mur d'origine sur les faces planes : Cycles, « sélection vers active »."""
    sc = bpy.context.scene
    moteur = sc.render.engine
    sc.render.engine = "CYCLES"
    sc.cycles.samples = 4
    bpy.context.view_layer.objects.active = plans
    for o in bpy.context.view_layer.objects:
        o.select_set(o is plans)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=1.15, island_margin=0.02)
    bpy.ops.object.mode_set(mode="OBJECT")
    res = 1024 if len(plans.data.polygons) <= 6 else 2048
    img = bpy.data.images.new(f"{plans.name}_normal", res, res, alpha=False)
    img.colorspace_settings.name = "Non-Color"
    base = source.data.materials[0] if source.data.materials else None
    mat = base.copy() if base else bpy.data.materials.new(f"MAT_{plans.name}")
    mat.name = f"MAT_{plans.name}"
    mat.use_nodes = True
    nt = mat.node_tree
    tex = next((n for n in nt.nodes if n.type == "TEX_IMAGE" and n.image is not None
                and n.image.colorspace_settings.name == "Non-Color"), None)
    if tex is None:
        bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
        tex = nt.nodes.new("ShaderNodeTexImage")
        nm = nt.nodes.new("ShaderNodeNormalMap")
        nt.links.new(tex.outputs["Color"], nm.inputs["Color"])
        nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
    tex.image = img
    nt.nodes.active = tex
    plans.data.materials.append(mat)
    source.select_set(True)
    plans.select_set(True)
    bpy.ops.object.bake(type="NORMAL", use_selected_to_active=True, cage_extrusion=marge, max_ray_distance=3 * marge,
                        normal_space="TANGENT", margin=8)
    dossier.mkdir(parents=True, exist_ok=True)
    chemin = dossier / f"{plans.name}_normal.png"
    img.filepath_raw = str(chemin)
    img.file_format = "PNG"
    img.save()
    img.pack()
    sc.render.engine = moteur
    for o in bpy.context.view_layer.objects:
        o.select_set(False)
    return str(chemin)


def rendus_controle(job, noms):
    """Rendus colorés par rôle (matériaux de contrôle temporaires : le .blend garde les matériaux d'origine)."""
    sc, cam = scene_rendu(700)
    mode_gris(sc)
    sc.display.shading.color_type = "OBJECT"
    meshes = [o for o in bpy.data.objects if o.type == "MESH" and not o.hide_render]
    for o in meshes:
        k = noms.index(o["l3d_role"])
        o.color = (*COULEURS[k % len(COULEURS)], 1)
    co = np.concatenate([np.array([list(o.matrix_world @ Vector(c)) for c in o.bound_box]) for o in meshes])
    cible = Vector(((co.min(0) + co.max(0)) / 2).tolist())
    dist = float(np.linalg.norm(co.max(0) - co.min(0))) / 2 / math.sin(math.atan(18 / 50)) * 1.08
    images = []
    for nom_vue, az, el in (("face", 0, 15), ("trois_quarts", 45, 25), ("cote_gauche", -90, 20),
                            ("arriere", 180, 25), ("cote_droit", 90, 20), ("dessus", -60, 60)):
        placer(cam, cible, dist, az, el)
        sc.render.filepath = str(Path(job["dossier"]) / "controle" / f"{nom_vue}.png")
        bpy.ops.render.render(write_still=True)
        images.append(sc.render.filepath)
    for o in meshes:
        o.color = (1, 1, 1, 1)
    bpy.data.objects.remove(cam)


def main():
    argv = sys.argv[sys.argv.index("--") + 1:]
    job = json.loads(Path(argv[argv.index("--job") + 1]).read_text(encoding="utf-8"))
    report = {"passe": job["passe"], "status": "running", "steps": [], "_t0": time.perf_counter(),
              "blender_version": bpy.app.version_string}
    try:
        if job["passe"] == "rendus":
            passe_rendus(job, report)
        else:
            passe_decoupe(job, report)
        report["status"] = "completed"
    except Exception as exc:
        report["status"] = "failed"
        report["error"] = {"message": str(exc), "traceback": traceback.format_exc()}
    report["duration_s"] = round(time.perf_counter() - report.pop("_t0"), 2)
    Path(job["rapport"]).write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")
    print("L3D_RESULT " + json.dumps({"status": report["status"]}), flush=True)


main()
