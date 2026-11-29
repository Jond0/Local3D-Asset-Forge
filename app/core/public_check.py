"""Controle d'hygiene avant publication : repere les donnees personnelles."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

MARKER = "public-check: ok"

RULES: dict[str, re.Pattern[str]] = {
    "chemin_d": re.compile(r"[A-Z]:(?:\\{1,2}|/)(AI|Local3D|Claude_Projects)"),  # public-check: ok
    "tailscale_ip": re.compile(r"\b100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d+\.\d+\b"),  # public-check: ok
    "email": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"),
    "pc_fixe": re.compile(r"PC " r"fixe", re.IGNORECASE),
    "secret": re.compile(r"hf_[A-Za-z0-9]{20,}|msy_[A-Za-z0-9]+|ghp_[A-Za-z0-9]{20,}"),  # public-check: ok
}


def _user_rule() -> re.Pattern[str] | None:
    """Nom d'utilisateur de la machine courante, calcule au moment du scan (jamais ecrit en dur)."""
    try:
        name = Path.home().name
    except (RuntimeError, OSError):
        return None
    if len(name) < 3:
        return None
    return re.compile(r"\b" + re.escape(name) + r"\b", re.IGNORECASE)


@dataclass
class Finding:
    path: Path
    line: int
    rule: str
    text: str


def scan(root: Path, include: Iterable[str] = ("**/*",)) -> list[Finding]:
    root = Path(root)
    rules = dict(RULES)
    user = _user_rule()
    if user is not None:
        rules["utilisateur"] = user
    seen: set[Path] = set()
    findings: list[Finding] = []
    for pattern in include:
        for path in sorted(root.glob(pattern)):
            if path in seen or not path.is_file():
                continue
            seen.add(path)
            if ".git" in path.relative_to(root).parts:
                continue
            try:
                data = path.read_bytes()
                if b"\x00" in data:
                    continue
                content = data.decode("utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            for num, line in enumerate(content.splitlines(), 1):
                if MARKER in line:
                    continue
                for rule, rx in rules.items():
                    if rx.search(line):
                        findings.append(Finding(path, num, rule, line.strip()))
    return findings
