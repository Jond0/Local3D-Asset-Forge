APP_NAME = "Local3D Asset Forge"
APP_ID = "Local3DAssetForge"
APP_VERSION = "0.12.0"
PROJECT_SCHEMA_VERSION = "1.0"
MIN_BLENDER_VERSION = (5, 2, 0)
REPO_URL = "https://github.com/Jond0/Local3D-Asset-Forge"
# installation manuelle et facultative de SAM 3.1 (poids à accès restreint, jamais téléchargés par l'application)
SAM_GUIDE_URL = f"{REPO_URL}/blob/main/docs/tutoriels/07-sam-facultatif.md"


def build_info() -> dict:
    """Empreinte écrite à la construction de l'exécutable (commit, branche, date) ; vide en exécution depuis les
    sources. Sert uniquement à l'affichage : n'entre dans aucune métadonnée de génération ou de traitement."""
    import json
    from pathlib import Path
    try:
        return json.loads((Path(__file__).with_name("build_info.json")).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def build_label() -> str:
    """Ex. « 0.11.0-dev · commit 839015a (feat/ui-refonte, construit le 2026-10-14 03:40) »."""
    b = build_info()
    if not b.get("commit"):
        return f"{APP_VERSION} · sources"
    dirty = " + modifications non committées" if b.get("dirty") else ""
    return f"{APP_VERSION} · commit {b['commit']}{dirty} ({b.get('branch', '?')}, construit le {b.get('built', '?')})"
