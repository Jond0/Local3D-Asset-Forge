"""Export — source (RAW brut ou version validée), contenu réellement détecté dans la source, format, fichiers produits.

Le contenu affiché vient des rapports d'analyse déjà écrits (mesh_report.json du run, clean_mesh_report.json de la
version) ; une information absente est affichée « non déterminé ». Le mécanisme d'export (sources autorisées,
conversions, options) est celui de services/export_service.py, inchangé."""
from __future__ import annotations

import json
import os

from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout, QGroupBox, QLabel, QListWidget, QPushButton,
                               QVBoxLayout, QWidget)

from app.services import export_service
from app.ui.context import AppContext
from app.ui.widgets.action_panel import ActionPanel
from app.ui.widgets.collapsible import CollapsibleSection
from app.ui.widgets.error_dialog import show_error
from app.ui.widgets.status_badge import StatusBadge
from app.workers.tasks import Task, start

# usage de chaque format, sans promesse de contenu (le contenu est lu dans la source)
USAGE = {".glb": "Un seul fichier, recommandé pour Blender, Godot, Unreal et le web.",
         ".gltf": ".gltf + .bin (+ textures s'il y en a), éditables à la main.",
         ".fbx": "Unreal, Unity, Cinema 4D, 3ds Max, Maya ; textures embarquées s'il y en a.",
         ".obj": "Universel ; textures copiées à côté s'il y en a ; couleurs de sommets conservées.",
         ".usdz": "Apple / AR Quick Look, Omniverse.",
         ".stl": "Impression 3D : géométrie seule, sans couleur.",
         ".ply": "Géométrie + couleurs de sommets (MeshLab, CloudCompare) ; pas de textures."}
UNKNOWN = "non déterminé"


def detected_content(report: dict | None) -> dict[str, str | bool | None]:
    """Contenu lu dans un rapport d'analyse ; None = non déterminé (jamais deviné)."""
    r = report or {}
    tex = r.get("texture_count")
    return {"triangles": r.get("triangle_count"), "uv": r.get("has_uvs"),
            "vertex_colors": r.get("has_vertex_colors"), "textures": tex,
            "texture_names": [t.get("name") or t.get("file") or "" for t in r.get("textures") or []
                              if isinstance(t, dict)],
            "materials": r.get("material_count")}


def yes_no(v) -> str:
    return UNKNOWN if v is None else ("oui" if v else "non")


class ExportsView(QWidget):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__()
        self.ctx = ctx
        self.task: Task | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(6)

        box = QGroupBox("Source")
        f = QFormLayout(box)
        f.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.run_label = QLabel("")
        self.run_label.setWordWrap(True)
        self.source = QComboBox()
        self.source.activated.connect(lambda _: self._show_source())
        self.source.currentIndexChanged.connect(lambda _: self._describe())
        self.source_badge = StatusBadge("none", "aucune source")
        f.addRow("Run :", self.run_label)
        f.addRow("Source :", self.source)
        f.addRow("", self.source_badge)
        lay.addWidget(box)

        cbox = QGroupBox("Contenu détecté dans la source")
        cf = QVBoxLayout(cbox)
        self.content = QLabel("")
        self.content.setWordWrap(True)
        cf.addWidget(self.content)
        lay.addWidget(cbox)

        fbox = QGroupBox("Format")
        ff = QVBoxLayout(fbox)
        self.format = QComboBox()
        for fmt in export_service.FORMATS:
            self.format.addItem(f"{fmt.ext}   {fmt.label}", fmt.ext)
        self.format.currentIndexChanged.connect(self._describe)
        self.geo_only = QCheckBox("Modèle seul : géométrie sans matériaux, textures ni couleurs")
        self.geo_only.setToolTip("Les caméras et lumières de la scène d'aperçu ne sont jamais exportées.")
        self.geo_only.toggled.connect(self._describe)
        self.note = QLabel("")
        self.note.setWordWrap(True)
        self.note.setProperty("muted", True)
        ff.addWidget(self.format)
        ff.addWidget(self.geo_only)
        ff.addWidget(self.note)
        lay.addWidget(fbox)

        self.result = QLabel("")
        self.result.setWordWrap(True)
        lay.addWidget(self.result)

        self.sec_files = CollapsibleSection("Fichiers exportés", key="export_files", expanded=False)
        self.history = QListWidget()
        self.history.setMinimumHeight(120)
        self.history.setToolTip("Double-clic : ouvrir le fichier")
        self.history.itemDoubleClicked.connect(lambda it: os.startfile(it.data(256)))  # type: ignore[attr-defined]
        self.sec_files.add(self.history)
        lay.addWidget(self.sec_files)
        lay.addStretch(1)

        panel = ActionPanel(content)
        self.go = panel.add_action(QPushButton("Exporter"), primary=True)
        self.go.clicked.connect(self._export)
        self.folder = panel.add_action(QPushButton("Ouvrir le dossier exports"))
        self.folder.clicked.connect(self._open)
        panel.add_stretch()
        outer.addWidget(panel)

        ctx.runSelected.connect(lambda _: self.refresh())
        ctx.runsChanged.connect(self.refresh)
        ctx.projectChanged.connect(self.refresh)
        self._describe()
        self.refresh()

    # ---- source et contenu ---------------------------------------------------------------
    def _source_report(self) -> dict | None:
        """Rapport d'analyse de la source choisie (lecture seule) ; None si absent."""
        run, key, ps = self.ctx.selected_run(), self.source.currentData(), self.ctx.project
        if not run or not key or not ps:
            return None
        if key == "raw":
            return self.ctx.mesh_report(run)
        path = ps.root / "processed" / run.run_id / key.split(":", 1)[1] / "clean_mesh_report.json"
        try:
            return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        except (ValueError, OSError):
            return None

    def _show_source(self) -> None:
        """Choix de l'utilisateur : le viewer affiche la source qui sera exportée."""
        run, key = self.ctx.selected_run(), self.source.currentData()
        rel = next((r for k, _, r in export_service.sources(run) if k == key), None) if run else None
        path = self.ctx.abs(rel)
        if path and path.exists():
            self.ctx.viewRequested.emit(str(path), f"Export : {self.source.currentText()}")

    def _describe(self) -> None:
        if not hasattr(self, "note"):
            return
        key = self.source.currentData() if hasattr(self, "source") else None
        if key is None:
            self.source_badge.set_state("none", "aucune source")
        elif key == "raw":
            self.source_badge.set_state("warning", "RAW brut, non nettoyé")
        else:
            self.source_badge.set_state("validated", f"version {key.split(':', 1)[1]} validée")
        c = detected_content(self._source_report()) if key else None
        if c is None:
            self.content.setText("Choisissez un run avec un résultat.")
        else:
            tri = UNKNOWN if c["triangles"] is None else f"{c['triangles']:,} triangles".replace(",", " ")
            tex = UNKNOWN if c["textures"] is None else (
                "aucune" if not c["textures"] else
                f"{c['textures']}" + (f" ({', '.join(n for n in c['texture_names'] if n)})"
                                       if any(c["texture_names"]) else ""))
            mats = UNKNOWN if c["materials"] is None else str(c["materials"])
            self.content.setText(
                f"<table cellspacing='3'><tr><td>Géométrie</td><td><b>{tri}</b></td></tr>"
                f"<tr><td>UV</td><td>{yes_no(c['uv'])}</td></tr>"
                f"<tr><td>Couleurs de sommets</td><td>{yes_no(c['vertex_colors'])}</td></tr>"
                f"<tr><td>Textures</td><td>{tex}</td></tr>"
                f"<tr><td>Matériaux</td><td>{mats}</td></tr></table>")
        fmt = next(x for x in export_service.FORMATS if x.ext == self.format.currentData())
        geo = self.geo_only.isChecked()
        via = "copie directe" if fmt.ext == ".glb" and not geo else "conversion par Blender en arrière-plan"
        lost = []
        if c is not None and not geo:
            if fmt.ext == ".stl" and (c["vertex_colors"] or c["textures"]):
                lost.append("couleurs et textures non exportées (STL)")
            if fmt.ext == ".ply" and c["textures"]:
                lost.append("textures non exportées (PLY)")
        if c is not None and c["textures"] == 0 and not geo:
            what = "Aucune texture dans la source : le fichier n'en contiendra pas"
        elif c is not None and c["textures"] is None:
            what = f"Textures de la source : {UNKNOWN}"
        else:
            what = ""
        parts = [USAGE.get(fmt.ext, fmt.note)[:-1] + f" ({via}{' · géométrie seule' if geo else ''})."]
        if what:
            parts.append(what + ".")
        if lost:
            parts.append("⚠ " + " ; ".join(lost) + ".")
        parts.append("Caméras et lumières : jamais exportées.")
        self.note.setText(" ".join(parts))

    def refresh(self) -> None:
        run = self.ctx.selected_run()
        current = self.source.currentData()
        self.source.blockSignals(True)
        self.source.clear()
        if run:
            for key, label, _ in export_service.sources(run):
                self.source.addItem(label, key)
            if current and self.source.findData(current) >= 0:
                self.source.setCurrentIndex(self.source.findData(current))
        self.source.blockSignals(False)
        self.run_label.setText((run.run_id + (f" — {run.run_name}" if run.run_name else "")) if run else "aucun run sélectionné (étape Génération)")
        rejected = [p.version for p in run.processings if p.rejected] if run else []
        pending = [p.version for p in run.processings
                   if p.status == "COMPLETED" and not p.validated and not p.rejected] if run else []
        hint = []
        if pending:
            hint.append(f"non validée(s), donc non exportable(s) : {', '.join(pending)}")
        if rejected:
            hint.append(f"rejetée(s) : {', '.join(rejected)}")
        self.source.setToolTip("Seuls le RAW et les versions Blender validées sont exportables."
                               + (" Versions " + " ; ".join(hint) + "." if hint else ""))
        self.go.setEnabled(bool(run and self.source.count()) and self.task is None)
        self.folder.setEnabled(self.ctx.project is not None)
        self.history.clear()
        ps = self.ctx.project
        if ps:
            files = sorted((p for p in (ps.root / "exports").rglob("*") if p.is_file()
                            and p.suffix.lower() in {f.ext for f in export_service.FORMATS}),
                           key=lambda p: p.stat().st_mtime, reverse=True)
            for p in files[:200]:
                self.history.addItem(ps.rel(p))
                self.history.item(self.history.count() - 1).setData(256, str(p))
        n = self.history.count()
        self.sec_files.set_summary(f"{n} fichier(s)" + (f" · dernier : {self.history.item(0).text()}" if n else ""))
        self._describe()

    # ---- export ------------------------------------------------------------------------
    def _export(self) -> None:
        ps, run = self.ctx.project, self.ctx.selected_run()
        if not ps or not run:
            return
        key, ext, geo = self.source.currentData(), self.format.currentData(), self.geo_only.isChecked()
        exe = self.ctx.blender.executable if self.ctx.blender else None
        self.go.setEnabled(False)
        self.go.setText("Export en cours…")
        self.result.setText("")
        self.task = Task(lambda t: export_service.export(ps, run, key, ext, exe, t.cancel, geometry_only=geo), "export")
        self.task.signals.result.connect(self._exported)
        self.task.signals.error.connect(lambda e: show_error(self, e, "Export"))
        self.task.signals.finished.connect(self._done)
        start(self.task)

    def _exported(self, path) -> None:
        ps = self.ctx.project
        self.result.setText(f"<span style='color:#5BD16B'>✓ Exporté</span> : {ps.rel(path) if ps else path}")
        self.sec_files.set_expanded(True)

    def _done(self) -> None:
        self.task = None
        self.go.setText("Exporter")
        self.refresh()

    def _open(self) -> None:
        if self.ctx.project:
            os.startfile(self.ctx.project.root / "exports")  # type: ignore[attr-defined]
