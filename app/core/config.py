"""Configuration machine (non portable) : %APPDATA%\\Local3DAssetForge\\config.toml."""
from __future__ import annotations

import tomllib
from pathlib import Path

import tomli_w
from platformdirs import user_config_dir
from pydantic import BaseModel, Field

from app.core.paths import atomic_write_text, config_dir, data_root
from app.core.version import APP_ID


CONFIG_VERSION = 2


class MachineConfig(BaseModel):
    config_version: int = CONFIG_VERSION
    comfyui_url: str = "http://127.0.0.1:8188"        # adresse effective (locale ou distante)
    comfyui_mode: str = "local"                        # local | remote (IA sur un autre PC, ex. via Tailscale)
    comfyui_local_url: str = "http://127.0.0.1:8188"
    comfyui_remote_url: str = ""                       # ex. http://mon-pc:8188
    share_with_devices: bool = False                   # Autre ordinateur : ComfyUI joignable par Tailscale (jamais 0.0.0.0)
    comfyui_root: str = ""                             # vide = IA non installée
    comfyui_launch_enabled: bool = False
    comfyui_launch_command: str = (
        "python_embeded\\python.exe -s ComfyUI\\main.py --windows-standalone-build "
        "--listen 127.0.0.1 --port 8188 --disable-auto-launch"
    )
    blender_executable: str = ""
    projects_root: str = ""           # vide = premier dossier utilisable de projects_root_candidates()
    job_timeout_s: int = 900          # obsolète depuis 0.11 : la génération n'a plus de limite de durée
    blender_timeout_s: int = 900
    free_vram_after_generation: bool = False   # garder les modèles chargés : ×2,7 plus rapide (mesuré)
    open_blender_after_processing: bool = False
    recent_projects: list[str] = Field(default_factory=list)


def comfyui_root_path(cfg: MachineConfig) -> Path | None:
    """Dossier ComfyUI local, ou None si non renseigné (Path("") vaudrait « . »)."""
    root = cfg.comfyui_root.strip()
    return Path(root) if root else None


def config_path() -> Path:
    root = data_root()
    if root is not None:
        return root / "config" / "config.toml"
    return Path(user_config_dir(APP_ID, appauthor=False, roaming=True)) / "config.toml"


def load_config(path: Path | None = None) -> MachineConfig:
    path = path or config_path()
    defaults_file = config_dir() / "defaults.toml"
    data: dict = {}
    if defaults_file.exists():
        data.update(tomllib.loads(defaults_file.read_text(encoding="utf-8")).get("machine", {}))
    if path.exists():
        try:
            data.update(tomllib.loads(path.read_text(encoding="utf-8")))
        except (tomllib.TOMLDecodeError, OSError):
            pass  # config corrompue : on repart des valeurs par défaut
    if data.get("config_version", 1) < 2:
        # v2 : les modèles restent chargés entre générations (4 min 30 → 1 min 39 mesuré sur TRELLIS.2)
        data["free_vram_after_generation"] = False
        data["config_version"] = CONFIG_VERSION
    if "comfyui_local_url" not in data and data.get("comfyui_url"):
        data["comfyui_local_url"] = data["comfyui_url"]   # configs antérieures à l'accès distant
    cfg = MachineConfig.model_validate(data)
    if not cfg.projects_root.strip() or not writable_dir(Path(cfg.projects_root)):
        # autre machine (portable sans disque D:, Documents dans OneDrive ou protégé…) : premier dossier utilisable
        cfg.projects_root = str(next((c for c in projects_root_candidates() if writable_dir(c)),
                                     projects_root_candidates()[-1]))
    return cfg


def projects_root_candidates() -> list[Path]:
    from platformdirs import user_documents_dir
    root = data_root()
    first = [root / "Projets"] if root is not None else []
    return first + [Path(user_documents_dir()) / "Local3DProjects", Path.home() / "Local3DProjects",
            Path(user_config_dir(APP_ID, appauthor=False, roaming=False)) / "Projets"]


def writable_dir(path: Path) -> bool:
    """Le dossier existe (ou peut être créé) et on peut y écrire."""
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".l3d_write_test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        return True
    except OSError:
        return False


def launch_command(cfg: MachineConfig) -> str:
    """Commande de lancement effective de ComfyUI (partage Tailscale éventuel : 127.0.0.1 + IP Tailscale)."""
    if not cfg.share_with_devices:
        return cfg.comfyui_launch_command
    from app.integrations.remote import shared_launch_command, tailscale_info
    return shared_launch_command(cfg.comfyui_launch_command, tailscale_info().get("ip"))


def save_config(cfg: MachineConfig, path: Path | None = None) -> None:
    path = path or config_path()
    atomic_write_text(path, tomli_w.dumps(cfg.model_dump()))


def use_remote(url: str, path: Path | None = None) -> MachineConfig:
    """IA sur un autre PC (installateur) : enregistre l'adresse et passe en mode distant."""
    from app.integrations.remote import normalize_url
    cfg = load_config(path)
    cfg.comfyui_remote_url = normalize_url(url)
    cfg.comfyui_mode = "remote"
    cfg.comfyui_url = cfg.comfyui_remote_url
    save_config(cfg, path)
    return cfg


def push_recent(cfg: MachineConfig, project_dir: Path, limit: int = 10) -> None:
    p = str(Path(project_dir).resolve())
    cfg.recent_projects = [p] + [r for r in cfg.recent_projects if r != p][: limit - 1]
