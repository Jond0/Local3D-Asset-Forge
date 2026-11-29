"""La molette ne modifie jamais un réglage : elle fait défiler la page, même au-dessus d'un champ.

Filtre installé sur l'application : sur les listes déroulantes, champs numériques et curseurs, l'événement
molette est redirigé vers la barre de défilement de la zone parente (ou simplement ignoré)."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import (QAbstractScrollArea, QAbstractSlider, QAbstractSpinBox, QApplication, QComboBox,
                               QScrollBar, QWidget)

GUARDED = (QAbstractSpinBox, QComboBox, QAbstractSlider)


class WheelGuard(QObject):
    def eventFilter(self, obj: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() != QEvent.Type.Wheel or not isinstance(obj, GUARDED) or isinstance(obj, QScrollBar):
            return False
        if isinstance(obj, QComboBox) and obj.view().isVisible():
            return False                       # liste déroulante ouverte : la molette parcourt la liste
        parent: QWidget | None = obj.parentWidget()
        while parent is not None and not isinstance(parent, QAbstractScrollArea):
            parent = parent.parentWidget()
        if parent is not None:
            QApplication.sendEvent(parent.verticalScrollBar(), event)
        return True                            # le réglage n'est jamais modifié


def install(app: QApplication) -> WheelGuard:
    guard = WheelGuard(app)
    app.installEventFilter(guard)
    return guard
