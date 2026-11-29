"""Installateur : textes de licence des bibliothèques redistribuées joints au paquet (licenses/), et liste publique
dans THIRD_PARTY_LICENSES.md."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("collect_licenses", ROOT / "packaging" / "collect_licenses.py")
cl = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cl)


def test_gnu_texts_are_complete():
    for name, title, version, lines in (("LGPL-3.0.txt", "GNU LESSER GENERAL PUBLIC LICENSE", "Version 3,", 165),
                                        ("GPL-3.0.txt", "GNU GENERAL PUBLIC LICENSE", "Version 3,", 674),
                                        ("LGPL-2.1.txt", "GNU LESSER GENERAL PUBLIC LICENSE", "Version 2.1,", 502)):
        text = (ROOT / "packaging" / "licenses" / name).read_text(encoding="utf-8")
        head = text.splitlines()[:2]
        assert head[0].strip() == title and head[1].strip().startswith(version), name
        assert text.count("\n") == lines, name   # texte intégral (FSF)


def test_license_datas_collect_package_files():
    datas = cl.license_datas()
    assert all(Path(src).is_file() for src, _ in datas)
    dests = [dest for _, dest in datas]
    assert dests.count("licenses") == len(cl.GNU_TEXTS)
    for dist in ("numpy", "scipy", "trimesh", "vtk", "cadquery", "cadquery-ocp", "pillow", "pydantic", "certifi"):
        assert any(d == f"licenses/{dist}" or d.startswith(f"licenses/{dist}/") for d in dests), dist
    assert not any("Commercial" in Path(src).name for src, _ in datas)


def test_spec_bundles_licenses():
    spec = (ROOT / "packaging" / "Local3DAssetForge.spec").read_text(encoding="utf-8")
    assert "license_datas()" in spec and "THIRD_PARTY_LICENSES.md" in spec


def test_third_party_lists_bundled_libraries():
    doc = (ROOT / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8")
    section = doc.split("## Bibliothèques incluses dans l'application", 1)[1].split("\n## ", 1)[0]
    for name in ("PySide6", "Qt WebEngine", "OCP", "Open CASCADE", "VTK", "three.js", "NumPy", "trimesh", "casadi",
                 "_internal\\licenses", "remplaçables", "LGPL-3.0", "LGPL-2.1"):
        assert name in section, name
    for dist in cl.BUNDLED:   # chaque distribution embarquée est citée (nom affiché, sans tenir compte de la casse)
        shown = {"pyside6": "PySide6", "cadquery-ocp": "cadquery-ocp", "nvidia-ml-py": "nvidia-ml-py",
                 "pydantic-core": "pydantic-core", "lazy-loader": "lazy-loader"}.get(dist, dist)
        assert shown.lower() in section.lower(), dist
