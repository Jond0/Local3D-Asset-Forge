"""Étape 3 — Choisir le backend, régler, tester la configuration, générer, annuler."""
from __future__ import annotations

import json
import time
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtGui import QStandardItemModel
from PySide6.QtWidgets import (QSpinBox, QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QInputDialog,
                               QLabel, QLineEdit, QListWidget, QMenu, QMessageBox, QProgressBar, QPushButton,
                               QVBoxLayout, QWidget)

from app.backends.base import BaseModelBackend
from app.core.formatting import fmt_duration
from app.core.errors import L3DError
from app.core.logging import LOG
from app.integrations.comfyui.client import ComfyClient
from app.services import optimize
from app.services.generation_service import GenerationService
from app.ui.context import AppContext
from app.ui.widgets.error_dialog import show_error
from app.ui.views.results_view import run_construction_status, run_design_path
from app.ui.widgets.action_panel import ActionPanel
from app.ui.widgets.collapsible import CollapsibleSection
from app.ui.widgets.param_form import ParamForm
from app.workers.tasks import Task, start

PRESET_EXCLUDED = ("guide_run",)   # run du projet courant : sans objet dans un préréglage (autre projet)

STATE_LABELS = {
    "QUEUED": "En file", "PREPARING_INPUT": "Préparation de l'entrée", "UPLOADING": "Envoi de l'image",
    "SUBMITTED": "Soumis à ComfyUI", "RUNNING": "Génération en cours", "COLLECTING_OUTPUTS": "Récupération des sorties",
    "POSTPROCESSING": "Conversion et analyse", "COMPLETED": "Terminé", "CANCELLED": "Annulé", "FAILED": "Échec",
}


def low_vram_advice(registry, backend_id: str) -> str:
    """Conseil quand la carte graphique a moins de mémoire vidéo que ce que recommande le générateur choisi."""
    names = {b.id: b.display_name for b in registry.all()}
    advice = f"réduisez la « Résolution géométrie » de {names.get('trellis2', 'TRELLIS.2')}"
    if backend_id != "triposr":
        advice += (f" ou utilisez {names.get('triposr', 'TripoSR')} (composant facultatif de l'installation "
                   "de l'IA)")
    return advice


class GenerationView(QWidget):
    """Panneau latéral : Générateur (choix + résumé), Réglages essentiels, puis Réglages avancés, Fiche technique et
    Outils repliés ; avancement et « Générer » dans une barre fixe (jamais hors de l'écran)."""

    def __init__(self, ctx: AppContext) -> None:
        super().__init__()
        self.ctx = ctx
        self.task: Task | None = None
        self.t0 = 0.0
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        content = QWidget()
        lay = QVBoxLayout(content)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(6)

        box = QGroupBox("Générateur")
        b = QVBoxLayout(box)
        self.backend = QComboBox()
        model = QStandardItemModel()
        self.backend.setModel(model)
        for be in ctx.registry.all():
            self.backend.addItem(be.display_name + ("" if be.available else f" — {be.note}"), be.id)
            if not be.available:
                model.item(self.backend.count() - 1).setEnabled(False)
        self.backend.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.backend.setMinimumContentsLength(24)
        self.backend.currentIndexChanged.connect(self._backend_changed)
        b.addWidget(self.backend)
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        self.summary.setProperty("muted", True)
        b.addWidget(self.summary)
        self.next_note = QLabel("")     # résultat affiché ≠ générateur de la prochaine exécution
        self.next_note.setWordWrap(True)
        self.next_note.setVisible(False)
        b.addWidget(self.next_note)
        self.input_note = QLabel("")   # image réellement lue quand ce n'est pas la source choisie à l'étape Image
        self.input_note.setWordWrap(True)
        self.input_note.setVisible(False)
        b.addWidget(self.input_note)
        self.shapes_btn = QPushButton("Formes CAO…")
        self.shapes_btn.setToolTip("Construction CAO depuis des formes validées : analyser la photo sélectionnée pour "
                                   "proposer des formes, ou modifier la description d'un run (sans réanalyse).")
        self.shapes_menu = QMenu(self.shapes_btn)
        self.act_analyse = self.shapes_menu.addAction("Analyser la photo sélectionnée…", self.analyse_photo_dialog)
        self.act_analyse.setToolTip("Lit et analyse l'image choisie à l'étape Image pour proposer des formes")
        self.act_edit_run = self.shapes_menu.addAction(
            "Modifier la description du run affiché",
            lambda: self.ctx.selected_run() and self.open_shapes_editor(self.ctx.selected_run().run_id))
        self.shapes_menu.addSeparator()
        self.act_resume = self.shapes_menu.addAction("Reprendre un travail enregistré…", self.resume_travail_dialog)
        self.act_import = self.shapes_menu.addAction("Importer un travail du prototype…", self.import_prototype_dialog)
        self.shapes_menu.aboutToShow.connect(self._shapes_menu_state)
        self.shapes_btn.setMenu(self.shapes_menu)
        b.addWidget(self.shapes_btn)
        self.guided_btn = QPushButton("Générer avec TRELLIS.2 (guidé)")
        self.guided_btn.setToolTip("Prépare une génération TRELLIS.2 dont la forme suit ce solide CAO (proportions, "
                                   "profondeur, ouvertures) ; le relief et la texture suivent la photo. Rien n'est "
                                   "lancé avant « Générer ».")
        self.guided_btn.clicked.connect(lambda: self.ctx.selected_run() and
                                        self.prepare_guided(self.ctx.selected_run().run_id))
        self.guided_btn.setVisible(False)
        b.addWidget(self.guided_btn)
        lay.addWidget(box)

        self.state = QLabel("Prêt.")
        self.state.setWordWrap(True)
        lay.addWidget(self.state)

        self.sec_params = CollapsibleSection("Réglages", key="generation_params", expanded=True)
        params = QWidget()
        p = QVBoxLayout(params)
        p.setContentsMargins(0, 0, 0, 0)
        self.sec_adv = CollapsibleSection("Réglages avancés", key="generation_advanced", expanded=False)
        adv_holder = QWidget()
        adv_lay = QVBoxLayout(adv_holder)
        adv_lay.setContentsMargins(0, 0, 0, 0)
        name_form = QFormLayout()
        name_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.run_name = QLineEdit()
        self.run_name.setPlaceholderText("(automatique : run_NNN)")
        name_form.addRow("Nom du run :", self.run_name)
        adv_params = QWidget()
        adv_lay.addWidget(adv_params)
        adv_lay.addLayout(name_form)
        self.sec_adv.add(adv_holder)
        self.form = ParamForm(advanced_host=adv_params)
        p.addWidget(self.form)
        tries_form = QFormLayout()
        tries_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.tries = QSpinBox()
        self.tries.setRange(1, 8)
        self.tries.setValue(1)
        self.tries.setSuffix(" essai(s)")
        self.tries.setToolTip("Plusieurs seeds à la suite (modèles gardés en mémoire) ; le meilleur essai est "
                              "choisi automatiquement (score de qualité − défauts).")
        tries_form.addRow("Nombre d'essais :", self.tries)
        p.addLayout(tries_form)
        self.sec_params.add(params)
        lay.addWidget(self.sec_params)
        lay.addWidget(self.sec_adv)

        self.sec_card = CollapsibleSection("Fiche technique", key="generation_card", expanded=False)
        self.card = QLabel("")
        self.card.setWordWrap(True)
        self.card.setStyleSheet("color:#9AA1AD")
        self.sec_card.add(self.card)
        lay.addWidget(self.sec_card)

        self.sec_tools = CollapsibleSection("Outils", key="generation_tools", expanded=False,
                                            summary="tester la configuration")
        tools = QWidget()
        t = QVBoxLayout(tools)
        t.setContentsMargins(0, 0, 0, 0)
        trow = QHBoxLayout()
        self.test_btn = QPushButton("Tester la configuration")
        self.test_btn.clicked.connect(self._test)
        trow.addWidget(self.test_btn)
        trow.addStretch(1)
        t.addLayout(trow)
        self.diag = QListWidget()
        self.diag.setMaximumHeight(150)
        self.diag.setVisible(False)       # affiché seulement pour « Tester la configuration »
        t.addWidget(self.diag)
        self.sec_tools.add(tools)
        lay.addWidget(self.sec_tools)
        lay.addStretch(1)

        self.panel = ActionPanel(content)
        footer = QWidget()
        fl = QVBoxLayout(footer)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(2)
        self.progress = QProgressBar()
        self.progress.setRange(0, 1000)
        self.progress.setValue(0)
        self.progress.setFormat("")
        self.progress.setMinimumHeight(22)
        fl.addWidget(self.progress)
        self.stage = QLabel("")
        self.stage.setProperty("muted", True)
        self.stage.setWordWrap(True)
        fl.addWidget(self.stage)
        self.panel.add_footer(footer)
        self.gen_btn = self.panel.add_action(QPushButton("Générer"), primary=True)
        self.gen_btn.clicked.connect(self._generate)
        self.cancel_btn = self.panel.add_action(QPushButton("Annuler"))
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self._cancel)
        self.panel.add_stretch()
        outer.addWidget(self.panel)

        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self._tick)
        ctx.projectChanged.connect(self._select_project_backend)
        ctx.projectChanged.connect(self._sync)
        ctx.inputChanged.connect(self._sync)
        ctx.inputChanged.connect(self._backend_changed)
        ctx.busyChanged.connect(lambda _: self._sync())
        ctx.runSelected.connect(lambda _: self._update_next_note())
        ctx.runSelected.connect(lambda _: self._sync())
        ctx.runsChanged.connect(self._sync)
        ctx.runsChanged.connect(self._update_next_note)
        ctx.runsChanged.connect(self._refill_guide)       # méthodes liées : débranchées si la vue est détruite
        ctx.projectChanged.connect(self._refill_guide)
        self._backend_changed()
        self._sync()

    def showEvent(self, event) -> None:  # noqa: N802 — réévalue l'état à chaque affichage de l'étape
        super().showEvent(event)
        self._sync()

    def apply_preset(self, backend_id: str, params: dict) -> None:
        idx = self.backend.findData(backend_id)
        if idx >= 0:
            self.backend.setCurrentIndex(idx)
        be = self.current_backend()
        self.form.set_specs(be.param_specs, {**be.default_params(), **params})
        self._fill_guide()
        self.run_name.clear()
        self._sync()

    def capture_preset(self) -> tuple[str, dict]:
        values = self.form.values()
        for key in PRESET_EXCLUDED:
            values.pop(key, None)
        return self.backend.currentData(), values

    def current_backend(self) -> BaseModelBackend:
        return self.ctx.registry.get(self.backend.currentData())

    def _backend_changed(self) -> None:
        be = self.current_backend()
        if hasattr(self, "tries"):
            self.tries.setEnabled(be.capabilities.supports_seed)
            if not be.capabilities.supports_seed:
                self.tries.setValue(1)
        c = be.capabilities
        vram_note = ""
        st = self.ctx.comfy_status
        if st and st.vram_total_gb and st.vram_total_gb + 0.5 < c.minimum_vram_gb:
            vram_note = (f"<br><span style='color:#F0C75E'>⚠ Votre GPU : {st.vram_total_gb} Go. "
                         f"Ce backend recommande {c.minimum_vram_gb:g} Go : "
                         f"{low_vram_advice(self.ctx.registry, be.id)}.</span>")
        self.card.setText(
            f"<b>{be.display_name}</b> — {'disponible' if be.available else be.note}<br>"
            f"VRAM min. recommandée : {c.minimum_vram_gb:g} Go · Sortie : {be.info.output_type} · "
            f"Vitesse : {be.info.speed}<br>Qualité attendue : {be.info.quality} · PBR : {be.info.pbr_label}<br>"
            f"<i>Limites : {be.info.limitations}</i>{vram_note}{self._views_note(be)}")
        self.summary.setText(f"{be.info.output_type} · {be.info.speed} · VRAM {c.minimum_vram_gb:g} Go"
                             + ("" if be.available else f" · {be.note}"))
        self.form.set_specs(be.param_specs)
        self._fill_guide()
        self.sec_adv.set_summary(f"{self.form.advanced_count()} réglage(s) du générateur, nom du run")
        for key in ("source", "image_read") if be.id == "cad_parts" else ():
            w = self.form._widgets.get(key, (None, None))[1]
            if isinstance(w, QComboBox):
                w.currentIndexChanged.connect(self._update_input_note)
        self._update_input_note()
        self._update_next_note()
        if hasattr(self, "gen_btn"):     # « Formes CAO… » visible dès que le générateur pièces CAO est choisi
            self._sync()

    def cad_solid_runs(self) -> list[tuple[str, str]]:
        """Runs Formes CAO construits du projet (solide cad/parts.glb présent), du plus récent au plus ancien :
        (run_id, « révision N (run_xxx) »)."""
        ps = self.ctx.project
        out = []
        for run in reversed(ps.project.visible_runs() if ps else []):
            design = run_design_path(self.ctx, run)
            if run.status != "COMPLETED" or design is None or not (design.parent / "parts.glb").exists():
                continue
            try:
                rev = json.loads(design.read_text(encoding="utf-8")).get("revision")
            except (ValueError, OSError):
                rev = None
            out.append((run.run_id, f"révision {rev} ({run.run_id})" if rev is not None else run.run_id))
        return out

    def _fill_guide(self, select: str | None = None) -> None:
        """TRELLIS.2 : liste « Solide CAO » remplie avec les runs Formes CAO du projet ; case et liste grisées, avec la
        raison, s'il n'y en a aucun."""
        if not hasattr(self, "form") or "guide_run" not in self.form._widgets:
            return
        chk = self.form._widgets["guide_cad"][1]
        combo = self.form._widgets["guide_run"][1]
        keep = select or combo.currentData()
        runs = self.cad_solid_runs()
        combo.blockSignals(True)
        combo.clear()
        for run_id, label in runs:
            combo.addItem(label, run_id)
        if not runs:
            combo.addItem("aucun solide CAO construit", "")
        idx = combo.findData(keep)
        combo.setCurrentIndex(max(0, idx))
        combo.blockSignals(False)
        reason = ("" if runs else "Aucun run Formes CAO construit dans ce projet : construisez d'abord un solide "
                                  "(Pièces CAO › « Formes CAO… »).")
        if not runs:
            chk.setChecked(False)
        chk.setEnabled(bool(runs))
        chk.setToolTip(reason or self.current_backend().param_specs[0].help)
        combo.setEnabled(bool(runs) and chk.isChecked())
        if getattr(self, "_guide_chk", None) is not chk:     # case recréée à chaque changement de générateur
            self._guide_chk = chk
            chk.toggled.connect(self._guide_toggled)

    def _refill_guide(self, *_args) -> None:
        self._fill_guide()

    def _guide_toggled(self, on: bool) -> None:
        combo = self.form._widgets.get("guide_run", (None, None))[1]
        if combo is not None:
            combo.setEnabled(on and bool(combo.currentData()))

    def prepare_guided(self, run_id: str) -> None:
        """Raccourci depuis Formes CAO : TRELLIS.2 choisi, guidage coché sur ce solide. Rien n'est lancé."""
        if self.task is not None:
            return
        idx = self.backend.findData("trellis2")
        if idx < 0 or not self.ctx.registry.get("trellis2").available:
            return
        self.backend.setCurrentIndex(idx)
        self._fill_guide(select=run_id)
        chk = self.form._widgets["guide_cad"][1]
        combo = self.form._widgets["guide_run"][1]
        if combo.currentData() != run_id:
            self.state.setText(f"<b>{run_id}</b> n'a pas de solide CAO construit : guidage impossible.")
            return
        chk.setChecked(True)
        self.state.setText(f"<b>TRELLIS.2 guidé par {combo.currentText()}</b> — vérifiez les réglages puis "
                           "« Générer ». La profondeur et les ouvertures viennent du solide.")
        self.sec_params.set_expanded(True)

    def _update_input_note(self) -> None:
        """Pièces CAO, mode planche : fichier que lira le générateur et provenance du masque, calculés par la même
        règle que le run (CadPartsBackend.planned_input, parts.mask_method)."""
        if not hasattr(self, "input_note"):
            return
        values = self.form.values()
        planche = self.backend.currentData() == "cad_parts" and str(values.get("source", "")).startswith("planche")
        text = ""
        if planche and self.ctx.project:
            from app.backends.cad_parts import CadPartsBackend
            from app.geometry.parts import mask_method
            try:
                path, read = CadPartsBackend.planned_input(self.ctx.project, values)
                method = mask_method(path)
            except Exception as exc:   # image absente : le run le dira aussi
                text = f"<span style='color:#F0C75E'>⚠ Image lue : indisponible ({getattr(exc, 'message', exc)})</span>"
            else:
                mask = ("alpha de l'image (détourage)" if method == "alpha" else
                        "écart à la couleur des bords (pas d'alpha) — un fond photographié peut être pris pour "
                        "des pièces")
                color = "#9AA1AD" if method == "alpha" else "#F0C75E"
                text = (f"Image lue : <b>{read['fichier_projet']}</b> · {read['selection']}<br>"
                        f"<span style='color:{color}'>Masque : {mask}</span>")
        self.input_note.setText(text)
        self.input_note.setVisible(bool(text))

    def _update_next_note(self) -> None:
        """Le viewer montre le run sélectionné ; « Générer » utilise le générateur choisi ici : le dire s'ils diffèrent."""
        if not hasattr(self, "next_note"):
            return
        run = self.ctx.selected_run() if self.ctx.project else None
        be_id = self.backend.currentData()
        if run is None or run.backend_id == be_id:
            self.next_note.setVisible(False)
            return
        known = {b.id: b.display_name for b in self.ctx.registry.all()}
        shown = known.get(run.backend_id, run.backend_id).split(" — ")[0]
        nxt = known.get(be_id, be_id).split(" — ")[0]
        self.next_note.setText(f"<span style='color:#F0C75E'>⚠ Résultat affiché : {run.run_id} ({shown}).</span> "
                               f"La prochaine génération utilisera : <b>{nxt}</b>.")
        self.next_note.setVisible(True)

    def _select_project_backend(self) -> None:
        ps = self.ctx.project
        if self.task is None:      # changement de projet : l'état affiché ne doit pas être celui de l'ancien projet
            self.state.setText("Prêt.")
            self.progress.setValue(0)
        if ps:
            saved = ps.project.selected_backend
            be = self.ctx.registry.find(saved)
            if be is None or be.available is False:   # retiré ou « Prochainement » : défaut d'un projet neuf
                saved = type(ps.project).model_fields["selected_backend"].default
            idx = self.backend.findData(saved)
            if idx >= 0:
                self.backend.setCurrentIndex(idx)

    def _views_note(self, be) -> str:
        if not be.capabilities.multi_view_input:
            return ""
        ps = self.ctx.project
        views = ["face"] + [{"left": "gauche", "back": "dos", "right": "droite"}[k]
                            for k in ("left", "back", "right") if ps and k in ps.project.extra_views]
        color = "#5BD16B" if len(views) > 1 else "#F0C75E"
        return f"<br><span style='color:{color}'>Vues fournies : {', '.join(views)}</span>"

    def _sync(self) -> None:
        has_input = bool(self.ctx.project and (self.ctx.project.project.prepared_image or self.ctx.project.project.source_image))
        running = self.task is not None
        self.gen_btn.setEnabled(has_input and self.current_backend().available and not running and not self.ctx.busy)
        self.cancel_btn.setEnabled(running)
        self.progress.setVisible(running or self.progress.value() > 0)   # rien d'affiché avant la 1re génération
        if hasattr(self, "shapes_btn"):
            from app.ui.views.results_view import run_design_path
            run = self.ctx.selected_run() if self.ctx.project else None
            self.shapes_btn.setVisible(self.backend.currentData() == "cad_parts")
            self.shapes_btn.setEnabled(bool(self.ctx.project) and not running and not self.ctx.busy)
            self.act_edit_run.setEnabled(bool(run_design_path(self.ctx, run)))
            solid = run is not None and run.status == "COMPLETED" and run_design_path(self.ctx, run) is not None                 and (run_design_path(self.ctx, run).parent / "parts.glb").exists()
            self.guided_btn.setVisible(bool(solid))
            self.guided_btn.setEnabled(bool(solid) and not running and not self.ctx.busy
                                       and self.ctx.registry.get("trellis2").available)
        self.test_btn.setEnabled(not running)
        if running:
            return
        if not self.ctx.project:
            self.state.setText("Ouvrez ou créez un projet.")
        elif not has_input:
            self.state.setText("Importez une image à l'étape « Image ».")
        elif self.state.text() in ("Ouvrez ou créez un projet.", "Importez une image à l'étape « Image »."):
            self.state.setText("Prêt.")

    def _test(self) -> None:
        be = self.current_backend()
        self.diag.clear()
        self.diag.setVisible(True)
        self.diag.addItem("Test en cours…")
        url = self.ctx.cfg.comfyui_url

        def work(task: Task):
            client = ComfyClient(url)
            try:
                return be.validate_environment({"comfy": client})
            finally:
                client.close()

        t = Task(work, "test de configuration")
        t.signals.result.connect(self._show_diags)
        t.signals.error.connect(lambda e: show_error(self, e))
        start(t)

    def _show_diags(self, diags) -> None:
        self.diag.clear()
        for d in diags:
            self.diag.addItem(f"{'✔' if d.ok else '✖'} {d.label} : {d.detail}")
        if all(d.ok for d in diags):
            self.diag.addItem("Configuration valide.")

    def _generate(self) -> None:
        ps = self.ctx.project
        if not ps:
            return
        be = self.current_backend()
        st = self.ctx.comfy_status
        if st and st.vram_total_gb and st.vram_total_gb + 0.5 < be.capabilities.minimum_vram_gb:
            if QMessageBox.question(self, "VRAM insuffisante",
                                    f"{be.display_name} recommande {be.capabilities.minimum_vram_gb:g} Go de VRAM ; "
                                    f"votre GPU en a {st.vram_total_gb}. Continuer quand même ?") != QMessageBox.StandardButton.Yes:
                return
        params = self.form.values()
        name = self.run_name.text().strip()
        n = self.tries.value() if be.capabilities.supports_seed else 1
        base_seed = int(params.get("seed", 0))
        # file d'essais : seeds consécutives, même réglages
        self._batch = [{**params, "seed": base_seed + i} if be.capabilities.supports_seed else params
                       for i in range(n)]
        self._batch_runs: list[str] = []
        self._batch_total = n
        self._batch_name = name
        self._batch_labels = []
        self._batch_backend = be.id
        self._opt_origin = None
        self._start_next()

    def _shapes_menu_state(self) -> None:
        from app.ui.views.results_view import run_design_path
        from app.geometry import travail as T
        ps = self.ctx.project
        run = self.ctx.selected_run() if ps else None
        self.act_edit_run.setEnabled(bool(run_design_path(self.ctx, run)))
        self.act_edit_run.setText(f"Modifier la description de {run.run_id} (sans réanalyse)" if run_design_path(
            self.ctx, run) else "Modifier la description du run affiché (aucune description CAO)")
        self.act_resume.setEnabled(bool(ps and T.list_saved(ps)))
        self.act_analyse.setEnabled(bool(ps and (ps.project.prepared_image or ps.project.source_image)))

    def analysis_candidates(self) -> list[tuple[str, object, dict | None, str]]:
        """Images analysables, par la règle de l'étape Image (même mécanisme que le générateur) :
        [(libellé, chemin ou None, lecture, message d'erreur)]."""
        from app.backends.cad_parts import IMAGE_READ, CadPartsBackend
        ps = self.ctx.project
        proj = ps.project
        out = []
        for choice in IMAGE_READ:
            try:
                path, read = CadPartsBackend.planned_input(ps, {"image_read": choice})
            except L3DError as exc:
                out.append((choice, None, None, exc.message))
                continue
            if choice == IMAGE_READ[0]:
                prepared = proj.input_choice == "prepared" and proj.prepared_image and \
                    read["fichier_projet"] == proj.prepared_image
                nature = "preparee" if prepared else "originale"
            else:
                nature = "originale"
            read = {**read, "nature": nature}
            if not path.exists():
                what = "préparation enregistrée" if nature == "preparee" else "photo originale"
                out.append((choice, None, read, f"{what} introuvable : {read['fichier_projet']} (aucune autre image "
                                                 "n'est prise à sa place)"))
                continue
            out.append((choice, path, read, ""))
        return out

    def analyse_photo_dialog(self) -> None:
        from app.geometry import travail as T
        cands = self.analysis_candidates()
        labels = []
        for choice, path, read, err in cands:
            if err:
                labels.append(f"{choice} — indisponible : {err}")
            else:
                labels.append(f"{choice} — {read['fichier_projet']} ({T.NATURES[read['nature']]})")
        ok_labels = [lab for lab, c in zip(labels, cands) if not c[3]]
        if not ok_labels:
            QMessageBox.warning(self, "Formes CAO", "Aucune image analysable :\n" + "\n".join(labels))
            return
        item, ok = QInputDialog.getItem(self, "Analyser la photo sélectionnée",
                                        "Image à analyser (lue une fois, jamais modifiée) — proposition de formes "
                                        "pour la construction CAO seulement :", ok_labels, 0, False)
        if ok and item:
            self.analyse_photo(cands[labels.index(item)][0])

    def analyse_photo(self, choice: str | None = None, modal: bool = True):
        """Analyse l'image choisie (règle de l'étape Image) → nouveau travail CAO → fenêtre « Formes CAO… »."""
        from PySide6.QtCore import Qt
        from PySide6.QtWidgets import QApplication
        from app.backends.cad_parts import IMAGE_READ, image_identity
        from app.geometry import travail as T
        from app.geometry.shape_detection import detect
        from app.ui.widgets.shapes_editor import ShapesEditor
        if self.task is not None or not self.ctx.project:
            return None
        choice = choice or IMAGE_READ[0]
        cand = next(c for c in self.analysis_candidates() if c[0] == choice)
        if cand[3]:
            QMessageBox.warning(self, "Formes CAO", cand[3])
            return None
        path, read = cand[1], cand[2]
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            ident = image_identity(path)
            det = detect(path)
            t = T.from_analysis(path, {**read, **ident}, det)
        except Exception as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Formes CAO", f"Analyse impossible : {exc}")
            return None
        QApplication.restoreOverrideCursor()
        LOG.info("shapes", "analysis", data={"image": read["fichier_projet"], "nature": read["nature"],
                                              "propositions": len(det["propositions"])})
        return self._open_travail_editor(t, None, modal=modal)

    def _open_travail_editor(self, t: dict, path, notes=None, modal: bool = True):
        from app.ui.widgets.shapes_editor import ShapesEditor
        parent_run = t["origine"].get("run_id") if t["origine"]["type"] == "description_run" else None
        dlg = ShapesEditor(self.ctx, None, on_build=lambda doc: self.build_revision(parent_run, doc), parent=self,
                           travail=t, travail_path=path, notes=notes, saved=path is not None)
        if modal:
            dlg.exec()
        else:
            dlg.show()
        return dlg

    def resume_travail_dialog(self) -> None:
        from app.geometry import travail as T
        items = T.list_saved(self.ctx.project)
        if not items:
            return
        labels = [T.describe(t) for _p, t in items]
        item, ok = QInputDialog.getItem(self, "Reprendre un travail CAO", "Travail enregistré (modifiable) :", labels,
                                        0, False)
        if ok and item:
            p, t = items[labels.index(item)]
            self._open_travail_editor(t, p)

    def open_travail(self, path, modal: bool = True):
        from app.geometry import travail as T
        return self._open_travail_editor(T.load(path), path, modal=modal)

    def import_prototype_dialog(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Importer un travail du prototype « Formes simples »",
                                              str(Path.home()), "Travail (*.formes.json)")
        if path:
            self.import_prototype(path)

    def import_prototype(self, path, modal: bool = True):
        """Import explicite : le fichier et son image ne sont que LUS ; l'image est copiée dans le projet."""
        import json
        import shutil
        from pathlib import Path
        from app.core.paths import unique_path
        from app.geometry import travail as T
        ps = self.ctx.project
        try:
            proto = json.loads(Path(path).read_text(encoding="utf-8"))
            proto["_chemin"] = str(path)
            img, sha_ok = T.proto_image_ok(proto)
            rel = None
            if img is not None and sha_ok:
                dst = unique_path(ps.root / "source" / "references" / f"import_formes_{img.name}")
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(img, dst)
                rel = ps.rel(dst)
            t, notes = T.from_prototype(proto, rel, sha_ok)
        except Exception as exc:
            QMessageBox.warning(self, "Formes CAO", f"Import impossible : {exc}")
            return None
        return self._open_travail_editor(t, None, notes=notes, modal=modal)

    def open_shapes_editor(self, run_id: str, modal: bool = True):
        """Fenêtre « Formes CAO… » sur le cad_design.json d'un run ; rien n'est écrit avant « Construire »."""
        from app.ui.views.results_view import run_design_path
        from app.ui.widgets.shapes_editor import ShapesEditor
        ps = self.ctx.project
        run = ps.project.run(run_id) if ps else None
        if not run or not run_design_path(self.ctx, run) or self.task is not None:
            return None
        dlg = ShapesEditor(self.ctx, run, on_build=lambda doc: self.build_revision(run_id, doc), parent=self)
        if modal:
            dlg.exec()
        else:
            dlg.show()
        return dlg

    def build_revision(self, parent_run_id: str | None, doc: dict) -> str | None:
        """Description issue de « Formes CAO… » : enregistrée (jamais d'écrasement), puis construite dans un nouveau
        run (lié au run parent s'il y en a un) ; la description est recopiée dans ce run, même s'il échoue.
        Renvoie le chemin (relatif au projet) de la description enregistrée."""
        from app.geometry import design as D
        ps = self.ctx.project
        parent = ps.project.run(parent_run_id) if ps and parent_run_id else None
        if not ps or (parent_run_id and not parent) or self.task is not None:
            return None
        stamp = time.strftime("%Y%m%d_%H%M%S")
        tag = parent_run_id or f"travail_{(doc.get('travail') or {}).get('travail_id', 'x')}"
        path = D.save_design(doc, ps.root / "metadata" / "cad_revisions" /
                             f"{doc['design_id'][:8]}_r{doc['revision']}_{tag}_{stamp}.json")
        if parent is not None:
            params = {k: v for k, v in parent.params.items() if k not in ("force_build", "replay_design", "replay_of")}
        else:
            params = self.ctx.registry.get("cad_parts").default_params()
        if self.backend.currentData() == "cad_parts":      # arrondi des arêtes : valeur affichée dans le panneau
            shown = self.form.values().get("edge_round_pct")
            if shown is not None:
                params["edge_round_pct"] = float(shown)
        if doc.get("travail"):
            params["travail_cao"] = doc["travail"]["travail_id"]
        self.backend.setCurrentIndex(self.backend.findData("cad_parts"))
        self._batch = [{**params, "replay_design": ps.rel(path), "replay_of": parent_run_id}]
        self._batch_labels, self._batch_runs, self._batch_total = [], [], 1
        self._batch_name = f"rev{doc['revision']}_{parent_run_id}" if parent_run_id else f"formes_r{doc['revision']}"
        self._batch_backend = "cad_parts"
        self._opt_origin = None
        what = f"de {parent_run_id}" if parent_run_id else "du travail CAO"
        self.state.setText(f"<b>Construction de la révision {doc['revision']}</b> {what} "
                           "(depuis la description enregistrée, sans relire l'image).")
        self._start_next()
        return ps.rel(path)

    def replay_design(self, run_id: str) -> None:
        """Rejoue la description CAO (cad_design.json) d'un run : nouveau run lié, image ni relue ni analysée."""
        ps = self.ctx.project
        run = ps.project.run(run_id) if ps else None
        if not run or self.task is not None:
            return
        path = ps.abs(run.run_dir) / "cad" / "cad_design.json"
        if not path.exists():
            return
        params = {k: v for k, v in run.params.items() if k not in ("force_build", "replay_design", "replay_of")}
        self.backend.setCurrentIndex(self.backend.findData("cad_parts"))
        self._batch = [{**params, "replay_design": ps.rel(path), "replay_of": run_id}]
        self._batch_labels = []
        self._batch_runs = []
        self._batch_total = 1
        self._batch_name = f"rejeu_{run_id}"
        self._batch_backend = "cad_parts"
        self._opt_origin = None
        self.state.setText(f"<b>Reconstruction depuis la description de {run_id}</b> (sans réanalyse de l'image).")
        self._start_next()

    def optimize(self, run_id: str, candidates: list, budget_label: str) -> None:
        """Bouton « Essayer des variantes… » : essaie les variantes prévues (runs versionnés), puis classe-les avec le run
        d'origine (services/optimize.py) et sélectionne le meilleur."""
        ps = self.ctx.project
        run = ps.project.run(run_id) if ps else None
        if not run or not candidates or self.task is not None:
            return
        idx = self.backend.findData(run.backend_id)
        if idx >= 0:
            self.backend.setCurrentIndex(idx)
        self._batch = [c.params for c in candidates]
        self._batch_labels = [c.label for c in candidates]
        self._batch_runs = []
        self._batch_total = len(candidates)
        self._batch_name = f"opt_{run_id}"
        self._batch_backend = run.backend_id
        self._opt_origin = run_id
        self._opt_budget = budget_label
        self.state.setText(f"<b>Variantes de {run_id}</b> ({budget_label}) — {len(candidates)} variante(s).")
        self._start_next()

    def _start_next(self) -> None:
        ps = self.ctx.project
        be = self.ctx.registry.get(getattr(self, "_batch_backend", None) or self.backend.currentData())
        params = self._batch.pop(0)
        self._last_params = params
        k = self._batch_total - len(self._batch)
        labels = getattr(self, "_batch_labels", [])
        label = labels[k - 1] if len(labels) >= k else ""
        name = (f"{self._batch_name}_{k}" if self._batch_name and self._batch_total > 1 else self._batch_name)
        svc = GenerationService(ps, self.ctx.cfg)
        self._svc = svc   # svc.tracker : avancement lu toutes les 250 ms par _tick

        def work(task: Task):
            return svc.generate(be, params, name, task.cancel,
                                on_state=lambda run, s, m: task.signals.progress.emit(s, m))

        self.task = Task(work, "génération")
        self.task.signals.progress.connect(self._on_progress)
        self.task.signals.result.connect(self._on_done)
        self.task.signals.error.connect(self._on_error)
        self.task.signals.finished.connect(self._on_finished)
        self.t0 = time.monotonic()
        self.progress.setValue(0)
        self.progress.setFormat("0 %")
        self.stage.setText("Préparation…")
        self._batch_label = (f"{'Variante' if self._opt_origin else 'Essai'} {k}/{self._batch_total}"
                             f"{' (' + label + ')' if label else ''} · " if self._batch_total > 1 or label else "")
        self.timer.start()
        self.ctx.set_busy(True)
        start(self.task)
        self._sync()

    def _cancel(self) -> None:
        self._batch = []   # annule aussi les essais suivants
        if self.task:
            self.task.cancel.set()
            self.state.setText("Annulation demandée…")

    def _tick(self) -> None:
        elapsed = fmt_duration(time.monotonic() - self.t0)
        tracker = getattr(self, "_svc", None) and self._svc.tracker
        if tracker is None:
            self.progress.setFormat(f"{elapsed}")
            return
        pct, label, remaining = tracker.snapshot()
        self.progress.setValue(int(pct * 10))
        self.progress.setFormat(f"{pct:.0f} %")
        eta = f" · reste ≈ {fmt_duration(remaining)}" if remaining is not None else ""
        self.stage.setText(f"{getattr(self, '_batch_label', '')}Étape : <b>{label}</b> · écoulé {elapsed}{eta}")

    def _on_progress(self, state: str, message: str) -> None:
        self.state.setText(f"<b>{STATE_LABELS.get(state, state)}</b> — {message}")
        if state in ("COMPLETED", "FAILED", "CANCELLED", "POSTPROCESSING", "COLLECTING_OUTPUTS"):
            self.ctx.runsChanged.emit()

    def _on_done(self, run) -> None:
        self.state.setText(f"<b>Terminé</b> — {run.run_name} en {fmt_duration(run.duration_s)}.")
        if run_construction_status(self.ctx, run) == "partiel":   # terminé mais incomplet : jamais « conforme »
            self.state.setText(self.state.text() + "<br><span style='color:#F0C75E'>⚠ Résultat partiel : des "
                               "opérations CAO n'ont pas abouti (voir l'infobulle du run).</span>")
        self.stage.setText("")
        self._batch_runs.append(run.run_id)
        self.ctx.runsChanged.emit()
        self.ctx.select_run(run.run_id)

    def _rank_batch(self) -> None:
        """Plusieurs essais / optimisation : juge chiffré (silhouette, propreté), meilleur sélectionné."""
        ps = self.ctx.project
        origin = getattr(self, "_opt_origin", None)
        ids = ([origin] if origin else []) + list(self._batch_runs)
        if not ps or len(ids) < 2:
            if origin:
                self.state.setText(f"<b>Variantes de {origin}</b> — aucune variante n'a abouti.")
            return
        labels = dict(zip(self._batch_runs, getattr(self, "_batch_labels", [])))
        if origin:
            labels[origin] = "origine"
        entries = []
        for rid in ids:
            run = ps.project.run(rid)
            if run and run.status == "COMPLETED" and run.raw_output:
                entries.append({"run_id": rid, "label": labels.get(rid, ""), "glb": ps.abs(run.raw_output),
                                "report": self.ctx.mesh_report(run) or {}})
        self.state.setText(self.state.text() + "<br>Classement des résultats…")

        def work(task: Task):
            for e in entries:
                e["measures"] = optimize.measures(e.pop("glb"), e.pop("report"))
            return optimize.rank(entries)

        t = Task(work, "classement")
        t.signals.result.connect(lambda ranked: self._show_ranking(ranked, origin))
        t.signals.error.connect(lambda e: show_error(self, e, "Classement"))
        start(t)

    def _show_ranking(self, ranked: list, origin: str | None) -> None:
        ps = self.ctx.project
        if not ps or not ranked:
            return
        best = ranked[0]["run_id"]
        for r in ps.project.runs:
            if r.run_id in {e["run_id"] for e in ranked}:
                r.accepted = r.run_id == best
        ps.save()
        if origin:
            from app.core.paths import atomic_write_json
            from app.domain.project import now_iso
            atomic_write_json(ps.root / "metadata" / f"optimisation_{origin}.json",
                              {"origin": origin, "budget": getattr(self, "_opt_budget", ""), "date": now_iso(),
                               "weights": optimize.WEIGHTS, "ranking": ranked})
        rows = "".join(
            f"<tr><td>{'★ ' if e['run_id'] == best else ''}{e['run_id']}</td><td>{e['label']}</td>"
            f"<td align='right'><b>{e['score']['total']:.0f}</b></td><td align='right'>{e['score']['silhouette']:.0f}</td>"
            f"<td align='right'>{e['score']['proprete']:.0f}</td><td align='right'>{e['score']['aretes_vives']:.0f} %</td></tr>"
            for e in ranked)
        head = (f"<b>Meilleur : {best}</b>" + (" — le run d'origine reste le meilleur." if best == origin else
                                                 " (★ sélectionné ; « Comparer A/B » pour le voir à côté de l'origine)."))
        self.state.setText(f"{head}<table cellspacing='6'><tr><th align='left'>Run</th><th align='left'>Variante</th>"
                           f"<th>Score</th><th>Silhouette</th><th>Propreté</th><th>Arêtes vives</th></tr>{rows}</table>")
        self._opt_origin = None
        self.ctx.select_run(best)        # avant le rafraîchissement : l'étagère surligne le meilleur
        self.ctx.runsChanged.emit()
        QTimer.singleShot(150, self._reveal_state)   # après la mise en page du tableau

    def _reveal_state(self) -> None:
        """Fait défiler le panneau latéral jusqu'au classement."""
        self.panel.scroll.ensureWidgetVisible(self.state)

    def _on_error(self, err: L3DError) -> None:
        self.ctx.runsChanged.emit()
        be = self.current_backend()
        if err.category == "OUT_OF_VRAM" and getattr(self, "_last_params", None):
            lighter = be.fallback_params(self._last_params, f"{err.message} {err.original}")
            if lighter:
                changed = {k: v for k, v in lighter.items() if self._last_params.get(k) != v}
                self.state.setText(f"<b>Mémoire vidéo insuffisante</b> — nouvel essai avec réglages allégés : {changed}")
                self._batch.insert(0, lighter)
                self._retrying = True
                return
        if err.category == "COMPLEXITY_LIMIT" and getattr(self, "_last_params", None) is not None \
                and not self._last_params.get("force_build"):
            if self._confirm_complexity(err):
                LOG.warning("generation_view", "cad_complexity_override_chosen",
                            data={"backend": be.id, "message": err.message})
                self.state.setText("<b>Construction lancée malgré la limite de complexité</b> (choix explicite, "
                                   "ce run seulement).")
                self._batch.insert(0, {**self._last_params, "force_build": True})
                self._retrying = True
                return
            self.state.setText(f"<b>Arrêté avant la construction</b> — {err.message}")
            return
        if getattr(self, "_opt_origin", None) and err.category != "CANCELLED" and self._batch:
            self.state.setText(f"<b>Variante en échec</b> — {err.message} · variante suivante…")
            self._retrying = True   # continuer le lot
            return
        self.state.setText(f"<b>{'Annulé' if err.category == 'CANCELLED' else 'Échec'}</b> — {err.message}")
        show_error(self, err, "Génération")

    def _confirm_complexity(self, err: L3DError) -> bool:
        """Arrêt de complexité (pièces CAO) : « Construire quand même » pour ce run seulement."""
        box = QMessageBox(QMessageBox.Icon.Warning, "Construction CAO arrêtée",
                          f"{err.message}\n\n{err.cause}\n\nRien n'a été construit.", parent=self)
        go = box.addButton("Construire quand même", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Ne pas construire", QMessageBox.ButtonRole.RejectRole)
        box.setInformativeText("« Construire quand même » s'applique à ce run seulement ; la construction reste "
                               "annulable. Le choix est enregistré dans le run et dans le journal.")
        box.exec()
        return box.clickedButton() is go

    def _on_finished(self) -> None:
        self.timer.stop()
        ok = self.state.text().startswith("<b>Terminé") or getattr(self, "_retrying", False)
        self._retrying = False
        self.progress.setValue(1000 if ok else self.progress.value())
        self.progress.setFormat("100 %" if ok else self.progress.format())
        self.task = None
        if ok and getattr(self, "_batch", []):
            self._start_next()          # essai suivant (modèles déjà chargés)
            return
        self.ctx.set_busy(False)
        if (ok and getattr(self, "_batch_total", 1) > 1) or getattr(self, "_opt_origin", None):
            self._rank_batch()
        self._sync()
