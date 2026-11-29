"""Détection de Blender : config → env → registre → Program Files → Steam → PATH, puis sonde de version."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from app.core.paths import subprocess_env
from app.core.version import MIN_BLENDER_VERSION

PROBE = ("import bpy,sys,json; print('L3D_PROBE '+json.dumps({'version':list(bpy.app.version),"
         "'version_string':bpy.app.version_string,'python':sys.version.split()[0],"
         "'gltf':hasattr(bpy.ops.import_scene,'gltf')}))")


@dataclass
class BlenderInstall:
    executable: str
    source: str
    version: tuple[int, int, int] | None = None
    version_string: str = ""
    python: str = ""
    gltf: bool = False
    error: str = ""

    @property
    def compatible(self) -> bool:
        return bool(self.version and tuple(self.version) >= MIN_BLENDER_VERSION and self.gltf)

    @property
    def label(self) -> str:
        if self.error:
            return f"{self.executable} — erreur : {self.error}"
        tag = "compatible" if self.compatible else "non compatible (≥ 5.2 requis)"
        return f"Blender {self.version_string} — {tag} — {self.executable}"


def _registry_candidates() -> list[str]:
    found = []
    try:
        import winreg
    except ImportError:
        return found
    roots = [(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
             (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
             (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall")]
    for hive, path in roots:
        try:
            key = winreg.OpenKey(hive, path)
        except OSError:
            continue
        for i in range(winreg.QueryInfoKey(key)[0]):
            try:
                sub = winreg.OpenKey(key, winreg.EnumKey(key, i))
                name = winreg.QueryValueEx(sub, "DisplayName")[0]
                if "blender" in str(name).lower():
                    loc = winreg.QueryValueEx(sub, "InstallLocation")[0]
                    if loc:
                        found.append(str(Path(loc) / "blender.exe"))
            except OSError:
                continue
    return found


def candidates(configured: str = "") -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    if configured:
        out.append((configured, "configuration"))
    if os.environ.get("LOCAL3D_BLENDER"):
        out.append((os.environ["LOCAL3D_BLENDER"], "variable LOCAL3D_BLENDER"))
    out += [(p, "registre") for p in _registry_candidates()]
    for pf in {os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramW6432", "")} - {""}:
        for exe in sorted(Path(pf, "Blender Foundation").glob("Blender*/blender.exe"), reverse=True):
            out.append((str(exe), "Program Files"))
    for steam in (r"C:\Program Files (x86)\Steam\steamapps\common\Blender\blender.exe",
                  r"D:\SteamLibrary\steamapps\common\Blender\blender.exe"):
        out.append((steam, "Steam"))
    if which := shutil.which("blender"):
        out.append((which, "PATH"))
    seen, unique = set(), []
    for exe, src in out:
        key = os.path.normcase(os.path.abspath(exe))
        if key not in seen and Path(exe).is_file():
            seen.add(key)
            unique.append((exe, src))
    return unique


def probe(executable: str, timeout: float = 90) -> BlenderInstall:
    inst = BlenderInstall(executable=executable, source="")
    try:
        cp = subprocess.run([executable, "--background", "--factory-startup", "--python-expr", PROBE],
                            capture_output=True, text=True, encoding="utf-8", errors="replace",
                            timeout=timeout, env=subprocess_env(), creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as exc:
        inst.error = str(exc)
        return inst
    line = next((l for l in cp.stdout.splitlines() if l.startswith("L3D_PROBE ")), None)
    if not line:
        inst.error = f"sonde sans réponse (code {cp.returncode})"
        return inst
    data = json.loads(line[len("L3D_PROBE "):])
    inst.version = tuple(data["version"])
    inst.version_string = data["version_string"]
    inst.python = data["python"]
    inst.gltf = bool(data["gltf"])
    return inst


def detect_all(configured: str = "") -> list[BlenderInstall]:
    result = []
    for exe, src in candidates(configured):
        inst = probe(exe)
        inst.source = src
        result.append(inst)
    return result


def best(installs: list[BlenderInstall], configured: str = "") -> BlenderInstall | None:
    for i in installs:
        if configured and os.path.normcase(i.executable) == os.path.normcase(configured) and i.compatible:
            return i
    ok = [i for i in installs if i.compatible]
    return max(ok, key=lambda i: i.version) if ok else None
