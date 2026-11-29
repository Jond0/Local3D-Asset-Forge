"""Tous les liens d'images relatifs du README public et des tutoriels pointent vers des fichiers existants."""
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
# dépôt privé : public/README.md ; dépôt public exporté : README.md à la racine (export_public copie public/ à la racine)
README = REPO / "public" / "README.md" if (REPO / "public" / "README.md").is_file() else REPO / "README.md"
SOURCES = [(README, REPO)] + [(p, p.parent) for p in sorted((REPO / "docs" / "tutoriels").glob("*.md"))]
MD_IMG = re.compile(r"!\[[^\]]*\]\(([^)\s]+)")
HTML_IMG = re.compile(r"<img\b[^>]*?\bsrc=\"([^\"]+)\"", re.I)


def image_links(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    return [m for m in MD_IMG.findall(text) + HTML_IMG.findall(text) if not re.match(r"[a-z]+://", m)]


@pytest.mark.parametrize("path,base", SOURCES, ids=[p.name for p, _ in SOURCES])
def test_image_links_exist(path, base):
    missing = [link for link in image_links(path) if not (base / link).is_file()]
    assert not missing, f"{path.name} : images introuvables {missing}"


def test_readme_shows_examples_and_gallery():
    links = image_links(README)
    assert sum(link.endswith("source.jpg") for link in links) >= 2
    assert sum(link.endswith("apercu.png") for link in links) >= 2
    assert sum("tutoriels/img/" in link for link in links) >= 4
