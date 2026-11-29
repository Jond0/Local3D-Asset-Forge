"""Export du depot public par liste blanche."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from app.core.public_check import scan  # noqa: E402
# le script d'export n'est pas dans le depot public : test ignore la-bas
export_public = pytest.importorskip("export_public")

# Generateur exclu de la version publique (licence excluant l'UE) : nom construit ici, jamais ecrit en clair (ce
# fichier est publie et l'export refuse toute mention du modele exclu).
EXCLU = "tripo" + "sg"


def _fake_src(tmp_path: Path, bad: bool = False) -> Path:
    src = tmp_path / "src"
    (src / "app").mkdir(parents=True)
    (src / "app" / "a.py").write_text("x = 1\n" if not bad else "p = 'D:\\AI\\x'\n", encoding="utf-8")  # public-check: ok
    (src / "app" / "__pycache__").mkdir()
    (src / "app" / "__pycache__" / "a.pyc").write_bytes(b"z")
    (src / "tests" / "recordings").mkdir(parents=True)
    (src / "tests" / "recordings" / "r.txt").write_text("r", encoding="utf-8")
    (src / "tests" / "t.py").write_text("pass\n", encoding="utf-8")
    (src / "Research-REA").mkdir()
    (src / "Research-REA" / "n.txt").write_text("n", encoding="utf-8")
    (src / "spike").mkdir()
    (src / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    (src / "public").mkdir()
    (src / "public" / "README.md").write_text("# Pub\n", encoding="utf-8")
    return src


def test_export_excludes_private(tmp_path):
    dest = tmp_path / "dest"
    out = export_public.export(dest, _fake_src(tmp_path))
    rels = {p.relative_to(dest).as_posix() for p in out}
    assert "app/a.py" in rels and "README.md" in rels
    for bad in ("Research-REA", "spike", "experiments", "docs/research", "__pycache__"):
        assert not any(bad in r for r in rels)


def test_export_is_clean(tmp_path):
    dest = tmp_path / "dest"
    export_public.export(dest, _fake_src(tmp_path))
    assert scan(dest) == []


def test_export_removes_stale_files(tmp_path):
    dest = tmp_path / "dest"
    (dest / ".git").mkdir(parents=True)
    (dest / ".git" / "HEAD").write_text("ref", encoding="utf-8")
    (dest / "ancien.txt").write_text("x", encoding="utf-8")
    export_public.export(dest, _fake_src(tmp_path))
    assert not (dest / "ancien.txt").exists()
    assert (dest / ".git" / "HEAD").exists()


def test_export_fails_on_finding(tmp_path):
    with pytest.raises(RuntimeError):
        export_public.export(tmp_path / "dest", _fake_src(tmp_path, bad=True))


def test_export_real_repo(tmp_path):
    dest = tmp_path / "real"
    out = export_public.export(dest)
    rels = {p.relative_to(dest).as_posix() for p in out}
    assert "LICENSE" in rels and "pyproject.toml" in rels
    for bad in ("Research-REA/", "spike/", "experiments/", "docs/research", "docs/superpowers", ".claude/", "dist/", "build/"):
        assert not any(r.startswith(bad) for r in rels)
    assert scan(dest) == []
    # generateur exclu : aucun fichier, aucun chemin, aucune mention, sauf la ligne d'explication des licences
    assert not any(EXCLU in r.lower() for r in rels)
    assert export_public.excluded_model_mentions(dest) == []
    lines = (dest / "THIRD_PARTY_LICENSES.md").read_text(encoding="utf-8").splitlines()
    assert sum(EXCLU in line.lower() for line in lines) == 1
    assert not (dest / "comfy_nodes" / f"local3d_{EXCLU}").exists() and (dest / "comfy_nodes" / "local3d_structure").is_dir()


def test_export_excludes_unlicensed_model_node(tmp_path):
    src = _fake_src(tmp_path)
    for name in (f"local3d_{EXCLU}", "local3d_structure"):
        (src / "comfy_nodes" / name).mkdir(parents=True)
        (src / "comfy_nodes" / name / "__init__.py").write_text("x = 1\n", encoding="utf-8")
    rels = {p.relative_to(tmp_path / "dest").as_posix() for p in export_public.export(tmp_path / "dest", src)}
    assert "comfy_nodes/local3d_structure/__init__.py" in rels
    assert not any(EXCLU in r for r in rels)


def test_export_fails_on_unlicensed_model_mention(tmp_path):
    src = _fake_src(tmp_path)
    (src / "app" / "b.py").write_text(f"NOM = '{EXCLU.upper()}'\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="modele exclu"):
        export_public.export(tmp_path / "dest", src)
