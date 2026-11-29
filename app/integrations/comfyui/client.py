"""Client de l'API locale ComfyUI (HTTP + WebSocket). Synchrone : à utiliser dans un worker."""
from __future__ import annotations

import json
import shlex
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Callable

import httpx
import websocket

from app.core.errors import ErrorCategory, L3DError, classify_backend_message
from app.core.logging import LOG
from app.core.paths import subprocess_env


class ComfyState(StrEnum):
    UNKNOWN = "UNKNOWN"
    OFFLINE = "OFFLINE"
    STARTING = "STARTING"
    AVAILABLE = "AVAILABLE"
    BUSY = "BUSY"
    ERROR = "ERROR"


STATE_LABELS = {
    ComfyState.UNKNOWN: "Inconnu", ComfyState.OFFLINE: "Hors ligne", ComfyState.STARTING: "Démarrage…",
    ComfyState.AVAILABLE: "Disponible", ComfyState.BUSY: "Occupé", ComfyState.ERROR: "Erreur",
}


@dataclass
class ComfyStatus:
    state: ComfyState
    version: str = ""
    vram_total_gb: float | None = None
    vram_free_gb: float | None = None
    gpu_name: str = ""
    queue_running: int = 0
    queue_pending: int = 0
    detail: str = ""


@dataclass
class ExecutionResult:
    prompt_id: str
    history: dict[str, Any]
    outputs: list[dict[str, Any]] = field(default_factory=list)   # {node, kind, filename, subfolder, type}
    events: list[dict[str, Any]] = field(default_factory=list)


class ComfyClient:
    def __init__(self, base_url: str, timeout: float = 30.0) -> None:
        self.base_url = base_url.rstrip("/")
        self.http = httpx.Client(base_url=self.base_url, timeout=timeout)
        self.client_id = str(uuid.uuid4())

    def close(self) -> None:
        self.http.close()

    # ---- état -------------------------------------------------------------------
    def status(self) -> ComfyStatus:
        try:
            stats = self.http.get("/system_stats", timeout=3).json()
            queue = self.http.get("/queue", timeout=3).json()
        except (httpx.ConnectError, httpx.ConnectTimeout):
            return ComfyStatus(ComfyState.OFFLINE)
        except httpx.TimeoutException:
            return ComfyStatus(ComfyState.STARTING, detail="délai dépassé")
        except (httpx.HTTPError, json.JSONDecodeError, ValueError) as exc:
            return ComfyStatus(ComfyState.ERROR, detail=str(exc))
        dev = (stats.get("devices") or [{}])[0]
        running, pending = len(queue.get("queue_running", [])), len(queue.get("queue_pending", []))
        return ComfyStatus(
            ComfyState.BUSY if running else ComfyState.AVAILABLE,
            version=stats.get("system", {}).get("comfyui_version", ""),
            vram_total_gb=round(dev.get("vram_total", 0) / 1e9, 1) if dev.get("vram_total") else None,
            vram_free_gb=round(dev.get("vram_free", 0) / 1e9, 1) if dev.get("vram_free") else None,
            gpu_name=str(dev.get("name", "")).split(" : ")[0].replace("cuda:0 ", ""),
            queue_running=running, queue_pending=pending,
        )

    def object_info(self, class_type: str) -> dict[str, Any] | None:
        r = self._request("GET", f"/object_info/{class_type}")
        return r.json().get(class_type)

    # ---- exécution ----------------------------------------------------------------
    def upload_image(self, path: Path, subfolder: str) -> str:
        with open(path, "rb") as fh:
            r = self._request("POST", "/upload/image",
                              files={"image": (Path(path).name, fh, "image/png")},
                              data={"subfolder": subfolder, "type": "input", "overwrite": "false"})
        body = r.json()
        return f"{body['subfolder']}/{body['name']}" if body.get("subfolder") else body["name"]

    def submit(self, workflow: dict[str, Any]) -> str:
        try:
            r = self.http.post("/prompt", json={"prompt": workflow, "client_id": self.client_id})
        except httpx.ConnectError as exc:
            raise L3DError(ErrorCategory.COMFYUI_OFFLINE, "ComfyUI ne répond pas.", original=str(exc),
                           request="POST /prompt") from exc
        if r.status_code != 200:
            body = _safe_json(r)
            err = body.get("error", {}) if isinstance(body, dict) else {}
            text = json.dumps(body, ensure_ascii=False)
            cat = ErrorCategory.WORKFLOW_MISSING if err.get("type") == "missing_node_type" else ErrorCategory.COMFYUI_API_ERROR
            details = []
            for nid, ne in (body.get("node_errors") or {}).items():
                for e in ne.get("errors", []):
                    details.append(f"nœud {nid} ({ne.get('class_type')}) : {e.get('details') or e.get('message')}")
            raise L3DError(cat, "ComfyUI a refusé le workflow.", cause=err.get("message", "") +
                           ("\n" + "\n".join(details) if details else ""), original=text, request="POST /prompt")
        return r.json()["prompt_id"]

    UNREACHABLE_LIMIT_S = 120   # ComfyUI injoignable plus longtemps : arrêt (processus planté, réseau coupé)
    PRESENCE_CHECK_S = 30       # vérifie que la tâche est encore en file ou dans l'historique

    def wait(self, prompt_id: str, *, timeout_s: float | None = None, cancel: threading.Event,
             on_event: Callable[[dict[str, Any]], None] | None = None) -> ExecutionResult:
        """Suit l'exécution par WebSocket ; repli sur /history (polling 2 s) si le WS tombe.

        timeout_s = None : aucune limite de durée (les générations longues ne sont jamais coupées). La boucle
        s'arrête quand même si ComfyUI devient injoignable ou si la tâche disparaît de sa file."""
        events: list[dict[str, Any]] = []
        deadline = time.monotonic() + timeout_s if timeout_s else None
        last_reachable = time.monotonic()
        next_presence = time.monotonic() + self.PRESENCE_CHECK_S
        ws = None
        try:
            ws = websocket.create_connection(
                f"{self.base_url.replace('http', 'ws', 1)}/ws?clientId={self.client_id}", timeout=2)
        except Exception as exc:
            LOG.warning("comfyui_client", "websocket_unavailable", channel="comfyui", data={"error": str(exc)})
        finished = False
        while not finished:
            if cancel.is_set():
                self.cancel(prompt_id)
                raise L3DError(ErrorCategory.CANCELLED, "Génération annulée par l'utilisateur.")
            now = time.monotonic()
            if deadline is not None and now > deadline:
                self.cancel(prompt_id)
                raise L3DError(ErrorCategory.TIMEOUT, f"La génération dépasse le délai maximum ({int(timeout_s)} s).")
            if now >= next_presence:
                next_presence = now + self.PRESENCE_CHECK_S
                present = self._task_present(prompt_id)
                if present is not None:
                    last_reachable = now
                    if not present:
                        raise L3DError(ErrorCategory.COMFYUI_API_ERROR,
                                       "La génération a disparu de ComfyUI (redémarré ou file vidée).",
                                       suggestion="Relancez la génération.")
            if now - last_reachable > self.UNREACHABLE_LIMIT_S:
                raise L3DError(ErrorCategory.COMFYUI_OFFLINE,
                               f"ComfyUI ne répond plus depuis {self.UNREACHABLE_LIMIT_S // 60} min pendant la génération.",
                               suggestion="Vérifiez que ComfyUI tourne (Paramètres), puis relancez.")
            if ws is not None:
                try:
                    msg = ws.recv()
                    last_reachable = time.monotonic()
                except websocket.WebSocketTimeoutException:
                    msg = None
                    last_reachable = time.monotonic()   # connexion ouverte : ComfyUI calcule, simplement silencieux
                except Exception as exc:
                    LOG.warning("comfyui_client", "websocket_lost", channel="comfyui", data={"error": str(exc)})
                    ws = None
                    continue
                if msg is None or isinstance(msg, bytes):
                    if msg is None and self._history_done(prompt_id):
                        finished = True
                    continue
                event = json.loads(msg)
                data = event.get("data", {}) or {}
                if data.get("prompt_id") not in (None, prompt_id):
                    continue
                events.append(event)
                if on_event:
                    on_event(event)
                etype = event.get("type")
                if etype == "execution_error":
                    raise _execution_error(data)
                if etype == "execution_interrupted":
                    raise L3DError(ErrorCategory.CANCELLED, "Exécution interrompue dans ComfyUI.")
                if etype == "execution_success" or (etype == "executing" and data.get("node") is None
                                                    and data.get("prompt_id") == prompt_id):
                    finished = True
            else:
                time.sleep(2)
                state = self._history_state(prompt_id)
                if state is not None:
                    last_reachable = time.monotonic()
                finished = state is True
        if ws is not None:
            ws.close()
        # ComfyUI émet « execution_success » AVANT d'écrire l'historique : on attend qu'il soit complet
        # (sinon sorties vides — constaté sur un run multi-vues de 5 min).
        history: dict[str, Any] = {}
        for _ in range(60):
            history = self._request("GET", f"/history/{prompt_id}").json().get(prompt_id, {})
            if history.get("status", {}).get("completed") or history.get("status", {}).get("status_str") == "error":
                break
            time.sleep(0.5)
        status = history.get("status", {})
        if status.get("status_str") == "error":
            err = next((m[1] for m in status.get("messages", []) if m[0] == "execution_error"), {})
            raise _execution_error(err)
        outputs = []
        for node_id, node_out in history.get("outputs", {}).items():
            for kind, items in node_out.items():
                for it in items if isinstance(items, list) else []:
                    if isinstance(it, dict) and "filename" in it:
                        outputs.append({"node": node_id, "kind": kind, **it})
        return ExecutionResult(prompt_id, history, outputs, events)

    def _history_done(self, prompt_id: str) -> bool:
        return self._history_state(prompt_id) is True

    def _history_state(self, prompt_id: str) -> bool | None:
        """True = terminé (succès ou erreur) ; False = pas encore ; None = ComfyUI injoignable."""
        try:
            h = self.http.get(f"/history/{prompt_id}", timeout=5).json()
        except (httpx.HTTPError, ValueError):
            return None
        return bool(h.get(prompt_id, {}).get("status", {}).get("completed")) or \
            h.get(prompt_id, {}).get("status", {}).get("status_str") == "error"

    def _task_present(self, prompt_id: str) -> bool | None:
        """La tâche est-elle en cours, en attente ou dans l'historique ? None = ComfyUI injoignable."""
        try:
            q = self.http.get("/queue", timeout=5).json()
            if any(len(item) > 1 and item[1] == prompt_id
                   for item in q.get("queue_running", []) + q.get("queue_pending", [])):
                return True
            return prompt_id in self.http.get(f"/history/{prompt_id}", timeout=5).json()
        except (httpx.HTTPError, ValueError):
            return None

    def download(self, item: dict[str, Any], target: Path) -> Path:
        r = self._request("GET", "/view", params={"filename": item["filename"], "subfolder": item.get("subfolder", ""),
                                                  "type": item.get("type", "output")}, timeout=120)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(r.content)
        if target.stat().st_size == 0:
            raise L3DError(ErrorCategory.OUTPUT_FILE_MISSING, f"Fichier de sortie vide : {item['filename']}")
        return target

    def cancel(self, prompt_id: str) -> None:
        """Retire le prompt de la file s'il attend ; l'interrompt s'il est en cours (seulement le nôtre)."""
        try:
            queue = self.http.get("/queue", timeout=5).json()
            pending = [q[1] for q in queue.get("queue_pending", [])]
            running = [q[1] for q in queue.get("queue_running", [])]
            if prompt_id in pending:
                self.http.post("/queue", json={"delete": [prompt_id]}, timeout=5)
            elif prompt_id in running:
                self.http.post("/interrupt", json={"prompt_id": prompt_id}, timeout=5)
        except httpx.HTTPError:
            pass

    def free_memory(self) -> None:
        try:
            self.http.post("/free", json={"unload_models": True, "free_memory": True}, timeout=10)
        except httpx.HTTPError:
            pass

    def _request(self, method: str, url: str, allow: tuple[int, ...] = (), **kw: Any) -> httpx.Response:
        try:
            r = self.http.request(method, url, **kw)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise L3DError(ErrorCategory.COMFYUI_OFFLINE, "ComfyUI ne répond pas.", original=str(exc),
                           request=f"{method} {url}") from exc
        except httpx.HTTPError as exc:
            raise L3DError(ErrorCategory.COMFYUI_API_ERROR, "Erreur de communication avec ComfyUI.",
                           original=str(exc), request=f"{method} {url}") from exc
        if r.status_code >= 400 and r.status_code not in allow:
            raise L3DError(ErrorCategory.COMFYUI_API_ERROR, f"ComfyUI a répondu HTTP {r.status_code}.",
                           original=r.text[:2000], request=f"{method} {url}")
        return r


def combo_choices(node_info: dict[str, Any] | None, input_name: str) -> list[str]:
    """Choix d'une entrée COMBO, quel que soit le format de /object_info :
    V1 : [["a.ckpt", "b.ckpt"], {...}]   ·   V3 : ["COMBO", {"options": ["a.ckpt", ...]}]."""
    if not node_info:
        return []
    spec = {**node_info["input"].get("required", {}), **node_info["input"].get("optional", {})}.get(input_name)
    if not spec:
        return []
    if isinstance(spec[0], list):
        return [str(c) for c in spec[0]]
    if len(spec) > 1 and isinstance(spec[1], dict):
        return [str(c) for c in spec[1].get("options", [])]
    return []


def _safe_json(r: httpx.Response) -> Any:
    try:
        return r.json()
    except ValueError:
        return {"raw": r.text[:2000]}


def _execution_error(data: dict[str, Any]) -> L3DError:
    original = f"{data.get('exception_type', '')}: {data.get('exception_message', '')}".strip(": ")
    cat = classify_backend_message(original)
    node = f"{data.get('node_type', '?')} (nœud {data.get('node_id', '?')})"
    causes = {
        ErrorCategory.OUT_OF_VRAM: "La mémoire vidéo est insuffisante pour ces paramètres.",
        ErrorCategory.MODEL_MISSING: "Le modèle est absent ou incompatible avec le nœud installé.",
        ErrorCategory.CUDA_ERROR: "Erreur CUDA côté GPU.",
    }
    return L3DError(cat, f"La génération a échoué dans ComfyUI ({node}).",
                    cause=causes.get(cat, original[:300]), original=original + "\n" +
                    "".join(data.get("traceback", []) or [])[-3000:])


# ---- processus ComfyUI lancé par l'application ------------------------------------
class ComfyProcess:
    """Démarre ComfyUI si l'option est activée. Ne ferme jamais un ComfyUI lancé manuellement."""

    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.log_file: Path | None = None

    @property
    def owned_running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self, root: Path, command: str, log_dir: Path) -> None:
        if self.owned_running:
            return
        root = Path(root)
        if not root.exists():
            raise L3DError(ErrorCategory.CONFIGURATION_ERROR, f"Dossier ComfyUI introuvable : {root}",
                           suggestion="Corrigez le dossier ComfyUI dans Paramètres.")
        args = shlex.split(command, posix=False)
        exe = root / args[0] if not Path(args[0]).is_absolute() else Path(args[0])
        if not exe.exists():
            raise L3DError(ErrorCategory.CONFIGURATION_ERROR, f"Exécutable introuvable : {exe}")
        log_dir.mkdir(parents=True, exist_ok=True)
        self.log_file = log_dir / "comfyui_process.log"
        fh = open(self.log_file, "a", encoding="utf-8")
        self.proc = subprocess.Popen([str(exe), *args[1:]], cwd=root, stdout=fh, stderr=subprocess.STDOUT,
                                     env=subprocess_env(), creationflags=subprocess.CREATE_NO_WINDOW)
        LOG.info("comfyui_process", "started", channel="comfyui", data={"pid": self.proc.pid, "cwd": str(root)})

    def stop(self) -> None:
        if not self.owned_running:
            return
        import psutil
        try:
            parent = psutil.Process(self.proc.pid)
            for child in parent.children(recursive=True):
                child.kill()
            parent.kill()
        except psutil.Error:
            pass
        LOG.info("comfyui_process", "stopped", channel="comfyui")
        self.proc = None
