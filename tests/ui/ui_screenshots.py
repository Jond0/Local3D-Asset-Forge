"""Captures réelles de la fenêtre (Projet, Image, Génération, Blender ×3 onglets, Export, Journal) à une taille et une
échelle données.

Usage : <python> tests/ui/ui_screenshots.py <dossier_projet_test | dossier_vide_à_créer> <sortie> <échelle> <LxH> [<LxH> …]
L'échelle Windows est simulée par QT_SCALE_FACTOR (fixée avant la création de l'application). Rien n'est généré :
le projet de test (celui de contract_snapshot.py) contient déjà un résultat ; la configuration n'est pas modifiée.
"""
import os
import sys
from pathlib import Path

project, out, scale = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3]
sizes = [tuple(int(v) for v in s.split("x")) for s in sys.argv[4:]]
os.environ["QT_SCALE_FACTOR"] = scale
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import ssl  # noqa: E402,F401
from PySide6.QtCore import QEventLoop, Qt, QTimer  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

QGuiApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
import PySide6.QtWebEngineWidgets  # noqa: E402,F401
from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication(sys.argv)
sys.stdout.reconfigure(encoding="utf-8")

from app.core.config import load_config  # noqa: E402
from app.services.project_service import ProjectService  # noqa: E402
from app.ui.app_window import (STEP_BLENDER, STEP_EXPORT, STEP_GENERATION, STEP_IMAGE, STEP_LOGS,  # noqa: E402
                               STEP_PROJECT, AppWindow)
from app.ui.context import AppContext  # noqa: E402
from app.ui.theme import apply_theme  # noqa: E402

apply_theme(app)


def make_project(work: Path) -> Path:
    """Projet propre : image de test + un run TRELLIS.2 terminé (pavé), comme dans contract_snapshot.py."""
    import shutil

    import trimesh
    from PIL import Image

    from app.domain.project import JobState, RunRecord
    from app.services import image_service
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    im = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    for x in range(64, 192):
        for y in range(64, 192):
            im.putpixel((x, y), (200, 120, 40, 255))
    im.save(work / "cube_test.png")
    # L3D_SHOT_IMAGE : photo de test (copiée dans le projet par import_original ; l'original n'est jamais modifié)
    photo = Path(os.environ["L3D_SHOT_IMAGE"]) if os.environ.get("L3D_SHOT_IMAGE") else work / "cube_test.png"
    ps = ProjectService.create(work, "Captures UI")
    ps.project.source_image = ps.rel(image_service.import_original(photo, ps.root, ps.project.asset_slug))
    run_dir = ps.root / "generated" / "trellis2" / "run_001"
    run_dir.mkdir(parents=True)
    trimesh.creation.box(extents=(1.0, 0.5, 0.3)).export(run_dir / "raw.glb")
    ps.project.runs.append(RunRecord(run_id="run_001", backend_id="trellis2", job_id="j", status=JobState.COMPLETED,
                                     run_dir=ps.rel(run_dir), raw_output=ps.rel(run_dir / "raw.glb")))
    ps.project.selected_run_id = "run_001"
    ps.save()
    return ps.root


if not (project / "project.json").exists():
    project = make_project(project)
ctx = AppContext(load_config())
ctx.persist_config = False
win = AppWindow(ctx)
win.show()
ctx.set_project(ProjectService.open(project))
win.project_view.refresh() if hasattr(win.project_view, "refresh") else None


def pump(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()


out.mkdir(parents=True, exist_ok=True)
tag = f"x{scale.replace('.', '')}"
failures = 0
for w, h in sizes:
    win.resize(w, h)
    pump(600)
    iv = win.image_view
    if not ctx.project.project.prepared_image:
        win.steps.setCurrentRow(STEP_IMAGE)
        pump(500)
        iv.save_btn.click()   # image préparée enregistrée (réglages par défaut)
        pump(500)
    shots = (("projet", STEP_PROJECT, None), ("image", STEP_IMAGE, "prepared"),
             ("image-comparer-modifiee", STEP_IMAGE, "compare"), ("generation", STEP_GENERATION, None),
             ("blender-inspecter", STEP_BLENDER, 0), ("blender-traiter", STEP_BLENDER, 1),
             ("blender-comparer", STEP_BLENDER, 2), ("export", STEP_EXPORT, None), ("journal", STEP_LOGS, None))
    for name, row, mode in shots:
        win.steps.setCurrentRow(row)
        if isinstance(mode, int):
            win.blender_view.tabs.setCurrentIndex(mode)
            mode = None
        if mode:
            iv._set_mode(mode)
            if mode == "compare":
                iv.margin.setValue(0.05)   # modification non enregistrée : le badge doit le signaler
            pump(1200)
        pump(2500 if row == STEP_GENERATION else 800)
        pix = win.grab()
        path = out / f"{name}_{w}x{h}_{tag}.png"
        pix.save(str(path))
        main = {"image": iv.save_btn, "image-comparer-modifiee": iv.save_btn,
                "generation": win.generation_view.gen_btn, "blender-inspecter": win.blender_view.view_raw,
                "blender-traiter": win.blender_view.go, "blender-comparer": win.blender_view.validate,
                "export": win.exports_view.go}.get(name)
        check = ""
        if main is not None:   # action principale visible et entièrement dans la fenêtre, sans défilement
            r = main.rect()
            tl, br = main.mapTo(win, r.topLeft()), main.mapTo(win, r.bottomRight())
            inside = main.isVisible() and win.rect().contains(tl) and win.rect().contains(br)
            check = f" · action « {main.text()} » {'visible' if inside else 'HORS FENÊTRE'}"
            failures += 0 if inside else 1
        print(f"{path.name} logique {win.width()}x{win.height()} → image {pix.width()}x{pix.height()}{check}", flush=True)
        if mode == "compare":
            iv.margin.setValue(ctx.project.project.prep_settings.margin)   # retour à l'état enregistré
            iv._set_mode("prepared")
print("actions principales :", "toutes visibles" if not failures else f"{failures} hors fenêtre", flush=True)
os._exit(1 if failures else 0)
