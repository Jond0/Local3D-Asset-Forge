"""Erreurs typées : catégorie, message compréhensible, suggestion, détails techniques conservés."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any


class ErrorCategory(StrEnum):
    CONFIGURATION_ERROR = "CONFIGURATION_ERROR"
    COMFYUI_OFFLINE = "COMFYUI_OFFLINE"
    COMFYUI_API_ERROR = "COMFYUI_API_ERROR"
    WORKFLOW_MISSING = "WORKFLOW_MISSING"
    MODEL_MISSING = "MODEL_MISSING"
    CUDA_ERROR = "CUDA_ERROR"
    OUT_OF_VRAM = "OUT_OF_VRAM"
    INPUT_IMAGE_ERROR = "INPUT_IMAGE_ERROR"
    OUTPUT_FILE_MISSING = "OUTPUT_FILE_MISSING"
    INVALID_GLB = "INVALID_GLB"
    BLENDER_NOT_FOUND = "BLENDER_NOT_FOUND"
    BLENDER_PROCESS_FAILED = "BLENDER_PROCESS_FAILED"
    MATERIAL_PROCESSING_FAILED = "MATERIAL_PROCESSING_FAILED"
    EXPORT_FAILED = "EXPORT_FAILED"
    PERMISSION_DENIED = "PERMISSION_DENIED"
    TIMEOUT = "TIMEOUT"
    COMPLEXITY_LIMIT = "COMPLEXITY_LIMIT"   # arrêt AVANT une construction coûteuse ; contournable explicitement
    DESIGN_INVALID = "DESIGN_INVALID"       # description CAO refusée par la validation (avant construction)
    CANCELLED = "CANCELLED"
    UNKNOWN_ERROR = "UNKNOWN_ERROR"


# Suggestions par défaut, affichées si l'appelant n'en fournit pas.
DEFAULT_SUGGESTIONS: dict[ErrorCategory, str] = {
    ErrorCategory.COMFYUI_OFFLINE: "Démarrez ComfyUI (Paramètres → Démarrer ComfyUI) ou vérifiez l'adresse configurée.",
    ErrorCategory.WORKFLOW_MISSING: "Vérifiez que le nœud requis est installé dans ComfyUI/custom_nodes puis redémarrez ComfyUI.",
    ErrorCategory.MODEL_MISSING: "Placez le fichier modèle attendu dans ComfyUI/models/checkpoints (voir docs/installation.md).",
    ErrorCategory.OUT_OF_VRAM: "Baissez la résolution de géométrie, fermez les applications GPU (Blender, Octane) puis réessayez.",
    ErrorCategory.CUDA_ERROR: "Redémarrez ComfyUI. Si l'erreur persiste, mettez à jour le pilote NVIDIA.",
    ErrorCategory.BLENDER_NOT_FOUND: "Indiquez le chemin de blender.exe dans Paramètres.",
    ErrorCategory.BLENDER_PROCESS_FAILED: "Consultez logs/blender.jsonl ; ouvrez le GLB brut dans Blender pour vérifier qu'il s'importe.",
    ErrorCategory.INVALID_GLB: "Relancez une génération ; le fichier produit est illisible.",
    ErrorCategory.PERMISSION_DENIED: "Vérifiez les droits d'écriture du dossier projet (évitez les dossiers synchronisés OneDrive).",
    ErrorCategory.TIMEOUT: "Augmentez le délai maximum dans Paramètres ou vérifiez l'état de ComfyUI.",
}


@dataclass
class L3DError(Exception):
    category: ErrorCategory
    message: str                      # message compréhensible (FR)
    cause: str = ""                   # cause probable
    suggestion: str = ""              # action recommandée
    original: str = ""                # message d'erreur original (technique)
    step: str = ""                    # étape concernée
    request: str = ""                 # commande ou requête concernée
    job_id: str = ""
    backend: str = ""
    log_path: str = ""
    timestamp: str = field(default_factory=lambda: datetime.now().astimezone().isoformat(timespec="seconds"))

    def __post_init__(self) -> None:
        super().__init__(self.message)
        if not self.suggestion:
            self.suggestion = DEFAULT_SUGGESTIONS.get(self.category, "")

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": str(self.category), "message": self.message, "cause": self.cause,
            "suggestion": self.suggestion, "original": self.original[:4000], "step": self.step,
            "request": self.request, "job_id": self.job_id, "backend": self.backend,
            "log_path": self.log_path, "timestamp": self.timestamp,
        }

    def user_text(self) -> str:
        parts = [self.message]
        if self.cause:
            parts += ["", "Cause probable :", self.cause]
        if self.suggestion:
            parts += ["", "Action recommandée :", self.suggestion]
        details = [f"catégorie : {self.category}"]
        if self.step:
            details.append(f"étape : {self.step}")
        if self.job_id:
            details.append(f"job_id : {self.job_id}")
        if self.log_path:
            details.append(f"log : {self.log_path}")
        parts += ["", "Détails :", " · ".join(details)]
        return "\n".join(parts)


def classify_backend_message(text: str) -> ErrorCategory:
    """Associe un message d'erreur brut (ComfyUI, PyTorch) à une catégorie."""
    low = text.lower()
    if "out of memory" in low or "outofmemory" in low:
        return ErrorCategory.OUT_OF_VRAM
    if "cuda" in low and ("error" in low or "failed" in low):
        return ErrorCategory.CUDA_ERROR
    if "state_dict" in low or "checkpoint" in low or "no such file" in low and "ckpt" in low:
        return ErrorCategory.MODEL_MISSING
    if "missing_node_type" in low or "not found. the custom node" in low:
        return ErrorCategory.WORKFLOW_MISSING
    return ErrorCategory.COMFYUI_API_ERROR
