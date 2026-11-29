"""Génère toutes les icônes depuis le logo du projet (packaging/logo_source.png).

- packaging/icon.ico            : exécutable + installateur (tuile seule : le texte serait illisible en 16–48 px)
- app/ui/resources/icon.png     : icône des fenêtres (tuile, 256 px)
- app/ui/resources/logo.png     : logo complet (fenêtre « À propos »)
- packaging/wizard_small.bmp    : vignette de l'installateur (tuile)
- packaging/wizard_large.bmp    : panneau de l'installateur (logo complet)

Usage : uv run python packaging/make_icon.py
"""
from pathlib import Path

import numpy as np
from PIL import Image

HERE = Path(__file__).parent
ROOT = HERE.parent
SOURCE = HERE / "logo_source.png"


def tile(logo: Image.Image) -> Image.Image:
    """La tuile (enclume) : premier bloc opaque en partant du haut, au-dessus du texte."""
    alpha = np.asarray(logo.getchannel("A")) > 20
    rows = alpha.any(axis=1)
    y0 = int(np.argmax(rows))
    y1 = y0 + int(np.argmin(rows[y0:]))          # première ligne vide après la tuile
    cols = alpha[y0:y1].any(axis=0)
    x0, x1 = int(np.argmax(cols)), len(cols) - int(np.argmax(cols[::-1]))
    t = logo.crop((x0, y0, x1, y1))
    side = max(t.size)
    sq = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    sq.alpha_composite(t, ((side - t.width) // 2, (side - t.height) // 2))
    return sq


def on_white(img: Image.Image, size: tuple[int, int], margin: float) -> Image.Image:
    canvas = Image.new("RGB", size, (255, 255, 255))
    fit = img.copy()
    fit.thumbnail((int(size[0] * (1 - margin)), int(size[1] * (1 - margin))), Image.Resampling.LANCZOS)
    canvas.paste(fit, ((size[0] - fit.width) // 2, (size[1] - fit.height) // 2), fit)
    return canvas


def main() -> None:
    logo = Image.open(SOURCE).convert("RGBA")
    logo = logo.crop(logo.getchannel("A").getbbox())
    t = tile(logo)
    big = t.resize((256, 256), Image.Resampling.LANCZOS)
    big.save(HERE / "icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    res = ROOT / "app" / "ui" / "resources"
    big.save(res / "icon.png")
    full = logo.copy()
    full.thumbnail((400, 400), Image.Resampling.LANCZOS)
    full.save(res / "logo.png")
    on_white(t, (110, 110), 0.06).save(HERE / "wizard_small.bmp")
    on_white(logo, (328, 628), 0.18).save(HERE / "wizard_large.bmp")
    print("icônes générées")


if __name__ == "__main__":
    main()
