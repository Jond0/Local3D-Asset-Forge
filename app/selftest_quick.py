"""Auto-test de l'écran « Rapide » PAR L'INTERFACE (fonctionne aussi dans l'exécutable).

    Local3DAssetForge.exe --selftest-quick <photo> <dossier_parent> <usage> <dossier_captures>

1. écran Rapide, photo choisie (dialogue simulé), attente de ComfyUI et de l'analyse IA (usage proposé noté) ;
2. usage imposé (argument), « Créer mon modèle 3D » par le vrai bouton ;
3. vérifications : projet créé dans le dossier parent, run terminé, version Blender validée, exports écrits,
   pièces et murs plans si l'usage les prévoit, résumé affiché.
Écrit selftest_quick_result.json dans le dossier des captures. Code de sortie 0 = OK.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from app.integrations.comfyui.client import ComfyState


def run_quick_selftest(app, win, ctx, photo: Path, parent: Path, usage: str, shots: Path) -> None:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMessageBox

    from app.services import quick_service
    from app.ui.app_window import STEP_QUICK
    from app.ui.views import quick_view

    shots.mkdir(parents=True, exist_ok=True)
    parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    checks: dict[str, dict] = {}
    errors: list[dict] = []
    state: dict = {}
    t_start = time.monotonic()

    def log(*a) -> None:
        line = time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a)
        lines.append(line)
        try:
            print(line, flush=True)
        except (UnicodeEncodeError, OSError):   # console cp1252 de l'exe
            print(line.encode("ascii", "replace").decode("ascii"), flush=True)

    def check(name: str, ok: bool, detail="") -> None:
        checks[name] = {"ok": bool(ok), "detail": detail}
        log("  ", "OK " if ok else "ÉCHEC", name, detail)

    QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)
    QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
    quick_view.show_error = lambda _p, err, *a, **k: errors.append(err.to_dict())
    quick_view.QFileDialog.getOpenFileName = staticmethod(lambda *a, **k: (str(photo), ""))
    ctx.cfg.projects_root = str(parent)   # persist_config = False : rien n'est enregistré

    def finish(reason: str = "") -> None:
        ok = bool(checks) and all(c["ok"] for c in checks.values()) and not errors and not reason
        result = {"ok": ok, "reason": reason, "duration_s": round(time.monotonic() - t_start, 1),
                  "photo": str(photo), "usage": usage, "checks": checks, "state": state, "errors": errors,
                  "log": lines}
        (shots / "selftest_quick_result.json").write_text(json.dumps(result, indent=1, ensure_ascii=False,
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

    qv = win.quick_view

    def step_photo() -> None:
        log("1. écran Rapide, photo", photo)
        win.steps.setCurrentRow(STEP_QUICK)
        check("ecran_rapide", win.steps.currentRow() == STEP_QUICK and qv.isVisible())
        check("bouton_inactif_sans_photo", not qv.go.isEnabled())
        qv.pick.click()
        check("photo_choisie", qv.photo == photo and qv.go.isEnabled() is not None)
        wait_until(lambda: ctx.blender is not None and ctx.comfy_status is not None
                   and ctx.comfy_status.state in (ComfyState.AVAILABLE, ComfyState.BUSY), step_analysis, 300,
                   "ComfyUI prêt / Blender détecté")

    def step_analysis() -> None:
        qv._maybe_analyze()
        log("2. analyse IA de la photo")
        wait_until(lambda: qv.analysis is not None or (qv.analysis_task is None and "indisponible" in
                                                       qv.analysis_label.text()), step_go, 300, "analyse IA")

    def step_go() -> None:
        reco, why = quick_service.recommend(qv.analysis, qv.usages)
        state["analyse"] = {k: (qv.analysis or {}).get(k) for k in ("object", "category", "form")}
        state["usage_propose"] = reco
        log("   usage proposé :", reco, why)
        check("usage_coche_selon_analyse", reco is None or qv.usage_id() == reco, qv.usage_id())
        qv.cards[usage].click()
        check("usage_choisi", qv.usage_id() == usage)
        win.grab().save(str(shots / "selftest_quick_01_avant.png"))
        log("3. création —", usage)
        qv.go.click()
        if qv.task is None:
            return finish("création non lancée")
        check("annuler_visible", qv.cancel_btn.isVisible())
        wait_until(lambda: qv.task is None, lambda: QTimer.singleShot(2000, step_check), 4 * 3600, "création rapide")

    def step_check() -> None:   # 2 s après la fin : mise en page, défilement et vue 3D à jour
        res = qv._result
        win.grab().save(str(shots / "selftest_quick_02_resultat.png"))
        loaded = getattr(win, "_loaded", None)
        check("vue_3d_modele_cree", res is None or (loaded is not None and loaded[0] == "view"), loaded)
        if res is None:
            return finish("pas de résultat (voir erreurs)")
        state.update(project=str(res.project_root), run=res.run_id, version=res.version, durations=res.durations,
                     warnings=res.warnings, exports=[str(p) for p in res.exports])
        r = quick_service.resolve(usage)
        check("projet_dans_le_dossier", res.project_root.parent == parent and ctx.project is not None
              and ctx.project.root == res.project_root, str(res.project_root))
        run = ctx.project.project.run(res.run_id)
        rec = next((p for p in run.processings if p.version == res.version), None) if run else None
        check("run_termine", run is not None and str(run.status).endswith("COMPLETED"), run.status if run else None)
        check("version_validee", rec is not None and rec.validated and rec.status == "COMPLETED")
        check("blend_ecrit", res.blend is not None and res.blend.exists(), str(res.blend))
        exts = sorted({p.suffix for p in res.exports if p.exists()})
        check("exports", all(e in exts for e in r["exports"]), exts)
        if r["pieces"]:
            check("pieces", res.pieces_blend is not None and res.pieces_blend.exists(), str(res.pieces_blend))
            if res.pieces_blend and rec.pieces_report:
                rep = json.loads(ctx.abs(rec.pieces_report).read_text(encoding="utf-8"))
                state["pieces"] = [o["nom"] for o in rep["objets"]]
                state["murs_plans"] = rep.get("murs_plans")
                if r["murs_plans"] and any(t["en"] == "wall" for t in rep["types"]):
                    check("murs_plans", any("plans" in m for m in rep.get("murs_plans", [])), rep.get("murs_plans"))
        check("resume_affiche", "Terminé" in qv.state.text() and qv.open_blend.isVisible(), qv.state.text()[:200])
        QTimer.singleShot(1000, finish)

    QTimer.singleShot(3000, step_photo)
