from pathlib import Path

import pytest

from app.core.public_check import Finding, scan

REPO = Path(__file__).resolve().parents[2]

SAMPLES = {
    "chemin_d": "p = 'D:/" + "Claude_Projects/x'",
    "chemin_d_antislash": "p = 'D:" + "\\" + "Claude_Projects'",
    "chemin_d_double": "p = 'D:" + "\\\\" + "Claude_Projects'",
    "utilisateur": "home = '/Users/alice/x'",
    "tailscale_ip": "host = '100.64" + ".0.1'",
    "email": "mail = 'a" + "@" + "exemple.com'",
    "pc_fixe": "voir le " + "PC " + "fixe",
    "secret": "tok = 'hf_" + "a" * 24 + "'",
}


@pytest.mark.parametrize("rule", sorted(SAMPLES))
def test_scan_detects_each_rule(tmp_path, rule, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "alice"))
    (tmp_path / "f.txt").write_text(SAMPLES[rule] + "\n", encoding="utf-8")
    findings = scan(tmp_path)
    assert [f.rule for f in findings] == [rule.removesuffix("_antislash").removesuffix("_double")]
    assert isinstance(findings[0], Finding)
    assert findings[0].line == 1
    assert findings[0].path == tmp_path / "f.txt"


def test_user_rule_short_name_ignored(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "al"))
    (tmp_path / "f.txt").write_text("al est la", encoding="utf-8")
    assert scan(tmp_path) == []


def test_scan_ignores_marked_line(tmp_path):
    (tmp_path / "f.py").write_text(SAMPLES["email"] + "  # public-check: ok\n", encoding="utf-8")
    assert scan(tmp_path) == []


def test_scan_clean_tree_empty(tmp_path):
    (tmp_path / "a.txt").write_text("rien a signaler\n", encoding="utf-8")
    assert scan(tmp_path) == []


def test_scan_skips_binary_and_git(tmp_path):
    (tmp_path / "b.bin").write_bytes(b"\x00" + SAMPLES["email"].encode())
    (tmp_path / "c.dat").write_bytes(b"\xff\xfe" + SAMPLES["email"].encode())
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text(SAMPLES["email"], encoding="utf-8")
    assert scan(tmp_path) == []


def test_scan_include_globs(tmp_path):
    (tmp_path / "a.py").write_text(SAMPLES["email"], encoding="utf-8")
    (tmp_path / "b.txt").write_text(SAMPLES["email"], encoding="utf-8")
    assert [f.path.name for f in scan(tmp_path, include=("*.py",))] == ["a.py"]


def test_scanner_does_not_flag_itself():
    files = [REPO / "app/core/public_check.py", REPO / "tests/unit/test_public_check.py"]
    for f in files:
        assert f.exists()
    assert scan(REPO, include=("app/core/public_check.py", "tests/unit/test_public_check.py")) == []


def test_shipped_sources_are_clean():
    from app.core.paths import resource_root
    findings = scan(resource_root(), include=("app/**/*.py", "config/**/*", "packaging/*.iss", "packaging/*.html",
                                              "comfy_nodes/**/*.py"))
    assert findings == [], "\n".join(f"{f.path}:{f.line} [{f.rule}] {f.text[:80]}" for f in findings)
