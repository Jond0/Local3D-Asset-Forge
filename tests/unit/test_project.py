import json
from pathlib import Path

import pytest

from app.core.errors import L3DError
from app.domain.project import JobState
from app.services.project_service import ProjectService


def test_create_open_roundtrip(tmp_path: Path):
    ps = ProjectService.create(tmp_path, "Robot rouillé #01")
    assert ps.root.name == "robot_rouille_01"
    for d in ("source/original", "generated", "processed", "blender/scenes", "logs", "metadata"):
        assert (ps.root / d).is_dir()
    data = json.loads((ps.root / "project.json").read_text(encoding="utf-8"))
    assert data["schema_version"] == "1.0" and data["asset_slug"] == "robot_rouille_01"
    again = ProjectService.open(ps.root)
    assert again.project.project_id == ps.project.project_id


def test_same_name_creates_new_folder(tmp_path: Path):
    a = ProjectService.create(tmp_path, "Vase")
    b = ProjectService.create(tmp_path, "Vase")
    assert a.root != b.root


def test_run_ids_are_never_reused(tmp_path: Path):
    ps = ProjectService.create(tmp_path, "P")
    r1 = ps.allocate_run("triposr", "", {})
    r2 = ps.allocate_run("triposr", "", {})
    assert (r1.run_id, r2.run_id) == ("run_001", "run_002")
    ps.soft_delete_run(r2)
    assert (ps.root / "generated" / "_trash" / "triposr_run_002").exists()
    r3 = ps.allocate_run("triposr", "", {})
    assert r3.run_id == "run_003"


def test_processing_versions_increment(tmp_path: Path):
    ps = ProjectService.create(tmp_path, "P")
    run = ps.allocate_run("triposr", "", {})
    v1, d1 = ps.allocate_processing_version(run)
    v2, d2 = ps.allocate_processing_version(run)
    assert (v1, v2) == ("v001", "v002") and d1 != d2


def test_interrupted_job_marked_failed_on_reopen(tmp_path: Path):
    ps = ProjectService.create(tmp_path, "P")
    run = ps.allocate_run("triposr", "", {})
    run.status = JobState.RUNNING
    ps.save()
    again = ProjectService.open(ps.root)
    assert again.project.runs[0].status == JobState.FAILED
    assert "interrompue" in again.project.runs[0].error["message"]


def test_invalid_project_json(tmp_path: Path):
    ps = ProjectService.create(tmp_path, "P")
    (ps.root / "project.json").write_text("{pas du json", encoding="utf-8")
    with pytest.raises(L3DError):
        ProjectService.open(ps.root)


def test_export_sources_only_validated_versions(tmp_path: Path):
    from app.domain.project import ProcessingRecord
    from app.services import export_service
    ps = ProjectService.create(tmp_path, "P")
    run = ps.allocate_run("triposr", "", {})
    run.raw_output = "generated/triposr/run_001/raw.glb"
    run.processings = [ProcessingRecord(version="v001", job_id="j", profile_id="standard", status=JobState.COMPLETED,
                                        clean_glb="a.glb"),
                       ProcessingRecord(version="v002", job_id="j", profile_id="standard", status=JobState.COMPLETED,
                                        clean_glb="b.glb", validated=True)]
    keys = [k for k, _, _ in export_service.sources(run)]
    assert keys == ["raw", "blender:v002"]
    assert {f.ext for f in export_service.FORMATS} >= {".glb", ".fbx", ".obj", ".usdz", ".stl"}


def test_open_finds_project_inside_unzipped_folder(tmp_path: Path):
    # zip Google Drive extrait : test1-2026…-001\test1\project.json
    wrapper = tmp_path / "test1-20261009T215116Z-1-001"
    ps = ProjectService.create(wrapper, "test1")
    assert ProjectService.open(wrapper).root == ps.root


def test_open_refuses_ambiguous_folder(tmp_path: Path):
    ProjectService.create(tmp_path, "A")
    ProjectService.create(tmp_path, "B")
    with pytest.raises(L3DError, match="Plusieurs projets"):
        ProjectService.open(tmp_path)


def test_open_without_project_explains_zip(tmp_path: Path):
    with pytest.raises(L3DError) as err:
        ProjectService.open(tmp_path)
    assert "zip" in err.value.suggestion


def test_new_project_defaults_to_trellis2(tmp_path: Path):
    """TRELLIS.2 est dans la base installée par défaut ; TripoSR (optionnel) ne doit pas être le défaut."""
    from app.domain.project import Project
    assert Project(project_id="p", project_name="p", asset_slug="p").selected_backend == "trellis2"
    assert ProjectService.create(tmp_path, "neuf").project.selected_backend == "trellis2"


def test_existing_project_keeps_its_saved_backend():
    from app.domain.project import Project
    data = Project(project_id="p", project_name="p", asset_slug="p").model_dump(mode="json")
    data["selected_backend"] = "triposr"
    assert Project.model_validate(data).selected_backend == "triposr"
