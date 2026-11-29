from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QComboBox, QScrollArea, QSpinBox, QVBoxLayout, QWidget

from app.core.formatting import fmt_duration
from app.ui.wheel_guard import install


def _wheel(widget, delta=-120):
    pos = QPointF(widget.rect().center())
    return QWheelEvent(pos, QPointF(widget.mapToGlobal(pos.toPoint())), QPoint(0, 0), QPoint(0, delta),
                       Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)


def test_wheel_never_changes_settings_but_scrolls(qtbot, qapp):
    install(qapp)
    content = QWidget()
    lay = QVBoxLayout(content)
    spin, combo = QSpinBox(), QComboBox()
    spin.setRange(0, 100)
    spin.setValue(50)
    combo.addItems(["a", "b", "c"])
    lay.addWidget(spin)
    lay.addWidget(combo)
    lay.addSpacing(3000)
    area = QScrollArea()
    area.setWidget(content)
    area.setWidgetResizable(True)
    area.resize(300, 200)
    qtbot.addWidget(area)
    area.show()
    qtbot.waitExposed(area)
    for _ in range(3):
        QApplication.sendEvent(spin, _wheel(spin))
        QApplication.sendEvent(combo, _wheel(combo))
    assert spin.value() == 50 and combo.currentIndex() == 0
    assert area.verticalScrollBar().value() > 0          # la page a défilé


def test_fmt_duration():
    assert fmt_duration(6.42) == "6,4 s"
    assert fmt_duration(176.4) == "2 min 56 s"
    assert fmt_duration(3725) == "1 h 02 min"
