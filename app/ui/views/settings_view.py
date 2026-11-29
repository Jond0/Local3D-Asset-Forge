"""Paramètres — ComfyUI (adresse, démarrage), Blender (détection), dossiers, délais."""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
                               QLabel, QLineEdit, QMessageBox, QPushButton, QRadioButton, QSpinBox, QVBoxLayout,
                               QWidget)

from app.core.config import comfyui_root_path, config_path, launch_command
from app.core.errors import L3DError
from app.integrations.blender.detect import best, detect_all, probe
from app.ui.context import AppContext
from app.ui.widgets.error_dialog import show_error
from app.workers.tasks import Task, start


class SettingsView(QWidget):
    def __init__(self, ctx: AppContext) -> None:
        super().__init__()
        self.ctx = ctx
        cfg = ctx.cfg
        lay = QVBoxLayout(self)

        where = QGroupBox("Où tourne l'IA (ComfyUI) ?")
        wl = QVBoxLayout(where)
        self.mode_local = QRadioButton("Sur cet ordinateur")
        self.mode_remote = QRadioButton("Sur un autre ordinateur, à la maison ou à distance via Tailscale")
        self.mode_group = QButtonGroup(self)
        self.mode_group.addButton(self.mode_local, 0)
        self.mode_group.addButton(self.mode_remote, 1)
        (self.mode_remote if cfg.comfyui_mode == "remote" else self.mode_local).setChecked(True)
        self.mode_group.idClicked.connect(lambda _: self._mode_changed())
        wl.addWidget(self.mode_local)
        wl.addWidget(self.mode_remote)
        self.remote_box = QWidget()
        rf = QFormLayout(self.remote_box)
        rf.setContentsMargins(0, 0, 0, 0)
        self.remote_url = QLineEdit(cfg.comfyui_remote_url)
        self.remote_url.setPlaceholderText("nom ou adresse Tailscale de l'autre ordinateur, ex. mon-pc:8188")
        test_btn = QPushButton("Tester la connexion")
        test_btn.clicked.connect(self._test_remote)
        rrow = QHBoxLayout()
        rrow.addWidget(self.remote_url, 1)
        rrow.addWidget(test_btn)
        rf.addRow("PC distant :", rrow)
        self.remote_state = QLabel("Installez Tailscale sur les deux ordinateurs (même compte), cochez « Partager » "
                                   "sur l'autre ordinateur, puis saisissez ici le nom qu'il y affiche.")
        self.remote_state.setWordWrap(True)
        self.remote_state.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        rf.addRow("", self.remote_state)
        wl.addWidget(self.remote_box)
        guide = QPushButton("Guide : utiliser l'IA de l'autre ordinateur depuis un autre appareil")
        guide.clicked.connect(self._open_guide)
        wl.addWidget(guide, 0, Qt.AlignmentFlag.AlignLeft)
        lay.addWidget(where)

        comfy = QGroupBox("ComfyUI sur cet ordinateur")
        self.local_box = comfy
        f = QFormLayout(comfy)
        self.url = QLineEdit(cfg.comfyui_local_url)
        self.root = QLineEdit(cfg.comfyui_root)
        self.cmd = QLineEdit(cfg.comfyui_launch_command)
        self.launch = QCheckBox("Autoriser l'application à démarrer ComfyUI")
        self.launch.setChecked(cfg.comfyui_launch_enabled)
        self.free = QCheckBox("Libérer la VRAM après chaque génération (déconseillé : les modèles sont rechargés, ~2,7× plus lent)")
        self.free.setChecked(cfg.free_vram_after_generation)
        start_btn = QPushButton("Démarrer ComfyUI maintenant")
        start_btn.clicked.connect(self._start_comfy)
        f.addRow("Adresse :", self.url)
        f.addRow("Dossier ComfyUI :", self._with_browse(self.root))
        f.addRow("Commande de lancement :", self.cmd)
        f.addRow("", self.launch)
        f.addRow("", self.free)
        f.addRow("", start_btn)
        ai_btn = QPushButton("Installer / compléter l'IA sur cet ordinateur (ComfyUI + modèles)…")
        ai_btn.clicked.connect(self._install_ai)
        f.addRow("", ai_btn)
        self.share = QCheckBox("Partager avec mes autres appareils (portable, tablette) via Tailscale")
        self.share.setChecked(cfg.share_with_devices)
        self.share.setToolTip("ComfyUI écoutera aussi sur l'adresse Tailscale de ce PC (réseau privé chiffré). "
                              "Il reste invisible du Wi-Fi de la maison et d'Internet.")
        self.share.toggled.connect(lambda _: self._refresh_share())
        self.share_state = QLabel("")
        self.share_state.setWordWrap(True)
        self.share_state.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.fw_btn = QPushButton("Autoriser dans le pare-feu Windows (adresses Tailscale seulement)")
        self.fw_btn.clicked.connect(self._add_firewall)
        self.restart_btn = QPushButton("Redémarrer ComfyUI pour appliquer")
        self.restart_btn.clicked.connect(self._restart_comfy)
        f.addRow("", self.share)
        f.addRow("", self.share_state)
        srow = QHBoxLayout()
        srow.addWidget(self.fw_btn)
        srow.addWidget(self.restart_btn)
        srow.addStretch(1)
        f.addRow("", srow)
        lay.addWidget(comfy)

        bl = QGroupBox("Blender")
        g = QFormLayout(bl)
        self.blender = QComboBox()
        self.blender.setMinimumWidth(420)
        detect = QPushButton("Détecter")
        detect.clicked.connect(self.detect_blender)
        browse = QPushButton("Parcourir…")
        browse.clicked.connect(self._browse_blender)
        row = QHBoxLayout()
        row.addWidget(self.blender, 1)
        row.addWidget(detect)
        row.addWidget(browse)
        self.btimeout = QSpinBox()
        self.btimeout.setRange(30, 7200)
        self.btimeout.setSuffix(" s")
        self.btimeout.setValue(cfg.blender_timeout_s)
        g.addRow("Installation :", row)
        g.addRow("Délai max. traitement :", self.btimeout)
        lay.addWidget(bl)

        pr = QGroupBox("Projets")
        h = QFormLayout(pr)
        self.projects = QLineEdit(cfg.projects_root)
        h.addRow("Dossier racine :", self._with_browse(self.projects))
        lay.addWidget(pr)

        save = QPushButton("Enregistrer les paramètres")
        save.clicked.connect(self.save)
        lay.addWidget(save)
        lay.addWidget(QLabel(f"<small>Fichier : {config_path()}</small>"))
        lay.addStretch(1)
        ctx.blenderChanged.connect(lambda _: self._fill_blender())
        self._remember()
        self._mode_changed()

    # ---- champs affichés / configuration -------------------------------------------------------
    def _field_values(self) -> dict:
        """Valeurs des champs, sous les noms de la configuration."""
        return {"comfyui_mode": "remote" if self.mode_remote.isChecked() else "local",
                "comfyui_local_url": self.url.text().strip().rstrip("/"),
                "comfyui_remote_url": self.remote_url.text(),
                "share_with_devices": self.share.isChecked(),
                "comfyui_root": self.root.text().strip(),
                "comfyui_launch_command": self.cmd.text().strip(),
                "comfyui_launch_enabled": self.launch.isChecked(),
                "free_vram_after_generation": self.free.isChecked(),
                "blender_timeout_s": self.btimeout.value(),
                "projects_root": self.projects.text().strip()}

    def _remember(self) -> None:
        self._shown = self._field_values()

    def reload_from_cfg(self) -> None:
        """Champs ← configuration actuelle, modifiée ailleurs (installation de l'IA depuis l'invite de démarrage…)."""
        c = self.ctx.cfg
        (self.mode_remote if c.comfyui_mode == "remote" else self.mode_local).setChecked(True)
        self.url.setText(c.comfyui_local_url)
        self.remote_url.setText(c.comfyui_remote_url)
        self.share.blockSignals(True)
        self.share.setChecked(c.share_with_devices)
        self.share.blockSignals(False)
        self.root.setText(c.comfyui_root)
        self.cmd.setText(c.comfyui_launch_command)
        self.launch.setChecked(c.comfyui_launch_enabled)
        self.free.setChecked(c.free_vram_after_generation)
        self.btimeout.setValue(c.blender_timeout_s)
        self.projects.setText(c.projects_root)
        self._remember()
        self._mode_changed()

    # ---- IA locale / distante ------------------------------------------------------------------
    def _mode_changed(self) -> None:
        remote = self.mode_remote.isChecked()
        self.remote_box.setVisible(remote)
        self.local_box.setVisible(not remote)
        if not remote:
            self._refresh_share()

    def _refresh_share(self) -> None:
        if not self.share.isChecked():
            self.share_state.setText("")
            self.fw_btn.setVisible(False)
            self.restart_btn.setVisible(False)
            return
        from app.integrations.remote import firewall_rule_exists, tailscale_info
        ts = tailscale_info()
        fw = firewall_rule_exists()
        if not ts["installed"]:
            txt = "⚠ Tailscale n'est pas installé sur ce PC (tailscale.com/download, puis connectez-vous)."
        elif not ts["connected"]:
            txt = "⚠ Tailscale est installé mais pas connecté : ouvrez Tailscale et connectez-vous."
        else:
            txt = (f"✓ Tailscale connecté — sur vos autres appareils, saisissez : <b>{ts['ip']}</b> "
                   f"(le nom « {ts['name']} » peut désigner l'adresse Wi-Fi à la maison : préférez l'adresse)")
        txt += "<br>" + ("✓ Pare-feu : autorisé pour les adresses Tailscale." if fw else
                         "⚠ Pare-feu : règle absente (bouton ci-dessous, une confirmation Windows s'affiche).")
        self.share_state.setText(txt)
        self.fw_btn.setVisible(not fw)
        self.restart_btn.setVisible(self.ctx.comfy_process.owned_running)

    def _open_guide(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        from app.integrations.remote import guide_path
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(guide_path())))

    def _add_firewall(self) -> None:
        from app.integrations.remote import add_firewall_rule
        try:
            add_firewall_rule()
        except Exception as exc:  # refus UAC, PowerShell absent…
            QMessageBox.warning(self, "Pare-feu", f"La règle n'a pas pu être ajoutée : {exc}")
        self._refresh_share()

    def _restart_comfy(self) -> None:
        self.save(quiet=True)
        self.ctx.comfy_process.stop()
        QTimer.singleShot(1500, self._start_comfy)

    def _test_remote(self) -> None:
        from app.integrations.remote import normalize_url, test_connection
        url = normalize_url(self.remote_url.text())
        if not url:
            return
        self.remote_url.setText(url)
        self.remote_state.setText(f"Connexion à {url}…")

        def work(task: Task):
            return test_connection(url)

        t = Task(work, "test de connexion")
        t.signals.result.connect(self._tested)
        t.signals.error.connect(lambda e: self.remote_state.setText(f"✗ Échec : {e.message}"))
        start(t)

    def _tested(self, r: dict) -> None:
        if not r["ok"]:
            hint = ""
            from app.integrations.remote import normalize_url
            host = normalize_url(self.remote_url.text()).split("://")[-1].split(":")[0]
            if not host.startswith("100."):
                hint = ("<br>➜ Saisissez plutôt l'adresse <b>100.x.y.z</b> affichée sur l'autre ordinateur "
                        "(un nom peut désigner son adresse Wi-Fi, où ComfyUI n'écoute pas).")
            self.remote_state.setText(f"✗ ComfyUI ne répond pas ({r['state']} — {r.get('detail') or 'pas de réponse'}). "
                                      "Vérifiez que l'autre ordinateur est allumé, que Tailscale est connecté des deux côtés "
                                      f"et que « Partager » est coché.{hint}")
            return
        models = " · ".join(f"{'✓' if ok else '✗'} {name}" for name, ok in r.get("models", {}).items())
        self.remote_state.setText(f"✓ Connecté : ComfyUI v{r['version']} · {r['gpu']} · {r['vram_total_gb']} Go · "
                                  f"latence {r['latency_ms']} ms<br>{models}<br>"
                                  "Cliquez « Enregistrer les paramètres » pour l'utiliser.")

    def _with_browse(self, edit: QLineEdit) -> QWidget:
        w = QWidget()
        r = QHBoxLayout(w)
        r.setContentsMargins(0, 0, 0, 0)
        r.addWidget(edit, 1)
        b = QPushButton("…")
        b.setFixedWidth(32)
        b.clicked.connect(lambda: (d := QFileDialog.getExistingDirectory(self, "Dossier", edit.text())) and edit.setText(d))
        r.addWidget(b)
        return w

    def _fill_blender(self) -> None:
        self.blender.clear()
        for inst in self.ctx.blender_installs:
            self.blender.addItem(inst.label, inst.executable)
        if self.ctx.blender:
            self.blender.setCurrentIndex(max(0, self.blender.findData(self.ctx.blender.executable)))

    def detect_blender(self) -> None:
        configured = self.ctx.cfg.blender_executable

        def work(task: Task):
            installs = detect_all(configured)
            return installs, best(installs, configured)

        t = Task(work, "détection Blender")
        t.signals.result.connect(self._detected)
        t.signals.error.connect(lambda e: show_error(self, e))
        start(t)

    def _detected(self, result) -> None:
        installs, chosen = result
        self.ctx.blender_installs = installs
        self.ctx.blender = chosen
        if chosen:
            self.ctx.cfg.blender_executable = chosen.executable
            self.ctx.save_config()
        self.ctx.blenderChanged.emit(chosen)

    def _browse_blender(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "blender.exe", "C:/Program Files/Blender Foundation", "blender.exe")
        if not path:
            return
        inst = probe(path)
        inst.source = "manuel"
        if not inst.compatible:
            QMessageBox.warning(self, "Blender", f"Installation non compatible : {inst.label}")
        self.ctx.blender_installs = [inst] + [i for i in self.ctx.blender_installs if i.executable != path]
        if inst.compatible:
            self.ctx.blender = inst
            self.ctx.cfg.blender_executable = path
            self.ctx.save_config()
        self.ctx.blenderChanged.emit(self.ctx.blender)

    def save(self, quiet: bool = False) -> None:
        from app.integrations.remote import normalize_url
        c = self.ctx.cfg
        # Seuls les champs modifiés depuis leur affichage sont écrits : les autres gardent la valeur actuelle de la
        # configuration, qui a pu changer ailleurs (ex. IA installée depuis l'invite de démarrage : un champ
        # « Dossier ComfyUI » resté vide ne doit pas effacer l'installation).
        for key, value in self._field_values().items():
            if value != self._shown.get(key):
                setattr(c, key, normalize_url(value) if key == "comfyui_remote_url" else value)
        c.comfyui_url = c.comfyui_remote_url if c.comfyui_mode == "remote" and c.comfyui_remote_url \
            else c.comfyui_local_url
        exe = self.blender.currentData()
        if exe:
            sel = next((i for i in self.ctx.blender_installs if i.executable == exe), None)
            if sel and sel.compatible:
                c.blender_executable = exe
                self.ctx.blender = sel
                self.ctx.blenderChanged.emit(sel)
        self.ctx.save_config()
        self.reload_from_cfg()   # champs = configuration enregistrée
        if not quiet:
            QMessageBox.information(self, "Paramètres", "Paramètres enregistrés.")

    def _install_ai(self) -> None:
        from app.ui.ai_install_dialog import AiInstallDialog
        self.save(quiet=True)
        if AiInstallDialog(self.ctx.cfg, self).exec():
            self.reload_from_cfg()   # IA locale, dossier, adresse, démarrage autorisé (apply_to_config)
            self._start_comfy()

    def _start_comfy(self) -> None:
        self.save(quiet=True)
        if not self.ctx.cfg.comfyui_launch_enabled:
            QMessageBox.information(self, "ComfyUI", "Cochez d'abord « Autoriser l'application à démarrer ComfyUI ».")
            return
        st = self.ctx.comfy_status
        if st and st.state in ("AVAILABLE", "BUSY"):
            QMessageBox.information(self, "ComfyUI", "ComfyUI répond déjà : rien à démarrer.")
            return
        root = comfyui_root_path(self.ctx.cfg)
        if root is None:
            QMessageBox.information(self, "ComfyUI", "L'IA n'est pas installée : utilisez « Installer l'IA » ou indiquez le dossier ComfyUI.")
            return
        try:
            from pathlib import Path
            log_dir = (self.ctx.project.root / "logs") if self.ctx.project else Path(config_path()).parent
            self.ctx.comfy_process.start(root, launch_command(self.ctx.cfg), log_dir)
            QMessageBox.information(self, "ComfyUI", "ComfyUI démarre (30 à 60 s). L'état passera à « Disponible ».")
        except L3DError as exc:
            show_error(self, exc)
