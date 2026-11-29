"""Formats d'affichage communs."""
from __future__ import annotations


def fmt_duration(seconds: float | None) -> str:
    """< 60 s : « 42,3 s » ; au-delà : « 3 min 05 s » ; au-delà d'une heure : « 1 h 02 min »."""
    if seconds is None:
        return "—"
    s = max(0.0, float(seconds))
    if s < 60:
        return f"{s:.1f} s".replace(".", ",")
    total = int(round(s))
    h, rem = divmod(total, 3600)
    m, sec = divmod(rem, 60)
    if h:
        return f"{h} h {m:02d} min"
    return f"{m} min {sec:02d} s"
