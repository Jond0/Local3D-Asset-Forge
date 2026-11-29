"""Dialogue « Signaler un problème » : crée un zip local anonymisé ; rien n'est envoyé automatiquement."""
from __future__ import annotations

import subprocess
from pathlib import Path

from PySide6.QtCore import QStandardPaths, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox, QLabel, QMessageBox, QVBoxLayout

from app.services.report_service import ISSUES_URL, build_report


class ReportDialog(QDialog):
    def __init__(self, parent=None, project_dir: Path | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Signaler un problème")
        self.project_dir = project_dir
        lay = QVBoxLayout(self)
        intro = QLabel("Un rapport anonymisé (version, matériel, journaux) sera créé dans vos Documents.\n"
                       "Rien n'est envoyé : vous le joignez vous-même à votre signalement sur GitHub.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.images = QCheckBox("Joindre les images du projet ouvert")
        self.images.setChecked(False)
        self.images.setEnabled(project_dir is not None)
        lay.addWidget(self.images)
        box = QDialogButtonBox(self)
        box.addButton("Créer le rapport", QDialogButtonBox.ButtonRole.AcceptRole)
        box.addButton(QDialogButtonBox.StandardButton.Cancel)
        box.accepted.connect(self._create)
        box.rejected.connect(self.reject)
        lay.addWidget(box)

    def _create(self) -> None:
        docs = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation) or str(Path.home())
        try:
            zpath = build_report(Path(docs) / "Local3D", self.project_dir, self.images.isChecked())
        except Exception as exc:
            QMessageBox.warning(self, "Signaler un problème", f"Rapport impossible : {exc}")
            return
        subprocess.Popen(["explorer", f"/select,{zpath}"])
        QDesktopServices.openUrl(QUrl(ISSUES_URL))
        self.accept()
