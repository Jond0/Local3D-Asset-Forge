"""Modèle de project.json. Tous les chemins sont relatifs au dossier projet (POSIX)."""
from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from app.core.version import APP_VERSION, PROJECT_SCHEMA_VERSION
from app.domain.image import PrepSettings


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class JobState(StrEnum):
    QUEUED = "QUEUED"
    PREPARING_INPUT = "PREPARING_INPUT"
    UPLOADING = "UPLOADING"
    SUBMITTED = "SUBMITTED"
    RUNNING = "RUNNING"
    COLLECTING_OUTPUTS = "COLLECTING_OUTPUTS"
    POSTPROCESSING = "POSTPROCESSING"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"

    @property
    def terminal(self) -> bool:
        return self in (JobState.COMPLETED, JobState.CANCELLED, JobState.FAILED)


class ProcessingRecord(BaseModel):
    """Un traitement Blender versionné d'un run (processed/<run>/vNNN)."""
    version: str                              # "v001"
    job_id: str
    profile_id: str
    created_at: str = Field(default_factory=now_iso)
    status: JobState = JobState.QUEUED
    blend: str | None = None
    clean_glb: str | None = None
    preview: str | None = None
    report: str | None = None
    job_file: str | None = None
    error: dict[str, Any] | None = None
    validated: bool = False                  # seule une version validée peut être exportée
    rejected: bool = False                   # rejetée : gardée dans l'historique, jamais exportée ; réhabilitable
    source: str = "blender"                  # blender (traitement) | manual_import (mesh retouché importé)
    parent_version: str | None = None        # version dont dérive un import manuel
    source_file: str | None = None           # import manuel : fichier fourni, conservé dans la version
    source_sha256: str | None = None
    raw_view_glb: str | None = None          # RAW dans le même repère de présentation que le CLEAN (viewer A/B)
    preview_raw: str | None = None           # aperçus de contrôle : même caméra, lumière, matériau gris
    preview_clean: str | None = None
    comparison: str | None = None            # comparaison fixe RAW / CLEAN (silhouettes, statistiques)
    warnings: list[str] = Field(default_factory=list)
    pieces_blend: str | None = None          # découpe en pièces (IA) de cette version : un objet par pièce
    pieces_glb: str | None = None
    pieces_report: str | None = None

    @property
    def review_state(self) -> str:
        """« validée », « rejetée » ou « à examiner » (traitements terminés seulement)."""
        if self.rejected:
            return "rejetée"
        return "validée" if self.validated else "à examiner"


class RunRecord(BaseModel):
    run_id: str                               # "run_001"
    run_name: str = ""
    backend_id: str
    job_id: str
    created_at: str = Field(default_factory=now_iso)
    status: JobState = JobState.QUEUED
    params: dict[str, Any] = Field(default_factory=dict)
    input_image: str | None = None
    run_dir: str | None = None
    native_output: str | None = None          # ex. raw_native.obj
    raw_output: str | None = None             # raw.glb (pivot)
    highpoly_output: str | None = None        # maillage HD avant décimation (référence de cuisson)
    mesh_report: str | None = None
    comfyui_prompt_id: str | None = None
    duration_s: float | None = None
    accepted: bool = False
    deleted: bool = False
    error: dict[str, Any] | None = None
    processings: list[ProcessingRecord] = Field(default_factory=list)


class ProjectSettings(BaseModel):
    target_renderer: str = "CYCLES_EEVEE"
    target_scale_meters: float = 1.0
    postprocess_profile: str = "standard"


class Project(BaseModel):
    schema_version: str = PROJECT_SCHEMA_VERSION
    project_id: str
    project_name: str
    asset_slug: str
    created_at: str = Field(default_factory=now_iso)
    updated_at: str = Field(default_factory=now_iso)
    app_version: str = APP_VERSION
    blender_version: str = ""
    source_image: str | None = None           # source/original/…
    prepared_image: str | None = None         # source/prepared/…
    input_choice: str = "prepared"            # prepared | original | cutout
    prep_settings: PrepSettings = Field(default_factory=PrepSettings)
    preset_id: str | None = None
    extra_views: dict[str, str] = Field(default_factory=dict)   # left / back / right → source/views/…
    analysis: dict[str, Any] | None = None    # analyse IA de l'image (Qwen3-VL)
    analysis_mode: str = "forme"              # obsolète depuis 0.11 (mode avancé supprimé) ; gardé pour lire les anciens projets
    advanced: dict[str, Any] | None = None    # obsolète depuis 0.11 (vues générées supprimées) ; anciens projets
    selected_backend: str = "trellis2"
    selected_run_id: str | None = None
    settings: ProjectSettings = Field(default_factory=ProjectSettings)
    runs: list[RunRecord] = Field(default_factory=list)

    def run(self, run_id: str | None) -> RunRecord | None:
        return next((r for r in self.runs if r.run_id == run_id), None)

    def visible_runs(self) -> list[RunRecord]:
        return [r for r in self.runs if not r.deleted]
