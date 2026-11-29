"""Viewer GLB : three.js r147 dans QtWebEngine (hors ligne). Repli : aperçu PNG si WebEngine indisponible."""
from __future__ import annotations

import base64
import json
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QCheckBox, QColorDialog, QComboBox, QFileDialog, QHBoxLayout, QLabel, QPushButton,
                               QVBoxLayout, QWidget)

from app.core.paths import ui_resources_dir, unique_path

try:
    from PySide6.QtWebEngineCore import QWebEngineSettings
    from PySide6.QtWebEngineWidgets import QWebEngineView
    WEBENGINE = True
except ImportError:  # pragma: no cover
    WEBENGINE = False

MAX_INLINE_MB = 120


class GlbViewer(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.current: Path | None = None
        self.capture_dir: Path | None = None
        self._ready = False
        self._pending: list[str] = []      # appels JS mis en attente tant que la page n'est pas chargée
        self._token = 0                    # identifie le modèle chargé (vignettes)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        if WEBENGINE:
            self.view = QWebEngineView(self)
            s = self.view.settings()
            s.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
            s.setAttribute(QWebEngineSettings.WebAttribute.WebGLEnabled, True)
            self.view.loadFinished.connect(self._on_loaded)
            self.view.load(QUrl.fromLocalFile(str(ui_resources_dir() / "viewer" / "viewer.html")))
            lay.addWidget(self.view, 1)
        else:
            self.view = None
            self.fallback = QLabel("Viewer 3D indisponible (QtWebEngine absent) : aperçu image après traitement Blender.")
            self.fallback.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.fallback.setMinimumHeight(240)
            lay.addWidget(self.fallback, 1)

        bar = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.addItem("Ombré", "shaded")
        self.mode.addItem("Argile", "clay")
        self.mode.addItem("Fil de fer", "wireframe")
        self.mode.addItem("Normales", "normals")
        self.mode.addItem("Orientation des faces (bleu / rouge)", "orientation")
        self.mode.setMaximumWidth(260)
        self.mode.currentIndexChanged.connect(lambda: self._js(f"applyMode({json.dumps(self.mode.currentData())})"))
        self.double = QCheckBox("Faces arrière")
        self.double.setToolTip("Affiche aussi les faces vues de dos (sinon on voit le fond au travers des faces inversées).")
        self.double.toggled.connect(lambda on: self._js(f"setDoubleSide({'true' if on else 'false'})"))
        bg = QPushButton("Fond…")
        bg.clicked.connect(self._pick_bg)
        reset = QPushButton("Recadrer")
        reset.clicked.connect(lambda: self._js("resetView()"))
        shot = QPushButton("Capture")
        shot.setToolTip("Enregistre une capture PNG de la vue")
        shot.clicked.connect(self._snapshot)
        for w in (QLabel("Affichage :"), self.mode, self.double, bg, reset, shot):
            bar.addWidget(w)
        bar.addStretch(1)
        self.caption = QLabel("")
        self.caption.setProperty("muted", True)
        bar.addWidget(self.caption)
        lay.addLayout(bar)

    def _on_loaded(self, ok: bool) -> None:
        self._ready = ok
        pending, self._pending = self._pending, []
        for code in pending:
            self.view.page().runJavaScript(code)

    def _js(self, code: str) -> None:
        if self.view is None:
            return
        if not self._ready:
            if code.startswith("loadGlbBase64") or code.startswith("clearModel"):
                self._pending = [c for c in self._pending
                                 if not c.startswith(("loadGlbBase64", "clearModel"))]  # seul le dernier modèle compte
            self._pending.append(code)
            return
        self.view.page().runJavaScript(code)

    def load_glb(self, path: Path, info: str = "", yaw_deg: float = 0.0) -> None:
        self.current = Path(path)
        self.caption.setText(self.current.name)
        if self.view is None:
            return
        size_mb = self.current.stat().st_size / 1_048_576
        if size_mb > MAX_INLINE_MB:
            self._js(f"clearModel(); setInfo({json.dumps(f'Fichier trop lourd pour le viewer ({size_mb:.0f} Mo)')})")
            return
        b64 = base64.b64encode(self.current.read_bytes()).decode("ascii")
        self._token += 1
        self._js(f"loadGlbBase64('{b64}', {json.dumps(info)}, {float(yaw_deg)}, {self._token})")

    def load_compare(self, path: Path, label_a: str, label_b: str, yaw_deg: float = 0.0) -> None:
        """Affiche un second modèle (B) à droite du modèle courant (A) : même caméra, même mode d'affichage."""
        path = Path(path)
        if self.view is None or not path.exists() or path.stat().st_size / 1_048_576 > MAX_INLINE_MB:
            return
        b64 = base64.b64encode(path.read_bytes()).decode("ascii")
        self._js(f"loadCompareBase64('{b64}', {json.dumps(label_a)}, {json.dumps(label_b)}, {float(yaw_deg)})")

    def load_pair(self, path_a: Path, path_b: Path, info: str, label_a: str, label_b: str) -> None:
        """A puis B côte à côte, sans mise à l'échelle ni réalignement (même repère : RAW / CLEAN)."""
        path_a, path_b = Path(path_a), Path(path_b)
        if self.view is None or not path_a.exists() or not path_b.exists():
            return
        if max(path_a.stat().st_size, path_b.stat().st_size) / 1_048_576 > MAX_INLINE_MB:
            self._js(f"clearModel(); setInfo({json.dumps('Fichier trop lourd pour le viewer')})")
            return
        self.current = path_a
        self.caption.setText(f"{path_a.name} | {path_b.name}")
        a = base64.b64encode(path_a.read_bytes()).decode("ascii")
        b = base64.b64encode(path_b.read_bytes()).decode("ascii")
        self._token += 1
        self._js(f"loadPairBase64('{a}', '{b}', {json.dumps(info)}, {json.dumps(label_a)}, {json.dumps(label_b)}, "
                 f"{self._token})")

    def clear_compare(self) -> None:
        self._js("clearCompare()")

    def capture_thumbnail(self, target: Path, on_saved=None, size: int = 256, timeout_ms: int = 20000) -> None:
        """Enregistre une vignette PNG du modèle courant dès qu'il est chargé (sans grille). Silencieux si échec."""
        if self.view is None:
            return
        token, waited = self._token, [0]

        def attempt() -> None:
            if token != self._token:          # un autre modèle a été demandé entre-temps
                return
            self.view.page().runJavaScript(f"thumbnail({token})", 0, got)

        def got(data_url) -> None:
            if not data_url or "," not in str(data_url):
                waited[0] += 300
                if waited[0] < timeout_ms:
                    QTimer.singleShot(300, attempt)
                return
            img = QImage.fromData(base64.b64decode(str(data_url).split(",", 1)[1]))
            if img.isNull():
                return
            side = min(img.width(), img.height())
            img = img.copy((img.width() - side) // 2, (img.height() - side) // 2, side, side).scaled(
                size, size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
            Path(target).parent.mkdir(parents=True, exist_ok=True)
            if img.save(str(target), "PNG") and on_saved:
                on_saved(Path(target))

        QTimer.singleShot(500, attempt)


    def show_image(self, png: Path) -> None:
        """Repli sans WebEngine : affiche l'aperçu PNG rendu par Blender."""
        if self.view is None and png and Path(png).exists():
            self.fallback.setPixmap(QPixmap(str(png)).scaled(640, 480, Qt.AspectRatioMode.KeepAspectRatio,
                                                             Qt.TransformationMode.SmoothTransformation))

    def clear(self) -> None:
        self.current = None
        self.caption.setText("")
        self._js("clearModel(); setInfo(''); document.getElementById('msg').textContent='Aucun modèle chargé'")

    def _pick_bg(self) -> None:
        c = QColorDialog.getColor(parent=self, title="Couleur de fond")
        if c.isValid():
            self._js(f"setBackground({json.dumps(c.name())})")

    def _snapshot(self) -> None:
        if self.view is None:
            return

        def save(data_url: str) -> None:
            if not data_url or "," not in data_url:
                return
            target_dir = self.capture_dir or Path.home()
            default = unique_path(target_dir / f"{(self.current.stem if self.current else 'capture')}_viewer.png")
            path, _ = QFileDialog.getSaveFileName(self, "Enregistrer la capture", str(default), "PNG (*.png)")
            if path:
                Path(path).write_bytes(base64.b64decode(data_url.split(",", 1)[1]))

        self.view.page().runJavaScript("snapshot()", 0, save)
