"""Section repliable. Replier ne fait que MASQUER le contenu : les champs gardent leurs valeurs et restent actifs
(ils sont lus comme avant par les vues). L'état replié / déplié est mémorisé par clé (ui_state)."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from app.ui import ui_state


class CollapsibleSection(QFrame):
    toggled = Signal(bool)

    def __init__(self, title: str, key: str = "", summary: str = "", expanded: bool = True,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("section")
        self.setProperty("defaultExpanded", expanded)
        self.key = f"sections/{key}" if key else ""
        self.header = QToolButton()
        self.header.setObjectName("sectionHeader")
        self.header.setText(title)
        self.header.setCheckable(True)
        self.header.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.header.setArrowType(Qt.ArrowType.DownArrow)
        self.header.setCursor(Qt.CursorShape.PointingHandCursor)
        self.summary = QLabel(summary)
        self.summary.setObjectName("sectionSummary")
        self.summary.setWordWrap(True)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(8)
        self.header.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        top.addWidget(self.header)
        top.addWidget(self.summary, 1)
        top.addStretch(0)   # titre aligné à gauche quand le résumé est masqué
        self.body = QWidget()
        self.body.setObjectName("sectionBody")
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(10, 4, 8, 8)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setSpacing(2)
        lay.addLayout(top)
        lay.addWidget(self.body)
        start = ui_state.get_bool(self.key, expanded) if self.key else expanded
        self.header.setChecked(start)
        self.header.toggled.connect(self.set_expanded)
        self.set_expanded(start)

    def add(self, widget: QWidget) -> QWidget:
        self.body_layout.addWidget(widget)
        return widget

    def is_expanded(self) -> bool:
        return self.header.isChecked()

    def set_expanded(self, on: bool) -> None:
        if self.header.isChecked() != on:
            self.header.setChecked(on)   # rappelle set_expanded via le signal
            return
        self.body.setVisible(on)
        self.header.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
        self.summary.setVisible(not on and bool(self.summary.text()))
        if self.key:
            ui_state.put(self.key, on)
        self.toggled.emit(on)

    def set_summary(self, text: str) -> None:
        """Résumé affiché quand la section est repliée (ex. un avertissement reste visible)."""
        self.summary.setText(text)
        self.summary.setVisible(not self.is_expanded() and bool(text))
