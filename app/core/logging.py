"""Journalisation JSON Lines (par projet) + texte lisible, sans données sensibles."""
from __future__ import annotations

import json
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")
_HOME = str(Path.home())
_SECRET = re.compile(r"(token|password|api[_-]?key|secret)\s*[=:]\s*\S+", re.IGNORECASE)


def _sanitize(value: Any) -> Any:
    """Masque le dossier personnel et les secrets éventuels dans les chaînes journalisées."""
    if isinstance(value, str):
        value = value.replace(_HOME, "~").replace(_HOME.replace("\\", "/"), "~")
        return _SECRET.sub(r"\1=***", value)
    if isinstance(value, dict):
        return {k: _sanitize(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize(v) for v in value]
    return value


class EventLog:
    """Écrit dans <logs>/<canal>.jsonl, <logs>/errors.jsonl (niveau ≥ ERROR) et <logs>/app.log.

    `listeners` reçoivent chaque entrée (affichage dans l'UI)."""

    def __init__(self, logs_dir: Path | None = None, project_id: str = "") -> None:
        self._lock = threading.Lock()
        self.logs_dir = logs_dir
        self.project_id = project_id
        self.listeners: list[Callable[[dict[str, Any]], None]] = []

    def bind(self, logs_dir: Path | None, project_id: str = "") -> None:
        with self._lock:
            self.logs_dir = logs_dir
            self.project_id = project_id

    def log(self, level: str, component: str, event: str, *, channel: str = "app",
            job_id: str = "", data: dict[str, Any] | None = None) -> dict[str, Any]:
        entry = {
            "timestamp": datetime.now().astimezone().isoformat(timespec="seconds"),
            "level": level,
            "component": component,
            "project_id": self.project_id,
            "job_id": job_id,
            "event": event,
            "data": _sanitize(data or {}),
        }
        line = json.dumps(entry, ensure_ascii=False)
        text = f"{entry['timestamp']} {level:<8} [{component}] {event}"
        if data:
            text += " " + json.dumps(entry["data"], ensure_ascii=False)[:500]
        with self._lock:
            if self.logs_dir:
                try:
                    self.logs_dir.mkdir(parents=True, exist_ok=True)
                    self._append(self.logs_dir / f"{channel}.jsonl", line)
                    if channel != "app":
                        self._append(self.logs_dir / "app.jsonl", line)
                    if LEVELS.index(level) >= LEVELS.index("ERROR"):
                        self._append(self.logs_dir / "errors.jsonl", line)
                    self._append(self.logs_dir / "app.log", text)
                except OSError:
                    pass  # ne jamais faire échouer le pipeline à cause d'un log
        for listener in list(self.listeners):
            try:
                listener(entry)
            except Exception:
                pass
        return entry

    @staticmethod
    def _append(path: Path, line: str) -> None:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line.rstrip("\n") + "\n")

    def info(self, component: str, event: str, **kw: Any) -> dict[str, Any]:
        return self.log("INFO", component, event, **kw)

    def warning(self, component: str, event: str, **kw: Any) -> dict[str, Any]:
        return self.log("WARNING", component, event, **kw)

    def error(self, component: str, event: str, **kw: Any) -> dict[str, Any]:
        return self.log("ERROR", component, event, **kw)

    def debug(self, component: str, event: str, **kw: Any) -> dict[str, Any]:
        return self.log("DEBUG", component, event, **kw)


# Journal global de l'application ; lié au dossier logs/ du projet ouvert.
LOG = EventLog()
