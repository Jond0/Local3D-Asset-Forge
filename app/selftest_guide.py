"""Auto-test « Guider TRELLIS.2 par la CAO » PAR L'INTERFACE, sur la COPIE d'un projet qui a un solide Formes CAO.

    Local3DAssetForge.exe --selftest-guide <copie_de_projet> <run_cad> <dossier_captures>

1. ouverture de la copie, sélection du run Formes CAO construit, raccourci « Générer avec TRELLIS.2 (guidé) » :
   TRELLIS.2 choisi, guidage coché sur ce run, rien de lancé ;
2. textures activées (parcours complet), puis « Générer » par le vrai bouton (ComfyUI prêt attendu) ;
3. vérifications : run terminé, paramètres et traçabilité (generation.json), flux soumis (grille, encodeur,
   denoise, plus de latent vide), grille envoyée = coque du solide recalculée, écart du résultat au solide.
Écrit selftest_guide_result.json dans le dossier des captures. Code de sortie 0 = OK.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from app.integrations.comfyui.client import ComfyState

MAX_ECART_PCT = 1.2     # écart moyen au solide (% de la diagonale) ; essais B 0,3 : 0,47–0,79 (libre : 1,3–5,4)


def ecart_au_solide(result_glb: Path, cad_glb: Path) -> float:
    """Écart symétrique moyen (% de la diagonale du résultat) après le même calage que les essais : solide centré sur
    le résultat, même plus grande dimension (repère du GLB commun : y vers le haut, face avant vers +z)."""
    import numpy as np
    import trimesh
    from scipy.spatial import cKDTree
    m = trimesh.load(str(result_glb), force="mesh", process=False)
    c = trimesh.load(str(cad_glb), force="mesh", process=False)
    lo, hi = c.bounds
    c.apply_translation(-(lo + hi) / 2)
    c.apply_scale(float(m.extents.max()) / float(c.extents.max()))
    c.apply_translation(m.bounds.mean(axis=0))
    pa, _ = trimesh.sample.sample_surface(m, 100_000, seed=1)
    pb, _ = trimesh.sample.sample_surface(c, 100_000, seed=2)
    d = np.concatenate([cKDTree(pb).query(pa)[0], cKDTree(pa).query(pb)[0]])
    return float(d.mean() / np.linalg.norm(m.extents) * 100)


def run_guide_selftest(app, win, ctx, project: Path, cad_run: str, shots: Path) -> None:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMessageBox

    from app.services.project_service import ProjectService

    shots.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    checks: dict[str, dict] = {}
    errors: list[dict] = []
    t_start = time.monotonic()
    state: dict = {}

    def log(*a) -> None:
        line = time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a)
        lines.append(line)
        print(line, flush=True)

    def check(name: str, ok: bool, detail="") -> None:
        checks[name] = {"ok": bool(ok), "detail": detail}
        log("  ", "OK " if ok else "ÉCHEC", name, detail)

    QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
    import sys
    for mod in ("generation_view", "results_view"):
        setattr(sys.modules[f"app.ui.views.{mod}"], "show_error",
                lambda _p, err, *a, **k: errors.append(err.to_dict()))

    def finish(reason: str = "") -> None:
        ok = bool(checks) and all(c["ok"] for c in checks.values()) and not errors and not reason
        result = {"ok": ok, "reason": reason, "duration_s": round(time.monotonic() - t_start, 1),
                  "project": str(project), "cad_run": cad_run, "checks": checks, "state": state,
                  "errors": errors, "log": lines}
        (shots / "selftest_guide_result.json").write_text(json.dumps(result, indent=1, ensure_ascii=False,
                                                                     default=str), encoding="utf-8")
        log("RÉSULTAT :", "OK" if ok else "ÉCHEC", reason)
        app.exit(0 if ok else 1)

    def wait_until(cond, then, timeout: float, label: str) -> None:
        t0 = time.monotonic()

        def tick() -> None:
            if cond():
                then()
            elif time.monotonic() - t0 > timeout:
                finish(f"délai dépassé : {label}")
            else:
                QTimer.singleShot(500, tick)
        tick()

    gv = win.generation_view

    def step_open() -> None:
        log("1. ouverture de la copie du projet", project)
        ctx.set_project(ProjectService.open(project))
        run = ctx.project.project.run(cad_run)
        glb = ctx.abs(run.run_dir) / "cad" / "parts.glb" if run and run.run_dir else None
        if glb is None or not glb.exists():
            return finish(f"{cad_run} : pas de solide cad/parts.glb dans ce projet")
        state["parts_glb"] = str(glb)
        state["n_runs"] = len(ctx.project.project.runs)
        win.steps.setCurrentRow(2)
        ctx.select_run(cad_run)
        QTimer.singleShot(800, step_shortcut)

    def step_shortcut() -> None:
        check("raccourci_visible", gv.guided_btn.isVisible() and gv.guided_btn.isEnabled())
        gv.guided_btn.click()
        v = gv.form.values()
        check("raccourci_prepare_sans_lancer", gv.backend.currentData() == "trellis2" and gv.task is None
              and v.get("guide_cad") is True and v.get("guide_run") == cad_run and v.get("guide_denoise") == 0.3,
              {k: v.get(k) for k in ("guide_cad", "guide_run", "guide_denoise")})
        gv.form._widgets["with_textures"][1].setChecked(True)
        QTimer.singleShot(1000, step_wait_comfy)     # capture après le rafraîchissement de l'écran

    def step_wait_comfy() -> None:
        win.grab().save(str(shots / "selftest_guide_01_panneau.png"))
        log("2. attente de ComfyUI")
        wait_until(lambda: ctx.comfy_status is not None
                   and ctx.comfy_status.state not in (ComfyState.OFFLINE, ComfyState.STARTING, ComfyState.UNKNOWN),
                   step_generate, 300, "ComfyUI prêt")

    def step_generate() -> None:
        log("3. génération guidée — ComfyUI :", ctx.comfy_status.state)
        if not gv.gen_btn.isEnabled():
            return finish("bouton « Générer » désactivé")
        gv.gen_btn.click()
        if gv.task is None:
            return finish("génération non lancée")
        wait_until(lambda: gv.task is None, step_check, 3600, "génération guidée")

    def step_check() -> None:
        import numpy as np

        from app.geometry.structure_grid import cad_shell_grid
        run = ctx.project.project.runs[-1]
        state["run"] = run.run_id
        state["duration_s"] = run.duration_s
        check("run_termine", len(ctx.project.project.runs) == state["n_runs"] + 1 and run.status == "COMPLETED"
              and run.backend_id == "trellis2", f"{run.run_id} {run.status} {run.backend_id}")
        if run.status != "COMPLETED":
            return finish("génération guidée en échec")
        rd = ctx.abs(run.run_dir)
        check("parametres_enregistres", run.params.get("guide_cad") is True and run.params.get("guide_run") == cad_run
              and "guide_grid_ref" not in run.params, {k: run.params.get(k) for k in ("guide_cad", "guide_run")})
        meta = json.loads((rd / "generation.json").read_text(encoding="utf-8")).get("metadata", {})
        g = meta.get("guidage_cao") or {}
        state["guidage_cao"] = g
        check("tracabilite", g.get("run_id") == cad_run and g.get("denoise") == 0.3 and len(g.get("grid_sha256", "")) == 64
              and len(g.get("parts_sha256", "")) == 64, g)
        wf = json.loads((rd / "workflow.api.json").read_text(encoding="utf-8"))
        classes = {n["class_type"] for n in wf.values()}
        sampler = next(n for n in wf.values() if n.get("_meta", {}).get("title") == "L3D_SAMPLER_STRUCTURE")
        check("flux_guide", {"L3DLoadStructure", "L3DEncodeStructure"} <= classes
              and "EmptyTrellis2LatentStructure" not in classes and sampler["inputs"]["denoise"] == 0.3
              and sampler["inputs"]["latent_image"][0] == "951")
        sent = np.load(rd / "structure_cao.npy")
        check("grille_envoyee_conforme", np.array_equal(sent, cad_shell_grid(Path(state["parts_glb"]))),
              int(sent.sum()))
        ecart = ecart_au_solide(ctx.abs(run.raw_output), Path(state["parts_glb"]))
        state["ecart_au_solide_pct"] = round(ecart, 3)
        check("ecart_au_solide", ecart <= MAX_ECART_PCT, f"{ecart:.2f} % (seuil {MAX_ECART_PCT} %)")
        ctx.select_run(run.run_id)
        QTimer.singleShot(3000, lambda: (win.grab().save(str(shots / "selftest_guide_02_resultat.png")), finish()))

    QTimer.singleShot(4000, step_open)
