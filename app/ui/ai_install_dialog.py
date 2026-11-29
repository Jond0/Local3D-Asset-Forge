"""Fenêtre « Installer l'IA sur cet ordinateur » : contrôle du matériel, choix des composants, téléchargement."""
from __future__ import annotations

from html import escape
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QGroupBox, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QTextBrowser,
                               QVBoxLayout)

from app.core.config import MachineConfig, comfyui_root_path
from app.core.errors import ErrorCategory, L3DError
from app.core.paths import resource_root
from app.services.ai_install import (COMPONENTS, COMPONENTS_BY_ID, GB, MINIMUM_TEXT, AiInstaller, Cancelled,
                                     HardwareReport, apply_to_config, check_hardware, default_parent_dir,
                                     installed_components, needed_bytes, resolve)
from app.ui.widgets.error_dialog import show_error
from app.workers.tasks import Task, start

RED, ORANGE, GREEN = "#F28B82", "#F0C75E", "#5BD16B"
LICENSES_FILE = "THIRD_PARTY_LICENSES.md"


def licenses_path() -> Path:
    """Licences des composants, livrées avec l'application (ressources ; l'installateur en place aussi une copie à
    côté de l'exécutable)."""
    return resource_root() / LICENSES_FILE


class LicensesDialog(QDialog):
    """Affiche THIRD_PARTY_LICENSES.md dans l'application : lisible hors ligne, sans programme associé aux .md."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Licences des composants")
        self.resize(820, 640)
        lay = QVBoxLayout(self)
        path = licenses_path()
        self.view = QTextBrowser()
        self.view.setOpenExternalLinks(True)   # liens ouverts au clic seulement
        try:
            self.view.setMarkdown(path.read_text(encoding="utf-8"))
        except OSError:
            self.view.setPlainText(f"Fichier introuvable : {LICENSES_FILE}")
        lay.addWidget(self.view, 1)
        where = QLabel(f"<small>Fichier : {escape(str(path))}</small>")
        where.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        where.setWordWrap(True)
        lay.addWidget(where)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        box.rejected.connect(self.reject)
        lay.addWidget(box)


class AiInstallDialog(QDialog):
    def __init__(self, cfg: MachineConfig, parent=None) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self.task: Task | None = None
        self.installed_root: Path | None = None
        self.setWindowTitle("Installer l'IA sur cet ordinateur")
        self.setMinimumWidth(720)
        lay = QVBoxLayout(self)

        hw = QGroupBox("Matériel")
        hl = QVBoxLayout(hw)
        self.hw_label = QLabel()
        self.hw_label.setWordWrap(True)
        self.hw_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        hl.addWidget(self.hw_label)
        lay.addWidget(hw)

        dest = QGroupBox("Dossier d'installation (ComfyUI y sera placé avec ses modèles)")
        dl = QHBoxLayout(dest)
        current = comfyui_root_path(cfg)
        parent_dir = (current.parent if current and (current / "python_embeded" / "python.exe").exists()
                      else default_parent_dir())
        self.dest = QLineEdit(str(parent_dir))
        self.dest.editingFinished.connect(self._refresh)
        browse = QPushButton("Parcourir…")
        browse.clicked.connect(self._browse)
        dl.addWidget(self.dest, 1)
        dl.addWidget(browse)
        lay.addWidget(dest)

        comp = QGroupBox("Composants")
        cl = QVBoxLayout(comp)
        self.boxes: dict[str, QCheckBox] = {}
        self.notes: dict[str, QLabel] = {}
        self.licenses_dialog: LicensesDialog | None = None
        for c in COMPONENTS:
            box = QCheckBox(f"{c.label} — {c.size / GB:.1f} Go")
            box.setToolTip(c.detail)
            box.setChecked(c.id != "triposr")
            box.toggled.connect(lambda on, cid=c.id: self._toggled(cid, on))
            self.boxes[c.id] = box
            cl.addWidget(box)
            note = QLabel(f"<small style='color:#9AA1AD'>{c.detail}<br>Licence : {escape(c.license)}</small>")
            note.setContentsMargins(24, 0, 0, 4)
            self.notes[c.id] = note
            cl.addWidget(note)
        self.size_label = QLabel()
        cl.addWidget(self.size_label)
        lic = QHBoxLayout()
        self.licenses_btn = QPushButton("Licences des composants…")
        self.licenses_btn.setToolTip("Conditions de chaque licence (fichier " + LICENSES_FILE + ", installé avec "
                                     "l'application) ; lisible sans connexion.")
        self.licenses_btn.clicked.connect(self._show_licenses)
        lic.addWidget(self.licenses_btn)
        lic.addWidget(QLabel(f"<small style='color:#9AA1AD'>Détail : {LICENSES_FILE}, dans le dossier "
                             "d'installation de l'application.</small>"), 1)
        cl.addLayout(lic)
        lay.addWidget(comp)

        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setVisible(False)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(110)
        self.log.setVisible(False)
        lay.addWidget(self.bar)
        lay.addWidget(self.status)
        lay.addWidget(self.log)

        row = QHBoxLayout()
        row.addStretch(1)
        self.go = QPushButton("Installer")
        self.go.setDefault(True)
        self.go.clicked.connect(self._install)
        self.close_btn = QPushButton("Plus tard")
        self.close_btn.clicked.connect(self.reject)
        row.addWidget(self.go)
        row.addWidget(self.close_btn)
        lay.addLayout(row)
        self._refresh()

    def _show_licenses(self) -> None:
        if self.licenses_dialog is None:
            self.licenses_dialog = LicensesDialog(self)
        self.licenses_dialog.show()
        self.licenses_dialog.raise_()

    # ---- état ------------------------------------------------------------------------------------------------------
    def _root(self) -> Path:
        return Path(self.dest.text().strip() or str(default_parent_dir())) / "ComfyUI_windows_portable"

    def _selected(self) -> list[str]:
        return resolve([cid for cid, b in self.boxes.items() if b.isChecked()])

    def _toggled(self, cid: str, on: bool) -> None:
        if on:   # dépendances déclarées par chaque composant (requires)
            for dep in COMPONENTS_BY_ID[cid].requires:
                self.boxes[dep].setChecked(True)
        else:
            for other in COMPONENTS:
                if cid in other.requires:
                    self.boxes[other.id].setChecked(False)
        self._refresh()

    def _browse(self) -> None:
        d = QFileDialog.getExistingDirectory(self, "Dossier d'installation", self.dest.text())
        if d:
            self.dest.setText(str(Path(d)))
            self._refresh()

    def _refresh(self) -> None:
        root = self._root()
        done = installed_components(root)
        for c in COMPONENTS:
            b = self.boxes[c.id]
            b.blockSignals(True)
            if c.id in done:
                b.setChecked(True)
                b.setEnabled(False)
                b.setText(f"{c.label} — déjà installé")
            else:
                b.setEnabled(not c.required)
                if c.required:
                    b.setChecked(True)
                b.setText(f"{c.label} — {c.size / GB:.1f} Go")
            b.blockSignals(False)
        need = needed_bytes(self._selected(), root)
        self.hw = check_hardware(root, need * 1.05)
        self._show_hw(self.hw)
        self.size_label.setText(f"<b>À télécharger / installer : {need / GB:.1f} Go</b> · "
                                f"place libre : {self.hw.disk_free_gb:g} Go")
        self.go.setText("Installer" if need else "Tout est installé — utiliser ce ComfyUI")

    def _show_hw(self, r: HardwareReport) -> None:
        gpu = f"{r.gpu} · {r.vram_gb:g} Go de mémoire vidéo · pilote {r.driver}" if r.gpu else "aucune carte NVIDIA"
        lines = [f"Carte graphique : {gpu}", f"Mémoire vive : {r.ram_gb:g} Go"]
        lines += [f"<span style='color:{RED}'>✗ {m}</span>" for m in r.blocking]
        lines += [f"<span style='color:{ORANGE}'>⚠ {m}</span>" for m in r.warnings]
        if r.ok and not r.warnings:
            lines.append(f"<span style='color:{GREEN}'>✓ Configuration suffisante.</span>")
        if not r.ok:
            lines.append("<br>" + MINIMUM_TEXT.replace("\n", "<br>"))
        self.hw_label.setText("<br>".join(lines))

    # ---- installation ----------------------------------------------------------------------------------------------
    def _install(self) -> None:
        self._refresh()
        hw = self.hw
        disk_only = [m for m in hw.blocking if m.startswith("Place insuffisante")]
        if disk_only:
            QMessageBox.warning(self, "Place insuffisante", disk_only[0] + "\nChoisissez un autre dossier.")
            return
        if not hw.ok:
            text = ("Cet ordinateur n'a pas la configuration minimum : l'IA locale sera inutilisable "
                    "(les générations échoueront ou n'aboutiront pas).\n\n" + "\n".join(hw.blocking) +
                    "\n\n" + MINIMUM_TEXT + "\n\nInstaller quand même ?")
            if QMessageBox.warning(self, "Configuration insuffisante", text,
                                   QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                   QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
        parent_dir, selected = Path(self.dest.text().strip()), self._selected()
        for w in (*self.boxes.values(), self.dest, self.go):
            w.setEnabled(False)
        self.bar.setVisible(True)
        self.log.setVisible(True)
        self.close_btn.setText("Annuler")
        self.close_btn.clicked.disconnect()
        self.close_btn.clicked.connect(self._cancel)

        def work(task: Task):
            inst = AiInstaller(parent_dir, selected,
                               lambda frac, msg: task.signals.progress.emit(f"{frac:.4f}", msg),
                               task.cancel.is_set)
            try:
                return inst.run()
            except Cancelled:
                raise L3DError(ErrorCategory.CANCELLED, "Installation annulée.") from None

        self.task = Task(work, "installation de l'IA")
        self.task.signals.progress.connect(self._progress)
        self.task.signals.result.connect(self._done)
        self.task.signals.error.connect(self._failed)
        self.task.signals.finished.connect(self._finished)
        start(self.task)

    def _progress(self, frac: str, msg: str) -> None:
        self.bar.setValue(int(float(frac) * 1000))
        if msg:
            if "Mo/s" not in msg:   # pas les ticks de téléchargement
                self.log.appendPlainText(msg)
            self.status.setText(msg)

    def _done(self, root: Path) -> None:
        apply_to_config(self.cfg, root)
        self.installed_root = root
        QMessageBox.information(self, "IA installée",
                                f"L'IA est installée dans {root}.\nL'application démarrera ComfyUI elle-même "
                                "(30 à 60 s au premier lancement).")
        self.accept()

    def _failed(self, err) -> None:
        if err.category == ErrorCategory.CANCELLED:
            self.status.setText("Installation annulée. Relancez-la plus tard : elle reprendra où elle s'est arrêtée.")
            return
        show_error(self, err, "Installation de l'IA")
        self.status.setText("Échec. Relancez l'installation : les fichiers déjà téléchargés sont conservés.")

    def _finished(self) -> None:
        self.task = None
        for w in (self.dest, self.go):
            w.setEnabled(True)
        self.close_btn.setText("Fermer")
        self.close_btn.clicked.disconnect()
        self.close_btn.clicked.connect(self.reject)
        if self.installed_root is None:
            self._refresh()

    def _cancel(self) -> None:
        if self.task:
            self.task.cancel.set()
            self.status.setText("Annulation…")

    def reject(self) -> None:
        if self.task:   # fermeture pendant l'installation = annulation
            self._cancel()
            return
        super().reject()


def run_from_installer(cfg: MachineConfig) -> None:
    """Appelé par `--install-ai` (fin de l'installateur), avant la fenêtre principale."""
    AiInstallDialog(cfg).exec()
