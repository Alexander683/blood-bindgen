"""`tools/preflight.py` and `tools/probe.py`, which contributors run."""

import pathlib
import shutil
import subprocess
import sys

import pytest

TOOLS = pathlib.Path(__file__).resolve().parent.parent / "tools"


def tool(name: str, *args, cwd=None):
    return subprocess.run([sys.executable, TOOLS / name, *map(str, args)], capture_output=True, text=True, cwd=cwd)


def git(folder, *args):
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    subprocess.run(["git", *who, *args], cwd=folder, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "src" / "thing.py").write_text("def number():\n    return 1\n")
    (tmp_path / "CHANGELOG.md").write_text("# Changelog\n")
    (tmp_path / ".gitignore").write_text("__pycache__/\n")
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "base")
    return tmp_path


def preflight(repo, *args):
    return tool("preflight.py", "--root", repo, "--base", "main", "--quick", *args)


def add_test(repo, expected: int):
    body = f"from thing import number\n\n\ndef test_number():\n    assert number() == {expected}\n"
    (repo / "tests" / "test_thing.py").write_text(body)


def test_a_change_without_test_or_changelog_is_not_ready(repo):
    (repo / "src" / "thing.py").write_text("def number():\n    return 2\n")
    r = preflight(repo)
    assert r.returncode == 1
    assert "no CHANGELOG.md entry" in r.stdout and "no test did" in r.stdout


def test_a_test_that_passes_without_the_change_is_not_ready(repo):
    (repo / "src" / "thing.py").write_text("def number():\n    return 1  # same\n")
    (repo / "CHANGELOG.md").write_text("# Changelog\n\n- Same.\n")
    add_test(repo, 1)
    r = preflight(repo)
    assert r.returncode == 1 and "pass without your change" in r.stdout


def test_a_complete_change_is_ready(repo):
    (repo / "src" / "thing.py").write_text("def number():\n    return 2\n")
    (repo / "CHANGELOG.md").write_text("# Changelog\n\n- Two.\n")
    add_test(repo, 2)
    r = preflight(repo)
    # The CI installs ruff after the tests: without it, that is the only thing that may fail.
    assert [x for x in r.stdout.splitlines() if x.startswith("FAIL") and "ruff" not in x] == [], r.stdout + r.stderr
    assert "your tests fail without your change" in r.stdout


def test_probe_comment():
    assert tool("probe.py", "comment", "One.<p>Two.").stdout.strip() == '["One.", "", "Two."]'


@pytest.mark.blood
@pytest.mark.skipif(not shutil.which("blood"), reason="Blood is not installed")
def test_probe_const():
    r = tool("probe.py", "const", "i32", "A + 1i32", "3", "--decl", "const A: i32 = 2i32;")
    assert r.returncode == 0 and "Blood: agrees" in r.stdout and "check: correct" in r.stdout, r.stdout + r.stderr
    r = tool("probe.py", "const", "i32", "1i32", "2")
    assert r.returncode == 1 and "DISAGREES" in r.stdout and "check: incorrect" in r.stdout, r.stdout + r.stderr
