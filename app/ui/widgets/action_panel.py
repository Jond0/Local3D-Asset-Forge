"""Panneau de réglages : contenu qui défile + barre d'actions fixe en bas (l'action principale reste toujours
accessible, quelle que soit la hauteur de la fenêtre). Utilisé par les étapes au fil des incréments."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QScrollArea, QVBoxLayout, QWidget


class ActionPanel(QWidget):
    def __init__(self, content: QWidget, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.scroll = QScrollArea()
        self.scroll.setWidget(content)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.bar = QFrame()
        self.bar.setObjectName("actionBar")
        self.bar_layout = QHBoxLayout(self.bar)
        self.bar_layout.setContentsMargins(8, 8, 8, 8)
        self.bar_layout.setSpacing(8)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.scroll, 1)
        lay.addWidget(self.bar)
        self._lay = lay

    def add_footer(self, widget: QWidget) -> QWidget:
        """Zone fixe juste au-dessus de la barre d'actions (avancement d'une tâche, par ex.)."""
        widget.setContentsMargins(8, 4, 8, 0)
        self._lay.insertWidget(self._lay.indexOf(self.bar), widget)
        return widget

    def add_action(self, button: QPushButton, primary: bool = False) -> QPushButton:
        if primary:
            button.setProperty("primary", True)
        self.bar_layout.addWidget(button)
        return button

    def add_stretch(self) -> None:
        self.bar_layout.addStretch(1)
