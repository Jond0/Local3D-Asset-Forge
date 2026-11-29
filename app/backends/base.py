"""Abstraction des backends IA. L'interface ne connaît que ces types : aucun `if backend == …`."""
from __future__ import annotations

import abc
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Literal

from app.domain.material import AssetMaterialData


@dataclass(frozen=True)
class BackendCapabilities:
    image_to_3d: bool = True
    text_to_3d: bool = False
    pbr_textures: bool = False
    vertex_colors: bool = False
    multi_view_input: bool = False
    outputs_glb: bool = False
    outputs_obj: bool = False
    supports_seed: bool = False
    requires_cuda: bool = True
    minimum_vram_gb: float = 6.0


@dataclass(frozen=True)
class BackendInfo:
    """Fiche affichée dans l'interface."""
    output_type: str
    speed: str
    quality: str
    pbr_label: str
    limitations: str
    recommended_profile: str = "standard"


@dataclass(frozen=True)
class ParamSpec:
    key: str
    label: str
    kind: Literal["int", "float", "choice", "bool", "text"]
    default: Any
    minimum: float | None = None
    maximum: float | None = None
    step: float | None = None
    choices: tuple[Any, ...] = ()
    help: str = ""
    advanced: bool = False
    enabled: bool = True              # False → affiché grisé (ex. seed non applicable)


@dataclass
class Diagnostic:
    ok: bool
    label: str
    detail: str = ""


@dataclass
class GenerationContext:
    """Tout ce dont un backend a besoin pour un run ; fourni par GenerationService."""
    input_image: Path
    run_dir: Path
    params: dict[str, Any]
    project_id: str
    job_id: str
    timeout_s: float | None   # None = aucune limite de durée
    cancel: threading.Event
    on_state: Callable[[str, str], None]              # (JobState, message)
    on_event: Callable[[dict[str, Any]], None] = lambda e: None
    workflow: dict[str, Any] | None = None             # renseigné par le backend avant soumission
    extra_images: dict[str, Path] = field(default_factory=dict)   # vues supplémentaires (multi-vues)


@dataclass
class GenerationOutput:
    native_output: Path                    # fichier tel que produit par le modèle
    raw_glb: Path                          # GLB pivot normalisé
    material: AssetMaterialData
    prompt_id: str = ""
    extra_files: dict[str, Path] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    input_used: Path | None = None          # image réellement lue, si ce n'est pas l'entrée fournie (sinon None)
    warnings: list[str] = field(default_factory=list)   # avertissements du générateur (ajoutés au rapport du run)


class BaseModelBackend(abc.ABC):
    id: str = ""
    display_name: str = ""
    version: str = ""
    available: bool = True
    note: str = ""
    capabilities: BackendCapabilities = BackendCapabilities()
    info: BackendInfo = BackendInfo("", "", "", "", "")
    param_specs: tuple[ParamSpec, ...] = ()
    required_nodes: tuple[str, ...] = ()
    required_files: tuple[str, ...] = ()

    def default_params(self) -> dict[str, Any]:
        return {p.key: p.default for p in self.param_specs if p.enabled}

    def fallback_params(self, params: dict[str, Any], error: str = "") -> dict[str, Any] | None:
        """Réglages plus légers à essayer après un manque de VRAM (None = aucun repli possible)."""
        return None

    def run_label(self, params: dict[str, Any]) -> str:
        """Étiquette lisible des réglages, ajoutée au nom du run (ex. res256_thr25)."""
        return ""

    def get_recommended_postprocess_profile(self) -> str:
        return self.info.recommended_profile

    @abc.abstractmethod
    def validate_environment(self, env: dict[str, Any]) -> list[Diagnostic]:
        """Vérifie nœuds, modèles, VRAM. `env` contient au moins 'comfy' (ComfyClient) et 'status'."""

    @abc.abstractmethod
    def run(self, ctx: GenerationContext, env: dict[str, Any]) -> GenerationOutput:
        """build_workflow → submit_job → suivi → collect_outputs → normalize_outputs."""


class ComingSoonBackend(BaseModelBackend):
    """Backend affiché mais inactif (« Prochainement »)."""

    def __init__(self, backend_id: str, cfg: dict[str, Any]) -> None:
        self.id = backend_id
        self.display_name = cfg.get("display_name", backend_id)
        self.available = False
        self.note = cfg.get("note", "Prochainement")
        self.capabilities = BackendCapabilities(pbr_textures=bool(cfg.get("pbr")),
                                                minimum_vram_gb=float(cfg.get("minimum_vram_gb", 0)))
        self.info = BackendInfo(cfg.get("output", "?"), cfg.get("speed", "?"), cfg.get("quality", "?"),
                                "Oui" if cfg.get("pbr") else "Non", cfg.get("limitations", ""))

    def validate_environment(self, env: dict[str, Any]) -> list[Diagnostic]:
        return [Diagnostic(False, "Non disponible", self.note)]

    def run(self, ctx: GenerationContext, env: dict[str, Any]) -> GenerationOutput:
        raise NotImplementedError(self.note)
