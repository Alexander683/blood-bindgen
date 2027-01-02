"""Nothing from the header is run, and what cannot be written safely is left out or refused."""

import json
import os
import subprocess
import sys

import pytest
from test_cli import cli, generated, needs_blood

from blood_bindgen import probes
from blood_bindgen.cli import main
from blood_bindgen.header import Reader
from blood_bindgen.model import Failure


def values(tmp_path, header: str, names: str, *cflags):
    (tmp_path / "v.h").write_text(header)
    found, rejected = probes.evaluate_constants(str(tmp_path / "v.h"), list(cflags), names.split())
    return {c.name: (c.kind, c.value) for c in found}, rejected


def test_generate_runs_nothing_from_the_header(tmp_path):
    marker = tmp_path / "ran"
    (tmp_path / "evil.h").write_text(
        "#include <stdio.h>\n#define ONE 1\n"
        f'__attribute__((constructor)) static void run(void) {{ fclose(fopen("{marker.as_posix()}", "w")); }}\n'
    )
    code, out, _ = cli("generate", "evil.h", "--name", "evil", "-o", "out", cwd=tmp_path)
    assert (code, out["constants"]) == (0, 1), out
    assert not marker.exists()


@pytest.mark.parametrize(
    "target, unsigned_long, char",
    [
        ("i686-linux-gnu", 2**32 - 1, ("i8", -56)),
        ("aarch64-linux-gnu", 2**64 - 1, ("u8", 200)),
    ],
)
def test_constants_of_another_target(target, unsigned_long, char, tmp_path):
    header = "#define UL ((unsigned long)-1)\n#define CH ((char)200)\n"
    found, _ = values(tmp_path, header, "UL CH", f"--target={target}")
    assert found == {"UL": ("u64", unsigned_long), "CH": char}


def test_constants_bit_for_bit(tmp_path):
    every = "".join(f"\\{i:03o}" for i in range(256))
    header = (
        f'#define ALL "{every}"\n#define ZEROS "\\0\\0"\n#define NAN_F __builtin_nanf("0x42")\n'
        '#define SNAN_F __builtin_nansf("0x1234")\n#define NAN_D (-__builtin_nan("7"))\n#define NEG_ZERO -0.0\n'
        "#define TINY 1e-45f\n#define LOW (-9223372036854775807ll - 1)\n#define HIGH 0xffffffffffffffffull\n"
        "extern int x;\n#define ADDRESS ((long)&x)\n#define MEMBERS int a; int b\n#define AFTER 1\n"
    )
    names = "ALL ZEROS NAN_F SNAN_F NAN_D NEG_ZERO TINY LOW HIGH ADDRESS MEMBERS AFTER"
    found, rejected = values(tmp_path, header, names)
    assert found == {
        "ALL": ("string", bytes(range(256))),
        "ZEROS": ("string", b"\0\0"),
        "NAN_F": ("f32", 0x7FC00042),
        "SNAN_F": ("f32", 0x7F801234),
        "NAN_D": ("f64", 0xFFF8000000000007),
        "NEG_ZERO": ("f64", 1 << 63),
        "TINY": ("f32", 1),
        "LOW": ("i64", -(2**63)),
        "HIGH": ("u64", 2**64 - 1),
        "AFTER": ("i32", 1),
    }
    assert sorted(rejected) == ["ADDRESS", "MEMBERS"]


@pytest.mark.parametrize("macro", ["static", "_Bool int", "_Generic(...)", "__builtin_bit_cast(a, b)"])
def test_the_header_cannot_change_how_constants_are_read(macro, tmp_path):
    found, _ = values(tmp_path, f"#define {macro}\n#define N 5\n#define D 5.0\n", "N D")
    assert found == {"N": ("i32", 5), "D": ("f64", 0x4014000000000000)}


@pytest.mark.skipif(sys.platform == "darwin", reason="Apple's IR marks such a name, so it forges nothing")
def test_a_header_cannot_forge_a_value(tmp_path):
    forged = 'unsigned long long x __asm__("bindgen_constants.bindgen_v0") __attribute__((used)) = 99;'
    with pytest.raises(Failure):
        values(tmp_path, f"static {forged}\n#define N 5\n", "N")


@pytest.mark.parametrize("asm", [r"a\"b", r"c\nd", "e$f", "k l"])
def test_a_symbol_that_blood_cannot_write_is_left_out(asm, tmp_path):
    (tmp_path / "s.h").write_text(f'void odd(void) __asm__("{asm}");\nvoid fine(void);\n')
    code, out, _ = cli("generate", "s.h", "--name", "s", "-o", "out", cwd=tmp_path)
    assert (code, out["functions"], out["skipped"]) == (0, 1, {"function": 1}), out


@pytest.mark.skipif(sys.platform == "win32", reason="NTFS forbids quotes and newlines in file names")
@pytest.mark.parametrize("header, include", [('q"r.h', []), ("q\nr.h", []), ("v.h", ["--include", 'q"r.h'])])
def test_a_path_that_would_include_another_file_is_refused(header, include, tmp_path):
    for name in ("q", "v.h", 'q"r.h', "q\nr.h"):
        (tmp_path / name).write_text("#define ONE 1\n")
    code, out, _ = cli("generate", header, *include, "--name", "q", "-o", "out", cwd=tmp_path)
    assert (code, out["error"]) == (2, "unusable header path"), out


def test_lib_is_escaped(tmp_path):
    (tmp_path / "l.h").write_text("int puts(const char *s);\n")
    lib = 'z"], c_sources: ["evil.c'
    code, out, _ = cli("generate", "l.h", "--name", "l", "--lib", lib, "-o", "out", cwd=tmp_path)
    assert code == 0, out
    assert r'libs: ["z\"], c_sources: [\"evil.c"]' in (tmp_path / "out/package.blood").read_text()


@needs_blood
@pytest.mark.parametrize(
    "header, option, value",
    [
        ("#define ONE 1\nint f(void);\n", "allow", ["nothing*"]),
        ("#ifndef HIDE\nstruct S { int a; long b; };\n#endif\ntypedef struct S S;\n", "define", ["HIDE"]),
    ],
    ids=["nothing to compare", "a struct that became opaque"],
)
def test_verify_does_not_pass_what_it_did_not_compare(header, option, value, tmp_path):
    generated(header, tmp_path)
    report = tmp_path / "out/report.json"
    changed = json.loads(report.read_text())
    changed["options"][option] = value
    report.write_text(json.dumps(changed))
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert (code, out["error"]) == (1, "the package is not what generate writes"), out


@pytest.mark.skipif(sys.platform == "win32", reason="Windows does not execute #!/bin/sh stubs from PATH")
def test_clang_that_hangs_is_stopped(tmp_path, monkeypatch, capsys):
    (tmp_path / "clang").write_text("#!/bin/sh\nexec sleep 5\n")
    (tmp_path / "clang").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setattr(probes, "TIMEOUT", 0.2, raising=False)
    with pytest.raises(subprocess.TimeoutExpired):
        probes.compile_c("int x;\n", "-S")
    (tmp_path / "a.h").write_text("int x;\n")
    with pytest.raises(SystemExit):
        main(["generate", str(tmp_path / "a.h"), "--name", "a", "-o", str(tmp_path / "out")])
    assert json.loads(capsys.readouterr().out)["error"] == "timed out"


def test_errors_in_intrinsics_do_not_hide_those_of_the_header(tmp_path):
    # `Missing` stands for a type of the header; the pip libclang may also reject the intrinsics of a newer clang.
    (tmp_path / "n.h").write_text(
        "#include <stddef.h>\n#if __x86_64__\n#include <immintrin.h>\n#endif\nint f(Missing x);\n"
    )
    with pytest.raises(Failure) as e:
        Reader(str(tmp_path / "n.h"), [], [], [], [])
    assert len(e.value.details) == 1 and "Missing" in e.value.details[0]


def test_intrinsics_that_libclang_cannot_read_are_skipped(tmp_path):
    # The pip libclang cannot read the arm_neon.h of a newer clang, which SDL includes.
    (tmp_path / "n.h").write_text('#ifndef __ARM_NEON_H\n#error "arm_neon.h"\n#endif\nint f(void);\n')
    assert Reader(str(tmp_path / "n.h"), [], [], [], [])
