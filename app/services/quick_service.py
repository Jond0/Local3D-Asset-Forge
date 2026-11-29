"""Écran « Rapide » : tout le parcours en un clic, à partir d'une photo et d'un USAGE (config/usages.toml).

Projet (nouveau ou ouvert) → import de la photo → détourage IA et préparation → génération → traitement Blender
→ version validée → découpe en pièces et murs plans (si l'usage le prévoit) → exports. Chaque étape appelle les
mêmes services que le parcours détaillé : le projet produit reste ouvrable et retouchable étape par étape.
Pas de Qt ici : on_step(clé, libellé) et on_line(ligne) informent l'interface."""
from __future__ import annotations

import threading
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from app.core.config import MachineConfig
from app.core.errors import ErrorCategory, L3DError
from app.core.logging import LOG
from app.core.paths import config_dir
from app.domain.image import PrepSettings
from app.services import bg_removal_service, export_service, image_service, preset_service, upscale_service
from app.services.project_service import ProjectService

ETAPES = {"projet": "Projet et photo", "image": "Détourage et préparation de l'image", "generation": "Génération 3D",
          "blender": "Nettoyage et allègement (Blender)", "pieces": "Découpe en pièces (IA)",
          "murs": "Murs en grandes faces planes", "export": "Export des fichiers"}


def load_usages() -> dict[str, dict[str, Any]]:
    return tomllib.loads((config_dir() / "usages.toml").read_text(encoding="utf-8")).get("usages", {})


def resolve(usage_id: str, usages: dict | None = None, presets: dict | None = None) -> dict[str, Any]:
    """Réglages complets d'un usage : pré-réglage de base complété par les sous-tables de l'usage."""
    usages = usages if usages is not None else load_usages()
    presets = presets if presets is not None else preset_service.load_presets()
    u = usages[usage_id]
    base = presets.get(u.get("preset", ""), {})
    return {"id": usage_id, "label": u["label"],
            "backend": u.get("backend", base.get("backend", "trellis2")),
            "blender_profile": u.get("blender_profile", base.get("blender_profile", "standard")),
            "image": {**base.get("image", {}), **u.get("image", {})},
            "params": {**base.get("params", {}), **u.get("params", {})},
            "mesh": {**base.get("mesh", {}), **u.get("mesh", {})},
            "pieces": bool(u.get("pieces")), "murs_plans": bool(u.get("murs_plans")),
            "exports": list(u.get("exports", [".glb"])), "preset": u.get("preset", "")}


def etapes(r: dict[str, Any]) -> list[str]:
    """Étapes réellement parcourues pour cet usage (pour la liste affichée)."""
    out = ["projet", "image", "generation", "blender"]
    if r["pieces"]:
        out.append("pieces")
        if r["murs_plans"]:
            out.append("murs")
    return out + ["export"]


def recommend(analysis: dict[str, Any] | None, usages: dict | None = None) -> tuple[str | None, str]:
    """(usage recommandé, raison) d'après l'analyse IA de la photo ; (None, '') sans analyse exploitable."""
    if not analysis:
        return None, ""
    usages = usages if usages is not None else load_usages()
    obj = analysis.get("object") or "objet"
    if analysis.get("form") == "relief":
        return ("relief", f"« {obj} » est un relief vu de face.") if "relief" in usages else (None, "")
    cat = analysis.get("category", "")
    for uid, u in usages.items():
        if cat in u.get("categories", []):
            return uid, f"« {obj} » : catégorie {cat}."
    return None, ""


@dataclass
class QuickResult:
    project_root: Path
    run_id: str = ""
    version: str = ""
    blend: Path | None = None
    pieces_blend: Path | None = None
    exports: list[Path] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    durations: dict[str, float] = field(default_factory=dict)


class QuickPipeline:
    def __init__(self, cfg: MachineConfig, registry) -> None:
        self.cfg = cfg
        self.registry = registry

    def run(self, photo: Path, usage_id: str, *, project: ProjectService | None, cancel: threading.Event,
            on_step: Callable[[str, str], None] = lambda k, m: None,
            on_line: Callable[[str], None] = lambda l: None,
            on_project: Callable[[ProjectService], None] = lambda ps: None,
            on_tracker: Callable[[Any], None] = lambda t: None) -> QuickResult:
        r = resolve(usage_id)
        be = self.registry.get(r["backend"])
        if not be.available:
            raise L3DError(ErrorCategory.MODEL_MISSING, f"Le générateur « {be.display_name} » n'est pas disponible.",
                           suggestion="Ouvrez Paramètres › Modèles IA pour l'installer, ou choisissez un autre usage.")
        if not self.cfg.blender_executable or not Path(self.cfg.blender_executable).exists():
            raise L3DError(ErrorCategory.BLENDER_NOT_FOUND, "Blender 5.2 n'est pas détecté.",
                           suggestion="Paramètres › Blender : indiquez blender.exe.")
        t_all = time.perf_counter()
        durations: dict[str, float] = {}
        warnings: list[str] = []

        def step(key: str, detail: str = "") -> float:
            if cancel.is_set():
                raise L3DError(ErrorCategory.CANCELLED, "Création annulée.")
            on_step(key, detail or ETAPES[key])
            return time.perf_counter()

        # 1. projet + photo
        t = step("projet")
        ps = project or ProjectService.create(Path(self.cfg.projects_root), Path(photo).stem.replace("_", " "))
        on_project(ps)
        dst = image_service.import_original(Path(photo), ps.root, ps.project.asset_slug)
        p = ps.project
        p.source_image, p.prepared_image, p.analysis, p.advanced, p.extra_views = ps.rel(dst), None, None, None, {}
        p.prep_settings.manual_crop = None
        ps.save()
        durations["projet_s"] = round(time.perf_counter() - t, 1)

        # 2. image : agrandissement si demandé, détourage IA, préparation
        t = step("image")
        s = PrepSettings.model_validate({**PrepSettings().model_dump(), **{
            k: v for k, v in r["image"].items() if k in PrepSettings.model_fields}})
        src = dst
        pdir = ps.root / "source" / "prepared"
        url, pid = self.cfg.comfyui_url, p.project_id
        if s.upscale > 1:
            try:
                src = upscale_service.upscale(dst, pdir, s.upscale, url, pid, cancel)
            except L3DError as exc:
                if exc.category == ErrorCategory.CANCELLED:
                    raise
                warnings.append(f"Agrandissement IA ignoré : {exc.message}")
        mask = None
        if s.bg_mode == "ai":
            try:
                mask = bg_removal_service.compute_mask(src, pdir, url, pid, cancel)
            except L3DError as exc:
                if exc.category == ErrorCategory.CANCELLED:
                    raise
                warnings.append(f"Détourage IA indisponible ({exc.message}) : fond uni utilisé.")
                s = s.model_copy(update={"bg_mode": "plain"})
        out = image_service.prepare(src, pdir, s, ai_alpha=mask)
        p.prepared_image, p.prep_settings, p.input_choice = ps.rel(out), s, "prepared"
        p.preset_id = r["preset"] or p.preset_id
        ps.save()
        durations["image_s"] = round(time.perf_counter() - t, 1)

        # 3. génération
        from app.services.generation_service import GenerationService
        t = step("generation", f"Génération 3D ({be.display_name})")
        params = {**be.default_params(), **{k: v for k, v in r["params"].items()}}
        gen = GenerationService(ps, self.cfg)
        threading.Thread(target=lambda: _wait_tracker(gen, on_tracker, cancel), daemon=True).start()
        for essai in range(3):   # manque de mémoire vidéo : réglages plus légers (comme le parcours détaillé)
            try:
                run = gen.generate(be, params, f"rapide_{usage_id}", cancel,
                                   on_state=lambda _run, st, msg: on_line(f"L3D_GEN {st} {msg}"))
                break
            except L3DError as exc:
                lighter = be.fallback_params(params, f"{exc.message} {exc.original}") \
                    if exc.category == ErrorCategory.OUT_OF_VRAM and essai < 2 else None
                if lighter is None:
                    raise
                changes = ", ".join(f"{k} {params.get(k)} → {v}" for k, v in lighter.items() if params.get(k) != v)
                warnings.append(f"Mémoire vidéo insuffisante : nouvel essai avec {changes}.")
                on_step("generation", f"Génération 3D ({be.display_name}), réglages allégés")
                params = lighter
                threading.Thread(target=lambda: _wait_tracker(gen, on_tracker, cancel), daemon=True).start()
        on_tracker(None)
        if run.status != "COMPLETED":
            raise L3DError(ErrorCategory.UNKNOWN_ERROR, f"La génération n'a pas abouti ({run.status}).")
        p.selected_run_id = run.run_id
        ps.save()
        durations["generation_s"] = round(time.perf_counter() - t, 1)

        # 4. Blender : nettoyage / allègement, version validée d'office (choix de l'usage)
        from app.services.blender_service import BlenderService
        t = step("blender")
        rec = BlenderService(ps, self.cfg).process(run, r["blender_profile"], cancel=cancel, overrides=r["mesh"],
                                                   on_line=on_line)
        rec.validated = True
        rec.warnings = list(rec.warnings) + [f"Validée automatiquement par l'écran Rapide (usage « {r['label']} »)."]
        ps.save()
        warnings += [w for w in rec.warnings if "Validée automatiquement" not in w]
        durations["blender_s"] = round(time.perf_counter() - t, 1)
        result = QuickResult(ps.root, run.run_id, rec.version, ps.abs(rec.blend))

        # 5. pièces (+ murs plans)
        if r["pieces"]:
            from app.services.pieces_service import PiecesService
            t = step("pieces")
            def ligne(l: str) -> None:   # l'étape « murs » se passe dans la découpe (passe Blender finale)
                if l.strip() == "L3D_STEP murs":
                    on_step("murs", ETAPES["murs"])
                on_line(l)
            try:
                PiecesService(ps, self.cfg).split(run, rec, cancel=cancel, on_line=ligne,
                                                  murs_plans=r["murs_plans"])
                result.pieces_blend = ps.abs(rec.pieces_blend)
            except L3DError as exc:
                if exc.category == ErrorCategory.CANCELLED:
                    raise
                warnings.append(f"Découpe en pièces non faite : {exc.message}")
            durations["pieces_s"] = round(time.perf_counter() - t, 1)

        # 6. exports (la version découpée est exportée en GLB à côté, si elle existe)
        t = step("export")
        for ext in r["exports"]:
            try:
                result.exports.append(export_service.export(ps, run, f"blender:{rec.version}", ext,
                                                            self.cfg.blender_executable, cancel,
                                                            geometry_only=ext == ".stl"))
            except L3DError as exc:
                if exc.category == ErrorCategory.CANCELLED:
                    raise
                warnings.append(f"Export {ext} non fait : {exc.message}")
        if rec.pieces_glb:
            import shutil
            from app.core.paths import unique_path
            src_glb = ps.abs(rec.pieces_glb)
            target = unique_path(ps.root / "exports" / "glb" / src_glb.name)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_glb, target)
            result.exports.append(target)
        durations["export_s"] = round(time.perf_counter() - t, 1)
        durations["total_s"] = round(time.perf_counter() - t_all, 1)
        result.warnings, result.durations = warnings, durations
        LOG.info("quick_service", "quick_completed", data={"usage": usage_id, "run": run.run_id,
                                                            "version": rec.version, "durations": durations,
                                                            "warnings": warnings})
        return result


def _wait_tracker(gen, on_tracker, cancel: threading.Event) -> None:
    """Transmet le suivi d'avancement de la génération dès qu'il existe (créé par GenerationService.generate)."""
    for _ in range(600):
        if gen.tracker is not None or cancel.is_set():
            on_tracker(gen.tracker)
            return
        time.sleep(0.2)
