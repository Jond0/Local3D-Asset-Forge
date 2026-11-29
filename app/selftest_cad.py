"""Auto-test CAO PAR L'INTERFACE, sur la COPIE d'un projet existant (aucune génération IA, aucune analyse d'image).

    Local3DAssetForge.exe --selftest-cad <copie_de_projet> <dossier_captures>

1. sélection du dernier run « pièces CAO » qui a une description (cad/cad_design.json) ;
2. rejeu par l'interface (étagère › Reconstruire depuis la description CAO) avec l'analyse d'image INTERDITE dans ce
   processus : nouveau run lié au précédent, description source inchangée (empreinte), géométrie comparable
   (volumes, boîtes, centres à 1e-6 relatif), GLB et STEP relus ;
3. éditeur « Formes CAO… » : ouverture sans écriture, modification (épaisseur globale, exclusion d'une ouverture
   s'il y en a), construction d'une révision, ouverture du résultat, lien au parent vérifié.
Écrit selftest_cad_result.json dans le dossier des captures. Code de sortie 0 = OK.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path


def run_cad_selftest(app, win, ctx, project: Path, shots: Path) -> None:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMessageBox

    from app.geometry import design as D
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
        log("  ", "OK " if ok else "ÉCHEC", name, detail if not ok else "")

    QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)
    QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
    import sys
    for mod in ("generation_view", "results_view"):
        setattr(sys.modules[f"app.ui.views.{mod}"], "show_error",
                lambda _p, err, *a, **k: errors.append(err.to_dict()))

    def forbid_analysis() -> None:
        """Toute analyse d'image dans ce processus fait échouer l'autotest."""
        import app.geometry.parts as pm
        import app.geometry.sheet_analysis as sa

        def forbidden(*a, **k):
            errors.append({"message": "analyse d'image appelée"})
            raise RuntimeError("analyse d'image interdite pendant l'autotest CAO")
        sa.analyze_sheet = pm.foreground_info = pm.sheet_parts = forbidden

    def finish(reason: str = "") -> None:
        ok = bool(checks) and all(c["ok"] for c in checks.values()) and not errors and not reason
        result = {"ok": ok, "reason": reason, "duration_s": round(time.monotonic() - t_start, 1),
                  "project": str(project), "checks": checks, "errors": errors, "log": lines}
        (shots / "selftest_cad_result.json").write_text(json.dumps(result, indent=1, ensure_ascii=False, default=str),
                                                        encoding="utf-8")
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
                QTimer.singleShot(300, tick)
        tick()

    def design_of(run) -> Path:
        return ctx.abs(run.run_dir) / "cad" / "cad_design.json"

    def summary_of(run) -> dict:
        meta = json.loads((ctx.abs(run.run_dir) / "generation.json").read_text(encoding="utf-8"))["metadata"]
        return {d["name"]: {k: d.get(k) for k in ("volume", "boite", "centre", "percages_poches", "valide")}
                for d in meta["pieces"]}

    def readable(run) -> tuple[bool, str]:
        import trimesh
        try:
            import cadquery as cq
            scene = trimesh.load(ctx.abs(run.raw_output), force="scene")
            step = cq.importers.importStep(str(ctx.abs(run.native_output))).val()
            n_meta = len(summary_of(run))
            return len(scene.geometry) == n_meta and len(step.Solids()) == n_meta, \
                f"GLB {len(scene.geometry)} objets, STEP {len(step.Solids())} solides, {n_meta} pièces"
        except Exception as exc:
            return False, repr(exc)

    # ---- 1. projet et design -----------------------------------------------------------------------------------
    def step_open() -> None:
        log("1. ouverture de la copie du projet", project)
        ctx.set_project(ProjectService.open(project))
        runs = [r for r in ctx.project.project.visible_runs()
                if r.backend_id == "cad_parts" and r.status == "COMPLETED" and r.run_dir and design_of(r).exists()]
        if not runs:
            return finish("aucun run pièces CAO avec description dans ce projet")
        src = runs[-1]
        state["src"] = src.run_id
        state["src_sha"] = hashlib.sha256(design_of(src).read_bytes()).hexdigest()
        state["src_summary"] = summary_of(src)
        state["n_runs"] = len(ctx.project.project.runs)
        ctx.select_run(src.run_id)
        check("design_selectionne", ctx.selected_run().run_id == src.run_id
              and win.results_view.acts["replay"].isEnabled(), src.run_id)
        forbid_analysis()
        log("2. rejeu par l'étagère (analyse d'image interdite)")
        win.results_view.acts["replay"].trigger()
        QTimer.singleShot(500, lambda: wait_until(lambda: win.generation_view.task is None and not ctx.busy,
                                                  step_replayed, 600, "rejeu"))

    def step_replayed() -> None:
        new = ctx.project.project.runs[-1]
        state["replay"] = new.run_id
        meta = json.loads((ctx.abs(new.run_dir) / "generation.json").read_text(encoding="utf-8"))["metadata"] \
            if new.status == "COMPLETED" else {}
        check("nouveau_run_lie", len(ctx.project.project.runs) == state["n_runs"] + 1 and new.status == "COMPLETED"
              and new.params.get("replay_of") == state["src"] and meta.get("rejeu", {}).get("run_source") == state["src"],
              f"{new.run_id} {new.status}")
        check("aucune_analyse", "aucune image lue" in (meta.get("image_lue") or {}).get("selection", "")
              and not any("analyse" in e.get("message", "") for e in errors))
        src_run = ctx.project.project.run(state["src"])
        check("description_source_inchangee",
              hashlib.sha256(design_of(src_run).read_bytes()).hexdigest() == state["src_sha"])
        check("description_recopiee", design_of(new).exists()
              and D.load_design(design_of(new)) == D.load_design(design_of(src_run)))
        if new.status == "COMPLETED":
            diffs = D.compare(summary_of(new), state["src_summary"])
            check("geometrie_comparable", not diffs, diffs[:3])
            ok, detail = readable(new)
            check("fichiers_lisibles", ok, detail)
        win.grab().save(str(shots / "selftest_cad_01_rejeu.png"))
        QTimer.singleShot(300, step_editor)

    # ---- 3. éditeur Formes CAO ---------------------------------------------------------------------------------
    def step_editor() -> None:
        opener = getattr(win.generation_view, "open_shapes_editor", None)
        if opener is None:
            return finish()            # éditeur absent de cette version : parcours 1–2 seulement
        src_run = ctx.project.project.run(state["src"])
        ctx.select_run(src_run.run_id)
        log("3. éditeur Formes CAO sur", src_run.run_id)
        before = {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in (design_of(src_run),)}
        dlg = opener(src_run.run_id, modal=False)
        if dlg is None:
            return finish("éditeur non ouvert")
        app.processEvents()
        check("ouverture_sans_ecriture", all(hashlib.sha256(p.read_bytes()).hexdigest() == h for p, h in before.items())
              and not dlg.is_modified())
        old_t = dlg.working["epaisseur"]["globale"]["valeur"]
        dlg.set_global_thickness(round(old_t * 1.5, 6), "relative")
        openings = [c["id"] for c in dlg.working["contours"] if c["role"] == "ouverture"]
        if openings:
            dlg.set_included(openings[0], False)
        check("modification_signalee", dlg.is_modified())
        dlg.grab().save(str(shots / "selftest_cad_02_editeur.png"))
        state["n_runs"] = len(ctx.project.project.runs)
        dlg.build()
        QTimer.singleShot(500, lambda: wait_until(lambda: win.generation_view.task is None and not ctx.busy,
                                                  lambda: step_built(old_t, openings[:1]), 600, "construction"))

    def step_built(old_t: float, excluded: list[str]) -> None:
        new = ctx.project.project.runs[-1]
        doc = D.load_design(design_of(new)) if design_of(new).exists() else {}
        parent = ctx.project.project.run(state["src"])
        check("revision_construite", new.status == "COMPLETED" and doc.get("revision", 0) >= 2
              and doc.get("design_id") == D.load_design(design_of(parent))["design_id"], f"{new.run_id} {new.status}")
        check("lien_parent", (doc.get("revision_precedente") or {}).get("run_id") == parent.run_id
              and (doc.get("revision_precedente") or {}).get("sha256") == D.canonical_sha(D.load_design(design_of(parent))))
        check("modifications_appliquees", doc.get("epaisseur", {}).get("globale", {}).get("valeur") ==
              round(old_t * 1.5, 6) and all(not D.effective_inclusion(doc)[e] for e in excluded))
        ctx.select_run(new.run_id)
        dlg = win.generation_view.open_shapes_editor(new.run_id, modal=False)
        check("resultat_ouvert", dlg is not None and dlg.source["revision"] == doc.get("revision"))
        if dlg is not None:
            dlg.close_without_prompt()
        ok, detail = readable(new) if new.status == "COMPLETED" else (False, new.status)
        check("resultat_lisible", ok, detail)
        win.grab().save(str(shots / "selftest_cad_03_revision.png"))
        finish()

    QTimer.singleShot(1500, step_open)
