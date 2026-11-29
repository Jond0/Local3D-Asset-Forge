# PyInstaller — build « onedir » (QtWebEngine est trop lourd et fragile en onefile).
#   uv run pyinstaller packaging\Local3DAssetForge.spec --noconfirm
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH).parent

datas = [
    (str(ROOT / "config"), "config"),
    (str(ROOT / "app" / "ui" / "resources"), "app/ui/resources"),
    (str(ROOT / "app" / "integrations" / "blender" / "templates"), "app/integrations/blender/templates"),
    (str(ROOT / "scripts" / "convert_triposr_ckpt.py"), "scripts"),   # installation de TripoSR (IA locale)
    (str(ROOT / "comfy_nodes" / "local3d_structure"), "comfy_nodes/local3d_structure"),   # « Guider TRELLIS.2 par la CAO »
]
datas.append((str(ROOT / "THIRD_PARTY_LICENSES.md"), "."))   # licences, affichées par l'assistant d'installation de l'IA
datas += collect_data_files("trimesh")
# textes de licence des bibliothèques redistribuées (Qt/PySide6, OCCT, VTK, numpy…) → _internal\licenses
import sys as _sys_lic
_sys_lic.path.insert(0, str(Path(SPECPATH)))
from collect_licenses import license_datas  # noqa: E402
datas += license_datas()


def _build_info() -> Path:
    """Empreinte de construction (commit, branche, date) lue par app.core.version.build_label()."""
    import datetime
    import json
    import subprocess

    def git(*args):
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    info = {"commit": git("rev-parse", "--short", "HEAD"), "branch": git("rev-parse", "--abbrev-ref", "HEAD"),
            "dirty": bool(git("status", "--porcelain", "--untracked-files=no")),
            "built": datetime.datetime.now().strftime("%Y-%m-%d %H:%M")}
    out = ROOT / "build" / "build_info.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(info), encoding="utf-8")
    return out


datas.append((str(_build_info()), "app/core"))

hiddenimports = ["pynvml", "pygltflib", "websocket", "scipy.sparse.csgraph", "scipy.ndimage", "OpenEXR"]
hiddenimports += collect_submodules("app")

a = Analysis(
    [str(ROOT / "packaging" / "launcher.py")],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter", "matplotlib", "numba", "llvmlite", "IPython", "pytest", "PySide6.Qt3DCore", "PySide6.QtMultimedia",
              "PySide6.QtQuick3D", "PySide6.QtCharts", "PySide6.QtDataVisualization"],
    noarchive=False,
)
# OpenSSL : forcer les DLL du Python utilisé. Sinon PyInstaller peut prendre une libcrypto-3-x64.dll
# trouvée dans le PATH (ex. Git for Windows mingw64/bin) → « DLL load failed while importing _ssl ».
import sys as _sys
_PY_DLLS = Path(_sys.base_prefix) / "DLLs"
_SSL_DLLS = {"libcrypto-3-x64.dll", "libssl-3-x64.dll"}
a.binaries = [b for b in a.binaries if Path(b[0]).name.lower() not in _SSL_DLLS]
a.binaries += [(name, str(_PY_DLLS / name), "BINARY") for name in sorted(_SSL_DLLS) if (_PY_DLLS / name).exists()]

pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="Local3DAssetForge",
    icon=str(ROOT / "packaging" / "icon.ico"),
    console=bool(__import__("os").environ.get("L3D_CONSOLE")),
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Local3DAssetForge", upx=False)
