"""Exécution de Blender headless (traitement) et ouverture d'un .blend (OPEN_BLEND_FILE)."""
from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

import psutil

from app.core.errors import ErrorCategory, L3DError
from app.core.paths import subprocess_env


def run_headless(executable: str, entry_script: Path, job_file: Path, *, timeout_s: float,
                 cancel: threading.Event, on_line: Callable[[str], None]) -> tuple[int, list[str]]:
    """Lance Blender, relaie chaque ligne de sortie, gère délai et annulation (arbre de processus tué)."""
    cmd = [executable, "--background", "--factory-startup", "--python", str(entry_script), "--", "--job", str(job_file)]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                errors="replace", env=subprocess_env(), creationflags=subprocess.CREATE_NO_WINDOW)
    except OSError as exc:
        raise L3DError(ErrorCategory.BLENDER_NOT_FOUND, "Impossible de lancer Blender.", original=str(exc),
                       request=" ".join(cmd)) from exc
    lines: list[str] = []

    def reader() -> None:
        assert proc.stdout is not None
        for line in proc.stdout:
            line = line.rstrip()
            lines.append(line)
            on_line(line)

    t = threading.Thread(target=reader, daemon=True)
    t.start()
    deadline = time.monotonic() + timeout_s
    while proc.poll() is None:
        if cancel.is_set() or time.monotonic() > deadline:
            _kill_tree(proc.pid)
            t.join(timeout=5)
            if cancel.is_set():
                raise L3DError(ErrorCategory.CANCELLED, "Traitement Blender annulé.", request=" ".join(cmd))
            raise L3DError(ErrorCategory.TIMEOUT, f"Blender dépasse le délai maximum ({int(timeout_s)} s).",
                           request=" ".join(cmd))
        time.sleep(0.2)
    t.join(timeout=10)
    return proc.returncode, lines


def _kill_tree(pid: int) -> None:
    try:
        parent = psutil.Process(pid)
        for child in parent.children(recursive=True):
            child.kill()
        parent.kill()
    except psutil.Error:
        pass


def open_blend(executable: str, blend: Path) -> None:
    """Ouvre un .blend dans une instance Blender interactive, détachée de l'application."""
    subprocess.Popen([executable, str(blend)], creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP,
                     close_fds=True)
