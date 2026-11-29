"""Pré-réglages : fournis (config/presets.toml) + personnels (%APPDATA%\\Local3DAssetForge\\presets.toml)."""
from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

import tomli_w

from app.core.config import config_path
from app.core.paths import atomic_write_text, config_dir, slugify

SECTIONS = ("image", "params", "mesh")


def user_presets_path() -> Path:
    return config_path().parent / "presets.toml"


def _read(path: Path) -> dict[str, dict[str, Any]]:
    if not path.exists():
        return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8")).get("presets", {})
    except (tomllib.TOMLDecodeError, OSError):
        return {}


def load_presets() -> dict[str, dict[str, Any]]:
    """{id: preset} — fournis d'abord, puis personnels (marqués user=True)."""
    out = {pid: {**p, "user": False} for pid, p in _read(config_dir() / "presets.toml").items()}
    for pid, p in _read(user_presets_path()).items():
        out[pid] = {**p, "user": True}
    for p in out.values():
        for s in SECTIONS:
            p.setdefault(s, {})
        # Pré-réglages personnels d'avant 0.11 : un lissage explicite n'a d'effet qu'en netteté « personnalisé ».
        if "remesh_smooth" in p["params"] and "sharpness" not in p["params"]:
            p["params"]["sharpness"] = "personnalisé"
    return out


def save_user_preset(label: str, data: dict[str, Any]) -> str:
    """Enregistre (ou remplace) un pré-réglage personnel ; renvoie son id."""
    presets = _read(user_presets_path())
    pid = "user_" + slugify(label, "preset")
    clean = {k: v for k, v in data.items() if v is not None and k != "user"}
    for s in SECTIONS:   # TOML n'accepte pas None
        clean[s] = {k: v for k, v in (clean.get(s) or {}).items() if v is not None}
    presets[pid] = {**clean, "label": label}
    atomic_write_text(user_presets_path(), tomli_w.dumps({"presets": presets}))
    return pid


def delete_user_preset(pid: str) -> None:
    presets = _read(user_presets_path())
    if presets.pop(pid, None) is not None:
        atomic_write_text(user_presets_path(), tomli_w.dumps({"presets": presets}))
