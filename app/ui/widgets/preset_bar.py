"""Préréglages : puce compacte dans la barre du haut (« Préréglage : … ▾ »).

Le menu liste les préréglages ; en choisir un ouvre une fenêtre qui montre ce qu'il va changer, regroupé par étape
(Image, Génération, Blender), anciennes → nouvelles valeurs, avant « Appliquer ». Rien n'est appliqué au survol ni à
l'ouverture du menu. Après une retouche manuelle, la puce indique que les réglages diffèrent du préréglage (sans les
modifier). L'application elle-même (apply) est inchangée : générateur, Blender, puis image (relance la préparation)."""
from __future__ import annotations

from html import escape

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QInputDialog, QLabel, QMenu,
                               QMessageBox, QScrollArea, QToolButton, QVBoxLayout, QWidget)

from app.core.logging import LOG
from app.services import preset_service
from app.ui.context import AppContext

IMAGE_LABELS = {"bg_mode": "détourage", "plain_tolerance": "tolérance du fond", "alpha_threshold": "seuil alpha",
                "mask_grow": "bord du masque", "edge_feather": "adoucissement du bord", "fill_holes": "boucher les trous",
                "keep_largest": "plus grand objet seul", "auto_crop": "recadrage automatique", "margin": "marge",
                "rotation": "rotation", "flip_h": "miroir", "auto_contrast": "contraste automatique",
                "brightness": "luminosité", "contrast": "contraste", "saturation": "saturation", "gamma": "gamma",
                "sharpen": "netteté", "denoise": "débruitage", "upscale": "agrandissement", "size": "taille",
                "background": "fond"}
BG_MODES = {"plain": "fond uni", "ai": "IA BiRefNet", "keep": "aucun"}
BLENDER_LABELS = {"conservative_delete_loose": "supprimer la géométrie sans faces",
                  "conservative_merge": "fusionner les sommets proches", "conservative_dissolve": "dissoudre les dégénérés",
                  "conservative_reorient": "réorienter les faces", "symmetrize": "symétrie", "poly_budget": "budget",
                  "budget_method": "méthode de budget", "use_hd_source": "partir du maillage HD",
                  "bake_color": "cuire la couleur", "true_displacement": "displacement réel",
                  "project_source": "projection de l'image", "bake_height": "carte de hauteur",
                  "flat_back": "dos plat", "upright_relief": "redresser le relief", "repair": "réparation légère",
                  "cut_non_manifold": "découper les lambeaux", "preserve_attributes": "préserver couleurs et UV",
                  "decimation_enabled": "décimer", "decimation_target_triangles": "cible de décimation",
                  "remesh_mode": "remaillage", "remesh_resolution": "résolution voxel",
                  "quad_target_faces": "cible QuadriFlow", "fill_holes": "boucher les trous",
                  "smooth_iterations": "lissage", "uv_unwrap": "déplier les UV", "bake_textures": "cuire les textures",
                  "bake_resolution": "résolution des textures", "bake_normal": "normal map",
                  "proj_angle": "angle de projection", "proj_offset_x": "décalage X", "proj_offset_y": "décalage Y",
                  "proj_scale": "échelle de projection", "proj_strength": "intensité de projection",
                  "render_subdiv": "subdivision au rendu", "flat_back_depth": "profondeur du dos plat"}


def fmt(v) -> str:
    if isinstance(v, bool):
        return "oui" if v else "non"
    if isinstance(v, float):
        return f"{v:g}".replace(".", ",")
    return str(v)


class PresetBar(QWidget):
    def __init__(self, ctx: AppContext, image_view, generation_view, blender_view) -> None:
        super().__init__()
        self.ctx = ctx
        self.image_view, self.generation_view, self.blender_view = image_view, generation_view, blender_view
        self.presets: dict = {}
        self.scope = "image"
        self.setObjectName("presetChip")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        # liste des préréglages (sert aussi à « Appliquer la recommandation ») ; jamais affichée
        self.combo = QComboBox(self)
        self.combo.hide()
        self.chip = QToolButton()
        self.chip.setObjectName("presetChipButton")
        self.chip.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.chip.setCursor(Qt.CursorShape.PointingHandCursor)
        self.chip.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self.menu = QMenu(self)
        self.menu.aboutToShow.connect(self._fill_menu)   # remplit seulement : rien n'est appliqué
        self.chip.setMenu(self.menu)
        lay.addWidget(self.chip)
        self.timer = QTimer(self)   # « modifié » après une retouche manuelle : relecture des champs seulement
        self.timer.setInterval(1500)
        self.timer.timeout.connect(self._update_chip)
        ctx.projectChanged.connect(self._sync)
        self.reload()

    # ---- liste ----------------------------------------------------------------------------
    def reload(self, select: str | None = None) -> None:
        self.presets = preset_service.load_presets()
        self.combo.blockSignals(True)
        self.combo.clear()
        self.combo.addItem("— aucun (réglages manuels) —", None)
        for pid, p in self.presets.items():
            self.combo.addItem(("★ " if p["user"] else "") + p.get("label", pid), pid)
        self.combo.blockSignals(False)
        if select:
            self.combo.setCurrentIndex(max(0, self.combo.findData(select)))
        self._sync()

    def _sync(self) -> None:
        ps = self.ctx.project
        if ps:
            idx = self.combo.findData(ps.project.preset_id) if ps.project.preset_id else -1
            self.combo.setCurrentIndex(max(0, idx))
        self._update_chip()

    def set_scope(self, scope: str) -> None:
        """image | generation | blender : étape affichée (la puce reste la même ; l'aperçu montre tout)."""
        self.scope = scope
        self._update_chip()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self.timer.start()

    def hideEvent(self, event) -> None:  # noqa: N802
        super().hideEvent(event)
        self.timer.stop()

    def _fill_menu(self) -> None:
        self.menu.clear()
        current = self.combo.currentData()
        for pid, p in self.presets.items():
            act = self.menu.addAction(("★ " if p["user"] else "") + p.get("label", pid))
            act.setCheckable(True)
            act.setChecked(pid == current)
            act.setToolTip(p.get("description", ""))
            act.setEnabled(self.ctx.project is not None)
            act.triggered.connect(lambda _=False, i=pid: self._choose(i))
        self.menu.addSeparator()
        save = self.menu.addAction("Enregistrer les réglages actuels…")
        save.triggered.connect(self._save)
        p = self.presets.get(current or "", {})
        if p.get("user"):
            delete = self.menu.addAction(f"Supprimer « {p.get('label', current)} »…")
            delete.triggered.connect(self._delete)
        self.menu.setToolTipsVisible(True)

    # ---- changements prévus ------------------------------------------------------------------
    def changes(self, pid: str) -> dict[str, list[tuple[str, str, str]]]:
        """{étape: [(réglage, ancienne valeur, nouvelle valeur)]} que produirait l'application de pid (lecture seule)."""
        p = self.presets.get(pid) or {}
        out: dict[str, list[tuple[str, str, str]]] = {"Image": [], "Génération": [], "Blender": []}
        cur = self.image_view.capture_preset()
        for k, v in (p.get("image") or {}).items():
            if k in cur and cur[k] != v:
                old, new = (BG_MODES.get(cur[k], cur[k]), BG_MODES.get(v, v)) if k == "bg_mode" else (cur[k], v)
                out["Image"].append((IMAGE_LABELS.get(k, k), fmt(old), fmt(new)))
        reg = self.ctx.registry
        known = {b.id: b for b in reg.all()}
        be_id = p.get("backend", "trellis2")
        cur_be, cur_params = self.generation_view.capture_preset()
        if be_id in known:
            be = known[be_id]
            if be_id != cur_be:
                out["Génération"].append(("générateur", known[cur_be].display_name.split(" — ")[0] if cur_be in known
                                          else str(cur_be), be.display_name.split(" — ")[0]))
            new = {**be.default_params(), **(p.get("params") or {})}
            from app.ui.views.generation_view import PRESET_EXCLUDED
            labels = {s.key: s.label for s in be.param_specs if s.enabled and s.key not in PRESET_EXCLUDED}
            for k in labels:
                if k in new and (be_id != cur_be or cur_params.get(k) != new[k]):
                    old = fmt(cur_params[k]) if be_id == cur_be and k in cur_params else "—"
                    if old != fmt(new[k]):
                        out["Génération"].append((labels[k], old, fmt(new[k])))
            if self.generation_view.run_name.text().strip():
                out["Génération"].append(("nom du run", self.generation_view.run_name.text().strip(), "(automatique)"))
        bv = self.blender_view
        prof_id = p.get("blender_profile", "standard")
        cur_prof, cur_mesh = bv.capture_preset()
        if prof_id != cur_prof:
            out["Blender"].append(("profil", bv.profiles.get(cur_prof, {}).get("label", cur_prof),
                                   bv.profiles.get(prof_id, {}).get("label", prof_id)))
        new_mesh = bv.preset_values(prof_id, p.get("mesh") or {})
        for k, v in new_mesh.items():
            if cur_mesh.get(k) != v:
                out["Blender"].append((BLENDER_LABELS.get(k, k), fmt(cur_mesh.get(k)), fmt(v)))
        ground = bool(bv.profiles.get(prof_id, {}).get("create_ground_plane"))
        if ground != bv.ground.isChecked():
            out["Blender"].append(("plan de sol", fmt(bv.ground.isChecked()), fmt(ground)))
        return out

    def _update_chip(self) -> None:
        pid = self.combo.currentData()
        p = self.presets.get(pid or "", {})
        if not p:
            self.chip.setText("Préréglage : aucun ▾")
            self.chip.setToolTip("Choisir un préréglage : ses changements sont affichés avant application.")
            return
        label = p.get("label", pid)
        differs = self.ctx.project is not None and any(self.changes(pid).values())
        self.chip.setText(f"Préréglage : {label}" + (" · ⚠ modifié" if differs else "") + " ▾")
        self.chip.setToolTip(f"{p.get('description', '')}" + (
            "\n\n⚠ Les réglages actuels diffèrent de ce préréglage (retouche manuelle ou changement de run). "
            "Rien n'a été modifié automatiquement." if differs else ""))

    # ---- application ---------------------------------------------------------------------
    def _choose(self, pid: str) -> None:
        """Choix dans le menu : aperçu des changements, application seulement sur « Appliquer »."""
        p = self.presets.get(pid)
        if not p or not self.ctx.project:
            return
        dlg = QDialog(self.window())
        dlg.setWindowTitle(f"Préréglage « {p.get('label', pid)} »")
        dlg.setMinimumWidth(560)
        lay = QVBoxLayout(dlg)
        intro = QLabel(f"<b>{escape(p.get('label', pid))}</b> — {escape(p.get('description', ''))}"
                       + (f"<br><span style='color:#5AD3EC'>Conseils : {escape(p['conseils'])}</span>"
                          if p.get("conseils") else ""))
        intro.setWordWrap(True)
        lay.addWidget(intro)
        changes = self.changes(pid)
        html = []
        for step, rows in changes.items():
            html.append(f"<h4 style='margin:8px 0 2px'>{step} — "
                        + (f"{len(rows)} changement(s)</h4>" if rows else "aucun changement</h4>"))
            if rows:
                html.append("<table cellspacing='4'>" + "".join(
                    f"<tr><td>{escape(k)}</td><td style='color:#9AA1AD'>{escape(o)}</td><td>→</td>"
                    f"<td><b>{escape(n)}</b></td></tr>" for k, o, n in rows) + "</table>")
        body = QLabel("".join(html))
        body.setWordWrap(True)
        body.setTextFormat(Qt.TextFormat.RichText)
        scroll = QScrollArea()
        scroll.setWidget(body)
        scroll.setWidgetResizable(True)
        scroll.setMinimumHeight(260)
        lay.addWidget(scroll, 1)
        note = QLabel("L'image préparée sera recalculée puis enregistrée avec ces réglages. Rien n'est généré ni "
                      "traité ; les images d'origine et les runs ne sont pas modifiés.")
        note.setWordWrap(True)
        note.setProperty("muted", True)
        lay.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        ok = buttons.addButton("Appliquer", QDialogButtonBox.ButtonRole.AcceptRole)
        ok.setProperty("primary", True)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        lay.addWidget(buttons)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        self.combo.setCurrentIndex(max(0, self.combo.findData(pid)))
        self.apply()

    def apply(self) -> None:
        pid = self.combo.currentData()
        p = self.presets.get(pid)
        if not p or not self.ctx.project:
            return
        be = self.ctx.registry.find(p["backend"]) if p.get("backend") else None
        if p.get("backend") and (be is None or not be.available):   # générateur retiré ou non installé
            QMessageBox.warning(self, "Pré-réglage", "Le générateur de ce pré-réglage n'est pas disponible.")
            return
        self.generation_view.apply_preset(p.get("backend", "trellis2"), p.get("params", {}))
        self.blender_view.apply_preset(p.get("blender_profile", "standard"), p.get("mesh", {}))
        self.image_view.apply_preset(p.get("image", {}))   # en dernier : relance la préparation
        self.ctx.project.project.preset_id = pid
        self.ctx.project.save()
        LOG.info("preset_bar", "preset_applied", data={"preset": pid})
        self._update_chip()

    def _save(self) -> None:
        label, ok = QInputDialog.getText(self, "Enregistrer un pré-réglage", "Nom du pré-réglage :")
        if not ok or not label.strip():
            return
        backend, params = self.generation_view.capture_preset()
        profile, mesh = self.blender_view.capture_preset()
        desc, _ = QInputDialog.getText(self, "Enregistrer un pré-réglage", "Description (facultatif) :")
        pid = preset_service.save_user_preset(label.strip(), {
            "description": desc or "Pré-réglage personnel.", "backend": backend, "blender_profile": profile,
            "image": self.image_view.capture_preset(), "params": params, "mesh": mesh})
        LOG.info("preset_bar", "preset_saved", data={"preset": pid})
        self.reload(select=pid)

    def _delete(self) -> None:
        pid = self.combo.currentData()
        p = self.presets.get(pid, {})
        if not p.get("user"):
            return
        if QMessageBox.question(self, "Supprimer", f"Supprimer le pré-réglage « {p.get('label')} » ?") \
                == QMessageBox.StandardButton.Yes:
            preset_service.delete_user_preset(pid)
            self.reload()
