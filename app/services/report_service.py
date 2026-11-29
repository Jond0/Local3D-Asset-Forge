"""« Signaler un problème » : zip local anonymisé à joindre soi-même à une Issue. Rien n'est envoyé."""
from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import datetime
from pathlib import Path

from app.core.version import APP_VERSION, build_label

ISSUES_URL = "https://github.com/Jond0/Local3D-Asset-Forge/issues/new/choose"
SUPPORT_URL = "https://buymeacoffee.com/jond0"
LOG_MAX_BYTES = 2 * 2**20
IMAGE_DIRS = ("source/original", "source/prepared", "source/references")
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
# Adresses privées : Tailscale (100.x), réseaux locaux (10.x, 192.168.x, 172.16-31.x). 127.0.0.1 reste lisible.
_IP = re.compile(r"\b(?:100|10)\.\d{1,3}\.\d{1,3}\.\d{1,3}\b|\b192\.168\.\d{1,3}\.\d{1,3}\b"
                 r"|\b172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}\b")
_MAGICDNS = re.compile(r"\b[\w-]+(?:\.[\w-]+)*\.ts\.net\b", re.IGNORECASE)
# hôte d'une adresse sans point (nom d'ordinateur : http://mon-pc:8188), sauf localhost
_URL_HOST = re.compile(r"(?<=://)(?!localhost\b)[A-Za-z0-9-]+(?=[:/]|$)", re.IGNORECASE | re.MULTILINE)
# chemin absolu : lecteur (E:\…, E:/…), dossier personnel déjà remplacé (%USERPROFILE%\…) ou partage réseau (\\serveur\…),
# séparateurs simples ou doublés (journaux JSON). Le dernier élément (fichier ou dossier final) est gardé.
# Dossiers intermédiaires : espaces permis ; nom final : sans espace (la suite du texte n'est pas avalée). En cas de
# doute, on masque trop plutôt que pas assez.
_DIR = r'[^\\/:*?"<>|%\r\n]'
_LAST = r'[^\\/:*?"<>|\s]'
_PATH = re.compile(r"(?:(?<![A-Za-z0-9])[A-Za-z]:(?=[\\/])|%USERPROFILE%(?=[\\/])|(?<![\\/\w])(?=(?:\\\\){1,2}\w))"
                   rf"(?:[\\/]+{_DIR}+(?=[\\/]))*[\\/]+{_LAST}+")
HOST_MASK = "<hôte>"
PATH_MASK = "<chemin>"


def _mask_path(m: re.Match) -> str:
    s = m.group(0)
    prefix = "%USERPROFILE%" if s.startswith("%USERPROFILE%") else ""
    body = s[len(prefix):]
    sep = re.findall(r"[\\/]+", body)[-1]   # séparateur avant le nom final : simple, ou doublé (JSON)
    parts = [p for p in re.split(r"[\\/]+", body) if p]
    if not prefix and parts and re.fullmatch(r"[A-Za-z]:", parts[0]):
        parts = parts[1:]
    last = parts[-1] if parts else ""
    if prefix and len(parts) <= 1:
        return prefix + sep + last
    return (prefix + sep if prefix else "") + PATH_MASK + sep + last


def _word(name: str) -> re.Pattern[str]:
    return re.compile(rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])", re.IGNORECASE)


def sanitize(text: str, hosts: tuple[str, ...] = ()) -> str:
    """Dossier personnel -> %USERPROFILE% ; tout chemin absolu -> <chemin>\\<nom final> ; nom d'utilisateur ->
    <utilisateur> ; adresses privées -> <ip> ; nom de cet ordinateur, noms MagicDNS (*.ts.net), hôte sans point d'une
    adresse et noms passés dans `hosts` (ex. l'autre ordinateur) -> <hôte>."""
    home = Path.home()
    for variant in {str(home), str(home).replace("\\", "/"), str(home).replace("\\", "\\\\")}:
        text = re.sub(re.escape(variant), lambda _m: "%USERPROFILE%", text, flags=re.IGNORECASE)
    text = _PATH.sub(_mask_path, text)
    user = home.name
    if len(user) >= 3:  # en dessous, seul le chemin du dossier personnel est remplacé (évite de défigurer les mots)
        text = _word(user).sub(lambda _m: "<utilisateur>", text)
    text = _IP.sub("<ip>", text)
    text = _MAGICDNS.sub(HOST_MASK, text)
    text = _URL_HOST.sub(HOST_MASK, text)
    for name in {*_local_host_names(), *hosts}:
        if len(name) >= 3:
            text = _word(name).sub(lambda _m: HOST_MASK, text)
    return text


def _local_host_names() -> set[str]:
    import socket
    try:
        name = socket.gethostname()
    except OSError:
        return set()
    return {name, name.split(".")[0]} if name else set()


def _clean(obj, hosts: tuple[str, ...] = ()):
    if isinstance(obj, str):
        return sanitize(obj, hosts)
    if isinstance(obj, dict):
        return {(_clean(k, hosts) if isinstance(k, str) else k): _clean(v, hosts) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [_clean(v, hosts) for v in obj]
    return obj


def _remote_hosts(cfg) -> tuple[str, ...]:
    """Nom de l'autre ordinateur tiré de la configuration (adresse distante), s'il n'est ni une IP ni localhost."""
    out = []
    for url in (cfg.comfyui_remote_url, cfg.comfyui_url):
        host = re.sub(r"^[a-z]+://", "", (url or "").strip(), flags=re.IGNORECASE).split("/")[0].split(":")[0]
        if host and host.lower() != "localhost" and not re.fullmatch(r"[\d.]+", host):
            out += [host, host.split(".")[0]]
    return tuple(dict.fromkeys(out))


def _tail(path: Path) -> bytes:
    size = path.stat().st_size
    with path.open("rb") as f:
        if size > LOG_MAX_BYTES:
            f.seek(size - LOG_MAX_BYTES)
        return f.read()


def _add_logs(z: zipfile.ZipFile, folder: Path | None, prefix: str, hosts: tuple[str, ...] = ()) -> None:
    if not folder or not folder.is_dir():
        return
    for f in sorted(folder.iterdir()):
        if f.is_file():
            try:
                data = _tail(f).decode("utf-8", "replace")
            except OSError:
                continue
            z.writestr(f"{prefix}/{f.name}", sanitize(data, hosts))


def _info(cfg=None) -> dict:
    from app.core.config import comfyui_root_path, load_config
    from app.services.ai_install import check_hardware, installed_components
    cfg = cfg or load_config()
    root = comfyui_root_path(cfg)
    info: dict = {"version": APP_VERSION, "build": build_label()}
    try:
        info["materiel"] = check_hardware(root or Path.home()).__dict__
    except Exception as exc:  # le rapport doit toujours se faire
        info["materiel"] = {"erreur": str(exc)}
    try:
        info["composants"] = sorted(installed_components(root)) if root else None
    except Exception as exc:
        info["composants"] = {"erreur": str(exc)}
    conf = cfg.model_dump()
    conf["recent_projects"] = [Path(p).name for p in cfg.recent_projects]   # nom du dossier seul
    info["config"] = conf
    return _clean(info, _remote_hosts(cfg))


def build_report(dest_dir: Path, project_dir: Path | None = None, include_images: bool = False,
                 global_logs: Path | None = None) -> Path:
    """Crée local3d_rapport_<AAAAMMJJ_HHMMSS>.zip dans dest_dir et renvoie son chemin."""
    from app.core.config import config_path, load_config
    cfg = load_config()
    hosts = _remote_hosts(cfg)
    dest_dir = Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    out = dest_dir / f"local3d_rapport_{datetime.now():%Y%m%d_%H%M%S}.zip"
    glogs = global_logs if global_logs is not None else config_path().parent / "logs"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("rapport.json", json.dumps(_info(cfg), ensure_ascii=False, indent=2))
        _add_logs(z, glogs, "logs_global", hosts)
        if project_dir:
            _add_logs(z, Path(project_dir) / "logs", "logs_projet", hosts)
            if include_images:
                for d in IMAGE_DIRS:
                    folder = Path(project_dir) / d
                    if folder.is_dir():
                        for f in sorted(folder.iterdir()):
                            if f.is_file() and f.suffix.lower() in IMAGE_EXT:
                                z.write(f, f"images/{d.split('/')[-1]}/{f.name}")
    return out
