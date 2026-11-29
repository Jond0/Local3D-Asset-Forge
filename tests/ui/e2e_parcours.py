"""Parcours de bout en bout sur la COPIE d'un projet existant (aucune génération IA, Blender réel).

Usage : <python> tests/ui/e2e_parcours.py <projet_existant> <dossier_de_travail_vide> <run_id>

1. copie du projet (l'original n'est jamais ouvert en écriture) et empreintes des entrées ;
2. ancien projet rouvert : runs listés, run choisi, contenu détecté à l'export lu dans son rapport ;
3. traitement Blender réel du run (profil conservateur par défaut) par le bouton de l'écran Blender ;
4. valider → rejeter → réhabiliter → valider, par les boutons ;
5. import d'un GLB retouché (le CLEAN obtenu) comme nouvelle version : limitations affichées ;
6. export GLB (copie) et OBJ (conversion Blender) de la version validée, puis relecture des fichiers ;
7. empreintes de l'original, de l'image préparée et du RAW : inchangées (copie et projet d'origine).
Sortie : JSON sur la sortie standard, code 0 si tout est conforme.
"""
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
src, work, run_id = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3]
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.stdout.reconfigure(encoding="utf-8")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

app = QApplication(sys.argv)
from app.core.config import load_config  # noqa: E402
from app.integrations.blender.detect import best, detect_all  # noqa: E402
from app.services.blender_service import BlenderService  # noqa: E402
from app.services.project_service import ProjectService  # noqa: E402
from app.ui import ui_state  # noqa: E402
from app.ui.context import AppContext  # noqa: E402
import app.ui.views.blender_view as bvm  # noqa: E402
import app.ui.views.exports_view as evm  # noqa: E402
from app.ui.views.results_view import ResultsView  # noqa: E402

ui_state.set_enabled(False)
errors: list[str] = []
bvm.show_error = evm.show_error = lambda _p, err, *a, **k: errors.append(f"{err.category}: {err.message}")
QMessageBox.warning = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Yes)
QMessageBox.information = staticmethod(lambda *a, **k: QMessageBox.StandardButton.Ok)
checks: dict[str, object] = {}


def sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def wait(cond, timeout=900):
    end = time.monotonic() + timeout
    while not cond() and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.05)
    return cond()


def check(name, ok, detail=""):
    checks[name] = {"ok": bool(ok), "detail": detail}


# 1. copie
proj = json.loads((src / "project.json").read_text(encoding="utf-8"))
run_src = next(r for r in proj["runs"] if r["run_id"] == run_id)
inputs = {k: src / v for k, v in (("original", proj["source_image"]), ("preparee", proj["prepared_image"]),
                                  ("raw", run_src["raw_output"])) if v}
before = {k: sha(p) for k, p in inputs.items()}
shutil.rmtree(work, ignore_errors=True)
shutil.copytree(src, work / src.name)
root = work / src.name
check("copie_identique", all(sha(root / p.relative_to(src)) == h for (k, p), h in zip(inputs.items(), before.values())))

# 2. réouverture
cfg = load_config()
ctx = AppContext(cfg)
ctx.persist_config = False
ctx.blender = best(detect_all(cfg.blender_executable), cfg.blender_executable)
cfg.blender_executable = ctx.blender.executable if ctx.blender else cfg.blender_executable
ctx.set_project(ProjectService.open(root))
rv, bv, ev = ResultsView(ctx), bvm.BlenderView(ctx), evm.ExportsView(ctx)
check("runs_listes", rv.shelf.count() == len([r for r in proj["runs"] if not r.get("deleted")]), rv.shelf.count())
ctx.select_run(run_id)
app.processEvents()
check("run_selectionne", ctx.selected_run().run_id == run_id and f"<b>{run_id}</b>" in bv.run_label.text())
rep = ctx.mesh_report(ctx.selected_run()) or {}
check("contenu_export_lu", f"{rep.get('triangle_count', 0):,}".replace(",", " ") in ev.content.text(),
      ev.content.text()[:200])
check("export_sans_promesse_pbr", "PBR" not in ev.note.text(), ev.note.text())

# 3. Blender réel par le bouton
n0 = len(ctx.selected_run().processings)
profile = bv.profile.currentData()
wait(lambda: bv.go.isEnabled(), 30)
bv.go.click()
ok = wait(lambda: bv.task is None, cfg.blender_timeout_s + 120)
run = ctx.selected_run()
p = run.processings[-1] if len(run.processings) > n0 else None
check("blender_traitement", ok and p is not None and p.status == "COMPLETED",
      f"profil {profile} · {p.version if p else None} · {p.status if p else None} · {errors}")
check("onglet_comparer_apres_traitement", bv.tabs.currentIndex() == 2)

# 4. valider → rejeter → réhabiliter → valider
bv.procs.setCurrentRow(0)
seq = []
for btn in (bv.validate, bv.reject, bv.reject, bv.validate):
    bv.procs.setCurrentRow(0)
    btn.click()
    app.processEvents()
    q = ctx.selected_run().processings[-1]
    seq.append((q.validated, q.rejected))
check("valider_rejeter_rehabiliter", seq == [(True, False), (False, True), (False, False), (True, False)], seq)
saved = json.loads((root / "project.json").read_text(encoding="utf-8"))
sp = next(r for r in saved["runs"] if r["run_id"] == run_id)["processings"][-1]
check("etat_enregistre", sp["validated"] is True and sp["rejected"] is False)

# 5. import manuel
clean = ctx.abs(p.clean_glb) if p else None
imp = BlenderService(ctx.project, cfg).import_manual(ctx.selected_run(), clean, p) if clean else None
ctx.runsChanged.emit()
bv.procs.setCurrentRow(0)
check("import_manuel", imp is not None and imp.source == "manual_import"
      and "sans .blend ni aperçus" in bv.version_label.text() and "Pas de .blend associé" in bv.details.text(),
      bv.version_label.text())

# 6. export de la version validée, relecture
import trimesh  # noqa: E402
ev.refresh()
key = f"blender:{p.version}" if p else None
check("source_validee_proposee", key is not None and ev.source.findData(key) >= 0,
      [ev.source.itemData(i) for i in range(ev.source.count())])
check("version_importee_non_exportable_sans_validation",
      imp is not None and ev.source.findData(f"blender:{imp.version}") < 0)
outs = {}
for ext in (".glb", ".obj"):
    ev.source.setCurrentIndex(ev.source.findData(key))
    ev.format.setCurrentIndex(ev.format.findData(ext))
    n_files = len(list((root / "exports").rglob(f"*{ext}")))
    ev.go.click()
    wait(lambda: ev.task is None, 600)
    files = sorted((root / "exports").rglob(f"*{ext}"), key=lambda f: f.stat().st_mtime)
    if len(files) > n_files:
        m = trimesh.load(files[-1], force="mesh", process=False)
        outs[ext] = {"file": str(files[-1].relative_to(root)), "triangles": int(len(m.faces))}
crep = json.loads((root / "processed" / run_id / p.version / "clean_mesh_report.json").read_text(encoding="utf-8")) \
    if p else {}
check("export_relu", set(outs) == {".glb", ".obj"} and outs[".glb"]["triangles"] == crep.get("triangle_count"),
      {"exports": outs, "clean_triangles": crep.get("triangle_count"), "errors": errors})

# 7. entrées inchangées
after_copy = {k: sha(root / pth.relative_to(src)) for k, pth in inputs.items()}
after_src = {k: sha(pth) for k, pth in inputs.items()}
check("entrees_inchangees", after_copy == before and after_src == before, {"avant": before, "copie": after_copy})

ok = all(c["ok"] for c in checks.values())
print(json.dumps({"ok": ok, "projet": str(root), "run": run_id, "checks": checks}, indent=1, ensure_ascii=False), flush=True)
os._exit(0 if ok else 1)
