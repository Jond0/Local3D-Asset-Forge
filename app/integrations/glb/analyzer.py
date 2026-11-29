"""Analyse d'un GLB : géométrie (trimesh) + métadonnées glTF (pygltflib) → rapport JSON + score indicatif."""
from __future__ import annotations

import struct
from pathlib import Path
from typing import Any

import numpy as np
import pygltflib
import trimesh

from app.core.errors import ErrorCategory, L3DError

TRI_HIGH = 300_000
TRI_PROFILE_LIMITS = {"vj_leger": 40_000, "jeu_leger": 20_000, "standard": 150_000}
TEXTURE_MAX_PX = 8192


def _image_size(gltf: pygltflib.GLTF2, image: pygltflib.Image) -> tuple[int, int] | None:
    """Lit largeur/hauteur d'une image PNG/JPEG embarquée dans le buffer binaire."""
    try:
        if image.bufferView is None:
            return None
        bv = gltf.bufferViews[image.bufferView]
        blob = gltf.binary_blob()[bv.byteOffset or 0:(bv.byteOffset or 0) + bv.byteLength]
        if blob[:8] == b"\x89PNG\r\n\x1a\n":
            return struct.unpack(">II", blob[16:24])
        if blob[:2] == b"\xff\xd8":
            i = 2
            while i < len(blob) - 9:
                if blob[i] != 0xFF:
                    i += 1
                    continue
                marker, length = blob[i + 1], struct.unpack(">H", blob[i + 2:i + 4])[0]
                if marker in (0xC0, 0xC1, 0xC2):
                    h, w = struct.unpack(">HH", blob[i + 5:i + 9])
                    return w, h
                i += 2 + length
    except Exception:
        return None
    return None


def count_components(mesh: trimesh.Trimesh) -> int:
    """Nombre d'îlots de faces connectées (graphe d'adjacence, scipy ; sans construire de sous-meshes)."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    # Les exporteurs dupliquent les sommets aux arêtes vives / coutures : on les refusionne d'abord.
    mesh = trimesh.Trimesh(vertices=mesh.vertices, faces=mesh.faces, process=False)
    mesh.merge_vertices(merge_tex=True, merge_norm=True)
    n = len(mesh.faces)
    adj = mesh.face_adjacency
    if len(adj) == 0:
        return n
    graph = coo_matrix((np.ones(len(adj)), (adj[:, 0], adj[:, 1])), shape=(n, n))
    return int(connected_components(graph, directed=False)[0])


def topology_defects(mesh: trimesh.Trimesh) -> dict[str, Any]:
    """Défauts topologiques mesurés (sommets refusionnés) + score de défauts 0–100 et constat descriptif.

    Rien n'est déclenché ni recommandé automatiquement (ni profil de réparation, ni remaillage) : le nombre de
    composants ou de bords ouverts ne suffit pas à juger qu'une réparation est nécessaire. Les champs
    recommend_repair / recommend_remesh sont gardés pour lire les anciens rapports, toujours False."""
    m = trimesh.Trimesh(vertices=mesh.vertices, faces=mesh.faces, process=False)
    m.merge_vertices(merge_tex=True, merge_norm=True)
    faces = len(m.faces)
    edges = np.sort(m.edges, axis=1)
    _, counts = np.unique(edges, axis=0, return_counts=True)
    boundary = int((counts == 1).sum())
    non_manifold = int((counts > 2).sum())
    degenerate = int((m.area_faces < 1e-14).sum())
    ext = np.sort(m.extents)
    thinness = float(ext[0] / ext[-1]) if ext[-1] > 0 else 1.0
    comps = count_components(m)
    per_10k = 10_000 / max(faces, 1)
    score = min(100, round(non_manifold * per_10k * 4 + boundary * per_10k * 1.5 + degenerate * per_10k * 2
                           + max(0, comps - 1) * 2))
    parts = []
    if boundary:
        parts.append(f"{boundary} arêtes de bord (bords ouverts)")
    if non_manifold:
        parts.append(f"{non_manifold} arêtes partagées par plus de deux faces")
    if degenerate:
        parts.append(f"{degenerate} faces dégénérées")
    if comps > 1:
        parts.append(f"{comps} composants")
    rec = ("Constat (sommets soudés pour la mesure) : " + ", ".join(parts) + ". Aucune réparation appliquée ; "
           "ces comptes ne disent pas si un élément est voulu (pièce séparée, ouverture) ou accidentel.") if parts else ""
    return {"non_manifold_edges": non_manifold, "boundary_edges": boundary, "holes_estimate": max(0, boundary // 12),
            "degenerate_faces": degenerate, "components": comps, "thinness": round(thinness, 4),
            "defect_score": score, "recommend_repair": False, "recommend_remesh": False, "recommendation": rec}


def analyze_glb(path: Path, profile_id: str = "standard") -> dict[str, Any]:
    path = Path(path)
    if not path.exists() or path.stat().st_size < 20:
        raise L3DError(ErrorCategory.INVALID_GLB, f"Fichier GLB absent ou incomplet : {path.name}")
    try:
        gltf = pygltflib.GLTF2().load(str(path))
        scene = trimesh.load(path, force="scene", process=False)
    except Exception as exc:
        raise L3DError(ErrorCategory.INVALID_GLB, f"GLB illisible : {path.name}", original=str(exc)) from exc

    meshes = [g for g in scene.geometry.values() if isinstance(g, trimesh.Trimesh)]
    combined = trimesh.util.concatenate(meshes) if meshes else None

    attrs = set()
    for m in gltf.meshes:
        for p in m.primitives:
            attrs |= {k for k, v in vars(p.attributes).items() if v is not None}

    materials = []
    for mat in gltf.materials:
        pbr = mat.pbrMetallicRoughness
        materials.append({
            "name": mat.name or "",
            "base_color_texture": bool(pbr and pbr.baseColorTexture),
            "metallic_roughness_texture": bool(pbr and pbr.metallicRoughnessTexture),
            "normal_texture": bool(mat.normalTexture),
            "emissive_texture": bool(mat.emissiveTexture),
            "occlusion_texture": bool(mat.occlusionTexture),
            "alpha_mode": mat.alphaMode or "OPAQUE",
        })
    textures = []
    for img in gltf.images:
        size = _image_size(gltf, img)
        textures.append({"name": img.name or "", "mime": img.mimeType or "", "embedded": img.bufferView is not None,
                         "width": size[0] if size else None, "height": size[1] if size else None})

    tri = int(len(combined.faces)) if combined is not None else 0
    verts = int(len(combined.vertices)) if combined is not None else 0
    ext = [round(float(x), 4) for x in combined.extents] if combined is not None and verts else [0, 0, 0]
    components = count_components(combined) if combined is not None and tri else 0
    watertight = bool(combined.is_watertight) if combined is not None and tri else False
    has_vc = "COLOR_0" in attrs

    w: list[str] = []
    if tri == 0:
        w.append("Le mesh est vide.")
    if "TEXCOORD_0" not in attrs:
        w.append("Aucune coordonnée UV : les textures image ne sont pas applicables (couleurs de sommets uniquement).")
    if "NORMAL" not in attrs:
        w.append("Pas de normales dans le fichier : elles seront recalculées dans Blender.")
    if not gltf.materials:
        w.append("Aucun matériau dans le fichier : un matériau sera créé dans Blender.")
    if not gltf.textures:
        w.append("Aucune texture." + (" La couleur provient des sommets." if has_vc else ""))
    elif not any(m["normal_texture"] for m in materials):
        w.append("Aucune carte normale.")
    if gltf.textures and not any(m["metallic_roughness_texture"] for m in materials):
        w.append("Aucune carte roughness/metallic.")
    for t in textures:
        if t["width"] and max(t["width"], t["height"]) > TEXTURE_MAX_PX:
            w.append(f"Texture très grande ({t['width']}×{t['height']}).")
        if not t["embedded"]:
            w.append(f"Texture externe non embarquée : {t['name'] or '?'}.")
    if tri > TRI_HIGH:
        w.append(f"Nombre de triangles élevé ({tri:,}).".replace(",", " "))
    limit = TRI_PROFILE_LIMITS.get(profile_id)
    if limit and tri > limit:
        w.append(f"Le mesh est trop dense pour le profil sélectionné ({tri:,} > {limit:,} triangles) : "
                 "la décimation s'appliquera.".replace(",", " "))
    if verts:
        big = max(ext)
        if big < 0.01 or big > 100:
            w.append(f"Dimensions hors normes (plus grande dimension : {big}).")
        elif abs(big - 1.0) > 0.05:
            w.append("Les dimensions ne sont pas normalisées (elles le seront dans Blender).")
    if components > 50:
        w.append(f"Nombreux éléments séparés ({components}).")
    topo = topology_defects(combined) if combined is not None and tri else {}
    if topo:
        if topo["non_manifold_edges"]:
            w.append(f"{topo['non_manifold_edges']} arêtes non-manifold (surfaces doubles, lambeaux, coques internes).")
        if topo["boundary_edges"]:
            w.append(f"{topo['boundary_edges']} arêtes de bord : le mesh a des trous ({topo['holes_estimate']} environ).")
        if topo["degenerate_faces"]:
            w.append(f"{topo['degenerate_faces']} faces dégénérées (aire nulle).")
        if topo["thinness"] < 0.08:
            w.append(f"Objet très mince ({topo['thinness'] * 100:.0f} % d'épaisseur) : risque de double coque et "
                     "de faces vues de dos ; vérifiez le mode « Orientation des faces » du viewer.")
        if topo["recommendation"]:
            w.append(topo["recommendation"])
    elif tri and not watertight:
        w.append("Mesh non étanche (non-manifold ou trous).")
    if any(m["alpha_mode"] != "OPAQUE" for m in materials) and not any(m["base_color_texture"] for m in materials):
        w.append("Mode alpha déclaré sans texture : transparence probablement inexploitable.")

    report = {
        "file_name": path.name,
        "file_size_mb": round(path.stat().st_size / 1_048_576, 2),
        "mesh_count": len(meshes),
        "material_count": len(gltf.materials),
        "texture_count": len(gltf.textures),
        "vertex_count": verts,
        "triangle_count": tri,
        "connected_components": components,
        "watertight": watertight,
        "has_uvs": "TEXCOORD_0" in attrs,
        "has_normals": "NORMAL" in attrs,
        "has_vertex_colors": has_vc,
        "topology": topo,
        "bounds": dict(zip("xyz", ext)),
        "orientation": {"up_axis": "Y", "forward_axis": "-Z"},  # convention glTF 2.0
        "materials": materials,
        "textures": textures,
        "color_source": "texture" if any(m["base_color_texture"] for m in materials)
        else ("vertex_color" if has_vc else "constant"),
        "pbr_status": "PBR texturé" if any(m["base_color_texture"] for m in materials) else "Non (pas de cartes PBR)",
        "warnings": w,
    }
    report["quality"] = quality_score(report)
    return report


def quality_score(r: dict[str, Any]) -> dict[str, Any]:
    """Score indicatif, uniquement à partir de mesures. Ne juge pas la qualité artistique."""
    tri = r["triangle_count"]
    mesh = 100
    if tri == 0:
        mesh = 0
    else:
        mesh -= 0 if r["watertight"] else 15
        mesh -= min(30, max(0, r["connected_components"] - 1) * 2)
        mesh -= 15 if tri > TRI_HIGH else 0
        mesh -= 0 if r["has_normals"] else 5
        mesh -= round((r.get("topology") or {}).get("defect_score", 0) * 0.5)
    mats = r["materials"]
    material = 20 if r["has_vertex_colors"] else 0
    if mats:
        material = max(material, 30)
    if any(m["base_color_texture"] for m in mats):
        material = 60
        material += 15 if any(m["metallic_roughness_texture"] for m in mats) else 0
        material += 15 if any(m["normal_texture"] for m in mats) else 0
        material += 10 if r["has_uvs"] else 0
    sizes = [max(t["width"] or 0, t["height"] or 0) for t in r["textures"]]
    if sizes:
        texture = 100 if 1024 <= max(sizes) <= 4096 else (60 if max(sizes) < 1024 else 75)
    else:
        texture = 40 if r["has_vertex_colors"] else 0
    big = max(r["bounds"].values()) if tri else 0
    scene = 100 if tri else 0
    scene -= 0 if 0.01 <= big <= 100 else 30
    scene -= 0 if r["mesh_count"] <= 3 else 10
    scores = {"mesh_integrity": max(0, mesh), "material_completeness": min(100, material),
              "texture_quality": texture, "scene_readiness": max(0, scene)}
    return {"quality_score": round(float(np.mean(list(scores.values())))), "scores": scores,
            "basis": "triangles, composantes, étanchéité, normales, UV, matériaux, textures, dimensions"}
