"""action.yml: what its step prints for the pull request."""

import json
import os
import pathlib
import re
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).parent.parent
STEP = ROOT / ".github/action/annotate.py"


def step(folder, bindings, args="", extra_env=None):
    env = {**os.environ, "HEADER": "x.h", "BINDINGS": bindings, "ARGS": args, **(extra_env or {})}
    r = subprocess.run([sys.executable, STEP], cwd=folder, env=env, capture_output=True, text=True)
    return r.returncode, r.stdout.splitlines()


def test_a_wrong_declaration_is_marked(tmp_path):
    (tmp_path / "x.h").write_text("#ifdef WITH\nint f(int a);\nint g(int a);\n#endif\n")
    (tmp_path / "my src").mkdir()
    (tmp_path / "my src/x.blood").write_text(
        "extern service L {\n    fn f(a: i64) -> i32\n    fn g(a: i32) -> i32\n    fn h()\n}\n"
    )
    code, lines = step(tmp_path, "'my src'", "-D WITH")
    assert code == 1
    assert lines[0] == "::error file=my src/x.blood,line=2::L.f: a: Blood has i64, C has int"
    assert lines[1].startswith("not checked: L.h (my src/x.blood:4): ")
    assert lines[2:] == ["1 correct, 1 incorrect, 1 unchecked"]


def test_enums_are_named(tmp_path):
    (tmp_path / "x.h").write_text("enum color { RED = 0, GREEN = 2 };\nenum shape { ROUND };\n")
    (tmp_path / "x.blood").write_text("@repr(i32)\npub enum Color { Red = 0, Green = 1 }\npub enum Shape { Round }\n")
    code, lines = step(tmp_path, "x.blood", "--struct 'Color=enum color' --struct 'Shape=enum shape'")
    assert code == 1, lines
    assert lines[0].startswith("::error file=x.blood,line="), lines
    assert lines[0].endswith("::Color: enum Color: Green is 1 in Blood, GREEN is 2 in C"), lines
    assert lines[1].startswith("not checked: Shape (x.blood:"), lines
    assert lines[2:] == ["0 correct, 1 incorrect, 1 unchecked"]


def test_an_error_is_shown(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    code, lines = step(tmp_path, "nothing.blood")
    assert code == 2 and lines[0].startswith("::error::bindings not found. "), lines


def test_a_call_without_a_result_is_an_error(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    for bindings, args, message in (("it's.blood", "", "No closing quotation"), ("x.blood", "--help", "no result")):
        code, lines = step(tmp_path, bindings, args)
        assert code == 2 and lines[0].startswith("::error::") and message in lines[0], lines


@pytest.mark.skipif(sys.platform == "win32", reason="action.yml invokes python3 under bash on POSIX runners")
def test_python_files_of_the_repository_are_not_imported(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n}\n")
    (tmp_path / "subprocess.py").write_text("raise SystemExit('imported')\n")
    assert step(tmp_path, "x.blood") == (0, ["1 correct, 0 incorrect, 0 unchecked"])
    venv = next(line for line in (ROOT / "action.yml").read_text().splitlines() if "-m venv" in line)
    subprocess.run(["bash", "-c", venv], cwd=tmp_path, env={**os.environ, "RUNNER_TEMP": str(tmp_path)}, check=True)


def test_step_summary_is_written_when_configured(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\nint g(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n    fn g(a: i32) -> i32\n}\n")
    ok_summary = tmp_path / "ok.md"
    code, _ = step(tmp_path, "x.blood", extra_env={"GITHUB_STEP_SUMMARY": str(ok_summary)})
    assert code == 0
    ok_text = ok_summary.read_text()
    assert "| correct | 2 |" in ok_text
    assert "| incorrect | 0 |" in ok_text
    assert "| unchecked | 0 |" in ok_text
    assert "| Declaration |" not in ok_text

    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i64) -> i32\n    fn h()\n}\n")
    fail_summary = tmp_path / "fail.md"
    code, _ = step(tmp_path, "x.blood", extra_env={"GITHUB_STEP_SUMMARY": str(fail_summary)})
    assert code == 1
    fail_text = fail_summary.read_text()
    assert "| correct | 0 |" in fail_text
    assert "| incorrect | 1 |" in fail_text
    assert "| unchecked | 1 |" in fail_text
    assert "`L.f`" in fail_text and "`x.blood:2`" in fail_text
    assert "| Declaration | Location | Reason |" in fail_text
    assert "`L.h`" in fail_text and "`x.blood:3`" in fail_text

    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n    fn h()\n}\n")
    pass_summary = tmp_path / "pass_unchecked.md"
    code, _ = step(tmp_path, "x.blood", extra_env={"GITHUB_STEP_SUMMARY": str(pass_summary)})
    assert code == 0
    pass_text = pass_summary.read_text()
    assert "| Declaration | Location | Reason |" in pass_text
    assert "`L.h`" in pass_text and "`x.blood:3`" in pass_text


def test_warn_on_unchecked_emits_warning_annotations(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n    fn h()\n}\n")
    code, lines = step(tmp_path, "x.blood")
    assert code == 0
    assert lines[0].startswith("not checked: L.h ")
    assert not any(line.startswith("::warning ") for line in lines)

    code, lines = step(tmp_path, "x.blood", extra_env={"WARN_ON_UNCHECKED": "TRUE"})
    assert code == 0
    assert lines[0].startswith("::warning file=x.blood,line=3::L.h: "), lines
    assert lines[1] == "1 correct, 0 incorrect, 1 unchecked"


def test_fail_on_unchecked_exits_nonzero(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n    fn h()\n}\n")
    assert step(tmp_path, "x.blood")[0] == 0
    code, lines = step(tmp_path, "x.blood", extra_env={"FAIL_ON_UNCHECKED": "true"})
    assert code == 1
    assert lines[0].startswith("::error file=x.blood,line=3::L.h: "), lines
    assert lines[-1] == "1 correct, 0 incorrect, 1 unchecked"

    code, lines = step(tmp_path, "x.blood", "--fail-on-unchecked")
    assert code == 1
    assert lines[0].startswith("::error file=x.blood,line=3::L.h: "), lines
    assert lines[-1] == "1 correct, 0 incorrect, 1 unchecked"


def test_failure_takes_precedence_over_warning(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn h()\n}\n")
    env = {"FAIL_ON_UNCHECKED": "true", "WARN_ON_UNCHECKED": "true"}
    code, lines = step(tmp_path, "x.blood", extra_env=env)
    assert code == 1
    assert lines[0].startswith("::error file=x.blood,line=2::L.h: "), lines
    assert not any(line.startswith("::warning") for line in lines)


def test_check_format_text_and_default_json(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\nint g(int a);\n")
    (tmp_path / "x.blood").write_text(
        "extern service L {\n    fn f(a: i32) -> i32\n    fn g(a: i64) -> i32\n    fn h()\n}\n"
    )
    r_json = subprocess.run(
        [sys.executable, "-m", "blood_bindgen", "check", "x.h", "x.blood"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert r_json.returncode == 1 and r_json.stdout.startswith("{")
    r_text = subprocess.run(
        [sys.executable, "-m", "blood_bindgen", "check", "x.h", "x.blood", "--format", "text"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert r_text.returncode == 1
    lines = r_text.stdout.splitlines()
    assert lines[0] == "x.blood:3: L.g: a: Blood has i64, C has int"
    assert lines[1].startswith("x.blood:4: L.h: unchecked (")
    assert lines[2] == "1 correct, 1 incorrect, 1 unchecked"


def test_action_keeps_json_when_args_passes_format_text(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n}\n")
    for args in ("--format text", "--format=text", "--", "--format text --"):
        code, lines = step(tmp_path, "x.blood", args)
        assert (code, lines) == (0, ["1 correct, 0 incorrect, 0 unchecked"]), (args, code, lines)


def test_binding_after_separator(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n}\n")
    (tmp_path / "-other.blood").write_text("// extra bindings\n")
    assert step(tmp_path, "x.blood", "-- -other.blood") == (0, ["1 correct, 0 incorrect, 0 unchecked"])


def test_fail_on_unchecked_before_separator(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn h()\n}\n")
    code, lines = step(tmp_path, "x.blood", "--", extra_env={"FAIL_ON_UNCHECKED": "true"})
    assert code == 1
    assert lines[0].startswith("::error file=x.blood,line=2::L.h: "), lines


def test_action_allows_expected_unchecked_via_args(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n    fn h()\n}\n")
    code, lines = step(tmp_path, "x.blood", "--allow-unchecked 'L.h'", extra_env={"FAIL_ON_UNCHECKED": "true"})
    assert code == 0 and lines[-1] == "1 correct, 0 incorrect, 1 unchecked", lines
    assert not any(line.startswith("::error") for line in lines), lines
    assert lines[0].startswith("not checked (allowed): L.h (x.blood:3): "), lines
    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n    fn h()\n    fn extra()\n}\n")
    code, lines = step(tmp_path, "x.blood", "--allow-unchecked 'L.h'", extra_env={"FAIL_ON_UNCHECKED": "true"})
    assert code == 1 and lines[-1] == "1 correct, 0 incorrect, 2 unchecked", lines
    assert not any(line.startswith("::error") and "L.h:" in line for line in lines), lines
    assert lines[0].startswith("not checked (allowed): L.h (x.blood:3): "), lines
    assert lines[1].startswith("::error file=x.blood,line=4::L.extra: "), lines


def test_action_stdout_marks_allowed_unchecked(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n    fn h()\n    fn extra()\n}\n")
    code, lines = step(tmp_path, "x.blood", "--allow-unchecked 'L.h'")
    assert code == 0 and lines[-1] == "1 correct, 0 incorrect, 2 unchecked", lines
    assert lines[0].startswith("not checked (allowed): L.h (x.blood:3): "), lines
    assert lines[1].startswith("not checked: L.extra (x.blood:4): "), lines


def test_action_step_summary_marks_allowed_unchecked(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n    fn h()\n    fn extra()\n}\n")
    summary = tmp_path / "summary.md"
    code, _ = step(
        tmp_path,
        "x.blood",
        "--allow-unchecked 'L.h'",
        extra_env={"FAIL_ON_UNCHECKED": "true", "GITHUB_STEP_SUMMARY": str(summary)},
    )
    assert code == 1
    rows = [line for line in summary.read_text(encoding="utf-8").splitlines() if line.startswith("| `L.")]
    assert len(rows) == 2, rows
    assert rows[0].startswith("| `L.h` |") and rows[0].endswith(" (allowed) |"), rows
    assert rows[1].startswith("| `L.extra` |") and not rows[1].endswith(" (allowed) |"), rows


def test_allow_unchecked_input_and_separator(tmp_path):
    """ALLOW_UNCHECKED forwards --allow-unchecked globs before `--` and keeps non-matching entries failing."""
    (tmp_path / "x.h").write_text("int f(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n    fn h()\n    fn extra()\n}\n")
    code, lines = step(
        tmp_path,
        "x.blood",
        "--",
        extra_env={"ALLOW_UNCHECKED": "L.h", "FAIL_ON_UNCHECKED": "true"},
    )
    assert code == 1 and lines[-1] == "1 correct, 0 incorrect, 2 unchecked", lines
    assert lines[0].startswith("not checked (allowed): L.h (x.blood:3): "), lines
    assert lines[1].startswith("::error file=x.blood,line=4::L.extra: "), lines

    code_ok, lines_ok = step(
        tmp_path,
        "x.blood",
        extra_env={"ALLOW_UNCHECKED": "L.h L.extra", "FAIL_ON_UNCHECKED": "true"},
    )
    assert code_ok == 0 and lines_ok[-1] == "1 correct, 0 incorrect, 2 unchecked", lines_ok
    assert not any(line.startswith("::error") or line.startswith("::warning") for line in lines_ok), lines_ok

    code_bad, lines_bad = step(tmp_path, "x.blood", extra_env={"ALLOW_UNCHECKED": '"L.h'})
    assert code_bad == 2 and any("allow-unchecked" in line for line in lines_bad), lines_bad


def test_summary_input_disables_step_summary(tmp_path):
    """SUMMARY=false skips writing to GITHUB_STEP_SUMMARY while default/true writes it."""
    (tmp_path / "x.h").write_text("int f(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n}\n")
    summary_off = tmp_path / "summary_off.md"
    code, lines = step(
        tmp_path,
        "x.blood",
        extra_env={"SUMMARY": "false", "GITHUB_STEP_SUMMARY": str(summary_off)},
    )
    assert code == 0 and lines[-1] == "1 correct, 0 incorrect, 0 unchecked", lines
    assert not summary_off.exists()

    summary_on = tmp_path / "summary_on.md"
    code_on, _ = step(
        tmp_path,
        "x.blood",
        extra_env={"SUMMARY": "true", "GITHUB_STEP_SUMMARY": str(summary_on)},
    )
    assert code_on == 0
    assert "### blood-bindgen check" in summary_on.read_text(encoding="utf-8")


def test_only_and_exclude_inputs_and_separator(tmp_path):
    """ONLY and EXCLUDE forward --only/--exclude globs before `--` and reject malformed quotes."""
    (tmp_path / "x.h").write_text("int f(int a);\nint g(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n    fn g(a: f32) -> i32\n}\n")
    code, lines = step(
        tmp_path,
        "x.blood",
        "--",
        extra_env={"ONLY": "L.f"},
    )
    assert code == 0 and lines[-1] == "1 correct, 0 incorrect, 0 unchecked", lines

    code_ex, lines_ex = step(
        tmp_path,
        "x.blood",
        extra_env={"ONLY": "L.*", "EXCLUDE": "L.g"},
    )
    assert code_ex == 0 and lines_ex[-1] == "1 correct, 0 incorrect, 0 unchecked", lines_ex

    code_bad, lines_bad = step(tmp_path, "x.blood", extra_env={"ONLY": '"L.f'})
    assert code_bad == 2 and any("only" in line for line in lines_bad), lines_bad


@pytest.mark.skipif(sys.platform == "win32", reason="NTFS forbids newlines and colons in file names")
def test_text_of_a_pull_request_is_not_a_command(tmp_path):
    """The runner reads commands from stdout and stderr: `::name::` at the start of a line, `##[name]` anywhere."""
    (tmp_path / "x.h").write_text("int f(int a);\n")
    (tmp_path / "b").mkdir()
    (tmp_path / "b/a\n::warning::1\r ::warning::2##[warning]3.blood").write_text("extern service L {\n    fn h()\n}\n")
    summary = tmp_path / "summary.md"
    env = {**os.environ, "HEADER": "x.h", "BINDINGS": "b", "ARGS": "", "GITHUB_STEP_SUMMARY": str(summary)}

    def output():
        r = subprocess.run([sys.executable, STEP], cwd=tmp_path, env=env, capture_output=True, text=True)
        lines = [line.strip() for line in (r.stdout + r.stderr).splitlines()]
        return r.returncode, [x for x in lines if x.startswith("::") or "##[" in x], r.stdout + r.stderr

    code, commands, text = output()
    assert (code, commands) == (0, []) and "not checked: L.h (b/a" in text, text
    assert "| `L.h` | `b/a ::warning::1  ::warning::2##[warning]3.blood:2` |" in summary.read_text()

    (tmp_path / "x.h").write_text('_Static_assert(0, "a\\n::warning::1");\n#error ##[warning]2\n')
    code, commands, text = output()
    assert code == 2 and [x[:9] for x in commands] == ["::error::"], text


def test_what_can_publish_is_pinned_and_alone():
    text = (ROOT / ".github/workflows/publish.yml").read_text()
    actions = re.findall(r"uses: (\S+)", text)
    assert actions and all(re.search(r"@[0-9a-f]{40}$", x) for x in actions), actions
    [job] = [x for x in re.split(r"\n(?=  \w+:\n)", text) if "id-token: write" in x]
    assert "- run:" not in job and "checkout" not in job


def test_std_and_struct_inputs_are_forwarded(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\n")
    (tmp_path / "x.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n}\n")
    bad_code, bad_lines = step(tmp_path, "x.blood", "--", extra_env={"STD": "bogus"})
    assert bad_code == 2 and any("--std=bogus" in line for line in bad_lines), bad_lines
    ok_code, ok_lines = step(tmp_path, "x.blood", "--", extra_env={"STD": ""})
    assert ok_code == 0 and ok_lines[-1] == "1 correct, 0 incorrect, 0 unchecked", ok_lines

    (tmp_path / "e.h").write_text("enum color { RED = 0, GREEN = 2 };\n")
    (tmp_path / "e.blood").write_text("@repr(i32)\npub enum Color { Red = 0, Green = 1 }\n")
    code, lines = step(tmp_path, "e.blood", extra_env={"HEADER": "e.h", "STRUCT": "'Color=enum color'"})
    assert code == 1 and "Green is 1 in Blood, GREEN is 2 in C" in lines[0], lines
    bad_quote, lines_quote = step(tmp_path, "e.blood", extra_env={"HEADER": "e.h", "STRUCT": "'Color=enum"})
    assert bad_quote == 2 and any("struct" in line for line in lines_quote), lines_quote


def test_outputs_are_written_to_github_output(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\nint g(int a);\nint h(void);\n")
    (tmp_path / "x.blood").write_text(
        "extern service L {\n    fn f(a: i64) -> i32\n    fn g(a: i32) -> i32\n    fn z()\n}\n"
    )
    out = tmp_path / "outputs.txt"
    code, _ = step(tmp_path, "x.blood", extra_env={"GITHUB_OUTPUT": str(out)})
    assert code == 1
    assert out.read_text().splitlines() == [
        "ok=false",
        "correct=1",
        "incorrect=1",
        "unchecked=1",
    ]

    (tmp_path / "good.h").write_text("int f(int a);\n")
    (tmp_path / "good.blood").write_text("extern service L {\n    fn f(a: i32) -> i32\n}\n")
    good = tmp_path / "good.txt"
    code, _ = step(tmp_path, "good.blood", extra_env={"GITHUB_OUTPUT": str(good), "HEADER": "good.h"})
    assert code == 0 and good.read_text().splitlines() == ["ok=true", "correct=1", "incorrect=0", "unchecked=0"]


def test_action_yml_declares_new_inputs_and_outputs():
    text = (ROOT / "action.yml").read_text()
    assert "STD: ${{ inputs.std }}" in text and "STRUCT: ${{ inputs.struct }}" in text
    assert "SARIF: ${{ inputs.sarif }}" in text
    assert "id: check" in text
    for name in ("ok", "correct", "incorrect", "unchecked"):
        assert f"steps.check.outputs.{name}" in text, name


def test_sarif_input_writes_log_on_failure_and_skips_when_unset(tmp_path):
    (tmp_path / "x.h").write_text("int f(int a);\nint g(int a);\n")
    (tmp_path / "x.blood").write_text(
        "extern service L {\n    fn f(a: i64) -> i32\n    fn g(a: i32) -> i32\n    fn h()\n}\n"
    )
    # Without the sarif input (unset or empty), no SARIF file is written.
    code_unset, lines_unset = step(tmp_path, "x.blood")
    assert code_unset == 1
    assert list(tmp_path.rglob("*.sarif")) == []
    code_empty, lines_empty = step(tmp_path, "x.blood", extra_env={"SARIF": ""})
    assert code_empty == 1 and lines_empty == lines_unset
    assert list(tmp_path.rglob("*.sarif")) == []

    out_file = tmp_path / "outputs.txt"
    sarif_file = tmp_path / "reports/blood-bindgen.sarif"
    code, lines = step(
        tmp_path,
        "x.blood",
        extra_env={"SARIF": "reports/blood-bindgen.sarif", "GITHUB_OUTPUT": str(out_file)},
    )
    assert code == 1 and lines == lines_unset
    assert lines[0] == "::error file=x.blood,line=2::L.f: a: Blood has i64, C has int"
    assert lines[1].startswith("not checked: L.h (x.blood:4): ")
    assert lines[2:] == ["1 correct, 1 incorrect, 1 unchecked"]
    assert out_file.read_text().splitlines() == ["ok=false", "correct=1", "incorrect=1", "unchecked=1"]

    log = json.loads(sarif_file.read_text(encoding="utf-8"))
    assert log["version"] == "2.1.0"
    results = log["runs"][0]["results"]
    assert len(results) == 1
    assert results[0]["ruleId"] == "incorrect"
    assert results[0]["locations"][0]["physicalLocation"]["artifactLocation"]["uri"] == "x.blood"
    assert results[0]["locations"][0]["physicalLocation"]["region"]["startLine"] == 2
    assert "L.f" in results[0]["message"]["text"]

    # With fail-on-unchecked, unchecked failures are also written to SARIF.
    sarif_fail_unchecked = tmp_path / "unchecked.sarif"
    code_u, _ = step(
        tmp_path,
        "x.blood",
        extra_env={"SARIF": str(sarif_fail_unchecked), "FAIL_ON_UNCHECKED": "true"},
    )
    assert code_u == 1
    u_results = json.loads(sarif_fail_unchecked.read_text(encoding="utf-8"))["runs"][0]["results"]
    assert [r["ruleId"] for r in u_results] == ["incorrect", "unchecked"]


def test_the_example_of_the_reference(tmp_path):
    example = (ROOT / "docs/reference.md").read_text().split("```yaml\n")[1].split("```")[0].split("with:\n")[1]
    given = {k: v.strip('"') for k, v in re.findall(r"^    ([\w-]+): (\".*?\"|[^#\n]*[^#\s])", example, re.M)}
    assert all(f"\n  {k}:\n" in (ROOT / "action.yml").read_text() for k in given)
    (tmp_path / "native").mkdir()
    (tmp_path / "src").mkdir()
    (tmp_path / "native/shim.h").write_text("enum color { RED };\nvoid paint(enum color c);\n")
    (tmp_path / "src/x.blood").write_text(
        "@repr(u32)\nenum Color { Red = 0 }\nextern service L {\n    fn paint(c: Color)\n    fn legacy_f()\n}\n"
    )
    env = {k.upper().replace("-", "_"): v for k, v in given.items()}
    code, lines = step(tmp_path, env["BINDINGS"], env["ARGS"], env)
    assert code == 0 and lines[-1] == "2 correct, 0 incorrect, 1 unchecked", lines
