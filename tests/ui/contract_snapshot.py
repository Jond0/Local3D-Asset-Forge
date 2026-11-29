"""Instantané des contrats produits par l'INTERFACE réelle (fenêtre Qt hors écran), pour comparer deux versions.

Usage : <python> tests/ui/contract_snapshot.py <racine_du_code> <dossier_de_travail> <sortie.json>
(racine_du_code : ce dépôt, ou une copie de travail de la référence ; le dossier de travail est recréé à
l'identique à chaque exécution, donc les chemins de projet sont les mêmes d'une version à l'autre).

Rien n'est exécuté : ComfyUI et Blender sont interceptés. Pour chaque générateur, on clique « Générer » et on
capture le workflow API qui aurait été soumis ; pour Blender, on clique « Lancer le traitement » et on capture le
blender_job.json. On vérifie aussi que naviguer, replier / déplier et redimensionner ne change aucun réglage.
"""
import json
import os
import shutil
import sys
from pathlib import Path

root, work, out = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), Path(sys.argv[3]).resolve()
sys.path.insert(0, str(root))
# fenêtre normale : le moteur web du viewer ne fonctionne pas avec la plateforme « offscreen »

import ssl  # noqa: E402,F401
from PySide6.QtCore import QEventLoop, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

QGuiApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
import PySide6.QtWebEngineWidgets  # noqa: E402,F401
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)
sys.stdout.reconfigure(encoding='utf-8')


def trace(*a):
    print('[instantané]', *a, flush=True)



import trimesh  # noqa: E402
from PIL import Image  # noqa: E402

from app.backends import comfy_workflow  # noqa: E402
from app.core.config import load_config  # noqa: E402
from app.core.errors import ErrorCategory, L3DError  # noqa: E402
from app.domain.project import JobState, RunRecord  # noqa: E402
from app.integrations.comfyui.client import ComfyClient  # noqa: E402
from app.services import blender_service as bs  # noqa: E402
from app.services import image_service  # noqa: E402
from app.services.project_service import ProjectService  # noqa: E402
from app.ui.app_window import AppWindow  # noqa: E402
from app.ui.context import AppContext  # noqa: E402
from app.ui.theme import apply_theme  # noqa: E402

apply_theme(app)
captured: dict = {}

# l'interception provoque une erreur « annulée » que les vues affichent dans une fenêtre bloquante : neutralisée ici
import app.ui.views.blender_view as _bv  # noqa: E402
import app.ui.views.generation_view as _gv  # noqa: E402

_gv.show_error = _bv.show_error = lambda *a, **k: None


class _Stop(Exception):
    pass


# ---- interceptions (aucune génération, aucun Blender) --------------------------------------------------------------
def fake_upload(self, path, subfolder):
    import hashlib
    captured["upload_sha256"] = hashlib.sha256(Path(path).read_bytes()).hexdigest()   # contenu réellement envoyé
    return f"{subfolder}/{Path(path).name}"


def fake_submit(self, workflow):
    captured["workflow"] = json.loads(json.dumps(workflow))
    raise L3DError(ErrorCategory.CANCELLED, "instantané : soumission interceptée")


ComfyClient.upload_image = fake_upload
ComfyClient.submit = fake_submit
comfy_workflow.ComfyWorkflowBackend.ensure_ready = lambda self, env: None


def fake_headless(executable, entry, job_file, **kw):
    captured["job"] = json.loads(Path(job_file).read_text(encoding="utf-8"))
    raise L3DError(ErrorCategory.CANCELLED, "instantané : Blender intercepté")


bs.run_headless = fake_headless

# ---- projet de travail identique à chaque exécution ----------------------------------------------------------------
shutil.rmtree(work, ignore_errors=True)
work.mkdir(parents=True)
img = work / "cube_test.png"
im = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
for x in range(64, 192):
    for y in range(64, 192):
        im.putpixel((x, y), (200, 120, 40, 255))
im.save(img)
ps = ProjectService.create(work, "Contrat UI")
dst = image_service.import_original(img, ps.root, ps.project.asset_slug)
ps.project.source_image = ps.rel(dst)
ps.project.input_choice = "original"
run_dir = ps.root / "generated" / "trellis2" / "run_ref"
run_dir.mkdir(parents=True)
trimesh.creation.box(extents=(1.0, 0.5, 0.3)).export(run_dir / "raw.glb")
ps.project.runs.append(RunRecord(run_id="run_ref", backend_id="trellis2", job_id="j", status=JobState.COMPLETED,
                                 run_dir=ps.rel(run_dir), raw_output=ps.rel(run_dir / "raw.glb")))
ps.project.selected_run_id = "run_ref"
ps.save()

cfg = load_config()
ctx = AppContext(cfg)
ctx.persist_config = False
win = AppWindow(ctx)
win.resize(1600, 980)
win.show()
ctx.set_project(ProjectService.open(ps.root))


def pump(ms=300):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


def wait(cond, timeout_ms=60000):
    waited = 0
    while not cond() and waited < timeout_ms:
        pump(100)
        waited += 100


pump(800)
trace('fenêtre prête')
gv, bv = win.generation_view, win.blender_view
result = {"image": {}, "generation": {}, "blender": {}, "stability": {}, "project_id": ps.project.project_id}

# ---- image : réglages modifiés puis « Enregistrer l'image préparée » ------------------------------------------------
import hashlib  # noqa: E402

iv = win.image_view
win.steps.setCurrentRow(1)
pump()
iv.margin.setValue(0.10)
iv.tolerance.setValue(30)
iv.size.setCurrentIndex(iv.size.findData(768))
pump(400)
iv.save_btn.click()
pump(400)
saved = json.loads((ps.root / "project.json").read_text(encoding="utf-8"))
prep_file = ps.root / saved["prepared_image"]
result["image"] = {"settings_widgets": iv.settings().model_dump(mode="json"), "prep_settings": saved["prep_settings"],
                   "prepared_image": saved["prepared_image"], "input_choice": saved["input_choice"],
                   "prepared_sha256": hashlib.sha256(prep_file.read_bytes()).hexdigest(),
                   "prep_json": json.loads(prep_file.with_suffix(".prep.json").read_text(encoding="utf-8"))}
trace('image', saved["prepared_image"], saved["input_choice"])

# ---- génération : chaque générateur pilotable par ComfyUI, avec un réglage modifié -----------------------------------
for backend_id, edits in (("trellis2", {"seed": 7}), ("pixal3d_mv", {"seed": 7}),
                          ("relief", {}), ("triposr", {})):
    idx = gv.backend.findData(backend_id)
    if idx < 0:
        continue
    win.steps.setCurrentRow(2)
    gv.backend.setCurrentIndex(idx)
    pump()
    for key, value in edits.items():
        w = gv.form._widgets.get(key, (None, None))[1]
        if w is not None and hasattr(w, "setValue"):
            w.setValue(value)
    values_before = gv.form.values()
    captured.pop("workflow", None)
    if gv.gen_btn.isEnabled():
        gv.gen_btn.click()
        wait(lambda: gv.task is None)
    trace('génération', backend_id, 'capturé' if captured.get('workflow') else 'rien', gv.gen_btn.isEnabled())
    result["generation"][backend_id] = {"form_values": values_before, "workflow": captured.get("workflow"),
                                        "upload_sha256": captured.pop("upload_sha256", None)}

# ---- Blender : nettoyage conservateur, puis fusion explicite, puis Standard ---------- -------------------------------
ctx.select_run("run_ref")


def blender_case(name, profile_id, setup=None):
    win.steps.setCurrentRow(3)
    pump()
    i = bv.profile.findData(profile_id)
    bv.profile.setCurrentIndex(i)
    pump()
    if setup:
        setup()
    captured.pop("job", None)
    wait(lambda: bv.go.isEnabled(), 15000)   # le bouton s'active quand l'inspection du run est prête
    if bv.go.isEnabled():
        bv.go.click()
        wait(lambda: bv.task is None)
    trace('blender', name, 'capturé' if captured.get('job') else 'rien')
    result["blender"][name] = {"overrides": bv.mesh_overrides(), "job": captured.get("job")}


blender_case("conservateur_defaut", "nettoyage_conservateur")
blender_case("conservateur_fusion", "nettoyage_conservateur",
             lambda: getattr(bv, "cons_merge").setChecked(True))
blender_case("standard", "standard")

# ---- stabilité : navigation, panneaux, largeur de fenêtre ne changent aucun réglage ---------------------------------
win.steps.setCurrentRow(2)
gv.backend.setCurrentIndex(gv.backend.findData("trellis2"))
pump()
before_gen, before_bl = gv.form.values(), bv.mesh_overrides()
before_img = iv.settings().model_dump(mode="json")
win.steps.setCurrentRow(1)
pump(150)
if hasattr(iv, "_set_mode"):   # bascules d'aperçu (absentes de la référence)
    for mode in ("original", "compare", "prepared"):
        iv._set_mode(mode)
        pump(100)
from PySide6.QtWidgets import QWidget  # noqa: E402

for sec in [w for w in win.findChildren(QWidget) if type(w).__name__ == "CollapsibleSection"]:
    was = sec.is_expanded()
    sec.set_expanded(not was)
    pump(30)
    sec.set_expanded(was)
for row in (0, 1, 3, 4, 2, 5, 3, 6, 2):   # 5 = Journal, 6 = Paramètres (utilitaires)
    win.steps.setCurrentRow(row)
    pump(150)
if hasattr(win, "_reset_layout"):   # « Disposition par défaut » (absente de la référence)
    win._reset_layout()
    pump(150)
for w, h in ((1280, 720), (2560, 1440), (1600, 980)):
    win.resize(w, h)
    pump(150)
result["stability"] = {"image_settings_unchanged": iv.settings().model_dump(mode="json") == before_img,
                       "generation_values_unchanged": gv.form.values() == before_gen,
                       "blender_overrides_unchanged": bv.mesh_overrides() == before_bl}
out.write_text(json.dumps(result, indent=2, ensure_ascii=False, sort_keys=True), encoding="utf-8")
print("ok", out, flush=True)
os._exit(0)
