"""Tous les modules de l'application et les scripts Blender se compilent (une erreur de syntaxe dans un fichier
d'interface non importé par les autres tests est arrivée une fois)."""
import py_compile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_every_module_compiles():
    files = [p for p in (ROOT / "app").rglob("*.py")] + list((ROOT / "comfy_nodes").rglob("*.py"))
    assert len(files) > 50
    for f in files:
        py_compile.compile(str(f), doraise=True)
