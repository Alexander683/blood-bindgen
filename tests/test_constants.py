"""Constants: C receives each one from Blood and compares it, and `verify` rejects a changed one."""

import json
import sys
import threading

import pytest
from test_cli import blood_test, cli, edit, needs_blood

from blood_bindgen import probes

HEADER = r"""
typedef unsigned char byte;
typedef short half;
#define RATIO 0.1
#define RATIO_F 0.1f
#define NAN_F __builtin_nanf("0x42")
#define TEXT "q\" \\ $x ${y}\n\tñ 😀\0z"
#define LETTER 'z'
#define BYTE ((byte)200)
#define HALF ((half)-2)
int same(double ratio, float ratio_f, float nan, const char *text, int letter, byte b, half h);
"""

SOURCE = r"""
#include <string.h>
#include "values.h"
int same(double ratio, float ratio_f, float nan, const char *text, int letter, byte b, half h) {
    float expected = NAN_F;
    return ratio == RATIO && ratio_f == RATIO_F && !memcmp(&nan, &expected, sizeof nan)
        && !memcmp(text, TEXT, sizeof TEXT) && letter == LETTER && b == BYTE && h == HALF;
}
"""

TESTS = """namespace values

test "C gets the same constants back" {
    provide { C } {
        let text: [u8] = TEXT
        let bytes: Vec<u8> = Vec.new()
        for b in text { bytes.push(b) }
        bytes.push(0u8)
        assert C.same(RATIO, RATIO_F, NAN_F, .Some(bytes), LETTER, BYTE, HALF) == 1
    }
}
"""


@pytest.fixture
def package(tmp_path):
    (tmp_path / "values.h").write_text(HEADER, encoding="utf-8")
    code, out, _ = cli("generate", "values.h", "--name", "values", "-o", "out", cwd=tmp_path)
    assert code == 0, out
    assert json.loads((tmp_path / "out/report.json").read_text(encoding="utf-8"))["skipped"] == []
    return tmp_path / "out"


@needs_blood
def test_c_receives_the_constants(package, tmp_path):
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out
    # `const char *` is a CStr, which needs an arena. A list of bytes reaches C as the same pointer.
    edit(package / "src/bindings.blood", "text: Option<std.ffi.CStr>", "@ptr text: Option<[u8]>")
    blood_test(package, "values", HEADER, SOURCE, TESTS)


@needs_blood
@pytest.mark.parametrize(
    "good, bad",
    [
        ("0x3fb999999999999a", "0x3fb999999999999b"),
        ("0x3dcccccd", "0x3dccccce"),
        ("0x7fc00042", "0x7fc00000"),
        ("$$x", "$$X"),
        (r"\0z", "z"),
        ("LETTER: i32 = 122", "LETTER: i32 = 121"),
        ("BYTE: u8", "BYTE: i32"),
        ("HALF: i16 = -2", "HALF: i16 = 2"),
        ("pub const RATIO: f64", "pub const OTHER: f64"),
    ],
    ids=["double", "float", "nan", "dollar", "nul", "char", "type", "sign", "missing"],
)
def test_verify_rejects_a_wrong_constant(good, bad, package, tmp_path):
    edit(package / "src/bindings.blood", good, bad)
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert (code, out["error"]) == (1, "constants differ from C"), out


@needs_blood
def test_constants_have_what_c_code_gets(tmp_path, monkeypatch):
    (tmp_path / "shadow.h").write_text(
        "enum { TWO = 1, HALF = 2, SELF = 3, GROUPED = 4, GONE = 5 };\n"
        "#define TWO 2\n#define HALF 0.5\n#define SELF SELF\n#define GROUPED (GROUPED)\n"
        "#define GONE 6\n#undef GONE\n#define DAY __DATE__\nenum : _Bool { NO, YES };\n"
    )
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "0")
    code, out, _ = cli("generate", "shadow.h", "--name", "shadow", "-o", "out", cwd=tmp_path)
    assert code == 0, out
    lines = (tmp_path / "out/src/bindings.blood").read_text(encoding="utf-8").splitlines()
    enum_ty = "i32" if sys.platform == "win32" else "u32"
    assert sorted(x for x in lines if x.startswith("pub const")) == [
        f"pub const GONE: {enum_ty} = 5",
        f"pub const GROUPED: {enum_ty} = 4",
        "pub const HALF: f64 = std.f64.from_bits(0x3fe0000000000000u64)",
        "pub const NO: bool = false",
        f"pub const SELF: {enum_ty} = 3",
        "pub const TWO: i32 = 2",
        "pub const YES: bool = true",
    ]
    assert "DAY" in (tmp_path / "out/report.json").read_text()
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out


@pytest.mark.parametrize("task", ["rejection reasons", "second reading"])
def test_clang_runs_at_the_same_time(task, tmp_path, monkeypatch):
    """Each run of clang reads the whole header: one after another, they are most of the time of a large one."""
    both = threading.Barrier(2, timeout=30)
    (tmp_path / "two.h").write_text('#define TYPE int\n#define NUMBER 1\n#define TEXT "x"\n')
    compiled, compiling = probes.compile_constants, probes.compiling

    def meet(run, waits, *args, **kwargs):
        if waits:
            both.wait()  # raises if the other run has to wait for this one to end
        return run(*args, **kwargs)

    if task == "rejection reasons":
        monkeypatch.setattr(probes, "compiling", lambda *a: meet(compiling, a[3] in first_tests, *a))
        first_tests = {test for _, test in probes.REASONS[:2]}
    else:  # the second NUMBER and the first STRING
        monkeypatch.setattr(
            probes,
            "compile_constants",
            lambda *a, **k: meet(compiled, (a[3] == "BINDGEN_STRING") != ("moved" in k), *a, **k),
        )
    values, rejected = probes.evaluate_constants(str(tmp_path / "two.h"), [], ["TYPE", "NUMBER", "TEXT"])
    assert [c.name for c in values] == ["NUMBER", "TEXT"] and rejected == {"TYPE": "type"}


def test_enumerators_have_the_values_of_clang(tmp_path, monkeypatch):
    """The pip libclang may be another version, and gave its own `__clang_patchlevel__`."""
    monkeypatch.setenv("SOURCE_DATE_EPOCH", "0")
    (tmp_path / "e.h").write_text("enum { PATCH = __clang_patchlevel__, SECOND = __TIME__[7] };\n")
    code, out, _ = cli("generate", "e.h", "--name", "e", "-o", "out", cwd=tmp_path)
    assert code == 0, out
    patch = probes.preprocess("__clang_patchlevel__\n", []).split()[-1]
    enum_ty = "i32" if sys.platform == "win32" else "u32"
    text = (tmp_path / "out/src/bindings.blood").read_text(encoding="utf-8")
    assert f"pub const PATCH: {enum_ty} = {patch}\n" in text
    skipped = json.loads((tmp_path / "out/report.json").read_text())["skipped"]
    assert skipped == [
        dict(name="SECOND", kind="enum", why="depends on where it is used", file=str(tmp_path / "e.h"), line=1)
    ]
