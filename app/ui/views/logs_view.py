"""Journal (utilitaire) — vue d'événements lisibles (heure, étape, résultat ; détail technique dépliable) et mode
brut (lignes JSONL comme avant). Simple présentation : les journaux écrits par les services ne changent pas. Une
ligne non reconnue reste affichée avec son composant et son nom d'événement, sans interprétation inventée."""
from __future__ import annotations

import json
import os

from PySide6.QtCore import Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QCheckBox, QComboBox, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton,
                               QStackedWidget, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from app.core.logging import LOG
from app.ui.context import AppContext
from app.ui.theme import THEME

# événement → (étape, résultat, état) ; état : ok | error | warn | cancel | None (neutre)
EVENTS = {
    "project_created": ("Projet", "projet créé", "ok"), "project_opened": ("Projet", "projet ouvert", None),
    "project_create_failed": ("Projet", "création impossible", "error"),
    "image_imported": ("Image", "image importée", "ok"), "image_prepared": ("Image", "image préparée enregistrée", "ok"),
    "input_choice": ("Image", "source de génération choisie", None),
    "extra_view_imported": ("Image", "vue supplémentaire importée", "ok"),
    "extra_view_mirrored": ("Image", "vue miroir créée", "ok"), "mask_computed": ("Image", "masque IA calculé", "ok"),
    "image_upscaled": ("Image", "image agrandie", "ok"), "image_analyzed": ("Image", "analyse IA terminée", "ok"),
    "recommendation_applied": ("Préréglage", "recommandation appliquée", "ok"),
    "preset_applied": ("Préréglage", "préréglage appliqué", "ok"), "preset_saved": ("Préréglage", "préréglage enregistré", "ok"),
    "workflow_submitted": ("Génération", "soumise à ComfyUI", None),
    "execution_finished": ("Génération", "exécution ComfyUI terminée", None),
    "state_completed": ("Génération", "terminée", "ok"), "state_failed": ("Génération", "échec", "error"),
    "state_cancelled": ("Génération", "annulée", "cancel"),
    "generation_failed": ("Génération", "échec", "error"), "generation_crashed": ("Génération", "erreur inattendue", "error"),
    "fidelity_failed": ("Génération", "mesure de silhouette impossible", "warn"),
    "low_vram": ("Génération", "mémoire vidéo faible", "warn"),
    "processing_started": ("Blender", "traitement lancé", None), "processing_completed": ("Blender", "traitement terminé", "ok"),
    "processing_failed": ("Blender", "échec du traitement", "error"),
    "manual_import": ("Blender", "mesh retouché importé", "ok"),
    "comfyui_vram_freed_before_bake": ("Blender", "mémoire ComfyUI libérée avant cuisson", None),
    "exported": ("Export", "fichier exporté", "ok"), "export_lost_vertex_colors": ("Export", "couleurs de sommets perdues", "warn"),
    "comfyui_poll_failed": ("ComfyUI", "état illisible", "warn"), "comfyui_autostart_failed": ("ComfyUI", "démarrage automatique impossible", "warn"),
    "websocket_lost": ("ComfyUI", "connexion de suivi perdue", "warn"),
    "websocket_unavailable": ("ComfyUI", "suivi en direct indisponible", "warn"),
    "unexpected_exception": ("Application", "erreur inattendue", "error"),
}
BY_COMPONENT = {("app", "started"): ("Application", "démarrée", None),
                ("comfyui_process", "started"): ("ComfyUI", "démarré par l'application", None),
                ("comfyui_process", "stopped"): ("ComfyUI", "arrêté", None)}
STATE_STYLE = {"ok": ("✓", "ok"), "error": ("✕", "error"), "warn": ("⚠", "warn"), "cancel": ("—", "faint")}
DETAIL_KEYS = ("run_id", "version", "backend", "backend_id", "profile", "profile_id", "preset", "file", "path",
               "message", "duration_s")


def is_execution_detail(e: dict) -> bool:
    """Sortie Blender ligne à ligne et états intermédiaires d'une génération (affichés sur demande)."""
    ev = e.get("event", "")
    return e.get("component") == "blender_process" or (ev.startswith("state_") and ev not in EVENTS)


def describe(e: dict) -> tuple[str, str, str | None]:
    """(étape, résultat, état) d'une entrée ; non reconnue → composant et événement tels quels."""
    comp, ev = e.get("component", "?"), e.get("event", "?")
    known = BY_COMPONENT.get((comp, ev)) or EVENTS.get(ev)
    if known:
        step, result, state = known
    else:
        step, result, state = comp, ev, None
    if state is None and e.get("level") in ("ERROR", "CRITICAL"):
        state = "error"
    elif state is None and e.get("level") == "WARNING":
        state = "warn"
    data = e.get("data") if isinstance(e.get("data"), dict) else {}
    extra = [f"{data[k]:.0f} s" if k == "duration_s" and isinstance(data[k], (int, float)) else str(data[k])
             for k in DETAIL_KEYS if data.get(k) not in (None, "")]
    if e.get("job_id") and not any(e["job_id"] in x for x in extra):
        extra.append(e["job_id"])
    if extra:
        result += " · " + " · ".join(x[:80] for x in extra[:3])
    return step, result, state


class LogsView(QWidget):
    _entry = Signal(dict)

    def __init__(self, ctx: AppContext) -> None:
        super().__init__()
        self.ctx = ctx
        lay = QVBoxLayout(self)
        row = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.addItem("Événements", "events")
        self.mode.addItem("Journal brut", "raw")
        self.file = QComboBox()
        for name in ("app", "comfyui", "blender", "errors"):
            self.file.addItem(f"logs/{name}.jsonl", name)
        self.level = QComboBox()
        for lv in ("DEBUG", "INFO", "WARNING", "ERROR"):
            self.level.addItem(lv)
        self.level.setCurrentText("INFO")
        self.details = QCheckBox("Détails d'exécution")
        self.details.setToolTip("Affiche aussi la sortie de Blender ligne à ligne et les états intermédiaires des "
                                "générations (toujours visibles dans le journal brut).")
        reload_btn = QPushButton("Recharger")
        open_btn = QPushButton("Ouvrir le dossier logs")
        reload_btn.clicked.connect(self.reload)
        open_btn.clicked.connect(self._open)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.file.currentIndexChanged.connect(self.reload)
        self.level.currentIndexChanged.connect(self.reload)
        self.details.toggled.connect(self.reload)
        for w in (QLabel("Vue :"), self.mode, QLabel("Fichier :"), self.file, QLabel("Niveau min. :"), self.level,
                  self.details, reload_btn, open_btn):
            row.addWidget(w)
        row.addStretch(1)
        lay.addLayout(row)
        self.events = QTreeWidget()
        self.events.setColumnCount(3)
        self.events.setHeaderLabels(["Heure", "Étape", "Résultat"])
        self.events.setRootIsDecorated(True)
        self.events.setUniformRowHeights(False)
        self.events.setWordWrap(True)
        self.events.setColumnWidth(0, 90)
        self.events.setColumnWidth(1, 130)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setMaximumBlockCount(5000)
        self.text.setStyleSheet("font-family: Consolas, monospace; font-size: 11px")
        self.stack = QStackedWidget()
        self.stack.addWidget(self.events)
        self.stack.addWidget(self.text)
        lay.addWidget(self.stack, 1)
        self._entry.connect(self._append)
        LOG.listeners.append(lambda e: self._entry.emit(e))   # thread-safe via signal
        ctx.projectChanged.connect(self.reload)

    def _mode_changed(self) -> None:
        self.stack.setCurrentIndex(0 if self.mode.currentData() == "events" else 1)
        self.details.setEnabled(self.mode.currentData() == "events")

    @staticmethod
    def _fmt(e: dict) -> str:
        data = json.dumps(e.get("data", {}), ensure_ascii=False)
        job = f" {e['job_id']}" if e.get("job_id") else ""
        return f"{e['timestamp'][11:19]} {e['level']:<7} [{e['component']}]{job} {e['event']} {data[:400]}"

    def _keep(self, e: dict) -> bool:
        order = ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]
        level = e.get("level", "INFO")
        return (order.index(level) if level in order else 1) >= order.index(self.level.currentText())

    def _event_item(self, e: dict) -> QTreeWidgetItem | None:
        if not self.details.isChecked() and is_execution_detail(e):
            return None
        step, result, state = describe(e)
        symbol, color = STATE_STYLE.get(state, ("", "text"))
        it = QTreeWidgetItem([str(e.get("timestamp", ""))[11:19], step, f"{symbol} {result}".strip()])
        if state:
            it.setForeground(2, QColor(THEME[color]))
        raw = json.dumps(e, ensure_ascii=False, indent=1)
        child = QTreeWidgetItem(["", "détail", raw])
        child.setToolTip(2, raw[:4000])
        it.addChild(child)
        return it

    def _append(self, e: dict) -> None:
        if not self._keep(e):
            return
        self.text.appendPlainText(self._fmt(e))
        it = self._event_item(e)
        if it is not None:
            self.events.insertTopLevelItem(0, it)   # le plus récent en haut
            while self.events.topLevelItemCount() > 5000:
                self.events.takeTopLevelItem(self.events.topLevelItemCount() - 1)

    def reload(self) -> None:
        self.text.clear()
        self.events.clear()
        ps = self.ctx.project
        if not ps:
            return
        path = ps.root / "logs" / f"{self.file.currentData()}.jsonl"
        if not path.exists():
            self.text.appendPlainText(f"({path.name} vide)")
            self.events.addTopLevelItem(QTreeWidgetItem(["", "", f"({path.name} vide)"]))
            return
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-2000:]
        items = []
        for line in lines:
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                if line.strip():   # ligne illisible : montrée telle quelle, sans interprétation
                    self.text.appendPlainText(line)
                    items.append(QTreeWidgetItem(["", "illisible", line[:300]]))
                continue
            if not isinstance(e, dict) or not self._keep(e):
                continue
            self.text.appendPlainText(self._fmt(e) if "timestamp" in e and "level" in e else line)
            it = self._event_item(e)
            if it is not None:
                items.append(it)
        self.events.addTopLevelItems(list(reversed(items)))

    def _open(self) -> None:
        if self.ctx.project:
            os.startfile(self.ctx.project.root / "logs")  # type: ignore[attr-defined]
