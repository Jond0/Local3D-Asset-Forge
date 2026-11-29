"""Avancement d'une génération ComfyUI : pourcentage, étape en cours, temps restant estimé.

Chaque nœud du workflow a un poids = sa durée attendue (secondes). Les durées réelles de chaque run sont
mesurées (événements « executing ») et mémorisées par backend (moyenne glissante) : l'estimation s'affine
d'un run à l'autre. Pendant un nœud :
  - s'il émet des événements « progress » (KSampler…), on utilise valeur / max ;
  - sinon, on estime la fraction par le temps écoulé / durée attendue (plafonnée à 95 %).
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from app.core.config import config_path
from app.core.paths import atomic_write_json

# Libellés lisibles des étapes (titres L3D_* des workflows).
STAGE_LABELS = {
    "L3D_INPUT_IMAGE": "Lecture de l'image", "L3D_ALPHA_TO_MASK": "Masque", "L3D_BG_MODEL": "Modèle de détourage",
    "L3D_BG_REMOVE": "Détourage IA", "L3D_CROP": "Recadrage", "L3D_CLIP_VISION": "Encodeur d'image",
    "L3D_CONDITIONING": "Analyse de l'image", "L3D_UNET": "Chargement du modèle 3D", "L3D_MODEL": "Chargement du modèle",
    "L3D_SHAPE_VAE": "Chargement VAE forme", "L3D_TEXTURE_VAE": "Chargement VAE texture",
    "L3D_SAMPLER_STRUCTURE": "Structure (voxels)", "L3D_DECODE_STRUCTURE": "Décodage de la structure",
    "L3D_SHAPE_STAGE": "Préparation de la forme", "L3D_SAMPLER_SHAPE": "Forme",
    "L3D_UPSAMPLE": "Préparation haute résolution", "L3D_SAMPLER_UPSAMPLE": "Détails haute résolution",
    "L3D_DECODE_SHAPE": "Décodage du maillage", "L3D_TEXTURE_STAGE": "Préparation de la texture",
    "L3D_SAMPLER_TEXTURE": "Texture", "L3D_DECODE_TEXTURE": "Décodage de la texture", "L3D_REMESH": "Remaillage",
    "L3D_DECIMATE": "Décimation", "L3D_SMOOTH_NORMALS": "Normales", "L3D_UNWRAP": "Dépliage UV",
    "L3D_BAKE_PBR": "Cuisson PBR", "L3D_BAKE_NORMAL": "Cuisson normal map", "L3D_BAKE_AO": "Cuisson occlusion",
    "L3D_APPLY_TEXTURES": "Application des textures", "L3D_FINAL_NORMALS": "Normales finales",
    "L3D_SAMPLER": "Reconstruction 3D", "L3D_OUTPUT": "Écriture du fichier",
    "L3D_OUTPUT_SURFACE": "Sauvegarde de la surface IA", "L3D_LOAD_SURFACE": "Lecture de la surface IA",
    "L3D_SURFACE_MESH": "Surface IA",
}

# Durées par défaut (s, RTX 4070) avant la première mesure.
DEFAULT_SECONDS = {
    "triposr": {"L3D_MODEL": 4, "L3D_SAMPLER": 6, "L3D_OUTPUT": 2},
    "trellis2": {"L3D_BG_REMOVE": 3, "L3D_CLIP_VISION": 3, "L3D_CONDITIONING": 2, "L3D_UNET": 10,
                 "L3D_SAMPLER_STRUCTURE": 8, "L3D_DECODE_STRUCTURE": 2, "L3D_SAMPLER_SHAPE": 25,
                 "L3D_SAMPLER_UPSAMPLE": 30, "L3D_DECODE_SHAPE": 8, "L3D_SAMPLER_TEXTURE": 15,
                 "L3D_DECODE_TEXTURE": 6, "L3D_REMESH": 15, "L3D_DECIMATE": 5, "L3D_UNWRAP": 15,
                 "L3D_BAKE_PBR": 8, "L3D_BAKE_NORMAL": 8, "L3D_BAKE_AO": 12, "L3D_OUTPUT": 3,
                 "L3D_OUTPUT_SURFACE": 4, "L3D_LOAD_SURFACE": 1, "L3D_SURFACE_MESH": 1},
}
MIN_SECONDS = 0.3


HISTORY = 5   # mesures conservées par étape et par régime (médiane : robuste aux runs ralentis)

# Étapes dont la durée dépend fortement des réglages : leur régime entre dans la clé de mesure.
# (mesuré : remaillage 15 s en « net » à 1024, 426–1194 s en « très net » à 1536)
_HIGH_RES = {"L3D_SAMPLER_UPSAMPLE", "L3D_DECODE_SHAPE", "L3D_REMESH", "L3D_DECIMATE", "L3D_SMOOTH_NORMALS",
             "L3D_OUTPUT_HD", "L3D_OUTPUT_SURFACE", "L3D_BAKE_NORMAL", "L3D_BAKE_AO", "L3D_BAKE_PBR", "L3D_UNWRAP", "L3D_DECODE_TEXTURE"}
_TEXTURE = {"L3D_UNWRAP", "L3D_BAKE_PBR", "L3D_BAKE_NORMAL", "L3D_BAKE_AO"}


def regime(title: str, workflow: dict[str, Any]) -> str:
    """Régime de réglages qui détermine la durée d'une étape (\"\" = indépendante des réglages)."""
    def inp(t: str) -> dict[str, Any]:
        return next((n.get("inputs", {}) for n in workflow.values() if n.get("_meta", {}).get("title") == t), {})
    parts = []
    if title in _HIGH_RES:
        # ré-extraction : pas de L3D_UPSAMPLE, la résolution de la surface IA est notée sur L3D_LOAD_SURFACE
        surface = next((n.get("_meta", {}) for n in workflow.values()
                        if n.get("_meta", {}).get("title") == "L3D_LOAD_SURFACE"), {})
        parts.append(f"r{inp('L3D_UPSAMPLE').get('target_resolution') or surface.get('resolution', '?')}")
    if title == "L3D_REMESH":
        r = inp("L3D_REMESH")
        parts.append(f"m{r.get('resolution')}_pb{r.get('project_back')}_s{r.get('smooth_iters')}_q{int(bool(r.get('sign_mode.qef')))}"
                     f"_c{int(r.get('precluster_max_verts') or 0) // 1_000_000}M")
    if title in _TEXTURE:
        parts.append(f"t{inp('L3D_BAKE_PBR').get('texture_size') or inp('L3D_UNWRAP').get('resolution', '?')}")
    return "_".join(parts)


def timings_path() -> Path:
    return config_path().parent / "timings_v2.json"


def _read() -> dict[str, Any]:
    p = timings_path()
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except (json.JSONDecodeError, OSError):
        return {}


def _median(values: list[float]) -> float:
    s = sorted(values)
    n = len(s)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2


def expected_seconds(backend_id: str, title: str, key: str, data: dict[str, Any] | None = None) -> float:
    """Médiane des mesures de ce régime ; sinon celles de l'étape tous régimes ; sinon valeur par défaut."""
    data = _read() if data is None else data
    per_title = data.get(backend_id, {}).get(title, {})
    if per_title.get(key):
        return _median(per_title[key])
    if key == "" and per_title:
        return _median([v for vals in per_title.values() for v in vals])
    if per_title and title not in _HIGH_RES:
        return _median([v for vals in per_title.values() for v in vals])
    return float(DEFAULT_SECONDS.get(backend_id, {}).get(title, 1.0))


def load_timings(backend_id: str, workflow: dict[str, Any] | None = None) -> dict[str, float]:
    """{titre: secondes attendues} pour ce workflow (régime de réglages compris)."""
    data = _read()
    titles = {n.get("_meta", {}).get("title") for n in (workflow or {}).values()} or set(DEFAULT_SECONDS.get(backend_id, {}))
    return {t: expected_seconds(backend_id, t, regime(t, workflow or {}), data) for t in titles if t}


def save_timings(backend_id: str, measured: dict[str, float], workflow: dict[str, Any] | None = None) -> None:
    data = _read()
    for title, sec in measured.items():
        key = regime(title, workflow or {})
        hist = data.setdefault(backend_id, {}).setdefault(title, {}).setdefault(key, [])
        hist.append(round(float(sec), 2))
        del hist[:-HISTORY]
    atomic_write_json(timings_path(), data)


def seed_from_runs(projects_root: Path, max_runs: int = 200) -> int:
    """Premier lancement : initialise l'historique avec les temps réels des runs déjà faits sur cette machine."""
    if timings_path().exists() or not projects_root.exists():
        return 0
    files = sorted(projects_root.glob("*/generated/*/run_*/timings.json"), key=lambda p: p.stat().st_mtime)[-max_runs:]
    n = 0
    for f in files:
        try:
            t = json.loads(f.read_text(encoding="utf-8"))
            wf = json.loads((f.parent / "workflow.api.json").read_text(encoding="utf-8"))
            backend = f.parent.parent.name
        except (OSError, json.JSONDecodeError):
            continue
        titles = {nid: n.get("_meta", {}).get("title", nid) for nid, n in wf.items()}
        known = set(titles.values())   # timings.json range les temps par titre d'étape (L3D_…) ; ids acceptés aussi
        measured = {(k if k in known else titles.get(k)): s for k, s in (t.get("nodes_s") or {}).items()
                    if (k in known or k in titles) and s > 0}
        if measured:
            save_timings(backend, measured, wf)
            n += 1
    return n


class ProgressTracker:
    def __init__(self, workflow: dict[str, Any], backend_id: str) -> None:
        self.backend_id = backend_id
        self.titles = {nid: n.get("_meta", {}).get("title", n.get("class_type", nid)) for nid, n in workflow.items()}
        self.workflow = workflow
        known = load_timings(backend_id, workflow)
        self.expected = {nid: max(MIN_SECONDS, float(known.get(t, 1.0))) for nid, t in self.titles.items()}
        self.done: set[str] = set()
        self.current: str | None = None
        self.current_start = 0.0
        self.current_fraction: float | None = None
        self.measured: dict[str, float] = {}
        self.t0 = time.monotonic()
        self.cached_any = False
        self.lock = threading.Lock()
        self.last_pct = 0.0
        self.events: list[dict[str, Any]] = []

    @property
    def total(self) -> float:
        return sum(self.expected.values()) or 1.0

    def _finish_current(self, now: float) -> None:
        if self.current is not None:
            self.measured[self.titles[self.current]] = round(now - self.current_start, 2)
            self.done.add(self.current)
            self.current = None

    def on_event(self, event: dict[str, Any]) -> None:
        with self.lock:
            self._on_event(event)

    def _on_event(self, event: dict[str, Any]) -> None:
        now = time.monotonic()
        if event.get("type") != "progress":
            self.events.append({"t": round(now - self.t0, 2), "type": event.get("type"), "data": event.get("data")})
        etype, data = event.get("type"), event.get("data") or {}
        if etype == "execution_cached":
            for nid in data.get("nodes", []):
                if nid in self.expected:
                    self.expected[nid] = 0.0   # résultat en cache : rien à faire
                    self.done.add(nid)
            self.cached_any = True
        elif etype == "executing":
            node = data.get("node")
            if node != self.current:
                self._finish_current(now)
                if node is not None and node in self.expected:
                    self.current, self.current_start, self.current_fraction = node, now, None
        elif etype == "progress" and data.get("max"):
            if data.get("node") in self.expected and data.get("node") != self.current:
                self._finish_current(now)
                self.current, self.current_start = data["node"], now
            self.current_fraction = min(1.0, data["value"] / data["max"])
        elif etype in ("executed",) and data.get("node") == self.current:
            self._finish_current(now)

    def snapshot(self) -> tuple[float, str, float | None]:
        """(pourcentage 0–100, étape en cours, secondes restantes estimées)."""
        with self.lock:
            return self._snapshot()

    def _snapshot(self) -> tuple[float, str, float | None]:
        now = time.monotonic()
        done_w = sum(self.expected[n] for n in self.done)
        cur_w, label = 0.0, "En attente de ComfyUI"
        if self.current is not None:
            spent = now - self.current_start
            if self.current_fraction is None and spent > 0.9 * self.expected[self.current]:
                # étape plus longue que prévu (remaillage lourd…) : la durée attendue s'allonge avec elle,
                # au lieu de rester bloquée à 95 % avec un temps restant faux
                self.expected[self.current] = spent / 0.9
            exp = self.expected[self.current]
            frac = self.current_fraction if self.current_fraction is not None else \
                min(0.95, spent / max(exp, MIN_SECONDS))
            cur_w = exp * frac
            title = self.titles[self.current]
            label = STAGE_LABELS.get(title, title)
        pct = min(99.0, 100.0 * (done_w + cur_w) / self.total)
        pct = self.last_pct = max(pct, self.last_pct)   # l'affichage ne recule jamais
        elapsed = now - self.t0
        remaining = None
        if pct > 3:
            remaining = max(0.0, (self.total - done_w - cur_w))
            # correction par la vitesse réelle observée sur ce run
            expected_so_far = done_w + cur_w
            if expected_so_far > 0 and elapsed > 5:
                remaining *= max(0.33, min(4.0, elapsed / expected_so_far))
        return pct, label, remaining

    def finish(self) -> dict[str, float]:
        with self.lock:
            self._finish_current(time.monotonic())
        if self.measured:
            save_timings(self.backend_id, self.measured, self.workflow)
        return self.measured
