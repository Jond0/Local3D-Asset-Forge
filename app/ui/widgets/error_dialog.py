"""Affichage d'une erreur : message compréhensible + cause + action + détails techniques dépliables."""
from __future__ import annotations

from PySide6.QtWidgets import QMessageBox, QWidget

from app.core.errors import ErrorCategory, L3DError


def show_error(parent: QWidget | None, err: L3DError, title: str = "Erreur") -> None:
    if err.category == ErrorCategory.CANCELLED:
        QMessageBox.information(parent, "Annulé", err.message)
        return
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setWindowTitle(title)
    box.setText(err.message)
    box.setInformativeText(err.user_text().split("\n", 1)[1].strip() if "\n" in err.user_text() else "")
    if err.original or err.request:
        box.setDetailedText((f"Requête / commande :\n{err.request}\n\n" if err.request else "") +
                            f"Message original :\n{err.original}")
    box.exec()
