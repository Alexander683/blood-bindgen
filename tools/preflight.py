"""Run this before you open a pull request: it says what would hold it back, and how to fix it.

    python tools/preflight.py            # everything, as the CI does
    python tools/preflight.py --quick    # only the tests that you changed

It compares your work, committed or not, with origin/main. Exit code 0: ready. 1: fix the FAIL lines first.
WARN does not block, but a maintainer has to read the change by hand, and that takes longer.
"""

import argparse
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
# Changes here are read by a person. The rest is merged when it is green.
BY_HAND = (".github/", "tools/", "action.yml", "pyproject.toml", ".devcontainer/", "LICENSE", "tests/conftest.py")
MAX_FILES, MAX_LINES, MAX_REMOVED_TEST_LINES = 8, 400, 40


def run(command: list, cwd: pathlib.Path, **more) -> subprocess.CompletedProcess:
    return subprocess.run([str(c) for c in command], cwd=cwd, capture_output=True, text=True, **more)


def git(root: pathlib.Path, *args: str) -> str:
    r = run(["git", *args], root)
    if r.returncode:
        sys.exit(f"FAIL git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout


def changes(root: pathlib.Path, base: str) -> dict[str, tuple[int, int]]:
    """Path: lines added and removed, against where the branch left the base. New files count, also untracked ones."""
    start = git(root, "merge-base", base, "HEAD").strip()
    out = {}
    for line in git(root, "diff", "--numstat", "--no-renames", start).splitlines():
        added, removed, path = line.split("\t", 2)
        out[path] = (int(added) if added.isdigit() else 0, int(removed) if removed.isdigit() else 0)
    for path in git(root, "ls-files", "--others", "--exclude-standard").splitlines():
        out[path] = (len((root / path).read_text(errors="replace").splitlines()), 0)
    return out


def test_args(paths) -> list[str]:
    """What pytest runs for these changed files."""
    files = [p for p in paths if re.fullmatch(r"tests/test_\w+\.py", p)]
    cases = [pathlib.Path(p).stem for p in paths if re.fullmatch(r"tests/headers/\w+\.h", p)]
    if cases and "tests/test_headers.py" not in files:
        if not files:
            return ["tests/test_headers.py", "-k", " or ".join(cases)]
        files.append("tests/test_headers.py")
    return files


def fails_without_the_change(root: pathlib.Path, base: str, changed: dict) -> tuple[str, str]:
    """Your tests, on the code of the base: they must fail there."""
    mine = [p for p in changed if p.startswith("tests/") and (root / p).exists()]
    args = test_args(mine)
    if not args:
        return "SKIP", "no changed test file to run on the base"
    with tempfile.TemporaryDirectory() as tmp:
        old = pathlib.Path(tmp) / "base"
        git(root, "worktree", "add", "--quiet", "--detach", str(old), git(root, "merge-base", base, "HEAD").strip())
        try:
            for p in mine:
                (old / p).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(root / p, old / p)
            env = {**os.environ, "PYTHONPATH": str(old / "src")}
            r = run([sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider", *args], old, env=env)
        finally:
            git(root, "worktree", "remove", "--force", str(old))
    if r.returncode:
        return "PASS", "your tests fail without your change"
    if "skipped" in r.stdout:
        return "WARN", "your tests pass or are skipped without your change: install what they need and run again"
    return "FAIL", "your tests pass without your change. Fix: add a case that only your change makes pass"


def check(root: pathlib.Path, base: str, quick: bool) -> list[tuple[str, str]]:
    changed = changes(root, base)
    if not changed:
        return [("FAIL", f"nothing differs from {base}")]
    out: list[tuple[str, str]] = []
    source = [p for p in changed if p.startswith("src/")]
    tests = [p for p in changed if p.startswith("tests/") and changed[p][0]]

    ruff = [sys.executable, "-m", "ruff"]
    if run([*ruff, "--version"], root).returncode:
        out.append(("FAIL", "ruff is not installed. Fix: pip install ruff"))
    else:
        for args, fix in ((["check", "."], "ruff check --fix ."), (["format", "--check", "."], "ruff format .")):
            r = run([*ruff, *args], root)
            said = "\n".join((r.stdout + r.stderr).strip().splitlines()[-15:])
            failed = ("FAIL", f"ruff {args[0]}. Fix: {fix}\n{said}")
            out.append(failed if r.returncode else ("PASS", f"ruff {args[0]}"))

    if source:
        if "CHANGELOG.md" in changed:
            out.append(("PASS", "CHANGELOG.md has your line"))
        else:
            out.append(("FAIL", "no CHANGELOG.md entry. Fix: add under `## Unreleased` what a user will notice"))
        if tests:
            out.append(fails_without_the_change(root, base, changed))
        else:
            out.append(("FAIL", "src/ changed and no test did. Fix: add a test that fails without the change"))

    by_hand = [p for p in changed if p.startswith(BY_HAND)]
    if by_hand:
        out.append(("WARN", f"read by hand: {', '.join(by_hand)}"))
    lines = sum(a + r for a, r in changed.values())
    if len(changed) > MAX_FILES or lines > MAX_LINES:
        out.append(
            ("WARN", f"{len(changed)} files and {lines} lines: one change per pull request, split it if you can")
        )
    removed = sum(r for p, (_, r) in changed.items() if p.startswith("tests/"))
    if removed > MAX_REMOVED_TEST_LINES:
        out.append(("WARN", f"{removed} lines of tests removed"))

    args = test_args([p for p in changed if (root / p).exists()]) if quick else []
    if quick and not args:
        out.append(("SKIP", "--quick: no changed test to run"))
    else:
        env = {**os.environ, "PYTHONPATH": str(root / "src")}
        command = [sys.executable, "-m", "pytest", "-q", "-rs", *args]
        if not run([sys.executable, "-c", "import xdist"], root).returncode:
            command += ["-n", "auto"]
        r = run(command, root, env=env)
        tail = "\n".join(r.stdout.strip().splitlines()[-15:])
        out.append(("PASS", "pytest") if not r.returncode else ("FAIL", f"pytest:\n{tail}"))
    if not shutil.which("blood"):
        out.append(("WARN", "Blood is not installed, so its tests were skipped: a skipped test is not a pass"))
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", default="origin/main", help="what you will merge into (default: origin/main)")
    parser.add_argument("--quick", action="store_true", help="run only the tests that you changed")
    parser.add_argument("--root", type=pathlib.Path, default=ROOT, help=argparse.SUPPRESS)
    a = parser.parse_args(argv)
    result = check(a.root, a.base, a.quick)
    for status, message in result:
        print(f"{status:4} {message}")
    failed = any(status == "FAIL" for status, _ in result)
    print("\nNot ready." if failed else "\nReady. Say `Closes #N` in the pull request, and open it now.")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
