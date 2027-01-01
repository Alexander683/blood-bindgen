"""Reproduce a case in one command.

    python tools/probe.py const i32 "T.0.1" 2 --decl "const T: ((i32, i32), i32) = ((1i32, 2i32), 3i32);"
    python tools/probe.py comment "One.<p>Two."

`const` asks Blood for the value (if it is installed) and then asks `blood-bindgen check`, from this checkout. It exits
with 0 only if `check` puts the constant in `correct` and Blood does not disagree. `comment` prints what a C comment
becomes.
"""

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

SRC = pathlib.Path(__file__).resolve().parent.parent / "src"


def define(value: str) -> str:
    """The value as C writes it."""
    if value in ("true", "false"):
        return str(int(value == "true"))
    for suffix in ("usize", "isize", "u64", "i64", "u32", "i32", "u16", "i16", "u8", "i8", "f64", "f32"):
        if value.endswith(suffix):
            return value.removesuffix(suffix)
    return value


def blood_says(folder: pathlib.Path, code: str, value: str) -> str:
    if not shutil.which("blood"):
        return "not installed, so the value was not confirmed"
    (folder / "package.blood").write_text('Package {\n    name: "probe"\n    version: "0.1.0"\n}\n')
    test = folder / "probe.blood"
    test.write_text(f'namespace probe.n\n{code}test "x" {{ assert X == {value}; }}\n')
    command = ["blood", "test", "--all-errors", "--db", str(folder / ".store")]
    r = subprocess.run(command, cwd=folder, capture_output=True, text=True)
    test.unlink()
    (folder / "package.blood").unlink()
    return "agrees" if r.returncode == 0 else "DISAGREES: " + " ".join((r.stdout + r.stderr).split())[:400]


def const(kind: str, expr: str, value: str, decls: list[str]) -> int:
    code = "".join(d + "\n" for d in decls) + f"const X: {kind} = {expr};\n"
    with tempfile.TemporaryDirectory() as tmp:
        folder = pathlib.Path(tmp)
        said = blood_says(folder, code, value)
        (folder / "x.h").write_text(f"#define X {define(value)}\n")
        (folder / "x.blood").write_text(code)
        command = [sys.executable, "-m", "blood_bindgen", "check", str(folder / "x.h"), str(folder / "x.blood")]
        env = {**os.environ, "PYTHONPATH": str(SRC)}
        r = subprocess.run(command, capture_output=True, text=True, env=env)
    try:
        report = json.loads(r.stdout)
        verdict = next(k for k in ("correct", "incorrect", "unchecked") for e in report[k] if e["constant"] == "X")
        why = next((e.get("why", "") for e in report[verdict] if e["constant"] == "X"), "")
    except (ValueError, KeyError, StopIteration):
        verdict, why = "not reported", (r.stdout + r.stderr).strip()[-400:]
    print(f"Blood: {said}\ncheck: {verdict}" + (f" ({why})" if why else ""))
    return 0 if verdict == "correct" and not said.startswith("DISAGREES") else 1


def comment(lines: list[str]) -> int:
    sys.path.insert(0, str(SRC))
    from blood_bindgen import doxygen

    print(json.dumps(doxygen.translated(lines), ensure_ascii=False))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    one = commands.add_parser("const", help="a constant: what Blood and `check` say")
    one.add_argument("type")
    one.add_argument("expr")
    one.add_argument("value")
    one.add_argument("--decl", action="append", default=[], help="a declaration that the expression needs (repeatable)")
    commands.add_parser("comment", help="a C comment as `generate` writes it").add_argument("lines", nargs="+")
    a = parser.parse_args(argv)
    return comment(a.lines) if a.command == "comment" else const(a.type, a.expr, a.value, a.decl)


if __name__ == "__main__":
    sys.exit(main())
