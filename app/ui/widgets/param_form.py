"""Formulaire généré à partir des ParamSpec d'un backend (aucune logique propre à un modèle)."""
from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDoubleSpinBox, QFormLayout, QGroupBox, QLineEdit, QSpinBox,
                               QVBoxLayout, QWidget)

from app.backends.base import ParamSpec


def _decimals(spec: ParamSpec) -> int:
    """Décimales nécessaires pour représenter exactement pas, défaut et minimum (2 à 6) : sans cela, un défaut
    comme 0,006 serait arrondi à 0,01 par le champ et envoyé tel quel."""
    need = 2
    for v in (spec.step, spec.default, spec.minimum):
        if isinstance(v, float) and v:
            for d in range(2, 7):
                if abs(round(v, d) - v) < 1e-12:
                    need = max(need, d)
                    break
            else:
                need = 6
    return need


class ParamForm(QWidget):
    """advanced_host : widget (ex. section repliable) qui reçoit les réglages avancés ; sinon case « Avancé »."""

    def __init__(self, parent: QWidget | None = None, advanced_host: QWidget | None = None) -> None:
        super().__init__(parent)
        self._widgets: dict[str, tuple[ParamSpec, QWidget]] = {}
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._adv_host = advanced_host
        self._adv_form: QFormLayout | None = None
        if advanced_host is not None:
            self._adv_form = QFormLayout(advanced_host)
            self._adv_form.setContentsMargins(0, 0, 0, 0)
            self._adv_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)

    def advanced_count(self) -> int:
        return sum(1 for spec, _ in self._widgets.values() if spec.advanced)

    def set_specs(self, specs: tuple[ParamSpec, ...], values: dict[str, Any] | None = None) -> None:
        while self._layout.count():
            item = self._layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._widgets.clear()
        if self._adv_form is not None:
            while self._adv_form.rowCount():
                self._adv_form.removeRow(0)   # détruit les champs de l'ancien générateur
        values = values or {}
        main = QFormLayout()
        main.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        adv_box = QGroupBox("Avancé")
        adv_box.setCheckable(True)
        adv_box.setChecked(False)
        adv = QFormLayout(adv_box)
        for spec in specs:
            w = self._make(spec, values.get(spec.key, spec.default))
            w.setToolTip(spec.help)
            w.setEnabled(spec.enabled)
            label = spec.label + ("" if spec.enabled else " (non applicable)")
            target = (self._adv_form if self._adv_form is not None else adv) if spec.advanced else main
            target.addRow(label, w)
            self._widgets[spec.key] = (spec, w)
        holder = QWidget()
        holder.setLayout(main)
        self._layout.addWidget(holder)
        if adv.rowCount():
            adv_box.setFlat(True)     # replié : simple case à cocher, sans cadre vide
            adv_box.toggled.connect(lambda on: adv_box.setFlat(not on))
            adv_box.toggled.connect(lambda on: [adv.itemAt(i).widget().setVisible(on) for i in range(adv.count())
                                                if adv.itemAt(i).widget()])
            for i in range(adv.count()):
                if adv.itemAt(i).widget():
                    adv.itemAt(i).widget().setVisible(False)
            self._layout.addWidget(adv_box)

    @staticmethod
    def _make(spec: ParamSpec, value: Any) -> QWidget:
        if spec.kind == "choice":
            w = QComboBox()
            w.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            w.setMinimumContentsLength(8)
            for c in spec.choices:
                w.addItem(str(c), c)
            idx = w.findData(value)
            w.setCurrentIndex(max(0, idx))
            return w
        if spec.kind == "int":
            w = QSpinBox()
            w.setRange(int(spec.minimum if spec.minimum is not None else -2**31),
                       int(spec.maximum if spec.maximum is not None else 2**31 - 1))
            if spec.step:
                w.setSingleStep(int(spec.step))
            w.setValue(int(value))
            return w
        if spec.kind == "text":
            w = QLineEdit(str(value))
            w.setPlaceholderText(str(spec.default))
            return w
        if spec.kind == "float":
            w = QDoubleSpinBox()
            w.setDecimals(_decimals(spec))   # 2 par défaut ; plus si le pas, le défaut ou le minimum l'exigent
            w.setRange(spec.minimum if spec.minimum is not None else -1e9, spec.maximum if spec.maximum is not None else 1e9)
            w.setSingleStep(spec.step or 0.1)
            w.setValue(float(value))
            return w
        w = QCheckBox()
        w.setChecked(bool(value))
        return w

    def values(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, (spec, w) in self._widgets.items():
            if not spec.enabled:
                continue
            if isinstance(w, QComboBox):
                out[key] = w.currentData()
            elif isinstance(w, (QSpinBox, QDoubleSpinBox)):
                out[key] = w.value()
            elif isinstance(w, QCheckBox):
                out[key] = w.isChecked()
            elif isinstance(w, QLineEdit):
                out[key] = w.text().strip()
        return out
