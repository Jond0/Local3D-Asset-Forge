"""Fenêtre « Formes CAO… » : édite un TRAVAIL CAO (app.geometry.travail) avant de construire une nouvelle version.

Deux origines, jamais confondues :
- description d'un run (`ShapesEditor(ctx, run)`) : aucune image n'est lue ni analysée ; l'image de référence n'est
  affichée que si son empreinte est celle de la description ;
- travail issu de l'analyse de la photo choisie, ou repris / importé (`ShapesEditor(ctx, travail=…)`) : l'analyse a
  eu lieu AVANT, une fois, sur le fichier affiché en tête de fenêtre.

Rien n'est écrit à l'ouverture. « Enregistrer le travail » écrit le travail modifiable du projet
(metadata/cad_travaux/) sans construire ; « Construire une nouvelle version » produit une description immuable
(révision N+1 liée à son parent) construite dans un nouveau run par le générateur pièces CAO, sans relire l'image.
L'ébauche 3D est une prévisualisation hors run (dossier temporaire), marquée périmée dès qu'une forme change.

Repère de l'aperçu : coordonnées de scène = pixels de l'image source (centres des pixels aux coordonnées entières).
Molette = zoom, bouton droit ou du milieu = déplacer la vue : aucune coordonnée enregistrée ne change.
"""
from __future__ import annotations

import hashlib
import math
import shutil
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QBrush, QColor, QKeySequence, QPainterPath, QPen, QPixmap, QPolygonF, QShortcut
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
                               QGraphicsEllipseItem, QGraphicsPathItem, QGraphicsPixmapItem, QGraphicsRectItem,
                               QGraphicsScene, QGraphicsSimpleTextItem, QGraphicsView, QGridLayout, QGroupBox,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
                               QPlainTextEdit, QPushButton, QScrollArea, QSplitter, QTabWidget, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout, QWidget)

from app.core.logging import LOG
from app.geometry import design as D
from app.geometry import primitives as G
from app.geometry import travail as T
from app.ui.theme import THEME
from app.ui.widgets.status_badge import StatusBadge

ROLE_COLORS = {"volume_principal": "#35C2E0", "ouverture_traversante": "#5BD16B", "creux": "#F0975A",
               "relief": "#B48CF0", "detail_ignore": "#7A808B", "indetermine": "#F0C75E"}
LEVEL_SYMBOL = {"bloquant": "✕", "avertissement": "⚠", "information": "ℹ"}
LEVEL_COLOR = {"bloquant": "error", "avertissement": "warn", "information": "dim"}
UNITS = (("relative", "relative (× L)"), ("mm", "mm"))
PROVENANCE_FR = {"mesuree_px": "mesurée (px)", "derivee_des_pixels": "dérivée des pixels",
                 "estimee": "hypothèse à confirmer", "choix_utilisateur": "choix", "fournie": "fournie",
                 "calculee_par_calibration": "calculée (calibration)"}
HANDLE_PX = 9
IA_TIP = ("L'IA d'analyse (Qwen3-VL, locale) propose les pièces de toute l'image (objet par objet pour une planche de "
          "pièces sur fond uni). Contours recalés sur les pixels quand c'est possible ; rôles proposés souvent "
          "incertains : tout reste à vérifier.")


def prov(value) -> str:
    return PROVENANCE_FR.get(value, str(value))


def reference_status(ps, doc: dict) -> tuple[Path | None, str]:
    """(image à afficher ou None, message) : jamais une autre image que celle analysée (empreinte vérifiée)."""
    src = doc.get("source", {})
    rel = src.get("fichier_projet")
    path = ps.abs(rel) if ps is not None and rel and not Path(rel).is_absolute() else (Path(rel) if rel else None)
    if path is None or not path.exists():
        return None, "Image de référence absente : contours affichés seuls (le document reste utilisable)."
    if src.get("sha256") and hashlib.sha256(path.read_bytes()).hexdigest() != src["sha256"]:
        return None, "Image du projet différente de celle analysée (empreinte) : non affichée ; contours seuls."
    return path, ""


def orientation_text(g: dict) -> str:
    """Orientation explicite d'un rectangle : la largeur suit l'axe de l'angle (horizontal à 0°)."""
    if g.get("type") != "rectangle":
        return ""
    a = g.get("angle", 0.0)
    axis = "largeur = axe horizontal" if abs(a) < 0.05 else f"largeur le long de l'axe incliné de {a:.1f}°"
    return f"<br>{g['largeur']:.1f} × {g['hauteur']:.1f} px · angle {a:.1f}° · {axis}"


def content_sha(doc: dict) -> str:
    """Empreinte du contenu constructif (pièces, contours, épaisseurs, calibration, repère)."""
    return D.canonical_sha({k: doc.get(k) for k in ("pieces", "contours", "epaisseur", "calibration", "repere")})


def _path(points) -> QPainterPath:
    p = QPainterPath()
    p.addPolygon(QPolygonF([QPointF(float(x), float(y)) for x, y in points]))
    p.closeSubpath()
    return p


class _View(QGraphicsView):
    def __init__(self, editor: "ShapesEditor") -> None:
        super().__init__()
        self.editor = editor
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setBackgroundBrush(QColor(THEME["input"]))
        self.setMouseTracking(True)
        self._pan = None
        self._drag = None

    def wheelEvent(self, event) -> None:  # noqa: N802
        """Zoom ancré sous le curseur : le point de l'image sous la souris y reste (calcul explicite, indépendant du
        suivi des mouvements de souris par Qt)."""
        pos = event.position().toPoint()
        before = self.mapToScene(pos)
        f = 1.2 ** (event.angleDelta().y() / 120)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.NoAnchor)
        self.scale(f, f)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        d = self.mapFromScene(before) - pos
        self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() + d.x())
        self.verticalScrollBar().setValue(self.verticalScrollBar().value() + d.y())
        event.accept()

    def zoom_factor(self) -> float:
        return self.transform().m11()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton):
            self._pan = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        ed = self.editor
        pt = self.mapToScene(event.position().toPoint())
        x, y = pt.x(), pt.y()
        if ed.calibrating is not None:
            ed.calibration_point(pt)
            return
        if ed.tool in ("ellipse", "rectangle", "zone"):
            self._drag = {"kind": "create", "start": (x, y)}
            return
        under = ed.shape_at(x, y, 5.0 / max(self.zoom_factor(), 1e-9))
        for item in self.items(event.position().toPoint()):
            if item.data(0) == "handle":
                fid = item.data(1)
                if item.data(2) == "centre" and under not in (None, fid):
                    continue                    # une forme plus petite sous le centre : on la sélectionne
                self._drag = {"kind": "handle", "id": fid, "name": item.data(2), "before": ed.work.begin(),
                              "orig": T.forme(ed.t, fid)["geometrie"]}
                return
        fid = under
        ed.select(fid)
        if fid is not None:
            self._drag = {"kind": "move", "id": fid, "start": (x, y), "before": ed.work.begin(),
                          "orig": T.forme(ed.t, fid)["geometrie"]}

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        pt = self.mapToScene(event.position().toPoint())
        self.editor.show_cursor(pt.x(), pt.y())
        if self._pan is not None:
            d = event.position() - self._pan
            self._pan = event.position()
            self.horizontalScrollBar().setValue(self.horizontalScrollBar().value() - int(d.x()))
            self.verticalScrollBar().setValue(self.verticalScrollBar().value() - int(d.y()))
            return
        d = self._drag
        if d is None:
            return
        x, y = pt.x(), pt.y()
        ed = self.editor
        if d["kind"] == "create":
            ed.show_temp((G.ellipse_from_box if ed.tool == "ellipse" else G.rectangle_from_box)(*d["start"], x, y),
                         zone=ed.tool == "zone")
        elif d["kind"] == "move":
            if math.hypot(x - d["start"][0], y - d["start"][1]) * self.zoom_factor() < 2:
                return                                      # un simple clic ne déplace rien
            ed.live_geometry(d["id"], G.translated(d["orig"], x - d["start"][0], y - d["start"][1]))
        elif d["kind"] == "handle":
            ed.live_geometry(d["id"], G.drag_handle(d["orig"], d["name"], x, y))

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self._pan is not None and event.button() in (Qt.MouseButton.MiddleButton, Qt.MouseButton.RightButton):
            self._pan = None
            self.unsetCursor()
            return
        d, self._drag = self._drag, None
        if d is None or event.button() != Qt.MouseButton.LeftButton:
            return
        ed = self.editor
        pt = self.mapToScene(event.position().toPoint())
        if d["kind"] == "create":
            ed.show_temp(None)
            x0, y0 = d["start"]
            if abs(pt.x() - x0) < 2 and abs(pt.y() - y0) < 2:
                return
            if ed.tool == "zone":
                ed.set_tool("select")
                ed.request_zone([x0, y0, pt.x(), pt.y()])
                return
            g = (G.ellipse_from_box if ed.tool == "ellipse" else G.rectangle_from_box)(x0, y0, pt.x(), pt.y())
            fid = ed.work.add(g)
            ed.set_tool("select")
            ed._selected = fid
            ed.refresh()
            ed.role_combo.setFocus()
        else:
            ed.work.end(d["before"], "deplacer" if d["kind"] == "move" else f"poignee_{d['name']}", d["id"],
                        {"geometrie": T.forme(ed.t, d["id"])["geometrie"]})
            ed.refresh()


class ShapesEditor(QDialog):
    def __init__(self, ctx, run=None, on_build: Callable[[dict], str | None] | None = None, parent=None, *,
                 travail: dict | None = None, travail_path: Path | None = None, notes: list[str] | None = None,
                 saved: bool = False, suggester: Callable[..., dict] | None = None) -> None:
        super().__init__(parent)
        self.ctx, self.run, self.on_build = ctx, run, on_build
        self.suggester = suggester or self._default_suggester         # tests : IA remplacée par une réponse fixe
        self._ia_job: dict | None = None
        self._ia_used = False
        self._zone_items: list = []
        self._zone_selected: str | None = None
        self.ps = ctx.project
        if travail is None:                                  # description d'un run : aucune analyse d'image
            self.design_path = self.ps.abs(run.run_dir) / "cad" / "cad_design.json"
            doc = D.load_design(self.design_path)            # lecture seule
            travail = T.from_design(doc, run.run_id, self.ps.rel(self.design_path))
        self.t = travail
        self.travail_path = travail_path
        self.work = T.Work(travail)
        if not saved and travail_path is None and travail["origine"]["type"] != "description_run":
            self.work.saved_state = None                     # travail neuf : rien d'enregistré encore
        base = travail.get("base_design") or {}
        self.source = base.get("doc")                        # description d'origine (None : nouveau travail)
        self.notes = notes or []
        self.issues: list[dict] = []
        self.calibrating: list | None = None
        self.tool = "select"
        self._force_close = False
        self._built = False
        self._items: dict[str, QGraphicsPathItem] = {}
        self._labels: dict[str, QGraphicsSimpleTextItem] = {}
        self._handles: list = []
        self._temp = None
        self._tree: dict[str, QTreeWidgetItem] = {}
        self._selected: str | None = None
        self._updating = False
        self._preview: dict | None = None                     # {sha, dossier, rapport}
        self._preview_job: dict | None = None
        self._tmp_root = Path(tempfile.mkdtemp(prefix="local3d_apercu_cao_"))
        self.setWindowTitle(self._title())
        self.resize(1440, 880)
        self._build_ui()
        self._draw_reference()
        self.refresh()
        QTimer.singleShot(0, self.fit)

    # ---- interface -----------------------------------------------------------------------------------------------
    def _title(self) -> str:
        o = self.t["origine"]
        if o["type"] == "description_run":
            return f"Formes CAO — {o.get('run_id')} · révision {o.get('revision')} ({o.get('run_id')})"
        return f"Formes CAO — travail {self.t.get('nom') or self.t['travail_id']}"

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        split = QSplitter(Qt.Orientation.Horizontal)
        lay.addWidget(split, 1)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        self.source_label = QLabel("")
        self.source_label.setWordWrap(True)
        ll.addWidget(self.source_label)
        bar = QHBoxLayout()
        self.tool_btns = {}
        for key, label in (("select", "Sélection"), ("ellipse", "+ Ellipse / cercle"), ("rectangle", "+ Rectangle"),
                           ("zone", "+ Zone IA")):
            b = QPushButton(label)
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, k=key: self.set_tool(k))
            bar.addWidget(b)
            self.tool_btns[key] = b
        self.tool_btns["select"].setChecked(True)
        self.tool_btns["zone"].setToolTip("Tracez une zone : l'IA d'analyse (locale) propose les pièces qu'elle y voit. "
                                          "Propositions à vérifier une par une ; le reste du travail ne change pas.")
        self.ia_btn = QPushButton("Suggestions IA")
        self.ia_btn.setToolTip(IA_TIP)
        self.ia_btn.clicked.connect(lambda: self.request_suggestions())
        self.ia_stop = QPushButton("Arrêter")
        self.ia_stop.setVisible(False)
        self.ia_stop.clicked.connect(self.stop_suggestions)
        self.undo_btn = QPushButton("Annuler")
        self.undo_btn.clicked.connect(self.undo)
        self.redo_btn = QPushButton("Rétablir")
        self.redo_btn.clicked.connect(self.redo)
        self.fit_btn = QPushButton("Ajuster")
        self.fit_btn.clicked.connect(self.fit)
        self.calib_btn = QPushButton("Calibrer (2 points)…")
        self.calib_btn.setToolTip("Cliquez deux points de l'image puis saisissez leur distance réelle. "
                                  + D.CALIBRATION_SCOPE.capitalize() + ".")
        self.calib_btn.clicked.connect(self.start_calibration)
        self.show_excluded = QCheckBox("Exclues")
        self.show_excluded.setChecked(True)
        self.show_excluded.toggled.connect(lambda: self.refresh())
        self.show_image = QCheckBox("Image")
        self.show_image.setChecked(True)
        self.show_image.toggled.connect(lambda on: self._pixmap is not None and self._pixmap.setVisible(on))
        for w in (self.undo_btn, self.redo_btn, self.fit_btn, self.calib_btn, self.show_excluded, self.show_image):
            bar.addWidget(w)
        bar.addStretch(1)
        ll.addLayout(bar)
        bar2 = QHBoxLayout()
        bar2.addWidget(self.ia_btn)
        bar2.addWidget(self.ia_stop)
        self.ia_state = QLabel("IA locale (Qwen3-VL) : propositions à vérifier une par une.")
        self.ia_state.setWordWrap(True)
        self.ia_state.setProperty("muted", True)
        bar2.addWidget(self.ia_state, 1)
        ll.addLayout(bar2)
        self.ref_note = QLabel("")
        self.ref_note.setWordWrap(True)
        self.ref_note.setStyleSheet(f"color:{THEME['warn']}")
        ll.addWidget(self.ref_note)
        self.scene = QGraphicsScene(self)
        self.view = _View(self)
        self.view.setScene(self.scene)
        ll.addWidget(self.view, 1)
        self.cursor_label = QLabel("")
        self.cursor_label.setProperty("muted", True)
        ll.addWidget(self.cursor_label)
        split.addWidget(left)

        self.tabs = QTabWidget()
        self.tabs.setMinimumWidth(570)
        tab = QWidget()
        rl = QVBoxLayout(tab)
        rl.setContentsMargins(4, 4, 4, 4)
        self.banner = QLabel("")
        self.banner.setWordWrap(True)
        self.banner.setStyleSheet(f"color:{THEME['warn']}")
        rl.addWidget(self.banner)
        vsplit = QSplitter(Qt.Orientation.Vertical)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Élément", "État", "Rôle"])
        self.tree.setColumnWidth(0, 150)
        self.tree.setColumnWidth(1, 160)
        self.tree.setMinimumHeight(150)
        self.tree.currentItemChanged.connect(lambda cur, _old: cur and not self._updating and
                                             self.select(cur.data(0, 256), from_tree=True))
        self.tree.itemChanged.connect(self._tree_check)
        vsplit.addWidget(self.tree)
        details = QWidget()
        dl = QVBoxLayout(details)
        dl.setContentsMargins(0, 0, 4, 0)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(details)
        vsplit.addWidget(scroll)
        vsplit.setSizes([250, 520])
        rl.addWidget(vsplit, 1)

        self.sel_box = QGroupBox("Sélection")
        sl = QVBoxLayout(self.sel_box)
        self.sel_label = QLabel("—")
        self.sel_label.setWordWrap(True)
        self.sel_label.setMinimumHeight(40)
        sl.addWidget(self.sel_label)
        row = QHBoxLayout()
        row.addWidget(QLabel("Rôle :"))
        self.role_combo = QComboBox()
        for k, v in T.ROLES.items():
            self.role_combo.addItem(v, k)
        self.role_combo.activated.connect(self._role_chosen)
        row.addWidget(self.role_combo, 1)
        sl.addLayout(row)
        grid = QGridLayout()
        self.btn_validate = QPushButton("Valider")
        self.btn_validate.setToolTip("Accepter la forme et son rôle : elle entre dans la construction si son rôle "
                                     "est construit")
        self.btn_validate.clicked.connect(self.validate_selected)
        self.btn_exclude = QPushButton("Exclure")
        self.btn_exclude.clicked.connect(self.toggle_exclude)
        self.btn_delete = QPushButton("Supprimer")
        self.btn_delete.clicked.connect(self.delete_selected)
        self.btn_to_ellipse = QPushButton("→ Ellipse")
        self.btn_to_ellipse.setToolTip("Remplacer la géométrie par l'ellipse ajustée sur sa surface")
        self.btn_to_ellipse.clicked.connect(lambda: self.replace_selected("ellipse"))
        self.btn_to_rect = QPushButton("→ Rectangle")
        self.btn_to_rect.setToolTip("Remplacer la géométrie par le rectangle (éventuellement arrondi) ajusté")
        self.btn_to_rect.clicked.connect(lambda: self.replace_selected("rectangle"))
        self.btn_circle = QPushButton("Rendre circulaire")
        self.btn_circle.setToolTip("Ellipse → cercle de même aire (un cercle vu en perspective paraît elliptique)")
        self.btn_circle.clicked.connect(self.make_circle)
        self.btn_mirror = QPushButton("Symétrique ↔")
        self.btn_mirror.setToolTip("Ajoute le symétrique par rapport à l'axe vertical du volume principal qui contient "
                                   "la forme : nouvelle forme à vérifier, rien n'est imposé")
        self.btn_mirror.clicked.connect(self.mirror_selected)
        self.btn_rework = QPushButton("Retravailler (IA)")
        self.btn_rework.setToolTip("L'IA réexamine seulement la zone autour de cette forme (2,2 × sa taille) et propose "
                                   "d'autres formes à côté : vous choisissez. Le reste du travail ne change pas.")
        self.btn_rework.clicked.connect(lambda: self._selected and self.rework_shape(self._selected))
        for i, b in enumerate((self.btn_validate, self.btn_exclude, self.btn_delete, self.btn_to_ellipse,
                               self.btn_to_rect, self.btn_circle, self.btn_mirror, self.btn_rework)):
            grid.addWidget(b, i // 3, i % 3)
        sl.addLayout(grid)
        self.geom_form = QFormLayout()
        self.geom_form.setVerticalSpacing(5)
        self.geom_spins: dict[str, QDoubleSpinBox] = {}
        for key, label, lo, hi in (("cx", "Centre x (px)", -1e5, 1e5), ("cy", "Centre y (px)", -1e5, 1e5),
                                   ("a", "Demi-axe a (px)", 0.5, 1e5), ("b", "Demi-axe b (px)", 0.5, 1e5),
                                   ("angle", "Angle (°)", -360, 360), ("r", "Rayon de coin (px)", 0, 1e5)):
            s = QDoubleSpinBox()
            s.setRange(lo, hi)
            s.setDecimals(2)
            s.setKeyboardTracking(False)
            s.setMinimumHeight(26)
            s.setMinimumWidth(90)
            s.valueChanged.connect(self._geom_spin)
            self.geom_spins[key] = s
            self.geom_form.addRow(label, s)
        sl.addLayout(self.geom_form)
        drow = QHBoxLayout()
        self.depth_label = QLabel("Profondeur :")
        self.depth_value = QDoubleSpinBox()
        self.depth_value.setDecimals(4)
        self.depth_value.setRange(0.0001, 1e6)
        self.depth_value.setSingleStep(0.005)
        self.depth_unit = QComboBox()
        for key, label in UNITS:
            self.depth_unit.addItem(label, key)
        self.depth_apply = QPushButton("Choisir")
        self.depth_apply.clicked.connect(lambda: self._selected and self.set_depth(
            self._selected, self.depth_value.value(), self.depth_unit.currentData()))
        self.depth_reset = QPushButton("Hypothèse")
        self.depth_reset.setToolTip("Revenir à la valeur proposée par défaut (hypothèse à confirmer)")
        self.depth_reset.clicked.connect(lambda: self._selected and self.set_depth(self._selected, None))
        for w in (self.depth_label, self.depth_value, self.depth_unit):
            drow.addWidget(w)
        sl.addLayout(drow)
        drow2 = QHBoxLayout()
        drow2.addWidget(self.depth_apply)
        drow2.addWidget(self.depth_reset)
        sl.addLayout(drow2)
        self.depth_info = QLabel("")
        self.depth_info.setWordWrap(True)
        sl.addWidget(self.depth_info)
        self.sel_thick = QLabel("")
        self.sel_thick.setWordWrap(True)
        sl.addWidget(self.sel_thick)
        ov_row = QHBoxLayout()
        self.ov_value = QDoubleSpinBox()
        self.ov_value.setDecimals(4)
        self.ov_value.setRange(0.0001, 1e6)
        self.ov_unit = QComboBox()
        for key, label in UNITS:
            self.ov_unit.addItem(label, key)
        self.ov_apply = QPushButton("Surcharger")
        self.ov_clear = QPushButton("Revenir à l'épaisseur globale")
        self.ov_apply.clicked.connect(lambda: self._selected and self.set_override(
            self._selected, self.ov_value.value(), self.ov_unit.currentData()))
        self.ov_clear.clicked.connect(lambda: self._selected and self.clear_override(self._selected))
        for w in (QLabel("Épaisseur :"), self.ov_value, self.ov_unit):
            ov_row.addWidget(w)
        sl.addLayout(ov_row)
        ov_row2 = QHBoxLayout()
        ov_row2.addWidget(self.ov_apply)
        ov_row2.addWidget(self.ov_clear)
        sl.addLayout(ov_row2)
        self.reason = QPlainTextEdit()
        self.reason.setReadOnly(True)
        self.reason.setFixedHeight(96)
        self.reason.setStyleSheet(f"color:{THEME['dim']}")
        sl.addWidget(self.reason)
        dl.addWidget(self.sel_box)

        zbox = QGroupBox("Zones IA (retravailler une zone sans toucher au reste)")
        zl = QVBoxLayout(zbox)
        self.zones_list = QListWidget()
        self.zones_list.setMinimumHeight(70)
        self.zones_list.setMaximumHeight(130)
        self.zones_list.setWordWrap(True)
        self.zones_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.zones_list.currentItemChanged.connect(lambda cur, _old: not self._updating and
                                                   self.select_zone(cur.data(256) if cur else None))
        zl.addWidget(self.zones_list)
        zrow = QGridLayout()
        self.zone_rerun = QPushButton("Relancer l'IA…")
        self.zone_rerun.setToolTip("Nouvelle proposition de l'IA pour cette zone seulement (autre tirage, indication "
                                   "facultative) : ses suggestions non touchées sont remplacées, rien d'autre")
        self.zone_rerun.clicked.connect(lambda: self._zone_selected and self.rerun_zone(self._zone_selected))
        self.zone_ok = QPushButton("Zone vérifiée")
        self.zone_ok.clicked.connect(lambda: self._zone_selected and self.set_zone_state(self._zone_selected,
                                                                                         "verifiee"))
        self.zone_todo = QPushButton("À retravailler")
        self.zone_todo.clicked.connect(lambda: self._zone_selected and self.set_zone_state(self._zone_selected,
                                                                                           "a_retravailler"))
        self.zone_del = QPushButton("Supprimer")
        self.zone_del.setToolTip("Retire la zone et ses suggestions non touchées (les formes validées, exclues ou "
                                 "modifiées restent)")
        self.zone_del.clicked.connect(lambda: self._zone_selected and self.delete_zone(self._zone_selected))
        for i, w in enumerate((self.zone_rerun, self.zone_del, self.zone_ok, self.zone_todo)):
            zrow.addWidget(w, i // 2, i % 2)
        zl.addLayout(zrow)
        dl.addWidget(zbox)

        glob = QGroupBox("Épaisseur et calibration (non mesurées sur une seule photo)")
        gf = QFormLayout(glob)
        self.g_value = QDoubleSpinBox()
        self.g_value.setDecimals(4)
        self.g_value.setRange(0.0001, 1e6)
        self.g_unit = QComboBox()
        for key, label in UNITS:
            self.g_unit.addItem(label, key)
        g_apply = QPushButton("Appliquer")
        g_apply.clicked.connect(lambda: self.set_global_thickness(self.g_value.value(), self.g_unit.currentData()))
        grow = QHBoxLayout()
        grow.addWidget(self.g_value)
        grow.addWidget(self.g_unit)
        grow.addWidget(g_apply)
        self.g_info = QLabel("")
        self.g_info.setWordWrap(True)
        gf.addRow("Épaisseur globale :", grow)
        gf.addRow(self.g_info)
        self.cal_label = QLabel("")
        self.cal_label.setWordWrap(True)
        self.cal_remove = QPushButton("Supprimer la calibration")
        self.cal_remove.clicked.connect(lambda: self.remove_calibration())
        gf.addRow("Calibration :", self.cal_label)
        gf.addRow(self.cal_remove)
        dl.addWidget(glob)
        self.messages = QListWidget()
        self.messages.setMinimumHeight(140)
        self.messages.setWordWrap(True)
        self.messages.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.messages.itemClicked.connect(lambda it: it.data(256) and self.select(self.element_of(it.data(256))))
        dl.addWidget(self.messages)
        dl.addStretch(1)
        self.tabs.addTab(tab, "Formes")

        tab3 = QWidget()
        l3 = QVBoxLayout(tab3)
        prow = QHBoxLayout()
        self.preview_btn = QPushButton("Actualiser l'ébauche")
        self.preview_btn.setToolTip("Construit, hors run, ce qui SERAIT construit maintenant (formes validées)")
        self.preview_btn.clicked.connect(self.refresh_preview)
        self.preview_state = QLabel("Aucune ébauche : cliquer « Actualiser l'ébauche ».")
        self.preview_state.setWordWrap(True)
        prow.addWidget(self.preview_btn)
        prow.addWidget(self.preview_state, 1)
        l3.addLayout(prow)
        from app.ui.widgets.viewer import GlbViewer
        self.viewer = GlbViewer()
        psplit = QSplitter(Qt.Orientation.Vertical)
        psplit.addWidget(self.viewer)
        self.report = QPlainTextEdit()
        self.report.setReadOnly(True)
        self.report.setPlainText(T.LIMITS)
        psplit.addWidget(self.report)
        psplit.setSizes([480, 300])
        l3.addWidget(psplit, 1)
        self.tabs.addTab(tab3, "Ébauche 3D")
        split.addWidget(self.tabs)
        split.setSizes([880, 560])

        foot = QHBoxLayout()
        self.badge = StatusBadge("saved", "Aucune modification")
        self.badge.setMinimumWidth(self.badge.fontMetrics().horizontalAdvance("⚠ Modifié, non enregistré") + 30)
        foot.addWidget(self.badge)
        foot.addWidget(QLabel("Nom du travail :"))
        self.name_edit = QLineEdit(self.t.get("nom", ""))
        self.name_edit.setPlaceholderText(self.t["travail_id"])
        self.name_edit.setMaximumWidth(220)
        self.name_edit.editingFinished.connect(lambda: self.name_edit.text() != self.t.get("nom", "") and
                                               self.work.rename(self.name_edit.text()) and self.refresh())
        foot.addWidget(self.name_edit)
        foot.addStretch(1)
        self.save_btn = QPushButton("Enregistrer le travail")
        self.save_btn.setToolTip("Enregistre le travail modifiable dans le projet, sans rien construire")
        self.save_btn.clicked.connect(self.save_travail)
        self.build_btn = QPushButton("Construire une nouvelle version")
        self.build_btn.setProperty("primary", True)
        self.build_btn.clicked.connect(self.build)
        close = QPushButton("Fermer")
        close.clicked.connect(self.close)
        for w in (self.save_btn, self.build_btn, close):
            foot.addWidget(w)
        lay.addLayout(foot)
        for seq, fn in ((QKeySequence.StandardKey.Undo, self.undo), (QKeySequence("Ctrl+Y"), self.redo),
                        (QKeySequence.StandardKey.Save, self.save_travail),
                        (QKeySequence(Qt.Key.Key_Delete), self.delete_selected)):
            QShortcut(seq, self, activated=fn)

    # ---- état ------------------------------------------------------------------------------------------------------
    def is_modified(self) -> bool:
        return self.work.dirty()

    @property
    def working(self) -> dict:
        return self._working

    def _origin_text(self) -> str:
        src, o = self.t["source"], self.t["origine"]
        if o["type"] == "description_run":
            return (f"<b>Description du run {o.get('run_id')}</b> · révision {o.get('revision')} ({o.get('run_id')}) — "
                    "aucune image n'est lue ni analysée ; image de référence affichée seulement si son empreinte "
                    "est conforme.")
        nature = T.NATURES.get(src.get("nature"), src.get("nature") or "?")
        h = (src.get("sha256") or "")[:12]
        what = "Fichier analysé" if o["type"] == "analyse_photo" else "Image du travail importé"
        return (f"<b>{what} :</b> {src.get('fichier_projet')} — <b>{nature}</b> · {src.get('selection', '')} · "
                f"{'×'.join(map(str, src.get('dimensions_px') or []))} px · empreinte {h}… — l'analyse a eu lieu "
                "une fois, à la création du travail ; la construction ne relit pas l'image.")

    def _banner_text(self) -> str:
        if self.t["origine"]["type"] == "description_run":
            txt = "Construction CAO seulement : ces formes ne guident pas TRELLIS."
        else:
            txt = ("Assistance PARTIELLE : propositions automatiques tirées des bords visibles, et suggestions de "
                   "l'IA sur demande, à vérifier une par une. Seules les formes validées au rôle confirmé sont "
                   "construites. Construction CAO seulement : ces formes ne guident pas TRELLIS.")
        return txt + ("<br>" + "<br>".join("Import : " + n for n in self.notes) if self.notes else "")

    def refresh(self) -> None:
        self._working, self.issues, self._rep = T.all_issues(self.t)
        ids = {f["id"] for f in self.t["formes"]}
        if self._selected not in ids:
            self._selected = None
        if self._zone_selected not in {z["id"] for z in T.zones(self.t)}:
            self._zone_selected = None
        self._draw_shapes()
        self._draw_zones()
        self._build_tree()
        self._build_zones_list()
        self.messages.clear()
        order = {"bloquant": 0, "avertissement": 1, "information": 2}
        for i in sorted(self.issues, key=lambda x: order[x["niveau"]]):
            it = QListWidgetItem(f"{LEVEL_SYMBOL[i['niveau']]} {i['cible']} : {i['message']}")
            it.setForeground(QColor(THEME[LEVEL_COLOR[i["niveau"]]]))
            it.setData(256, i["cible"])
            self.messages.addItem(it)
        blocking = D.blocking(self.issues)
        self.build_btn.setEnabled(not blocking and self.on_build is not None and self._ia_job is None)
        self.build_btn.setToolTip("Corrigez d'abord les erreurs bloquantes (✕)." if blocking else
                                  "Crée une description immuable (nouvelle révision) et la construit dans un nouveau "
                                  "run, sans relire l'image.")
        if self.is_modified():
            self.badge.set_state("unsaved", "Modifié, non enregistré")
        else:
            self.badge.set_state("saved", "Enregistré" if self.travail_path else "Aucune modification")
        self.source_label.setText(self._origin_text())
        self.banner.setText(self._banner_text())
        g = self._working["epaisseur"]["globale"]
        self._updating = True
        self.g_value.setValue(g["valeur"])
        self.g_unit.setCurrentIndex(self.g_unit.findData(g.get("unite", "relative")))
        self._updating = False
        calibrated = bool(self._working.get("calibration"))
        for combo in (self.g_unit, self.ov_unit, self.depth_unit):
            combo.model().item(1).setEnabled(calibrated)
        f, unit = D.scale_factor(self._working)
        physical = g["valeur"] * (f if g.get("unite", "relative") == "relative" else D.UNITS_MM[g["unite"]])
        self.g_info.setText(f"{g['valeur']:g} {g.get('unite', 'relative')} · {prov(g.get('provenance'))}"
                            + (f" · soit {physical:.4g} mm" if unit == "mm" else "")
                            + f" · 1 = L = {self._working['repere']['longueur_reference_px']:.1f} px")
        if calibrated:
            c = self._working["calibration"]
            self.cal_label.setText(f"{c['valeur']:g} {c['unite']} sur {c['applique_a']['distance_px']:.1f} px "
                                   f"(fournie) → {f:.4g} mm par unité relative.\nÉpaisseurs relatives : proportion "
                                   "conservée ; en mm : valeur conservée. Blender ramène la plus grande dimension à "
                                   "l'échelle cible : l'échelle physique n'est pas conservée dans le .blend.")
        else:
            self.cal_label.setText("aucune — unités relatives (1 = L)")
        self.cal_remove.setEnabled(calibrated)
        busy = self._ia_job is not None
        self.undo_btn.setEnabled(self.work.can_undo() and not busy)
        self.redo_btn.setEnabled(self.work.can_redo() and not busy)
        self._update_selection()
        self._update_ia_controls()
        self._update_preview_state()
        self.setWindowTitle(self._title())

    # ---- dessin ----------------------------------------------------------------------------------------------------
    def _visible(self, f: dict) -> bool:
        return f["etat"] != "exclue" or self.show_excluded.isChecked()

    @staticmethod
    def key_of(f: dict) -> str:
        return f"{f['id']}.ext" if f["role"] == "volume_principal" else f["id"]

    def element_of(self, contour_id: str) -> str:
        """Un contour extérieur représente sa pièce."""
        if contour_id and contour_id.endswith(".ext"):
            return contour_id[:-4]
        if contour_id and contour_id.startswith("epaisseur.par_piece."):
            return contour_id.split(".", 2)[2]
        return contour_id

    def _effective(self) -> dict:
        eff = D.effective_inclusion(self._working)
        return eff

    def _style_of(self, f: dict, eff: dict) -> tuple[QPen, QBrush]:
        sel = self._selected == f["id"]
        excluded = f["etat"] == "exclue" or (f["id"] in eff and not eff[f["id"]])
        color = QColor("#6B717C") if excluded else QColor(ROLE_COLORS.get(f["role"], "#F0C75E"))
        pen = QPen(QColor(THEME["text"]) if sel else color, 3 if sel else 1.7)
        pen.setCosmetic(True)
        if excluded:
            pen.setStyle(Qt.PenStyle.DotLine)
        elif f["etat"] == "proposee" or not f.get("role_confirme"):
            pen.setStyle(Qt.PenStyle.DashLine)
        fill = QColor(color)
        fill.setAlpha((70 if sel else 0) + (40 if f["etat"] == "validee" and not excluded else 12))
        if f["role"] == "ouverture_traversante" and f["etat"] == "validee" and not excluded:
            fill = QColor(THEME["input"])
            fill.setAlpha(120)
        return pen, QBrush(fill)

    def _draw_shapes(self) -> None:
        for it in list(self._items.values()) + list(self._labels.values()):
            self.scene.removeItem(it)
        self._items, self._labels = {}, {}
        eff = self._effective()
        for f in self.t["formes"]:
            if not self._visible(f):
                continue
            item = QGraphicsPathItem(_path(G.outline(f["geometrie"], 128)))
            pen, brush = self._style_of(f, eff)
            item.setPen(pen)
            item.setBrush(brush)
            item.setData(0, self.key_of(f))
            item.setZValue((50 if self._selected == f["id"] else 1) + 1.0 / (1.0 + G.area(f["geometrie"])))
            self.scene.addItem(item)
            self._items[self.key_of(f)] = item
            label = QGraphicsSimpleTextItem(f["id"])
            label.setBrush(QBrush(pen.color()))
            label.setFlag(QGraphicsSimpleTextItem.GraphicsItemFlag.ItemIgnoresTransformations)
            x0, y0, _x1, _y1 = G.bbox(f["geometrie"])
            label.setPos(x0, y0)
            label.setZValue(60)
            self.scene.addItem(label)
            self._labels[f["id"]] = label
        self._draw_handles()

    def _restyle(self) -> None:
        eff = self._effective()
        for f in self.t["formes"]:
            it = self._items.get(self.key_of(f))
            if it is not None:
                pen, brush = self._style_of(f, eff)
                it.setPen(pen)
                it.setBrush(brush)
                it.setZValue((50 if self._selected == f["id"] else 1) + 1.0 / (1.0 + G.area(f["geometrie"])))
        self._draw_handles()

    def _draw_handles(self) -> None:
        for it in self._handles:
            self.scene.removeItem(it)
        self._handles = []
        if self._selected is None:
            return
        f = T.forme(self.t, self._selected)
        if not self._visible(f):
            return
        for name, (x, y) in G.handles(f["geometrie"]).items():
            cls = QGraphicsEllipseItem if name == "rotation" else QGraphicsRectItem
            h = cls(-HANDLE_PX / 2, -HANDLE_PX / 2, HANDLE_PX, HANDLE_PX)
            h.setFlag(QGraphicsRectItem.GraphicsItemFlag.ItemIgnoresTransformations)
            h.setPos(x, y)
            h.setBrush(QBrush(QColor("#FFFFFF" if name == "centre" else THEME["accent"])))
            h.setPen(QPen(QColor("#0B171B"), 0))
            h.setZValue(100)
            h.setData(0, "handle")
            h.setData(1, f["id"])
            h.setData(2, name)
            h.setToolTip({"centre": "centre (déplacer)", "axe_a": "demi-axe a et orientation", "axe_b": "demi-axe b",
                          "rotation": "rotation"}.get(name, "coin (redimensionner)"))
            self.scene.addItem(h)
            self._handles.append(h)

    def show_temp(self, g: dict | None, zone: bool = False) -> None:
        if self._temp is not None:
            self.scene.removeItem(self._temp)
            self._temp = None
        if g is not None:
            self._temp = QGraphicsPathItem(_path(G.outline(g, 96)))
            pen = QPen(QColor(THEME["accent"] if zone else "#FFFFFF"), 1.5,
                       Qt.PenStyle.DashDotLine if zone else Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            self._temp.setPen(pen)
            self._temp.setZValue(200)
            self.scene.addItem(self._temp)

    def live_geometry(self, fid: str, g: dict) -> None:
        """Mise à jour en direct pendant un glisser (l'instantané d'annulation est pris au clic)."""
        f = T.forme(self.t, fid)
        f["geometrie"], f["modifiee"], f["geometrie_provenance"] = g, True, T.CHOIX
        it = self._items.get(self.key_of(f))
        if it is not None:
            it.setPath(_path(G.outline(g, 128)))
        lab = self._labels.get(fid)
        if lab is not None:
            x0, y0, _x1, _y1 = G.bbox(g)
            lab.setPos(x0, y0)
        self._draw_handles()

    def _draw_reference(self) -> None:
        path, note = reference_status(self.ps, {"source": self.t["source"]})
        self.reference = path
        self.ref_note.setText(note)
        self._pixmap = None
        w, h = (self.t["source"].get("dimensions_px") or [1000, 1000])[:2]
        if path is not None:
            pm = QPixmap(str(path))
            self._pixmap = QGraphicsPixmapItem(pm)
            self._pixmap.setOffset(-0.5, -0.5)       # pixel (c, r) centré sur (c, r) : même repère que les formes
            self._pixmap.setZValue(-100)
            self.scene.addItem(self._pixmap)
            w, h = pm.width(), pm.height()
        frame = self.scene.addRect(QRectF(-0.5, -0.5, w, h), QPen(QColor(THEME["border_hi"]), 0))
        frame.setZValue(-90)
        self._image_rect = QRectF(-0.5, -0.5, w, h)
        m = max(w, h)              # marge large : le zoom ancré sous le curseur reste possible près des bords
        self.scene.setSceneRect(QRectF(-0.5 - m, -0.5 - m, w + 2 * m, h + 2 * m))

    def fit(self) -> None:
        self.view.fitInView(self._image_rect, Qt.AspectRatioMode.KeepAspectRatio)

    def show_cursor(self, x: float, y: float) -> None:
        self.cursor_label.setText(f"x = {x:.1f} px, y = {y:.1f} px (image) · zoom {self.view.zoom_factor() * 100:.0f} %")

    def set_tool(self, tool: str) -> None:
        self.tool = tool
        for k, b in self.tool_btns.items():
            b.setChecked(k == tool)
        self.view.setCursor(Qt.CursorShape.CrossCursor if tool != "select" else Qt.CursorShape.ArrowCursor)

    # ---- arbre -----------------------------------------------------------------------------------------------------
    def _state_text(self, f: dict, eff: dict) -> str:
        if f["etat"] == "exclue":
            return "exclue (choix)"
        if f["id"] in eff and not eff[f["id"]]:
            cause = D.exclusion_cause(self._working, f["id"])
            return f"validée · exclu par {cause}" if cause and cause != "choix" else "exclue"
        r = T.why_not_built(f)
        if r is None and f["id"] not in eff:
            return "validée · hors de tout volume"
        return T.ETATS[f["etat"]] if r is None or f["etat"] != "validee" else f"validée · {r}"

    def _build_tree(self) -> None:
        self._updating = True
        self.tree.blockSignals(True)
        self.tree.clear()
        self._tree = {}
        eff = self._effective()
        host = self._rep["rattachements"]
        islands = self._rep["ilots"]
        by_id = {f["id"]: f for f in self.t["formes"]}
        placed = set()

        def node(f: dict, parent) -> QTreeWidgetItem:
            it = QTreeWidgetItem(parent)
            it.setData(0, 256, f["id"])
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            kind = "◆" if f["role"] == "volume_principal" and islands.get(f["id"]) else \
                {"volume_principal": "◼", "ouverture_traversante": "○", "creux": "◒", "relief": "▲"}.get(f["role"], "·")
            it.setText(0, f"{kind} {f['id']}")
            it.setText(1, self._state_text(f, eff))
            it.setText(2, T.ROLES[f["role"]] + ("" if f.get("role_confirme") else " (à confirmer)"))
            muted = f["etat"] == "exclue" or (f["id"] in eff and not eff[f["id"]])
            col = QColor("#6B717C") if muted else QColor(ROLE_COLORS.get(f["role"], THEME["text"]))
            for c in range(3):
                it.setForeground(c, col)
            it.setCheckState(0, Qt.CheckState.Unchecked if f["etat"] == "exclue" else Qt.CheckState.Checked)
            self._tree[f["id"]] = it
            placed.add(f["id"])
            return it

        def add_volume(v: dict, parent) -> None:
            vi = node(v, parent)
            for f in self.t["formes"]:
                if host.get(f["id"]) == v["id"]:
                    fi = node(f, vi)
                    for w in self.t["formes"]:
                        if w["role"] == "volume_principal" and islands.get(w["id"]) == f["id"]:
                            add_volume(w, fi)
        for v in self.t["formes"]:
            if v["id"] in host or v["role"] != "volume_principal" or not T.in_design(v) or islands.get(v["id"]):
                continue
            add_volume(v, self.tree)
        rest = [f for f in self.t["formes"] if f["id"] not in placed]
        if rest:
            grp = QTreeWidgetItem(self.tree, [f"À examiner / non construit ({len(rest)})", "", ""])
            grp.setFlags(Qt.ItemFlag.ItemIsEnabled)
            for f in rest:
                node(by_id[f["id"]], grp)
        self.tree.expandAll()
        if self._selected in self._tree:
            self.tree.setCurrentItem(self._tree[self._selected])
        self.tree.blockSignals(False)
        self._updating = False

    def _tree_check(self, item: QTreeWidgetItem, column: int) -> None:
        if column == 0 and item.data(0, 256):
            iid = item.data(0, 256)
            want = item.checkState(0) == Qt.CheckState.Checked
            if want != (T.forme(self.t, iid)["etat"] != "exclue"):
                QTimer.singleShot(0, lambda: self.set_included(iid, want))

    def select(self, iid: str | None, from_tree: bool = False) -> None:
        iid = self.element_of(iid) if iid else iid
        if iid is not None and iid not in {f["id"] for f in self.t["formes"]}:
            return
        self._selected = iid
        if not from_tree and iid in self._tree:
            self._updating = True
            self.tree.blockSignals(True)
            self.tree.setCurrentItem(self._tree[iid])
            self.tree.blockSignals(False)
            self._updating = False
        self._restyle()
        self._update_selection()
        self._update_ia_controls()

    def selected_graphics(self) -> list[str]:
        """Contours surlignés (tests)."""
        return [k for k, gi in self._items.items() if gi.pen().widthF() >= 3]

    def shape_at(self, x: float, y: float, tol: float) -> str | None:
        """Forme sous le point (pixels image) : la plus petite qui le contient, sinon la plus proche du bord (< tol)."""
        import numpy as np
        best, best_area, near, near_d = None, math.inf, None, tol
        for f in self.t["formes"]:
            if not self._visible(f):
                continue
            g = f["geometrie"]
            if G.contains(g, x, y):
                a = G.area(g)
                if a < best_area:
                    best, best_area = f["id"], a
            else:
                p = G.outline(g, 128)
                d = float(np.min(np.hypot(p[:, 0] - x, p[:, 1] - y)))
                if d < near_d:
                    near, near_d = f["id"], d
        return best or near

    def _update_selection(self) -> None:
        self._updating = True
        iid = self._selected
        f = T.forme(self.t, iid) if iid else None
        is_piece = bool(f and f["role"] == "volume_principal" and any(p["id"] == iid for p in self._working["pieces"]))
        for w in (self.ov_value, self.ov_unit, self.ov_apply, self.ov_clear):
            w.setEnabled(is_piece)
        for b in (self.btn_validate, self.btn_exclude, self.btn_delete, self.btn_to_ellipse, self.btn_to_rect,
                  self.btn_mirror, self.role_combo):
            b.setEnabled(f is not None)
        for s in self.geom_spins.values():
            s.setEnabled(False)
        g0 = self._working["epaisseur"]["globale"]
        if f is None:
            self.sel_label.setText("Cliquez une forme dans l'image ou un élément de la liste.")
            self.sel_thick.setText("")
            self.reason.setPlainText("")
            self.depth_info.setText("")
            for w in (self.depth_value, self.depth_unit, self.depth_apply, self.depth_reset):
                w.setEnabled(False)
            self.ov_value.setValue(g0["valeur"])
            self.btn_circle.setEnabled(False)
            self._updating = False
            return
        g = f["geometrie"]
        sug = f.get("suggestion") or {}
        orig = {"automatique": f"automatique ({f.get('proposition')})", "manuelle": "ajoutée à la main",
                "description": "description d'origine",
                "ia": f"suggestion de l'IA ({sug.get('zone', '?')})"}.get(f["origine"], f["origine"])
        state = self._state_text(f, self._effective())
        self.sel_label.setText(f"<b>{f['id']}</b> · {T.TYPES[g['type']]} · {orig} · {state} · géométrie "
                               f"{'modifiée' if f['modifiee'] else 'd’origine'}" + (f" · {f['note']}" if f.get("note") else "")
                               + orientation_text(g))
        self.role_combo.setCurrentIndex(list(T.ROLES).index(f["role"]))
        self.btn_validate.setEnabled(f["etat"] != "validee" or not f.get("role_confirme"))
        self.btn_delete.setEnabled(f["origine"] != "description")
        self.btn_delete.setToolTip("Élément de la description d'origine : l'exclure plutôt que le supprimer"
                                   if f["origine"] == "description" else "Supprimer cette forme du travail")
        self.btn_exclude.setText("Réinclure" if f["etat"] == "exclue" else "Exclure")
        self.btn_circle.setEnabled(g["type"] == "ellipse")
        vals = {}
        if g["type"] in ("ellipse", "rectangle"):
            vals = {"cx": g["centre"][0], "cy": g["centre"][1], "angle": g.get("angle", 0.0)}
            if g["type"] == "ellipse":
                vals.update(a=g["rx"], b=g["ry"])
            else:
                vals.update(a=g["largeur"], b=g["hauteur"], r=g.get("rayon_coin", 0.0))
        for k, s in self.geom_spins.items():
            if k in vals:
                s.setEnabled(True)
                s.setValue(float(vals[k]))
        self.geom_form.labelForField(self.geom_spins["a"]).setText(
            "Demi-axe a (px)" if g["type"] == "ellipse" else "Largeur (px)")
        self.geom_form.labelForField(self.geom_spins["b"]).setText(
            "Demi-axe b (px)" if g["type"] == "ellipse" else "Hauteur (px)")
        host = self._rep["rattachements"].get(f["id"])
        d = T.resolved_depth(self.t, f, host)
        for w in (self.depth_value, self.depth_unit, self.depth_apply):
            w.setEnabled(d is not None)
        self.depth_reset.setEnabled(bool(d is not None and f.get("profondeur")))
        if d is not None:
            self.depth_label.setText("Profondeur :" if f["role"] == "creux" else "Hauteur :")
            self.depth_value.setValue(d["valeur"])
            self.depth_unit.setCurrentIndex(self.depth_unit.findData(d.get("unite", "relative")))
            self.depth_info.setText(f"{'Profondeur' if f['role'] == 'creux' else 'Hauteur'} {d['valeur']:g} "
                                    f"{d.get('unite', 'relative')} — {prov(d['provenance'])}"
                                    + (f" ({d['regle']})" if d.get("regle") else ""))
            self.depth_info.setStyleSheet(f"color:{THEME['warn'] if d['provenance'] == 'estimee' else THEME['ok']}")
        else:
            self.depth_label.setText("Profondeur :")
            self.depth_info.setText("")
        if is_piece:
            ov = self._working["epaisseur"].get("par_piece", {}).get(iid)
            p = next(p for p in self._working["pieces"] if p["id"] == iid)
            where = f", îlot dans {p['inclus_dans']}" if p.get("inclus_dans") else ""
            if ov:
                self.sel_thick.setText(f"Pièce{where} — Surcharge : {ov['valeur']:g} {ov.get('unite', 'relative')} "
                                       f"({prov(ov.get('provenance'))}) — globale : {g0['valeur']:g} "
                                       f"{g0.get('unite', 'relative')}")
            else:
                self.sel_thick.setText(f"Pièce{where} — Héritée de la planche : {g0['valeur']:g} "
                                       f"{g0.get('unite', 'relative')} ({prov(g0.get('provenance'))})")
            self.ov_clear.setEnabled(bool(ov))
            cur = ov or g0
            self.ov_value.setValue(cur["valeur"])
            self.ov_unit.setCurrentIndex(self.ov_unit.findData(cur.get("unite", "relative")))
        elif f["role"] == "ouverture_traversante":
            self.sel_thick.setText(f"Ouverture{' de ' + host if host else ''} — traversante : pas d'épaisseur propre.")
        else:
            self.sel_thick.setText("")
        txt = []
        if sug:
            conf = sug.get("confiance")
            txt.append(f"Suggestion de l'IA ({sug.get('modele') or 'Qwen3-VL'}, zone {sug.get('zone')}) : "
                       f"« {sug.get('nom') or '—'} », rôle proposé « {sug.get('role_ia') or '?'} »"
                       + (f", forme « {sug['forme_ia']} »" if sug.get("forme_ia") else "")
                       + (f", confiance annoncée {conf:.2f}" if isinstance(conf, (int, float)) else "")
                       + " — rôle à confirmer (l'IA se trompe souvent entre creux, ouverture et relief).")
            aj = sug.get("ajustement") or {}
            if f["geometrie_provenance"] == "derivee_des_pixels":
                txt.append(f"Contour : recalé sur les pixels dans la boîte de l'IA ({aj.get('forme_retenue')}, "
                           f"IoU forme {aj.get('iou_forme')}).")
            else:
                txt.append("Contour : boîte de l'IA, APPROXIMATIVE (aucun contour net trouvé dedans) — à ajuster.")
        p = next((p for p in self.t.get("propositions_initiales", []) if p["id"] == f.get("proposition")), None)
        if p:
            txt.append(f"Approximation : {p['approximation']['raison']} (IoU : "
                       + ", ".join(f"{k} {v:.2f}" for k, v in p["approximation"]["candidates"].items()) + ")")
            txt.append(f"Rôle proposé : {T.ROLES[p['interpretation']['role']]} — {p['interpretation']['raison']}")
            txt += p["interpretation"].get("notes", [])
        r = T.why_not_built(f)
        built = r is None and (f["role"] == "volume_principal" and is_piece or host is not None)
        txt.append("Construction : " + ("sera construite" if built else f"non construite ({r or 'hors de tout volume'})"))
        self.reason.setPlainText("\n".join(txt))
        self._updating = False

    # ---- modifications (toutes par app.geometry.travail.Work : annuler / rétablir, journal) -------------------------
    def _base_ep(self) -> dict:
        return (self.source or {}).get("epaisseur") or {}

    def set_included(self, iid: str, on: bool) -> None:
        self.work.set_included(self.element_of(iid), bool(on))
        self.refresh()

    def set_global_thickness(self, value: float, unit: str = "relative") -> None:
        ep = self.t["epaisseur"]
        base = self._base_ep().get("globale")
        if base and float(value) == base["valeur"] and unit == base.get("unite", "relative"):
            new = dict(base)
        else:
            new = {"valeur": float(value), "unite": unit, "provenance": "choix_utilisateur", "regle": "valeur choisie"}
        self.work.set_epaisseur({**ep, "globale": new}, "epaisseur.globale")
        self.refresh()

    def set_override(self, pid: str, value: float, unit: str = "relative") -> None:
        pid = self.element_of(pid)
        if pid not in {p["id"] for p in self._working["pieces"]}:
            raise KeyError(f"surcharge d'épaisseur réservée aux pièces : {pid}")
        ep = {**self.t["epaisseur"], "par_piece": dict(self.t["epaisseur"].get("par_piece", {}))}
        base = self._base_ep().get("par_piece", {}).get(pid)
        ep["par_piece"][pid] = dict(base) if base and base["valeur"] == float(value) and \
            base.get("unite", "relative") == unit else {"valeur": float(value), "unite": unit,
                                                        "provenance": "choix_utilisateur"}
        self.work.set_epaisseur(ep, f"epaisseur.par_piece.{pid}")
        self.refresh()

    def clear_override(self, pid: str) -> None:
        ep = {**self.t["epaisseur"], "par_piece": dict(self.t["epaisseur"].get("par_piece", {}))}
        ep["par_piece"].pop(self.element_of(pid), None)
        self.work.set_epaisseur(ep, f"epaisseur.par_piece.{pid}")
        self.refresh()

    def set_depth(self, fid: str, value: float | None, unit: str = "relative") -> None:
        if value is not None and unit != "relative" and not self._working.get("calibration"):
            raise ValueError("profondeur en mm sans calibration")
        self.work.set_depth(fid, value, unit)
        self.refresh()

    def set_calibration(self, p1, p2, valeur, unite: str) -> dict:
        cal = D.make_calibration(self._working, p1, p2, valeur, unite)   # ValueError si invalide : rien ne change
        base = (self.source or {}).get("calibration")
        self.work.set_calibration(base if cal == base else cal)
        self.refresh()
        return cal

    def mm_thicknesses(self) -> list[str]:
        ep = self._working["epaisseur"]
        out = ["globale"] if ep["globale"].get("unite") == "mm" else []
        return out + [pid for pid, t in ep.get("par_piece", {}).items() if t.get("unite") == "mm"]

    def remove_calibration(self, convert: bool | None = None) -> bool:
        """Sans calibration, une valeur en mm n'a plus de sens : conversion EXPLICITE en relatif (valeur physique
        actuelle ÷ facteur) ou abandon. convert=None : la question est posée à l'utilisateur."""
        if not self._working.get("calibration"):
            return False
        mm = self.mm_thicknesses()
        mm_depths = {f["id"]: f["profondeur"] for f in self.t["formes"]
                     if (f.get("profondeur") or {}).get("unite", "relative") != "relative"}
        f, _ = D.scale_factor(self._working)
        if (mm or mm_depths) and convert is None:
            names = mm + list(mm_depths)
            ans = QMessageBox.question(
                self, "Supprimer la calibration",
                f"Valeurs en mm : {', '.join(names)}. Sans calibration, elles n'ont plus de sens.\n\n"
                f"Les convertir en unités relatives à leur valeur physique actuelle (÷ {f:.4g} mm par unité) ?\n"
                "Non : la calibration est gardée.")
            convert = ans == QMessageBox.StandardButton.Yes
        if (mm or mm_depths) and not convert:
            return False
        ep = {**self.t["epaisseur"], "par_piece": dict(self.t["epaisseur"].get("par_piece", {}))}
        if "globale" in mm:
            g = ep["globale"]
            ep["globale"] = {**g, "valeur": g["valeur"] * D.UNITS_MM[g["unite"]] / f, "unite": "relative"}
        for pid in mm:
            if pid != "globale":
                o = ep["par_piece"][pid]
                ep["par_piece"][pid] = {**o, "valeur": o["valeur"] * D.UNITS_MM[o["unite"]] / f, "unite": "relative"}
        depths = {fid: {**d, "valeur": d["valeur"] * D.UNITS_MM[d["unite"]] / f, "unite": "relative"}
                  for fid, d in mm_depths.items()}
        self.work.set_calibration(None, ep, depths)
        self.refresh()
        return True

    def undo(self) -> None:
        if self._ia_job is None and self.work.undo():
            self.refresh()

    def redo(self) -> None:
        if self._ia_job is None and self.work.redo():
            self.refresh()

    def _role_chosen(self) -> None:
        if self._selected and not self._updating:
            self.work.set_role(self._selected, self.role_combo.currentData())
            self.refresh()

    def validate_selected(self) -> None:
        if self._selected:
            self.work.validate_shape(self._selected)
            self.refresh()

    def toggle_exclude(self) -> None:
        if self._selected:
            self.set_included(self._selected, T.forme(self.t, self._selected)["etat"] == "exclue")

    def delete_selected(self) -> None:
        if not self._selected:
            return
        try:
            self.work.delete(self._selected)
        except ValueError as exc:
            QMessageBox.information(self, "Formes CAO", str(exc))
            return
        self._selected = None
        self.refresh()

    def replace_selected(self, kind: str) -> None:
        if not self._selected:
            return
        from app.geometry.shape_fit import best_primitive
        f = T.forme(self.t, self._selected)
        try:
            g = best_primitive(f["geometrie"], kind)
        except ValueError as exc:
            QMessageBox.information(self, "Formes CAO", str(exc))
            return
        self.work.set_geometry(self._selected, g, f"remplacer_par_{kind}")
        self.refresh()

    def make_circle(self) -> None:
        f = T.forme(self.t, self._selected)
        g = dict(f["geometrie"])
        r = math.sqrt(g["rx"] * g["ry"])
        g.update(rx=r, ry=r, angle=0.0)
        self.work.set_geometry(self._selected, g, "rendre_circulaire")
        self.refresh()

    def mirror_selected(self) -> None:
        f = T.forme(self.t, self._selected)
        host = self._rep["rattachements"].get(f["id"])
        vols = [v for v in self.t["formes"] if v["role"] == "volume_principal" and v["etat"] != "exclue"
                and v["id"] != f["id"]]
        main = next((v for v in vols if v["id"] == host), None) or next(
            (v for v in vols if G.contains(v["geometrie"], *G.centre_of(f["geometrie"]))), None)
        if main is None:
            QMessageBox.information(self, "Formes CAO", "Il faut un volume principal (autre que cette forme) qui la "
                                                        "contienne pour définir l'axe de symétrie.")
            return
        x0, _y0, x1, _y1 = G.bbox(main["geometrie"])
        fid = self.work.add(G.mirrored(f["geometrie"], (x0 + x1) / 2), f["role"], derived_from=f["id"],
                            role_confirmed=f.get("role_confirme", False))
        self._selected = fid
        self.refresh()

    def _geom_spin(self) -> None:
        if self._updating or not self._selected:
            return
        f = T.forme(self.t, self._selected)
        g = dict(f["geometrie"])
        s = {k: v.value() for k, v in self.geom_spins.items()}
        if g["type"] == "ellipse":
            g.update(centre=[s["cx"], s["cy"]], rx=s["a"], ry=s["b"], angle=s["angle"])
        elif g["type"] == "rectangle":
            g.update(centre=[s["cx"], s["cy"]], largeur=s["a"], hauteur=s["b"], angle=s["angle"],
                     rayon_coin=min(s["r"], s["a"] / 2, s["b"] / 2))
        else:
            return
        self.work.set_geometry(self._selected, g, "edition_numerique")
        self.refresh()

    # ---- calibration (clics dans l'image) ------------------------------------------------------------------------
    def start_calibration(self) -> None:
        self.calibrating = []
        self.ref_note.setText("Calibration : cliquez le premier point, puis le second.")

    def calibration_point(self, pt: QPointF) -> None:
        self.calibrating.append((pt.x(), pt.y()))
        marker = QGraphicsEllipseItem(pt.x() - 3, pt.y() - 3, 6, 6)
        marker.setPen(QPen(QColor(THEME["accent"]), 0))
        marker.setZValue(1000)
        self.scene.addItem(marker)
        if len(self.calibrating) < 2:
            return
        p1, p2 = self.calibrating
        self.calibrating = None
        dlg = QDialog(self)
        dlg.setWindowTitle("Cote de référence")
        fl = QFormLayout(dlg)
        value = QDoubleSpinBox()
        value.setDecimals(3)
        value.setRange(-1e9, 1e9)
        unit = QComboBox()
        for u in D.UNITS_MM:
            unit.addItem(u, u)
        fl.addRow(QLabel(f"Distance entre les deux points : {math.dist(p1, p2):.1f} px de l'image source."))
        fl.addRow("Cote réelle :", value)
        fl.addRow("Unité :", unit)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        fl.addRow(bb)
        self.ref_note.setText(reference_status(self.ps, {"source": self.t["source"]})[1])
        if dlg.exec() == QDialog.DialogCode.Accepted:
            try:
                self.set_calibration(p1, p2, value.value(), unit.currentData())
            except ValueError as exc:
                QMessageBox.warning(self, "Calibration refusée", str(exc))

    # ---- suggestions de l'IA et zones (Qwen3-VL local ; propositions seulement) -----------------------------------
    def _default_suggester(self, image: Path, cancel: threading.Event, **kw) -> dict:
        from app.services import part_suggestion_service as P
        return P.suggest(image, self.ctx.cfg.comfyui_url, self.ps.project.project_id, cancel, **kw)

    def ia_unavailable(self) -> str | None:
        """Raison pour laquelle l'IA ne peut pas être interrogée ici (None : possible)."""
        if self.reference is None:
            return "image de référence absente ou différente de celle du travail : rien à montrer à l'IA"
        if self._ia_job is not None:
            return "une demande à l'IA est en cours"
        return None

    def _update_ia_controls(self) -> None:
        why = self.ia_unavailable()
        busy = self._ia_job is not None
        self.ia_btn.setEnabled(why is None)
        self.ia_btn.setToolTip(IA_TIP if why is None else f"Indisponible : {why}.")
        self.tool_btns["zone"].setEnabled(why is None)
        self.btn_rework.setEnabled(why is None and self._selected is not None)
        self.ia_stop.setVisible(busy)
        z = self._zone_selected
        for b in (self.zone_rerun, self.zone_ok, self.zone_todo, self.zone_del):
            b.setEnabled(z is not None and not busy)
        if z is not None and not busy:
            self.zone_rerun.setEnabled(why is None)
            et = T.zone(self.t, z)["etat"]
            self.zone_ok.setEnabled(et != "verifiee")
            self.zone_todo.setEnabled(et != "a_retravailler")

    ZONE_COLORS = {"a_verifier": "warn", "verifiee": "ok", "a_retravailler": "error"}

    def _draw_zones(self) -> None:
        for it in self._zone_items:
            self.scene.removeItem(it)
        self._zone_items = []
        for z in T.zones(self.t):
            if z.get("type") == "image":
                continue                                    # toute l'image : pas de cadre
            x0, y0, x1, y1 = z["boite_px"]
            sel = z["id"] == self._zone_selected
            pen = QPen(QColor(THEME[self.ZONE_COLORS.get(z["etat"], "warn")]), 2.6 if sel else 1.4,
                       Qt.PenStyle.DashDotLine)
            pen.setCosmetic(True)
            r = self.scene.addRect(QRectF(x0, y0, x1 - x0, y1 - y0), pen)
            r.setZValue(40)
            lab = QGraphicsSimpleTextItem(f"{z['id']} · {T.ZONE_ETATS[z['etat']]}")
            lab.setBrush(QBrush(pen.color()))
            lab.setFlag(QGraphicsSimpleTextItem.GraphicsItemFlag.ItemIgnoresTransformations)
            lab.setPos(x0, y1)
            lab.setZValue(61)
            self.scene.addItem(lab)
            self._zone_items += [r, lab]

    def _zone_text(self, z: dict) -> str:
        forms = T.zone_formes(self.t, z["id"])
        todo = sum(1 for f in forms if f["etat"] == "proposee")
        ok = sum(1 for f in forms if f["etat"] == "validee")
        what = "image entière" if z.get("type") == "image" else (f"autour de {z['cible']}" if z.get("cible") else
                                                                  "zone tracée")
        last = (z.get("essais") or [{}])[-1]
        return (f"{z['id']} · {T.ZONE_ETATS[z['etat']]} · {what} · {len(forms)} suggestion(s) : {ok} validée(s), "
                f"{todo} à vérifier · {len(z.get('essais', []))} passage(s), dernier {last.get('duree_s', '?')} s")

    def _build_zones_list(self) -> None:
        self._updating = True
        self.zones_list.blockSignals(True)
        self.zones_list.clear()
        for z in T.zones(self.t):
            it = QListWidgetItem(self._zone_text(z))
            it.setData(256, z["id"])
            it.setForeground(QColor(THEME[self.ZONE_COLORS.get(z["etat"], "warn")]))
            self.zones_list.addItem(it)
            if z["id"] == self._zone_selected:
                self.zones_list.setCurrentItem(it)
        if not T.zones(self.t):
            it = QListWidgetItem("Aucune zone : « Suggestions IA » (toute l'image), « + Zone IA » (tracer une zone) "
                                 "ou « Retravailler (IA) » (autour d'une forme).")
            it.setForeground(QColor(THEME["dim"]))
            it.setFlags(Qt.ItemFlag.NoItemFlags)
            self.zones_list.addItem(it)
        self.zones_list.blockSignals(False)
        self._updating = False

    def select_zone(self, zid: str | None) -> None:
        self._zone_selected = zid
        self._draw_zones()
        self._update_ia_controls()

    def _objet_name(self) -> str:
        for z in T.zones(self.t):
            for e in z.get("essais", []):
                if e.get("objet"):
                    return str(e["objet"])
        return self.t.get("nom") or "objet"

    def request_suggestions(self, wait: bool = False) -> bool:
        """Suggestions pour toute l'image (objet par objet si planche de pièces sur fond uni)."""
        w, h = (self.t["source"].get("dimensions_px") or [0, 0])[:2]
        return self._start_ia({"kind": "image", "box": [-0.5, -0.5, w - 0.5, h - 0.5], "zone_id": None,
                               "cible": None, "hint": None, "seed": 0}, wait)

    def request_zone(self, box, cible: str | None = None, wait: bool = False) -> bool:
        """Suggestions pour une zone (pixels de l'image) : nouvelle zone Z<n>."""
        from app.geometry import suggestions as S
        size = tuple((self.t["source"].get("dimensions_px") or [0, 0])[:2])
        z = S.clamp_box(box, size)
        if z[2] - z[0] < 8 or z[3] - z[1] < 8:
            self._ia_message("Zone trop petite (8 px au moins de côté).", "warn")
            return False
        return self._start_ia({"kind": "zone", "box": z, "zone_id": None, "cible": cible, "hint": None, "seed": 0},
                              wait)

    def rework_shape(self, fid: str, wait: bool = False) -> bool:
        """« Retravailler (IA) » : zone = boîte de la forme × 2,2 ; propositions à côté de la forme, sans la toucher."""
        from app.geometry import suggestions as S
        size = tuple((self.t["source"].get("dimensions_px") or [0, 0])[:2])
        return self.request_zone(S.zone_around(T.forme(self.t, fid)["geometrie"], size), cible=fid, wait=wait)

    def rerun_zone(self, zid: str, hint: str | None = None, wait: bool = False, ask: bool = True) -> bool:
        """Relance l'IA sur une zone : autre tirage (graine = nombre de passages) et indication facultative."""
        z = T.zone(self.t, zid)
        if ask:
            from PySide6.QtWidgets import QInputDialog
            text, ok = QInputDialog.getText(self, f"Relancer l'IA — {zid}",
                                            "Indication pour l'IA (facultatif, ex. « les deux ronds sont des trous "
                                            "traversants ») :")
            if not ok:
                return False
            hint = text.strip() or None
        return self._start_ia({"kind": z.get("type", "zone"), "box": list(z["boite_px"]), "zone_id": zid,
                               "cible": z.get("cible"), "hint": hint, "seed": len(z.get("essais", []))}, wait)

    def _ia_message(self, text: str, level: str = "dim") -> None:
        self.ia_state.setText(text)
        self.ia_state.setStyleSheet(f"color:{THEME[level]}" if level != "dim" else "")

    def _start_ia(self, req: dict, wait: bool) -> bool:
        why = self.ia_unavailable()
        if why:
            self._ia_message(f"IA indisponible : {why}.", "warn")
            return False
        job = {**req, "cancel": threading.Event(), "result": None, "error": None, "progress": [],
               "t0": time.monotonic()}
        first = "" if self._ia_used else " (premier appel : chargement du modèle, jusqu'à ~1 min)"
        self._ia_job = job
        self._ia_used = True
        where = "toute l'image" if req["kind"] == "image" else ("la zone " + (req["zone_id"] or "nouvelle"))
        self._ia_message(f"IA : analyse de {where}{first}…", "accent")
        self.refresh()
        image = self.reference
        kw = {"zone": None if req["kind"] == "image" else req["box"], "objet": self._objet_name(),
              "hint": req["hint"], "seed": req["seed"], "progress": job["progress"].append}

        def work():
            try:
                job["result"] = self.suggester(image, job["cancel"], **kw)
            except Exception as exc:                    # L3DError (ComfyUI absent, modèle absent, arrêt…) ou autre
                job["error"] = exc
        th = threading.Thread(target=work, daemon=True)
        th.start()
        if wait:
            th.join()
            self._ia_done()
            return job["error"] is None
        self._ia_poll = QTimer(self)
        self._ia_poll.timeout.connect(lambda: self._ia_tick(th))
        self._ia_poll.start(150)
        return True

    def _ia_tick(self, th: threading.Thread) -> None:
        job = self._ia_job
        if job is None:
            self._ia_poll.stop()
            return
        if th.is_alive():
            if job["progress"]:
                self._ia_message(f"IA : {job['progress'][-1]} ({time.monotonic() - job['t0']:.0f} s)", "accent")
            return
        self._ia_poll.stop()
        self._ia_done()

    def stop_suggestions(self) -> None:
        if self._ia_job is not None:
            self._ia_job["cancel"].set()
            self._ia_message("IA : arrêt demandé…", "warn")

    def _ia_done(self) -> None:
        job, self._ia_job = self._ia_job, None
        if job is None:
            return
        err = job["error"]
        if err is not None:
            from app.core.errors import ErrorCategory, L3DError
            if isinstance(err, L3DError) and err.category == ErrorCategory.CANCELLED:
                self._ia_message("IA : demande arrêtée, rien n'a été ajouté.", "warn")
            elif isinstance(err, L3DError):
                self._ia_message(f"IA : {err.message}" + (f" — {err.suggestion}" if err.suggestion else ""), "error")
            else:
                self._ia_message(f"IA : échec inattendu ({type(err).__name__}: {err}).", "error")
            self.refresh()
            return
        res = job["result"]
        out = self.work.apply_suggestions(res, job["box"], zone_id=job["zone_id"], kind=job["kind"],
                                          cible=job["cible"], hint=job["hint"], seed=job["seed"])
        self._zone_selected = out["zone"]
        parts = [f"{len(out['ajoutees'])} suggestion(s) ajoutée(s), en pointillés, à vérifier une par une"
                 if out["ajoutees"] else "aucune nouvelle pièce"]
        if out["deja_presentes"]:
            parts.append(f"{out['deja_presentes']} déjà présente(s)")
        if out["approximatives"]:
            parts.append(f"{out['approximatives']} au contour approximatif (boîte de l'IA)")
        if out.get("decors"):
            parts.append(f"{out['decors']} décor(s) (texte, motifs) non ajouté(s)")
        if out["remplacees"]:
            parts.append(f"{len(out['remplacees'])} ancienne(s) suggestion(s) non touchée(s) remplacée(s)")
        extra = ""
        if res.get("mode") == "objets":
            extra = f" · planche : {res.get('objets_separes')} objets interrogés un par un"
        if res.get("cao_possible") is False and job["kind"] == "image":
            extra += (" · ⚠ l'IA juge l'objet organique ou sculpté : un générateur IA 3D convient peut-être mieux "
                      "que la CAO")
        bad = [e for q in res.get("requetes", []) for e in q.get("essais", []) if e.get("erreur")]
        if bad and not out["ajoutees"]:
            extra += " · réponse de l'IA inexploitable (" + bad[-1]["erreur"] + ")"
        self._ia_message(f"IA {out['zone']} : " + " ; ".join(parts) + f" · {res.get('duree_s', '?')} s" + extra,
                         "ok" if out["ajoutees"] else "warn")
        LOG.info("shapes", "suggestions_ia", data={"zone": out["zone"], "ajoutees": len(out["ajoutees"]),
                                                    "deja": out["deja_presentes"], "mode": res.get("mode"),
                                                    "duree_s": res.get("duree_s")})
        self.refresh()

    def set_zone_state(self, zid: str, etat: str) -> None:
        self.work.set_zone_state(zid, etat)
        self.refresh()

    def delete_zone(self, zid: str) -> list[str]:
        gone = self.work.delete_zone(zid)
        self._zone_selected = None
        self.refresh()
        return gone

    # ---- ébauche 3D (prévisualisation hors run) -------------------------------------------------------------------
    def preview_stale(self) -> bool:
        return self._preview is not None and self._preview["sha"] != content_sha(self._working)

    def _update_preview_state(self) -> None:
        if self._preview_job is not None:
            return
        if self._preview is None:
            self.preview_state.setText("Aucune ébauche : cliquer « Actualiser l'ébauche ».")
            self.preview_state.setStyleSheet("")
        elif self.preview_stale():
            self.preview_state.setText("⚠ Ébauche PÉRIMÉE : les formes ont changé depuis. Elle ne montre plus ce qui "
                                       "serait construit — cliquer « Actualiser l'ébauche ».")
            self.preview_state.setStyleSheet(f"color:{THEME['warn']}")
            self.tabs.setTabText(1, "Ébauche 3D (périmée)")
        else:
            self.preview_state.setText("Ébauche à jour : elle montre ce qui serait construit maintenant.")
            self.preview_state.setStyleSheet(f"color:{THEME['ok']}")
            self.tabs.setTabText(1, "Ébauche 3D")

    def refresh_preview(self, wait: bool = False) -> bool:
        """Construit l'ébauche des formes actuelles (dossier temporaire, aucun run). wait=True : synchrone (tests)."""
        if self._preview_job is not None:
            return False
        doc = self._working
        bad = D.blocking(self.issues)
        if bad:
            self.report.setPlainText("Ébauche impossible, erreurs bloquantes :\n" + "\n".join(
                f"✕ {i['cible']} : {i['message']}" for i in bad) + "\n\n" + T.LIMITS)
            self.tabs.setCurrentIndex(1)
            return False
        from app.backends.cad_parts import COMPLEXITY_LIMITS, complexity
        cx = complexity(D.design_to_parts(doc))
        over = {k: v for k, v in cx.items() if k in COMPLEXITY_LIMITS and v > COMPLEXITY_LIMITS[k]}
        if over:
            self.report.setPlainText(f"Ébauche non calculée : description trop complexe pour un aperçu ({cx}). "
                                     "La construction d'un run reste possible (garde-fou « Construire quand même »).")
            self.tabs.setCurrentIndex(1)
            return False
        out = self._tmp_root / f"apercu_{len(list(self._tmp_root.iterdir())) + 1:03}"
        job = {"doc": doc, "sha": content_sha(doc), "out": out, "cancel": threading.Event(), "result": None,
               "error": None}
        self._preview_job = job
        self.preview_btn.setEnabled(False)
        self.preview_state.setText("Construction de l'ébauche…")

        def work():
            try:
                job["result"] = D.build_design(doc, out, cancel=job["cancel"])
            except Exception as exc:
                job["error"] = f"{type(exc).__name__}: {exc}"
        th = threading.Thread(target=work, daemon=True)
        th.start()
        if wait:
            th.join()
            self._preview_done()
            return job["error"] is None
        self._poll = QTimer(self)
        self._poll.timeout.connect(lambda: not th.is_alive() and (self._poll.stop() or self._preview_done()))
        self._poll.start(100)
        return True

    def _preview_done(self) -> None:
        job, self._preview_job = self._preview_job, None
        self.preview_btn.setEnabled(True)
        if job is None:
            return
        if job["error"]:
            self._preview = None
            self.report.setPlainText(f"Échec de l'ébauche : {job['error']}\n\n{T.LIMITS}")
        else:
            rep = job["result"]
            self._preview = {"sha": job["sha"], "dossier": job["out"], "rapport": rep}
            self.report.setPlainText(self.preview_text(rep))
            self.viewer.load_glb(Path(rep["glb"]), "Ébauche (aperçu, aucun run)")
        self.tabs.setCurrentIndex(1)
        self._update_preview_state()

    def preview_text(self, rep: dict) -> str:
        doc = self._working
        contours = {c["id"]: c for c in doc["contours"]}
        eff = D.effective_inclusion(doc)
        lines = [f"Statut : {rep['statut']} · {rep['pieces']} pièce(s) · {rep['faces_total']} triangles · "
                 f"unité {rep['unite']}", "", "Construit :"]
        for d in rep["detail"]:
            p = next(p for p in doc["pieces"] if p["id"] == d["name"])
            lines.append(f"  {d['name']} — volume ({d['type']}), épaisseur {D.thickness_of(doc, p['id']):.4g} — "
                         f"{'valide' if d['valide'] else 'INVALIDE'}")
            for key, word in (("ouvertures", "ouverture traversante"), ("creux", "creux"), ("reliefs", "relief")):
                for cid in p.get(key, []):
                    if not eff.get(cid):
                        continue
                    c = contours[cid]
                    extra = ""
                    if c["role"] in D.DEPTH_KEY:
                        dd = c[D.DEPTH_KEY[c["role"]]]
                        extra = f", {D.DEPTH_KEY[c['role']]} {dd['valeur']:g} {dd.get('unite', 'relative')} " \
                                f"({prov(dd['provenance'])})"
                    lines.append(f"    {cid} — {word}, {c['forme']['type']}{extra}")
        excl = [k for k, v in eff.items() if not v and not k.endswith(".ext")]
        nb = self._rep["non_construites"]
        if excl or nb:
            lines += ["", "Non construit :"]
            lines += [f"  {k} : exclu ({D.exclusion_cause(doc, k)})" for k in excl]
            lines += [f"  {n['forme']} ({n['role']}) : {n['raison']}" for n in nb if n["forme"] not in excl]
        hyp = [i for i in self.issues if i.get("code") == "hypothese"]
        if hyp:
            lines += ["", "Hypothèses non confirmées :"] + [f"  {i['cible']} : {i['message']}" for i in hyp]
        if rep.get("echecs"):
            lines += ["", "Échecs :"] + [f"  {f['piece']} {f['operation']} : {f['message']}" for f in rep["echecs"]]
        lines += ["", "Limites : " + T.LIMITS, f"Temps : {rep.get('timings_s')}"]
        return "\n".join(lines)

    # ---- enregistrement, construction et fermeture --------------------------------------------------------------
    def save_travail(self) -> Path:
        self.travail_path = T.save(self.ps, self.t)
        self.work.mark_saved()
        self.refresh()
        return self.travail_path

    def build(self) -> bool:
        if D.blocking(self.issues) or self.on_build is None:
            return False
        if self.preview_stale():
            ans = QMessageBox.question(self, "Formes CAO", "L'ébauche affichée ne correspond plus aux formes actuelles. "
                                                           "Construire les formes ACTUELLES (et non l'ébauche "
                                                           "affichée) ?")
            if ans != QMessageBox.StandardButton.Yes:
                return False
        persist = self.travail_path is not None or self.t["origine"]["type"] != "description_run"
        rel = self.ps.rel(self.save_travail()) if persist else None
        doc = T.make_revision(self.t, self.ps, rel)
        desc = self.on_build(doc)
        if persist:
            entry = {"revision": doc["revision"], "sha256": D.canonical_sha(doc), "design_id": doc["design_id"],
                     "description": desc if isinstance(desc, str) else None, "quand": T.now_iso()}
            self.t["constructions"].append(entry)
            self.t["derniere_construction"] = entry
            self.save_travail()
        self._built = True
        self.accept()
        return True

    def close_without_prompt(self) -> None:
        self._force_close = True
        self.close()

    def _confirm_discard(self) -> bool:
        if self._force_close or self._built or not self.is_modified():
            return True
        return QMessageBox.question(self, "Formes CAO", "Des modifications ne sont pas enregistrées. Les abandonner ?"
                                                        "\n(Non : revenir pour « Enregistrer le travail »)") \
            == QMessageBox.StandardButton.Yes

    def _cleanup(self) -> None:
        if self._preview_job is not None:
            self._preview_job["cancel"].set()
        if self._ia_job is not None:
            self._ia_job["cancel"].set()
        if self._ia_used and self.suggester == self._default_suggester:
            from app.services import part_suggestion_service as P   # rend les ~5,5 Go de mémoire vidéo du modèle
            threading.Thread(target=P.free, args=(self.ctx.cfg.comfyui_url,), daemon=True).start()
            self._ia_used = False
        shutil.rmtree(self._tmp_root, ignore_errors=True)

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._confirm_discard():
            self._cleanup()
            event.accept()
        else:
            event.ignore()

    def reject(self) -> None:
        if self._confirm_discard():
            self._cleanup()
            super().reject()
