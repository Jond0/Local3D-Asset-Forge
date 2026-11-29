"""Phase 2 (premier incrément) : contrat 1.1, états de revue, import manuel versionné, comparaison fixe RAW / CLEAN.
Sans Blender : le traitement réel est couvert par docs/research/spikes/e2e_review.py."""
import json

import numpy as np
import trimesh

from app.core.config import MachineConfig
from app.domain.project import JobState, ProcessingRecord, RunRecord
from app.services import export_service
from app.services.blender_service import BlenderService, file_sha256, load_profiles, planned_operations
from app.services.fidelity import fixed_comparison
from app.services.project_service import ProjectService


def _box(path, extents=(1.0, 0.4, 0.2), shift=(0, 0, 0)):
    m = trimesh.creation.box(extents=extents)
    m.apply_translation(shift)
    m.export(path)
    return path


def _project(tmp_path):
    ps = ProjectService.create(tmp_path / "Projet été é", "Cassette à tester")   # espaces et accents
    run_dir = ps.root / "generated" / "trellis2" / "run_001"
    run_dir.mkdir(parents=True)
    raw = _box(run_dir / "raw.glb")
    run = RunRecord(run_id="run_001", backend_id="trellis2", job_id="j", status=JobState.COMPLETED,
                    run_dir=ps.rel(run_dir), raw_output=ps.rel(raw))
    ps.project.runs.append(run)
    ps.save()
    return ps, run


def test_conservative_profile_never_removes_or_reshapes():
    prof = load_profiles()["nettoyage_conservateur"]
    assert prof["conservative_clean"] and prof["merge_ratio"] == 1e-6
    # par défaut : aucune soudure, aucune dissolution, aucune réorientation ; seule la géométrie sans faces
    assert prof["conservative_delete_loose"] and not prof["conservative_merge"]
    assert not prof["conservative_dissolve"] and not prof["conservative_reorient"]
    for key in ("remove_small_components", "repair", "fill_holes", "decimation_enabled", "cut_non_manifold"):
        assert not prof.get(key), key
    assert prof["remesh_mode"] == "none" and not prof["smooth_iterations"] and not prof["poly_budget"]
    ops = [o["op"] for o in planned_operations(prof)]
    assert ops == ["normalize_presentation", "analyse_before", "delete_loose", "analyse_after"]
    explicit = planned_operations({**prof, "conservative_merge": True, "conservative_reorient": True})
    assert [o["op"] for o in explicit if o.get("explicit")] == ["merge_by_distance", "reorient_normals"]
    std = [o["op"] for o in planned_operations(load_profiles()["standard"])]
    assert "remove_small_components" in std and std[-1] == "analyse_after"   # avant / après pour tous les profils


def test_old_projects_keep_their_validation_and_new_states():
    old = ProcessingRecord.model_validate({"version": "v001", "job_id": "j", "profile_id": "standard",
                                           "status": "COMPLETED", "validated": True})
    assert old.review_state == "validée" and old.source == "blender" and old.warnings == []
    old.rejected, old.validated = True, False
    assert old.review_state == "rejetée"


def test_rejected_version_is_never_exported(tmp_path):
    ps, run = _project(tmp_path)
    run.processings += [ProcessingRecord(version="v001", job_id="a", profile_id="p", status=JobState.COMPLETED,
                                         clean_glb=run.raw_output, validated=True, rejected=True),
                        ProcessingRecord(version="v002", job_id="b", profile_id="p", status=JobState.COMPLETED,
                                         clean_glb=run.raw_output, validated=True)]
    keys = [k for k, _, _ in export_service.sources(run)]
    assert keys == ["raw", "blender:v002"]


def test_manual_import_creates_version_keeps_file_and_never_rescales(tmp_path):
    ps, run = _project(tmp_path)
    vdir = ps.root / "processed" / "run_001" / "v001"
    vdir.mkdir(parents=True)
    clean = _box(vdir / "clean.glb")
    raw_view = _box(vdir / "raw_view.glb")
    parent = ProcessingRecord(version="v001", job_id="a", profile_id="nettoyage_conservateur",
                              status=JobState.COMPLETED, clean_glb=ps.rel(clean), raw_view_glb=ps.rel(raw_view))
    run.processings.append(parent)
    raw_sha = file_sha256(ps.abs(run.raw_output))
    edited = _box(tmp_path / "retouche Blender é.glb", extents=(2.0, 0.8, 0.4))     # échelle × 2 (non corrigée)
    svc = BlenderService(ps, MachineConfig())
    rec = svc.import_manual(run, edited, parent)
    assert rec.version == "v002" and rec.source == "manual_import" and rec.parent_version == "v001"
    copied = ps.abs(rec.clean_glb)
    assert copied.read_bytes() == edited.read_bytes() and rec.source_sha256 == file_sha256(edited)
    assert any("Échelle différente" in w and "aucune renormalisation" in w for w in rec.warnings)
    assert ps.abs(rec.comparison).exists() and parent.status == JobState.COMPLETED       # v001 intacte
    assert file_sha256(ps.abs(run.raw_output)) == raw_sha                                  # RAW intact
    reopened = ProjectService.open(ps.root).project.run("run_001")
    assert [p.version for p in reopened.processings] == ["v001", "v002"]


def test_fixed_comparison_does_not_realign(tmp_path):
    a = _box(tmp_path / "a.glb")
    same = fixed_comparison(a, _box(tmp_path / "b.glb"), tmp_path / "c1")
    assert all(v["iou"] > 0.99 for v in same["views"].values())
    moved = fixed_comparison(a, _box(tmp_path / "m.glb", shift=(0.3, 0, 0)), tmp_path / "c2")   # décalé
    assert moved["views"]["face"]["iou"] < 0.8                                                 # pas réaligné
    thin = fixed_comparison(a, _box(tmp_path / "t.glb", extents=(1.0, 0.4, 0.1)), tmp_path / "c3")
    assert thin["views"]["cote"]["iou"] < 0.9                                                  # proportions visibles
    files = json.loads((tmp_path / "c3" / "comparaison.json").read_text(encoding="utf-8"))
    assert set(files["views"]) == {"face", "cote", "dessus"}
    assert (tmp_path / "c3" / "face_superposition.png").exists()


def test_silhouette_fidelity_saves_its_evidence(tmp_path):
    from PIL import Image

    from app.services.fidelity import BASIS, silhouette_fidelity
    glb = _box(tmp_path / "box.glb", extents=(1.0, 0.5, 0.2))
    a = np.zeros((200, 200, 4), np.uint8)
    a[50:150, 0:200, 3] = 255
    a[50:150, :, :3] = 128
    Image.fromarray(a).save(tmp_path / "ref.png")
    r = silhouette_fidelity(glb, tmp_path / "ref.png", save_dir=tmp_path / "sil")
    assert r["basis"] == BASIS and r["iou"] > 0.9
    for f in ("masque_reference.png", "silhouette_retenue.png", "superposition.png", "silhouette.json"):
        assert (tmp_path / "sil" / f).exists()
