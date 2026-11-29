"""Installation de l'IA locale (ComfyUI portable + modèles) sur un poste quelconque, et contrôle du matériel.

Tout est téléchargé depuis les sources officielles (GitHub, Hugging Face), avec reprise après coupure et
vérification SHA-256. Un fichier déjà présent avec la bonne taille n'est pas retéléchargé : l'installation
peut être relancée pour compléter (nouveau composant) ou réparer (fichier manquant).
"""
from __future__ import annotations

import hashlib
import os
import shutil
import string
import subprocess
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from app.core.config import MachineConfig, comfyui_root_path, save_config
from app.core.errors import ErrorCategory, L3DError
from app.core.paths import data_root, resource_root

GB = 1e9
HF = "https://huggingface.co"

# Configuration minimum (ComfyUI 0.38 portable : PyTorch 2.14 + CUDA 13.0 → pilote NVIDIA 580 ou plus récent)
MIN_VRAM_GB = 8
REC_VRAM_GB = 12
MIN_RAM_GB = 16
MIN_DRIVER = 580
MINIMUM_TEXT = (
    "Configuration minimum pour l'IA sur cet ordinateur :\n"
    f"• carte graphique NVIDIA RTX (série 20 ou plus récente) avec {MIN_VRAM_GB} Go de mémoire vidéo "
    f"({REC_VRAM_GB} Go recommandés) ;\n"
    f"• pilote NVIDIA {MIN_DRIVER} ou plus récent ;\n"
    f"• {MIN_RAM_GB} Go de mémoire vive (32 Go recommandés) ;\n"
    "• environ 40 Go libres sur le disque (selon les composants) et une connexion Internet.\n"
    "Sans carte NVIDIA, utilisez plutôt l'IA d'un autre ordinateur (Paramètres › « Où tourne l'IA ? »)."
)


@dataclass(frozen=True)
class Download:
    url: str
    dest: str          # relatif à la racine ComfyUI (ComfyUI_windows_portable)
    size: int
    sha256: str


@dataclass(frozen=True)
class Component:
    id: str
    label: str
    detail: str
    files: tuple[Download, ...] = ()
    required: bool = False
    requires: tuple[str, ...] = ()
    license: str = ""   # identifiants courts ; détail dans THIRD_PARTY_LICENSES.md

    @property
    def size(self) -> int:
        return sum(f.size for f in self.files)


def _hf(repo: str, path: str, dest_dir: str, size: int, sha: str) -> Download:
    return Download(f"{HF}/{repo}/resolve/main/{path}", f"ComfyUI/models/{dest_dir}/{path.rsplit('/', 1)[-1]}",
                    size, sha)


COMFYUI_VERSION = "v0.38.0"
COMFYUI_ARCHIVE = Download(
    f"https://github.com/Comfy-Org/ComfyUI/releases/download/{COMFYUI_VERSION}/ComfyUI_windows_portable_nvidia.7z",
    "", 1994326521, "8f137eac345707fd7e42bcf8e29377415243011ca15522a86aed6c77331fbd56")
SEVEN_ZIP = Download("https://github.com/ip7z/7zip/releases/download/26.00/7zr.exe", "", 601088,
                     "4bec0bc59836a890a11568b58bd12a3e7b23a683557340562da211b6088058ba")
TRIPOSR_NODE = Download(
    "https://github.com/flowtyone/ComfyUI-Flowty-TripoSR/archive/a0c94ac60a7cc062604f61aeeea6d0d493521de3.zip",
    "ComfyUI/custom_nodes/ComfyUI-Flowty-TripoSR", 0, "")
TRIPOSR_CKPT = Download(f"{HF}/stabilityai/TripoSR/resolve/main/model.ckpt",
                        "ComfyUI/models/checkpoints/triposr_model_tf5.ckpt", 1677246742,
                        "429e2c6b22a0923967459de24d67f05962b235f79cde6b032aa7ed2ffcd970ee")
# dépendances du nœud TripoSR (versions vérifiées ; pas son requirements.txt de 2024 qui rétrograde ComfyUI)
TRIPOSR_PIP = ("omegaconf==2.3.1", "trimesh==5.1.0", "scikit-image==0.26.0", "ImageIO==2.38.0")

# « Guider TRELLIS.2 par la CAO » : nœud Local3D livré avec l'application (aucune bibliothèque ajoutée) + encodeur de
# structure de TRELLIS (MIT, 119 Mo) à une révision figée ; docs/research/essai-structure-trellis2.md.
STRUCTURE_NODE_DIR = "ComfyUI/custom_nodes/local3d_structure"
STRUCTURE_ENCODER = Download(
    f"{HF}/microsoft/TRELLIS-image-large/resolve/25e0d31ffbebe4b5a97464dd851910efc3002d96/"
    "ckpts/ss_enc_conv3d_16l8_fp16.safetensors",
    "ComfyUI/models/local3d/ss_enc_conv3d_16l8_fp16.safetensors", 119068016,
    "107874eeaa0feb82f51b19db5da7db534fb7e7f19e5a122b9ff1bc2e258bfc6d")

COMPONENTS: tuple[Component, ...] = (
    Component("base", "ComfyUI + TRELLIS.2, relief, détourage IA, agrandissement",
              "Indispensable : générateur TRELLIS.2, « Relief depuis l'image » (MoGe), détourage BiRefNet, Real-ESRGAN.",
              (
                  _hf("Comfy-Org/TRELLIS.2", "diffusion_models/trellis_2_int8_convrot.safetensors", "diffusion_models",
                      5253048192, "d01952ad137213f6a868f86b6b877026276f84af5eec23069217475a0bad3a31"),
                  _hf("Comfy-Org/TRELLIS.2", "vae/trellis_2_shape_vae_bf16.safetensors", "vae",
                      1095844024, "de0cb4949a76c59ee5c091a995a69bcc8c51d5aeda939f0c641a50d2a72341f4"),
                  _hf("Comfy-Org/TRELLIS.2", "vae/trellis_2_texture_vae_bf16.safetensors", "vae",
                      948461364, "714e5ebf094a610e12a8e3b5175c18a62f37f6ea4218acb6073644456b73ab0e"),
                  _hf("Comfy-Org/Pixal3D", "clip_vision/dino_v3_L_naf_fp32.safetensors", "clip_vision",
                      1215214176, "4ad2ec4e0879a5b5b04cd97325cc37da954a7b6edca5170b86510f17f2b2290f"),
                  _hf("Comfy-Org/BiRefNet", "background_removal/birefnet.safetensors", "background_removal",
                      444473596, "9ab37426bf4de0567af6b5d21b16151357149139362e6e8992021b8ce356a154"),
                  _hf("Comfy-Org/MoGe", "geometry_estimation/moge_3_vitl_fp16.safetensors", "geometry_estimation",
                      740652334, "52ad9a13037a28fd65003cae7df056c8f903f5aed2c3a5c802be0f5c74a6a7b8"),
                  Download("https://github.com/xinntao/Real-ESRGAN/releases/download/v0.1.0/RealESRGAN_x4plus.pth",
                           "ComfyUI/models/upscale_models/RealESRGAN_x4plus.pth", 67040989, "4fa0d38905f75ac06eb49a7951b426670021be3018265fd191d2125df9d682f1"),
                  STRUCTURE_ENCODER,
              ), required=True,
              license="MIT ; DINOv3 License (dino_v3_L_naf) ; BSD-3-Clause (Real-ESRGAN)"),
    Component("multiview", "Pixal3D multi-vues",
              "Génère à partir de plusieurs photos (face, dos, profils) : forme plus fidèle.",
              (_hf("Comfy-Org/Pixal3D", "diffusion_models/pixal3d_multiview_int8_convrot.safetensors",
                   "diffusion_models", 5584555824,
                   "6b1eb3328930d921d3b57508d9c46cceec1c174dcedeebc14f176ab67d49f477"),), license="MIT"),
    Component("analysis", "Analyse IA de l'image (Qwen3-VL)",
              "Reconnaît l'objet et recommande les réglages.",
              (_hf("Comfy-Org/Qwen3-VL", "text_encoders/qwen3vl_4b_fp8_scaled.safetensors", "text_encoders",
                   5242467968, "54bd5144df0bbc25dd6ccadfcb826b521445a1b06ae5a42570bdd2974ca87094"),), required=True,
              license="Apache-2.0"),
    Component("triposr", "TripoSR (aperçu rapide, ancien)",
              "Générateur rapide (~10 s) mais moins précis. Nœud + modèle converti.",
              (TRIPOSR_CKPT,), license="MIT ; GPL-3.0 (nœud Flowty)"),
)
COMPONENTS_BY_ID = {c.id: c for c in COMPONENTS}


def needs_ai_install_prompt(cfg: MachineConfig) -> bool:
    """Proposer l'installation au démarrage : IA sur cet ordinateur (mode local) mais pas encore installée."""
    return cfg.comfyui_mode == "local" and comfyui_root_path(cfg) is None
COMFYUI_DISK = 4.4 * GB + COMFYUI_ARCHIVE.size   # ComfyUI extrait + archive le temps de l'extraction


# ---- matériel ------------------------------------------------------------------------------------------------------
@dataclass
class HardwareReport:
    gpu: str = ""
    vram_gb: float = 0.0
    driver: str = ""
    ram_gb: float = 0.0
    disk_free_gb: float = 0.0
    blocking: list[str] = field(default_factory=list)   # l'IA locale ne fonctionnera pas
    warnings: list[str] = field(default_factory=list)   # fonctionnera mal / lentement

    @property
    def ok(self) -> bool:
        return not self.blocking


def _driver_major(driver: str) -> int:
    try:
        return int(driver.split(".")[0])
    except ValueError:
        return 0


def check_hardware(target: Path, needed_bytes: float = 0) -> HardwareReport:
    """Carte NVIDIA, VRAM, pilote, RAM et place disque pour une installation dans `target`."""
    r = HardwareReport()
    try:
        import pynvml
        pynvml.nvmlInit()
        h = pynvml.nvmlDeviceGetHandleByIndex(0)
        name = pynvml.nvmlDeviceGetName(h)
        r.gpu = name.decode() if isinstance(name, bytes) else name
        r.vram_gb = round(pynvml.nvmlDeviceGetMemoryInfo(h).total / 2**30, 1)
        drv = pynvml.nvmlSystemGetDriverVersion()
        r.driver = drv.decode() if isinstance(drv, bytes) else drv
    except Exception:
        pass
    try:
        import psutil
        r.ram_gb = round(psutil.virtual_memory().total / 2**30, 1)
    except Exception:
        pass
    r.disk_free_gb = round(free_bytes(target) / GB, 1)
    evaluate(r, needed_bytes)
    return r


def evaluate(r: HardwareReport, needed_bytes: float = 0) -> HardwareReport:
    r.blocking.clear()
    r.warnings.clear()
    if not r.gpu:
        r.blocking.append("Aucune carte graphique NVIDIA détectée : les générateurs 3D ne peuvent pas fonctionner.")
    else:
        if r.vram_gb < MIN_VRAM_GB - 0.5:
            r.blocking.append(f"{r.gpu} : {r.vram_gb:g} Go de mémoire vidéo, {MIN_VRAM_GB} Go minimum.")
        elif r.vram_gb < REC_VRAM_GB - 0.5:
            r.warnings.append(f"{r.vram_gb:g} Go de mémoire vidéo : ça fonctionne, mais restez en résolution "
                              f"1024 ({REC_VRAM_GB} Go recommandés pour 1536 et le multi-vues).")
        if r.driver and _driver_major(r.driver) < MIN_DRIVER:
            r.blocking.append(f"Pilote NVIDIA {r.driver} trop ancien : installez la version {MIN_DRIVER} ou plus "
                              "récente (nvidia.com/drivers ou NVIDIA App).")
    if r.ram_gb and r.ram_gb < MIN_RAM_GB - 1:
        r.warnings.append(f"{r.ram_gb:g} Go de mémoire vive ({MIN_RAM_GB} Go minimum) : chargements lents, "
                          "risque d'échec avec les gros modèles.")
    if needed_bytes and r.disk_free_gb * GB < needed_bytes:
        r.blocking.append(f"Place insuffisante : {r.disk_free_gb:g} Go libres, {needed_bytes / GB:.0f} Go nécessaires.")
    return r


def free_bytes(path: Path) -> int:
    p = Path(path)
    while not p.exists() and p.parent != p:
        p = p.parent
    try:
        return shutil.disk_usage(p).free
    except OSError:
        return 0


def default_parent_dir() -> Path:
    """Dossier d'installation proposé : le disque local avec le plus de place, sous \\AI."""
    if data_root() is not None:
        return data_root()
    best, best_free = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Local3D", 0
    for letter in string.ascii_uppercase[2:]:
        root = Path(f"{letter}:/")
        try:
            free = shutil.disk_usage(root).free
        except OSError:
            continue
        if free > best_free:
            best, best_free = root / "AI", free
    return best


def needed_bytes(selected: list[str], comfy_root: Path) -> float:
    total = 0.0 if (comfy_root / "python_embeded" / "python.exe").exists() else COMFYUI_DISK
    for cid in selected:
        for f in COMPONENTS_BY_ID[cid].files:
            if not _present(comfy_root / f.dest, f):
                total += f.size
    return total


def resolve(selected: list[str]) -> list[str]:
    """Ajoute les composants obligatoires et les dépendances, dans l'ordre du catalogue."""
    want = set(selected) | {c.id for c in COMPONENTS if c.required}
    for cid in list(want):
        want |= set(COMPONENTS_BY_ID[cid].requires)
    return [c.id for c in COMPONENTS if c.id in want]


def installed_components(comfy_root: Path) -> set[str]:
    out = set()
    for c in COMPONENTS:
        if all(_present(comfy_root / f.dest, f) for f in c.files):
            node = {"triposr": TRIPOSR_NODE.dest, "base": STRUCTURE_NODE_DIR}.get(c.id)
            if node is None or (comfy_root / node).exists():
                out.add(c.id)
    return out


def _present(path: Path, d: Download) -> bool:
    # le checkpoint TripoSR converti n'a pas la taille de l'original : sa simple présence suffit
    return path.exists() and (d is TRIPOSR_CKPT or path.stat().st_size == d.size)


# ---- installation --------------------------------------------------------------------------------------------------
Progress = Callable[[float, str], None]   # (0..1, message)


class Cancelled(Exception):
    pass


class AiInstaller:
    def __init__(self, parent_dir: Path, selected: list[str], progress: Progress,
                 cancelled: Callable[[], bool] = lambda: False) -> None:
        self.parent = Path(parent_dir)
        self.root = self.parent / "ComfyUI_windows_portable"
        self.downloads = self.parent / "_telechargements"
        self.selected = resolve(selected)
        self.progress = progress
        self.cancelled = cancelled
        self._done = 0.0
        self._total = 1.0

    # -- étapes
    def run(self) -> Path:
        steps = []
        if not (self.root / "python_embeded" / "python.exe").exists():
            steps.append((COMFYUI_ARCHIVE.size + SEVEN_ZIP.size + 0.15 * COMFYUI_ARCHIVE.size, self._install_comfyui))
        for cid in self.selected:
            for f in COMPONENTS_BY_ID[cid].files:
                if f is TRIPOSR_CKPT:
                    continue
                if not _present(self.root / f.dest, f):
                    steps.append((f.size, lambda f=f: self._fetch(f, self.root / f.dest)))
        if "triposr" in self.selected:
            steps.append((TRIPOSR_CKPT.size + 50e6, self._install_triposr))
        if "base" in self.selected:
            steps.append((1e6, self._install_structure))
        self._total = sum(w for w, _ in steps) or 1.0
        self.progress(0.0, "Préparation…")
        for weight, fn in steps:
            fn()
            self._done += weight
            self.progress(self._done / self._total, "")
        self.progress(1.0, "IA installée.")
        return self.root

    def _check(self) -> None:
        if self.cancelled():
            raise Cancelled()

    def _install_comfyui(self) -> None:
        archive = self.downloads / "ComfyUI_windows_portable_nvidia.7z"
        seven = self.downloads / "7zr.exe"
        self._fetch(SEVEN_ZIP, seven, label="7-Zip")
        base = self._done
        self._done += SEVEN_ZIP.size
        self._fetch(COMFYUI_ARCHIVE, archive, label=f"ComfyUI {COMFYUI_VERSION}")
        self._done = base + SEVEN_ZIP.size + COMFYUI_ARCHIVE.size
        self.progress(self._done / self._total, "Extraction de ComfyUI (quelques minutes)…")
        self.parent.mkdir(parents=True, exist_ok=True)
        self._run([str(seven), "x", str(archive), f"-o{self.parent}", "-y", "-bso0", "-bsp0"], "Extraction de ComfyUI")
        if not (self.root / "python_embeded" / "python.exe").exists():
            raise L3DError(ErrorCategory.CONFIGURATION_ERROR, "ComfyUI n'a pas été extrait correctement.",
                           suggestion=f"Vérifiez la place disque puis relancez l'installation ({self.parent}).")
        archive.unlink(missing_ok=True)   # 2 Go récupérés ; 7zr.exe est gardé (minuscule)
        self._done = base

    def _install_triposr(self) -> None:
        node = self.root / TRIPOSR_NODE.dest
        if not node.exists():
            self.progress(self._done / self._total, "Nœud TripoSR…")
            zpath = self.downloads / "ComfyUI-Flowty-TripoSR.zip"
            self._fetch(TRIPOSR_NODE, zpath, label="nœud TripoSR")
            with zipfile.ZipFile(zpath) as z:
                top = z.namelist()[0].split("/")[0]
                tmp = node.parent / f".{node.name}.tmp"
                shutil.rmtree(tmp, ignore_errors=True)
                z.extractall(tmp)
            (tmp / top).rename(node)
            shutil.rmtree(tmp, ignore_errors=True)
        py = str(self.root / "python_embeded" / "python.exe")
        self.progress(self._done / self._total, "Dépendances de TripoSR (pip)…")
        self._run([py, "-s", "-m", "pip", "install", "--no-warn-script-location", *TRIPOSR_PIP],
                  "Installation des dépendances TripoSR")
        dest = self.root / TRIPOSR_CKPT.dest
        if not dest.exists():
            original = self.downloads / "triposr_model.ckpt"
            base = self._done
            self._fetch(TRIPOSR_CKPT, original, label="modèle TripoSR")
            self._done = base + TRIPOSR_CKPT.size
            self.progress(self._done / self._total, "Conversion du modèle TripoSR…")
            self._done = base
            dest.parent.mkdir(parents=True, exist_ok=True)
            self._run([py, "-s", str(converter_script()), str(original), str(dest)], "Conversion du modèle TripoSR")
            original.unlink(missing_ok=True)

    def _install_structure(self) -> None:
        """Nœud « Guider TRELLIS.2 par la CAO » livré avec l'application, remplacé à chaque installation (version de
        l'application) ; aucune dépendance pip."""
        src = structure_node_source()
        if not (src / "__init__.py").exists():
            raise L3DError(ErrorCategory.CONFIGURATION_ERROR, "Nœud de structure absent de l'application.",
                           cause=str(src))
        self.progress(self._done / self._total, "Nœud « Guider TRELLIS.2 par la CAO »…")
        dest = self.root / STRUCTURE_NODE_DIR
        tmp = dest.parent / f".{dest.name}.tmp"
        shutil.rmtree(tmp, ignore_errors=True)
        shutil.copytree(src, tmp, ignore=shutil.ignore_patterns("__pycache__"))
        shutil.rmtree(dest, ignore_errors=True)
        tmp.rename(dest)

    # -- outils
    def _run(self, cmd: list[str], what: str) -> None:
        self._check()
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        p = subprocess.run(cmd, capture_output=True, text=True, errors="replace", creationflags=flags)
        if p.returncode != 0:
            raise L3DError(ErrorCategory.CONFIGURATION_ERROR, f"{what} : échec (code {p.returncode}).",
                           original=(p.stdout + p.stderr)[-3000:], request=" ".join(cmd))

    def _fetch(self, d: Download, dest: Path, label: str = "") -> None:
        """Téléchargement reprenable (Range) avec vérification SHA-256 ; 5 essais."""
        import httpx
        label = label or dest.name
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists() and (not d.size or dest.stat().st_size == d.size):
            return
        part = dest.with_name(dest.name + ".part")
        last_error = ""
        for attempt in range(5):
            self._check()
            have = part.stat().st_size if part.exists() else 0
            headers = {"Range": f"bytes={have}-"} if have else {}
            try:
                with httpx.stream("GET", d.url, headers=headers, follow_redirects=True,
                                  timeout=httpx.Timeout(30, read=120)) as resp:
                    if resp.status_code == 416 and d.size and have == d.size:
                        break   # déjà complet
                    if resp.status_code not in (200, 206):
                        raise L3DError(ErrorCategory.CONFIGURATION_ERROR,
                                       f"Téléchargement refusé ({resp.status_code}) : {label}", request=d.url)
                    if resp.status_code == 200:
                        have = 0   # le serveur ignore la reprise : on recommence
                    length = int(resp.headers.get("content-length", 0))
                    total = d.size or (length + have if length else 0)
                    t0, got = time.monotonic(), 0
                    with open(part, "ab" if have else "wb") as fh:
                        for chunk in resp.iter_bytes(1 << 20):
                            self._check()
                            fh.write(chunk)
                            got += len(chunk)
                            elapsed = max(time.monotonic() - t0, 0.001)
                            speed = got / elapsed
                            now = have + got
                            if total > now:
                                text = (f"{label} : {now / GB:.2f} / {total / GB:.2f} Go · {speed / 1e6:.1f} Mo/s"
                                        f" · reste {_duration((total - now) / speed)}")
                            else:
                                text = f"{label} : {now / 1e6:.0f} Mo · {speed / 1e6:.1f} Mo/s"
                            self.progress((self._done + now) / self._total, text)
                break
            except (httpx.HTTPError, OSError) as exc:
                last_error = str(exc)
                time.sleep(min(2 ** attempt, 15))
        else:
            raise L3DError(ErrorCategory.CONFIGURATION_ERROR, f"Téléchargement interrompu : {label}",
                           cause="Connexion instable ou serveur indisponible.",
                           suggestion="Relancez l'installation : le téléchargement reprendra où il s'est arrêté.",
                           original=last_error, request=d.url)
        if d.sha256:
            self.progress((self._done + d.size) / self._total, f"{label} : vérification…")
            digest = sha256_file(part, self._check)
            if digest != d.sha256:
                part.unlink(missing_ok=True)
                raise L3DError(ErrorCategory.CONFIGURATION_ERROR, f"Fichier corrompu : {label}",
                               cause="Empreinte SHA-256 différente de l'attendue.",
                               suggestion="Relancez l'installation (le fichier sera retéléchargé).",
                               original=f"attendu {d.sha256}, obtenu {digest}")
        os.replace(part, dest)


def sha256_file(path: Path, check: Callable[[], None] = lambda: None) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(8 << 20):
            check()
            h.update(chunk)
    return h.hexdigest()


def _duration(s: float) -> str:
    s = int(s)
    if s >= 3600:
        return f"{s // 3600} h {s % 3600 // 60:02d}"
    if s >= 60:
        return f"{s // 60} min"
    return f"{s} s"


def structure_node_source() -> Path:
    """Sources du nœud ComfyUI « Guider TRELLIS.2 par la CAO » (dépôt : comfy_nodes/local3d_structure)."""
    return resource_root() / "comfy_nodes" / "local3d_structure"


def converter_script() -> Path:
    return resource_root() / "scripts" / "convert_triposr_ckpt.py"


def apply_to_config(cfg: MachineConfig, comfy_root: Path) -> MachineConfig:
    """L'application utilise désormais ce ComfyUI, démarré par elle-même."""
    cfg.comfyui_root = Path(comfy_root).as_posix()
    cfg.comfyui_mode = "local"
    cfg.comfyui_url = cfg.comfyui_local_url or "http://127.0.0.1:8188"
    cfg.comfyui_launch_enabled = True
    save_config(cfg)
    return cfg
