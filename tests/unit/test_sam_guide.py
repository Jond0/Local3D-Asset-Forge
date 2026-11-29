"""SAM 3.1 (facultatif) : la procédure manuelle existe, correspond au code, et l'application y renvoie."""
import json
from pathlib import Path

from app.backends.cad_parts import SAM_MODEL, CadPartsBackend
from app.core.version import REPO_URL, SAM_GUIDE_URL
from app.services import pieces_service

ROOT = Path(__file__).resolve().parents[2]


def _guide() -> str:
    assert SAM_GUIDE_URL.startswith(REPO_URL + "/blob/main/")
    return (ROOT / SAM_GUIDE_URL.split("/blob/main/", 1)[1]).read_text(encoding="utf-8")


def test_guide_matches_the_file_and_folder_the_app_reads():
    doc = _guide()
    assert pieces_service.SAM_MODEL == SAM_MODEL and f"`{SAM_MODEL}`" in doc
    wf = json.loads((ROOT / "config" / "workflows" / "sam3_parts_v1.api.json").read_text(encoding="utf-8"))
    loaders = [n for n in wf.values() if n["class_type"] == "CheckpointLoaderSimple"]
    assert loaders and loaders[0]["inputs"]["ckpt_name"] == SAM_MODEL   # dossier ComfyUI models/checkpoints
    assert "ComfyUI\\models\\checkpoints\\" in doc
    assert "huggingface.co/facebook/sam3.1" in doc and "accès" in doc   # accès demandé par l'utilisateur
    assert "Tester la configuration" in doc and "présent" in doc        # vérification


def test_diagnostic_points_to_the_guide_when_sam_is_missing():
    class Client:
        def object_info(self, node):
            return {"input": {"required": {"ckpt_name": [["autre_modele.safetensors"], {}]}}}

    diags = CadPartsBackend().validate_environment({"comfy": Client()})
    sam = next(d for d in diags if d.label.startswith("SAM 3.1"))
    assert sam.detail.startswith("absent : mode cadres seuls") and SAM_GUIDE_URL in sam.detail
    src = (ROOT / "app" / "services" / "pieces_service.py").read_text(encoding="utf-8")
    assert "SAM_GUIDE_URL" in src and "voir docs/tutoriels" not in src
