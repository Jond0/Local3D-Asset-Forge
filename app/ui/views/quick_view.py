"""Écran « Rapide » : une photo, un usage, un bouton. Tout le parcours (image → génération → Blender → pièces →
export) est enchaîné par services/quick_service.py ; le projet produit reste ouvrable étape par étape (parcours
détaillé, réglages avancés). L'analyse IA de la photo propose l'usage ; rien n'est lancé sans clic."""
from __future__ import annotations

import os
import time
from html import escape
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QButtonGroup, QFileDialog, QFrame, QHBoxLayout, QLabel, QMessageBox, QProgressBar,
                               QPushButton, QRadioButton, QVBoxLayout, QWidget)

from app.core.errors import ErrorCategory, L3DError
from app.core.formatting import fmt_duration
from app.core.logging import LOG
from app.integrations.blender.runner import open_blend
from app.integrations.comfyui.client import ComfyState
from app.services import analysis_service, quick_service
from app.services.project_service import ProjectService
from app.ui.context import AppContext
from app.ui.theme import THEME
from app.ui.widgets.action_panel import ActionPanel
from app.ui.widgets.error_dialog import show_error
from app.workers.tasks import Task, start

ICONES = {"attente": "○", "encours": "▶", "fait": "✔", "echec": "✖", "saute": "–"}


class UsageCard(QPushButton):
    """Carte d'usage cliquable (bouton à cocher) : titre, description, durée, mention « recommandé »."""

    def __init__(self, uid: str, usage: dict) -> None:
        super().__init__()
        self.uid = uid
        self.usage = usage
        self.setCheckable(True)
        self.setObjectName("usageCard")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(64)
        t = THEME
        self.setStyleSheet(
            f"QPushButton#usageCard {{ background:{t['card']}; border:1px solid {t['border']}; border-radius:6px; }}"
            f"QPushButton#usageCard:hover {{ border-color:{t['border_hi']}; }}"
            f"QPushButton#usageCard:checked {{ background:#1B2B31; border:2px solid {t['accent']}; }}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 6, 10, 6)
        lay.setSpacing(2)
        self.title = QLabel()
        self.title.setTextFormat(Qt.TextFormat.RichText)
        self.desc = QLabel(f"{usage.get('description', '')}")
        self.desc.setWordWrap(True)
        self.desc.setProperty("muted", True)
        for w in (self.title, self.desc):
            w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            lay.addWidget(w)
        self.set_recommended(False)

    def set_recommended(self, on: bool) -> None:
        star = f" <span style='color:{THEME['accent_hi']}'>★ recommandé</span>" if on else ""
        self.title.setText(f"<b>{escape(self.usage['label'])}</b> <span style='color:#9AA1AD'>· "
                           f"{escape(self.usage.get('duree', ''))}</span>{star}")

    def sizeHint(self):  # noqa: N802 — hauteur suivant le texte replié
        h = self.layout().sizeHint()
        return h.expandedTo(self.minimumSize())


class QuickView(QWidget):
    goToDetails = Signal()

    def __init__(self, ctx: AppContext) -> None:
        super().__init__()
        self.ctx = ctx
        self.photo: Path | None = None
        self.task: Task | None = None
        self.analysis_task: Task | None = None
        self.analysis: dict | None = None
        self._tracker = None
        self._result = None
        self._t0 = 0.0
        self.usages = quick_service.load_usages()

        body = QWidget()
        lay = QVBoxLayout(body)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(8)
        intro = QLabel("<h3 style='margin:0'>Créer un modèle 3D en un clic</h3>Choisissez une photo et ce que vous "
                       "voulez en faire : l'application enchaîne toutes les étapes avec des réglages éprouvés. "
                       "Tout reste modifiable ensuite dans le parcours détaillé (onglets 1 à 5). "
                       "Pendant la création, évitez les jeux et autres logiciels gourmands en carte graphique : "
                       "la génération peut devenir plusieurs fois plus lente.")
        intro.setWordWrap(True)
        lay.addWidget(intro)

        # 1. photo
        lay.addWidget(self._titre("1. La photo"))
        prow = QHBoxLayout()
        self.thumb = QLabel("Aucune photo")
        self.thumb.setFixedSize(150, 150)
        self.thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.thumb.setFrameShape(QFrame.Shape.StyledPanel)
        prow.addWidget(self.thumb)
        pcol = QVBoxLayout()
        self.pick = QPushButton("Choisir une photo…")
        self.pick.clicked.connect(self._pick)
        self.photo_label = QLabel("Une photo nette, un seul objet entier, fond simple de préférence.")
        self.photo_label.setWordWrap(True)
        self.photo_label.setProperty("muted", True)
        self.target_new = QRadioButton("Nouveau projet (nommé d'après la photo)")
        self.target_open = QRadioButton("Dans le projet ouvert")
        self.target_new.setChecked(True)
        self.target_group = QButtonGroup(self)
        for b in (self.target_new, self.target_open):
            self.target_group.addButton(b)
        for w in (self.pick, self.photo_label, self.target_new, self.target_open):
            pcol.addWidget(w)
        pcol.addStretch(1)
        prow.addLayout(pcol, 1)
        lay.addLayout(prow)
        self.analysis_label = QLabel("")
        self.analysis_label.setWordWrap(True)
        self.analysis_label.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.analysis_label)

        # 2. usage
        lay.addWidget(self._titre("2. Ce que vous voulez en faire"))
        self.cards: dict[str, UsageCard] = {}
        self.card_group = QButtonGroup(self)
        self.card_group.setExclusive(True)
        for uid, u in self.usages.items():
            c = UsageCard(uid, u)
            self.cards[uid] = c
            self.card_group.addButton(c)
            lay.addWidget(c)
            c.toggled.connect(lambda on: on and self.task is None and self._show_steps({}))

        # 3. avancement
        lay.addWidget(self._titre("3. Avancement"))
        self.steps_label = QLabel("")
        self.steps_label.setTextFormat(Qt.TextFormat.RichText)
        self.steps_label.setWordWrap(True)
        lay.addWidget(self.steps_label)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setVisible(False)
        lay.addWidget(self.progress)
        self.state = QLabel("")
        self.state.setWordWrap(True)
        self.state.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(self.state)
        rrow = QHBoxLayout()
        self.open_blend = QPushButton("Ouvrir dans Blender")
        self.open_blend.clicked.connect(self._open_blend)
        self.open_dir = QPushButton("Ouvrir le dossier des fichiers")
        self.open_dir.clicked.connect(self._open_dir)
        self.details = QPushButton("Voir le détail / retoucher")
        self.details.setToolTip("Parcours détaillé : étape Blender sur la version créée (comparer, refaire avec "
                                "d'autres réglages, séparer en pièces autrement…).")
        self.details.clicked.connect(self.goToDetails.emit)
        for b in (self.open_blend, self.open_dir, self.details):
            rrow.addWidget(b)
            b.setVisible(False)
        lay.addLayout(rrow)
        lay.addStretch(1)

        self.panel = ActionPanel(body)
        self.go = self.panel.add_action(QPushButton("Créer mon modèle 3D"), primary=True)
        self.go.clicked.connect(self._run)
        self.cancel_btn = self.panel.add_action(QPushButton("Annuler"))
        self.cancel_btn.clicked.connect(self._cancel)
        self.cancel_btn.setVisible(False)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self.panel)

        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self._tick)
        self._states: dict[str, str] = {}
        next(iter(self.cards.values())).setChecked(True)
        ctx.projectChanged.connect(self._sync)
        ctx.comfyStatusChanged.connect(lambda _s: self._maybe_analyze())
        ctx.busyChanged.connect(lambda _b: self._sync())
        self._show_steps({})
        self._sync()

    @staticmethod
    def _titre(text: str) -> QLabel:
        t = QLabel(f"<b>{text}</b>")
        t.setStyleSheet(f"color:{THEME['accent_hi']}; margin-top:6px")
        return t

    # ---- état ------------------------------------------------------------------------------------------------
    def usage_id(self) -> str:
        c = self.card_group.checkedButton()
        return c.uid if c else next(iter(self.usages))

    def _sync(self) -> None:
        running = self.task is not None
        ps = self.ctx.project
        self.target_open.setEnabled(ps is not None and not running)
        self.target_open.setText(f"Dans le projet ouvert ({ps.project.project_name})" if ps else
                                 "Dans le projet ouvert (aucun)")
        if not ps and self.target_open.isChecked():
            self.target_new.setChecked(True)
        self.pick.setEnabled(not running)
        for c in self.cards.values():
            c.setEnabled(not running)
        self.go.setEnabled(self.photo is not None and not running and not (self.ctx.busy and not running))
        self.go.setToolTip("" if self.photo else "Choisissez d'abord une photo.")
        self.cancel_btn.setVisible(running)

    def _show_steps(self, states: dict[str, str]) -> None:
        r = quick_service.resolve(self.usage_id(), self.usages)
        lines = []
        for key in quick_service.etapes(r):
            st = states.get(key, "attente")
            color = {"fait": "#5BD16B", "encours": THEME["accent_hi"], "echec": "#F28B82"}.get(st, "#9AA1AD")
            lines.append(f"<span style='color:{color}'>{ICONES[st]}</span> {quick_service.ETAPES[key]}")
        self.steps_label.setText("<br>".join(lines))
        self._states = states

    # ---- photo et recommandation ----------------------------------------------------------------------------
    def _pick(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Photo de l'objet", str(Path.home()),
                                              "Images (*.png *.jpg *.jpeg *.webp)")
        if path:
            self.set_photo(Path(path))

    def set_photo(self, path: Path) -> None:
        self.photo = path
        pm = QPixmap(str(path))
        if not pm.isNull():
            self.thumb.setPixmap(pm.scaled(146, 146, Qt.AspectRatioMode.KeepAspectRatio,
                                           Qt.TransformationMode.SmoothTransformation))
        self.photo_label.setText(path.name)
        self.analysis = None
        for c in self.cards.values():
            c.set_recommended(False)
        self.analysis_label.setText("")
        self._maybe_analyze()
        self._sync()

    def _maybe_analyze(self) -> None:
        st = self.ctx.comfy_status
        if not self.photo or self.analysis is not None or self.analysis_task is not None or self.task is not None:
            return
        if not st or st.state not in (ComfyState.AVAILABLE, ComfyState.BUSY):
            self.analysis_label.setText("<span style='color:#9AA1AD'>L'IA proposera un usage dès que ComfyUI sera "
                                        "prêt (vous pouvez choisir vous-même).</span>")
            return
        photo, url = self.photo, self.ctx.cfg.comfyui_url
        self.analysis_label.setText("L'IA regarde la photo (≈ 30 s au premier lancement)…")
        t = Task(lambda task: analysis_service.analyze(photo, url, "rapide", task.cancel), "analyse de la photo")
        t.signals.result.connect(lambda a, p=photo: self._analysis_done(p, a))
        t.signals.error.connect(lambda e: self.analysis_label.setText(
            f"<span style='color:#9AA1AD'>Analyse indisponible ({escape(e.message)}) : choisissez l'usage "
            "vous-même.</span>"))
        t.signals.finished.connect(lambda: setattr(self, "analysis_task", None))
        self.analysis_task = t
        start(t)

    def _analysis_done(self, photo: Path, a: dict) -> None:
        if photo != self.photo:
            return
        self.analysis = a
        uid, why = quick_service.recommend(a, self.usages)
        for k, c in self.cards.items():
            c.set_recommended(k == uid)
        if uid and self.task is None:
            self.cards[uid].setChecked(True)
        desc = escape(a.get("description", ""))
        self.analysis_label.setText(
            f"L'IA voit : <b>{escape(a.get('object', '?'))}</b> — {desc}"
            + (f"<br><span style='color:{THEME['accent_hi']}'>Usage proposé : {escape(self.usages[uid]['label'])}"
               f"</span> ({escape(why)}) — vous pouvez en choisir un autre." if uid else ""))

    # ---- lancement ------------------------------------------------------------------------------------------
    def _run(self) -> None:
        if not self.photo or self.task is not None:
            return
        if not self.ctx.blender:
            QMessageBox.warning(self, "Blender introuvable", "Blender 5.2 n'est pas détecté (Paramètres › Blender).")
            return
        st = self.ctx.comfy_status
        if not st or st.state not in (ComfyState.AVAILABLE, ComfyState.BUSY):
            QMessageBox.warning(self, "ComfyUI pas prêt", "ComfyUI démarre ou n'est pas lancé : attendez le voyant "
                                "vert en bas de la fenêtre, puis relancez.")
            return
        if self.analysis_task is not None:
            self.analysis_task.cancel.set()
        uid = self.usage_id()
        project = self.ctx.project if self.target_open.isChecked() else None
        self.ctx.cfg.blender_executable = self.ctx.blender.executable
        pipe = quick_service.QuickPipeline(self.ctx.cfg, self.ctx.registry)
        photo = self.photo
        self._result = None
        self._tracker = None
        self._new_project: ProjectService | None = None
        for b in (self.open_blend, self.open_dir, self.details):
            b.setVisible(False)

        def work(task: Task):
            return pipe.run(photo, uid, project=project, cancel=task.cancel,
                            on_step=lambda k, m: task.signals.progress.emit(k, m),
                            on_line=lambda l: task.signals.line.emit(l),
                            on_project=lambda ps: (setattr(self, "_new_project", ps),
                                                   task.signals.progress.emit("__projet__", "")),
                            on_tracker=lambda t: setattr(self, "_tracker", t))

        self.task = Task(work, "création rapide")
        self.task.signals.progress.connect(self._on_step)
        self.task.signals.line.connect(self._on_line)
        self.task.signals.result.connect(self._done)
        self.task.signals.error.connect(self._error)
        self.task.signals.finished.connect(self._finished)
        self._t0 = time.monotonic()
        self._current = ""
        self._show_steps({})
        self.state.setText("Démarrage…")
        self._reveal(self.state)
        self.ctx.set_busy(True)
        self.timer.start()
        start(self.task)
        self._sync()
        LOG.info("quick_view", "quick_started", data={"usage": uid, "photo": str(photo),
                                                      "projet": "ouvert" if project else "nouveau"})

    def _on_step(self, key: str, msg: str) -> None:
        if key == "__projet__":
            if self._new_project is not None and self._new_project is not self.ctx.project:
                self.ctx.set_project(self._new_project)
            return
        states = dict(self._states)
        if self._current:
            states[self._current] = "fait"
        states[key] = "encours"
        self._current = key
        self._show_steps(states)
        self.progress.setVisible(key == "generation")
        self.progress.setValue(0)
        self._msg = msg

    def _on_line(self, line: str) -> None:
        if line.startswith("L3D_INFO"):
            self._detail = line[9:]

    def _tick(self) -> None:
        elapsed = fmt_duration(time.monotonic() - self._t0)
        extra = ""
        if self._current == "generation" and self._tracker is not None:
            pct, label, remaining = self._tracker.snapshot()
            self.progress.setValue(int(pct * 10))
            self.progress.setFormat(f"{pct:.0f} %")
            extra = f" · {label}" + (f" · reste ≈ {fmt_duration(remaining)}" if remaining is not None else "")
        msg = getattr(self, "_msg", "")
        self.state.setText(f"<b>{escape(msg)}</b>{escape(extra)} · écoulé {elapsed}")

    def _done(self, res) -> None:
        self._result = res
        states = dict(self._states)
        for k in quick_service.etapes(quick_service.resolve(self.usage_id(), self.usages)):
            states[k] = "fait" if k in states else "saute"
        self._show_steps(states)
        ps = self.ctx.project
        self._show_glb = None
        if ps and ps.root == res.project_root:
            self.ctx.runsChanged.emit()
            self.ctx.select_run(res.run_id)
            run = ps.project.run(res.run_id)
            rec = next((p for p in run.processings if p.version == res.version), None) if run else None
            glb = self.ctx.abs(rec.pieces_glb or rec.clean_glb) if rec else None
            if glb and glb.exists():   # affiché dans _finished, après le rechargement du run (sinon le RAW gagne)
                self._show_glb = (str(glb), f"Modèle créé : révision {res.version} ({res.run_id})")
        files = "".join(f"<br>• {escape(p.parent.name)}/{escape(p.name)}" for p in res.exports)
        warn = "".join(f"<br><span style='color:#F0C75E'>⚠ {escape(w)}</span>" for w in res.warnings)
        self.state.setText(f"<b style='color:#5BD16B'>Terminé en {fmt_duration(res.durations.get('total_s', 0))}"
                           f"</b> — révision {res.version} ({res.run_id}).<br>Fichiers dans "
                           f"<code>{escape(str(res.project_root / 'exports'))}</code> :{files}{warn}")
        for b in (self.open_blend, self.open_dir, self.details):
            b.setVisible(True)
        self.open_blend.setText("Ouvrir les pièces dans Blender" if res.pieces_blend else "Ouvrir dans Blender")
        self._reveal(self.details)

    def _error(self, err: L3DError) -> None:
        states = dict(self._states)
        if self._current:
            states[self._current] = "echec"
        self._show_steps(states)
        if err.category == ErrorCategory.CANCELLED:
            self.state.setText("Création annulée. Les fichiers déjà produits restent dans le projet.")
            return
        self.state.setText(f"<b style='color:#F28B82'>Échec : {escape(err.message)}</b><br>Le projet reste "
                           "ouvert : vous pouvez reprendre l'étape en échec dans le parcours détaillé.")
        self.details.setVisible(self.ctx.project is not None)
        self._reveal(self.state)
        show_error(self, err, "Création rapide")

    def _finished(self) -> None:
        self.task = None
        self.timer.stop()
        self.progress.setVisible(False)
        self.ctx.set_busy(False)
        self.ctx.runsChanged.emit()
        glb = getattr(self, "_show_glb", None)
        if glb:
            self.ctx.viewRequested.emit(*glb)
            self._show_glb = None
        self._sync()

    def _reveal(self, w: QWidget) -> None:
        """Fait défiler jusqu'à w une fois la mise en page recalculée (texte d'état allongé, boutons affichés)."""
        for ms in (50, 400):   # second passage : libellés repliés recalculés après le premier défilement
            QTimer.singleShot(ms, lambda: self.panel.scroll.ensureWidgetVisible(w, 0, 20))

    def _cancel(self) -> None:
        if self.task:
            self.task.cancel.set()
            self.state.setText("Annulation demandée (l'étape en cours se termine proprement)…")

    def _open_blend(self) -> None:
        r = self._result
        target = r and (r.pieces_blend or r.blend)
        if target and target.exists() and self.ctx.blender:
            open_blend(self.ctx.blender.executable, target)

    def _open_dir(self) -> None:
        r = self._result
        if r:
            d = r.project_root / "exports"
            os.startfile(d if d.exists() else r.project_root)  # type: ignore[attr-defined]
