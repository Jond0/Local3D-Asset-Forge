"""Registre des backends : classes Python actives + fiches « Prochainement » de config/backends.toml."""
from __future__ import annotations

import tomllib

from app.backends.base import BaseModelBackend, ComingSoonBackend
from app.backends.cad_parts import CadPartsBackend
from app.backends.pixal3d_mv import Pixal3DMultiViewBackend
from app.backends.relief import ReliefBackend
from app.backends.trellis2 import Trellis2Backend
from app.backends.triposr import TriposrBackend
from app.core.paths import config_dir

IMPLEMENTED: dict[str, type[BaseModelBackend]] = {
    TriposrBackend.id: TriposrBackend,
    Trellis2Backend.id: Trellis2Backend,
    Pixal3DMultiViewBackend.id: Pixal3DMultiViewBackend,
    ReliefBackend.id: ReliefBackend,
    CadPartsBackend.id: CadPartsBackend,
}


class BackendRegistry:
    def __init__(self) -> None:
        self._backends: dict[str, BaseModelBackend] = {}
        cfg_file = config_dir() / "backends.toml"
        cfg = tomllib.loads(cfg_file.read_text(encoding="utf-8")).get("backends", {}) if cfg_file.exists() else {}
        for backend_id, entry in cfg.items():
            if backend_id in IMPLEMENTED and entry.get("enabled", True):
                backend = IMPLEMENTED[backend_id]()
                if "model_file" in entry:
                    backend.model_file = entry["model_file"]
                if "workflow" in entry:
                    backend.workflow_template = entry["workflow"]
                self._backends[backend_id] = backend
            elif backend_id not in IMPLEMENTED:
                self._backends[backend_id] = ComingSoonBackend(backend_id, entry)
        for backend_id, cls in IMPLEMENTED.items():
            self._backends.setdefault(backend_id, cls())

    def all(self) -> list[BaseModelBackend]:
        order = list(IMPLEMENTED)
        return sorted(self._backends.values(),
                      key=lambda b: (not b.available, order.index(b.id) if b.id in order else len(order)))

    def get(self, backend_id: str) -> BaseModelBackend:
        return self._backends[backend_id]

    def find(self, backend_id: str) -> BaseModelBackend | None:
        """Comme get, mais None pour un générateur inconnu (par exemple retiré, cité par un ancien projet)."""
        return self._backends.get(backend_id)
