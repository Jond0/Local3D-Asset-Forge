"""Étape 1 — Accueil : projets récents lisibles (nom, miniature, résumé, état), créer / ouvrir un projet.

Les chemins complets restent accessibles (infobulle et « Détails »). Lecture seule de project.json pour les
résumés : ouvrir la liste ne modifie aucun projet."""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QPushButton, QVBoxLayout, QWidget)

from app.core.errors import ErrorCategory, L3DError
from app.core.logging import LOG
from app.services.project_service import ProjectService
from app.ui.context import AppContext
from app.ui.theme import THEME
from app.ui.widgets.error_dialog import show_error
from app.ui.widgets.status_badge import StatusBadge

THUMB = 56


def project_summary(path: Path, data: dict | None = None) -> dict:
    """Résumé d'un projet récent, lu sans rien modifier : nom, runs, dernier run, état, miniature.

    data : contenu déjà en mémoire (projet ouvert). Le fichier du projet ouvert n'est jamais relu ici : une génération
    le remplace pendant qu'elle avance, et sous Windows une lecture simultanée fait échouer ce remplacement
    (PermissionError « Accès refusé » observé à l'étape POSTPROCESSING, 3 autotests sur 6 le 2026-10-16)."""
    pj = path / "project.json"
    if data is None:
        if not pj.exists():
            return {"ok": False, "name": path.name, "line": "Dossier introuvable ou sans project.json",
                    "state": ("warning", "Introuvable"), "thumb": None}
        try:
            data = json.loads(pj.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"ok": False, "name": path.name, "line": "project.json illisible",
                    "state": ("warning", "Illisible"), "thumb": None}
    runs = [r for r in data.get("runs", []) if not r.get("deleted")]
    done = [r for r in runs if r.get("status") == "COMPLETED"]
    procs = [(r, p) for r in runs for p in r.get("processings", []) if p.get("status") == "COMPLETED"]
    validated = [p for _, p in procs if p.get("validated") and not p.get("rejected")]
    if validated:
        state = ("validated", f"Validée {validated[-1].get('version', '')}".strip())
    elif any(not p.get("rejected") for _, p in procs):
        state = ("review", "Version à examiner")
    elif procs:
        state = ("rejected", "Versions rejetées")
    elif done:
        state = ("result", "Résultat disponible")
    else:
        state = ("none", "Aucun run")
    last = runs[-1] if runs else None
    parts = [f"{len(runs)} run{'s' if len(runs) > 1 else ''}"]
    if last:
        parts.append(f"dernier : {last.get('run_id')} · {last.get('backend_id')} · {str(last.get('created_at', ''))[:10]}")
    thumb = None
    for r in reversed(done):
        rd = path / r["run_dir"] if r.get("run_dir") else None
        if rd and (rd / "thumbnail.png").exists():
            thumb = rd / "thumbnail.png"
            break
    if thumb is None and data.get("source_image") and (path / data["source_image"]).exists():
        thumb = path / data["source_image"]
    return {"ok": True, "name": data.get("project_name") or path.name, "line": " · ".join(parts), "state": state,
            "thumb": thumb}


class RecentRow(QWidget):
    """Ligne d'un projet récent : miniature, nom, résumé, état."""

    def __init__(self, path: Path, info: dict) -> None:
        super().__init__()
        self.path = path
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 4, 8, 4)
        lay.setSpacing(10)
        pic = QLabel()
        pic.setFixedSize(THUMB, THUMB)
        pic.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pic.setStyleSheet(f"background:{THEME['card']}; border:1px solid {THEME['border']}; border-radius:6px;")
        if info.get("thumb"):
            pm = QPixmap(str(info["thumb"]))
            if not pm.isNull():
                pic.setPixmap(pm.scaled(THUMB - 4, THUMB - 4, Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation))
        lay.addWidget(pic)
        text = QVBoxLayout()
        text.setSpacing(1)
        name = QLabel(info["name"])
        name.setStyleSheet("font-weight:600;")
        line = QLabel(info["line"])
        line.setProperty("muted", True)
        line.setWordWrap(True)
        text.addWidget(name)
        text.addWidget(line)
        lay.addLayout(text, 1)
        lay.addWidget(StatusBadge(*info["state"]), 0, Qt.AlignmentFlag.AlignVCenter)
        self.setToolTip(str(path))


class ProjectView(QWidget):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__()
        self.ctx = ctx
        self._shown_project: Path | None = None
        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)
        cols = QHBoxLayout()
        cols.setSpacing(16)

        # --- projets récents (action principale : Ouvrir)
        recent_box = QFrame()
        recent_box.setObjectName("card")
        r = QVBoxLayout(recent_box)
        title = QLabel("Projets récents")
        title.setObjectName("panelTitle")
        r.addWidget(title)
        self.recent = QListWidget()
        self.recent.setObjectName("recentProjects")
        self.recent.setSpacing(2)
        self.recent.itemDoubleClicked.connect(lambda it: self._open(Path(it.data(256))))
        self.recent.currentItemChanged.connect(lambda *_: self._sync_details())
        r.addWidget(self.recent, 1)
        self.details = QLabel("")
        self.details.setProperty("muted", True)
        self.details.setWordWrap(True)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.details.hide()
        r.addWidget(self.details)
        actions = QHBoxLayout()
        self.open_btn = QPushButton("Ouvrir")
        self.open_btn.setProperty("primary", True)
        self.open_btn.clicked.connect(self._open_selected)
        other = QPushButton("Ouvrir un autre dossier…")
        other.clicked.connect(self._open_dialog)
        self.details_btn = QPushButton("Détails")
        self.details_btn.setCheckable(True)
        self.details_btn.toggled.connect(lambda on: (self.details.setVisible(on), self._sync_details()))
        for b in (self.open_btn, other, self.details_btn):
            actions.addWidget(b)
        actions.addStretch(1)
        r.addLayout(actions)
        cols.addWidget(recent_box, 3)

        # --- nouveau projet (formulaire compact)
        new_box = QFrame()
        new_box.setObjectName("card")
        n = QVBoxLayout(new_box)
        t2 = QLabel("Nouveau projet")
        t2.setObjectName("panelTitle")
        n.addWidget(t2)
        f = QFormLayout()
        f.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        self.name = QLineEdit()
        self.name.setPlaceholderText("ex. Robot rouillé #01")
        self.name.setMinimumWidth(260)
        self.folder = QLineEdit(ctx.cfg.projects_root)
        self.folder.setMinimumWidth(260)
        browse = QPushButton("…")
        browse.setFixedWidth(32)
        browse.setToolTip("Choisir le dossier qui contiendra le projet")
        browse.clicked.connect(self._browse_root)
        row = QHBoxLayout()
        row.addWidget(self.folder)
        row.addWidget(browse)
        f.addRow("Nom :", self.name)
        f.addRow("Dossier :", row)
        self.slug = QLabel("")
        self.slug.setProperty("muted", True)
        self.name.textChanged.connect(self._update_slug)
        f.addRow("", self.slug)
        n.addLayout(f)
        create_row = QHBoxLayout()
        create = QPushButton("Créer le projet")
        create.clicked.connect(self._create)
        create_row.addWidget(create)
        create_row.addStretch(1)
        n.addLayout(create_row)
        n.addStretch(1)
        cols.addWidget(new_box, 2)
        outer.addLayout(cols, 1)

        # --- projet ouvert
        self.state = QLabel("Aucun projet ouvert.")
        self.state.setWordWrap(True)
        self.state.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        outer.addWidget(self.state)
        ctx.projectChanged.connect(self.refresh)
        ctx.runsChanged.connect(self.refresh)
        self.refresh()

    # ---- formulaire ---------------------------------------------------------------------------------------------
    def _update_slug(self, text: str) -> None:
        from app.core.paths import slugify
        self.slug.setText(f"Nom technique : {slugify(text, 'projet')}" if text.strip() else "")

    def _browse_root(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Dossier des projets", self.folder.text())
        if d:
            self.folder.setText(d)

    def _create(self) -> None:
        from app.core.config import writable_dir
        if not self.name.text().strip():
            show_error(self, L3DError(ErrorCategory.CONFIGURATION_ERROR, "Le nom du projet est vide.",
                                      suggestion="Saisissez un nom dans le champ « Nom » puis recommencez."))
            return
        parent = Path(self.folder.text().strip())
        # test d'écriture réel : « Accès contrôlé aux dossiers » de Windows peut bloquer Documents
        if not writable_dir(parent):
            self._propose_other_folder(parent, "écriture refusée")
            return
        try:
            ps = ProjectService.create(parent, self.name.text())
        except L3DError as exc:
            if exc.category != ErrorCategory.PERMISSION_DENIED:
                show_error(self, exc)
                return
            self._propose_other_folder(parent, exc.original or exc.message)
            return
        except OSError as exc:
            self._propose_other_folder(parent, str(exc))
            return
        self.ctx.cfg.projects_root = str(parent)
        self.ctx.set_project(ps)
        self.name.clear()

    def _propose_other_folder(self, parent: Path, reason: str) -> None:
        from PySide6.QtWidgets import QMessageBox
        from app.core.config import projects_root_candidates, writable_dir
        LOG.error("project_view", "project_create_failed", data={"folder": str(parent), "error": reason})
        alt = next((c for c in projects_root_candidates() if c != parent and writable_dir(c)), None)
        msg = (f"Impossible d'écrire dans le dossier :\n{parent}\n\n({reason})\n\n"
               "Ce dossier n'existe pas sur cet ordinateur ou n'est pas accessible en écriture "
               "(lecteur absent, dossier d'un autre PC, « Accès contrôlé aux dossiers » de Windows…).")
        if alt and QMessageBox.question(self, "Dossier des projets", msg + f"\n\nUtiliser plutôt :\n{alt} ?") \
                == QMessageBox.StandardButton.Yes:
            self.folder.setText(str(alt))
            self._create()
        elif not alt:
            show_error(self, L3DError(ErrorCategory.PERMISSION_DENIED, "Impossible de créer le projet.",
                                      original=reason, suggestion="Choisissez un autre dossier avec « … »."))

    # ---- ouverture ----------------------------------------------------------------------------------------------
    def _open_dialog(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Dossier du projet (contenant project.json)", self.ctx.cfg.projects_root)
        if d:
            self._open(Path(d))

    def _open_selected(self) -> None:
        it = self.recent.currentItem()
        if it:
            self._open(Path(it.data(256)))

    def _open(self, path: Path) -> None:
        try:
            self.ctx.set_project(ProjectService.open(path))
        except L3DError as exc:
            show_error(self, exc)

    def _sync_details(self) -> None:
        it = self.recent.currentItem()
        self.open_btn.setEnabled(bool(it and it.data(257)))
        if self.details.isVisible():
            self.details.setText(f"Chemin complet : {it.data(256)}" if it else "")

    # ---- affichage ----------------------------------------------------------------------------------------------
    def refresh(self) -> None:
        current = self.recent.currentItem().data(256) if self.recent.currentItem() else None
        if self.ctx.project and self._shown_project != self.ctx.project.root:   # projet qui vient d'être ouvert
            self._shown_project = self.ctx.project.root
            current = self.ctx.cfg.recent_projects[0] if self.ctx.cfg.recent_projects else current
        self.recent.clear()
        open_root = self.ctx.project.root.resolve() if self.ctx.project else None
        for p in self.ctx.cfg.recent_projects:
            path = Path(p)
            same = open_root is not None and path.resolve() == open_root
            info = project_summary(path, self.ctx.project.project.model_dump(mode="json") if same else None)
            row = RecentRow(path, info)
            it = QListWidgetItem()
            it.setData(256, p)
            it.setData(257, info["ok"])
            it.setToolTip(p)
            it.setSizeHint(QSize(row.sizeHint().width(), THUMB + 12))
            self.recent.addItem(it)
            self.recent.setItemWidget(it, row)
            if p == current:
                self.recent.setCurrentItem(it)
        if not self.recent.currentItem() and self.recent.count():
            self.recent.setCurrentRow(0)
        self._sync_details()
        ps = self.ctx.project
        if not ps:
            self.state.setText("Aucun projet ouvert.")
            return
        p = ps.project
        runs = p.visible_runs()
        last = runs[-1] if runs else None
        done = sum(1 for r in runs for x in r.processings if x.status == "COMPLETED")
        self.state.setText(
            f"<b>Projet ouvert : {p.project_name}</b> — {ps.root}<br>"
            f"Image : {p.source_image or 'aucune'} · Runs : {len(runs)} · Traitements Blender terminés : {done} · "
            f"Dernier run : {(last.run_id + ' — ' + last.status) if last else '—'}")
