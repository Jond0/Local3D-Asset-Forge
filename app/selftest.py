"""Auto-test de bout en bout PAR L'INTERFACE (fonctionne aussi dans l'exécutable).

    Local3DAssetForge.exe --selftest <image.png> [dossier_parent] [dossier_captures]

Crée un projet, importe l'image, génère avec le backend par défaut, traite dans Blender (profil Standard),
enregistre des captures et écrit selftest_result.json dans le dossier des captures. Code de sortie 0 = OK.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path


from app.core.formatting import fmt_duration
from app.integrations.comfyui.client import ComfyState


def run_selftest(app, win, ctx, image: Path, parent: Path, shots: Path) -> None:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMessageBox

    from app.ui.views import image_view

    shots.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    errors: list[dict] = []
    t_start = time.monotonic()

    def log(*a) -> None:
        line = time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a)
        lines.append(line)
        print(line, flush=True)

    QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)

    def record_error(_parent, err, title="Erreur") -> None:
        errors.append(err.to_dict())
        log("ERREUR :", err.category, err.message, err.cause)

    for mod in ("generation_view", "blender_view", "image_view", "project_view", "results_view"):
        setattr(sys.modules[f"app.ui.views.{mod}"], "show_error", record_error)

    def finish(ok: bool, reason: str = "") -> None:
        run = ctx.selected_run()
        proc = run.processings[-1] if run and run.processings else None
        result = {"ok": ok and not errors, "reason": reason, "duration_s": round(time.monotonic() - t_start, 1),
                  "project": str(ctx.project.root) if ctx.project else None,
                  "run": run.model_dump(mode="json") if run else None,
                  "processing": proc.model_dump(mode="json") if proc else None,
                  "comfyui": str(ctx.comfy_status.state) if ctx.comfy_status else None,
                  "blender": ctx.blender.version_string if ctx.blender else None,
                  "errors": errors, "log": lines}
        (shots / "selftest_result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        log("RÉSULTAT :", "OK" if result["ok"] else "ÉCHEC", reason)
        app.exit(0 if result["ok"] else 1)

    def wait_until(cond, then, timeout: float, label: str) -> None:
        t0 = time.monotonic()

        def check() -> None:
            if cond():
                then()
            elif time.monotonic() - t0 > timeout:
                finish(False, f"délai dépassé : {label}")
            else:
                QTimer.singleShot(500, check)
        check()

    def step_project() -> None:
        log("1. création du projet dans", parent)
        win.steps.setCurrentRow(0)
        win.project_view.folder.setText(str(parent))
        win.project_view.name.setText(f"Selftest {image.stem} {time.strftime('%H%M%S')}")
        win.project_view._create()
        if not ctx.project:
            return finish(False, "projet non créé")
        log("2. import de l'image", image.name)
        image_view.QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (str(image), ""))
        win.image_view._import()
        if not ctx.project.project.prepared_image:
            return finish(False, "image non préparée")
        win.steps.setCurrentRow(1)
        QTimer.singleShot(800, lambda: win.grab().save(str(shots / "selftest_01_image.png")))
        # ComfyUI démarré par l'application met jusqu'à ~1 min à répondre : on attend qu'il soit prêt.
        wait_until(lambda: ctx.blender is not None and ctx.comfy_status is not None
                   and ctx.comfy_status.state not in (ComfyState.OFFLINE, ComfyState.STARTING, ComfyState.UNKNOWN),
                   step_generate, 240, "ComfyUI prêt / Blender détecté")

    def step_generate() -> None:
        log("3. génération — ComfyUI :", ctx.comfy_status.state, "· Blender :", ctx.blender.version_string)
        win.steps.setCurrentRow(2)
        wanted = os.environ.get("L3D_SELFTEST_BACKEND")        # ex. relief, trellis2 (défaut : celui du projet)
        if wanted:
            idx = win.generation_view.backend.findData(wanted)
            if idx < 0:
                return finish(False, f"générateur inconnu : {wanted}")
            win.generation_view.backend.setCurrentIndex(idx)
            log("   générateur :", wanted)
        btn = win.generation_view.gen_btn
        if not btn.isEnabled():   # on passe par le vrai bouton, comme l'utilisateur
            return finish(False, "bouton « Générer » désactivé alors qu'une image est prête")
        btn.click()
        if win.generation_view.task is None:
            return finish(False, "génération non lancée (ComfyUI ?)")
        wait_until(lambda: win.generation_view.task is None, step_results, 4 * 3600, "génération")

    def step_results() -> None:
        run = ctx.selected_run()
        log("   barre de progression :", win.generation_view.progress.format())
        log("   run :", run.run_id if run else None, run.status if run else None,
            fmt_duration(run.duration_s) if run and run.duration_s else "")
        if not run or run.status != "COMPLETED":
            return finish(False, "génération en échec")
        win.steps.setCurrentRow(2)
        QTimer.singleShot(2500, step_blender)

    def step_blender() -> None:
        win.grab().save(str(shots / "selftest_02_resultats.png"))
        log("4. traitement Blender, profil", win.blender_view.profile.currentData())
        win.steps.setCurrentRow(3)
        if not win.blender_view.go.isEnabled():
            return finish(False, "bouton « Lancer le traitement Blender » désactivé")
        win.blender_view.go.click()
        wait_until(lambda: win.blender_view.task is None, step_done, ctx.cfg.blender_timeout_s + 60, "Blender")

    def step_done() -> None:
        run = ctx.selected_run()
        p = run.processings[-1] if run.processings else None
        log("   traitement :", p.version if p else None, p.status if p else None, p.blend if p else None)
        if not p or p.status != "COMPLETED":
            return finish(False, "traitement Blender en échec")
        QTimer.singleShot(3000, lambda: (win.grab().save(str(shots / "selftest_03_blender.png")), finish(True)))

    QTimer.singleShot(4000, step_project)
