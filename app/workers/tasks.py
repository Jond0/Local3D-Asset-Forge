"""Seul pont entre services (synchrones) et UI : exécution en QThreadPool, résultats par signaux."""
from __future__ import annotations

import threading
import traceback
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from app.core.errors import ErrorCategory, L3DError
from app.core.logging import LOG


class TaskSignals(QObject):
    progress = Signal(str, str)        # (état, message)
    line = Signal(str)                 # ligne de log brute (Blender)
    result = Signal(object)
    error = Signal(object)             # L3DError
    finished = Signal()


class Task(QRunnable):
    """Exécute fn(task) dans un thread du pool. `task.cancel` est un threading.Event."""

    def __init__(self, fn: Callable[["Task"], Any], name: str = "tâche") -> None:
        super().__init__()
        self.fn = fn
        self.name = name
        self.cancel = threading.Event()
        self.signals = TaskSignals()
        self.setAutoDelete(False)

    def run(self) -> None:
        try:
            self.signals.result.emit(self.fn(self))
        except L3DError as exc:
            self.signals.error.emit(exc)
        except Exception as exc:
            err = L3DError(ErrorCategory.UNKNOWN_ERROR, f"Erreur inattendue ({self.name}).",
                           original=traceback.format_exc(), log_path="logs/errors.jsonl")
            LOG.error("worker", "unexpected_exception", data=err.to_dict())
            self.signals.error.emit(err)
        finally:
            self.signals.finished.emit()


_running: set[Task] = set()


def start(task: Task) -> Task:
    """Lance la tâche et garde une référence jusqu'à la fin (évite le ramasse-miettes)."""
    _running.add(task)
    task.signals.finished.connect(lambda: _running.discard(task))
    QThreadPool.globalInstance().start(task)
    return task
