"""Thème graphite + accent cyan, repris (copie, sans dépendance) de Material Forge.

Les surfaces s'éclaircissent avec l'élévation : fenêtre < panneaux < cartes < champs survolés.
Les couleurs d'état (succès / attente / erreur) restent séparées de l'accent.
"""
from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from app.core.paths import ui_resources_dir

THEME = {
    "bg": "#16181C",          # fenêtre, derrière les panneaux
    "panel": "#1D2024",       # panneaux, barres
    "card": "#24272D",        # cadres, éléments de liste
    "raised": "#2C3038",      # boutons
    "hover": "#353A43",
    "input": "#14161A",
    "border": "#30343C",
    "border_hi": "#424854",
    "text": "#E7E9ED",
    "dim": "#9AA1AD",
    "faint": "#6B717C",
    "accent": "#35C2E0",
    "accent_hi": "#5AD3EC",
    "accent_lo": "#1F8EA8",
    "on_accent": "#0B171B",
    "ok": "#5BD16B",
    "warn": "#F0C75E",
    "error": "#F28B82",
}

STYLE = """
* { outline: 0; }
QWidget { color: %(text)s; font-family: "Segoe UI", "Inter", sans-serif; font-size: 13px; }
QMainWindow, QDialog { background: %(bg)s; }
QMainWindow::separator { background: %(bg)s; width: 5px; height: 5px; }
QSplitter::handle { background: %(bg)s; }
QSplitter::handle:horizontal { width: 5px; }
QSplitter::handle:vertical { height: 5px; }
QSplitter::handle:hover { background: %(accent_lo)s; }
QLabel { background: transparent; }
QLabel[muted="true"] { color: %(dim)s; }
QLabel#panelTitle { font-weight: 700; color: %(text)s; padding: 2px 2px; }
QLabel#errorText { color: %(error)s; }
QLabel#warnText { color: %(warn)s; }

QMenuBar { background: %(bg)s; padding: 2px 4px; }
QMenuBar::item { padding: 4px 10px; border-radius: 5px; background: transparent; }
QMenuBar::item:selected { background: %(raised)s; }
QMenu { background: %(card)s; border: 1px solid %(border_hi)s; border-radius: 8px; padding: 5px; }
QMenu::item { padding: 6px 26px 6px 14px; border-radius: 5px; }
QMenu::item:selected { background: %(accent)s; color: %(on_accent)s; }
QMenu::item:disabled { color: %(faint)s; }
QMenu::separator { height: 1px; background: %(border)s; margin: 5px 8px; }

/* ---- barre des étapes (onglets du parcours) ---- */
QWidget#stepBar { background: %(bg)s; border-bottom: 1px solid %(border)s; }
QTabBar#steps { background: transparent; qproperty-drawBase: 0; }
QTabBar#steps::tab { background: transparent; color: %(dim)s; padding: 9px 16px; margin: 0 2px; border: none;
                     border-bottom: 2px solid transparent; font-size: 13px; }
QTabBar#steps::tab:hover { color: %(text)s; }
QTabBar#steps::tab:selected { color: %(text)s; border-bottom: 2px solid %(accent)s; font-weight: 600; }

/* ---- panneaux ---- */
QWidget#sidePanel, QWidget#shelf, QWidget#pagePanel { background: %(panel)s; }
QStackedWidget, QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
QWidget#presetBar { background: %(panel)s; border-bottom: 1px solid %(border)s; }
QWidget#viewerBar { background: %(panel)s; }

QTabWidget::pane { border: none; background: %(panel)s; }
QTabBar { background: transparent; qproperty-drawBase: 0; }
QTabBar::tab { background: transparent; color: %(dim)s; padding: 7px 12px; margin: 0 1px; border: none;
               border-bottom: 2px solid transparent; }
QTabBar::tab:hover { color: %(text)s; }
QTabBar::tab:selected { color: %(text)s; border-bottom: 2px solid %(accent)s; }

QGroupBox { background: %(card)s; border: 1px solid %(border)s; border-radius: 9px; margin-top: 22px;
            padding: 12px 8px 8px 8px; }
QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top left; left: 4px; top: 2px; padding: 0 4px;
                   color: %(accent)s; font-weight: 700; }
QGroupBox:flat { background: transparent; border: none; padding: 0; }
QGroupBox::indicator { width: 14px; height: 14px; border-radius: 4px; border: 1px solid %(border_hi)s;
                       background: %(input)s; }
QGroupBox::indicator:checked { background: %(accent)s; border-color: %(accent)s; image: url(%(icons)s/check.png); }

/* ---- boutons ---- */
QPushButton { background: %(raised)s; border: 1px solid %(border_hi)s; border-radius: 6px; padding: 6px 12px; }
QPushButton:hover { background: %(hover)s; border-color: %(faint)s; }
QPushButton:pressed { background: %(card)s; }
QPushButton:checked { background: %(accent_lo)s; border-color: %(accent)s; color: white; }
QPushButton:disabled { color: %(faint)s; background: %(card)s; border-color: %(border)s; }
QPushButton[primary="true"] { background: %(accent)s; color: %(on_accent)s; border: 1px solid %(accent)s;
                              padding: 7px 18px; font-weight: 700; }
QPushButton[primary="true"]:hover { background: %(accent_hi)s; }
QPushButton[primary="true"]:pressed { background: %(accent_lo)s; }
QPushButton[primary="true"]:disabled { background: %(card)s; color: %(faint)s; border-color: %(border)s; }
QPushButton[danger="true"] { color: %(error)s; }

QToolButton { background: %(raised)s; border: 1px solid %(border_hi)s; border-radius: 6px; padding: 4px 8px; }
QToolButton:hover { background: %(hover)s; border-color: %(faint)s; }
QToolButton:checked { background: %(accent_lo)s; border-color: %(accent)s; color: white; }
QToolButton:disabled { color: %(faint)s; background: %(card)s; border-color: %(border)s; }

/* ---- champs ---- */
QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox, QPlainTextEdit, QTextEdit {
    background: %(input)s; border: 1px solid %(border)s; border-radius: 6px; padding: 4px 7px;
    selection-background-color: %(accent)s; selection-color: %(on_accent)s; }
QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover { border-color: %(border_hi)s; }
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus { border-color: %(accent)s; }
QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled { color: %(faint)s; }
QComboBox { padding-right: 24px; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox::down-arrow { image: url(%(icons)s/arrow_down.png); width: 10px; height: 6px; }
QComboBox::down-arrow:hover { image: url(%(icons)s/arrow_down_hover.png); }
QComboBox QAbstractItemView { background: %(card)s; border: 1px solid %(border_hi)s; border-radius: 6px; padding: 4px;
                              selection-background-color: %(accent)s; selection-color: %(on_accent)s; }
QSpinBox::up-button, QDoubleSpinBox::up-button, QSpinBox::down-button, QDoubleSpinBox::down-button {
    width: 16px; border: none; background: transparent; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow { image: url(%(icons)s/arrow_up.png); width: 8px; height: 5px; }
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow { image: url(%(icons)s/arrow_down.png); width: 8px; height: 5px; }

QCheckBox, QRadioButton { spacing: 7px; background: transparent; }
QCheckBox::indicator { width: 15px; height: 15px; border-radius: 4px; border: 1px solid %(border_hi)s;
                       background: %(input)s; }
QCheckBox::indicator:hover { border-color: %(accent)s; }
QCheckBox::indicator:checked { background: %(accent)s; border-color: %(accent)s; image: url(%(icons)s/check.png); }
QRadioButton::indicator { width: 14px; height: 14px; border-radius: 8px; border: 1px solid %(border_hi)s;
                          background: %(input)s; }
QRadioButton::indicator:hover { border-color: %(accent)s; }
QRadioButton::indicator:checked { background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5,
                                  stop:0 %(accent)s, stop:0.45 %(accent)s, stop:0.55 %(input)s, stop:1 %(input)s);
                                  border-color: %(accent)s; }

QSlider { background: transparent; min-height: 18px; }
QSlider::groove:horizontal { height: 4px; background: %(border_hi)s; border-radius: 2px; }
QSlider::sub-page:horizontal { background: %(accent)s; border-radius: 2px; }
QSlider::handle:horizontal { width: 14px; height: 14px; margin: -6px 0; border-radius: 7px; background: %(text)s;
                             border: 2px solid %(panel)s; }
QSlider::handle:horizontal:hover { background: white; border-color: %(accent)s; }

/* ---- listes, tableaux ---- */
QListWidget, QTableWidget { background: %(input)s; border: 1px solid %(border)s; border-radius: 8px; padding: 4px;
                            alternate-background-color: %(card)s; gridline-color: %(border)s; }
QListWidget::item { border-radius: 7px; padding: 3px; color: %(dim)s; }
QListWidget::item:hover { background: %(card)s; color: %(text)s; }
QListWidget::item:selected { background: %(raised)s; color: %(text)s; border: 1px solid %(accent)s; }
QTableWidget::item:selected { background: %(raised)s; color: %(text)s; }
QHeaderView::section { background: %(card)s; color: %(dim)s; border: none; border-bottom: 1px solid %(border)s;
                       padding: 5px 8px; font-weight: 600; }

/* ---- étagère des runs ---- */
QListWidget#runShelf { background: transparent; border: none; padding: 2px; }
QListWidget#runShelf::item { background: %(card)s; border: 1px solid %(border)s; border-radius: 8px; padding: 6px;
                             margin: 3px; color: %(text)s; }
QListWidget#runShelf::item:hover { border-color: %(border_hi)s; background: %(raised)s; }
QListWidget#runShelf::item:selected { border: 2px solid %(accent)s; background: %(raised)s; }

QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: %(border_hi)s; border-radius: 3px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: %(faint)s; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: %(border_hi)s; border-radius: 3px; min-width: 30px; }
QScrollBar::handle:horizontal:hover { background: %(faint)s; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

QToolTip { background: %(card)s; color: %(text)s; border: 1px solid %(border_hi)s; border-radius: 6px; padding: 6px 8px; }
QStatusBar { background: %(bg)s; color: %(dim)s; border-top: 1px solid %(border)s; }
QStatusBar::item { border: none; }
QProgressBar { background: %(input)s; border: 1px solid %(border)s; border-radius: 6px; text-align: center;
               color: %(text)s; font-weight: 600; min-height: 18px; }
QProgressBar::chunk { background: %(accent_lo)s; border-radius: 5px; }

/* --- composants communs de la refonte (incrément 1) --- */
QTabBar#steps[utility="true"]::tab:selected { color: %(dim)s; border-bottom: 2px solid transparent; font-weight: 400; }
QPushButton#utilityButton { background: transparent; color: %(dim)s; border: 1px solid transparent; border-radius: 6px;
                            padding: 6px 12px; }
QPushButton#utilityButton:hover { color: %(text)s; border-color: %(border)s; }
QPushButton#utilityButton:checked { color: %(text)s; background: %(card)s; border-color: %(accent_lo)s; }
QToolButton#presetChipButton { background: transparent; color: %(text)s; border: 1px solid %(border_hi)s;
                               border-radius: 6px; padding: 4px 10px; }
QToolButton#presetChipButton:hover { border-color: %(accent_lo)s; }
QToolButton#presetChipButton::menu-indicator { image: none; width: 0; }
QFrame#card { background: %(panel)s; border: 1px solid %(border)s; border-radius: 10px; }
QFrame#card QLabel { background: transparent; }
QFrame#section { background: transparent; border: none; border-top: 1px solid %(border)s; }
QToolButton#sectionHeader { background: transparent; border: none; color: %(text)s; font-weight: 600; padding: 4px 2px; }
QToolButton#sectionHeader:hover { color: %(accent_hi)s; }
QLabel#sectionSummary { color: %(dim)s; }
QPushButton#segment { background: transparent; color: %(dim)s; border: 1px solid %(border)s; border-radius: 6px;
                      padding: 5px 14px; }
QPushButton#segment:hover { color: %(text)s; border-color: %(border_hi)s; }
QPushButton#segment:checked { color: %(text)s; background: %(card)s; border-color: %(accent)s; font-weight: 600; }
QFrame#actionBar { background: %(panel)s; border-top: 1px solid %(border)s; }
QListWidget#recentProjects { background: %(input)s; border: 1px solid %(border)s; border-radius: 8px; padding: 4px; }
QListWidget#recentProjects::item { border-radius: 6px; margin: 1px 0; }
QListWidget#recentProjects::item:hover { background: %(card)s; }
QListWidget#recentProjects::item:selected { background: %(hover)s; border: 1px solid %(accent_lo)s; }
"""


def stylesheet() -> str:
    return STYLE % {**THEME, "icons": (ui_resources_dir() / "ui").as_posix()}


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    t = THEME
    pal = QPalette()
    roles = {
        QPalette.ColorRole.Window: t["panel"], QPalette.ColorRole.WindowText: t["text"],
        QPalette.ColorRole.Base: t["input"], QPalette.ColorRole.AlternateBase: t["card"],
        QPalette.ColorRole.ToolTipBase: t["card"], QPalette.ColorRole.ToolTipText: t["text"],
        QPalette.ColorRole.Text: t["text"], QPalette.ColorRole.Button: t["raised"],
        QPalette.ColorRole.ButtonText: t["text"], QPalette.ColorRole.BrightText: t["error"],
        QPalette.ColorRole.Link: t["accent"], QPalette.ColorRole.Highlight: t["accent"],
        QPalette.ColorRole.HighlightedText: t["on_accent"], QPalette.ColorRole.PlaceholderText: t["faint"],
    }
    for role, color in roles.items():
        pal.setColor(role, QColor(color))
    for role in (QPalette.ColorRole.WindowText, QPalette.ColorRole.Text, QPalette.ColorRole.ButtonText):
        pal.setColor(QPalette.ColorGroup.Disabled, role, QColor(t["faint"]))
    app.setPalette(pal)
    app.setStyleSheet(stylesheet())


def color(name: str) -> str:
    """Couleur du thème pour le texte riche (HTML des QLabel) : jamais de valeur en dur dans les vues."""
    return THEME[name]
