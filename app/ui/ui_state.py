"""État d'affichage de l'interface (largeur du panneau, sections repliées…), séparé de la configuration machine.

Fichier `ui_state.ini` à côté de config.toml. Ne contient que de la mise en page : aucun réglage de génération ni
de traitement n'y est jamais lu ou écrit. « Disposition par défaut » efface tout ce fichier.
"""
from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSettings

from app.core.config import config_path

_ENABLED = True
_settings: QSettings | None = None


def set_enabled(enabled: bool) -> None:
    """Désactivé pendant les autotests : rien n'est lu ni écrit (disposition par défaut)."""
    global _ENABLED
    _ENABLED = enabled


def _store() -> QSettings:
    global _settings
    if _settings is None:
        _settings = QSettings(str(config_path().parent / "ui_state.ini"), QSettings.Format.IniFormat)
    return _settings


def get(key: str, default: Any = None) -> Any:
    if not _ENABLED:
        return default
    value = _store().value(key, default)
    return default if value is None else value


def put(key: str, value: Any) -> None:
    if _ENABLED:
        _store().setValue(key, value)


def get_bool(key: str, default: bool) -> bool:
    value = get(key, default)
    return value if isinstance(value, bool) else str(value).lower() in ("true", "1")


def reset() -> None:
    """Disposition par défaut : oublie largeurs et sections repliées (aucun autre effet)."""
    if _ENABLED:
        _store().clear()
        _store().sync()
