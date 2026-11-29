"""Local3D Asset Forge — traitement Blender headless.

Lancement (par l'application) :
    blender.exe --background --factory-startup --python l3d_entry.py -- --job <blender_job.json>

Tous les paramètres viennent de blender_job.json (UTF-8, chemins ABSOLUS : un chemin relatif de
rendu n'écrit rien en headless, sans erreur — constaté au Sprint 0). N'utilise que bpy + stdlib.
Chaque étape imprime « L3D_STEP <nom> » ; la fin imprime « L3D_RESULT <json> ».
"""
import json
import os
import sys
import time
import traceback
from pathlib import Path

sys.dont_write_bytecode = True  # pas de __pycache__ dans l'instantané des scripts du projet
sys.path.insert(0, str(Path(__file__).resolve().parent))

import bpy  # noqa: E402

import l3d_materials  # noqa: E402
import l3d_mesh  # noqa: E402
import l3d_parts  # noqa: E402
import l3d_process  # noqa: E402
import l3d_project  # noqa: E402
import l3d_repair  # noqa: E402
import l3d_review  # noqa: E402


def step(report, name):
    print(f"L3D_STEP {name}", flush=True)
    report["steps"].append({"name": name, "t": round(time.perf_counter() - report["_t0"], 2)})


def main():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    job_path = Path(argv[argv.index("--job") + 1])
    job = json.loads(job_path.read_text(encoding="utf-8"))
    out = job["output"]
    report = {"schema_version": "1.1", "job_id": job["job_id"], "status": "running",
              "blender_version": bpy.app.version_string, "profile": job["profile"]["id"],
              "steps": [], "warnings": [], "_t0": time.perf_counter()}
    try:
        profile, slug = job["profile"], job["asset_slug"]
        step(report, "scene_reset")
        l3d_process.reset_scene()
        if job["input"].get("keep_parts"):   # générateur CAO : pièces séparées, aucune fusion ni remaillage
            l3d_parts.run(job, report, step)
            return

        step(report, "import")
        obj = l3d_process.import_mesh(job["input"]["mesh_path"], slug, report)
        report["input"] = l3d_process.mesh_stats(obj)

        if profile.get("rename", True):
            step(report, "rename")
            l3d_process.rename(obj, slug)
        step(report, "normalize_transforms")
        norm_matrix = l3d_process.normalize(obj, profile.get("target_scale_meters", 1.0),
                              profile.get("normalize_largest_dimension", True), report,
                              upright_relief=bool(profile.get("upright_relief") or profile.get("flat_back")),
                              yaw_deg=float(job["input"].get("yaw_deg", 0.0)))
        bpy.context.view_layer.update()   # dimensions et boîtes à jour après la normalisation
        l3d_review.transform_record(norm_matrix, report)
        version = job.get("processing_version", "v001")
        # RAW : copie intacte, dans le même repère de présentation que le CLEAN (aligné, masqué)
        step(report, "keep_raw")
        raw = l3d_repair.keep_copy(obj, f"OBJ_{slug}_RAW", f"COL_{slug}_RAW")
        step(report, "analyse_before")
        report["before"] = l3d_review.analyse(obj)
        if profile.get("conservative_clean"):
            step(report, "conservative_clean")
            l3d_review.conservative_clean(obj, {
                "delete_loose": profile.get("conservative_delete_loose"), "merge": profile.get("conservative_merge"),
                "merge_ratio": profile.get("merge_ratio"), "dissolve_degenerate": profile.get("conservative_dissolve"),
                "reorient_normals": profile.get("conservative_reorient")}, report)
        if profile.get("remove_small_components"):
            step(report, "remove_small_components")
            l3d_process.remove_small_components(obj, profile.get("small_component_ratio", 0.002), report)
        if profile.get("recalculate_normals", True):
            step(report, "recalculate_normals")
            l3d_process.recalc_normals(obj)

        # ---- réparation + maillage avancé : RAW / CLEAN / REMESH, UV, cuisson ---------------------
        remesh_mode = profile.get("remesh_mode", "none")
        source_color = job["material"].get("source_color")
        if remesh_mode != "none" and profile.get("preserve_attributes") and source_color in ("vertex_color", "texture"):
            report["warnings"].append("Remaillage ignoré : « Préserver couleurs et UV d'origine » est coché "
                                      "(décochez-le pour remailler avec reprojection des couleurs).")
            remesh_mode = "none"
        do_bake = bool(profile.get("bake_textures")) and job.get("mode", "full") == "full"
        if remesh_mode != "none" and source_color == "texture" and not do_bake and job.get("mode", "full") == "full":
            do_bake = True   # un remaillage détruit les UV : seule la cuisson conserve les textures
            report["warnings"].append("Cuisson activée automatiquement : le remaillage détruit les UV d'origine.")
        high = None
        hd = None
        budget = int(profile.get("poly_budget") or 0)
        from_hd = budget > 0 and profile.get("use_hd_source", True) and source_color != "texture"
        if job["input"].get("highpoly_path") and (do_bake or from_hd):
            step(report, "import_highpoly")
            hd = l3d_process.import_highpoly(job["input"]["highpoly_path"], slug, norm_matrix, report)
            if from_hd:
                # Budget : on repart du maillage le plus détaillé (géométrie seule, aucune UV à préserver)
                step(report, "use_hd_source")
                old = obj.data
                obj.data = hd.data.copy()
                obj.data.name = f"ME_{slug}"
                bpy.data.meshes.remove(old)
                report["budget_source"] = "maillage HD"
        if profile.get("repair"):
            step(report, "repair")
            l3d_repair.repair(obj, float(profile.get("merge_ratio", 1e-5)),
                              int(profile.get("fill_holes_max_sides", 32)) if profile.get("fill_holes") else 0, report,
                              cut_non_manifold=bool(profile.get("cut_non_manifold")))
            obj.name = f"OBJ_{slug}_CLEAN_{version}"
        elif profile.get("fill_holes"):
            step(report, "fill_holes")
            l3d_mesh.fill_holes(obj, int(profile.get("fill_holes_max_sides", 64)), report)
        if profile.get("symmetrize") in ("x", "x_neg"):
            step(report, "symmetrize")
            l3d_mesh.symmetrize(obj, profile["symmetrize"], report)
        if remesh_mode != "none":
            step(report, "keep_clean")
            high = l3d_repair.keep_copy(obj, f"OBJ_{slug}_CLEAN_{version}" if profile.get("repair")
                                        else f"OBJ_{slug}_highpoly", f"COL_{slug}_CLEAN")
            obj.name = f"OBJ_{slug}_REMESH_{version}"
            step(report, f"remesh_{remesh_mode}")
            l3d_mesh.remesh(obj, remesh_mode, int(profile.get("remesh_resolution", 200)),
                            int(profile.get("quad_target_faces", 8000)), report,
                            timeout_s=float(profile.get("quadriflow_timeout_s", 120)))
            l3d_process.recalc_normals(obj)
        if profile.get("flat_back"):   # après remaillage (maillage fermé), AVANT décimation : coupe nette
            step(report, "flat_back")
            l3d_mesh.flat_back(obj, float(profile.get("flat_back_depth", 0.6)), report)
        quadriflow_failed = remesh_mode == "quadriflow" and not (report.get("remesh") or {}).get("quadriflow_ok")
        if quadriflow_failed and budget <= 0:   # jamais livrer le voxel brut (des centaines de milliers de faces)
            budget = 2 * int(profile.get("quad_target_faces", 8000))
        if budget > 0 and (remesh_mode != "quadriflow" or quadriflow_failed):
            if hd is None and bpy.data.objects.get(f"OBJ_{slug}_RAW") is None:   # référence pour mesurer l'écart
                l3d_repair.keep_copy(obj, f"OBJ_{slug}_RAW", f"COL_{slug}_RAW")
            step(report, "poly_budget")
            l3d_mesh.apply_budget(obj, budget, report)
        if remesh_mode != "none":
            if remesh_mode == "voxel" and profile.get("decimation_enabled"):
                # sur la copie REMESH (RAW et CLEAN intactes) : décimer AVANT UV et cuisson (bien plus rapide)
                step(report, "decimation_after_voxel")
                l3d_process.add_decimation(obj, profile.get("decimation_target_triangles", 0), report)
                l3d_process.apply_modifier(obj, "L3D_Decimate")
                report["decimation"]["note"] = "appliquée sur la copie REMESH avant UV / cuisson (RAW et CLEAN intactes)"
        if profile.get("smooth_iterations", 0):
            step(report, "smooth")
            l3d_mesh.smooth(obj, int(profile["smooth_iterations"]))
        do_project = bool(profile.get("project_source")) and job["input"].get("source_image")             and job.get("mode", "full") == "full"
        if profile.get("uv_unwrap") or do_bake or (do_project and not obj.data.uv_layers):
            if profile.get("uv_unwrap") or remesh_mode != "none" or not obj.data.uv_layers:
                step(report, "uv_unwrap")
                l3d_mesh.uv_unwrap(obj, float(profile.get("uv_angle_deg", 66.0)),
                                   float(profile.get("uv_margin", 0.01)), report)
            else:
                report["uv"] = {"existing_before": [u.name for u in obj.data.uv_layers], "generated": False}
        material_spec = dict(job["material"])
        if do_bake:
            step(report, "bake_textures")
            # source de cuisson : maillage HD (le plus détaillé) > copie CLEAN > objet lui-même
            maps = l3d_mesh.bake_textures(high or obj, obj, slug, out["textures_dir"],
                                          int(profile.get("bake_resolution", 2048)),
                                          bool(profile.get("bake_normal", True)) and (high is not None or hd is not None),
                                          report, normal_source=hd, bake_height=bool(profile.get("bake_height")),
                                          bake_color=bool(profile.get("bake_color", False)),
                                          cage=(report.get("remesh") or {}).get("voxel_size", 0) * 3 or None)
            if "base_color" in maps:
                material_spec["source_color"] = "texture"
            names = {"base_color": ("Base Color", "BaseColor"), "normal": ("Normal", "Normal"), "height": ("Height", "Height")}
            material_spec["maps"] = {
                k: {"path": p, "socket": names[k][0], "colorspace": "sRGB" if k == "base_color" else "Non-Color",
                    "image_name": f"TEX_{slug}_{names[k][1]}"}
                for k, p in maps.items()}
            if "height" in maps:
                material_spec["displacement_scale"] = report["height_map"]["displacement_scale"]
                material_spec["true_displacement"] = bool(profile.get("true_displacement"))
                if profile.get("true_displacement"):
                    l3d_mesh.add_render_subdivision(obj, int(profile.get("render_subdiv", 2)))
                    if remesh_mode != "quadriflow":
                        report["warnings"].append("Displacement réel sans retopologie quads : des fissures peuvent "
                                                  "apparaître aux coutures UV (préférez le mode relief/bump).")
            if "base_color" not in maps and high is not None and source_color == "vertex_color":
                step(report, "transfer_vertex_colors")
                l3d_mesh.transfer_vertex_colors(high, obj, report)
        elif high is not None:
            step(report, "transfer_vertex_colors")
            l3d_mesh.transfer_vertex_colors(high, obj, report)
        report["warnings"] += report.pop("warnings_mesh", [])
        ref = hd or bpy.data.objects.get(f"OBJ_{slug}_RAW")
        if ref is not None:
            step(report, "deviation")
            l3d_mesh.measure_deviation(ref, obj, report)
        step(report, "topology_check")
        if profile.get("conservative_clean"):   # constats précis, sans suggestion destructive dans le résultat
            l3d_repair.final_check(obj, remesh_mode != "none", {"warnings": []})
            report["topology_final"] = l3d_repair.metrics(obj)
        else:
            l3d_repair.final_check(obj, remesh_mode != "none", report)

        if profile.get("apply_shading", True):   # nettoyage conservateur : ombrage gardé tel qu'importé
            step(report, "shading")
            l3d_process.shade(obj, profile.get("auto_smooth", False), profile.get("auto_smooth_angle_deg", 40.0))
        if profile.get("decimation_enabled") and remesh_mode == "none":
            step(report, "decimation")
            l3d_process.add_decimation(obj, profile.get("decimation_target_triangles", 0), report)
        elif profile.get("decimation_enabled"):
            report.setdefault("decimation", {"applied": False, "note": "ignorée : QuadriFlow fixe déjà la densité"})

        if job.get("mode", "full") == "full":
            step(report, "material")
            report["material"] = l3d_materials.build(obj, material_spec, slug, out.get("textures_dir"), report)
            if do_project:
                step(report, "project_source_image")
                l3d_project.project_source(obj, obj.data.materials[0], slug, job["input"]["source_image"],
                                           {k: v for k, v in profile.items() if k.startswith("proj_")},
                                           out["textures_dir"], int(profile.get("bake_resolution", 2048)), report)
        if profile.get("conservative_clean"):
            l3d_review.organise(raw, obj, slug, version, {
                "source_mesh": job["input"]["mesh_path"], "source_sha256": (job.get("source") or {}).get("raw_sha256"),
                "processing_version": version, "profile": profile["id"],
                "operations": [o["op"] for o in report.get("operations", [])]})
        step(report, "analyse_after")
        report["after"] = l3d_review.analyse(obj, evaluated=True)
        if profile.get("conservative_clean"):
            report["findings"], report["advanced_suggestions"] = l3d_review.findings(report["after"],
                                                                                     report.get("operations", []))
            step(report, "identity_check")
            report["identity"] = l3d_review.identity_check(raw, obj)
        if out.get("raw_view_glb"):
            step(report, "export_raw_view")
            l3d_review.export_raw_view(raw, out["raw_view_glb"], report)
        if job.get("mode", "full") == "full" and (out.get("preview_raw_path") or out.get("preview_clean_path")):
            step(report, "control_previews")
            l3d_review.comparable_previews(raw, obj, {"raw": out.get("preview_raw_path"),
                                                      "clean": out.get("preview_clean_path")},
                                           job.get("preview_resolution", 768), report)
        if profile.get("create_preview_scene", True) and job.get("mode", "full") == "full":
            step(report, "preview_scene")
            l3d_process.preview_scene(obj, slug, profile.get("create_ground_plane", False))
            if profile.get("render_preview", True) and out.get("preview_path"):
                step(report, "render_preview")
                l3d_process.render_preview(out["preview_path"], job.get("preview_resolution", 768))
                report["preview"] = out["preview_path"]

        step(report, "save_blend")
        l3d_process.save_blend(out["blend_path"])
        report["blend"] = out["blend_path"]

        step(report, "export_glb")
        report["export"] = l3d_process.export_glb(obj, out["glb_path"], report)
        report["output"] = l3d_process.mesh_stats(obj, evaluated=True)
        report["status"] = "completed"
    except Exception as exc:  # le rapport d'échec est toujours écrit
        report["status"] = "failed"
        report["error"] = {"type": type(exc).__name__, "message": str(exc), "traceback": traceback.format_exc()}
        print(traceback.format_exc(), file=sys.stderr, flush=True)
    finally:
        report["duration_s"] = round(time.perf_counter() - report.pop("_t0"), 2)
        rp = Path(out["report_path"])
        rp.parent.mkdir(parents=True, exist_ok=True)
        tmp = rp.with_suffix(".tmp")
        tmp.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, rp)
        print("L3D_RESULT " + json.dumps({"status": report["status"], "report": str(rp)}), flush=True)
    if report["status"] != "completed":
        sys.exit(1)


main()
