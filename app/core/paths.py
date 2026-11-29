"""Chemins : ressources embarquées (dev ou PyInstaller), slugs, chemins relatifs, écriture atomique."""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import unicodedata
from pathlib import Path
from typing import Any


def resource_root() -> Path:
    """Racine des ressources livrées (config/, app/ui/resources, templates Blender)."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parents[2]


def data_root() -> Path | None:
    """Dossier de données choisi par LOCAL3D_DATA_DIR (créé si besoin) ; None si absent ou inutilisable."""
    raw = os.environ.get("LOCAL3D_DATA_DIR", "").strip()
    if not raw:
        return None
    path = Path(raw)
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".l3d_write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        from app.core.logging import LOG
        LOG.warning("paths", "data_dir_unusable", data={"path": str(path), "error": repr(exc)})
        return None
    return path


def config_dir() -> Path:
    return resource_root() / "config"


def ui_resources_dir() -> Path:
    return resource_root() / "app" / "ui" / "resources"


def blender_templates_dir() -> Path:
    return resource_root() / "app" / "integrations" / "blender" / "templates"


def slugify(name: str, fallback: str = "asset") -> str:
    """« Robot rouillé #01 » → « robot_rouille_01 » (ASCII, minuscules, underscores)."""
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode("ascii")
    text = re.sub(r"[^a-zA-Z0-9]+", "_", text).strip("_").lower()
    text = re.sub(r"_+", "_", text)
    return text[:64] or fallback


def to_relative(path: Path, root: Path) -> str:
    """Chemin relatif POSIX au dossier projet (pour project.json)."""
    return Path(os.path.relpath(Path(path).resolve(), Path(root).resolve())).as_posix()


def from_relative(rel: str | None, root: Path) -> Path | None:
    if not rel:
        return None
    return (Path(root) / rel).resolve()


def atomic_write_text(path: Path, text: str) -> None:
    """Écrit dans un fichier temporaire du même dossier puis remplace : jamais de fichier à moitié écrit."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def atomic_write_json(path: Path, data: Any) -> None:
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def unique_path(path: Path) -> Path:
    """Renvoie `path` s'il n'existe pas, sinon `stem_2.ext`, `stem_3.ext`… (jamais d'écrasement)."""
    if not path.exists():
        return path
    i = 2
    while True:
        candidate = path.with_name(f"{path.stem}_{i}{path.suffix}")
        if not candidate.exists():
            return candidate
        i += 1


def subprocess_env() -> dict[str, str]:
    """Environnement des sous-processus : UTF-8 forcé (la console Windows cp1252 plante sur « → »)."""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    return env
