"""Étape 2 — Importer, contrôler et préparer l'image : détourage, cadrage, corrections, aperçu en direct.

Disposition : un seul grand aperçu (Original / Préparée / Comparer) et un panneau latéral redimensionnable. Les
sections repliées ne font que masquer leurs champs : ils restent actifs, et leur résumé indique les valeurs qui
diffèrent des réglages par défaut. L'état « Enregistrée » / « Modifiée, non enregistrée » est toujours affiché, car
la génération utilise l'image préparée ENREGISTRÉE, jamais l'aperçu."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from PIL import Image, ImageOps
from PIL.ImageQt import ImageQt
from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QColorDialog, QComboBox, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QFrame, QGridLayout, QHBoxLayout, QLabel, QMessageBox, QPushButton,
                               QRubberBand, QSizePolicy, QSlider, QSpinBox, QSplitter, QVBoxLayout, QWidget)

from app.core.errors import L3DError
from app.core.logging import LOG
from app.core.paths import unique_path
from app.domain.image import PrepSettings
from app.services import analysis_service, bg_removal_service, image_service, upscale_service
from app.ui import ui_state
from app.ui.context import AppContext
from app.ui.theme import THEME
from app.ui.widgets.action_panel import ActionPanel
from app.ui.widgets.collapsible import CollapsibleSection
from app.ui.widgets.error_dialog import show_error
from app.ui.widgets.status_badge import StatusBadge
from app.workers.tasks import Task, start

PANE_MIN = 240
DEFAULT_SPLIT = [900, 480]   # aperçu | panneau de réglages
MODES = (("original", "Original"), ("prepared", "Préparée"), ("compare", "Comparer"))
SOURCES = (("prepared", "Image préparée enregistrée (recommandé)"), ("original", "Image originale"),
           ("cutout", "Image déjà détourée, telle quelle"))
VIEW_LABELS = {"left": "Gauche", "back": "Dos", "right": "Droite"}


class ImagePane(QLabel):
    """Affiche une image ; si `selectable`, permet de tracer un rectangle (recadrage manuel)."""
    cropSelected = Signal(tuple)

    def __init__(self, selectable: bool = False) -> None:
        super().__init__()
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(PANE_MIN, PANE_MIN)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._source_pm: QPixmap | None = None
        self.setStyleSheet(f"background:{THEME['card']}; border:1px solid {THEME['border']}; border-radius:6px; "
                           f"color:{THEME['dim']}")
        self.selectable = selectable
        self.image_size = QSize(0, 0)
        self._origin = QPoint()
        self._band = QRubberBand(QRubberBand.Shape.Rectangle, self)
        self._crop_rect: QRect | None = None
        if selectable:
            self.setCursor(Qt.CursorShape.CrossCursor)
            self.setToolTip("Tracez un rectangle pour définir la zone d'intérêt (recadrage manuel).")

    def set_pil(self, img: Image.Image | None, text: str = "") -> None:
        if img is None:
            self._source_pm = None
            self.setPixmap(QPixmap())
            self.setText(text)
            self.image_size = QSize(0, 0)
            return
        self.image_size = QSize(*img.size)
        self._source_pm = QPixmap.fromImage(ImageQt(img.convert("RGBA")))
        self._rescale()

    def _rescale(self) -> None:
        if self._source_pm is None:
            return
        self.setPixmap(self._source_pm.scaled(self.width() - 4, self.height() - 4, Qt.AspectRatioMode.KeepAspectRatio,
                                              Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, e) -> None:  # noqa: N802 — l'image suit la taille du panneau
        super().resizeEvent(e)
        self._rescale()
        if self._crop_rect is not None:
            self.show_crop(self._crop_rect)

    def showEvent(self, e) -> None:  # noqa: N802 — la zone tracée suit le changement de mode d'aperçu
        super().showEvent(e)
        QTimer.singleShot(0, lambda: self.show_crop(self._crop_rect))

    def show_crop(self, crop: tuple[int, int, int, int] | None) -> None:
        self._crop_rect = crop
        if not crop or self.image_size.isEmpty():
            self._band.hide()
            return
        tl, br = self._to_widget(crop[0], crop[1]), self._to_widget(crop[2], crop[3])
        self._band.setGeometry(QRect(tl, br).normalized())
        self._band.show()

    def _geometry(self) -> tuple[float, int, int]:
        pm = self.pixmap()
        if pm is None or pm.isNull() or self.image_size.isEmpty():
            return 1.0, 0, 0
        scale = pm.width() / self.image_size.width()
        return scale, (self.width() - pm.width()) // 2, (self.height() - pm.height()) // 2

    def _to_widget(self, x: int, y: int) -> QPoint:
        s, ox, oy = self._geometry()
        return QPoint(int(x * s) + ox, int(y * s) + oy)

    def _to_image(self, p: QPoint) -> tuple[int, int]:
        s, ox, oy = self._geometry()
        x = int((p.x() - ox) / s)
        y = int((p.y() - oy) / s)
        return (min(max(0, x), self.image_size.width()), min(max(0, y), self.image_size.height()))

    def mousePressEvent(self, e) -> None:  # noqa: N802
        if self.selectable and not self.image_size.isEmpty():
            self._origin = e.position().toPoint()
            self._band.setGeometry(QRect(self._origin, QSize()))
            self._band.show()

    def mouseMoveEvent(self, e) -> None:  # noqa: N802
        if self.selectable and self._band.isVisible():
            self._band.setGeometry(QRect(self._origin, e.position().toPoint()).normalized())

    def mouseReleaseEvent(self, e) -> None:  # noqa: N802
        if not self.selectable or not self._band.isVisible():
            return
        r = self._band.geometry()
        x0, y0 = self._to_image(r.topLeft())
        x1, y1 = self._to_image(r.bottomRight())
        if x1 - x0 > 8 and y1 - y0 > 8:
            self.cropSelected.emit((x0, y0, x1, y1))
        else:
            self._band.hide()


def slider(minimum: float, maximum: float, value: float, step: float = 0.05) -> tuple[QSlider, QDoubleSpinBox]:
    """Curseur + champ numérique synchronisés."""
    sp = QDoubleSpinBox()
    sp.setRange(minimum, maximum)
    sp.setSingleStep(step)
    sp.setDecimals(2)
    sp.setValue(value)
    sl = QSlider(Qt.Orientation.Horizontal)
    k = 1 / step
    sl.setRange(int(minimum * k), int(maximum * k))
    sl.setValue(int(value * k))
    sl.valueChanged.connect(lambda v: sp.setValue(v / k))
    sp.valueChanged.connect(lambda v: sl.setValue(int(round(v * k))))
    return sl, sp


def _settings_key(s: PrepSettings) -> str:
    """Forme comparable des réglages (tuple / liste, ordre des clés)."""
    return json.dumps(s.model_dump(mode="json"), sort_keys=True)


def _num(v: float) -> str:
    return f"{v:g}".replace(".", ",")


class ImageView(QWidget):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__()
        self.ctx = ctx
        self._loading = False
        self._source_img: Image.Image | None = None
        self._manual_crop: tuple[int, int, int, int] | None = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)

        self.split = QSplitter(Qt.Orientation.Horizontal)
        self.split.setObjectName("imageSplit")
        self.split.setProperty("defaultSizes", DEFAULT_SPLIT)
        self.split.setHandleWidth(6)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(self._build_preview())
        side = self._build_side()
        self.split.addWidget(side)
        self.split.setStretchFactor(0, 1)
        sizes = ui_state.get("layout/image")
        try:
            sizes = [int(x) for x in sizes] if sizes and len(sizes) == 2 else DEFAULT_SPLIT
        except (TypeError, ValueError):
            sizes = DEFAULT_SPLIT
        self.split.setSizes(sizes)
        self.split.splitterMoved.connect(lambda *_: ui_state.put("layout/image", self.split.sizes()))
        lay.addWidget(self.split)

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self._render_preview)
        ctx.projectChanged.connect(self.refresh)
        ctx.inputChanged.connect(self._refresh_views)   # vues ajoutées ou retirées ailleurs
        ctx.inputChanged.connect(self._update_state)
        self.refresh()

    # ---- aperçu ---------------------------------------------------------------------------------------------------
    def _build_preview(self) -> QWidget:
        w = QWidget()
        v = QVBoxLayout(w)
        v.setContentsMargins(8, 6, 4, 6)
        v.setSpacing(6)
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.mode_group = QButtonGroup(self)
        self.mode_group.setExclusive(True)
        for key, label in MODES:
            b = QPushButton(label)
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setProperty("key", key)
            b.setCursor(Qt.CursorShape.PointingHandCursor)
            self.mode_group.addButton(b)
            bar.addWidget(b)
        self.mode_group.buttonClicked.connect(lambda b: self._set_mode(b.property("key")))
        bar.addSpacing(10)
        self.view_label = QLabel("Affichage :")
        bar.addWidget(self.view_label)
        self.view_mode = QComboBox()
        self.view_mode.addItem("Damier", "checker")
        self.view_mode.addItem("Masque", "mask")
        self.view_mode.addItem("Brut", "plain")
        self.view_mode.setToolTip("Affichage de l'image préparée : sur damier (transparence visible), masque "
                                  "(blanc = objet), ou image brute.")
        self.view_mode.currentIndexChanged.connect(self._schedule)
        bar.addWidget(self.view_mode)
        self.live = QCheckBox("Aperçu en direct")
        self.live.setChecked(True)
        self.live.toggled.connect(lambda on: self._schedule() if on else None)
        bar.addWidget(self.live)
        bar.addStretch(1)
        v.addLayout(bar)

        # légende du mode + état d'enregistrement (toujours visible, au-dessus de l'image)
        cap = QHBoxLayout()
        self.mode_hint = QLabel("")
        self.mode_hint.setProperty("muted", True)
        self.mode_hint.setWordWrap(True)
        self.state_badge = StatusBadge("none", "Aucune image")
        cap.addWidget(self.mode_hint, 1)
        cap.addWidget(self.state_badge, 0, Qt.AlignmentFlag.AlignTop)
        v.addLayout(cap)

        panes = QHBoxLayout()
        panes.setSpacing(8)
        self.orig = ImagePane(selectable=True)
        self.orig.cropSelected.connect(self._crop_selected)
        self.prep = ImagePane()
        panes.addWidget(self.orig, 1)
        panes.addWidget(self.prep, 1)
        v.addLayout(panes, 1)
        self.info = QLabel("")
        self.info.setProperty("muted", True)
        self.info.setWordWrap(True)
        v.addWidget(self.info)
        mode = ui_state.get("image/mode", "prepared")
        self._set_mode(mode if mode in dict(MODES) else "prepared")
        return w

    def _set_mode(self, mode: str) -> None:
        """Bascule d'affichage seulement : aucun réglage n'est touché."""
        self._mode = mode
        for b in self.mode_group.buttons():
            b.setChecked(b.property("key") == mode)
        show_orig, show_prep = mode in ("original", "compare"), mode in ("prepared", "compare")
        self.orig.setVisible(show_orig)
        self.prep.setVisible(show_prep)
        self.mode_hint.setText({
            "original": "Original — tracez un rectangle pour définir la zone d'intérêt (recadrage manuel)",
            "prepared": "Préparée — entrée du modèle, aperçu des réglages en cours",
            "compare": "À gauche l'original (tracez un rectangle pour recadrer), à droite la préparée"}[mode])
        self.view_label.setEnabled(show_prep)
        self.view_mode.setEnabled(show_prep)
        ui_state.put("image/mode", mode)

    # ---- panneau latéral ------------------------------------------------------------------------------------------
    def _build_side(self) -> QWidget:
        content = QWidget()
        content.setObjectName("sidePanel")
        col = QVBoxLayout(content)
        col.setContentsMargins(8, 8, 8, 8)
        col.setSpacing(6)

        # avertissements : jamais repliés
        self.warn_label = QLabel("")
        self.warn_label.setWordWrap(True)
        self.warn_label.setStyleSheet(f"color:{THEME['warn']};")
        col.addWidget(self.warn_label)

        # image et source de la prochaine génération
        src_box = QFrame()
        src_box.setObjectName("card")
        sb = QVBoxLayout(src_box)
        sb.setContentsMargins(10, 8, 10, 8)
        top = QHBoxLayout()
        self.file_label = QLabel("Aucune image")
        self.file_label.setStyleSheet("font-weight:600;")
        self.file_label.setWordWrap(True)
        imp = QPushButton("Importer une image…")
        imp.setToolTip("PNG, JPG ou WEBP. L'original est copié dans le projet, jamais modifié.")
        imp.clicked.connect(self._import)
        top.addWidget(self.file_label, 1)
        top.addWidget(imp)
        sb.addLayout(top)
        srow = QHBoxLayout()
        srow.addWidget(QLabel("Prochaine génération :"))
        self.source_combo = QComboBox()
        for key, label in SOURCES:
            self.source_combo.addItem(label, key)
        self.source_combo.setToolTip("Image envoyée au générateur. « Image préparée enregistrée » : la dernière "
                                     "image enregistrée avec le bouton du bas, pas l'aperçu en cours.")
        self.source_combo.activated.connect(lambda _: self._set_choice_key(self.source_combo.currentData()))
        srow.addWidget(self.source_combo, 1)
        sb.addLayout(srow)
        self.source_note = QLabel("")
        self.source_note.setWordWrap(True)
        self.source_note.setProperty("muted", True)
        sb.addWidget(self.source_note)
        self.saved_label = QLabel("")
        self.saved_label.setWordWrap(True)
        self.saved_label.setProperty("muted", True)
        self.saved_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        sb.addWidget(self.saved_label)
        col.addWidget(src_box)

        self._build_cutout(col)
        self._build_framing(col)
        self._build_mask(col)
        self._build_orientation(col)
        self._build_colors(col)
        self._build_views(col)
        self._build_analysis(col)
        col.addStretch(1)

        panel = ActionPanel(content)
        panel.setMinimumWidth(380)
        self.save_btn = panel.add_action(QPushButton("Enregistrer l'image préparée"), primary=True)
        self.save_btn.setToolTip("Écrit l'image préparée et ses réglages dans le projet ; c'est elle qu'utilise la "
                                 "génération.")
        self.save_btn.clicked.connect(self._prepare)
        reset = panel.add_action(QPushButton("Réinitialiser"))
        reset.setToolTip("Remet les réglages de préparation par défaut (rien n'est enregistré tant que vous "
                         "n'enregistrez pas).")
        reset.clicked.connect(self._reset)
        panel.add_stretch()
        return panel

    @staticmethod
    def _form() -> QFormLayout:
        f = QFormLayout()
        f.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        f.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        return f

    def _section(self, col: QVBoxLayout, title: str, key: str, expanded: bool) -> tuple[CollapsibleSection, QFormLayout]:
        sec = CollapsibleSection(title, key=f"image_{key}", expanded=expanded)
        holder = QWidget()
        f = self._form()
        f.setContentsMargins(0, 0, 0, 0)
        holder.setLayout(f)
        sec.add(holder)
        col.addWidget(sec)
        return sec, f

    def _build_cutout(self, col: QVBoxLayout) -> None:
        self.sec_cutout, f = self._section(col, "Détourage", "cutout", True)
        self.bg_mode = QComboBox()
        self.bg_mode.addItem("Fond uni (sans IA) — rapide", "plain")
        self.bg_mode.addItem("IA locale BiRefNet (via ComfyUI) — fonds complexes", "ai")
        self.bg_mode.addItem("Aucun (conserver l'alpha existante / image opaque)", "keep")
        self.ai_btn = QPushButton("Calculer / recalculer le masque IA")
        self.ai_btn.clicked.connect(lambda: self._compute_ai(force=True))
        self.ai_state = QLabel("")
        self.ai_state.setProperty("muted", True)
        self.ai_state.setWordWrap(True)
        f.addRow("Méthode :", self.bg_mode)
        f.addRow(self.ai_btn)
        f.addRow(self.ai_state)
        self.bg_mode.currentIndexChanged.connect(self._bg_mode_changed)

    def _build_framing(self, col: QVBoxLayout) -> None:
        self.sec_framing, f = self._section(col, "Cadrage", "framing", True)
        self.margin_sl, self.margin = slider(0.0, 0.4, 0.15, 0.01)
        self.auto_crop = QCheckBox("Recadrage automatique sur l'objet")
        self.auto_crop.setChecked(True)
        self.crop_label = QLabel("Zone d'intérêt : image entière")
        self.crop_label.setWordWrap(True)
        clear_crop = QPushButton("Effacer la zone tracée")
        clear_crop.clicked.connect(lambda: self._crop_selected(None))
        f.addRow("Marge autour de l'objet :", self._pair(self.margin_sl, self.margin))
        f.addRow(self.auto_crop)
        f.addRow(self.crop_label)
        f.addRow(clear_crop)
        self.auto_crop.toggled.connect(self._schedule)
        self.margin.valueChanged.connect(self._schedule)

    def _build_mask(self, col: QVBoxLayout) -> None:
        self.sec_mask, f = self._section(col, "Masque avancé", "mask", False)
        self.tolerance = QSpinBox()
        self.tolerance.setRange(2, 120)
        self.tolerance.setValue(28)
        self.tolerance.setToolTip("Écart de couleur au fond toléré (fond uni). Plus haut = détourage plus agressif.")
        self.alpha_threshold = QSpinBox()
        self.alpha_threshold.setRange(1, 254)
        self.alpha_threshold.setValue(127)
        self.mask_grow = QSpinBox()
        self.mask_grow.setRange(-20, 20)
        self.mask_grow.setSuffix(" px")
        self.mask_grow.setToolTip("Négatif : rogne le bord (supprime les franges de fond). Positif : élargit.")
        self.feather_sl, self.feather = slider(0.0, 5.0, 0.8, 0.1)
        self.fill_holes = QCheckBox("Boucher les trous intérieurs de l'objet")
        self.keep_largest = QCheckBox("Ne garder que le plus grand objet")
        f.addRow("Tolérance fond uni :", self.tolerance)
        f.addRow("Seuil alpha :", self.alpha_threshold)
        f.addRow("Bord : rogner / élargir :", self.mask_grow)
        f.addRow("Adoucissement du bord :", self._pair(self.feather_sl, self.feather))
        f.addRow(self.fill_holes)
        f.addRow(self.keep_largest)
        for wd in (self.tolerance, self.alpha_threshold, self.mask_grow):
            wd.valueChanged.connect(self._schedule)
        self.feather.valueChanged.connect(self._schedule)
        for cb in (self.fill_holes, self.keep_largest):
            cb.toggled.connect(self._schedule)

    def _build_orientation(self, col: QVBoxLayout) -> None:
        self.sec_orient, f = self._section(col, "Orientation", "orientation", False)
        self.rot_sl, self.rotation = slider(-180.0, 180.0, 0.0, 0.5)
        self.flip = QCheckBox("Miroir horizontal")
        f.addRow("Rotation (°) :", self._pair(self.rot_sl, self.rotation))
        f.addRow(self.flip)
        self.flip.toggled.connect(self._schedule)
        self.rotation.valueChanged.connect(self._schedule)

    def _build_colors(self, col: QVBoxLayout) -> None:
        self.sec_colors, f = self._section(col, "Couleurs et sortie", "colors", False)
        self.auto_contrast = QCheckBox("Contraste automatique")
        self.bri_sl, self.brightness = slider(0.2, 2.5, 1.0)
        self.con_sl, self.contrast = slider(0.2, 2.5, 1.0)
        self.sat_sl, self.saturation = slider(0.0, 2.5, 1.0)
        self.gam_sl, self.gamma = slider(0.3, 3.0, 1.0)
        self.sha_sl, self.sharpen = slider(0.0, 3.0, 0.0)
        self.denoise = QComboBox()
        for label, v in (("Aucun", 0), ("Léger (médian 3)", 3), ("Fort (médian 5)", 5)):
            self.denoise.addItem(label, v)
        self.size = QComboBox()
        for s in (384, 512, 768, 1024):
            self.size.addItem(f"{s} px", s)
        self.background = QComboBox()
        self.background.addItem("Transparent (recommandé)", "transparent")
        self.background.addItem("Gris neutre uni", "#808080")
        self.background.addItem("Blanc uni", "#ffffff")
        self.background.addItem("Couleur personnalisée…", "custom")
        self._custom_bg = "#808080"
        self.upscale = QComboBox()
        self.upscale.addItem("Aucun", 1)
        self.upscale.addItem("×2 (Real-ESRGAN)", 2)
        self.upscale.addItem("×4 (Real-ESRGAN)", 4)
        self.upscale.setToolTip("Agrandit l'image source par IA avant préparation : plus de pixels pour les détails "
                                "fins (recommandé si l'objet fait moins de 600 px). Résultat mis en cache.")
        self.upscale.currentIndexChanged.connect(lambda: self._ensure_upscaled())
        self.up_state = QLabel("")
        self.up_state.setProperty("muted", True)
        self.up_state.setWordWrap(True)
        f.addRow(self.auto_contrast)
        f.addRow("Luminosité :", self._pair(self.bri_sl, self.brightness))
        f.addRow("Contraste :", self._pair(self.con_sl, self.contrast))
        f.addRow("Saturation :", self._pair(self.sat_sl, self.saturation))
        f.addRow("Gamma :", self._pair(self.gam_sl, self.gamma))
        f.addRow("Netteté :", self._pair(self.sha_sl, self.sharpen))
        f.addRow("Débruitage :", self.denoise)
        f.addRow("Agrandissement IA :", self.upscale)
        f.addRow(self.up_state)
        f.addRow("Taille :", self.size)
        f.addRow("Fond de sortie :", self.background)
        note = QLabel("<i>TripoSR remplace la transparence par du gris 50 % ; les autres générateurs détourent "
                      "eux-mêmes. Conservez « Transparent » sauf besoin particulier.</i>")
        note.setWordWrap(True)
        note.setProperty("muted", True)
        f.addRow(note)
        self.auto_contrast.toggled.connect(self._schedule)
        for sp in (self.brightness, self.contrast, self.saturation, self.gamma, self.sharpen):
            sp.valueChanged.connect(self._schedule)
        self.denoise.currentIndexChanged.connect(self._schedule)
        self.size.currentIndexChanged.connect(self._schedule)
        self.background.activated.connect(self._bg_color)
        self.upscale.currentIndexChanged.connect(lambda *_: self._update_state())

    def _build_views(self, col: QVBoxLayout) -> None:
        self.sec_views = CollapsibleSection("Vues supplémentaires (multi-vues Pixal3D)", key="image_views",
                                            expanded=False)
        box = QWidget()
        vl = QGridLayout(box)
        vl.setContentsMargins(0, 0, 0, 0)
        hint = QLabel("La vue de face est l'image principale. Ajoutez le même objet vu de gauche, de dos et de droite "
                      "(même échelle, même éclairage, fond simple) : l'arrière et les profondeurs ne sont plus "
                      "inventés. Utilisé par le générateur « Pixal3D multi-vues ».")
        hint.setWordWrap(True)
        hint.setProperty("muted", True)
        vl.addWidget(hint, 0, 0, 1, 3)
        self.view_thumbs: dict[str, QLabel] = {}
        for c, (key, label) in enumerate(VIEW_LABELS.items()):
            thumb = QLabel(label)
            thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
            thumb.setFixedSize(104, 104)
            thumb.setStyleSheet(f"background:{THEME['input']}; border:1px dashed {THEME['border_hi']}; "
                                f"border-radius:6px; color:{THEME['faint']}")
            imp_v = QPushButton("Importer…")
            imp_v.setToolTip(f"Importer la vue « {label} »")
            imp_v.clicked.connect(lambda _=False, k=key: self._import_view(k))
            rm = QPushButton("Retirer")
            rm.clicked.connect(lambda _=False, k=key: self._remove_view(k))
            vl.addWidget(thumb, 1, c, Qt.AlignmentFlag.AlignHCenter)
            vl.addWidget(imp_v, 2, c)
            vl.addWidget(rm, 3, c)
            self.view_thumbs[key] = thumb
        mirror = QPushButton("Dos = miroir de la face")
        mirror.setToolTip("Objets plats dont le dos ressemble à la face retournée (cassette, médaille, carte, "
                          "panneau) : la vue de dos est la face préparée, retournée horizontalement. Rien n'est "
                          "inventé. À éviter si le dos est différent : importez plutôt une vraie photo.")
        mirror.clicked.connect(self._mirror_back)
        vl.addWidget(mirror, 4, 0, 1, 3)
        self.sec_views.add(box)
        col.addWidget(self.sec_views)

    def _build_analysis(self, col: QVBoxLayout) -> None:
        self.sec_analysis = CollapsibleSection("Analyse IA", key="image_analysis", expanded=False)
        box = QWidget()
        fl = QVBoxLayout(box)
        fl.setContentsMargins(0, 0, 0, 0)
        arow = QHBoxLayout()
        self.analyze_btn = QPushButton("Analyser l'image")
        self.analyze_btn.clicked.connect(self._analyze)
        self.apply_reco_btn = QPushButton("Appliquer la recommandation")
        self.apply_reco_btn.setToolTip("Jamais automatique : applique le pré-réglage proposé par l'analyse.")
        self.apply_reco_btn.setEnabled(False)
        self.apply_reco_btn.clicked.connect(self._apply_reco)
        arow.addWidget(self.analyze_btn)
        arow.addWidget(self.apply_reco_btn)
        arow.addStretch(1)
        fl.addLayout(arow)
        self.analysis_label = QLabel("Identifie l'objet, relief / ronde-bosse, symétrie, parties fines, vue et fond, "
                                     "puis propose le générateur et les réglages adaptés (IA locale).")
        self.analysis_label.setWordWrap(True)
        self.analysis_label.setProperty("muted", True)
        self.analysis_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        fl.addWidget(self.analysis_label)
        self.sec_analysis.add(box)
        col.addWidget(self.sec_analysis)

    @staticmethod
    def _pair(a: QWidget, b: QWidget) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.addWidget(a, 1)
        b.setFixedWidth(80)
        h.addWidget(b)
        return w

    # ---- réglages <-> widgets ----------------------------------------------------------------
    def settings(self) -> PrepSettings:
        bg = self.background.currentData()
        return PrepSettings(
            bg_mode=self.bg_mode.currentData(), plain_tolerance=self.tolerance.value(),
            alpha_threshold=self.alpha_threshold.value(), mask_grow=self.mask_grow.value(),
            edge_feather=self.feather.value(), fill_holes=self.fill_holes.isChecked(),
            keep_largest=self.keep_largest.isChecked(), auto_crop=self.auto_crop.isChecked(),
            manual_crop=self._manual_crop, margin=self.margin.value(), rotation=self.rotation.value(),
            flip_h=self.flip.isChecked(), auto_contrast=self.auto_contrast.isChecked(),
            brightness=self.brightness.value(), contrast=self.contrast.value(), saturation=self.saturation.value(),
            gamma=self.gamma.value(), sharpen=self.sharpen.value(), denoise=self.denoise.currentData(),
            size=self.size.currentData(), background=self._custom_bg if bg == "custom" else bg,
            upscale=self.upscale.currentData())

    def _load_settings(self, s: PrepSettings) -> None:
        self._loading = True
        self.bg_mode.setCurrentIndex(max(0, self.bg_mode.findData(s.bg_mode)))
        self.tolerance.setValue(int(s.plain_tolerance))
        self.alpha_threshold.setValue(s.alpha_threshold)
        self.mask_grow.setValue(s.mask_grow)
        self.feather.setValue(s.edge_feather)
        self.fill_holes.setChecked(s.fill_holes)
        self.keep_largest.setChecked(s.keep_largest)
        self.auto_crop.setChecked(s.auto_crop)
        self._manual_crop = tuple(s.manual_crop) if s.manual_crop else None
        self.margin.setValue(s.margin)
        self.rotation.setValue(s.rotation)
        self.flip.setChecked(s.flip_h)
        self.auto_contrast.setChecked(s.auto_contrast)
        self.brightness.setValue(s.brightness)
        self.contrast.setValue(s.contrast)
        self.saturation.setValue(s.saturation)
        self.gamma.setValue(s.gamma)
        self.sharpen.setValue(s.sharpen)
        self.denoise.setCurrentIndex(max(0, self.denoise.findData(s.denoise)))
        self.size.setCurrentIndex(max(0, self.size.findData(s.size)))
        self.upscale.blockSignals(True)
        self.upscale.setCurrentIndex(max(0, self.upscale.findData(s.upscale)))
        self.upscale.blockSignals(False)
        idx = self.background.findData(s.background)
        if idx < 0:
            self._custom_bg = s.background
            idx = self.background.findData("custom")
        self.background.setCurrentIndex(idx)
        self._loading = False
        self._sync_ai_row()
        self._update_crop_label()
        self._update_state()

    # ---- état affiché : résumés des sections, enregistrement, source --------------------------------------------
    def _changed(self, s: PrepSettings) -> dict[str, list[str]]:
        """Réglages qui diffèrent des valeurs par défaut, par section (libellés lisibles)."""
        d = PrepSettings()
        out: dict[str, list[str]] = {"mask": [], "orientation": [], "colors": []}

        def add(sec: str, cond: bool, text: str) -> None:
            if cond:
                out[sec].append(text)
        add("mask", s.plain_tolerance != d.plain_tolerance, f"tolérance {_num(s.plain_tolerance)}")
        add("mask", s.alpha_threshold != d.alpha_threshold, f"seuil alpha {s.alpha_threshold}")
        add("mask", s.mask_grow != d.mask_grow, f"bord {s.mask_grow:+d} px")
        add("mask", abs(s.edge_feather - d.edge_feather) > 1e-9, f"adoucissement {_num(s.edge_feather)}")
        add("mask", s.fill_holes, "trous bouchés")
        add("mask", s.keep_largest, "plus grand objet seul")
        add("orientation", abs(s.rotation) > 1e-9, f"rotation {_num(s.rotation)}°")
        add("orientation", s.flip_h, "miroir")
        add("colors", s.auto_contrast, "contraste auto")
        for key, label in (("brightness", "luminosité"), ("contrast", "contraste"), ("saturation", "saturation"),
                           ("gamma", "gamma"), ("sharpen", "netteté")):
            add("colors", abs(getattr(s, key) - getattr(d, key)) > 1e-9, f"{label} {_num(getattr(s, key))}")
        add("colors", s.denoise != d.denoise, f"débruitage {s.denoise}")
        add("colors", s.upscale != d.upscale, f"agrandissement ×{s.upscale}")
        add("colors", s.size != d.size, f"taille {s.size} px")
        add("colors", s.background != d.background, f"fond {s.background}")
        return out

    def _update_summaries(self, s: PrepSettings) -> None:
        changed = self._changed(s)
        for sec, key in ((self.sec_mask, "mask"), (self.sec_orient, "orientation"), (self.sec_colors, "colors")):
            items = changed[key]
            sec.set_summary(("⚠ modifié : " + ", ".join(items)) if items else "réglages par défaut")
        ps = self.ctx.project
        views = [VIEW_LABELS[k] for k in VIEW_LABELS if ps and ps.project.extra_views.get(k)]
        self.sec_views.set_summary(", ".join(views) if views else "aucune")

    def _is_dirty(self) -> bool | None:
        """None : rien à enregistrer (pas d'image) ; True : l'aperçu diffère de l'image préparée enregistrée."""
        ps = self.ctx.project
        if not ps or not ps.project.source_image:
            return None
        prepared = ps.abs(ps.project.prepared_image) if ps.project.prepared_image else None
        if not prepared or not prepared.exists():
            return True
        return _settings_key(self.settings()) != _settings_key(ps.project.prep_settings)

    def _update_state(self) -> None:
        if self._loading or not hasattr(self, "source_note"):
            return
        s = self.settings()
        self._update_summaries(s)
        ps = self.ctx.project
        dirty = self._is_dirty()
        prepared = ps.abs(ps.project.prepared_image) if ps and ps.project.prepared_image else None
        has_prepared = bool(prepared and prepared.exists())
        if dirty is None:
            self.state_badge.set_state("none", "Aucune image")
        elif not has_prepared:
            self.state_badge.set_state("unsaved", "Pas encore enregistrée")
        elif dirty:
            self.state_badge.set_state("unsaved", "Modifiée, non enregistrée")
        else:
            self.state_badge.set_state("saved", "Enregistrée")
        choice = ps.project.input_choice if ps else "prepared"
        self.source_combo.setCurrentIndex(max(0, self.source_combo.findData(choice)))
        if not ps or not ps.project.source_image:
            note, warn = "", False
        elif choice == "prepared" and not has_prepared:
            note, warn = "Aucune image préparée enregistrée : la génération utilisera l'image originale.", True
        elif choice == "prepared" and dirty:
            note, warn = ("La génération utilisera la dernière image préparée enregistrée : les modifications en "
                          "cours ne seront pas prises en compte tant qu'elles ne sont pas enregistrées."), True
        elif choice == "prepared":
            note, warn = "L'image préparée enregistrée est à jour : c'est elle que la génération utilisera.", False
        else:
            note, warn = f"Utilisée : {ps.project.source_image} (réglages de préparation non appliqués)", False
        self.source_note.setText(("⚠ " if warn else "") + note)
        self.source_note.setStyleSheet(f"color:{THEME['warn']};" if warn else "")

    # ---- actions --------------------------------------------------------------------------
    def _schedule(self, *_) -> None:
        if self._loading:
            return
        self._update_state()
        if self.live.isChecked():
            self.timer.start()

    def _sync_ai_row(self) -> None:
        """Le calcul du masque IA ne concerne que la méthode « IA locale »."""
        ai = self.bg_mode.currentData() == "ai"
        self.ai_btn.setVisible(ai)
        self.ai_state.setVisible(ai and bool(self.ai_state.text()))

    def _bg_mode_changed(self) -> None:
        self._sync_ai_row()
        if self.bg_mode.currentData() == "ai":
            self._compute_ai(force=False)
        self._schedule()

    def _bg_color(self) -> None:
        if self.background.currentData() == "custom":
            c = QColorDialog.getColor(parent=self, title="Couleur de fond")
            if c.isValid():
                self._custom_bg = c.name()
        self._schedule()

    def _crop_selected(self, crop) -> None:
        self._manual_crop = tuple(crop) if crop else None
        self._update_crop_label()
        self._schedule()

    def _update_crop_label(self) -> None:
        c = self._manual_crop
        self.crop_label.setText(f"Zone d'intérêt : {c[2] - c[0]}×{c[3] - c[1]} px à ({c[0]}, {c[1]})" if c else
                                "Zone d'intérêt : image entière (tracez un rectangle sur l'original)")
        self.orig.show_crop(c)

    def _work_source(self) -> Path | None:
        """Image de travail : l'agrandie (si demandée et déjà calculée), sinon l'originale."""
        ps = self.ctx.project
        if not ps or not ps.project.source_image:
            return None
        src = ps.abs(ps.project.source_image)
        factor = self.upscale.currentData() if hasattr(self, "upscale") else 1
        if factor and factor > 1:
            f = upscale_service.effective_factor(src, factor)
            up = upscale_service.cache_path(src, ps.root / "source" / "prepared", f)
            if f > 1 and up.exists():
                return up
        return src

    def _ensure_upscaled(self, then=None) -> None:
        ps = self.ctx.project
        factor = self.upscale.currentData()
        if not ps or not ps.project.source_image or factor <= 1:
            if then:
                then()
            return
        src = ps.abs(ps.project.source_image)
        if self._work_source() != src:
            if then:
                then()
            return
        self.up_state.setText("Agrandissement IA en cours (Real-ESRGAN)…")
        pdir, url, pid = ps.root / "source" / "prepared", self.ctx.cfg.comfyui_url, ps.project.project_id
        t = Task(lambda task: upscale_service.upscale(src, pdir, factor, url, pid, task.cancel), "agrandissement IA")
        t.signals.result.connect(lambda p: (self.up_state.setText(f"Agrandie : {Image.open(p).width}×{Image.open(p).height} px"),
                                            self._schedule(), then() if then else None))
        t.signals.error.connect(lambda e: (self.up_state.setText("Échec de l'agrandissement."), show_error(self, e)))
        start(t)

    def _ai_mask(self) -> Path | None:
        src = self._work_source()
        ps = self.ctx.project
        if not src or not ps:
            return None
        p = bg_removal_service.mask_cache_path(src, ps.root / "source" / "prepared")
        return p if p.exists() else None

    def apply_preset(self, partial: dict) -> None:
        """Applique un pré-réglage (réglages partiels) puis prépare l'image (après le masque IA si besoin)."""
        current = self.settings().model_dump()
        current.update({k: v for k, v in partial.items() if k in current})
        current["manual_crop"] = self._manual_crop
        self._load_settings(PrepSettings.model_validate(current))
        ps = self.ctx.project
        if not ps or not ps.project.source_image:
            return
        def after_upscale() -> None:
            if self.bg_mode.currentData() == "ai" and not self._ai_mask():
                self._compute_ai(force=False, then=self._prepare)
            else:
                self._prepare()
        self._ensure_upscaled(then=after_upscale)

    def capture_preset(self) -> dict:
        d = self.settings().model_dump()
        d.pop("manual_crop", None)   # spécifique à une image
        return d

    def _compute_ai(self, force: bool, then=None) -> None:
        ps = self.ctx.project
        if not ps or not ps.project.source_image:
            return
        if self._ai_mask() and not force:
            self.ai_state.setText("Masque IA en cache.")
            if then:
                then()
            return
        self.ai_state.setText("Calcul du masque IA dans ComfyUI…")
        self._sync_ai_row()
        self.ai_btn.setEnabled(False)
        src, pdir, url, pid = ps.abs(ps.project.source_image), ps.root / "source" / "prepared", \
            self.ctx.cfg.comfyui_url, ps.project.project_id
        t = Task(lambda task: bg_removal_service.compute_mask(src, pdir, url, pid, task.cancel, force), "détourage IA")
        t.signals.result.connect(lambda _: (self.ai_state.setText("Masque IA calculé (BiRefNet)."), self._schedule(),
                                            then() if then else None))
        t.signals.error.connect(lambda e: (self.ai_state.setText("Échec du détourage IA."), show_error(self, e)))
        t.signals.finished.connect(lambda: self.ai_btn.setEnabled(True))
        start(t)

    def _render_preview(self) -> None:
        src = self._work_source()
        if not src or not src.exists():
            return
        s = self.settings()
        try:
            img, info = image_service.render_prepared(src, s, self._ai_mask())
        except L3DError as exc:
            self.info.setText(exc.message)
            return
        mode = self.view_mode.currentData()
        shown = image_service.mask_preview(img) if mode == "mask" else \
            image_service.checker_composite(img) if mode == "checker" else img
        self.prep.set_pil(shown)
        detour = {"plain": "fond uni", "ai": "IA BiRefNet", "alpha": "alpha d'origine", "none": "aucun"}
        txt = f"Détourage : {detour.get(info['bg_mode_applied'], '?')} · objet {info['coverage'] * 100:.0f} % du cadre"
        if s.bg_mode == "ai" and not self._ai_mask():
            txt += " · masque IA non calculé"
        if info.get("warning"):
            txt += f" · ⚠ {info['warning']}"
        self.info.setText(txt)

    def _import(self) -> None:
        if not self.ctx.project:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Image source", str(Path.home()),
                                              "Images (*.png *.jpg *.jpeg *.webp)")
        if not path:
            return
        ps = self.ctx.project
        try:
            dst = image_service.import_original(Path(path), ps.root, ps.project.asset_slug)
            ps.project.source_image = ps.rel(dst)
            ps.project.prepared_image = None
            ps.project.prep_settings.manual_crop = None
            # Nouvel objet : l'analyse, les vues supplémentaires et les vues générées de l'image précédente ne
            # s'appliquent plus (sinon une vue de dos d'un autre objet partait en génération multi-vues).
            # Les fichiers restent sur disque.
            stale = {"analysis": ps.project.analysis is not None, "advanced": bool(ps.project.advanced),
                     "extra_views": sorted(ps.project.extra_views)}
            ps.project.analysis = None
            ps.project.advanced = None
            ps.project.extra_views = {}
            ps.save()
            LOG.info("image_view", "image_imported", data={"file": ps.rel(dst), "reset": stale})
            self.refresh()
            self._prepare()
        except L3DError as exc:
            show_error(self, exc)

    def _analyze(self) -> None:
        ps = self.ctx.project
        src = self._work_source()
        if not ps or not src:
            return
        image = ps.abs(ps.project.prepared_image) if ps.project.prepared_image else src
        self.analyze_btn.setEnabled(False)
        self.analysis_label.setText("Analyse en cours (premier lancement : chargement du modèle, ~30 s)…")
        url, pid = self.ctx.cfg.comfyui_url, ps.project.project_id
        t = Task(lambda task: analysis_service.analyze(image, url, pid, task.cancel), "analyse IA")
        t.signals.result.connect(self._analysis_done)
        t.signals.error.connect(lambda e: (self.analysis_label.setText("Échec de l'analyse."), show_error(self, e)))
        t.signals.finished.connect(lambda: self.analyze_btn.setEnabled(True))
        start(t)

    def _analysis_done(self, data: dict) -> None:
        ps = self.ctx.project
        if ps:
            ps.project.analysis = data
            ps.save()
        self._show_analysis(data)

    def _show_analysis(self, a: dict | None) -> None:
        if not a:
            self.apply_reco_btn.setEnabled(False)
            self.sec_analysis.set_summary("non lancée")
            return
        reco = a.get("recommendation", {})
        form = {"relief": "relief (vu de face)", "ronde_bosse": "ronde-bosse (volume complet)"}.get(a.get("form"), "?")
        sym = a.get("symmetry", "?") + (f" ({a['symmetry_axis']})" if a.get("symmetry_axis") else "")
        preset = reco.get("preset", "")
        lines = [f"<b>{a.get('object', '?')}</b> — {a.get('description', '')}",
                 f"Forme : {form} · Catégorie : {a.get('category', '?')} · Symétrie : {sym} · Vue : {a.get('view', '?')} "
                 f"· Matériau : {a.get('material', '?')} · Confiance : {float(a.get('confidence') or 0):.0%}"]
        if a.get("thin_parts"):
            lines.append(f"Parties fines : {a.get('thin_parts_detail') or 'oui'}")
        lines += [f"<span style='color:{THEME['accent_hi']}'>• " + n + "</span>" for n in reco.get("notes", [])]
        extra = []
        if reco.get("params", {}).get("target_resolution"):
            extra.append(f"résolution {reco['params']['target_resolution']}")
        sym_label = {"x": "symétriser (moitié droite)", "x_neg": "symétriser (moitié gauche)"}
        if reco.get("mesh", {}).get("symmetrize") in sym_label:
            extra.append(sym_label[reco["mesh"]["symmetrize"]])
        if reco.get("mesh", {}).get("flat_back") is False:
            extra.append("sans dos plat")
        lines.append(f"<b>Recommandation :</b> pré-réglage « {analysis_service.preset_label(preset)} »"
                     + (" · " + " · ".join(extra) if extra else ""))
        self.analysis_label.setProperty("muted", False)
        self.analysis_label.style().polish(self.analysis_label)
        self.analysis_label.setText("<br>".join(lines))
        self.apply_reco_btn.setEnabled(bool(preset))
        self.sec_analysis.set_summary(f"« {a.get('object', '?')}, {form.split(' (')[0]}, symétrie {a.get('symmetry', '?')} »")

    def _apply_reco(self) -> None:
        ps = self.ctx.project
        if ps and ps.project.analysis:
            self.ctx.recommendationRequested.emit(ps.project.analysis.get("recommendation", {}))

    def _import_view(self, key: str) -> None:
        ps = self.ctx.project
        if not ps:
            return
        path, _ = QFileDialog.getOpenFileName(self, f"Vue « {key} »", str(Path.home()), "Images (*.png *.jpg *.jpeg *.webp)")
        if not path:
            return
        try:
            image_service.load_image(Path(path))
            dst = unique_path(ps.root / "source" / "views" / f"{key}{Path(path).suffix.lower()}")
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, dst)
            ps.project.extra_views[key] = ps.rel(dst)
            ps.save()
            LOG.info("image_view", "extra_view_imported", data={"view": key, "file": ps.rel(dst)})
        except L3DError as exc:
            show_error(self, exc)
        self._refresh_views()
        self.ctx.inputChanged.emit()

    def _mirror_back(self) -> None:
        ps = self.ctx.project
        src = ps.abs(ps.project.prepared_image) if ps and ps.project.prepared_image else None
        if not src or not src.exists():
            QMessageBox.information(self, "Dos = miroir de la face", "Enregistrez d'abord l'image préparée.")
            return
        dst = unique_path(ps.root / "source" / "views" / "back_miroir.png")
        dst.parent.mkdir(parents=True, exist_ok=True)
        ImageOps.mirror(image_service.load_image(src)).save(dst)
        ps.project.extra_views["back"] = ps.rel(dst)
        ps.save()
        LOG.info("image_view", "extra_view_mirrored", data={"view": "back", "file": ps.rel(dst), "source": ps.rel(src)})
        self._refresh_views()
        self.ctx.inputChanged.emit()

    def _remove_view(self, key: str) -> None:
        ps = self.ctx.project
        if ps and ps.project.extra_views.pop(key, None):
            ps.save()
        self._refresh_views()
        self.ctx.inputChanged.emit()

    def _refresh_views(self) -> None:
        ps = self.ctx.project
        for key, thumb in self.view_thumbs.items():
            rel = ps.project.extra_views.get(key) if ps else None
            path = ps.abs(rel) if rel else None
            if path and path.exists():
                pm = QPixmap(str(path)).scaled(100, 100, Qt.AspectRatioMode.KeepAspectRatio,
                                               Qt.TransformationMode.SmoothTransformation)
                thumb.setPixmap(pm)
            else:
                thumb.setPixmap(QPixmap())
                thumb.setText(VIEW_LABELS[key])
        if hasattr(self, "sec_mask"):
            self._update_summaries(self.settings())

    def _reset(self) -> None:
        self._load_settings(PrepSettings())
        self._schedule()

    def _prepare(self) -> None:
        ps = self.ctx.project
        if not ps or not ps.project.source_image:
            return
        s = self.settings()
        try:
            out = image_service.prepare(self._work_source(), ps.root / "source" / "prepared", s,
                                        ai_alpha=self._ai_mask())
            ps.project.prepared_image = ps.rel(out)
            ps.project.prep_settings = s
            if ps.project.input_choice == "original":
                ps.project.input_choice = "prepared"
            ps.save()
            self.saved_label.setText(f"Enregistrée : {ps.rel(out)} (réglages dans {out.with_suffix('.prep.json').name})")
            LOG.info("image_view", "image_prepared", data={"file": ps.rel(out), "settings": s.model_dump()})
        except L3DError as exc:
            show_error(self, exc)
        self._render_preview()
        self._update_state()
        self.ctx.inputChanged.emit()

    def _set_choice_key(self, key: str) -> None:
        ps = self.ctx.project
        if ps and key and ps.project.input_choice != key:
            ps.project.input_choice = key
            ps.save()
            LOG.info("image_view", "input_choice", data={"choice": key})
            self.ctx.inputChanged.emit()
        self._update_state()

    def refresh(self) -> None:
        ps = self.ctx.project
        self.setEnabled(ps is not None)
        if not ps:
            self.orig.set_pil(None)
            self.prep.set_pil(None)
            self.info.setText("")
            self.file_label.setText("Aucun projet ouvert")
            self.warn_label.hide()
            self._update_state()
            return
        self._load_settings(ps.project.prep_settings)
        self._refresh_views()
        self._show_analysis(ps.project.analysis)
        self.saved_label.setText(f"Enregistrée : {ps.project.prepared_image}" if ps.project.prepared_image else "")
        src = ps.abs(ps.project.source_image)
        if not src or not src.exists():
            self.orig.set_pil(None, "Aucune image")
            self.prep.set_pil(None, "Importez une image pour commencer.")
            self.file_label.setText("Aucune image")
            self.warn_label.hide()
            self._update_state()
            return
        img = image_service.load_image(src)
        self.file_label.setText(f"{src.name} · {img.width}×{img.height} px")
        self.file_label.setToolTip(str(src))
        self.orig.set_pil(img)
        self.orig.show_crop(self._manual_crop)
        self.ai_state.setText("Masque IA en cache." if self._ai_mask() else "")
        self._sync_ai_row()
        try:
            rep = image_service.analyze(src)
            warnings = rep.warnings
        except L3DError as exc:
            warnings = [exc.message]
        self.warn_label.setText("\n".join("⚠ " + w for w in warnings))
        self.warn_label.setVisible(bool(warnings))
        self._update_state()
        self._render_preview()
