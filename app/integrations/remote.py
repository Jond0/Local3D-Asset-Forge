"""Accès à distance : partager le ComfyUI de l'autre ordinateur avec ses autres appareils, via Tailscale.

Sécurité : ComfyUI n'a pas d'authentification. Il n'écoute donc JAMAIS sur toutes les interfaces : seulement
127.0.0.1 + l'adresse Tailscale du PC (réseau privé chiffré, visible uniquement des appareils de l'utilisateur).
Rien n'est ouvert sur la box ni sur le Wi-Fi de la maison."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

from app.integrations.comfyui.client import ComfyClient, ComfyState, combo_choices

TAILSCALE_RANGE = "100.64.0.0/10"   # public-check: ok   plage d'adresses Tailscale (CGNAT)
FIREWALL_RULE = "Local3D - ComfyUI via Tailscale"
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def guide_path() -> Path:
    """Guide « utiliser l'IA de l'autre ordinateur » : à côté de l'exécutable une fois installé, sinon dans packaging/."""
    import sys
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent / "guide_acces_distant.html"
    return Path(__file__).resolve().parents[2] / "packaging" / "guide_acces_distant.html"


def tailscale_exe() -> str | None:
    found = shutil.which("tailscale")
    if found:
        return found
    for p in (Path("C:/Program Files/Tailscale/tailscale.exe"), Path("C:/Program Files (x86)/Tailscale/tailscale.exe")):
        if p.exists():
            return str(p)
    return None


def _ts(*args: str) -> str | None:
    exe = tailscale_exe()
    if not exe:
        return None
    try:
        r = subprocess.run([exe, *args], capture_output=True, text=True, timeout=8, creationflags=_NO_WINDOW)
        return r.stdout if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def tailscale_info() -> dict[str, Any]:
    """{installed, connected, ip, name} — name = nom à utiliser depuis les autres appareils (MagicDNS)."""
    info: dict[str, Any] = {"installed": tailscale_exe() is not None, "connected": False, "ip": None, "name": None}
    out = _ts("status", "--json")
    if not out:
        return info
    try:
        st = json.loads(out)
    except json.JSONDecodeError:
        return info
    me = st.get("Self") or {}
    ips = [ip for ip in me.get("TailscaleIPs", []) if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", ip)]
    info["connected"] = st.get("BackendState") == "Running" and bool(ips)
    info["ip"] = ips[0] if ips else None
    info["name"] = (me.get("DNSName") or "").rstrip(".").split(".")[0] or me.get("HostName")
    return info


def shared_launch_command(command: str, tailscale_ip: str | None) -> str:
    """Commande de lancement de ComfyUI qui écoute sur 127.0.0.1 + l'IP Tailscale (jamais 0.0.0.0)."""
    listen = "127.0.0.1" + (f",{tailscale_ip}" if tailscale_ip else "")
    if re.search(r"--listen(\s+\S+)?", command):
        return re.sub(r"--listen(\s+(?!--)\S+)?", f"--listen {listen}", command, count=1)
    return f"{command} --listen {listen}"


def firewall_rule_exists() -> bool:
    try:
        r = subprocess.run(["netsh", "advfirewall", "firewall", "show", "rule", f"name={FIREWALL_RULE}"],
                           capture_output=True, text=True, timeout=8, creationflags=_NO_WINDOW)
        return r.returncode == 0 and FIREWALL_RULE in r.stdout
    except (OSError, subprocess.SubprocessError):
        return False


def add_firewall_rule(port: int = 8188) -> None:
    """Autorise le port de ComfyUI depuis les seules adresses Tailscale. Demande l'élévation (UAC)."""
    inner = (f"New-NetFirewallRule -DisplayName '{FIREWALL_RULE}' -Direction Inbound -Protocol TCP "
             f"-LocalPort {port} -RemoteAddress {TAILSCALE_RANGE} -Action Allow -Profile Any")
    subprocess.run(["powershell", "-NoProfile", "-Command",
                    f"Start-Process powershell -Verb RunAs -Wait -WindowStyle Hidden "
                    f"-ArgumentList '-NoProfile','-Command',\"{inner}\""],
                   timeout=120, creationflags=_NO_WINDOW)


def normalize_url(text: str, port: int = 8188) -> str:
    """« mon-pc » → http://mon-pc:8188 ; garde un schéma / port explicites."""
    t = text.strip().rstrip("/")
    if not t:
        return t
    if not re.match(r"^https?://", t):
        t = "http://" + t
    if not re.search(r"://[^/]+:\d+", t):
        t = re.sub(r"^(https?://[^/]+)", rf"\1:{port}", t)
    return t


def test_connection(url: str) -> dict[str, Any]:
    """Teste un ComfyUI (local ou distant) : état, version, GPU, latence, générateurs disponibles."""
    client = ComfyClient(url)
    try:
        t0 = time.perf_counter()
        st = client.status()
        latency = (time.perf_counter() - t0) * 1000
        res: dict[str, Any] = {"ok": st.state in (ComfyState.AVAILABLE, ComfyState.BUSY), "state": st.state,
                               "version": st.version, "gpu": st.gpu_name, "vram_total_gb": st.vram_total_gb,
                               "latency_ms": round(latency), "detail": getattr(st, "detail", "")}
        if res["ok"]:
            models = {
                "TripoSR": "triposr_model_tf5.ckpt" in combo_choices(client.object_info("TripoSRModelLoader"), "model")
                if client.object_info("TripoSRModelLoader") else False,
                "TRELLIS.2 / Pixal3D": any("trellis_2" in c or "pixal3d" in c for c in
                                           combo_choices(client.object_info("UNETLoader"), "unet_name")),
                "Analyse IA (Qwen3-VL)": any("qwen3vl" in c for c in
                                             combo_choices(client.object_info("CLIPLoader"), "clip_name")),
            }
            res["models"] = models
        return res
    finally:
        client.close()
