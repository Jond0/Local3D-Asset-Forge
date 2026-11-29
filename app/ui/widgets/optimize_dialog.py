"""Fenêtre « Essayer des variantes… » : budget de temps, variantes prévues (et pourquoi certaines ne le sont pas), lancement."""
from __future__ import annotations

from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QListWidget, QVBoxLayout)

from app.core.formatting import fmt_duration
from app.services import optimize
from app.ui.context import AppContext


class OptimizeDialog(QDialog):
    def __init__(self, ctx: AppContext, run_id: str, parent=None) -> None:
        super().__init__(parent)
        self.ctx = ctx
        self.run = ctx.project.project.run(run_id)
        self.backend = ctx.registry.get(self.run.backend_id)
        self.setWindowTitle(f"Essayer des variantes de {run_id}")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        intro = QLabel("Essaie, dans le temps choisi, d'autres extractions de ce résultat sans relancer l'IA, puis "
                       "d'autres seeds. Chaque variante est un nouveau run : rien n'est écrasé ni supprimé. Les "
                       "extractions essayées sont au moins aussi nettes que celle choisie.<br><br>"
                       "Classement : ressemblance de la silhouette à la photo et propreté du maillage. Il sert à "
                       "comparer les essais d'un même générateur, pas des générateurs entre eux, et ne juge ni le "
                       "relief ni les détails. Le mieux classé est marqué ★ et sélectionné ; vous pouvez en "
                       "choisir un autre ensuite.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        form = QFormLayout()
        self.budget = QComboBox()
        for label, seconds in optimize.BUDGETS.items():
            self.budget.addItem(label, seconds)
        self.budget.currentIndexChanged.connect(self._refresh)
        form.addRow("Temps de calcul :", self.budget)
        lay.addLayout(form)
        lay.addWidget(QLabel("Variantes prévues :"))
        self.list = QListWidget()
        self.list.setMinimumHeight(140)
        lay.addWidget(self.list)
        self.notes = QLabel("")
        self.notes.setWordWrap(True)
        self.notes.setProperty("muted", True)
        lay.addWidget(self.notes)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.go = buttons.addButton("Lancer les essais", QDialogButtonBox.ButtonRole.AcceptRole)
        self.go.setProperty("primary", True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        self.plan = optimize.Plan()
        self._refresh()

    @property
    def budget_label(self) -> str:
        return self.budget.currentText()

    def _refresh(self) -> None:
        self.plan = optimize.plan_for_run(self.ctx.project, self.run, self.backend, self.ctx.cfg,
                                          float(self.budget.currentData()))
        self.list.clear()
        for c in self.plan.candidates:
            kind = "sans relancer l'IA" if c.kind == "extraction" else "nouvelle génération"
            self.list.addItem(f"{c.label} — {kind}, ≈ {fmt_duration(c.seconds)}")
        total = f"Total estimé : ≈ {fmt_duration(self.plan.seconds)}." if self.plan.candidates else \
            "Aucune variante possible dans ce budget."
        self.notes.setText("<br>".join([total, *self.plan.notes]))
        self.go.setEnabled(bool(self.plan.candidates))
