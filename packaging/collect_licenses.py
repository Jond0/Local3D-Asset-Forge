"""Textes de licence des bibliothèques embarquées par l'installateur : dossier licenses/ du paquet PyInstaller
(_internal\\licenses une fois installé). Utilisé par Local3DAssetForge.spec ; testé par
tests/unit/test_collect_licenses.py. Liste et licences : THIRD_PARTY_LICENSES.md, « Bibliothèques incluses »."""
from __future__ import annotations

import re
import sys
from importlib import metadata
from pathlib import Path

HERE = Path(__file__).resolve().parent

# Distributions Python présentes dans le paquet : dépendances de pyproject.toml et celles qu'elles entraînent.
BUNDLED = (
    "pyside6", "shiboken6", "cadquery", "cadquery-ocp", "vtk", "casadi", "nlopt", "ezdxf", "numpy", "scipy",
    "scikit-image", "networkx", "lazy-loader", "trimesh", "pillow", "openexr", "pygltflib", "httpx", "httpcore",
    "h11", "anyio", "idna", "certifi", "websocket-client", "pydantic", "pydantic-core", "annotated-types",
    "typing-extensions", "typing-inspection", "typing-inspect", "mypy-extensions", "platformdirs", "tomli-w",
    "psutil", "nvidia-ml-py", "fonttools", "pyyaml", "marshmallow", "dataclasses-json", "multimethod",
    "more-itertools", "packaging", "pyparsing", "runtype", "pygments", "setuptools",
)
LICENSE_NAME = re.compile(r"LICEN[CS]E|COPYING|NOTICE|AUTHORS", re.IGNORECASE)
SKIP_NAME = re.compile(r"Commercial", re.IGNORECASE)   # PySide6 : licence commerciale de Qt, non utilisée (LGPL-3.0)
# Textes GNU joints tels quels : Qt / PySide6 / shiboken6 et casadi (LGPL-3.0, qui renvoie à la GPL-3.0),
# Open CASCADE dans cadquery-ocp et une partie de NLopt (LGPL-2.1).
GNU_TEXTS = ("LGPL-3.0.txt", "GPL-3.0.txt", "LGPL-2.1.txt")


def license_files(dist_name: str) -> list[tuple[Path, str]]:
    """(fichier, chemin relatif sous licenses/) des textes de licence fournis par une distribution installée :
    fichiers LICENSE / COPYING / NOTICE / AUTHORS de son dossier .dist-info ou à la racine de ses paquets."""
    try:
        dist = metadata.distribution(dist_name)
    except metadata.PackageNotFoundError:
        return []
    out = []
    for f in dist.files or ():
        parts = f.parts
        in_info = parts[0].endswith(".dist-info")
        if not (in_info or len(parts) == 2) or not LICENSE_NAME.search(f.name) or SKIP_NAME.search(f.name):
            continue
        src = Path(dist.locate_file(f))
        if not src.is_file():
            continue
        rel = parts[1:] if in_info else parts
        if in_info and len(rel) > 1 and rel[0] == "licenses":
            rel = rel[1:]
        out.append((src, "/".join((dist_name, *rel))))
    return out


def license_datas() -> list[tuple[str, str]]:
    """Entrées `datas` de PyInstaller : (fichier source, dossier de destination dans le paquet)."""
    datas = [(str(HERE / "licenses" / name), "licenses") for name in GNU_TEXTS]
    python_license = Path(sys.base_prefix) / "LICENSE.txt"   # python312.dll est redistribué
    if python_license.is_file():
        datas.append((str(python_license), "licenses/python"))
    for name in BUNDLED:
        for src, rel in license_files(name):
            datas.append((str(src), "licenses/" + rel.rsplit("/", 1)[0]))
    return datas
