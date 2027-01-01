"""Runs the commands and snippets of README.md, docs/reference.md and AGENTS.md as they are written."""

import inspect
import json
import pathlib
import re
import shlex
import subprocess

import pytest
from system import find, homebrew, native
from test_cli import cli, needs_blood

from blood_bindgen.blood import omission
from blood_bindgen.cli import arguments
from blood_bindgen.names import unwritable
from blood_bindgen.probes import REASONS

ROOT = pathlib.Path(__file__).parent.parent
README = (ROOT / "README.md").read_text()
REFERENCE = (ROOT / "docs/reference.md").read_text()
AGENTS = (ROOT / "AGENTS.md").read_text()
needs = {name: pytest.mark.skipif(not find(name), reason=f"no {name}")
         for name in ("sqlite3.h", "zlib.h", "zstd.h")}  # fmt: skip


def blocks(text: str, language: str) -> list[str]:
    return [body for found, body in re.findall(r"^```(\w*)\n(.*?)^```$", text, re.M | re.S) if found == language]


def run(command: str, folder) -> dict:
    if path := re.search(r"/usr/include/(\S+\.h)", command):
        command = command.replace(path[0], str(find(path[1])))
    program, *args = shlex.split(command)
    assert program == "blood-bindgen", command
    code, out, _ = cli(*args, cwd=folder, env={})
    assert (code, out["ok"]) == (0, True), out
    return out


def blood(folder, *args) -> str:
    r = subprocess.run(["blood", *args, "--db", folder / ".store"], cwd=folder, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


def test_the_example_at_the_top(tmp_path):
    header, (mine, bindings), found = blocks(README, "c")[0], blocks(README, "blood")[:2], blocks(README, "json")[0]
    (tmp_path / "stats.h").write_text("#include <stddef.h>\n" + header)
    run("blood-bindgen generate stats.h --name stats --lib stats -o stats", tmp_path)
    text = (tmp_path / "stats/src/bindings.blood").read_text()
    assert all(part.strip() in text for part in bindings.split("\n\n"))
    (tmp_path / "mine.blood").write_text(mine)
    code, out, _ = cli("check", "stats.h", "mine.blood", cwd=tmp_path)
    assert code == 1 and json.loads(found) in out["incorrect"]


@needs_blood
@needs["zstd.h"]
def test_first_example(tmp_path):
    lines = blocks(README, "console")[0].strip().splitlines()
    for command, shown in zip(lines[::3], lines[1::3], strict=True):
        # The counts depend on the version of the library.
        assert run(command.removeprefix("$ "), tmp_path).keys() == json.loads(shown).keys()
    snippet = next(b for b in blocks(README, "blood") if b.startswith("// zstd/"))
    (tmp_path / "zstd/src/zstd_tests.blood").write_text(snippet)
    homebrew(tmp_path / "zstd/package.blood", find("zstd.h"))
    blood(tmp_path / "zstd", "test")


@needs_blood
@needs["sqlite3.h"]
def test_workspace(tmp_path):
    run(re.search(r"`(blood-bindgen generate .*?sqlite3\.h.*?)`", AGENTS)[1], tmp_path)
    run("blood-bindgen verify sqlite", tmp_path)
    snippet = next(b for b in blocks(REFERENCE, "blood") if b.startswith("// workspace.blood"))
    for name, content in zip(*[iter(re.split(r"^// (\S+\.blood)\n", snippet, flags=re.M)[1:])] * 2, strict=True):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(native(content))
    assert blood(tmp_path, "run", "app.main") == "2 rows\n"
    check = next(b for b in blocks(REFERENCE, "console") if " check " in b)
    out = run(check.strip().removeprefix("$ "), tmp_path)
    assert not out["unchecked"] and any(e["function"] == "Sql.exec" for e in out["correct"])


@needs_blood
@needs["zlib.h"]
def test_c_function_of_your_own(tmp_path):
    (tmp_path / "mine.h").write_text(blocks(AGENTS, "c")[0])
    run(blocks(AGENTS, "sh")[0].strip(), tmp_path)
    run("blood-bindgen verify zlib", tmp_path)
    assert "fn mine_deflate_init(" in (tmp_path / "zlib/src/bindings.blood").read_text()


def test_every_reason_is_in_the_table():
    code = "".join(p.read_text() for p in (ROOT / "src/blood_bindgen").glob("*.py"))
    found = re.findall(r'(?:Skip\(|raise ValueError\(|\.drop\(.*, |fromkeys\(.*, )f?"(.+?)"', code)
    found += re.findall(r'return "(.+?)"', inspect.getsource(omission) + inspect.getsource(unwritable))
    found += [why for why, _ in REASONS]
    rows = re.findall(r"^\| (`.+?) \|", AGENTS, re.M)[1:]  # the first is the heading
    # NAME stands for what changes from one report to another.
    assert {re.sub(r"\{.+?\}", "NAME", why) for why in found} == set(re.findall(r"`(.+?)`", "".join(rows)))


def test_the_number_of_libraries():
    lines = (ROOT / "tests/libraries.txt").read_text().splitlines()
    assert set(re.findall(r"(\d+) libraries", README)) == {str(sum(not x.startswith("#") for x in lines))}


def test_links_to_headings_exist():
    def anchors(text: str) -> set[str]:
        return {re.sub(r"[^\w -]", "", h).lower().replace(" ", "-") for h in re.findall(r"^#+ (.+)$", text, re.M)}

    for text in (README, REFERENCE):
        assert set(re.findall(r"\]\(#([^)]+)\)", text)) <= anchors(text)
    assert set(re.findall(r"docs/reference\.md#([^)]+)\)", README)) <= anchors(REFERENCE)


def test_links_to_files_exist():
    # PyPI shows the README too, where a relative link leads nowhere.
    assert not re.findall(r"\]\((?!https://|#)", README)
    files = re.findall(r"/blood-bindgen/(?:(?:blob|tree)/)?main/([^)#\s]+)", README)
    assert files and all((ROOT / f).exists() for f in files)


def test_usage_lists_the_real_options():
    usage = next(b for b in blocks(REFERENCE, "") if b.startswith("blood-bindgen generate HEADER"))
    for command, required in (("generate", ["h", "--name", "n", "-o", "o"]), ("verify", ["d"]), ("check", ["h", "b"])):
        line = re.search(rf"blood-bindgen {command} .*?(?=\nblood-bindgen|\Z)", usage, re.S)[0]
        options = vars(arguments([command, *required]))
        assert len(set(re.findall(r"(?<![\w-])--?[A-Za-z]+", line))) == len(options) - 1 - ("header" in options) - (
            "dir" in options or "bindings" in options
        )
