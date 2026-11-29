"""État partagé de l'interface : configuration, projet ouvert, registre, statuts externes."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal

from app.backends.registry import BackendRegistry
from app.core.config import MachineConfig, push_recent, save_config
from app.domain.project import RunRecord
from app.integrations.blender.detect import BlenderInstall
from app.integrations.comfyui.client import ComfyProcess, ComfyStatus
from app.services.project_service import ProjectService


class AppContext(QObject):
    projectChanged = Signal()
    inputChanged = Signal()                 # image source / préparée modifiée
    recommendationRequested = Signal(dict)  # analyse IA → appliquer pré-réglage + réglages
    runsChanged = Signal()
    runSelected = Signal(str)
    comfyStatusChanged = Signal(object)
    blenderChanged = Signal(object)
    busyChanged = Signal(bool)
    viewRequested = Signal(str, str)        # (chemin GLB absolu, texte d'info)
    pairRequested = Signal(str, str, str, str)   # (GLB A, GLB B, libellé A, libellé B) — même repère

    def __init__(self, cfg: MachineConfig) -> None:
        super().__init__()
        self.cfg = cfg
        self.registry = BackendRegistry()
        self.project: ProjectService | None = None
        self.comfy_status: ComfyStatus | None = None
        self.blender: BlenderInstall | None = None
        self.blender_installs: list[BlenderInstall] = []
        self.comfy_process = ComfyProcess()
        self.gpu: dict[str, Any] = {}
        self._busy = False
        # Auto-test : la configuration de l'utilisateur n'est jamais modifiée (dossier par défaut, projets récents)
        self.persist_config = True

    # ---- projet ---------------------------------------------------------------------
    def set_project(self, ps: ProjectService | None) -> None:
        self.project = ps
        if ps:
            push_recent(self.cfg, ps.root)
            self.save_config()
        self.projectChanged.emit()
        self.runsChanged.emit()
        if ps and ps.project.selected_run_id:
            self.runSelected.emit(ps.project.selected_run_id)

    def save_config(self) -> None:
        if self.persist_config:
            save_config(self.cfg)

    def selected_run(self) -> RunRecord | None:
        if not self.project:
            return None
        return self.project.project.run(self.project.project.selected_run_id)

    def select_run(self, run_id: str) -> None:
        if self.project and self.project.project.selected_run_id != run_id:
            self.project.project.selected_run_id = run_id
            self.project.save()
        self.runSelected.emit(run_id)

    def mesh_report(self, run: RunRecord | None) -> dict[str, Any] | None:
        if not run or not run.mesh_report or not self.project:
            return None
        p = self.project.abs(run.mesh_report)
        return json.loads(p.read_text(encoding="utf-8")) if p and p.exists() else None

    def abs(self, rel: str | None) -> Path | None:
        return self.project.abs(rel) if self.project and rel else None

    # ---- occupation -------------------------------------------------------------------
    @property
    def busy(self) -> bool:
        return self._busy

    def set_busy(self, value: bool) -> None:
        self._busy = value
        self.busyChanged.emit(value)
