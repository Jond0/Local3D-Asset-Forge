"""Badge d'état : symbole + mot + couleur (jamais la couleur seule).

Les états sont distincts et ne se confondent pas avec une validation : un résultat disponible ou un traitement
terminé n'est PAS « validé » ; seule l'action de l'utilisateur produit « Validée »."""
from __future__ import annotations

from PySide6.QtWidgets import QLabel

from app.ui.theme import THEME

# clé → (symbole, mot par défaut, couleur du thème)
STATES = {
    "result": ("●", "Résultat disponible", "accent"),
    "processed": ("■", "Traitement terminé", "dim"),
    "review": ("◆", "À examiner", "accent"),
    "validated": ("✓", "Validée", "ok"),
    "rejected": ("⊘", "Rejetée", "faint"),
    "failed": ("✕", "Échec", "error"),
    "cancelled": ("—", "Annulé", "faint"),
    "running": ("◌", "En cours", "warn"),
    "unsaved": ("⚠", "Modifié, non enregistré", "warn"),
    "saved": ("■", "Enregistrée", "ok"),
    "warning": ("⚠", "Avertissement", "warn"),
    "none": ("○", "Aucun résultat", "faint"),
}


def badge_html(state: str, text: str | None = None) -> str:
    symbol, word, color = STATES[state]
    c = THEME[color]
    return (f"<span style='color:{c}; border:1px solid {c}; border-radius:8px; padding:0 6px'>"
            f"{symbol} {text or word}</span>")


class StatusBadge(QLabel):
    def __init__(self, state: str = "none", text: str | None = None) -> None:
        super().__init__()
        self.setObjectName("statusBadge")
        self.state = ""
        self.set_state(state, text)

    def set_state(self, state: str, text: str | None = None) -> None:
        symbol, word, color = STATES[state]
        self.state = state
        self.setText(f"{symbol} {text or word}")
        c = THEME[color]
        self.setStyleSheet(f"QLabel#statusBadge {{ color: {c}; border: 1px solid {c}; border-radius: 9px; "
                           f"padding: 1px 8px; background: transparent; }}")
        self.setAccessibleName(text or word)
