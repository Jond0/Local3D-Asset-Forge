"""Étape 4 — Post-traitement Blender headless versionné (.blend autonome + GLB nettoyé + aperçu).

En-tête : run, version, RAW / CLEAN affiché, statut, source. Trois onglets : Inspecter (constat du RAW),
Traiter (profil, opérations ; sortie et traitements avancés repliés, valeurs inchangées), Comparer et valider.
Chaque onglet garde son action principale dans une barre fixe."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                               QGridLayout, QGroupBox, QSpinBox, QTabWidget,
                               QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
                               QPushButton, QRadioButton, QVBoxLayout, QWidget)

from app.core.errors import L3DError
from app.core.formatting import fmt_duration
from app.integrations.blender.runner import open_blend
from app.services.blender_service import BlenderService, load_profiles
from app.services.pieces_service import PiecesService
from app.ui.context import AppContext
from app.ui.widgets.action_panel import ActionPanel
from app.ui.widgets.collapsible import CollapsibleSection
from app.ui.widgets.status_badge import StatusBadge
from app.ui.widgets.error_dialog import show_error
from app.workers.tasks import Task, start


STATUS_FR = {"COMPLETED": "terminé", "FAILED": "échec", "CANCELLED": "annulé", "RUNNING": "en cours",
             "QUEUED": "en file"}


class BlenderView(QWidget):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__()
        self.ctx = ctx
        self.task: Task | None = None
        self.profiles = load_profiles()
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)
        head = QWidget()
        hl = QVBoxLayout(head)
        hl.setContentsMargins(2, 0, 2, 2)
        hl.setSpacing(2)
        self.run_label = QLabel("")
        self.run_label.setWordWrap(True)
        hl.addWidget(self.run_label)
        vrow = QHBoxLayout()
        self.version_label = QLabel("")
        self.version_label.setWordWrap(True)
        self.version_badge = StatusBadge("none", "aucune version")
        vrow.addWidget(self.version_label, 1)
        vrow.addWidget(self.version_badge, 0, Qt.AlignmentFlag.AlignTop)
        hl.addLayout(vrow)
        self.shown_label = QLabel("Viewer : RAW")
        self.shown_label.setProperty("muted", True)
        hl.addWidget(self.shown_label)
        self.version_warn = QLabel("")     # « défauts introduits » : jamais replié
        self.version_warn.setWordWrap(True)
        self.version_warn.setStyleSheet("color:#F0C75E")
        self.version_warn.hide()
        hl.addWidget(self.version_warn)
        self.blender_label = QLabel("")
        self.blender_label.setProperty("muted", True)
        self.blender_label.setWordWrap(True)
        hl.addWidget(self.blender_label)
        outer.addWidget(head)
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        outer.addWidget(self.tabs, 1)

        def page():
            w = QWidget()
            pl = QVBoxLayout(w)
            pl.setContentsMargins(0, 4, 4, 0)
            pl.setSpacing(6)
            return w, pl
        inspect_w, inspect_lay = page()
        treat_w, lay = page()          # « lay » : contenu de l'onglet Traiter (ordre de construction conservé)
        compare_w, cmp_lay = page()
        self.diag = QLabel("")
        self.diag.setWordWrap(True)
        self.diag.setStyleSheet("padding:6px; border-radius:4px; background:#2E2A1E; border:1px solid #5A4A24; color:#F0D9A8")
        self.diag.hide()
        inspect_lay.addWidget(self.diag)
        self.inspect_note = QLabel("")
        self.inspect_note.setWordWrap(True)
        inspect_lay.addWidget(self.inspect_note)

        box = QGroupBox("Profil")
        f = QFormLayout(box)
        f.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.sec_output = CollapsibleSection("Sortie", key="blender_output", expanded=False,
                                             summary=".blend autonome, échelle, sol, ouvrir après")
        out_holder = QWidget()
        fo = QFormLayout(out_holder)
        fo.setContentsMargins(0, 0, 0, 0)
        fo.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        self.sec_output.add(out_holder)
        self.profile = QComboBox()
        for pid, p in self.profiles.items():
            self.profile.addItem(p["label"], pid)
        self.profile.setCurrentIndex(max(0, self.profile.findData("standard")))  # profil par défaut : Standard
        self.profile.currentIndexChanged.connect(self._profile_changed)
        self.reco = QLabel("")
        self.reco.setProperty("muted", True)
        self.desc = QLabel("")
        self.desc.setWordWrap(True)
        self.warn = QLabel("")
        self.warn.setWordWrap(True)
        self.warn.setStyleSheet("color:#F0C75E")
        f.addRow("Profil :", self.profile)
        f.addRow("", self.reco)
        f.addRow("", self.desc)
        f.addRow("", self.warn)
        modes = QVBoxLayout()
        self.mode = QButtonGroup(self)
        for key, label in (("full", "Créer un .blend autonome (nettoyage + matériau Cycles/Eevee + aperçu)"),
                           ("cleanup_only", "Exécuter seulement le nettoyage (sans matériau ni aperçu)")):
            rb = QRadioButton(label)
            rb.setProperty("key", key)
            rb.setChecked(key == "full")
            self.mode.addButton(rb)
            modes.addWidget(rb)
        fo.addRow("Mode :", modes)
        self.scale = QDoubleSpinBox()
        self.scale.setRange(0.01, 100.0)
        self.scale.setValue(1.0)
        self.scale.setSuffix(" m (plus grande dimension)")
        fo.addRow("Échelle cible :", self.scale)
        self.ground = QCheckBox("Plan de sol dans la scène d'aperçu")
        fo.addRow("", self.ground)
        self.open_after = QCheckBox("Ouvrir le .blend dans Blender après traitement")
        self.open_after.setChecked(ctx.cfg.open_blender_after_processing)
        fo.addRow("", self.open_after)
        lay.addWidget(box)

        self.cons_box = QGroupBox("Opérations de ce profil")
        cb = QVBoxLayout(self.cons_box)
        self.cons_loose = QCheckBox("Supprimer la géométrie sans faces")
        self.cons_merge = QCheckBox("Fusionner les sommets proches (explicite)")
        self.cons_merge.setToolTip("⚠ Peut souder des surfaces distinctes qui se touchent et créer des bords ouverts ou "
                                   "des arêtes à plus de deux faces (constaté sur une cassette générée). Gardée même si "
                                   "elle crée des défauts, signalée, jamais validée automatiquement.")
        self.cons_dissolve = QCheckBox("Dissoudre les éléments dégénérés (explicite)")
        self.cons_dissolve.setToolTip("⚠ Modifie la topologie autour des faces d'aire quasi nulle ; signalée si elle "
                                      "crée des défauts.")
        self.cons_reorient = QCheckBox("Réorienter les faces (explicite)")
        self.cons_reorient.setToolTip("Retourne des faces (aucun sommet déplacé). Sur une cassette générée : 3 446 faces "
                                      "retournées ; effet à juger sur les aperçus de contrôle.")
        self.cons_loose.setToolTip("Arêtes et sommets isolés, sans face (aucune face touchée). Activée par défaut ; "
                                   "annulée si elle créait un défaut.")
        self.cons_merge.setToolTip("Tolérance 1e-6 × plus grande dimension (repère de présentation). "
                                   + self.cons_merge.toolTip())
        for w in (self.cons_loose, self.cons_merge, self.cons_dissolve, self.cons_reorient):
            cb.addWidget(w)
        lay.addWidget(self.cons_box)
        lay.addWidget(self.sec_output)
        self.sec_advanced = CollapsibleSection("Traitements avancés", key="blender_advanced", expanded=False,
                                               summary="budget, réparation, remaillage, UV, cuisson, projection")
        adv_holder = QWidget()
        adv_lay = QVBoxLayout(adv_holder)
        adv_lay.setContentsMargins(0, 0, 0, 0)
        self.sec_advanced.add(adv_holder)

        bud = QGroupBox("Budget de polygones (les polygones vont là où il y a du détail)")
        bf = QFormLayout(bud)
        self.budget_method = QComboBox()
        self.budget_method.addItem("Adaptatif (QEM) — fidèle, triangles", "adaptive")
        self.budget_method.addItem("Voxel fermé + adaptatif — étanche (impression 3D)", "voxel_adaptive")
        self.budget_method.addItem("Quads (QuadriFlow) — topologie propre (jeu, animation)", "quad")
        self.budget_method.addItem("Aucun budget (réglages manuels ci-dessous)", "none")
        self.budget = QSpinBox()
        self.budget.setRange(1000, 10_000_000)
        self.budget.setSingleStep(10000)
        self.budget.setSuffix(" triangles")
        self.budget.setGroupSeparatorShown(True)
        self.use_hd = QCheckBox("Partir du maillage HD (le plus détaillé) quand il existe")
        bf.addRow("Méthode :", self.budget_method)
        bf.addRow("Budget :", self.budget)
        bf.addRow("", self.use_hd)
        self.budget_method.currentIndexChanged.connect(self._mesh_widgets)
        adv_lay.addWidget(bud)

        mesh = QGroupBox("Réparation, maillage, UV et textures (copies RAW / CLEAN conservées dans le .blend)")
        m = QFormLayout(mesh)
        self.repair = QCheckBox("Réparation légère : fusion par distance, éléments isolés, faces dégénérées, normales vers l'extérieur")
        self.cut_nm = QCheckBox("Découper les lambeaux non-manifold (surfaces doubles) puis reboucher")
        self.preserve = QCheckBox("Préserver couleurs et UV d'origine (interdit le remaillage)")
        self.preserve.setToolTip("Le remaillage reconstruit la géométrie : UV et couleurs de sommets sont perdues. "
                                 "Décochez pour remailler : les couleurs seront reprojetées (transfert ou cuisson).")
        self.decimate = QCheckBox("Décimer")
        self.decimate_target = QSpinBox()
        self.decimate_target.setRange(1000, 5_000_000)
        self.decimate_target.setSingleStep(10000)
        self.decimate_target.setSuffix(" triangles")
        drow = QHBoxLayout()
        drow.addWidget(self.decimate)
        drow.addWidget(self.decimate_target, 1)
        self.upright = QCheckBox("Relief / ornement plat : le redresser face à la caméra (axe le plus mince vers l'avant)")
        m.addRow("", self.upright)
        self.symmetrize = QComboBox()
        self.symmetrize.addItem("Symétrie : non", "none")
        self.symmetrize.addItem("Symétriser — garder la moitié droite (+X)", "x")
        self.symmetrize.addItem("Symétriser — garder la moitié gauche (−X)", "x_neg")
        self.symmetrize.setToolTip("Objet symétrique (vase, chaise, ornement en miroir) : une moitié fiable remplace "
                                   "l'autre. Proposé automatiquement par l'analyse IA de l'image.")
        m.addRow("", self.symmetrize)
        self.flat_back = QCheckBox("Dos plat : couper l'arrière inventé par l'IA et fermer par un plan (redresse l'objet)")
        self.flat_depth = QDoubleSpinBox()
        self.flat_depth.setRange(0.05, 1.0)
        self.flat_depth.setSingleStep(0.05)
        self.flat_depth.setSuffix(" de l'épaisseur depuis l'avant")
        self.flat_depth.setToolTip("Position du plan de coupe : 0,5 = moitié de l'épaisseur ; 1,0 = garde tout.")
        fb = QVBoxLayout()   # colonne : tient dans le panneau latéral
        fb.addWidget(self.flat_back)
        fb.addWidget(self.flat_depth)
        m.addRow("", fb)
        self.flat_back.toggled.connect(self._mesh_widgets)
        m.addRow("", self.repair)
        m.addRow("", self.cut_nm)
        m.addRow("", self.preserve)
        self.remesh = QComboBox()
        self.remesh.addItem("Aucun — garder le maillage IA", "none")
        self.remesh.addItem("Voxel — maillage régulier et étanche (triangles)", "voxel")
        self.remesh.addItem("Quads QuadriFlow — retopologie propre", "quadriflow")
        self.remesh_res = QSpinBox()
        self.remesh_res.setRange(32, 1024)
        self.remesh_res.setSuffix(" voxels (plus grande dim.)")
        self.remesh_res.setToolTip("Finesse du remaillage voxel (aussi utilisé avant QuadriFlow).")
        self.quad_faces = QSpinBox()
        self.quad_faces.setRange(500, 200000)
        self.quad_faces.setSingleStep(1000)
        self.quad_faces.setSuffix(" faces")
        self.fill_holes = QCheckBox("Boucher les trous")
        self.smooth_iter = QSpinBox()
        self.smooth_iter.setRange(0, 20)
        self.smooth_iter.setSuffix(" itérations (modificateur non appliqué)")
        self.uv = QCheckBox("Déplier les UV (Smart UV Project) si absentes ou après remaillage")
        self.bake = QCheckBox("Cuire le relief en textures (normal map, hauteur) depuis le maillage HD")
        self.bake_color = QCheckBox("Cuire aussi la couleur (basecolor.png)")
        self.bake_res = QComboBox()
        for r in (512, 1024, 2048, 4096):
            self.bake_res.addItem(f"{r} px", r)
        self.bake_normal = QCheckBox("Normal map depuis le maillage le plus détaillé (HD, CLEAN ou d'origine)")
        m.addRow("Remaillage :", self.remesh)
        m.addRow("Résolution voxel :", self.remesh_res)
        m.addRow("Cible QuadriFlow :", self.quad_faces)
        m.addRow("", self.fill_holes)
        m.addRow("Lissage :", self.smooth_iter)
        m.addRow("", self.uv)
        m.addRow("", self.bake)
        m.addRow("", self.bake_color)
        m.addRow("Résolution des textures :", self.bake_res)
        m.addRow("", self.bake_normal)
        self.bake_height = QCheckBox("Carte de hauteur (relief fin depuis le maillage HD)")
        self.bake_height.setToolTip("Utilisée en relief d'ombrage (bump) : aucune fissure. Cochez « Displacement réel » "
                                    "pour déformer la géométrie au rendu (UV propres requises).")
        self.true_disp = QCheckBox("Displacement réel")
        self.true_disp.setToolTip("Déforme la surface au rendu (Cycles) avec subdivision. Peut fissurer aux coutures UV : "
                                  "à réserver aux maillages retopologisés (QuadriFlow).")
        self.render_subdiv = QSpinBox()
        self.render_subdiv.setRange(0, 4)
        self.render_subdiv.setPrefix("subdivision au rendu : ")
        hrow = QGridLayout()
        hrow.addWidget(self.bake_height, 0, 0)
        hrow.addWidget(self.true_disp, 0, 1)
        hrow.addWidget(self.render_subdiv, 1, 0, 1, 2)
        self.true_disp.toggled.connect(self._mesh_widgets)
        m.addRow("", hrow)
        self.bake_height.toggled.connect(self._mesh_widgets)
        m.addRow("Densité finale :", drow)
        self.repair.toggled.connect(self._mesh_widgets)
        self.preserve.toggled.connect(self._mesh_widgets)
        self.decimate.toggled.connect(self._mesh_widgets)
        self.remesh.currentIndexChanged.connect(self._mesh_widgets)
        self.bake.toggled.connect(self._mesh_widgets)
        adv_lay.addWidget(mesh)

        proj = QGroupBox("Projection de l'image source sur la face avant (détails nets de la photo)")
        pf = QFormLayout(proj)
        self.project = QCheckBox("Projeter l'image d'entrée sur les faces tournées vers l'avant, puis cuire la couleur")
        self.project.setToolTip("Calée automatiquement sur le contour de l'objet ; ajustez si la photo est décalée "
                                "(comparez avec l'aperçu, puis relancez : chaque essai crée une nouvelle version).")
        def dspin(lo, hi, step, val, suffix=""):
            w = QDoubleSpinBox()
            w.setRange(lo, hi)
            w.setDecimals(3)
            w.setSingleStep(step)
            w.setValue(val)
            w.setSuffix(suffix)
            return w
        self.proj_angle = dspin(5, 89, 5, 60, " ° (couverture)")
        self.proj_ox = dspin(-0.25, 0.25, 0.005, 0.0, " (décalage X)")
        self.proj_oy = dspin(-0.25, 0.25, 0.005, 0.0, " (décalage Y)")
        self.proj_scale = dspin(0.7, 1.3, 0.005, 1.0, " (échelle)")
        self.proj_strength = dspin(0.0, 1.0, 0.05, 1.0, " (intensité)")
        pf.addRow("", self.project)
        pf.addRow("Angle :", self.proj_angle)
        pf.addRow("Alignement :", self.proj_ox)
        pf.addRow("", self.proj_oy)
        pf.addRow("", self.proj_scale)
        pf.addRow("Mélange :", self.proj_strength)
        self.project.toggled.connect(self._mesh_widgets)
        adv_lay.addWidget(proj)
        lay.addWidget(self.sec_advanced)

        self.go = QPushButton("Lancer le traitement")
        self.go.clicked.connect(self._run)
        self.cancel = QPushButton("Annuler")
        self.cancel.setEnabled(False)
        self.cancel.clicked.connect(lambda: self.task and self.task.cancel.set())
        self.next_version = QLabel("")
        self.next_version.setProperty("muted", True)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(2000)
        self.log.setMaximumHeight(140)
        lay.addWidget(self.log)
        lay.addStretch(1)

        cmp_lay.addWidget(QLabel("<b>Versions de ce run</b>"))
        self.procs = QListWidget()
        self.procs.setMaximumHeight(130)
        self.procs.currentItemChanged.connect(lambda *_: self._proc_buttons())
        cmp_lay.addWidget(self.procs)
        prow = QGridLayout()
        self.view_raw = QPushButton("Voir RAW")
        self.view_raw.setToolTip("Le RAW dans le même repère de présentation que le CLEAN (échelle 1 m, posé au sol).")
        self.view_glb = QPushButton("Voir CLEAN")
        self.compare_btn = QPushButton("Comparer RAW / CLEAN")
        self.compare_btn.setToolTip("RAW (A) et CLEAN (B) côte à côte dans le viewer, même caméra, sans mise à "
                                    "l'échelle ni réalignement.")
        self.open_blend = QPushButton("Ouvrir le .blend")
        self.open_preview = QPushButton("Aperçus de contrôle")
        self.open_preview.setToolTip("Rendus RAW et CLEAN : même caméra standard, même lumière, même gris. "
                                     "Ce n'est pas la caméra de la photo de référence.")
        self.open_dir = QPushButton("Dossier du traitement")
        self.validate = QPushButton("Valider pour l'export ✓")
        self.validate.setToolTip("Seules les versions validées peuvent être exportées (étape Exports).")
        self.reject = QPushButton("Rejeter")
        self.reject.setToolTip("La version reste dans l'historique (grisée), aucun fichier n'est supprimé ; "
                               "elle n'est plus exportable. Réhabilitable.")
        self.revert = QPushButton("Revenir à cette version")
        self.revert.setToolTip("Valide cette version et retire la validation des autres (elles restent dans "
                               "l'historique).")
        self.pieces_btn = QPushButton("Séparer en pièces (IA) · Expérimental")
        self.pieces_btn.setToolTip("Expérimental : peut échouer ; vos retours aident. L'IA locale nomme les pièces de l'objet sur la photo (toit, mur, porte…), les "
                                   "repère sur 10 vues du CLEAN puis le découpe : un objet Blender par pièce, rangé "
                                   "par collection. Propositions à vérifier ; aucune face ajoutée ni supprimée.")
        self.open_pieces = QPushButton("Ouvrir les pièces (.blend)")
        self.pieces_sam = QCheckBox("Contours SAM 3.1 (portes plus justes, petites fenêtres parfois perdues)")
        self.pieces_sam.setToolTip("Sans cette case : cadres Qwen seuls (méthode de référence, plus de fenêtres "
                                   "trouvées, parfois une fausse porte). Avec : masques SAM 3.1 en plus.")
        self.pieces_murs = QCheckBox("Murs en grandes faces planes (relief en normal map, poutres gardées)")
        self.pieces_murs.setChecked(True)
        self.pieces_murs.setToolTip("Chaque façade d'un mur devient un seul polygone plat ; le relief des pierres est "
                                    "cuit en normal map, les parties saillantes (poutres, appuis) restent par-dessus. "
                                    "Le mur d'origine reste dans le .blend, masqué (collection « Mur_origine »).")
        self.pieces_state = QLabel("")
        self.pieces_state.setWordWrap(True)
        self.import_btn = QPushButton("Importer un mesh retouché comme nouvelle version…")
        self.import_btn.setToolTip("GLB exporté de Blender après retouche manuelle : copié tel quel dans une nouvelle "
                                   "version, analysé et comparé au RAW. Ni nettoyage, ni simplification, ni "
                                   "renormalisation. Ce n'est pas une synchronisation du document Blender.")
        for i, b in enumerate((self.view_glb, self.compare_btn)):
            prow.addWidget(b, 0, i)
        cmp_lay.addLayout(prow)
        self.details = QLabel("")
        self.details.setWordWrap(True)
        self.details.setTextFormat(Qt.TextFormat.RichText)
        cmp_lay.addWidget(self.details)
        cmp_lay.addWidget(self.pieces_sam)
        cmp_lay.addWidget(self.pieces_murs)
        cmp_lay.addWidget(self.pieces_state)
        self.sec_files = CollapsibleSection("Fichiers et autres actions", key="blender_files", expanded=False,
                                            summary="ouvrir le .blend, aperçus de contrôle, dossier, revenir à "
                                                    "une version, importer un mesh retouché")
        files = QWidget()
        fg = QGridLayout(files)
        fg.setContentsMargins(0, 0, 0, 0)
        for i, b in enumerate((self.open_blend, self.open_preview, self.open_dir, self.revert, self.open_pieces)):
            fg.addWidget(b, i // 2, i % 2)
        fg.addWidget(self.import_btn, 3, 0, 1, 2)
        self.sec_files.add(files)
        cmp_lay.addWidget(self.sec_files)
        cmp_lay.addStretch(1)
        inspect_lay.addStretch(1)

        # ---- pages : contenu défilant + action principale fixe
        inspect_panel = ActionPanel(inspect_w)
        inspect_panel.add_action(self.view_raw)
        inspect_panel.add_stretch()
        treat_panel = ActionPanel(treat_w)
        treat_panel.add_action(self.go, primary=True)
        treat_panel.add_action(self.cancel)
        treat_panel.add_action(self.next_version)
        treat_panel.add_stretch()
        cmp_panel = ActionPanel(compare_w)
        cmp_panel.add_action(self.validate, primary=True)
        cmp_panel.add_action(self.reject)
        cmp_panel.add_action(self.pieces_btn)
        cmp_panel.add_stretch()
        self.tabs.addTab(inspect_panel, "Inspecter")
        self.tabs.addTab(treat_panel, "Traiter")
        self.tabs.addTab(cmp_panel, "Comparer et valider")
        self.tabs.setCurrentIndex(1)
        self.validate.clicked.connect(self._validate)
        self.reject.clicked.connect(self._reject)
        self.revert.clicked.connect(self._revert)
        self.import_btn.clicked.connect(self._import_manual)
        self.pieces_btn.clicked.connect(self._pieces)
        self.open_pieces.clicked.connect(self._open_pieces)
        self.view_raw.clicked.connect(self._view_raw)
        self.compare_btn.clicked.connect(self._compare)
        self.view_glb.clicked.connect(self._view_glb)
        self.open_blend.clicked.connect(self._open_blend)
        self.open_preview.clicked.connect(lambda: self._startfile("preview"))
        self.open_dir.clicked.connect(lambda: self._startfile("dir"))

        ctx.runSelected.connect(lambda _: self._set_shown("RAW (génération)"))
        ctx.viewRequested.connect(lambda _path, label: self._set_shown(label))
        ctx.pairRequested.connect(lambda _a, _b, la, lb: self._set_shown(f"{la} | {lb} (même repère)"))
        ctx.runSelected.connect(lambda _: self.refresh())
        ctx.runsChanged.connect(self.refresh)
        ctx.blenderChanged.connect(lambda _: self.refresh())
        ctx.busyChanged.connect(lambda _: self.refresh())
        self._profile_changed()
        self.refresh()

    def _profile_changed(self) -> None:
        p = self.profiles[self.profile.currentData()]
        if hasattr(self, "cons_box"):
            self.cons_box.setVisible(bool(p.get("conservative_clean")))
            self.cons_loose.setChecked(bool(p.get("conservative_delete_loose", True)))
            self.cons_merge.setChecked(bool(p.get("conservative_merge")))
            self.cons_dissolve.setChecked(bool(p.get("conservative_dissolve")))
            self.cons_reorient.setChecked(bool(p.get("conservative_reorient")))
        self.desc.setText(p["description"])
        self.warn.setText(("⚠ " + p["warning"]) if p.get("warning") else "")
        self.ground.setChecked(bool(p.get("create_ground_plane")))
        if hasattr(self, "remesh"):
            self.budget_method.setCurrentIndex(max(0, self.budget_method.findData(p.get("budget_method", "adaptive") if int(p.get("poly_budget") or 0) > 0 else "none")))
            self.budget.setValue(int(p.get("poly_budget") or 300000))
            self.use_hd.setChecked(bool(p.get("use_hd_source", True)))
            self.bake_color.setChecked(bool(p.get("bake_color")))
            self.symmetrize.setCurrentIndex(max(0, self.symmetrize.findData(p.get("symmetrize", "none"))))
            self.upright.setChecked(bool(p.get("upright_relief")))
            self.flat_back.setChecked(bool(p.get("flat_back")))
            self.flat_depth.setValue(float(p.get("flat_back_depth", 0.6)))
            self.repair.setChecked(bool(p.get("repair")))
            self.cut_nm.setChecked(bool(p.get("cut_non_manifold")))
            self.preserve.setChecked(bool(p.get("preserve_attributes")))
            self.decimate.setChecked(bool(p.get("decimation_enabled")))
            self.decimate_target.setValue(int(p.get("decimation_target_triangles") or 150000))
            self.remesh.setCurrentIndex(max(0, self.remesh.findData(p.get("remesh_mode", "none"))))
            self.remesh_res.setValue(int(p.get("remesh_resolution", 200)))
            self.quad_faces.setValue(int(p.get("quad_target_faces", 8000)))
            self.fill_holes.setChecked(bool(p.get("fill_holes")))
            self.smooth_iter.setValue(int(p.get("smooth_iterations", 0)))
            self.uv.setChecked(bool(p.get("uv_unwrap")))
            self.bake.setChecked(bool(p.get("bake_textures")))
            self.bake_res.setCurrentIndex(max(0, self.bake_res.findData(int(p.get("bake_resolution", 2048)))))
            self.bake_normal.setChecked(bool(p.get("bake_normal", True)))
            self.bake_height.setChecked(bool(p.get("bake_height")))
            self.true_disp.setChecked(bool(p.get("true_displacement")))
            self.project.setChecked(bool(p.get("project_source")))
            self.proj_angle.setValue(float(p.get("proj_angle", 60)))
            self.proj_ox.setValue(float(p.get("proj_offset_x", 0)))
            self.proj_oy.setValue(float(p.get("proj_offset_y", 0)))
            self.proj_scale.setValue(float(p.get("proj_scale", 1)))
            self.proj_strength.setValue(float(p.get("proj_strength", 1)))
            self.render_subdiv.setValue(int(p.get("render_subdiv", 2)))
            self._mesh_widgets()

    def _mesh_widgets(self) -> None:
        if not hasattr(self, "proj_strength"):   # appelé pendant la construction
            return
        has_budget = self.budget_method.currentData() != "none"
        self.budget.setEnabled(has_budget)
        self.use_hd.setEnabled(has_budget)
        # le budget pilote le remaillage et la décimation : réglages manuels grisés
        for w in (self.remesh, self.remesh_res, self.quad_faces, self.decimate, self.decimate_target):
            w.setEnabled(not has_budget)
        if has_budget and self.budget_method.currentData() == "voxel_adaptive":
            self.remesh_res.setEnabled(True)
        self.bake_color.setEnabled(self.bake.isChecked())
        for w in (self.proj_angle, self.proj_ox, self.proj_oy, self.proj_scale, self.proj_strength):
            w.setEnabled(self.project.isChecked())
        self.flat_depth.setEnabled(self.flat_back.isChecked())
        self.cut_nm.setEnabled(self.repair.isChecked())
        self.remesh.setEnabled(not self.preserve.isChecked())
        if self.preserve.isChecked() and self.remesh.currentData() != "none":
            self.remesh.setCurrentIndex(0)
        self.decimate_target.setEnabled(self.decimate.isChecked())
        mode = self.remesh.currentData()
        self.remesh_res.setEnabled(mode != "none")
        self.quad_faces.setEnabled(mode == "quadriflow")
        self.bake_res.setEnabled(self.bake.isChecked())
        self.bake_normal.setEnabled(self.bake.isChecked())
        self.bake_height.setEnabled(self.bake.isChecked())
        self.true_disp.setEnabled(self.bake.isChecked() and self.bake_height.isChecked())
        self.render_subdiv.setEnabled(self.true_disp.isEnabled() and self.true_disp.isChecked())

    def apply_preset(self, profile_id: str, mesh: dict) -> None:
        idx = self.profile.findData(profile_id)
        if idx >= 0:
            self.profile.setCurrentIndex(idx)
        self._profile_changed()
        p = {**self.profiles.get(profile_id, {}), **mesh}
        self.budget_method.setCurrentIndex(max(0, self.budget_method.findData(p.get("budget_method", "adaptive") if int(p.get("poly_budget") or 0) > 0 else "none")))
        self.budget.setValue(int(p.get("poly_budget") or 300000))
        self.use_hd.setChecked(bool(p.get("use_hd_source", True)))
        self.bake_color.setChecked(bool(p.get("bake_color")))
        self.symmetrize.setCurrentIndex(max(0, self.symmetrize.findData(p.get("symmetrize", "none"))))
        self.upright.setChecked(bool(p.get("upright_relief")))
        self.flat_back.setChecked(bool(p.get("flat_back")))
        self.flat_depth.setValue(float(p.get("flat_back_depth", 0.6)))
        self.repair.setChecked(bool(p.get("repair")))
        self.cut_nm.setChecked(bool(p.get("cut_non_manifold")))
        self.preserve.setChecked(bool(p.get("preserve_attributes")))
        self.decimate.setChecked(bool(p.get("decimation_enabled")))
        self.decimate_target.setValue(int(p.get("decimation_target_triangles") or 150000))
        self.remesh.setCurrentIndex(max(0, self.remesh.findData(p.get("remesh_mode", "none"))))
        self.remesh_res.setValue(int(p.get("remesh_resolution", 200)))
        self.quad_faces.setValue(int(p.get("quad_target_faces", 8000)))
        self.fill_holes.setChecked(bool(p.get("fill_holes")))
        self.smooth_iter.setValue(int(p.get("smooth_iterations", 0)))
        self.uv.setChecked(bool(p.get("uv_unwrap")))
        self.bake.setChecked(bool(p.get("bake_textures")))
        self.bake_res.setCurrentIndex(max(0, self.bake_res.findData(int(p.get("bake_resolution", 2048)))))
        self.bake_normal.setChecked(bool(p.get("bake_normal", True)))
        self.project.setChecked(bool(p.get("project_source")))
        self.proj_angle.setValue(float(p.get("proj_angle", 60)))
        self.proj_ox.setValue(float(p.get("proj_offset_x", 0)))
        self.proj_oy.setValue(float(p.get("proj_offset_y", 0)))
        self.proj_scale.setValue(float(p.get("proj_scale", 1)))
        self.proj_strength.setValue(float(p.get("proj_strength", 1)))
        self.bake_height.setChecked(bool(p.get("bake_height")))
        self.true_disp.setChecked(bool(p.get("true_displacement")))
        self.render_subdiv.setValue(int(p.get("render_subdiv", 2)))
        self._mesh_widgets()

    def capture_preset(self) -> tuple[str, dict]:
        return self.profile.currentData(), self.mesh_overrides()

    def preset_values(self, profile_id: str, mesh: dict) -> dict:
        """Valeurs que donnerait apply_preset(profile_id, mesh), calculées SANS toucher aux champs (aperçu d'un
        pré-réglage). Mêmes règles qu'apply_preset / _profile_changed / _mesh_widgets ; vérifié par un test."""
        prof = self.profiles.get(profile_id) or self.profiles[self.profile.currentData()]
        p = {**prof, **mesh}

        def pick(combo, value):
            return value if combo.findData(value) >= 0 else combo.itemData(0)
        has_budget = int(p.get("poly_budget") or 0) > 0
        method = pick(self.budget_method, p.get("budget_method", "adaptive") if has_budget else "none")
        remesh = pick(self.remesh, p.get("remesh_mode", "none"))
        preserve = bool(p.get("preserve_attributes"))
        if preserve and remesh != "none":
            remesh = "none"
        budget = int(p.get("poly_budget") or 300000)
        out = {"conservative_delete_loose": bool(prof.get("conservative_delete_loose", True)),
               "conservative_merge": bool(prof.get("conservative_merge")),
               "conservative_dissolve": bool(prof.get("conservative_dissolve")),
               "conservative_reorient": bool(prof.get("conservative_reorient")),
               "symmetrize": pick(self.symmetrize, p.get("symmetrize", "none")),
               "poly_budget": budget if method != "none" else 0, "budget_method": method,
               "use_hd_source": bool(p.get("use_hd_source", True)), "bake_color": bool(p.get("bake_color")),
               "true_displacement": bool(p.get("true_displacement")), "project_source": bool(p.get("project_source")),
               "proj_angle": float(p.get("proj_angle", 60)), "proj_offset_x": float(p.get("proj_offset_x", 0)),
               "proj_offset_y": float(p.get("proj_offset_y", 0)), "proj_scale": float(p.get("proj_scale", 1)),
               "proj_strength": float(p.get("proj_strength", 1)), "bake_height": bool(p.get("bake_height")),
               "render_subdiv": int(p.get("render_subdiv", 2)), "flat_back": bool(p.get("flat_back")),
               "flat_back_depth": float(p.get("flat_back_depth", 0.6)), "upright_relief": bool(p.get("upright_relief")),
               "repair": bool(p.get("repair")), "cut_non_manifold": bool(p.get("cut_non_manifold")),
               "preserve_attributes": preserve, "decimation_enabled": bool(p.get("decimation_enabled")),
               "decimation_target_triangles": int(p.get("decimation_target_triangles") or 150000),
               "remesh_mode": remesh, "remesh_resolution": int(p.get("remesh_resolution", 200)),
               "quad_target_faces": int(p.get("quad_target_faces", 8000)), "fill_holes": bool(p.get("fill_holes")),
               "smooth_iterations": int(p.get("smooth_iterations", 0)), "uv_unwrap": bool(p.get("uv_unwrap")),
               "bake_textures": bool(p.get("bake_textures")),
               "bake_resolution": pick(self.bake_res, int(p.get("bake_resolution", 2048))),
               "bake_normal": bool(p.get("bake_normal", True))}
        return out

    def mesh_overrides(self) -> dict:
        return {"conservative_delete_loose": self.cons_loose.isChecked(),
                "conservative_merge": self.cons_merge.isChecked(),
                "conservative_dissolve": self.cons_dissolve.isChecked(),
                "conservative_reorient": self.cons_reorient.isChecked(),
                "symmetrize": self.symmetrize.currentData(), "poly_budget": self.budget.value() if self.budget_method.currentData() != "none" else 0,
                "budget_method": self.budget_method.currentData(), "use_hd_source": self.use_hd.isChecked(),
                "bake_color": self.bake_color.isChecked(),
                "true_displacement": self.true_disp.isChecked(), "project_source": self.project.isChecked(), "proj_angle": self.proj_angle.value(),
                "proj_offset_x": self.proj_ox.value(), "proj_offset_y": self.proj_oy.value(),
                "proj_scale": self.proj_scale.value(), "proj_strength": self.proj_strength.value(),
                "bake_height": self.bake_height.isChecked(), "render_subdiv": self.render_subdiv.value(),
                "flat_back": self.flat_back.isChecked(), "flat_back_depth": self.flat_depth.value(),
                "upright_relief": self.upright.isChecked(), "repair": self.repair.isChecked(), "cut_non_manifold": self.cut_nm.isChecked(),
                "preserve_attributes": self.preserve.isChecked(), "decimation_enabled": self.decimate.isChecked(),
                "decimation_target_triangles": self.decimate_target.value(),
                "remesh_mode": self.remesh.currentData(), "remesh_resolution": self.remesh_res.value(),
                "quad_target_faces": self.quad_faces.value(), "fill_holes": self.fill_holes.isChecked(),
                "smooth_iterations": self.smooth_iter.value(), "uv_unwrap": self.uv.isChecked(),
                "bake_textures": self.bake.isChecked(), "bake_resolution": self.bake_res.currentData(),
                "bake_normal": self.bake_normal.isChecked()}

    def _proc(self):
        run = self.ctx.selected_run()
        it = self.procs.currentItem()
        if not run or not it:
            return None
        return next((p for p in run.processings if p.version == it.data(256)), None)

    def refresh(self) -> None:
        b = self.ctx.blender
        self.blender_label.setText(f"Blender : <b>{b.version_string}</b> — {b.executable}" if b else
                                   "<span style='color:#F28B82'>Blender 5.2+ non détecté — voir Paramètres.</span>")
        run = self.ctx.selected_run()
        ok_run = bool(run and run.raw_output and run.status == "COMPLETED")
        if run:
            be = self.ctx.registry.get(run.backend_id) if run.backend_id in [x.id for x in self.ctx.registry.all()] else None
            reco = be.get_recommended_postprocess_profile() if be else "standard"
            default = "standard"   # profil sélectionné quand on change de run ; le choix de l'utilisateur est ensuite respecté
            if getattr(self, "_profile_run", None) != run.run_id:
                self._profile_run = run.run_id
                idx = self.profile.findData(default)
                if idx >= 0:
                    self.profile.setCurrentIndex(idx)
                # disposition seulement : versions existantes → Comparer et valider, sinon Traiter
                self.tabs.setCurrentIndex(2 if run.processings else 1)
            self.reco.setText(f"Profil par défaut pour {run.backend_id} : "
                              f"{self.profiles.get(default, {}).get('label', default)}"
                              + (f" · recommandé : {self.profiles.get(reco, {}).get('label', reco)}"
                                 if reco != default else ""))
            name = be.display_name.split(" — ")[0] if be else run.backend_id
            self.run_label.setText(f"Run : <b>{run.run_id}</b> · {name}" + (f" · {run.run_name}" if run.run_name else "")
                                   + f" — {STATUS_FR.get(run.status, run.status)}")
        else:
            self.run_label.setText("Aucun run sélectionné : générez puis sélectionnez un résultat.")
            self.reco.setText("")
        topo = ((self.ctx.mesh_report(run) or {}).get("topology") or {}) if run else {}
        banner = self._diagnostic_banner(topo)
        self.diag.setText(banner)
        self.diag.setVisible(bool(banner))
        if not run:
            self.inspect_note.setText("")
        elif not topo:
            self.inspect_note.setText("Constat du RAW : non déterminé (pas de rapport d'analyse pour ce run).")
        elif not banner:
            self.inspect_note.setText("<span style='color:#5BD16B'>✓</span> Constat du RAW : aucune anomalie "
                                      "comptée (bords ouverts, arêtes à plus de deux faces, faces dégénérées, "
                                      "composants).")
        else:
            self.inspect_note.setText("Pour traiter : onglet « Traiter ». Rien n'est modifié depuis cet onglet.")
        self.go.setEnabled(ok_run and b is not None and self.task is None and not self.ctx.busy)
        self.cancel.setEnabled(self.task is not None)
        self.next_version.setText(f"→ v{len(run.processings) + 1:03d} sera créé (rien n'est écrasé)" if ok_run else "")
        current = self.procs.currentItem().data(256) if self.procs.currentItem() else None
        self.procs.clear()
        if run:
            for p in reversed(run.processings):
                label = ("Import manuel" + (f" (depuis {p.parent_version})" if p.parent_version else "")
                         if p.source == "manual_import" else self.profiles.get(p.profile_id, {}).get("label", p.profile_id))
                state = {"COMPLETED": p.review_state}.get(p.status, {"FAILED": "échoué", "CANCELLED": "annulé",
                                                                     "RUNNING": "en cours"}.get(p.status, p.status))
                text = f"{p.version} — {label} — {state}" + (" ✓" if p.validated else "")
                if any("défauts introduits" in w for w in p.warnings):
                    text += " — ⚠ défauts introduits"
                text += self._proc_summary(p)
                if p.error:
                    text += f" — {p.error.get('message', '')}"
                it = QListWidgetItem(text)
                it.setData(256, p.version)
                if p.rejected or p.status != "COMPLETED":
                    it.setForeground(QColor("#7C8390"))
                self.procs.addItem(it)
                if p.version == current:
                    self.procs.setCurrentItem(it)
            if not self.procs.currentItem() and self.procs.count():
                self.procs.setCurrentRow(0)
        self._proc_buttons()

    def _diagnostic_banner(self, topo: dict) -> str:
        """Constat du RAW (mesuré à la génération) : anomalies, incertitudes, opérations disponibles. Aucune
        recommandation de réparation ni de remaillage."""
        if not topo:
            return ""
        anomalies = []
        for key, label in (("boundary_edges", "arêtes de bord (bords ouverts)"),
                           ("non_manifold_edges", "arêtes partagées par plus de deux faces"),
                           ("degenerate_faces", "faces dégénérées")):
            if topo.get(key):
                anomalies.append(f"{topo[key]} {label}")
        if (topo.get("components") or 0) > 1:
            anomalies.append(f"{topo['components']} composants")
        if not anomalies:
            return ""
        return ("<b>Constat du RAW</b> (mesuré à la génération, sommets soudés pour la mesure) : "
                + " · ".join(anomalies) + ".<br><b>Incertitudes</b> : ces comptes ne disent pas si un élément est "
                "voulu (pièce séparée, ouverture, cavité) ou accidentel ; Blender peut compter autrement (sommets non "
                "soudés à l'import).<br><b>Disponible</b> : « Nettoyage conservateur » (diagnostic, géométrie sans "
                "faces) ; fusion, dissolution et réorientation en opérations explicites, sur une nouvelle version."
                "<br>Aucune réparation avancée appliquée.")

    def _proc_summary(self, p) -> str:
        """Triangles obtenus et écart mesuré au maillage de référence (lu dans le rapport)."""
        path = self.ctx.abs(p.report) if p.report else None
        if not path or not path.exists():
            return ""
        try:
            r = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            return ""
        parts = []
        tri = (r.get("output") or {}).get("triangles")
        if tri:
            parts.append(f"{tri:,} tri".replace(",", " "))
        dev = r.get("deviation_mm")
        if dev:
            parts.append(f"écart moyen {dev['mean']:.2f} mm (95 % < {dev['p95']:.2f} mm)")
        return (" — " + " · ".join(parts)) if parts else ""

    def _proc_buttons(self) -> None:
        p = self._proc()
        run = self.ctx.selected_run()
        done = bool(p and p.status == "COMPLETED")
        self.view_glb.setEnabled(bool(done and p.clean_glb))
        self.view_raw.setEnabled(bool(run and run.raw_output))
        self.compare_btn.setEnabled(bool(done and p.clean_glb and (p.raw_view_glb or (run and run.raw_output))))
        self.open_blend.setEnabled(bool(p and p.blend and self.ctx.blender))
        self.open_preview.setEnabled(bool(p and (p.preview_clean or p.preview)))
        self.open_dir.setEnabled(p is not None)
        self.validate.setEnabled(bool(done and not p.rejected))
        self.validate.setText("Validée ✓ (cliquer pour retirer)" if p and p.validated
                              else "Valider pour l'export ✓")
        self.reject.setEnabled(done)
        self.reject.setText("Réhabiliter" if p and p.rejected else "Rejeter")
        self.revert.setEnabled(bool(done and not p.rejected))
        self.import_btn.setEnabled(bool(run and run.status == "COMPLETED" and self.task is None and not self.ctx.busy))
        self.pieces_btn.setEnabled(bool(done and p.clean_glb and self.ctx.blender and self.task is None
                                        and not self.ctx.busy))
        self.pieces_btn.setText("Refaire la découpe en pièces (IA) · Expérimental" if p and p.pieces_blend
                                else "Séparer en pièces (IA) · Expérimental")
        self.open_pieces.setEnabled(bool(p and p.pieces_blend and self.ctx.blender))
        if self.task is None:
            self.pieces_state.setText(self._pieces_summary(p))
        self.details.setText(self._details(p, run))
        self._update_header(p)

    def _set_shown(self, label: str) -> None:
        self.shown_label.setText(f"Viewer : {label}")

    def _update_header(self, p) -> None:
        """Version choisie dans la liste : statut (symbole + mot), source, défauts introduits toujours visibles."""
        if p is None:
            self.version_label.setText("Version : aucune (seul le RAW existe)")
            self.version_badge.set_state("none", "aucune version")
            self.version_warn.hide()
            return
        if p.source == "manual_import":
            src = "import manuel" + (f" depuis {p.parent_version}" if p.parent_version else "") + \
                  " — sans .blend ni aperçus de contrôle"
        else:
            src = "traitement Blender · " + self.profiles.get(p.profile_id, {}).get("label", p.profile_id)
        self.version_label.setText(f"Version : <b>{p.version}</b> (CLEAN) · source : {src}")
        if p.status != "COMPLETED":
            state = {"FAILED": "failed", "CANCELLED": "cancelled"}.get(p.status, "running")
            self.version_badge.set_state(state)
        elif p.rejected:
            self.version_badge.set_state("rejected")
        elif p.validated:
            self.version_badge.set_state("validated")
        else:
            self.version_badge.set_state("review")
        introduced = [w for w in p.warnings if "défauts introduits" in w]
        self.version_warn.setText("<br>".join(f"⚠ {w}" for w in introduced))
        self.version_warn.setVisible(bool(introduced))

    def _details(self, p, run) -> str:
        """Statistiques avant / après, opérations, avertissements, comparaison fixe, état de l'export."""
        if not run:
            return ""
        validated = [x.version for x in run.processings if x.validated and not x.rejected and x.status == "COMPLETED"]
        head = (f"<b>Export :</b> versions validées : {', '.join(validated)}" if validated else
                "<b>Export : aucune version validée</b> (seul le RAW est exportable).")
        if not p:
            return head
        comp = self._read(p.comparison)
        report = self._read(p.report) if p.source != "manual_import" else {}
        before, after = (comp or {}).get("before") or report.get("before"), (comp or {}).get("after") or report.get("after")
        rows = ""
        if before and after:
            for key, lbl in (("vertices", "Sommets"), ("faces", "Faces"), ("islands", "Composants"),
                             ("boundary_edges", "Bords ouverts (arêtes à une face)"),
                ("non_manifold_edges", "Arêtes à plus de deux faces"), ("coincident_vertices", "Sommets superposés"),
                             ("degenerate_faces", "Faces dégénérées"), ("loose_vertices", "Sommets sans face"),
                             ("wire_edges", "Arêtes sans face")):
                b, a = before.get(key), after.get(key)
                mark = "" if b == a else " ←"
                rows += f"<tr><td>{lbl}</td><td align='right'>{b}</td><td align='right'>{a}{mark}</td></tr>"
            rows = f"<table cellspacing='4'><tr><th></th><th>avant</th><th>après</th></tr>{rows}</table>"
        ops = (comp or {}).get("operations") or report.get("operations") or []
        ops_txt = ""
        if ops:
            def line(o):
                status = o.get("status") or ("modifie" if o.get("changed") else "aucun changement")
                asked = {True: "demandée", False: "non demandée"}.get(o.get("requested"), "")
                txt = (f"• {o['op']}{' (explicite)' if o.get('explicit') else ''} — "
                       + (f"{asked}, " if asked else "") + status)
                if o.get("reason") and o.get("requested", True) is not False:
                    txt += f" : {o['reason']}"
                if o.get("op") == "merge_by_distance" and o.get("before"):
                    txt += f" ({o['before']['vertices']} → {o['after']['vertices']} sommets)"
                if o.get("flipped_faces"):
                    txt += f" ({o['flipped_faces']} faces retournées)"
                return txt
            ops_txt = "<b>Opérations :</b><br>" + "<br>".join(line(o) for o in ops)
            cc = report.get("conservative_clean") or {}
            if cc.get("options", {}).get("merge"):
                ops_txt += (f"<br>Tolérance de fusion : {cc['options']['merge_ratio']:g} × "
                            f"{cc['reference_dimension_m']} m = {cc['merge_distance_m']:.3g} m (repère de présentation)")
            nrm = report.get("normals") or {}
            if nrm:
                ops_txt += f"<br>Orientation des faces : {nrm.get('reorientation')}"
            ident = (comp or {}).get("identity") or report.get("identity")
            if ident:
                checks = [("positions", ident.get("same_vertex_positions")), ("faces", ident.get("same_faces")),
                          ("orientation des faces", ident.get("same_face_orientation")),
                          ("attributs", ident.get("same_attributes")),
                          ("rendus de contrôle", (comp or {}).get("renders_identical"))]
                ops_txt += ("<br><b>CLEAN comparé au RAW</b> (même repère) : "
                            + ", ".join(f"{n} {'identiques' if v else 'différents' if v is False else 'non mesurés'}"
                                        for n, v in checks)
                            + " ; empreinte du RAW source inchangée ; GLB réexporté non comparé octet par octet.")
        found = report.get("findings") or []
        if found:
            ops_txt += "<br><b>Constats :</b><br>" + "<br>".join(f"• {m}" for m in found)
        adv = report.get("advanced_suggestions") or []
        if adv:
            ops_txt += ("<br><span style='color:#9AA1AD'><b>Pistes avancées (non appliquées, hors nettoyage "
                        "conservateur) :</b><br>" + "<br>".join(f"• {m}" for m in adv) + "</span>")
        views = (comp or {}).get("views") or {}
        iou = ("<b>Silhouettes RAW / CLEAN à caméra fixe</b> (orthographique, boîte commune, sans réalignement) : "
               + " · ".join(f"{k} {v['iou']:.4f}" for k, v in views.items())) if views else ""
        if p.source == "manual_import":
            ops_txt = (f"<b>Import manuel</b> : {p.source_file} · SHA-256 {str(p.source_sha256)[:12]}… · depuis "
                       f"{p.parent_version or '—'}. Aucun nettoyage ni renormalisation appliqués. Modificateurs non "
                       "appliqués, organisation et réglages du .blend ne font pas partie de cet import.<br>"
                       "<i>Disponible pour cette version : comparaison RAW / import dans le viewer et silhouettes "
                       "fixes. Pas de .blend associé ni d'aperçus de contrôle.</i>")
        warn = "<br>".join(f"⚠ {w}" for w in p.warnings)
        return "<br>".join(x for x in (head, rows, ops_txt, iou, warn) if x)

    def _read(self, rel):
        path = self.ctx.abs(rel) if rel else None
        if not path or not path.exists():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            return {}

    def _run(self) -> None:
        ps, run = self.ctx.project, self.ctx.selected_run()
        if not ps or not run:
            return
        self.ctx.cfg.blender_executable = self.ctx.blender.executable
        profile = self.profile.currentData()
        mode = self.mode.checkedButton().property("key")
        scale, ground = self.scale.value(), self.ground.isChecked()
        overrides = self.mesh_overrides()
        svc = BlenderService(ps, self.ctx.cfg)
        self.log.clear()

        def work(task: Task):
            return svc.process(run, profile, mode=mode, target_scale=scale, ground=ground, cancel=task.cancel,
                               overrides=overrides, on_line=lambda l: task.signals.line.emit(l))

        self.task = Task(work, "traitement Blender")
        self.task.signals.line.connect(self._line)
        self.task.signals.result.connect(self._done)
        self.task.signals.error.connect(self._error)
        self.task.signals.finished.connect(self._finished)
        self.ctx.set_busy(True)
        self._t0 = time.monotonic()
        start(self.task)
        self.ctx.runsChanged.emit()

    def _line(self, line: str) -> None:
        if line.startswith("L3D_STEP"):
            self.log.appendPlainText(f"▶ {line[9:]}  ({fmt_duration(time.monotonic() - self._t0)})")
        elif "Error" in line or "Traceback" in line or line.startswith("  File"):
            self.log.appendPlainText(line)

    def _done(self, rec) -> None:
        self.log.appendPlainText(f"✔ Terminé en {fmt_duration(time.monotonic() - self._t0)} : {rec.blend}")
        self.ctx.runsChanged.emit()
        self.tabs.setCurrentIndex(2)   # la nouvelle version est à examiner
        clean = self.ctx.abs(rec.clean_glb)
        if clean:
            self.ctx.viewRequested.emit(str(clean), f"GLB nettoyé {rec.version}")
        if self.open_after.isChecked() and rec.blend:
            open_blend(self.ctx.blender.executable, self.ctx.abs(rec.blend))

    def _error(self, err: L3DError) -> None:
        self.log.appendPlainText(f"✖ {err.message}")
        self.ctx.runsChanged.emit()
        show_error(self, err, "Traitement Blender")

    def _finished(self) -> None:
        self.task = None
        self.ctx.set_busy(False)
        self.refresh()

    def _validate(self) -> None:
        p = self._proc()
        if p and self.ctx.project and not p.rejected:
            introduced = [w for w in p.warnings if "défauts introduits" in w]
            if not p.validated and introduced and QMessageBox.warning(
                    self, f"Valider {p.version}",
                    "Une opération explicite a introduit des défauts dans cette version :\n\n"
                    + "\n".join(introduced) + "\n\nLes versions précédentes restent disponibles. Valider quand "
                    "même pour l'export ?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
            p.validated = not p.validated
            self.ctx.project.save()
            self.ctx.runsChanged.emit()

    def _reject(self) -> None:
        """Rejeter / réhabiliter : aucun fichier supprimé, le RAW n'est pas touché ; une version rejetée n'est plus
        exportable (sa validation est retirée)."""
        p = self._proc()
        if p and self.ctx.project:
            p.rejected = not p.rejected
            if p.rejected:
                p.validated = False
            self.ctx.project.save()
            self.ctx.runsChanged.emit()

    def _revert(self) -> None:
        p, run = self._proc(), self.ctx.selected_run()
        if p and run and self.ctx.project and not p.rejected:
            introduced = [w for w in p.warnings if "défauts introduits" in w]
            if introduced and QMessageBox.warning(
                    self, f"Revenir à {p.version}", "Cette version contient des défauts introduits par une opération "
                    "explicite :\n\n" + "\n".join(introduced) + "\n\nLa valider pour l'export quand même ?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
            for x in run.processings:
                x.validated = x is p
            self.ctx.project.save()
            self.ctx.runsChanged.emit()
            self._view_glb()

    def _view_raw(self) -> None:
        p, run = self._proc(), self.ctx.selected_run()
        path = self.ctx.abs(p.raw_view_glb) if p and p.raw_view_glb else self.ctx.abs(run.raw_output) if run else None
        if path and path.exists():
            frame = "repère de présentation" if p and p.raw_view_glb else "repère du générateur"
            self.ctx.viewRequested.emit(str(path), f"RAW ({frame})")

    def _compare(self) -> None:
        p, run = self._proc(), self.ctx.selected_run()
        if not p or not p.clean_glb or not run:
            return
        raw = self.ctx.abs(p.raw_view_glb) if p.raw_view_glb else self.ctx.abs(run.raw_output)
        clean = self.ctx.abs(p.clean_glb)
        if raw and clean and raw.exists() and clean.exists():
            if not p.raw_view_glb:
                QMessageBox.information(self, "Comparer", "Cette version est antérieure à la phase 2 : le RAW est "
                                        "affiché dans le repère du générateur, pas dans celui du CLEAN.")
            self.ctx.pairRequested.emit(str(raw), str(clean), "RAW", f"CLEAN {p.version}")

    def _import_manual(self) -> None:
        ps, run = self.ctx.project, self.ctx.selected_run()
        if not ps or not run:
            return
        parent = self._proc()
        path, _ = QFileDialog.getOpenFileName(self, "Importer un mesh retouché comme nouvelle version",
                                              str(ps.root / "blender" / "exports"), "GLB (*.glb)")
        if not path:
            return
        if QMessageBox.question(
                self, "Importer un mesh retouché",
                f"Créer une nouvelle version à partir de :\n{path}\n\nLe fichier est copié tel quel (empreinte "
                "enregistrée), analysé et comparé au RAW. Aucun nettoyage, aucune simplification, aucune "
                "renormalisation.\nCe n'est pas une synchronisation du document Blender : modificateurs non "
                "appliqués, organisation et réglages propres au .blend ne sont pas repris.") \
                != QMessageBox.StandardButton.Yes:
            return
        try:
            rec = BlenderService(ps, self.ctx.cfg).import_manual(run, Path(path), parent)
        except L3DError as err:
            show_error(self, err, "Import d'un mesh retouché")
            return
        self.ctx.runsChanged.emit()
        if rec.warnings:
            QMessageBox.warning(self, f"Import {rec.version}", "\n".join(rec.warnings))

    def _pieces_summary(self, p) -> str:
        if not p or not p.pieces_report:
            return ""
        rep = self._read(p.pieces_report)
        if not rep:
            return ""
        objets = rep.get("objets", [])
        roles = ", ".join(f"{t['nom']} ({sum(1 for o in objets if o['role'] == t['nom'])})"
                          for t in rep.get("types", []) if any(o["role"] == t["nom"] for o in objets))
        avert = "".join(f"<br>⚠ {a}" for a in rep.get("avertissements", []))
        avert = "".join(f"<br>Murs plans : {m['nom']} {m['avant']} faces → {m['plans']} faces planes + "
                        f"{m['reliefs']} de reliefs" for m in rep.get("murs_plans", []) if "plans" in m) + avert
        return (f"<b>Pièces</b> : {len(objets)} objets — {roles} ; en "
                f"{fmt_duration(rep.get('temps', {}).get('total_s', 0))}.{avert}")

    def _pieces(self) -> None:
        ps, run, p = self.ctx.project, self.ctx.selected_run(), self._proc()
        if not ps or not run or not p or not p.clean_glb:
            return
        sam = self.pieces_sam.isChecked()
        murs = self.pieces_murs.isChecked()
        texte = (f"L'IA locale (Qwen3-VL{', puis SAM 3.1' if sam else ''}) va :\n"
                 "• nommer les types de pièces sur la photo du run (toit, mur, porte…) ;\n"
                 "• les repérer sur 10 vues du CLEAN ;\n"
                 "• découper le CLEAN en un objet Blender par pièce, rangé par collection"
                 + (" ;\n• remplacer chaque façade des murs par une grande face plane.\n\n" if murs else ".\n\n")
                 + "Durée : 1 à 3 minutes. Ce sont des propositions à vérifier dans Blender ; la version et son GLB "
                 "ne changent pas (nouveaux fichiers « _pieces »).")
        if QMessageBox.question(self, f"Séparer {p.version} en pièces", texte) != QMessageBox.StandardButton.Yes:
            return
        self.ctx.cfg.blender_executable = self.ctx.blender.executable
        svc = PiecesService(ps, self.ctx.cfg)
        etapes = {"rendus": "rendus des vues", "types": "noms des pièces (photo)", "cadres": "repérage sur les vues",
                  "masques": "contours (SAM)", "vote": "attribution des faces", "decoupe": "découpe dans Blender",
                  "murs": "murs en faces planes"}

        def work(task: Task):
            return svc.split(run, p, cancel=task.cancel, on_line=lambda l: task.signals.line.emit(l), contours_sam=sam,
                             murs_plans=murs)

        def ligne(l: str) -> None:
            if l.startswith("L3D_STEP") and l[9:] in etapes:
                self.pieces_state.setText(f"Découpe en pièces : {etapes[l[9:]]}… "
                                          f"({fmt_duration(time.monotonic() - self._t0)})")
            elif l.startswith("L3D_INFO"):
                self.log.appendPlainText(l[9:])

        def fini(rec) -> None:
            self.ctx.runsChanged.emit()
            if rec.pieces_glb:
                self.ctx.viewRequested.emit(str(self.ctx.abs(rec.pieces_glb)), f"Pièces {rec.version}")
            resume = self._pieces_summary(rec).replace("<b>", "").replace("</b>", "").replace("<br>", "\n")
            if QMessageBox.question(self, "Pièces prêtes", resume + "\n\nOuvrir dans Blender ?") \
                    == QMessageBox.StandardButton.Yes:
                self._open_pieces()

        def erreur(err: L3DError) -> None:
            self.pieces_state.setText(f"✖ Découpe en pièces : {err.message}")
            show_error(self, err, "Découpe en pièces")

        self.task = Task(work, "découpe en pièces")
        self.task.signals.line.connect(ligne)
        self.task.signals.result.connect(fini)
        self.task.signals.error.connect(erreur)
        self.task.signals.finished.connect(self._finished)
        self.ctx.set_busy(True)
        self._t0 = time.monotonic()
        start(self.task)
        self.pieces_state.setText("Découpe en pièces : démarrage…")

    def _open_pieces(self) -> None:
        p = self._proc()
        if p and p.pieces_blend and self.ctx.blender:
            open_blend(self.ctx.blender.executable, self.ctx.abs(p.pieces_blend))

    def _view_glb(self) -> None:
        p = self._proc()
        if p and p.clean_glb:
            self.ctx.viewRequested.emit(str(self.ctx.abs(p.clean_glb)), f"GLB nettoyé {p.version}")

    def _open_blend(self) -> None:
        p = self._proc()
        if p and p.blend and self.ctx.blender:
            open_blend(self.ctx.blender.executable, self.ctx.abs(p.blend))

    def _startfile(self, what: str) -> None:
        p = self._proc()
        if not p:
            return
        if what == "preview":
            target = (self.ctx.abs(p.preview_clean).parent if p.preview_clean else self.ctx.abs(p.preview))
        else:
            ref = p.job_file or p.report or p.clean_glb
            target = self.ctx.abs(ref).parent if ref else None
        if target and target.exists():
            os.startfile(target)  # type: ignore[attr-defined]
