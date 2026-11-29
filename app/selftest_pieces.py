"""Auto-test « Séparer en pièces (IA) » PAR L'INTERFACE, sur la COPIE d'un projet qui a une version traitée.

    Local3DAssetForge.exe --selftest-pieces <copie_de_projet> <run> <version> <dossier_captures>

1. ouverture de la copie, étape Blender, sélection du run et de la version, onglet « Comparer et valider » ;
2. ComfyUI prêt attendu, puis « Séparer en pièces (IA) » par le vrai bouton ;
3. vérifications : .blend et GLB des pièces écrits, au moins deux rôles, somme des faces des pièces = faces du CLEAN
   (rien d'ajouté ni de supprimé), rendus de contrôle, version et GLB d'origine inchangés.
Écrit selftest_pieces_result.json dans le dossier des captures. Code de sortie 0 = OK.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from app.integrations.comfyui.client import ComfyState


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run_pieces_selftest(app, win, ctx, project: Path, run_id: str, version: str, shots: Path) -> None:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMessageBox

    from app.services.project_service import ProjectService
    from app.ui.app_window import STEP_BLENDER

    shots.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    checks: dict[str, dict] = {}
    errors: list[dict] = []
    t_start = time.monotonic()
    state: dict = {}

    def log(*a) -> None:
        line = time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a)
        lines.append(line)
        try:
            print(line, flush=True)
        except (UnicodeEncodeError, OSError):   # console cp1252 de l'exe : « ⚠ » n'y passe pas, le test continue
            print(line.encode("ascii", "replace").decode("ascii"), flush=True)

    def check(name: str, ok: bool, detail="") -> None:
        checks[name] = {"ok": bool(ok), "detail": detail}
        log("  ", "OK " if ok else "ÉCHEC", name, detail)

    QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)
    QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
    # « Ouvrir dans Blender ? » à la fin : non (pas de fenêtre Blender pendant un auto-test) ; le reste : oui
    QMessageBox.question = staticmethod(lambda _p, titre, *a, **k: QMessageBox.StandardButton.No
                                        if titre == "Pièces prêtes" else QMessageBox.StandardButton.Yes)
    import sys
    setattr(sys.modules["app.ui.views.blender_view"], "show_error",
            lambda _p, err, *a, **k: errors.append(err.to_dict()))

    def finish(reason: str = "") -> None:
        ok = bool(checks) and all(c["ok"] for c in checks.values()) and not errors and not reason
        result = {"ok": ok, "reason": reason, "duration_s": round(time.monotonic() - t_start, 1),
                  "project": str(project), "run": run_id, "version": version, "checks": checks, "state": state,
                  "errors": errors, "log": lines}
        (shots / "selftest_pieces_result.json").write_text(json.dumps(result, indent=1, ensure_ascii=False,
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

    bv = win.blender_view

    def rec():
        run = ctx.project.project.run(run_id)
        return next((p for p in run.processings if p.version == version), None) if run else None

    def step_open() -> None:
        log("1. ouverture de la copie du projet", project)
        ctx.set_project(ProjectService.open(project))
        p = rec()
        if p is None or p.status != "COMPLETED" or not p.clean_glb:
            return finish(f"{run_id} {version} : pas de version traitée terminée")
        state["clean_sha256"] = _sha(ctx.abs(p.clean_glb))
        win.steps.setCurrentRow(STEP_BLENDER)
        ctx.select_run(run_id)
        QTimer.singleShot(1000, step_select)

    def step_select() -> None:
        for i in range(bv.procs.count()):
            if bv.procs.item(i).data(256) == version:
                bv.procs.setCurrentRow(i)
        bv.tabs.setCurrentIndex(2)
        check("version_selectionnee", bv._proc() is not None and bv._proc().version == version)
        log("2. attente de ComfyUI")
        wait_until(lambda: ctx.comfy_status is not None
                   and ctx.comfy_status.state not in (ComfyState.OFFLINE, ComfyState.STARTING, ComfyState.UNKNOWN),
                   step_click, 300, "ComfyUI prêt")

    def step_click() -> None:
        win.grab().save(str(shots / "selftest_pieces_01_avant.png"))
        check("bouton_actif", bv.pieces_btn.isVisible() and bv.pieces_btn.isEnabled(), bv.pieces_btn.text())
        log("3. découpe en pièces — ComfyUI :", ctx.comfy_status.state)
        bv.pieces_btn.click()
        if bv.task is None:
            return finish("découpe non lancée")
        state["etat_pendant"] = bv.pieces_state.text()
        wait_until(lambda: bv.task is None, step_check, 1800, "découpe en pièces")

    def step_check() -> None:
        import trimesh
        p = rec()
        check("fichiers_enregistres", bool(p and p.pieces_blend and p.pieces_glb and p.pieces_report
                                           and ctx.abs(p.pieces_blend).exists() and ctx.abs(p.pieces_glb).exists()),
              p.pieces_blend if p else None)
        if not p or not p.pieces_report:
            return finish("pas de rapport de découpe")
        rep = json.loads(ctx.abs(p.pieces_report).read_text(encoding="utf-8"))
        roles = {o["role"] for o in rep["objets"]}
        state.update(types=[t["nom"] for t in rep["types"]], objets=[o["nom"] for o in rep["objets"]],
                     temps=rep["temps"], avertissements=rep["avertissements"], masques_sam=rep["masques_sam"])
        check("plusieurs_roles", len(roles) >= 2, sorted(roles))
        check("toutes_les_faces", sum(o["faces"] for o in rep["objets"]) == rep["faces"],
              f"{sum(o['faces'] for o in rep['objets'])} / {rep['faces']}")
        scene = trimesh.load(str(ctx.abs(p.pieces_glb)), force="scene")
        attendus = rep.get("exportes") or len(rep["objets"])   # murs plans : mur d'origine masqué, hors GLB
        check("glb_pieces_separees", len(scene.geometry) == attendus,
              f"{len(scene.geometry)} maillages / {attendus} objets exportés")
        murs = [m for m in rep.get("murs_plans", []) if "plans" in m]
        if bv.pieces_murs.isChecked() and any(t["en"] == "wall" for t in rep["types"]):
            check("murs_plans", bool(murs) and all(m["plans"] <= 8 and m["plans"] + m["reliefs"] < m["avant"]
                                                   for m in murs),
                  "; ".join(f"{m['nom']} {m['avant']} → {m['plans']} + {m['reliefs']}" for m in murs))
        controle = ctx.abs(p.pieces_report).parent / "controle"
        check("rendus_controle", len(list(controle.glob("*.png"))) == 6)
        check("clean_inchange", _sha(ctx.abs(p.clean_glb)) == state["clean_sha256"])
        check("resume_affiche", "objets" in bv.pieces_state.text() and bv.open_pieces.isEnabled(),
              bv.pieces_state.text())
        QTimer.singleShot(2000, lambda: (win.grab().save(str(shots / "selftest_pieces_02_resultat.png")), finish()))

    QTimer.singleShot(4000, step_open)
