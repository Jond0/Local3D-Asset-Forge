"""Fenêtre principale (disposition inspirée de Material Forge).

Barre du haut : les 5 étapes du parcours à gauche, Journal et Paramètres à droite en utilitaires. Espace 3D =
viewer au centre, étagère des runs dessous, panneau « Réglages / Infos asset » à droite, redimensionnable (largeur
mémorisée ; « Affichage › Disposition par défaut » la rétablit). Projet, Image, Journal et Paramètres occupent
toute la largeur."""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QCloseEvent, QDesktopServices
from PySide6.QtWidgets import (QAbstractButton, QCheckBox, QComboBox, QFormLayout, QHBoxLayout, QLabel, QMainWindow, QMessageBox,
                               QPushButton, QRadioButton, QScrollArea, QSplitter,
                               QStackedWidget, QTabBar, QTabWidget, QVBoxLayout, QWidget)

from app.core.config import comfyui_root_path, launch_command
from app.core.logging import LOG
from app.core.version import APP_NAME, APP_VERSION, build_label
from app.integrations.comfyui.client import STATE_LABELS, ComfyClient, ComfyState
from app.services.report_service import SUPPORT_URL
from app.ui import ui_state
from app.ui.context import AppContext
from app.ui.views.blender_view import BlenderView
from app.ui.views.exports_view import ExportsView
from app.ui.views.generation_view import GenerationView
from app.ui.views.image_view import ImageView
from app.ui.views.logs_view import LogsView
from app.ui.views.project_view import ProjectView
from app.ui.views.quick_view import QuickView
from app.ui.views.results_view import ResultsView, run_thumbnail_path
from app.ui.views.settings_view import SettingsView
from app.ui.widgets.info_panel import InfoPanel
from app.ui.widgets.preset_bar import PresetBar
from app.ui.widgets.viewer import GlbViewer
from app.workers.tasks import Task, start

STEPS = ["1  Projet", "2  Image", "3  Génération", "4  Blender", "5  Export"]   # parcours principal
UTILITIES = ["Journal", "⚙  Paramètres", "⚡  Rapide"]                         # utilitaires (Rapide : à gauche)
STEP_PROJECT, STEP_IMAGE, STEP_GENERATION, STEP_BLENDER, STEP_EXPORT, STEP_LOGS, STEP_SETTINGS, STEP_QUICK = range(8)
DEFAULT_WORKSPACE = [900, 600]   # viewer | panneau de réglages (≈ 40 %), ajustable à la souris
STATE_COLORS = {ComfyState.AVAILABLE: "#5BD16B", ComfyState.BUSY: "#F0C75E", ComfyState.STARTING: "#F0C75E",
                ComfyState.OFFLINE: "#F28B82", ComfyState.ERROR: "#F28B82", ComfyState.UNKNOWN: "#9AA1AD"}


def scrolled(w: QWidget) -> QScrollArea:
    s = QScrollArea()
    s.setWidget(w)
    s.setWidgetResizable(True)
    s.setFrameShape(QScrollArea.Shape.NoFrame)
    return s


def compact_label(text: str, limit: int = 48) -> str:
    """Intitulé court d'une option : avant « : » ou « ( », sinon coupé au dernier mot (…)."""
    for sep in (" : ", " (", " — "):
        head = text.split(sep, 1)[0].strip()
        if 3 <= len(head) <= limit and head != text:
            return head
    return text[:limit].rsplit(" ", 1)[0] + "…"


def fit_to_panel(page: QWidget, scroll: bool = True) -> QWidget:
    """Page du panneau latéral : pas de défilement horizontal ; listes et libellés s'adaptent à la largeur.
    scroll=False : la page gère elle-même son défilement (ActionPanel : action principale fixe en bas)."""
    for combo in page.findChildren(QComboBox):
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(10)
    for label in page.findChildren(QLabel):
        if not label.text() or len(label.text()) > 30:   # vides = remplis plus tard (descriptions)
            label.setWordWrap(True)
    for form in page.findChildren(QFormLayout):     # libellé au-dessus du champ quand la place manque
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    for box in page.findChildren(QAbstractButton):   # cases et boutons radio : ne passent jamais à la ligne
        if isinstance(box, (QCheckBox, QRadioButton)) and len(box.text()) > 48:
            short = compact_label(box.text())
            if short != box.text():
                box.setToolTip(box.text() + (f"\n\n{box.toolTip()}" if box.toolTip() else ""))
                box.setText(short)
    if not scroll:
        return page
    s = scrolled(page)
    s.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    return s


class StepBar(QTabBar):
    """Onglets du parcours ; garde l'interface de l'ancienne liste (setCurrentRow / currentRow / currentRowChanged)."""
    currentRowChanged = Signal(int)

    def __init__(self, labels: list[str]) -> None:
        super().__init__()
        self.setObjectName("steps")
        self.setExpanding(False)
        self.setUsesScrollButtons(False)
        self.setElideMode(Qt.TextElideMode.ElideNone)
        self.setDrawBase(False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        for label in labels:
            self.addTab(label)
        self.currentChanged.connect(self.currentRowChanged.emit)

    def setCurrentRow(self, row: int) -> None:  # noqa: N802 — même nom que QListWidget
        if row == self.currentIndex():
            self.currentRowChanged.emit(row)
        self.setCurrentIndex(row)

    def currentRow(self) -> int:  # noqa: N802
        return self.currentIndex()


class Navigation(QObject):
    """Navigation unique : 5 étapes (onglets) + 2 utilitaires (boutons à droite). Garde l'interface historique
    setCurrentRow / currentRow / currentRowChanged avec les mêmes numéros (0–4 étapes, 5 Journal, 6 Paramètres)."""
    currentRowChanged = Signal(int)

    def __init__(self) -> None:
        super().__init__()
        self.tabs = StepBar(STEPS)
        self.utilities: list[QPushButton] = []
        for label in UTILITIES:
            b = QPushButton(label)
            b.setObjectName("utilityButton")
            b.setCheckable(True)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            self.utilities.append(b)
        self._row = 0
        self.tabs.currentRowChanged.connect(self._tab_changed)
        self.tabs.tabBarClicked.connect(self._tab_clicked)
        for i, b in enumerate(self.utilities):
            b.clicked.connect(lambda _=False, row=len(STEPS) + i: self.setCurrentRow(row))

    def _tab_changed(self, index: int) -> None:
        if index >= 0:
            self._set(index)

    def _tab_clicked(self, index: int) -> None:
        if index == self.tabs.currentIndex() and self._row >= len(STEPS):   # retour depuis un utilitaire
            self._set(index)

    def _set(self, row: int) -> None:
        self._row = row
        for i, b in enumerate(self.utilities):
            b.setChecked(row == len(STEPS) + i)
        self.tabs.setProperty("utility", row >= len(STEPS))
        self.tabs.style().unpolish(self.tabs)
        self.tabs.style().polish(self.tabs)
        self.currentRowChanged.emit(row)

    def setCurrentRow(self, row: int) -> None:  # noqa: N802
        if row < len(STEPS):
            if row == self.tabs.currentIndex():
                self._set(row)
            else:
                self.tabs.setCurrentIndex(row)
        else:
            self._set(row)

    def currentRow(self) -> int:  # noqa: N802
        return self._row


class AppWindow(QMainWindow):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__()
        self.ctx = ctx
        self._polling = False
        ui_state.set_enabled(ctx.persist_config)   # autotests : disposition par défaut, rien n'est mémorisé
        self.setWindowTitle(self._title())
        self.resize(1500, 950)

        self.steps = Navigation()
        self.viewer = GlbViewer()
        self.project_view = ProjectView(ctx)
        self.image_view = ImageView(ctx)
        self.generation_view = GenerationView(ctx)
        self.results_view = ResultsView(ctx)
        self.blender_view = BlenderView(ctx)
        self.exports_view = ExportsView(ctx)
        self.logs_view = LogsView(ctx)
        self.settings_view = SettingsView(ctx)
        self.quick_view = QuickView(ctx)
        self.preset_bar = PresetBar(ctx, self.image_view, self.generation_view, self.blender_view)

        # --- barre du haut : onglets du parcours
        step_bar = QWidget()
        step_bar.setObjectName("stepBar")
        step_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        sb_lay = QHBoxLayout(step_bar)
        sb_lay.setContentsMargins(10, 2, 10, 0)
        sb_lay.setSpacing(6)
        quick_btn = self.steps.utilities[STEP_QUICK - len(STEPS)]
        quick_btn.setToolTip("Créer un modèle 3D en un clic : une photo, un usage, toutes les étapes enchaînées.")
        sb_lay.addWidget(quick_btn)
        sb_lay.addWidget(self.steps.tabs)
        sb_lay.addStretch(1)
        sb_lay.addWidget(self.preset_bar)   # puce compacte (Image, Génération, Blender)
        for b in self.steps.utilities:
            if b is not quick_btn:
                sb_lay.addWidget(b)

        # --- espace 3D : viewer + étagère | panneau Réglages / Infos asset
        center = QSplitter(Qt.Orientation.Vertical)
        center.addWidget(self.viewer)
        center.addWidget(self.results_view)
        center.setStretchFactor(0, 1)
        center.setCollapsible(0, False)
        self.settings_stack = QStackedWidget()
        self._side_pages = {STEP_GENERATION: fit_to_panel(self.generation_view, scroll=False),
                            STEP_BLENDER: fit_to_panel(self.blender_view, scroll=False), STEP_EXPORT: fit_to_panel(self.exports_view, scroll=False),
                            STEP_QUICK: fit_to_panel(self.quick_view, scroll=False)}
        for page in self._side_pages.values():
            self.settings_stack.addWidget(page)
        self.info = InfoPanel()
        self.info_area = scrolled(self.info)
        self.side_tabs = QTabWidget()
        self.side_tabs.addTab(self.settings_stack, "Réglages")
        self.side_tabs.addTab(self.info_area, "Infos asset")
        side = QWidget()
        side.setObjectName("sidePanel")
        side.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        side_lay = QVBoxLayout(side)
        side_lay.setContentsMargins(6, 4, 4, 4)
        side_lay.addWidget(self.side_tabs)
        side.setMinimumWidth(440)
        workspace = QSplitter(Qt.Orientation.Horizontal)
        workspace.setObjectName("workspace")
        workspace.addWidget(center)
        workspace.addWidget(side)
        workspace.setStretchFactor(0, 1)
        workspace.setCollapsible(0, False)
        workspace.setCollapsible(1, False)
        workspace.setHandleWidth(6)
        self.workspace = workspace
        self.center_split = center
        self._restore_layout()
        workspace.splitterMoved.connect(lambda *_: ui_state.put("layout/workspace", workspace.sizes()))
        center.splitterMoved.connect(lambda *_: ui_state.put("layout/center", center.sizes()))

        # --- pages pleine largeur
        self.page_stack = QStackedWidget()
        self._full_pages = {STEP_PROJECT: scrolled(self.project_view), STEP_IMAGE: scrolled(self.image_view),
                            STEP_LOGS: scrolled(self.logs_view), STEP_SETTINGS: scrolled(self.settings_view)}
        for page in self._full_pages.values():
            self.page_stack.addWidget(page)
        page_panel = QWidget()
        page_panel.setObjectName("pagePanel")
        page_panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        pp_lay = QVBoxLayout(page_panel)
        pp_lay.setContentsMargins(12, 8, 12, 8)
        pp_lay.addWidget(self.page_stack)

        self.body = QStackedWidget()
        self.body.addWidget(workspace)      # 0
        self.body.addWidget(page_panel)     # 1
        root = QWidget()
        root_lay = QVBoxLayout(root)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)
        root_lay.addWidget(step_bar)
        root_lay.addWidget(self.body, 1)
        self.setCentralWidget(root)
        self.steps.currentRowChanged.connect(self._step_changed)

        self.comfy_label = QLabel()
        self.blender_label = QLabel()
        self.gpu_label = QLabel()
        self.project_label = QLabel()
        sb = self.statusBar()
        for w in (self.comfy_label, self.blender_label, self.gpu_label):
            sb.addPermanentWidget(w)
        sb.addWidget(self.project_label)

        menu = self.menuBar().addMenu("Fichier")
        for label, idx in (("Nouveau / ouvrir un projet", STEP_PROJECT), ("Paramètres", STEP_SETTINGS)):
            act = QAction(label, self)
            act.triggered.connect(lambda _=False, i=idx: self.steps.setCurrentRow(i))
            menu.addAction(act)
        quit_act = QAction("Quitter", self)
        quit_act.triggered.connect(self.close)
        menu.addAction(quit_act)
        view_menu = self.menuBar().addMenu("Affichage")
        reset_act = QAction("Disposition par défaut", self)
        reset_act.setToolTip("Rétablit la largeur du panneau de réglages et les sections repliées par défaut. "
                             "Aucun réglage de génération ou de traitement n'est modifié.")
        reset_act.triggered.connect(self._reset_layout)
        view_menu.addAction(reset_act)
        help_menu = self.menuBar().addMenu("Aide")
        about = QAction("À propos", self)
        about.triggered.connect(self._about)
        help_menu.addAction(about)
        report = QAction("Signaler un problème…", self)
        report.triggered.connect(self._report_problem)
        help_menu.addAction(report)
        support = QAction("Soutenir le projet ☕…", self)
        support.setToolTip("Ouvre la page Buy Me a Coffee du projet dans votre navigateur (facultatif).")
        support.triggered.connect(self._open_support)
        help_menu.addAction(support)

        self.results_view.goToGeneration.connect(lambda: self.steps.setCurrentRow(STEP_GENERATION))
        self.results_view.goToBlender.connect(lambda: self.steps.setCurrentRow(STEP_BLENDER))
        self.results_view.goToExport.connect(lambda: self.steps.setCurrentRow(STEP_EXPORT))
        self.results_view.compareRequested.connect(self._compare)
        self.results_view.optimizeRequested.connect(self._optimize)
        self.results_view.replayRequested.connect(self._replay)
        ctx.recommendationRequested.connect(self._apply_recommendation)
        ctx.projectChanged.connect(self._project_changed)
        ctx.runSelected.connect(self._run_selected)
        ctx.runsChanged.connect(lambda: self._run_selected(ctx.project.project.selected_run_id or "") if ctx.project else None)
        ctx.comfyStatusChanged.connect(self._comfy_changed)
        ctx.blenderChanged.connect(self._blender_changed)
        ctx.viewRequested.connect(self._view_requested)
        ctx.pairRequested.connect(self._pair_requested)

        # écran Rapide au démarrage ; autotests (persist_config = False) : parcours détaillé, comme avant
        self.steps.setCurrentRow(STEP_QUICK if ctx.persist_config else STEP_PROJECT)
        self.quick_view.goToDetails.connect(lambda: self.steps.setCurrentRow(STEP_BLENDER))
        self._comfy_changed(None)
        self._blender_changed(None)
        self._gpu()
        self.timer = QTimer(self)
        self.timer.setInterval(5000)
        self.timer.timeout.connect(self.poll_comfy)
        self.timer.start()
        QTimer.singleShot(200, self.poll_comfy)
        QTimer.singleShot(400, self.settings_view.detect_blender)
        QTimer.singleShot(600, self._maybe_start_comfy)
        self._project_changed()

    # ---- disposition ------------------------------------------------------------------------
    def _restore_layout(self) -> None:
        sizes = ui_state.get("layout/workspace")
        try:
            sizes = [int(x) for x in sizes] if sizes else DEFAULT_WORKSPACE
        except (TypeError, ValueError):
            sizes = DEFAULT_WORKSPACE
        self.workspace.setSizes(sizes if len(sizes) == 2 and min(sizes) > 0 else DEFAULT_WORKSPACE)
        center = ui_state.get("layout/center")
        try:
            if center and len(center) == 2:
                self.center_split.setSizes([int(x) for x in center])
        except (TypeError, ValueError):
            pass

    def _reset_layout(self) -> None:
        """Disposition par défaut : largeurs et sections repliées oubliées ; les réglages ne bougent pas."""
        from app.ui.widgets.collapsible import CollapsibleSection
        ui_state.reset()
        self.workspace.setSizes(DEFAULT_WORKSPACE)
        self.center_split.setSizes([700, 260])
        for split in self.findChildren(QSplitter):   # panneaux propres à une étape (ex. Image)
            if split.property("defaultSizes"):
                split.setSizes([int(x) for x in split.property("defaultSizes")])
        for sec in self.findChildren(CollapsibleSection):
            sec.set_expanded(sec.property("defaultExpanded") is not False)
        self.statusBar().showMessage("Disposition par défaut rétablie (aucun réglage modifié).", 6000)

    # ---- affichage par étape : chaque étape ne montre que ce qui la concerne ---------------
    STEP_PRESET_SCOPE = {STEP_IMAGE: "image", STEP_GENERATION: "generation", STEP_BLENDER: "blender"}

    def _step_changed(self, row: int) -> None:
        if row in self._side_pages:
            self.body.setCurrentIndex(0)
            self.settings_stack.setCurrentWidget(self._side_pages[row])
            self.side_tabs.setCurrentIndex(0)
        else:
            self.body.setCurrentIndex(1)
            self.page_stack.setCurrentWidget(self._full_pages[row])
        scope = self.STEP_PRESET_SCOPE.get(row)
        self.preset_bar.setVisible(scope is not None)
        if scope:
            self.preset_bar.set_scope(scope)

    # ---- statuts externes ---------------------------------------------------------------
    def poll_comfy(self) -> None:
        if self._polling:
            return
        self._polling = True
        url = self.ctx.cfg.comfyui_url
        owned = self.ctx.comfy_process.owned_running

        def work(task: Task):
            client = ComfyClient(url)
            try:
                st = client.status()
            finally:
                client.close()
            if st.state == ComfyState.OFFLINE and owned:
                st.state = ComfyState.STARTING
            return st

        t = Task(work, "état ComfyUI")
        t.signals.result.connect(lambda st: self.ctx.comfyStatusChanged.emit(st))
        t.signals.error.connect(self._poll_failed)
        t.signals.finished.connect(lambda: setattr(self, "_polling", False))
        start(t)

    def _poll_failed(self, err) -> None:
        from app.integrations.comfyui.client import ComfyStatus
        if not getattr(self, "_poll_error_logged", False):   # une seule entrée, pas une par cycle de 5 s
            LOG.error("app_window", "comfyui_poll_failed", data=err.to_dict())
            self._poll_error_logged = True
        self.ctx.comfyStatusChanged.emit(ComfyStatus(ComfyState.ERROR, detail=err.message))

    def propose_ai_install(self) -> None:
        """Invite de démarrage : IA locale pas encore installée → assistant d'installation. Après une installation
        réussie, les Paramètres montrent la nouvelle configuration et ComfyUI démarre (même règle qu'à l'ouverture)."""
        from app.services.ai_install import needs_ai_install_prompt
        if not needs_ai_install_prompt(self.ctx.cfg) or not self._ask_install_ai():
            return
        from app.ui.ai_install_dialog import AiInstallDialog
        if AiInstallDialog(self.ctx.cfg, self).exec():
            self.ai_installed()

    def _ask_install_ai(self) -> bool:
        box = QMessageBox(self)
        box.setWindowTitle(APP_NAME)
        box.setText("L'IA n'est pas encore installée sur cet ordinateur — l'installer maintenant ?")
        install = box.addButton("Installer l'IA", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Plus tard", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        return box.clickedButton() is install

    def ai_installed(self) -> None:
        """IA installée hors des Paramètres : champs rechargés (sinon « Enregistrer » ou « Démarrer ComfyUI
        maintenant » réécriraient l'ancienne configuration), puis démarrage de ComfyUI."""
        self.settings_view.reload_from_cfg()
        self._maybe_start_comfy()

    def _maybe_start_comfy(self) -> None:
        st = self.ctx.comfy_status
        root = comfyui_root_path(self.ctx.cfg)
        if (self.ctx.cfg.comfyui_mode == "local" and self.ctx.cfg.comfyui_launch_enabled and root is not None
                and (st is None or st.state == ComfyState.OFFLINE)):
            try:
                log_dir = root
                self.ctx.comfy_process.start(root, launch_command(self.ctx.cfg),
                                             log_dir / "user" / "local3d_logs")
            except Exception as exc:  # affiché dans les logs ; l'utilisateur peut démarrer à la main
                LOG.warning("app_window", "comfyui_autostart_failed", data={"error": str(exc)})

    def _comfy_changed(self, st) -> None:
        self.ctx.comfy_status = st
        state = st.state if st else ComfyState.UNKNOWN
        color = STATE_COLORS[state]
        extra = f" v{st.version}" if st and st.version else ""
        if st and st.state == ComfyState.BUSY:
            extra += f" ({st.queue_running + st.queue_pending} en file)"
        self.comfy_label.setText(f"<span style='color:{color}'>●</span> ComfyUI : {STATE_LABELS[state]}{extra}  ")
        self.comfy_label.setToolTip(self.ctx.cfg.comfyui_url)
        if st and st.gpu_name:
            self.gpu_label.setText(f"<span style='color:#5BD16B'>●</span> {st.gpu_name} · "
                                   f"VRAM libre {st.vram_free_gb} / {st.vram_total_gb} Go  ")

    def _blender_changed(self, inst) -> None:
        b = self.ctx.blender
        if b:
            self.blender_label.setText(f"<span style='color:#5BD16B'>●</span> Blender {b.version_string}  ")
        else:
            self.blender_label.setText("<span style='color:#9AA1AD'>●</span> Blender : détection…  "
                                       if not self.ctx.blender_installs else
                                       "<span style='color:#F28B82'>●</span> Blender 5.2+ introuvable  ")

    def _gpu(self) -> None:
        try:
            import pynvml
            pynvml.nvmlInit()
            h = pynvml.nvmlDeviceGetHandleByIndex(0)
            name = pynvml.nvmlDeviceGetName(h)
            name = name.decode() if isinstance(name, bytes) else name
            total = pynvml.nvmlDeviceGetMemoryInfo(h).total / 1e9
            self.ctx.gpu = {"name": name, "vram_gb": round(total, 1)}
            self.gpu_label.setText(f"<span style='color:#5BD16B'>●</span> {name} · {total:.1f} Go  ")
        except Exception:
            self.gpu_label.setText("<span style='color:#9AA1AD'>●</span> GPU NVIDIA non détecté  ")

    # ---- projet / run ----------------------------------------------------------------------
    def _project_changed(self) -> None:
        ps = self.ctx.project
        self.project_label.setText(f"Projet : {ps.project.project_name} — {ps.root}" if ps else "Aucun projet")
        self.setWindowTitle(self._title(ps.project.project_name if ps else ""))
        self.viewer.capture_dir = (ps.root / "processed") if ps else None
        if ps and ps.project.selected_run_id:
            self._run_selected(ps.project.selected_run_id)
        else:
            self.viewer.clear()
            self.info.clear()
            self._loaded = None
        if ps and self.steps.currentRow() == STEP_PROJECT:
            self.steps.setCurrentRow(STEP_IMAGE if not ps.project.source_image else STEP_GENERATION)

    def _run_selected(self, run_id: str) -> None:
        ps = self.ctx.project
        run = ps.project.run(run_id) if ps and run_id else None
        if not run:
            self.info.clear()
            return
        rep = self.ctx.mesh_report(run)
        done = [p for p in run.processings if p.status == "COMPLETED"]
        blender = f"{done[-1].version} ({done[-1].profile_id})" if done else "non traité"
        backend = self.ctx.registry.get(run.backend_id).display_name if run.backend_id in \
            [b.id for b in self.ctx.registry.all()] else run.backend_id
        self.info.display(ps.project.asset_slug, backend, f"{run.run_id} — {run.run_name}", rep, blender)
        raw = self.ctx.abs(run.raw_output)
        key = (run.run_id, str(raw))
        if raw and raw.exists() and getattr(self, "_loaded", None) != key:
            hud = f"{ps.project.asset_slug} · {run.run_id} · {backend}"
            if rep:
                hud += f"\n{rep['triangle_count']:,} triangles · {rep['pbr_status']}".replace(",", " ")
            self.viewer.load_glb(raw, hud, self._yaw(run))
            self._loaded = key
            if done and done[-1].preview:
                self.viewer.show_image(self.ctx.abs(done[-1].preview))
            thumb = run_thumbnail_path(self.ctx, run)
            if thumb and not thumb.exists():   # vignette de l'étagère, capturée au premier affichage
                self.viewer.capture_thumbnail(thumb, lambda _p, rid=run.run_id: self.results_view.update_thumbnail(rid))

    def _yaw(self, run) -> float:
        gen = self.ctx.abs(run.run_dir) / "generation.json" if run.run_dir else None
        if gen and gen.exists():
            try:
                return float(json.loads(gen.read_text(encoding="utf-8")).get("metadata", {}).get("yaw_deg", 0.0))
            except (ValueError, OSError):
                pass
        return 0.0

    def _replay(self, run_id: str) -> None:
        """Pièces CAO : nouveau run depuis la description enregistrée (étape Génération, sans réanalyse)."""
        if self.ctx.project and not self.ctx.busy:
            self.steps.setCurrentRow(STEP_GENERATION)
            self.generation_view.replay_design(run_id)

    def _optimize(self, run_id: str) -> None:
        """« Essayer des variantes… » : budget et variantes prévues, puis exécution dans l'étape Génération."""
        from app.ui.widgets.optimize_dialog import OptimizeDialog
        if not self.ctx.project or self.ctx.busy:
            return
        dlg = OptimizeDialog(self.ctx, run_id, self)
        if dlg.exec() and dlg.plan.candidates:
            self.steps.setCurrentRow(STEP_GENERATION)
            self.generation_view.optimize(run_id, dlg.plan.candidates, dlg.budget_label)

    def _compare(self, run_a: str, run_b: str) -> None:
        """A/B : A reste le run sélectionné, B s'affiche à sa droite (même caméra, même mode)."""
        ps = self.ctx.project
        if not ps or not run_a:
            self.viewer.clear_compare()
            return
        a, b = ps.project.run(run_a), ps.project.run(run_b)
        raw_b = self.ctx.abs(b.raw_output) if b else None
        if not a or not raw_b or not raw_b.exists():
            self.statusBar().showMessage("Comparaison impossible : ce run n'a pas de modèle.", 6000)
            return
        if self._loaded != (a.run_id, str(self.ctx.abs(a.raw_output))):
            self._run_selected(a.run_id)
        self.viewer.load_compare(raw_b, f"{a.run_id} {a.run_name}", f"{b.run_id} {b.run_name}", self._yaw(b))
        self.statusBar().showMessage(f"Comparaison : A = {a.run_id} · B = {b.run_id}", 6000)

    def _apply_recommendation(self, reco: dict) -> None:
        """Analyse IA → pré-réglage recommandé, puis ajustements (résolution, symétrie, dos plat)."""
        pid = reco.get("preset")
        if pid and self.preset_bar.combo.findData(pid) >= 0:
            self.preset_bar.combo.setCurrentIndex(self.preset_bar.combo.findData(pid))
            self.preset_bar.apply()
        preset = self.preset_bar.presets.get(pid, {})
        be = preset.get("backend")
        if be and reco.get("params") and be in ("trellis2", "pixal3d_mv"):
            self.generation_view.apply_preset(be, {**preset.get("params", {}), **reco["params"]})
        if reco.get("mesh"):
            self.blender_view.apply_preset(preset.get("blender_profile", "standard"),
                                           {**preset.get("mesh", {}), **reco["mesh"]})
        LOG.info("app_window", "recommendation_applied", data=reco)
        self.statusBar().showMessage(f"Recommandation appliquée : pré-réglage « {pid} »", 8000)

    def _pair_requested(self, a: str, b: str, label_a: str, label_b: str) -> None:
        self.viewer.load_pair(Path(a), Path(b), f"{label_a} | {label_b}", label_a, label_b)
        self._loaded = ("pair", a, b)

    def _view_requested(self, path: str, label: str) -> None:
        self.viewer.load_glb(Path(path), label)
        self._loaded = ("view", path)

    @staticmethod
    def _title(project: str = "") -> str:
        """Titre : version + commit de l'exécutable (on sait toujours quelle version tourne)."""
        from app.core.version import build_info
        commit = build_info().get("commit")
        return f"{APP_NAME} {APP_VERSION}" + (f" ({commit})" if commit else "") + (f" — {project}" if project else "")

    def _report_problem(self) -> None:
        from app.ui.report_dialog import ReportDialog
        ps = self.ctx.project
        ReportDialog(self, ps.root if ps else None).exec()

    def _open_support(self) -> None:
        QDesktopServices.openUrl(QUrl(SUPPORT_URL))  # au clic seulement, jamais automatiquement

    def _about(self) -> None:
        from app.core.paths import ui_resources_dir
        logo = (ui_resources_dir() / "logo.png").as_uri()
        QMessageBox.about(self, APP_NAME, f"<table align='center' bgcolor='#f5f6f8' cellpadding='12'><tr><td>"
                          f"<img src='{logo}' width='170'></td></tr></table><br>"
                          f"<b>{APP_NAME}</b><br>{build_label()}<br><br>Image → 3D (ComfyUI : TRELLIS.2, Pixal3D, relief, "
                          "TripoSR) → Blender 5.2 headless.<br>Tout est local : aucune donnée n'est envoyée hors de "
                          "vos machines.<br><br>Gratuit et sans abonnement. Un café pour soutenir le projet (facultatif) : "
                          f"<a href='{SUPPORT_URL}'>{SUPPORT_URL}</a>")

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self.ctx.busy:
            if QMessageBox.question(self, "Tâche en cours", "Une tâche est en cours. Quitter quand même ?\n"
                                    "Elle sera marquée comme interrompue.") != QMessageBox.StandardButton.Yes:
                event.ignore()
                return
        if self.ctx.comfy_process.owned_running:
            ans = QMessageBox.question(self, "ComfyUI", "ComfyUI a été démarré par l'application.\nL'arrêter maintenant ?")
            if ans == QMessageBox.StandardButton.Yes:
                self.ctx.comfy_process.stop()
        self.ctx.save_config()
        event.accept()
