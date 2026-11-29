"""Bouton « Optimiser » : essayer des variantes d'un résultat dans un budget de temps, les noter, garder la meilleure.

Variantes (liste fermée, chaque essai est un run versionné, rien n'est écrasé) :
  - extraction : autres niveaux de netteté refaits depuis la surface IA enregistrée, sans relancer l'IA (≈ 25–35 s) ;
  - seeds : nouvelles générations, mêmes réglages (durée d'une génération).
Juge chiffré (aucun service distant) : ressemblance de la silhouette à la photo et propreté du maillage (trous,
arêtes non-manifold, fragments). La part d'arêtes vives est affichée à titre indicatif mais ne compte pas : sur la
cassette, elle récompensait les essais les plus encombrés (docs/research/optimisation.md). Les extractions essayées
sont toujours au moins aussi nettes que celle choisie : l'optimisation n'arrondit jamais les formes.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import trimesh

from app.core.config import MachineConfig, comfyui_root_path
from app.core.logging import LOG

BUDGETS = {"rapide (≈ 3 min)": 180, "qualité (≈ 10 min)": 600, "nuit (≈ 30 min)": 1800}
EXTRACTION_LEVELS = ("net", "très net", "brut")
SURFACES_KEPT = 6            # surfaces IA gardées dans la sortie ComfyUI (les plus récentes)
EXTRACTION_SECONDS = 35.0    # mesuré : 22–35 s par variante (1024 et 1536), lecture de la surface comprise
MAX_SEEDS = 12

# Poids du score global (0–100). Mesuré sur 5 seeds de la cassette : ce classement suit le jugement visuel.
WEIGHTS = {"silhouette": 0.5, "proprete": 0.5}


@dataclass
class Candidate:
    label: str
    params: dict[str, Any]
    kind: str            # "extraction" | "seed"
    seconds: float


@dataclass
class Plan:
    candidates: list[Candidate] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def seconds(self) -> float:
        return sum(c.seconds for c in self.candidates)


def plan(run_params: dict[str, Any], metadata: dict[str, Any], *, supports_seed: bool, generation_s: float,
         budget_s: float, used_seeds: set[int]) -> Plan:
    """Variantes à essayer dans le budget : d'abord les extractions (peu coûteuses), puis des seeds."""
    out = Plan()
    left = budget_s
    surface = metadata.get("surface") or {}
    current = (metadata.get("extraction") or {}).get("sharpness", run_params.get("sharpness"))
    if surface.get("model_file") and not run_params.get("with_textures"):
        # seulement plus net que le niveau actuel (« doux » / « personnalisé » → tous les niveaux listés)
        start = EXTRACTION_LEVELS.index(current) + 1 if current in EXTRACTION_LEVELS else 0
        for level in EXTRACTION_LEVELS[start:]:
            if left < EXTRACTION_SECONDS:
                break
            out.candidates.append(Candidate(
                f"extraction « {level} »", {**run_params, "sharpness": level,
                                             "surface_source": surface["model_file"],
                                             "surface_resolution": surface.get("resolution")},
                "extraction", EXTRACTION_SECONDS))
            left -= EXTRACTION_SECONDS
    elif run_params.get("with_textures"):
        out.notes.append("Extraction non variée : le run a des textures (la ré-extraction ne les refait pas).")
    elif "sharpness" in run_params:
        out.notes.append("Extraction non variée : la surface IA de ce run n'a pas été gardée "
                         "(runs antérieurs à 0.11 ou option désactivée).")
    if supports_seed:
        per = max(generation_s, 20.0)
        base = {k: v for k, v in run_params.items() if k not in ("surface_source", "surface_resolution")}
        seed = int(base.get("seed", 0))
        n = 0
        while left >= per and n < MAX_SEEDS:
            seed += 1
            if seed in used_seeds:
                continue
            out.candidates.append(Candidate(f"seed {seed}", {**base, "seed": seed}, "seed", per))
            left -= per
            n += 1
        if n == 0:
            out.notes.append(f"Pas de nouvelle seed : une génération dure ≈ {per / 60:.0f} min, "
                             f"plus que le budget restant.")
    return out


# ---- juge ---------------------------------------------------------------------------------------------------------
def sharp_lines(mesh: trimesh.Trimesh, angle: float = 40.0, min_chain: int = 6) -> dict[str, float]:
    """Arêtes vives (> angle) qui forment des lignes (≥ min_chain arêtes reliées) vs isolées (bruit), en % de la
    longueur totale des arêtes. Vectorisé (numpy / scipy), ≈ 0,15 s pour 200 k faces."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    m = trimesh.Trimesh(vertices=mesh.vertices, faces=mesh.faces, process=False)
    m.merge_vertices(merge_tex=True, merge_norm=True)
    if len(m.faces) < 4 or len(m.face_adjacency) == 0:
        return {"lignes_pct": 0.0, "isolees_pct": 0.0}
    ang = np.degrees(m.face_adjacency_angles)
    edges = m.face_adjacency_edges
    length = np.linalg.norm(m.vertices[edges[:, 0]] - m.vertices[edges[:, 1]], axis=1)
    sharp = ang > angle
    total = float(length.sum()) or 1.0
    if not sharp.any():
        return {"lignes_pct": 0.0, "isolees_pct": 0.0}
    se = edges[sharp]
    n = len(m.vertices)
    _, lab = connected_components(coo_matrix((np.ones(len(se)), (se[:, 0], se[:, 1])), shape=(n, n)), directed=False)
    lab_e = lab[se[:, 0]]
    chain = np.bincount(lab_e)[lab_e] >= min_chain
    return {"lignes_pct": round(float(length[sharp][chain].sum()) / total * 100, 2),
            "isolees_pct": round(float(length[sharp][~chain].sum()) / total * 100, 3)}


def measures(glb: Path, report: dict[str, Any]) -> dict[str, Any]:
    """Mesures brutes d'un candidat (rapport d'analyse du run + lignes vives calculées sur le GLB)."""
    topo = report.get("topology") or {}
    faces = max(int(report.get("triangle_count") or 0), 1)
    per10k = 10_000 / faces
    defects = (4 * topo.get("non_manifold_edges", 0) + 1.5 * topo.get("boundary_edges", 0)) * per10k \
        + 2 * max(0, topo.get("components", 1) - 1)
    out = {"silhouette": (report.get("fidelity") or {}).get("iou"), "defauts": round(defects, 1)}
    try:
        scene = trimesh.load(glb, force="scene", process=False)
        meshes = [g for g in scene.dump() if isinstance(g, trimesh.Trimesh)]
        out.update(sharp_lines(trimesh.util.concatenate(meshes)))
    except Exception as exc:   # une mesure manquante ne bloque pas le classement
        LOG.warning("optimize", "sharp_lines_failed", data={"glb": str(glb), "error": repr(exc)})
    return out


def score(m: dict[str, Any]) -> dict[str, float]:
    """Sous-scores 0–100 et score global. Barèmes fixés sur les mesures de la cassette et de l'ornement
    (docs/research/optimisation.md)."""
    sil = 100 * float(m.get("silhouette") or 0)
    proprete = 100 * math.exp(-float(m.get("defauts", 0)) / 150)
    parts = {"silhouette": round(sil, 1), "proprete": round(proprete, 1)}
    parts["total"] = round(sum(WEIGHTS[k] * v for k, v in parts.items()), 1)
    parts["aretes_vives"] = float(m.get("lignes_pct", 0))   # indicatif, hors score
    return parts


def rank(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """entries : [{run_id, label, measures}] → mêmes entrées + « score », triées du meilleur au moins bon."""
    for e in entries:
        e["score"] = score(e["measures"])
    return sorted(entries, key=lambda e: -e["score"]["total"])


# ---- surfaces IA enregistrées --------------------------------------------------------------------------------------
def prune_surfaces(cfg: MachineConfig, keep: int = SURFACES_KEPT) -> int:
    """ComfyUI local : garde les `keep` surfaces IA les plus récentes (220–620 Mo chacune). En mode distant, le
    dossier est sur l'autre PC : c'est l'application de ce PC qui le nettoie."""
    root = comfyui_root_path(cfg)
    if cfg.comfyui_mode != "local" or root is None:
        return 0
    folder = root / "ComfyUI" / "output" / "local3d_surface"
    if not folder.is_dir():
        return 0
    files = sorted(folder.glob("*.glb"), key=lambda p: p.stat().st_mtime, reverse=True)
    removed = 0
    for f in files[keep:]:
        try:
            f.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def surface_available(cfg: MachineConfig, model_file: str) -> bool | None:
    """True/False si vérifiable (ComfyUI local), None sinon (distant : on tente, ComfyUI dira s'il manque)."""
    root = comfyui_root_path(cfg)
    if cfg.comfyui_mode != "local" or root is None:
        return None
    rel = model_file.removesuffix(" [output]")
    return (root / "ComfyUI" / "output" / rel).exists()


def read_generation(run_dir: Path) -> dict[str, Any]:
    try:
        return json.loads((run_dir / "generation.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def plan_for_run(ps: Any, run: Any, backend: Any, cfg: MachineConfig, budget_s: float) -> Plan:
    """Plan d'optimisation d'un run du projet (réglages effectifs, surface IA, seeds déjà essayées)."""
    gen = read_generation(ps.abs(run.run_dir))
    params = {k: v for k, v in (gen.get("effective_params") or run.params).items()
              if k not in ("surface_source", "surface_resolution")}
    meta = dict(gen.get("metadata") or {})
    notes = []
    surface = meta.get("surface") or {}
    if surface.get("model_file") and surface_available(cfg, surface["model_file"]) is False:
        meta.pop("surface")
        notes.append("Surface IA de ce run supprimée (seules les plus récentes sont gardées) : extraction non variée.")
    same = [r for r in ps.project.visible_runs() if r.backend_id == run.backend_id]
    used = {int(r.params["seed"]) for r in same if isinstance(r.params.get("seed"), (int, float))}
    full = [r.duration_s for r in same if r.status == "COMPLETED" and r.duration_s
            and not r.params.get("surface_source")]
    generation_s = float(np.median(full)) if full else float(run.duration_s or 120.0)
    out = plan(params, meta, supports_seed=backend.capabilities.supports_seed, generation_s=generation_s,
               budget_s=budget_s, used_seeds=used)
    out.notes = notes + [n for n in out.notes if not (notes and n.startswith("Extraction non variée"))]
    return out
