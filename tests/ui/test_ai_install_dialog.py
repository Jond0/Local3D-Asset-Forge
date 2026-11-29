"""Assistant d'installation de l'IA : la licence de chaque composant est affichée, et le détail
(THIRD_PARTY_LICENSES.md) s'ouvre dans l'application, sans connexion. Données isolées, rien n'est téléchargé."""
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_each_component_license_is_shown_and_details_open_offline(qapp, monkeypatch, tmp_path):
    from app.core.config import MachineConfig
    from app.services.ai_install import COMPONENTS
    from app.ui.ai_install_dialog import LICENSES_FILE, AiInstallDialog
    monkeypatch.setenv("LOCAL3D_DATA_DIR", str(tmp_path / "donnees"))   # dossier proposé : données isolées
    dlg = AiInstallDialog(MachineConfig())
    try:
        for c in COMPONENTS:
            assert c.license and f"Licence : {c.license}" in dlg.notes[c.id].text(), c.id
        assert dlg.licenses_btn.text() == "Licences des composants…"
        dlg.licenses_btn.click()
        view = dlg.licenses_dialog.view.toPlainText()
        assert "Licences des composants tiers" in view and "DINOv3" in view    # Markdown rendu, lu sur le disque
        labels = [lbl.text() for lbl in dlg.licenses_dialog.findChildren(type(dlg.notes["base"]))]
        assert any(LICENSES_FILE in t for t in labels)                          # nom du fichier affiché
    finally:
        if dlg.licenses_dialog:
            dlg.licenses_dialog.close()
        dlg.close()
