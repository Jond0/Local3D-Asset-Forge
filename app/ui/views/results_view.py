"""Étagère des runs (bas de l'espace 3D) : vignettes, sélection, comparaison A/B, actions sur un résultat."""
from __future__ import annotations

import json
import os
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QHBoxLayout, QLabel, QListView, QListWidget,
                               QListWidgetItem, QMenu, QMessageBox, QPushButton, QVBoxLayout, QWidget)

from app.core.formatting import fmt_duration
from app.ui.context import AppContext
from app.ui.theme import THEME

STATUS_FR = {"COMPLETED": "Terminé", "FAILED": "Échec", "CANCELLED": "Annulé", "RUNNING": "En cours",
             "QUEUED": "En file"}
THUMB = 112
THUMBNAIL_NAME = "thumbnail.png"


def run_thumbnail_path(ctx: AppContext, run) -> Path | None:
    run_dir = ctx.abs(run.run_dir) if run and run.run_dir else None
    return run_dir / THUMBNAIL_NAME if run_dir else None


def run_metadata(ctx: AppContext, run) -> dict:
    gen = ctx.abs(run.run_dir) / "generation.json" if run.run_dir else None
    if gen and gen.exists():
        try:
            return json.loads(gen.read_text(encoding="utf-8")).get("metadata", {}) or {}
        except (ValueError, OSError):
            return {}
    return {}


def run_construction_status(ctx: AppContext, run) -> str:
    """Pièces CAO : « complet » | « partiel » | « » (autres générateurs, runs antérieurs au relevé des échecs)."""
    return (run_metadata(ctx, run).get("construction") or {}).get("statut", "")


def run_image_read(ctx: AppContext, run) -> str:
    """Pièces CAO : image réellement lue ; un run ancien est décrit par ce qu'il a enregistré, sans supposer."""
    meta = run_metadata(ctx, run)
    read = meta.get("image_lue")
    if read:
        mask = (read.get("masque") or meta.get("masque") or {}).get("methode", "")
        mask = {"alpha": "alpha", "ecart_fond": "écart à la couleur des bords"}.get(mask, mask or "non enregistré")
        dims = " × ".join(str(x) for x in read.get("dimensions_px", []))
        return (f"Image lue : {read.get('fichier_projet', read.get('fichier'))} · {read.get('selection')} · "
                f"{dims} px · masque : {mask}")
    if meta.get("image"):
        return (f"Image lue : {meta['image']} (run antérieur au réglage « Image lue » : sélection et masque non "
                "enregistrés)")
    return ""


def run_design_path(ctx: AppContext, run) -> Path | None:
    """cad_design.json d'un run pièces CAO (runs postérieurs à B1), sinon None."""
    if not run or run.backend_id != "cad_parts" or not run.run_dir:
        return None
    path = ctx.abs(run.run_dir) / "cad" / "cad_design.json"
    return path if path.exists() else None


def run_sharpness(ctx: AppContext, run) -> str:
    gen = ctx.abs(run.run_dir) / "generation.json" if run.run_dir else None
    if gen and gen.exists():
        try:
            return json.loads(gen.read_text(encoding="utf-8")).get("metadata", {}).get("extraction", {}).get("sharpness", "")
        except (ValueError, OSError):
            return ""
    return ""


class ResultsView(QWidget):
    goToGeneration = Signal()
    goToBlender = Signal()
    goToExport = Signal()
    compareRequested = Signal(str, str)     # (run A, run B) ; ("", "") = fin de comparaison
    optimizeRequested = Signal(str)          # « Essayer des variantes… » (variantes notées, mieux classée sélectionnée)
    replayRequested = Signal(str)            # pièces CAO : reconstruire depuis la description enregistrée du run

    def __init__(self, ctx: AppContext) -> None:
        super().__init__()
        self.ctx = ctx
        self._compare_a: str | None = None
        self.setObjectName("shelf")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 6, 10, 8)
        lay.setSpacing(10)

        left = QVBoxLayout()
        left.setSpacing(2)
        self.title = QLabel("Runs du projet")
        self.title.setObjectName("panelTitle")
        left.addWidget(self.title)
        self.shelf = QListWidget()
        self.shelf.setObjectName("runShelf")
        self.shelf.setViewMode(QListView.ViewMode.IconMode)
        self.shelf.setFlow(QListView.Flow.LeftToRight)
        self.shelf.setWrapping(False)
        self.shelf.setMovement(QListView.Movement.Static)
        self.shelf.setResizeMode(QListView.ResizeMode.Adjust)
        self.shelf.setIconSize(QSize(THUMB, THUMB))
        self.shelf.setGridSize(QSize(THUMB + 58, THUMB + 70))
        self.shelf.setWordWrap(True)
        self.shelf.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.shelf.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.shelf.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.shelf.setFixedHeight(THUMB + 82)
        self.shelf.itemSelectionChanged.connect(self._selected)
        left.addWidget(self.shelf)
        lay.addLayout(left, 1)

        right = QVBoxLayout()
        right.setSpacing(6)
        # actions visibles : préparer dans Blender, comparer, variantes ; les autres dans « ⋯ » (rien n'est retiré)
        self.btns: dict[str, QPushButton] = {}
        for key, label in (("blender", "Préparer dans Blender"), ("compare", "Comparer A/B"),
                           ("optimize", "Essayer des variantes…"), ("more", "Autres actions ⋯")):
            b = QPushButton(label)
            self.btns[key] = b
            right.addWidget(b)
        self.btns["blender"].setToolTip("Ouvre l'étape Blender sur ce run. Aucun traitement n'est lancé : vous "
                                        "choisissez le profil puis « Lancer le traitement ».")
        self.btns["compare"].setCheckable(True)
        self.btns["compare"].setToolTip("Garde le run affiché comme A, puis cliquez un autre run : il s'affiche à "
                                        "droite (B), même caméra et même mode d'affichage.")
        self.menu = QMenu(self)
        self.acts: dict[str, QAction] = {}
        for key, label in (("accept", "Accepter ★ (favori du projet)"), ("variation", "Nouvelle variation"),
                           ("export", "Exporter…"), ("folder", "Ouvrir le dossier du run"),
                           ("replay", "Reconstruire depuis la description CAO"),
                           (None, None), ("delete", "Supprimer ce run…")):
            if key is None:
                self.menu.addSeparator()
                continue
            self.acts[key] = self.menu.addAction(label)
        self.btns["more"].setMenu(self.menu)
        self.error = QLabel("")
        self.error.setObjectName("errorText")
        self.error.setWordWrap(True)
        self.error.setMaximumWidth(380)
        right.addWidget(self.error)
        right.addStretch(1)
        lay.addLayout(right)

        self.btns["optimize"].setToolTip("Essaie d'autres extractions sans relancer l'IA, puis d'autres seeds, dans "
                                         "le temps choisi ; classe les essais par silhouette et propreté du maillage "
                                         "(comparaison valable entre essais d'un même générateur) et sélectionne "
                                         "le mieux classé.")
        self.acts["accept"].triggered.connect(self._accept)
        self.btns["optimize"].clicked.connect(lambda: self._run() and self.optimizeRequested.emit(self._run().run_id))
        self.acts["variation"].triggered.connect(self.goToGeneration.emit)
        self.btns["blender"].clicked.connect(self.goToBlender.emit)
        self.acts["export"].triggered.connect(self.goToExport.emit)
        self.acts["folder"].triggered.connect(self._folder)
        self.acts["replay"].setToolTip("Nouveau run construit à partir du cad_design.json de ce run, sans relire ni "
                                       "réanalyser l'image ; le run d'origine n'est pas modifié.")
        self.acts["replay"].triggered.connect(lambda: self._run() and self.replayRequested.emit(self._run().run_id))
        self.acts["delete"].triggered.connect(self._delete)
        self.btns["compare"].toggled.connect(self._compare_toggled)
        ctx.runsChanged.connect(self.refresh)
        ctx.busyChanged.connect(lambda _: self._update_buttons())
        ctx.projectChanged.connect(self._project_changed)
        self.refresh()

    # ---- contenu ------------------------------------------------------------------------
    def refresh(self) -> None:
        ps = self.ctx.project
        self.shelf.blockSignals(True)
        self.shelf.clear()
        sel_item = None
        runs = list(reversed(ps.project.visible_runs())) if ps else []
        self.title.setText(f"Runs du projet ({len(runs)})" if ps else "Runs du projet")
        for run in runs:
            item = QListWidgetItem(self._icon(run), self._caption(run))
            item.setData(Qt.ItemDataRole.UserRole, run.run_id)
            item.setToolTip(self._tooltip(run))
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
            self.shelf.addItem(item)
            if run.run_id == ps.project.selected_run_id:
                sel_item = item
        if sel_item is not None:
            sel_item.setSelected(True)
            self.shelf.setCurrentItem(sel_item)
            self.shelf.scrollToItem(sel_item)
        self.shelf.blockSignals(False)
        self._update_buttons()

    def update_thumbnail(self, run_id: str) -> None:
        run = self.ctx.project.project.run(run_id) if self.ctx.project else None
        for i in range(self.shelf.count()):
            it = self.shelf.item(i)
            if run and it.data(Qt.ItemDataRole.UserRole) == run_id:
                it.setIcon(self._icon(run))

    def _icon(self, run) -> QIcon:
        thumb = run_thumbnail_path(self.ctx, run)
        candidates = [thumb]
        done = [p for p in run.processings if p.status == "COMPLETED" and p.preview]
        if done:
            candidates.append(self.ctx.abs(done[-1].preview))
        candidates.append(self.ctx.abs(run.input_image) if run.input_image else None)
        src = next((p for p in candidates if p and p.exists()), None)
        canvas = QPixmap(THUMB, THUMB)
        canvas.fill(QColor(THEME["input"]))
        painter = QPainter(canvas)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if src:
            pm = QPixmap(str(src)).scaled(THUMB, THUMB, Qt.AspectRatioMode.KeepAspectRatio,
                                          Qt.TransformationMode.SmoothTransformation)
            painter.drawPixmap((THUMB - pm.width()) // 2, (THUMB - pm.height()) // 2, pm)
        badge = {"COMPLETED": THEME["ok"], "FAILED": THEME["error"], "CANCELLED": THEME["faint"]}.get(
            run.status, THEME["warn"])
        painter.setBrush(QColor(badge))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(THUMB - 16, 6, 10, 10)
        if run.accepted:
            painter.setPen(QColor(THEME["accent"]))
            painter.drawText(6, 18, "★")
        painter.end()
        icon = QIcon(canvas)
        icon.addPixmap(canvas, QIcon.Mode.Selected)   # pas de teinte du style sur la vignette sélectionnée
        return icon

    def _caption(self, run) -> str:
        backend = self.ctx.registry.get(run.backend_id).display_name.split(" — ")[0] \
            if run.backend_id in [b.id for b in self.ctx.registry.all()] else run.backend_id
        sharp = run_sharpness(self.ctx, run)
        second = backend + (f" · {sharp}" if sharp else "")
        if run.status != "COMPLETED":
            third = STATUS_FR.get(run.status, run.status)
        else:
            rep = self.ctx.mesh_report(run)
            third = f"{rep['triangle_count'] / 1000:.0f} k tri" if rep else fmt_duration(run.duration_s)
            if run.backend_id == "cad_parts" and run_construction_status(self.ctx, run) == "partiel":
                third += " · ⚠ partiel"
        return f"{run.run_id}\n{second}\n{third}"

    def _tooltip(self, run) -> str:
        rep = self.ctx.mesh_report(run)
        done = [p for p in run.processings if p.status == "COMPLETED"]
        lines = [f"<b>{run.run_id}</b> — {run.run_name}", f"État : {STATUS_FR.get(run.status, run.status)}",
                 f"Durée : {fmt_duration(run.duration_s)}"]
        if rep:
            lines.append(f"Triangles : {rep['triangle_count']:,}".replace(",", " "))
            if rep.get("fidelity"):
                lines.append(f"IoU de silhouette / image : {rep['fidelity']['iou']:.3f} "
                             "(optimisée sur 24 orientations, 160 px ; pas une fidélité 3D)")
            lines.append(f"Score indicatif : {rep['quality']['quality_score']}")
        if run.backend_id == "cad_parts":
            read = run_image_read(self.ctx, run)
            if read:
                lines.append(read)
            design = run_metadata(self.ctx, run).get("cad_design")
            if design:
                lines.append(f"Description CAO : révision {design.get('revision')} ({design.get('schema')})")
            fails = (run_metadata(self.ctx, run).get("construction") or {}).get("echecs") or []
            if fails:
                lines.append(f"⚠ Résultat partiel : {len(fails)} opération(s) CAO en échec — "
                             + "; ".join(f"{f['piece']} {f['operation']} : {f['message'][:80]} "
                                         f"({f['geometrie_conservee']})" for f in fails[:5]))
        lines.append(f"Blender : {done[-1].version if done else 'non traité'}")
        if run.accepted:
            lines.append("★ accepté")
        return "<br>".join(lines)

    # ---- sélection / comparaison ----------------------------------------------------------
    def _run(self):
        return self.ctx.selected_run()

    def _selected(self) -> None:
        items = self.shelf.selectedItems()
        if not items:
            return
        run_id = items[0].data(Qt.ItemDataRole.UserRole)
        if self.btns["compare"].isChecked() and self._compare_a and run_id != self._compare_a:
            self.compareRequested.emit(self._compare_a, run_id)
            self._update_buttons()
            return
        self.ctx.select_run(run_id)
        self._update_buttons()

    def _compare_toggled(self, on: bool) -> None:
        run = self._run()
        self._compare_a = run.run_id if on and run else None
        self.btns["compare"].setText("Comparer A/B : choisissez B…" if on else "Comparer A/B")
        if not on:
            self.compareRequested.emit("", "")
            self.refresh()

    def _project_changed(self) -> None:
        self.btns["compare"].setChecked(False)
        self.refresh()

    def _update_buttons(self) -> None:
        run = self._run()
        ok = bool(run and run.raw_output and run.status == "COMPLETED")
        self.btns["blender"].setEnabled(ok)
        for k in ("accept", "export"):
            self.acts[k].setEnabled(ok)
        be = self.ctx.registry.get(run.backend_id) if run and run.backend_id in [b.id for b in self.ctx.registry.all()]             else None
        self.btns["optimize"].setEnabled(ok and not self.ctx.busy and be is not None and
                                         (be.capabilities.supports_seed or "sharpness" in run.params))
        self.btns["compare"].setEnabled(ok or self.btns["compare"].isChecked())
        for k in ("folder", "delete"):
            self.acts[k].setEnabled(run is not None)
        self.acts["replay"].setEnabled(bool(run and run_design_path(self.ctx, run) and not self.ctx.busy))
        self.acts["variation"].setEnabled(self.ctx.project is not None)
        self.error.setText(f"Erreur de ce run : {run.error.get('message')} — {run.error.get('cause', '')}"
                           if run and run.error else "")

    # ---- actions --------------------------------------------------------------------------
    def _accept(self) -> None:
        run = self._run()
        if run and self.ctx.project:
            for r in self.ctx.project.project.runs:
                r.accepted = r.run_id == run.run_id
            self.ctx.project.save()
            self.refresh()

    def _folder(self) -> None:
        run = self._run()
        path = self.ctx.abs(run.run_dir) if run else None
        if path and path.exists():
            os.startfile(path)  # type: ignore[attr-defined]

    def _delete(self) -> None:
        run = self._run()
        if not run:
            return
        if QMessageBox.question(self, "Supprimer ce run",
                                f"Déplacer {run.run_id} dans generated/_trash ?\n"
                                "Les fichiers restent récupérables ; le run disparaît de la liste.") \
                != QMessageBox.StandardButton.Yes:
            return
        self.ctx.project.soft_delete_run(run)
        self.ctx.runsChanged.emit()
        sel = self.ctx.project.project.selected_run_id
        self.ctx.runSelected.emit(sel or "")
