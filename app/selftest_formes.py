"""Auto-test du parcours « Formes CAO… » PAR L'INTERFACE, dans un projet NEUF (aucune génération IA).

    Local3DAssetForge.exe --selftest-formes <photo> <dossier_parent> [dossier_captures]

La photo n'est que lue (copiée dans le projet neuf par l'import de l'étape Image). Étapes : analyse de la photo
sélectionnée (une fois) → validation de la silhouette et des ouvertures proposées à l'intérieur → ébauche hors run →
enregistrement du travail sans construire → réouverture → construction d'un nouveau run (analyse interdite à partir
de là) → réouverture du résultat (filiation) → rejeu → géométrie comparable, STEP et GLB relus, photo inchangée →
« Suggestions IA » sur le travail rouvert (Qwen3-VL via ComfyUI ; « non vérifié » si ComfyUI est injoignable) :
propositions à confirmer, reste du travail intact, mémoire vidéo rendue.
Écrit selftest_formes_result.json dans le dossier des captures. Code de sortie 0 = OK.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path


def run_formes_selftest(app, win, ctx, photo: Path, parent: Path, shots: Path) -> None:
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMessageBox

    from app.geometry import design as D
    from app.geometry import primitives as G
    from app.geometry import travail as T
    from app.services import image_service
    from app.services.project_service import ProjectService

    shots.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    checks: dict[str, dict] = {}
    errors: list[dict] = []
    skipped: list[str] = []
    t0 = time.monotonic()
    state: dict = {}

    def log(*a) -> None:
        line = time.strftime("%H:%M:%S ") + " ".join(str(x) for x in a)
        lines.append(line)
        print(line, flush=True)

    def check(name: str, ok: bool, detail="") -> None:
        checks[name] = {"ok": bool(ok), "detail": detail}
        log("  ", "OK " if ok else "ÉCHEC", name, detail)

    QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)
    QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
    QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
    import sys
    for mod in ("generation_view", "results_view"):
        setattr(sys.modules[f"app.ui.views.{mod}"], "show_error",
                lambda _p, err, *a, **k: errors.append(err.to_dict()))

    def finish(reason: str = "") -> None:
        ok = bool(checks) and all(c["ok"] for c in checks.values()) and not errors and not reason
        result = {"ok": ok, "reason": reason, "duration_s": round(time.monotonic() - t0, 1), "photo": str(photo),
                  "project": str(state.get("root")), "checks": checks, "non_verifies": skipped, "errors": errors,
                  "log": lines}
        (shots / "selftest_formes_result.json").write_text(json.dumps(result, indent=1, ensure_ascii=False,
                                                                      default=str), encoding="utf-8")
        log("RÉSULTAT :", "OK" if ok else "ÉCHEC", reason)
        app.exit(0 if ok else 1)

    def wait_until(cond, then, timeout: float, label: str) -> None:
        start = time.monotonic()

        def tick() -> None:
            if cond():
                then()
            elif time.monotonic() - start > timeout:
                finish(f"délai dépassé : {label}")
            else:
                QTimer.singleShot(300, tick)
        tick()

    def design_of(run) -> Path:
        return ctx.abs(run.run_dir) / "cad" / "cad_design.json"

    def step_project() -> None:
        try:
            state["photo_sha"] = hashlib.sha256(photo.read_bytes()).hexdigest()
            parent.mkdir(parents=True, exist_ok=True)
            ps = ProjectService.create(parent, f"formes_{time.strftime('%H%M%S')}")
            ps.project.source_image = ps.rel(image_service.import_original(photo, ps.root, ps.project.asset_slug))
            ps.project.input_choice = "original"
            ps.save()
            state["root"] = ps.root
            ctx.set_project(ProjectService.open(ps.root))
            win.go_step(2) if hasattr(win, "go_step") else None
            gv = win.generation_view
            gv.backend.setCurrentIndex(gv.backend.findData("cad_parts"))
            log("1. projet", ps.root)
        except Exception as exc:
            return finish(f"projet : {exc}")
        QTimer.singleShot(800, step_analyse)

    def step_analyse() -> None:
        gv = win.generation_view
        dlg = gv.analyse_photo(None, modal=False)
        if dlg is None:
            return finish("analyse non ouverte")
        app.processEvents()
        t = dlg.t
        check("analyse_propositions", len(t["formes"]) >= 1, f"{len(t['formes'])} propositions")
        check("source_affichee", t["source"]["nature"] == "originale" and dlg.reference is not None
              and "Fichier analysé" in dlg.source_label.text(), t["source"].get("fichier_projet"))
        vol = t["formes"][0]
        dlg.work.validate_shape(vol["id"])
        holes = [f["id"] for f in t["formes"][1:] if f["role"] == "ouverture_traversante"
                 and D.inside(G.outline(f["geometrie"]), G.outline(vol["geometrie"]))]
        for h in holes[:4]:
            dlg.work.validate_shape(h)
        dlg.refresh()
        dlg.grab().save(str(shots / "selftest_formes_01_formes.png"))
        ok = dlg.refresh_preview(wait=True)
        check("ebauche", ok and not dlg.preview_stale() and Path(dlg._preview["rapport"]["glb"]).exists(),
              dlg.report.toPlainText()[:200])
        app.processEvents()
        state["path"] = dlg.save_travail()
        check("enregistre_sans_construire", state["path"].exists() and not ctx.project.project.runs)
        dlg.close()
        dlg2 = gv.open_travail(state["path"], modal=False)
        check("reouverture", dlg2 is not None and not dlg2.is_modified() and dlg2.t["formes"] == t["formes"])
        state["validated"] = [vol["id"]] + holes[:4]
        import app.geometry.shape_detection as sd

        def forbidden(*a, **k):
            errors.append({"message": "analyse d'image appelée après la création du travail"})
            raise RuntimeError("analyse interdite")
        state["detect"] = sd.detect
        sd.detect = forbidden
        dlg2.tabs.setCurrentIndex(1)
        app.processEvents()
        dlg2.grab().save(str(shots / "selftest_formes_02_ebauche.png"))
        if not dlg2.build():
            return finish("construction refusée")
        QTimer.singleShot(500, lambda: wait_until(lambda: gv.task is None and not ctx.busy, step_built, 600,
                                                  "construction"))

    def readable(run) -> tuple[bool, str]:
        import trimesh
        try:
            scene = trimesh.load(ctx.abs(run.raw_output) if run.raw_output else ctx.abs(run.run_dir) / "raw.glb",
                                 force="scene")
            import cadquery as cq
            step = cq.importers.importStep(str(ctx.abs(run.run_dir) / "raw_native.step"))
            return bool(scene.geometry) and len(step.solids().vals()) >= 1, f"{len(scene.geometry)} objets GLB"
        except Exception as exc:
            return False, str(exc)

    def step_built() -> None:
        gv = win.generation_view
        run = ctx.project.project.runs[-1]
        doc = D.load_design(design_of(run)) if design_of(run).exists() else {}
        check("run_construit", run.status == "COMPLETED", f"{run.run_id} {run.status}")
        check("filiation_travail", (doc.get("travail") or {}).get("travail_id") == T.load(state["path"])["travail_id"]
              and run.params.get("travail_cao") == doc["travail"]["travail_id"])
        pieces = json.loads((ctx.abs(run.run_dir) / "generation.json").read_text(encoding="utf-8"))["metadata"]["pieces"]
        check("formes_validees_construites", {p["name"] for p in pieces} == {state["validated"][0]},
              f"{[p['name'] for p in pieces]}")
        ok, detail = readable(run)
        check("step_glb_relus", ok, detail)
        try:                            # GLB retouchable dans Blender : soudé, sans normales, fermé
            import pygltflib
            import trimesh
            glb = ctx.abs(run.run_dir) / "raw.glb"
            g = next(iter(trimesh.load(glb, force="scene").geometry.values()))
            merged = g.copy()
            merged.merge_vertices()
            no_normals = all(pr.attributes.NORMAL is None for m in pygltflib.GLTF2().load(str(glb)).meshes
                             for pr in m.primitives)
            check("glb_soude_sans_normales", g.is_watertight and len(merged.vertices) == len(g.vertices) and no_normals,
                  f"{len(g.vertices)} sommets, fermé {g.is_watertight}, sans normales {no_normals}")
        except Exception as exc:
            check("glb_soude_sans_normales", False, repr(exc))
        state["run"] = run
        ctx.select_run(run.run_id)
        res = gv.open_shapes_editor(run.run_id, modal=False)
        check("resultat_rouvert", res is not None and res.source["revision"] == 1 and not res.is_modified())
        if res is not None:
            res.close_without_prompt()
        win.grab().save(str(shots / "selftest_formes_03_run.png"))
        gv.replay_design(run.run_id)
        QTimer.singleShot(500, lambda: wait_until(lambda: gv.task is None and not ctx.busy, step_replayed, 600,
                                                  "rejeu"))

    def step_replayed() -> None:
        new = ctx.project.project.runs[-1]
        src = state["run"]
        check("rejeu", new.status == "COMPLETED" and new.params.get("replay_of") == src.run_id, new.run_id)

        def summary(run):
            m = json.loads((ctx.abs(run.run_dir) / "generation.json").read_text(encoding="utf-8"))["metadata"]
            return {d["name"]: d for d in m["pieces"]}
        diffs = D.compare(summary(src), summary(new))
        check("rejeu_comparable", not diffs, diffs[:3])
        check("photo_inchangee", hashlib.sha256(photo.read_bytes()).hexdigest() == state["photo_sha"])
        step_ia()

    def step_ia() -> None:
        """Suggestions de l'IA (Qwen3-VL via ComfyUI) sur le travail rouvert ; non vérifié si ComfyUI est absent."""
        import app.geometry.shape_detection as sd
        sd.detect = state["detect"]
        from app.integrations.comfyui.client import ComfyClient
        try:
            c = ComfyClient(ctx.cfg.comfyui_url)
            try:
                c.object_info("TextGenerate")
            finally:
                c.close()
        except Exception as exc:
            skipped.append(f"suggestions IA non vérifiées : ComfyUI injoignable ({exc})")
            log("  ", "NON VÉRIFIÉ", skipped[-1])
            return finish()
        gv = win.generation_view
        dlg = gv.open_travail(state["path"], modal=False)
        n0 = len(dlg.t["formes"])
        before = {f["id"]: dict(f) for f in dlg.t["formes"]}
        dlg.request_suggestions()
        state["ia_dlg"] = dlg
        QTimer.singleShot(300, lambda: wait_until(lambda: dlg._ia_job is None, step_ia_done, 300, "suggestions IA"))
        state["ia_before"] = (n0, before)

    def step_ia_done() -> None:
        dlg = state["ia_dlg"]
        n0, before = state["ia_before"]
        added = [f for f in dlg.t["formes"] if f["origine"] == "ia"]
        ess = (T.zones(dlg.t) or [{}])[0].get("essais") or [{}]
        seen = len(ess[-1].get("ajoutees", [])) + len(ess[-1].get("deja_presentes", [])) + \
            len(ess[-1].get("decors_non_ajoutes", []))
        # l'IA a répondu (pièces ajoutées, déjà présentes ou décors) ; les ajoutées restent à confirmer
        check("suggestions_ia", seen > 0 and all(f["etat"] == "proposee" and not f["role_confirme"] for f in added),
              f"{seen} pièce(s) vue(s) par l'IA, {len(added)} ajoutée(s) · {dlg.ia_state.text()[:160]}")
        check("suggestions_sans_toucher_au_reste", all(dlg.t["formes"][i] == before[f["id"]] for i, f in
                                                       enumerate(dlg.t["formes"][:n0])) and len(T.zones(dlg.t)) == 1)
        app.processEvents()
        dlg.grab().save(str(shots / "selftest_formes_04_suggestions_ia.png"))
        dlg.close_without_prompt()
        from app.services import part_suggestion_service as P
        P.free(ctx.cfg.comfyui_url)
        finish()

    QTimer.singleShot(1500, step_project)
