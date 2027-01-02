"""`check` compares Blood declarations that somebody wrote by hand with the C header."""

import json
import math
import pathlib
import subprocess
import sys

import pytest
from test_cli import cli, generated, needs_blood

from blood_bindgen import source, target
from blood_bindgen.check import check as compare

HEADERS = pathlib.Path(__file__).parent / "headers"
HEADER = HEADERS / "hand_written.h"

BINDINGS = """namespace hand

@repr(C) @derive(Copy)
pub struct Vector { x: f32, y: f32 }

@repr(C) @derive(Copy)
pub struct Rect { at: Vector, width: i32, height: i32, name: [u8; 8] }

@repr(transparent) @derive(Copy)
pub struct Window { priv raw: u64 }

pub extern service Hand {
    fn area(r: Rect) -> i32 = "area"
    fn grow(mut r: Rect, by: i32) = "grow"
    fn add(move a: Vector, move b: Vector) -> Vector = "add"
    fn sum(items: [f32]) -> f32 = "sum"
    fn open(title: std.ffi.CStr, mode: i32) -> Option<Window> = "window_open"
    fn close(w: Window) = "window_close"
    fn each(count: i32, done: std.ffi.CFn<fn(move Vector)>) = "each"
    fn ticks() -> std.ffi.CLong = "ticks"
}
"""


def check(tmp_path, bindings, header=HEADER, *args):
    (tmp_path / "hand.blood").write_text(bindings)
    code, out, _ = cli("check", header, tmp_path / "hand.blood", *args)
    return code, out


def names(entries):
    return [e.get("function") or e["struct"] for e in entries]


def test_correct_bindings(tmp_path):
    code, out = check(tmp_path, BINDINGS)
    assert (code, out["ok"], out["incorrect"], out["unchecked"]) == (0, True, [], []), out
    assert len(out["correct"]) == 10
    pairs = {e["struct"]: (e["c"], e["matched_by"]) for e in out["correct"] if "struct" in e}
    notes = {names([e])[0]: e["not_stated"] for e in out["correct"] if "not_stated" in e}
    assert notes == {f"Hand.{f}": ["Window does not say what struct window * points to"] for f in ("open", "close")}
    assert pairs == {"Vector": ("vec", "use in signatures"), "Rect": ("struct rect", "use in signatures")}


@pytest.mark.parametrize(
    "good, bad, broken",
    [
        ("by: i32", "by: i64", "Hand.grow"),
        ("by: i32", "by: u32", "Hand.grow"),
        ("by: i32", "by: f32", "Hand.grow"),
        ("by: i32)", "by: i32, extra: i32)", "Hand.grow"),
        ("fn area(r: Rect) -> i32", "fn area(r: Rect) -> bool", "Hand.area"),
        ("fn area(r: Rect)", "fn area(move r: Rect)", "Hand.area"),
        ("move a: Vector", "a: Vector", "Hand.add"),
        ("items: [f32]", "@ptr items: [f32]", "Hand.sum"),
        ("items: [f32]", "items: [f64]", "Hand.sum"),
        ("fn(move Vector)", "fn(i32)", "Hand.each"),
        ("ticks() -> std.ffi.CLong", "ticks() -> i64" if sys.platform == "win32" else "ticks() -> i32", "Hand.ticks"),
        ("x: f32, y: f32", "y: f32, x: f32", "Vector"),
        ("x: f32, y: f32", "x: f64, y: f32", "Vector"),
        ("width: i32, height: i32", "height: i32, width: i32", "Rect"),
        ("name: [u8; 8]", "name: [u8; 16]", "Rect"),
        ("name: [u8; 8]", "name: std.ffi.CStr", "Rect"),
    ],
)
def test_wrong_bindings(good, bad, broken, tmp_path):
    assert good in BINDINGS
    code, out = check(tmp_path, BINDINGS.replace(good, bad))
    assert code == 1 and not out["ok"], out
    assert broken in names(out["incorrect"]) and broken not in names(out["correct"]), out


@pytest.mark.parametrize(
    "good, bad, name, why",
    [
        ('= "ticks"', '= "tocks"', "Hand.ticks", "no function with the symbol tocks"),
        ("mut r: Rect", "r: Rect", "Hand.grow", "not const"),
        ("fn area(r: Rect)", "fn area(r: other.Thing)", "Hand.area", "not declared in the files given"),
        ("by: i32", "by: str", "Hand.grow", "cannot cross the C ABI"),
        ("fn grow(mut r: Rect, by: i32)", "fn grow(mut r: Rect, by: (i32) -> i32)", "Hand.grow", "closure"),
        ("@repr(C) @derive(Copy)\npub struct Vector", "pub struct Vector", "Vector", "not @repr(C)"),
    ],
)
def test_what_cannot_be_compared_is_not_correct(good, bad, name, why, tmp_path):
    assert good in BINDINGS
    _, out = check(tmp_path, BINDINGS.replace(good, bad))
    assert name not in names(out["correct"]), out
    reasons = {e.get("function") or e["struct"]: e["why"] for e in out["unchecked"]}
    assert why in reasons[name], out


def test_an_attribute_does_not_reach_the_next_declaration(tmp_path):
    text = BINDINGS.replace("@repr(C) @derive(Copy)\npub struct Vector", "@repr(C)\nenum E { A }\npub struct Vector")
    _, out = check(tmp_path, text)
    assert "Vector" not in names(out["correct"])


def test_struct_pairs_can_be_chosen(tmp_path):
    lone = "@repr(C) pub struct Thing { a: f32, b: f32 }"
    _, out = check(tmp_path, lone)
    assert names(out["unchecked"]) == ["Thing"] and "--struct" in out["unchecked"][0]["why"]
    code, out = check(tmp_path, lone, HEADER, "--struct", "Thing=vec")
    assert code == 0 and out["correct"][0]["matched_by"] == "--struct", out


def test_struct_pair_identifies_the_missing_side(tmp_path):
    for pair, side, suggestion in [("Vectr=vec", "Blood", "Vector"), ("Vector=vecc", "C", "vec")]:
        code, out = check(tmp_path, BINDINGS, HEADER, "--struct", pair)
        assert code == 2
        assert f"unknown {side}" in out["details"][0]
        assert f"did you mean {suggestion}?" in out["details"][0]


def test_fail_on_unchecked_is_opt_in(tmp_path):
    lone = "@repr(C) pub struct Thing { a: f32, b: f32 }"
    code, out = check(tmp_path, lone)
    assert code == 0 and out["ok"] and out["unchecked"]
    code, strict = check(tmp_path, lone, HEADER, "--fail-on-unchecked")
    assert code == 1 and not strict["ok"] and strict["unchecked"] == out["unchecked"]
    code, matched = check(tmp_path, lone, HEADER, "--fail-on-unchecked", "--struct", "Thing=vec")
    assert code == 0 and matched["ok"] and not matched["unchecked"]


def test_usage_errors(tmp_path):
    for bindings, args, error in [
        ("fn f() {}", [], "nothing to check"),
        (BINDINGS, ["--struct", "Nothing=vec"], "unknown name in --struct"),
        (BINDINGS, ["--struct", "Vector"], "invalid --struct"),
        (BINDINGS, ["--struct", "Vector=vec", "--struct", "Vector=struct rect"], "duplicate --struct"),
        (BINDINGS, [tmp_path / "missing.blood"], "bindings not found"),
        ("extern service S {\n    @c_symbol(f) fn f()\n}\n", [], "could not read the Blood file"),
    ]:
        code, out = check(tmp_path, bindings, HEADER, *args)
        assert (code, out["error"]) == (2, error), out
    code, out = check(tmp_path, BINDINGS, HEADER, "--struct", "Vector=vec", "--struct", "Vector=struct rect")
    assert (code, out["error"], out["fix"], out["details"]) == (
        2,
        "duplicate --struct",
        "pair each Blood type with one C type",
        ["Vector"],
    ), out


@pytest.mark.parametrize("header", sorted(HEADERS.glob("*.h")), ids=lambda p: p.stem)
def test_generated_bindings_are_never_incorrect(header, tmp_path):
    if sys.platform == "win32" and header.stem in ("own_size_types", "packed_struct", "wrapped_in_other_registers"):
        pytest.skip("header assumes 64-bit long (LP64)")
    code, _, _ = cli("generate", header, "--name", "case", "-o", tmp_path)
    assert code == 0
    command = [sys.executable, "-m", "blood_bindgen", "check", header, tmp_path / "src/bindings.blood"]
    out = json.loads(subprocess.run(command, capture_output=True, text=True).stdout)
    if out.get("error") == "nothing to check":
        return
    assert out["incorrect"] == [], out
    if header.stem not in ("parameter_names", "top_level_clashes"):  # names that no reader could pair
        assert out["unchecked"] == [], out


HANDLE = "@repr(transparent) pub struct H { priv raw: u64 }\n"
BARE = "@repr(transparent) pub struct Bare { pub raw: u64 }\n"
CFN = "std.ffi.CFn<fn({})>"
OPAQUE = "@repr(C) pub struct O { priv opaque: u8 }\n"
ALIGNED = "__attribute__((aligned(16)))"


def one(declaration):
    return f"extern service S {{\n    {declaration}\n}}\n"


def struct(name, fields, layout="C"):
    return f"@repr({layout}) pub struct {name} {{ {fields} }}\n"


def judge(tmp_path, c, blood, *args):
    """{name: (list, reason)} of every entry in the report."""
    (tmp_path / "case.h").write_text("#include <stddef.h>\n#include <stdint.h>\n" + c)
    _, out = check(tmp_path, blood, tmp_path / "case.h", *args)
    assert "error" not in out, out
    return {
        e.get("function") or e["struct"]: (kind, str(e.get("differences") or e.get("why") or ""))
        for kind in ("correct", "incorrect", "unchecked")
        for e in out[kind]
    }


@pytest.mark.parametrize(
    "c, blood, name, kind",
    [
        ("void f(double x);", HANDLE + one("fn f(x: H)"), "S.f", "incorrect"),
        ("void f(float x);", HANDLE + one("fn f(x: H)"), "S.f", "incorrect"),
        ("typedef struct { uint64_t v; } t; void f(t x);", HANDLE + one("fn f(x: H)"), "S.f", "unchecked"),
        ("enum e : uint64_t { A }; void f(enum e x);", HANDLE + one("fn f(x: H)"), "S.f", "correct"),
        (
            "typedef struct { int x, y; } s; void f(s (*cb)(void));",
            one(f"fn f(cb: {CFN.format('')[:-1]} -> i32>)"),
            "S.f",
            "incorrect",
        ),
        ("void f(int *x);", one("fn f(mut x: Option<i32>)"), "S.f", "unchecked"),
        ("void f(int x);", one("fn f(move x: i32)"), "S.f", "unchecked"),
        (
            "struct s { int x; }; void f(struct s v);",
            struct("s", "x: i32") + one("fn f(move v: Option<s>)"),
            "S.f",
            "unchecked",
        ),
        ("const int *f(void);", one("fn f() -> std.ffi.MutPtr<i32>"), "S.f", "unchecked"),
        ("void f(void (*cb)(const int *));", one(f"fn f(cb: {CFN.format('std.ffi.MutPtr<i32>')})"), "S.f", "unchecked"),
        ("void f(int *x);", one("fn f(x: std.ffi.Ptr<i32>)"), "S.f", "unchecked"),
        ("void f(const int *x);", one("fn f(x: std.ffi.MutPtr<i32>)"), "S.f", "correct"),
        ("void f(void (*cb)(void));", one("fn f(cb: i64)"), "S.f", "unchecked"),
        ("struct s { int x; }; void f(struct s *p);", one("fn f(@ptr mut p: [u8])"), "S.f", "unchecked"),
        (
            "void f(const void *p);",
            struct("w", "v: u32") + one("fn f(mut p: w)"),
            "S.f",
            "correct",
        ),  # your own struct where C takes void *
        ("void f(unsigned *p);", struct("w", "v: u32") + one("fn f(mut p: w)"), "S.f", "unchecked"),
        ("void f(long long *p);", struct("w", "v: u32") + one("fn f(mut p: w)"), "S.f", "incorrect"),
        ("void f(void (*cb)(void));", one("fn f(cb: std.ffi.Ptr<()>)"), "S.f", "correct"),
        ("void f(void g(void));", one("fn f(g: std.ffi.CFn)"), "S.f", "incorrect"),
        ("void f(void g(void));", one("fn f(g: std.ffi.CFn<i32>)"), "S.f", "incorrect"),
        ("void f(void (*cb)());", one(f"fn f(cb: {CFN.format('')})"), "S.f", "unchecked"),
        ("void f(void cb());", one(f"fn f(cb: {CFN.format('i32')})"), "S.f", "unchecked"),
        ("void f(void *cb);", one(f"fn f(cb: {CFN.format('')})"), "S.f", "unchecked"),
        ("void f(void *s);", one("fn f(s: std.ffi.CStr)"), "S.f", "unchecked"),
        ("void f(const char **p);", one("fn f(p: std.ffi.Ptr<std.ffi.CStr>)"), "S.f", "incorrect"),
        ("void f(const char **p, size_t n);", one("fn f(p: [std.ffi.CStr])"), "S.f", "incorrect"),
        ("void f(const char **p);", one("fn f(mut p: std.ffi.CStr)"), "S.f", "correct"),
        (
            "enum e { A, MAX = 0xFFFFFFFFu }; void f(enum e x);",
            one("fn f(x: i32)"),
            "S.f",
            "correct" if sys.platform == "win32" else "incorrect",
        ),
        ("enum __attribute__((packed)) e { A, B = 200 }; void f(enum e x);", one("fn f(x: i8)"), "S.f", "incorrect"),
        (
            "enum __attribute__((packed)) e { A, B = 200 }; void f(enum e x);",
            one("fn f(x: i32)" if sys.platform == "win32" else "fn f(x: u8)"),
            "S.f",
            "correct",
        ),
        (
            f"__attribute__(({'sysv_abi' if sys.platform == 'win32' else 'ms_abi'})) void f(int x);",
            one("fn f(x: i32)"),
            "S.f",
            "unchecked",
        ),
        (
            "struct s { int x; }; void f(const struct s a[]);",
            struct("s", "x: i32") + one("fn f(a: s)"),
            "S.f",
            "correct",
        ),
        (
            "struct s { int x; }; void f(struct s a[2]);",
            struct("s", "x: i32") + one("fn f(mut a: s)"),
            "S.f",
            "incorrect",
        ),
        (
            "struct in { int a; int b; }; struct out { struct in in; };",
            struct("inn", "b: i32, a: i32") + struct("out", "in: inn"),
            "out",
            "incorrect",
        ),
        (
            "struct v { float x, y; }; struct r { struct v at; };",
            struct("r", "y: f32, x: f32"),
            "r",
            "incorrect",
        ),
        ("struct s { int foo_bar; int foobar; };", struct("s", "foo_bar: i32, foobar: i32"), "s", "correct"),
        (
            "struct in { int a; char b; }; struct o { struct in i[2]; struct in j; };",
            struct("in", "a: i32, b: i8") + struct("o", "j: in, i: [in; 2]"),
            "o",
            "incorrect",
        ),
        (
            "struct s { union { unsigned in; unsigned input; }; union { unsigned out; unsigned output; }; };",
            struct("a", "in: u32, input: u32", "C, union")
            + struct("b", "out: u32, output: u32", "C, union")
            + struct("s", "x: b, y: a"),
            "s",
            "incorrect",
        ),
        (
            "struct a; struct b; void f(struct a *x, struct b *y);",
            struct("a", "priv opaque: u8")
            + struct("b", "priv opaque: u8")
            + one("fn f(x: std.ffi.MutPtr<b>, y: std.ffi.MutPtr<a>)"),
            "S.f",
            "unchecked",
        ),
        ("struct s { int foo_bar; int foobar; };", struct("s", "foobar: i32, foo_bar: i32"), "s", "incorrect"),
        ("struct BufferSize { int w, h; };", struct("Size", "a: i32, b: i32"), "Size", "unchecked"),
        ("struct lib_color { int r, g; };", struct("color", "r: i32, g: i32"), "color", "correct"),
        ("struct FooBar { int a; }; struct foo_bar { float b; };", struct("foobar", "b: f32"), "foobar", "unchecked"),
        ("struct s { int x; };", "@repr(C)\n@inline\npub struct s { x: f32 }", "s", "incorrect"),
        ("struct s { int x; };", struct("s", "x: f32", "C, nopad"), "s", "incorrect"),
        ("struct s { int x; };", "@repr(C)\n@align(16)\npub struct s { x: i32 }", "s", "incorrect"),
        ("struct s { int x; };", "@repr(C) @align(2) struct s { x: i32 }", "s", "correct"),
        (f"struct s {{ int x; }} {ALIGNED};", "@repr(C) @align(8) struct s { x: i32 }", "s", "incorrect"),
        (f"struct s {{ int x; }} {ALIGNED};", "@repr(C) @align(16) struct s { x: i32 }", "s", "correct"),
        (f"struct s {{ int x; }} {ALIGNED};", "@align(16) @repr(C) struct s { x: f32 }", "s", "incorrect"),
        (f"struct s {{ int x[4]; }} {ALIGNED};", "@repr(C) struct s { x: [i32; 4] }", "s", "incorrect"),
        (f"struct s {{ int x; }} {ALIGNED};", "@repr(C) @align(N) struct s { x: i32 }", "s", "unchecked"),
        (f"struct s {{ int x; }} {ALIGNED};", "@repr(C) @align(12) struct s { x: i32 }", "s", "unchecked"),
        (
            f"struct s {{ int x; }} {ALIGNED}; struct o {{ int a; struct s b; }};",
            "@repr(C) @align(16) struct s { x: i32 }\n@repr(C) struct o { a: i32, b: s }",
            "o",
            "correct",
        ),
        (  # the registers of an aligned struct are not compared
            f"struct s {{ int x; }} {ALIGNED}; void f(struct s v);",
            "@repr(C) @align(16) struct s { x: i32 }\n" + one("fn f(move v: s)"),
            "S.f",
            "unchecked",
        ),
        (
            f"struct s {{ int x; }} {ALIGNED}; void f(struct s *v);",
            "@repr(C) @align(16) struct s { x: i32 }\n" + one("fn f(mut v: s)"),
            "S.f",
            "correct",
        ),
        (
            f"typedef {'unsigned' if target.apple() else 'unsigned long'} nfds_t; int f(nfds_t n);",
            one("fn f(n: std.ffi.CNfds) -> i32"),
            "S.f",
            "correct",
        ),
        ("int f(unsigned short n);", one("fn f(n: std.ffi.CNfds) -> i32"), "S.f", "incorrect"),
        ("void f(int x);", one("fn f(x: other.i32)"), "S.f", "unchecked"),
        ("void f(int *x);", one("fn f(mut x: other.Option<i32>)"), "S.f", "unchecked"),
        ("void f(void);", "const c: char = '\"'\n" + one('fn f() = "f"') + 'const d: str = "x"', "S.f", "correct"),
        (
            "void f(int x);",
            f'@target(os: "{"linux" if sys.platform == "win32" else "windows"}")\n'
            + one("fn f(x: f32)")
            + one("fn f(x: i32)"),
            "S.f",
            "correct",
        ),
        ("struct s { int *p; };", struct("s", "p: u64"), "s", "correct"),
        ("void f(int fds[2]);", one("fn f(mut fds: i32)"), "S.f", "incorrect"),
        ("struct s { int pw_uid, pw_gid; };", struct("s", "gid: i32, uid: i32"), "s", "incorrect"),
        (
            "struct v { float x, y; }; struct c { struct v offset, target; };",
            struct("v", "y: f32, x: f32") + struct("c", "off: v, tgt: v"),
            "c",
            "incorrect",
        ),
        ("struct s { char len; char name[3]; };", struct("s", "len: [i8; 3], name: i8"), "s", "incorrect"),
        (
            "struct s { int a, __pad0, b, __pad1; };",
            struct("s", "a: i32, pad1: i32, b: i32, pad2: i32"),
            "s",
            "correct",
        ),
        ("void f(int w, int h);", one("fn f(h: i32, w: i32)"), "S.f", "unchecked"),
        ("void f(int *dest, const int *src);", one("fn f(src: u64, dest: u64)"), "S.f", "unchecked"),
        ("void f(int w, int h); void f(int, int);", one("fn f(h: i32, w: i32)"), "S.f", "unchecked"),
        (
            "typedef struct { int x; } P; typedef struct { float x; } FP; void f(const P *p);",
            struct("FP", "x: i32") + one("fn f(p: FP)"),
            "FP",
            "incorrect",
        ),
        ("union u { long long a; char c[16]; };", struct("u", "data: [u64; 2]"), "u", "unchecked"),
        (
            "struct __attribute__((packed)) e { int a; int b; };",
            struct("e", "a: i32, b: i32"),
            "e",
            "unchecked",
        ),
        (
            "struct sa { short family; char data[14]; }; struct sa_in { short family; short port[7]; };"
            "void f(const struct sa *a);",
            struct("SaIn", "family: i16, port: [i16; 7]") + one("fn f(a: SaIn)"),
            "S.f",
            "unchecked",
        ),
        (
            "struct a; struct b; void f(struct a *p); void g(struct b *p);",
            HANDLE + one("fn f(p: H)\n fn g(p: H)"),
            "S.f",
            "unchecked",
        ),
        (
            "struct c { char r, g; }; struct o { struct c fg, bg; };",
            struct("c", "red: i8, green: i8") + struct("o", "bg: c, fg: c"),
            "o",
            "incorrect",
        ),
        (
            "struct v { int x, y; }; struct o { struct v lo, hi; };",
            struct("o", "hi: [i32; 2], lo: [i32; 2]"),
            "o",
            "incorrect",
        ),
        ("struct s { float m[3]; };", struct("s", "m1: f32, m2: f32, m3: f32"), "s", "correct"),
        ("__attribute__((swiftcall)) void f(float x);", one("fn f(x: f32)"), "S.f", "unchecked"),
        (
            f"struct s {{ void (__attribute__(({'sysv_abi' if sys.platform == 'win32' else 'ms_abi'})) *cb)(int); }};",
            struct("s", f"cb: {CFN.format('i32')}"),
            "s",
            "unchecked",
        ),
        ("int *f(void);", one('@c_symbol("f") fn f() -> std.ffi.MutPtr<i32>'), "S.f", "unchecked"),
        ("void f(float x); void g(int x);", one('fn f(x: f32) = r"g"'), "S.f", "incorrect"),
        ("struct s { long long x; };", struct("COff", "a: i32") + struct("s", "x: COff"), "s", "incorrect"),
        ("struct a; struct b; void f(struct a *p);", HANDLE.replace("H", "b") + one("fn f(p: b)"), "S.f", "unchecked"),
        ("struct s { int x; };", struct("lib.s", "x: f32"), "s", "incorrect"),
        ("void f(void *p);", HANDLE + one("fn f(mut p: H)"), "S.f", "unchecked"),
        (
            "struct iovec { void *iov_base; unsigned long long iov_len; };\nvoid f(const struct iovec *v);"
            if sys.platform == "win32"
            else "#include <sys/uio.h>\nvoid f(const struct iovec *v);",
            one("fn f(@ptr v: [[u8]])"),
            "S.f",
            "unchecked",
        ),
        (
            "typedef union { int *a; float *b; } u __attribute__((transparent_union)); void f(u x);",
            one("fn f(x: std.ffi.MutPtr<i32>)"),
            "S.f",
            "unchecked",
        ),
        ("void f(int x);", "@indirect " + one("fn f(x: f32)"), "S.f", "unchecked"),
        (
            "void f(int x);",
            f'@target(os: "{"linux" if sys.platform == "win32" else "windows"}") priv shareable '
            + one("fn f(x: f32)")
            + one("fn f(x: i32)"),
            "S.f",
            "correct",
        ),
        (
            "enum e; void f(enum e x);",
            one("fn f(x: i32)"),
            "S.f",
            "correct" if sys.platform == "win32" else "unchecked",
        ),
        ("void f(_Float16 x);", one("fn f(x: f32)"), "S.f", "unchecked"),
        ("void f(void);", 'const A: str = "\nextern service X { fn f(x: f32) }\n"\n' + one("fn f()"), "S.f", "correct"),
        ("void f(void);", one("fn f()").replace("S {", "std.r#test.S {"), "std.r#test.S.f", "correct"),
        ("struct s { int x; };", "const N: usize = 1\n" + struct("s", "x: [i32; N]"), "s", "unchecked"),
        ("union u { int i; float f; };", struct("u", "i: i32, f: f32", "C, union"), "u", "correct"),
        ("union u { int i; float f; };", struct("u", "i: i32, f: i32", "C, union"), "u", "incorrect"),
        ("union u { int i; float f; };", struct("u", "f: f32, i: i32", "C, union"), "u", "unchecked"),
        ("union u { int i; float f; };", struct("u", "i: i32", "C, union"), "u", "unchecked"),
        ("union u { int i; float f; };", struct("u", "i: i32, f: f32"), "u", "incorrect"),
        ("struct u { int i; };", struct("u", "i: i32", "C, union"), "u", "incorrect"),
        (
            "struct s { int k; union { int i; float f; } v; };",
            struct("v", "i: i32, f: i32", "C, union") + struct("s", "k: i32, v: v"),
            "s",
            "incorrect",
        ),
        (
            "struct t { char c[12]; }; union u { double d; struct t t; }; void f(union u x);",
            struct("t", "c: [u8; 12]") + struct("u", "d: f64, t: t", "C, union") + one("fn f(move x: u)"),
            "S.f",
            "correct",
        ),
        ("struct s { unsigned a : 3; };", struct("s", "a: u32"), "s", "unchecked"),
        (  # a name that C has in full wins over the same name without its prefix
            "struct t { int st_mode, st_uid; }; struct s { int mode, uid; struct t stat; };",
            struct("t", "st_mode: i32, st_uid: i32") + struct("s", "mode: i32, uid: i32, stat: t"),
            "s",
            "correct",
        ),
        (  # two arrays that trade lengths
            "struct s { char nonce[12]; char pad[8]; };",
            struct("s", "nonce: [i8; 8], pad: [i8; 12]"),
            "s",
            "incorrect",
        ),
        (  # a shorter array, further on
            "struct s { int x[3]; int y[3]; };",
            struct("s", "x: [i32; 3], q: i32, y: [i32; 2]"),
            "s",
            "incorrect",
        ),
        (  # members of a flattened struct in another order
            "struct in { int g, y, len; }; struct s { struct in y; };",
            struct("s", "y_g: i32, y_y: i32, y: i32"),
            "s",
            "incorrect",
        ),
        (  # crossed members that are written flat
            "struct v { int x; }; struct s { struct v hi, lo; };",
            struct("s", "lo_x: i32, hi_x: i32"),
            "s",
            "incorrect",
        ),
        (  # defaults, with and without commas
            "struct v { float x, y; }; struct s { struct v at; unsigned char a, b; int n; };",
            struct("v", "x: f32 = 0.0\n y: f32 = -1.5")
            + struct("s", "at: v = v { x: 1.0, y: f(2, 3) }, a: u8 = 255\n pub b: u8 = 1 + 2\n n: i32 = 7"),
            "s",
            "correct",
        ),
        ("struct s { int a; float b; };", struct("s", "a: i32 = 1\n b: i32 = 2"), "s", "incorrect"),
        (  # these names look like padding, but they are values
            "struct s { int padding_left, padding_right; };",
            struct("s", "padding_right: i32, padding_left: i32"),
            "s",
            "incorrect",
        ),
        ("struct s { int pad1, x, pad2; };", struct("s", "pad2: i32, x: i32, pad1: i32"), "s", "correct"),
        ("struct s { char v[16]; };", struct("s", "v: [u8; 1_6]"), "s", "correct"),
        ("void f(int x);", "namespace other\n" + one("fn f(x: other.i32)"), "S.f", "unchecked"),
        ("void f(int x);", '@target(arch: "x86_64")\n' + one("fn f(x: f32)"), "S.f", "incorrect"),
        ("void f(void);", 'const A: str = "\\" extern service X {"\n' + one("fn f()"), "S.f", "correct"),
        ("struct s { int *p; };", struct("s", "p: Option<std.ffi.MutPtr<i32>>"), "s", "incorrect"),  # 16 bytes in Blood
        ("struct s { int n; int v[]; };", struct("s", "n: i32"), "s", "unchecked"),
        ("struct s { int k; union { int i; float f; } v; };", struct("s", "k: i32, v: i32"), "s", "unchecked"),
        ("struct s { signed char v[4]; };", struct("s", "v: [u8; 4]"), "s", "incorrect"),
        ("struct s { int x; };", struct("s<T>", "x: i32"), "s", "unchecked"),
        ("struct s { int x; };", "@repr(C) pub(crate) struct s { x: i32 }", "s", "correct"),
        ("struct s { int x; };", struct("s", "x: f32") + struct("s", "x: i32"), "s", "unchecked"),
        ("struct __attribute__((packed)) e { int a, b; };", struct("e", "b: i32, a: i32"), "e", "incorrect"),
        ("union u { int a : 3; int b; };", struct("u", "a: i32, b: i32", "C, union"), "u", "unchecked"),
        ("union u { double d; char c[8]; };", struct("u", "d: f64, c: [u8; 4]", "C, union"), "u", "incorrect"),
        ("struct s { char c; };", struct("s", "c: i8"), "s", "correct"),  # a plain `char` has no sign of its own
        ("struct s { char c; };", struct("s", "c: u8"), "s", "correct"),
        ("struct s { int n; };", "@repr(i32) enum E { A, B }\n" + struct("s", "n: E"), "s", "unchecked"),
        (  # `pads` is a new name for `npads`: the pointer has another type
            "struct s { short naxes, npads; const char *pads; };",
            struct("s", "axes: i16, pads: i16, pointers: u64"),
            "s",
            "unchecked",
        ),
        (  # Blood calls two fields `flags`, and one of them is that of C
            "struct a { int kind, heap; }; struct b { int size, flags; }; struct s { struct a a[2]; struct b b[2]; };",
            struct("a", "flags: i32, heap: i32")
            + struct("b", "size: i32, flags: i32")
            + struct("s", "a: [a; 2], b: [b; 2]"),
            "s",
            "correct",
        ),
        (  # two in a row, as for `poll`
            "struct fd { int fd; short events, got; }; int f(struct fd *p, unsigned long long n);",
            struct("Pair", "a: i32, a_events: i16, a_got: i16, b: i32, b_events: i16, b_got: i16")
            + one("fn f(mut p: Pair, n: u64) -> i32"),
            "S.f",
            "unchecked",
        ),
        (
            "struct fd { int fd; short events, got; }; int f(struct fd *p, unsigned long long n);",
            struct("Pair", "a: i32, a_events: i16, a_got: i16, b: i32, b_events: i32")
            + one("fn f(mut p: Pair, n: u64) -> i32"),
            "S.f",
            "incorrect",
        ),
        (  # a transparent union, as `connect` takes with _GNU_SOURCE
            "typedef union { const int *a; const float *b; } u __attribute__((transparent_union)); void f(u x);",
            one("fn f(@ptr x: [u8])"),
            "S.f",
            "unchecked",
        ),
        (  # the names of the pointers tell the handles apart
            "typedef struct one *a; typedef struct two *b; void f(a x);",
            HANDLE.replace("H", "b") + one("fn f(x: b)"),
            "S.f",
            "unchecked",
        ),
    ],
)
def test_verdict(c, blood, name, kind, tmp_path):
    report = judge(tmp_path, c, blood)
    assert report[name][0] == kind, report


FUNCTIONS = [
    ("void f(double (*x)[2]);", "fn f(x: Option<MutPtr<[f64; 2]>>)", "correct"),
    ("void f(double (*x)[2]);", "fn f(x: MutPtr<[f64; 3]>)", "incorrect"),
    ("void f(double (*x)[2]);", "fn f(x: MutPtr<[f32; 2]>)", "incorrect"),
    ("void f(int (*x)[3][4]);", "fn f(x: MutPtr<[[i32; 4]; 3]>)", "correct"),
    ("void f(int (*x)[3][4]);", "fn f(x: MutPtr<[[i32; 3]; 4]>)", "incorrect"),
    ("const double (*f(void))[2];", "fn f() -> Option<Ptr<[f64; 2]>>", "correct"),
    ("const double (*f(void))[2];", "fn f() -> Option<MutPtr<[f64; 2]>>", "unchecked"),  # it could write
    ("void f(double (*x)[2]);", "fn f(x: Ptr<[f64; 2]>)", "unchecked"),  # C could write
    ("void f(double (*x)[2]);", "fn f(x: MutPtr<f64>)", "unchecked"),
    ("struct one { unsigned n; }; struct one f(struct one x);", "fn f(x: u32) -> u32", "correct"),
    ("struct one1 { float n; }; void f(struct one1 x);", "fn f(x: i32)", "incorrect"),
    ("struct one2 { unsigned n; }; void f(struct one2 x);", "fn f(x: u64)", "incorrect"),
    ("long double f(void);", "fn f()", "incorrect"),
    ("typedef void (*any)(void); void f(any cb);", "fn f(cb: std.ffi.CFn<fn(i32) -> i32>)", "unchecked"),
    ("int f(const char *p, int n, ...);", "fn f(p: std.ffi.CStr, n: i32, ...mode: u32) -> i32", "correct"),
    ("int f(const char *p, int n, ...);", "fn f(p: std.ffi.CStr, n: i32, ... a: i64, b: f64) -> i32", "correct"),
    ("int f(const char *p, int n, ...);", "fn f(p: std.ffi.CStr, n: i32) -> i32", "correct"),
    ("int f(const char *p, int n, ...);", "fn f(p: std.ffi.CStr, ...n: i32) -> i32", "incorrect"),
    ("int f(const char *p, int n, ...);", "fn f(p: std.ffi.CStr, n: i64, ...mode: u32) -> i32", "incorrect"),
    ("int f(const char *p, int n);", "fn f(p: std.ffi.CStr, ...n: i32) -> i32", "incorrect"),
    ("void f(int n, ...);", "fn f(n: i32, ...x: f32)", "incorrect"),  # C promotes it
    ("void f(int n, ...);", "fn f(n: i32, ...x: i64, y: u8)", "incorrect"),
    ("void f(int n, ...);", "fn f(n: i32, ...x: bool)", "incorrect"),
    ("void f(int n, ...);", "fn f(n: i32, ...mut x: f32, mut y: bool, z: s)", "correct"),  # pointers
    ("void f(int n, ...);", "fn f(n: i32, ...@ptr x: [u8], @ptr mut y: [f32])", "correct"),
    ("void f(int n, ...);", "fn f(n: i32, ...mut x: H)", "correct"),
    ("void f(int n, ...);", "fn f(n: i32, ...x: H, y: Option<H>, move z: H)", "correct"),
    ("void f(int n, ...);", "fn f(n: i32, ...x: Bare)", "unchecked"),  # Blood refuses it
    ("void f(int n, ...);", "fn f(n: i32, ...x: Option<Bare>)", "unchecked"),
    # In an Option, Blood passes the address of a handle, unless its field is `priv`.
    ("void f(struct opaque *p);", "fn f(p: Bare)", "correct"),
    ("void f(struct opaque *p);", "fn f(p: Option<H>)", "correct"),
    ("void f(struct opaque *p);", "fn f(p: Option<Bare>)", "incorrect"),
    ("void f(void *p);", "fn f(p: Option<Bare>)", "unchecked"),
    ("void f(struct opaque **p);", "fn f(mut p: Option<Bare>)", "correct"),
    ("struct opaque *f(void);", "fn f() -> Option<Bare>", "incorrect"),
    ("void f(void (*cb)(struct opaque *));", "fn f(cb: std.ffi.CFn<fn(Option<Bare>)>)", "incorrect"),
    ("void f(int n, ...);", "fn f(n: i32, ...x: [u8])", "unchecked"),  # Blood refuses these when they are called
    ("void f(int n, ...);", "fn f(n: i32, ...move x: s)", "unchecked"),
    ("void f(int n, ...);", "fn f(n: i32, ...mut x: Option<i32>)", "unchecked"),
    ("void f(int n, ...);", "fn f(n: i32, ...x: Missing)", "unchecked"),
    ("void f(int n, ...);", "fn f(n: i32, ...@ptr x: [std.ffi.CStr])", "unchecked"),
    ("void f(int x);", '@objc("openURL:") fn f(o: u64, url: u64) -> bool', "unchecked"),  # not the C function `f`
    ("int f(void);", "fn f()", "correct"),  # it ignores the result
    ("struct big { long v[4]; }; struct big f(void);", "fn f()", "incorrect"),  # C writes this one through a pointer
    (  # the length is missing, and the closure does not hide it
        "void f(const float *v, size_t n, int rate, void (*cb)(int, void *), void *ctx);",
        "fn f(@ptr v: [f32], rate: i32, cb: (i32, std.ffi.Ctx) -> (), ctx: std.ffi.Ctx)",
        "incorrect",
    ),
    (
        "void f(const float *v, size_t n, int rate, void (*cb)(int, void *), void *ctx);",
        "fn f(v: [f32], rate: i32, cb: (i32, std.ffi.Ctx) -> (), ctx: std.ffi.Ctx)",
        "unchecked",
    ),
    ("void f(int x);", "fn f(x: std.ffi.CStr)", "incorrect"),
    ("void f(int x);", "fn f(x: std.ffi.Ptr<i32>)", "incorrect"),
    ("void f(int x);", "fn f(x: std.ffi.CFn<fn()>)", "incorrect"),
    ("void f(int x);", "fn f(x: ())", "unchecked"),
    ("void f(int x);", "fn f(@ptr x: i32)", "unchecked"),
    ("void f(int x);", "fn f(@ptr x: [i32])", "incorrect"),
    ("void f(int x);", "fn f(mut x: i32)", "incorrect"),
    ("void f(int x);", "@indirect fn f(x: i32)", "unchecked"),
    ("void f(int x);", "fn f(x: wrapper)", "unchecked"),
    ("void f(enum e x);", "fn f(x: f32)", "incorrect"),
    ("void f(struct s *p);", "fn f(p: std.ffi.MutPtr<i32>)", "incorrect"),
    ("void f(struct opaque *p);", "fn f(mut p: opaque)", "unchecked"),
    ("void f(const struct s *p);", "fn f(@ptr p: [std.ffi.CStr])", "incorrect"),
    ("void f(void *p);", "fn f(p: mine)", "unchecked"),
    ("void f(const void *p);", "fn f(@ptr p: [f32])", "unchecked"),
    ("void f(const void *p);", "fn f(p: std.ffi.Ptr<std.ffi.CStr>)", "unchecked"),
    ("void f(const void *p);", "fn f(p: std.ffi.Ptr<Missing>)", "unchecked"),
    ("void f(const void *p);", "fn f(p: std.ffi.Ptr<()>)", "correct"),
    ("void f(const void *p);", "fn f(p: std.ffi.Ptr<u8>)", "correct"),
    ("void f(const void *p);", "fn f(p: std.ffi.Ptr<mine>)", "correct"),
    ("void f(void (*p)(void));", "fn f(p: std.ffi.Ptr<i32>)", "unchecked"),
    ("void f(int *cb);", "fn f(cb: std.ffi.CFn<fn()>)", "incorrect"),
    ("void f(void (*cb)(int));", "fn f(cb: std.ffi.CFn<fn(i32, i32)>)", "incorrect"),
    ("struct t { void *p; }; void f(void (*cb)(struct t));", "fn f(cb: std.ffi.CFn<fn(H)>)", "unchecked"),
    ("void f(void (*cb)(int, ...));", "fn f(cb: std.ffi.CFn<fn(i32)>)", "unchecked"),
    ("void f(void (*cb)(int, ...));", "fn f(cb: std.ffi.CFn<fn(i32, i32)>)", "unchecked"),
    ("void f(void (*cb)(int, ...));", "fn f(cb: std.ffi.CFn<fn(i64)>)", "incorrect"),
    ("void f(void (*cb)(int, ...));", "fn f(cb: std.ffi.CFn<fn()>)", "incorrect"),
    ("void f(int v[]);", "fn f(v: std.ffi.MutPtr<i32>)", "unchecked"),
    ("void f(const int *p, size_t n);", "fn f(p: Option<[i32]>)", "unchecked"),
    ("void f(const int *p, int n);", "fn f(p: [i32])", "unchecked"),  # C gets the length, if it fits
    ("void f(const int *p, int n, const int *q, long m);", "fn f(p: [i32], q: [i32])", "unchecked"),
    ("void f(const int *p, int n);", "fn f(p: [i32], n: i32)", "incorrect"),
    ("void f(const int *p, float n);", "fn f(p: [i32])", "incorrect"),
    ("void f(char *p, int n, const char *s, ...);", "fn f(mut p: [u8], s: std.ffi.CStr, ...x: i32)", "unchecked"),
    ("void f(const float *p, size_t n, int k);", "fn f(@ptr p: [f32], n: std.ffi.CSize)", "incorrect"),
    # An enum is passed as its number. From C, it may be another one.
    ("void f(int x);", "fn f(x: Mode)", "correct"),
    ("void f(uint8_t x);", "fn f(x: Mode)", "incorrect"),
    ("void f(unsigned x);", "fn f(x: Below)", "incorrect"),
    ("int f(void);", "fn f() -> Mode", "unchecked"),
    ("void f(int *x);", "fn f(mut x: Mode)", "unchecked"),
    ("void f(void (*cb)(int));", "fn f(cb: std.ffi.CFn<fn(Mode)>)", "unchecked"),
    ("enum m0 { OFF, ON, BOTH }; void f(enum m0 x);", "fn f(x: Mode)", "correct"),
    ("enum m1 { OFF1, ON1, BOTH1 }; enum m1 f(void);", "fn f() -> Mode1", "incorrect"),
    ("enum m2 { OFF2, ON2, BOTH2 }; void f(enum m2 *x);", "fn f(mut x: Mode2)", "incorrect"),
    # Bytes may be anything, but an `int8_t` is a number.
    ("void f(const unsigned char *p, int n);", "fn f(@ptr p: [f32], n: i32)", "unchecked"),
    ("void f(const unsigned char *p);", "fn f(p: std.ffi.Ptr<f32>)", "unchecked"),
    ("void f(const int *p);", "fn f(@ptr p: [u8])", "unchecked"),
    ("void f(const int8_t *p);", "fn f(@ptr p: [f32])", "incorrect"),
    ("void f(const unsigned char *p, size_t n);", "fn f(p: [f32])", "incorrect"),  # it is no count of bytes
    # One register holds a small struct, and also the integer with its bytes.
    ("typedef struct { unsigned char r, g, b, a; } rgba; rgba f(rgba x);", "fn f(x: u32) -> u32", "unchecked"),
    ("typedef union { void *p; int64_t n; } any1; any1 f(void);", "fn f() -> u64", "unchecked"),
    ("typedef struct { float x, y; } xy; void f(xy x);", "fn f(x: u64)", "incorrect"),
    ("typedef struct { short a, b; } two; void f(two x);", "fn f(x: u64)", "incorrect"),
    ("void f(const struct s *p);", "fn f(mut p: i32)", "unchecked"),
    ("void f(const struct s *p);", "fn f(mut p: i16)", "incorrect"),
    ("void f(double _Complex x);", "fn f(move x: s)", "unchecked"),
    ("void f(char x);", "fn f(x: %s)" % ("i8" if target.arm() and not target.apple() else "u8"), "unchecked"),
    (
        "void f(int n, ...);",
        "fn f(n: i32, x: i32, ...y: i32)",
        "incorrect" if sys.platform == "darwin" else "unchecked",
    ),
    ("void f(int n, ...);", "fn f(n: i32, x: f32, ...y: i32)", "incorrect"),
    ("void f(void);", "fn f() -> i32", "incorrect"),
    ("void f(void);", "fn f(x: (i32, i32))", "unchecked"),
    ("void f();", "fn f()", "unchecked"),
    ("void f(int x, ...);", "fn f(x: i32)", "correct"),
    ("void f(int x, ...);", "fn f(x: i32, y: i32)", "incorrect" if sys.platform == "darwin" else "unchecked"),
    ("void f(int x, ...);", "fn f(x: i32, mut y: f64)", "incorrect" if sys.platform == "darwin" else "unchecked"),
    ("static inline void f(void) {}", "fn f()", "incorrect"),
    ('__attribute__((visibility("hidden"))) void f(void);', "fn f()", "unchecked"),
    ("int f(void) { return 1; }", "fn f() -> i32", "unchecked"),
]


def test_what_a_function_gets_wrong(tmp_path):
    """All in one header, with a number after each `f`."""
    c = "".join(c.replace("f(", f"f{i}(") + "\n" for i, (c, *_) in enumerate(FUNCTIONS))
    blood = "\n".join(blood.replace("f(", f"f{i}(", 1) for i, (_, blood, _) in enumerate(FUNCTIONS))
    head = "".join(struct(name, "x: i32") for name in ("s", "mine", "opaque")) + struct(
        "wrapper", "x: i32", "transparent"
    )
    head += "@repr(i32) enum Below { A = -1 }\n"
    head += "".join(f"@repr(i32) enum Mode{i} {{ Off{i}, On{i} }}\n" for i in ("", 1, 2))
    report = judge(
        tmp_path, "struct s { int x; }; struct opaque; enum e { A };\n" + c, head + HANDLE + BARE + one(blood)
    )
    for i, (*case, kind) in enumerate(FUNCTIONS):
        assert report[f"S.f{i}"][0] == kind, (case, report[f"S.f{i}"])


@pytest.mark.parametrize(
    "arm, apple, kinds",
    [
        (False, False, {"S.d": "incorrect", "S.s": "incorrect", "S.n": "unchecked", "S.t": "unchecked"}),
        (True, False, {"S.d": "unchecked", "S.s": "incorrect", "S.n": "unchecked", "S.t": "unchecked"}),
        (True, True, {"S.d": "incorrect", "S.s": "incorrect", "S.n": "unchecked", "S.t": "incorrect"}),
    ],
)
def test_without_dots(tmp_path, monkeypatch, arm, apple, kinds):
    """On arm64 Linux, only a `double` is where C looks for it. On macOS, only what follows eight arguments."""
    is_apple, args = target.apple(), target.libclang_args()
    monkeypatch.setattr(target, "libclang_args", lambda: args)
    monkeypatch.setattr(target, "symbol", lambda m: (m[1:] if m.startswith("_") else None) if is_apple else m)
    monkeypatch.setattr(target, "arm", lambda: arm)
    monkeypatch.setattr(target, "apple", lambda: apple)
    (tmp_path / "x.h").write_text(
        "void f(int x, ...); "
        "void n(long long, long long, long long, long long, long long, long long, long long, long long, ...);"
    )
    nine = ", ".join(f"x{i}: i64" for i in range(9))
    (tmp_path / "x.blood").write_text(
        one(f'fn d(x: i32, y: f64) = "f"\n fn s(x: i32, y: f32) = "f"\n fn n({nine})\n fn t(x: i32, {nine}) = "f"')
    )
    report = compare(str(tmp_path / "x.h"), [str(tmp_path / "x.blood")], [], [], [], [])
    assert {e["function"]: kind for kind in ("correct", "incorrect", "unchecked") for e in report[kind]} == kinds


def test_what_a_void_pointer_does_not_say(tmp_path):
    for t, notes in (("i32", ["void does not say that it points to i32"]), ("u8", None)):
        (tmp_path / "x.h").write_text("void f(void *p);")
        code, out = check(tmp_path, one(f"fn f(p: std.ffi.MutPtr<{t}>)"), tmp_path / "x.h")
        assert out["correct"][0].get("not_stated") == notes, out


def test_only_dots(tmp_path):
    """C++ has `f(...)`, which Blood declares and does not call."""
    (tmp_path / "x.cpp").write_text('extern "C" void f(...) {}')
    _, out = check(tmp_path, one("fn f(...x: i32)"), tmp_path / "x.cpp")
    assert names(out["unchecked"]) == ["S.f"], out


@pytest.mark.parametrize(
    "pointee, reason",
    [("std.ffi.CStr", "CStr"), ("Missing", "not declared in the files given")],
)
def test_unchecked_void_pointer_reports_a_reason(tmp_path, pointee, reason):
    report = judge(tmp_path, "void f(const void *p);", one(f"fn f(p: std.ffi.Ptr<{pointee}>)"))
    kind, why = report["S.f"]
    assert kind == "unchecked" and reason in why, report


def test_tags_and_typedefs_are_apart(tmp_path):
    c = "typedef struct { int x; } a; struct a { float y; }; struct o { struct in { int x; } i; }; union u { int i; };"
    blood = struct("A", "y: f32") + struct("in", "x: i32") + struct("U", "i: i32", "C, union")
    report = judge(tmp_path, c, blood, "--struct", "A=struct a", "--struct", "U=union u")
    assert {name: kind for name, (kind, _) in report.items()} == {"A": "correct", "in": "correct", "U": "correct"}


def test_a_chosen_struct_is_reported(tmp_path):
    c = "struct Flag { int a; };"
    report = judge(tmp_path, c, OPAQUE, "--struct", "O=Flag")
    assert report["O"][0] == "unchecked", report
    fake = struct("Flag", "is_opaque: u8") + one("fn f(x: std.ffi.Ptr<Flag>)")
    report = judge(tmp_path, c + " void f(const struct Flag *x);", fake)
    assert report["S.f"][0] == "incorrect", report


@pytest.mark.parametrize(
    "blood_expr, expected",
    [
        ("!false", 1),
        ("!true", 0),
        ("!!true", 1),
        ("true && false", 0),
        ("true && true", 1),
        ("false || true", 1),
        ("false || false", 0),
        ("!(true && false)", 1),
        ("(false || true) && !false", 1),
        ("true || false && false", 1),
        ("true == true", 1),
        ("true == false", 0),
        ("true != false", 1),
        ("false != false", 0),
        ("(true != false) && (false == false)", 1),
        ("true == false || !false == true", 1),
        ("(1i32 < 2i32) == !true", 0),
        ("true == 1", None),
        ("0 != false", None),
        ("true != false || true == 1", None),
        ("(false && 1) == false", None),
        ("false < true", None),
        ("true == false == false", None),
    ],
)
def test_boolean_const_expressions(blood_expr, expected):
    from blood_bindgen.source import Tokens, typed

    t = Tokens(blood_expr)
    tokens = []
    while t.peek():
        tokens.append(t.take())
    assert typed(tokens, "bool") == expected


@pytest.mark.parametrize(
    "c",
    [
        "struct a { int x; }; struct b { float x; }; void f(const struct a *p); void g(const struct b *p);",
        "struct a { int x; }; struct b { int y; }; void f(const struct a *p); void g(const struct b *p);",
        "struct a; struct b; void f(const struct a *p); void g(const struct b *p);",
    ],
)
def test_the_order_of_functions_does_not_matter(c, tmp_path):
    opaque = "struct a; " in c
    head = struct("T", "priv opaque: u8" if opaque else "x: i32")
    takes = "std.ffi.Ptr<T>" if opaque else "T"
    functions = [f"fn f(p: {takes})", f"fn g(p: {takes})"]
    first, second = (
        {k: v[0] for k, v in judge(tmp_path, c, head + one("\n".join(order))).items()}
        for order in (functions, functions[::-1])
    )
    assert first == second and first["S.g"] != "correct", (first, second)


BITS = "struct s { unsigned a : 3; int b : 9; unsigned char c; };"


def test_bit_fields_need_the_generated_accessors(tmp_path):
    good, _ = generated(BITS, tmp_path)
    assert judge(tmp_path, BITS, good)["s"][0] == "correct"
    for right, wrong in [("s.bits0_, 0, 3", "s.bits0_, 1, 3"), ("55).to_i64() >> 55", "54).to_i64() >> 54")]:
        assert right in good
        assert judge(tmp_path, BITS, good.replace(right, wrong))["s"][0] == "unchecked"


def test_bit_fields_by_value(tmp_path):
    c = "struct s { int a : 3; };"
    good, _ = generated(c, tmp_path)
    assert judge(tmp_path, c + " void f(struct s x);", good + one("fn f(move x: s)"))["S.f"][0] == "unchecked"


def test_a_shared_placeholder_does_not_depend_on_the_order(tmp_path):
    c = "struct win; struct tex; struct img { struct win *w; }; void f(const struct img *i); void g(struct tex *t);"
    head = struct("Obj", "priv opaque: u8") + struct("Img", "w: std.ffi.MutPtr<Obj>")
    functions = ["fn f(i: Img)", "fn g(t: std.ffi.MutPtr<Obj>)"]
    reports = [judge(tmp_path, c, head + one("\n".join(x))) for x in (functions, functions[::-1])]
    first, second = ({name: kind for name, (kind, _) in r.items()} for r in reports)
    assert first == second and first["S.f"] == "unchecked", reports


def test_one_bad_struct_in_a_web_of_pointers(tmp_path):
    n = 30
    c = "struct z0 { int a; };" + "".join(f"struct z{i} {{ struct z{i - 1} *p, *q; }};" for i in range(1, n))
    blood = struct("z0", "a: f32") + "".join(
        struct(f"z{i}", f"p: std.ffi.MutPtr<z{i - 1}>, q: std.ffi.MutPtr<z{i - 1}>") for i in range(1, n)
    )
    assert judge(tmp_path, c, blood)["z0"][0] == "incorrect"


def test_a_very_long_chain_of_structs(tmp_path):
    n = 400
    c = "struct z0 { int a; };" + "".join(f"struct z{i} {{ struct z{i - 1} *p; }};" for i in range(1, n))
    blood = struct("z0", "a: i32") + "".join(struct(f"z{i}", f"p: std.ffi.MutPtr<z{i - 1}>") for i in range(1, n))
    assert judge(tmp_path, f"{c} void f(struct z{n - 1} *x);", blood + one(f"fn f(mut x: z{n - 1})"))


def test_structs_that_point_to_each_other(tmp_path):
    names = [f"n{i}" for i in range(9)]
    c = "".join(f"struct {n};" for n in names)
    c += "".join(f"struct {n} {{ " + "".join(f"struct {m} *{m}; " for m in names) + "};" for n in names)
    blood = "".join(struct(n, ", ".join(f"{m}: std.ffi.MutPtr<{m}>" for m in names)) for n in names)
    assert {kind for kind, _ in judge(tmp_path, c, blood).values()} == {"correct"}


def test_bit_field_structs_that_swap_places(tmp_path):
    c = BITS + " struct o { struct s p; struct s q; };"
    good, _ = generated(c, tmp_path)
    swapped = good.replace("p: s\n", "P\n").replace("q: s\n", "p: s\n").replace("P\n", "q: s\n")
    assert swapped != good
    assert judge(tmp_path, c, good)["o"][0] == "correct"
    assert judge(tmp_path, c, swapped)["o"][0] == "incorrect"
    broken = good + "\nfn bindgen_get32(words: [u32], at: u64, width: u64) -> u64 { 0 }\n"
    assert judge(tmp_path, c, broken)["s"][0] == "unchecked"


SOURCE = """
#include <string.h>
#include "hand.h"
struct window { int mode; };
static struct window one;
int area(const struct rect *r) { return r->width * r->height; }
void grow(struct rect *r, int by) { r->width += by; }
vec add(vec a, vec b) { return (vec){a.x + b.x, a.y + b.y}; }
float sum(const float *items, size_t count) { float t = 0; while (count--) t += *items++; return t; }
window *window_open(const char *title, enum mode mode) { one.mode = mode; return strlen(title) ? &one : 0; }
void window_close(window *w) { w->mode = 0; }
void each(int count, void (*done)(vec v)) { for (int i = 0; i < count; i++) done((vec){i, 1}); }
long ticks(void) { return 42; }
"""

TESTS = """
@c_fn("hand_check_vector")
fn check_vector(move v: Vector) { assert v.y == 1.0 }

extern service Callbacks {
    @c_symbol("hand_check_vector") fn check_vector() -> std.ffi.CFn<fn(move Vector)>
}

test "the bindings that check accepts work" {
    provide { Hand, Callbacks } {
        let name: [u8; 8] = [0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8, 0u8]
        let r = Rect { at: Vector { x: 0.0, y: 0.0 }, width: 2, height: 3, name: name }
        assert Hand.area(r) == 6
        Hand.grow(mut r, 2)
        assert r.width == 4
        assert Hand.add(Vector { x: 1.0, y: 2.0 }, Vector { x: 3.0, y: 4.0 }).y == 6.0
        assert Hand.sum([1.5f32, 2.0f32]) == 3.5
        let w = Hand.open(c"main", 1) ?? Window { raw: 0u64 }
        Hand.close(w)
        Hand.each(2, Callbacks.check_vector())
        assert Hand.ticks().to_i64() == 42
    }
}
"""


@needs_blood
def test_accepted_bindings_call_c(tmp_path):
    symbols = [line.split('"')[1] for line in BINDINGS.splitlines() if '= "' in line]
    listed = ", ".join(f'"{s}"' for s in [*symbols, "hand_*"])
    (tmp_path / "src").mkdir()
    (tmp_path / "native").mkdir()
    (tmp_path / "native/hand.h").write_text(HEADER.read_text())
    (tmp_path / "native/hand.c").write_text(SOURCE)
    (tmp_path / "package.blood").write_text(
        f'Package {{\n    name: "hand"\n    src: "src"\n    ffi: Ffi {{\n        symbols: [{listed}]\n'
        '        common: Link { c_sources: ["native/hand.c"] }\n    }\n}\n'
    )
    (tmp_path / "src/hand.blood").write_text(BINDINGS + TESTS)
    r = subprocess.run(["blood", "test", "--db", tmp_path / ".store"], cwd=tmp_path, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_const_arrays_and_your_own_types(tmp_path):
    (tmp_path / "h.h").write_text(
        "struct info { int a; long long b; };\nvoid keep(void *p);\nint salt(const unsigned char k[4]);\n"
        "void text(const void *p);\nint on_event(void);\ntypedef struct obj obj;\nvoid list(const char *const *v);\n"
        "void each(int (*cb)(const struct info *p));\nvoid all(int (*cb)(obj **p));\n"
    )
    (tmp_path / "a.blood").write_text(
        """namespace a
@repr(C) struct info { a: i32, b: i32 }
@repr(C) struct mine { n: i32 }
@repr(C, union) struct either { i: i32, f: f32 }
@c_fn("on_event")
fn on_event() -> f64 { 0.0 }
@c_fn("app_row")
fn row(n: i32) -> i32 { n }
// @c_fn("nope")
@repr(transparent) struct handle { bits: u64 }
struct plain { n: i32 }
@repr(C) struct text { s: str }
extern service S {
    fn keep(mut p: info) = "keep"
    fn keep_mine(mut p: mine) = "keep"
    fn salt(@ptr k: [u8]) -> i32 = "salt"
    fn text(p: std.ffi.Ptr<std.ffi.CStr>) = "text"
    fn on_event() -> f64 = "on_event"
    fn list(@ptr v: [std.ffi.CStr]) = "list"
    fn each(cb: std.ffi.CFn<fn(mut info) -> i32>) = "each"
    fn all(cb: std.ffi.CFn<fn(mut handle) -> i32>) = "all"
    @c_symbol("app_row")
    fn getter() -> std.ffi.CFn<fn(i32) -> i32>
    fn called() -> std.ffi.CFn<fn(i32) -> i32> = "app_row"
    fn nope() -> i32 = "nope"
    fn keep_plain(mut p: plain) = "keep"
    fn keep_text(mut p: text) = "keep"
}
"""
    )
    code, out, _ = cli("check", "h.h", "a.blood", cwd=tmp_path)
    assert code == 1, out
    names = {
        kind: {e.get("function", e.get("struct")) for e in out[kind]} for kind in ("correct", "incorrect", "unchecked")
    }
    assert names == {
        "correct": {"S.keep", "S.keep_mine", "S.salt"},
        "incorrect": {"info", "S.on_event", "S.list"},
        "unchecked": {
            "either",
            "text",
            "S.each",
            "S.all",
            "S.called",
            "S.nope",
            "S.keep_plain",
            "S.keep_text",
            "S.text",
        },
    }


def test_a_va_list_is_not_compared(tmp_path):
    (tmp_path / "v.h").write_text("#include <stdarg.h>\nint f(va_list args);\n")
    bindings = (
        "@repr(C) @derive(Copy)\nstruct List { at: u64 }\n"
        'extern service V {\n    fn f(mut args: Option<List>) -> i32 = "f"\n}\n'
    )
    code, out = check(tmp_path, bindings, tmp_path / "v.h")
    assert (code, out["unchecked"][0]["why"]) == (0, "args: va_list"), out


@pytest.mark.parametrize("byte", ["i8", "u8"])
def test_an_array_of_plain_char_takes_either_sign(byte, tmp_path):
    (tmp_path / "c.h").write_text("struct label { char name[4]; };\nint f(const struct label *l);\n")
    bindings = (
        f"@repr(C) @derive(Copy)\nstruct label {{ name: [{byte}; 4] }}\n"
        'extern service C {\n    fn f(l: label) -> i32 = "f"\n}\n'
    )
    code, out = check(tmp_path, bindings, tmp_path / "c.h")
    assert (code, out["incorrect"], out["unchecked"]) == (0, [], []), out


@pytest.mark.parametrize(
    "header, bindings, why",
    [
        (
            "int f(void);\n",
            'extern service C {\n    fn f() -> i32 fails { std.os.Errno } = "f"\n}\n',
            "fails: the header does not say that a negative result sets errno",
        ),
        (
            "typedef struct { int w; } Rect;\nint f(const Rect *r);\n",
            "@repr(C) @derive(Copy)\nstruct Rect { w: i32 }\n"
            'extern service C {\n    fn f(r: gui.Rect) -> i32 = "f"\n}\n',
            "r: gui.Rect is not declared in the files given",
        ),
    ],
    ids=["fails", "namespace"],
)
def test_what_the_header_cannot_say_is_unchecked(tmp_path, header, bindings, why):
    (tmp_path / "h.h").write_text(header)
    code, out = check(tmp_path, bindings, tmp_path / "h.h")
    assert code == 0 and [e["why"] for e in out["unchecked"] if "function" in e] == [why], out


def test_bit_fields_of_a_struct_with_a_keyword_name(tmp_path):
    generated("struct match { int low : 3; };\nint f(struct match *m);\n", tmp_path)
    code, out, _ = cli("check", "case.h", "out/src/bindings.blood", cwd=tmp_path)
    assert (code, names(out["correct"]), out["unchecked"]) == (0, ["C.f", "match"], []), out


def test_a_folder_stands_for_its_files(tmp_path):
    (tmp_path / "x.h").write_text("struct s { int a; };\nint f(struct s *p);\nint g(int a);\n")
    (tmp_path / "src/deep").mkdir(parents=True)
    (tmp_path / "src/types.blood").write_text("namespace x\n\n@repr(C)\npub struct s { a: i64 }\n")
    (tmp_path / "src/deep/calls.blood").write_text(
        "namespace x\n// a comment\nextern service L {\n"
        "    fn f(mut p: s) -> i32\n    @unsafe\n    fn g(a: i32) -> i32\n}\n"
    )
    (tmp_path / "src/notes.txt").write_text("not Blood")
    code, out, _ = cli("check", "x.h", "src", "src/types.blood", cwd=tmp_path)
    where = {
        names([e])[0]: (kind, e["file"].replace("\\", "/"), e["line"])
        for kind in ("correct", "incorrect")
        for e in out[kind]
    }
    calls = "src/deep/calls.blood"
    assert (code, out["unchecked"]) == (1, [])
    assert where == {
        "L.f": ("incorrect", calls, 4),
        "L.g": ("correct", calls, 6),
        "s": ("incorrect", "src/types.blood", 4),
    }


@pytest.mark.parametrize(
    "literal",
    [
        r'"${ f("\"") }"',
        '"${ f("//") }"',
        '"${ f("${ f("}") }") }"',
        r'"${ f(r"\") }"',
        '"$$${ f("{") }"',
        '"$${"',
        'b"${"',
        '"""\n  he said "hi ${ f("""\n  "\n  """) } \\""" \n  """',
        '"""\n  " } extern service T { fn g(x: f32) }\n  """',
    ],
)
def test_code_and_quotes_inside_a_string(literal, tmp_path):
    (tmp_path / "x.h").write_text("void g(int x);\n")
    text = f'fn a() {{ b({literal}) }}\n{one("fn g(x: i64)")}const Z: str = "}}"\n'
    (tmp_path / "x.blood").write_text(text)
    _, out, _ = cli("check", "x.h", "x.blood", cwd=tmp_path)
    found = [(e["function"], e["line"]) for e in out.get("incorrect", [])]
    assert found == [("S.g", 3 + literal.count("\n"))] and not out["correct"] + out["unchecked"], out


RECT = struct("Rect", "w: i32, h: i32")
WIDE = struct("Rect", "w: i64, h: i32")


@pytest.mark.parametrize(
    "blood, expected",
    [
        (  # each name is the one of its own namespace
            "namespace a\n" + RECT + one("fn f(r: Rect)") + "namespace b\n" + WIDE + one("fn g(r: Rect)"),
            {"S.f": "correct", "a.Rect": "correct", "S.g": "incorrect", "b.Rect": "incorrect"},
        ),
        (  # or of the root, or of a namespace inside
            "struct Rect { s: str }\nnamespace a.b\n" + RECT + "namespace a\n" + one("fn f(r: b.Rect)\n fn g(r: Rect)"),
            {"S.f": "correct", "a.b.Rect": "correct", "S.g": "unchecked", ".Rect": "unchecked"},
        ),
        (  # an enum is not the struct of another namespace
            "namespace a\nenum Rect { A }\n" + one("fn f(r: Rect)") + "namespace b\n" + RECT,
            {"S.f": "unchecked", "b.Rect": "correct"},
        ),
        (  # `Rect` may be in a file of `gui` that was not given
            "namespace gui\nnamespace a\n" + one("fn f(r: gui.Rect)\n fn g(r: Rect)") + "namespace b\n" + RECT,
            {"S.f": "unchecked", "S.g": "unchecked", "Rect": "correct"},
        ),
        (  # a `Rect` that no signature uses may be of another library
            "namespace a\n" + RECT + one("fn f(r: Rect)") + "namespace b\n" + struct("Rect", "w: f32, h: i32"),
            {"S.f": "correct", "a.Rect": "correct", "b.Rect": "unchecked"},
        ),
        (  # names that `check` gives a meaning
            "namespace a\nstruct CSize { s: str }\n"
            + WIDE.replace("Rect", "Ctx")
            + one("fn f(r: Ctx)\n fn n(x: std.ffi.CSize)"),
            {"S.f": "incorrect", "a.Ctx": "incorrect", "S.n": "correct"},
        ),
        (  # the `Address` of `generate`, and that of a program
            "namespace a\n"
            + struct("Address", "bits: u64")
            + one("fn p(move x: Address)")
            + "namespace b\nstruct Address { street: str }\n",
            {"S.p": "unchecked"},
        ),
    ],
)
def test_the_same_name_in_two_namespaces(blood, expected, tmp_path):
    c = "struct Rect { int w, h; }; void f(const struct Rect *r); void g(const struct Rect *r); void n(size_t x);"
    report = judge(tmp_path, c + " void p(void *x);", blood)
    assert {name: kind for name, (kind, _) in report.items()} == expected, report


CALLBACK = 'fn f(x: i64)\n @c_symbol("cb"{}) fn cb() -> std.ffi.CFn<fn()>'


@pytest.mark.parametrize(
    "blood, incorrect",
    [
        ("extern service S default S.Live { fn f(x: i64) }", ["S.f"]),
        ("@repr(C,) struct s { x: i64 }", ["s"]),
        (
            'extern service S { @target(os: r"'
            + ("windows" if target.windows() else "macos" if target.apple() else "linux")
            + '") fn f(x: i64) }',
            ["S.f"],
        ),
        (one(CALLBACK.format(",")) + '@c_fn("cb") fn cb() {}', ["S.f"]),
        (one(CALLBACK.format("")) + '@c_fn("cb", signal_safe: true) fn cb() {}', ["S.f"]),
    ],
)
def test_other_ways_to_write_a_declaration(blood, incorrect, tmp_path):
    (tmp_path / "x.h").write_text("struct s { int x; };\nvoid f(int x);\n")
    _, out = check(tmp_path, blood, tmp_path / "x.h")
    assert "error" not in out, out
    assert names(out["incorrect"]) == incorrect and not out["correct"] + out["unchecked"], out


@pytest.mark.parametrize(
    "refused",
    [
        "const LIMIT: i32 = 0x_",
        f"const LIMIT: i32 = {'9' * 5000}",
        f"const HALF = {'9' * 400}",
        r'const NAME: str = "\u{d800}"',
        r'const NAME: str = "\u{110000}"',
        f"struct A {{ a: [u8; {'9' * 5000}] }}",
        "struct namespace { a: i32 }\nstruct B { a: i32 }",
    ],
)
def test_what_blood_refuses_is_no_crash(refused, tmp_path):
    (tmp_path / "x.h").write_text('#define LIMIT 5\n#define HALF 0.5\n#define NAME "?"\nvoid f(int x);\n')
    _, out = check(tmp_path, f"{one('fn f(x: i32)')}{refused}\n", tmp_path / "x.h")
    assert "error" not in out and names(out["correct"]) == ["S.f"], out


def test_a_symbol_in_a_block_string_is_not_the_name(tmp_path):
    report = judge(tmp_path, "void f(int x); void g(long x);", one('fn f(x: i32) = """\n    g\n    """'))
    assert report["S.f"][0] == "unchecked", report


def test_returns_are_read_as_blood_reads_them(tmp_path):
    (tmp_path / "x.h").write_text('#define TEXT "a\\r\\nb"\nvoid f(int x);\n')
    blood = b"// a return alone ends the comment, not the line\rextern service S {\r\n fn f(x: i64)\r\n}\r\n"
    (tmp_path / "x.blood").write_bytes(blood + b'const TEXT: str = "a\r\nb"\r\n')
    _, out, _ = cli("check", "x.h", "x.blood", cwd=tmp_path)
    assert ([e["line"] for e in out["incorrect"]], [e["line"] for e in out["correct"]]) == ([2], [4]), out


def test_hidden_files_of_a_folder_are_left_out(tmp_path):
    (tmp_path / "x.h").write_text("void f(int x);\n")
    for name in (".src/x.blood", ".src/.old/x.blood", ".src/.x.blood"):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(one("fn f(x: i64)"))
    _, out, _ = cli("check", "x.h", ".src", cwd=tmp_path)
    assert [e["file"].replace("\\", "/") for e in out["incorrect"]] == [".src/x.blood"], out


def test_a_folder_without_blood_files(tmp_path):
    (tmp_path / "x.h").write_text("int f(void);\n")
    (tmp_path / "src").mkdir()
    code, out, _ = cli("check", "x.h", "src", cwd=tmp_path)
    assert (code, out["error"], out["details"]) == (2, "no Blood files in the folder", ["src"])


def test_the_file_that_cannot_be_read_is_named(tmp_path):
    (tmp_path / "x.h").write_text("int f(void);\n")
    (tmp_path / "a.blood").write_text("extern service L {\n    fn f() -> i32\n}\n")
    (tmp_path / "b.blood").write_text("namespace b\nextern service {\n}\n")
    code, out, _ = cli("check", "x.h", "a.blood", "b.blood", cwd=tmp_path)
    assert (code, out["error"]) == (2, "could not read the Blood file")
    assert out["details"][0].startswith("b.blood:2: "), out


CONSTANTS = """#include <stdio.h>
#define LIMIT 5
#define MASK 0xFFFFFFFFu
#define RATIO 1.5f
#define TENTH 0.1f
#define ODD 16777217
#define PI 3.25
#define NAME "a // b"
#define WHERE __LINE__
#define TWICE(x) (2 * (x))
#define EMPTY
#define SUM (LIMIT + 1)
#define FLAG_RW ((1 << 0) | (1 << 2))
#define FLAG_ALL (~0u)
#define MODE_DIR 0755
#define ONE 1
enum { FIRST = -1, SECOND, BIG = 1 << 20 };
struct s { enum { INSIDE = 7 } kind; };
int f(void);
"""


@pytest.mark.parametrize(
    "blood, kind",
    [
        ("LIMIT: i32 = 5", "correct"),
        ("LIMIT: i32 = 6", "incorrect"),
        ("LIMIT = 5", "correct"),
        ("LIMIT: u8 = 0x5u8  // five", "correct"),
        ("LIMIT: i32 = 0b101", "correct"),
        ("MODE_DIR: u32 = 0o755", "correct"),
        ("MODE_DIR: u32 = 0O7_55u32", "correct"),
        ("MODE_DIR: u32 = 0o777", "incorrect"),
        ("MODE_DIR: u32 = 0o700 | 0o055", "correct"),
        ("MODE_DIR: u32 = 0o788", "unchecked"),
        ("LIMIT: i32 = 2 + 3", "correct"),
        ("LIMIT: i32 = 2 * 3 - 1", "correct"),
        ("LIMIT: i32 = 10 / 2", "correct"),
        ("LIMIT: i32 = 11 % 6", "correct"),
        ("LIMIT: i32 = 10 / 0", "unchecked"),
        ("LIMIT: i32 = 1 + 2 * 2", "correct"),
        ("LIMIT: i32 = 2 * 3", "incorrect"),
        ("FIRST: i32 = -7 / 4", "correct"),
        ("FIRST: i32 = -7 % 6", "correct"),
        ("LIMIT: i32 = OTHER", "unchecked"),
        ("MASK: i32 = -1", "correct"),
        ("MASK: i64 = -1", "incorrect"),
        ("FIRST: u32 = 4294967295", "correct"),
        ("FIRST: u8 = 255", "unchecked"),  # an `int` that holds 255 is not -1
        ("MASK: i32 = 0xFFFFFFFF", "unchecked"),  # Blood rejects a literal that does not fit
        ("LIMIT: u8 = 261", "unchecked"),
        ("LIMIT: i32 = 005", "correct"),
        ("LIMIT: i32 = 5\n    | 2", "incorrect"),
        ("LIMIT: usize = 5", "correct"),
        ("LIMIT: usize = 99", "incorrect"),
        ("LIMIT: usize = -1", "unchecked"),
        ("FIRST: isize = -1", "correct"),
        ("FIRST: isize = 1", "incorrect"),
        ("LIMIT: Few = 5", "unchecked"),  # `type Few = u8 where self < 9`
        ("MASK: u32 = 4_294_967_295", "correct"),
        ("RATIO: f32 = 1.5", "correct"),
        ("RATIO: f32 = +1.5", "correct"),
        ("RATIO: f32 = 0x1.8p0", "correct"),
        ("RATIO: f32 = 0x1p4", "incorrect"),
        ("RATIO: f32 = 1.25", "incorrect"),
        ("RATIO: f64 = 1e300", "incorrect"),
        ("RATIO: f32 = std.f32.from_bits(1069547520u32)", "correct"),
        ("RATIO: f32 = std.f32.from_bits(1_069_547_520)", "correct"),
        ("RATIO: f32 = std.f32.from_bits(1073741824u32)", "incorrect"),
        ("RATIO: f32 = std.f32.from_bits(4294967296u32)", "unchecked"),
        ("RATIO: f32 = std.f32.from_bits(1069547520u64)", "unchecked"),
        ("RATIO: f32 = std.f32.from_bits(1069547520_u32)", "unchecked"),
        ("RATIO: f32 = std.f32.from_bits(0x3fc0_0000)", "correct"),
        ("RATIO: f32 = std.f32.from_bits(0X3FC00000u32)", "correct"),
        ("RATIO: f32 = std.f32.from_bits(0x3fc00000u64)", "unchecked"),
        ("RATIO: f32 = std.f32.from_bits(0x_3fc00000)", "unchecked"),
        ("RATIO: f32 = std.f32.from_bits(0x3fc00000_u32)", "unchecked"),
        ("RATIO: f32 = std.f32.from_bits(0x3fc00000_)", "unchecked"),
        ("RATIO: f32 = std.f32.from_bits(0x3ff8000000000000)", "unchecked"),
        ("TENTH: f32 = 0.1", "correct"),
        ("TENTH: f64 = 0.1", "unchecked"),
        ("ODD: f64 = 16777217.0", "correct"),
        ("ODD: f32 = 16777217.0", "unchecked"),
        ("PI: f64 = 3.25", "correct"),
        ("PI: f64 = 32.5e-1", "correct"),
        ("PI: f64 = 3.2500001", "unchecked"),
        ("PI: f64 = 3.2501", "incorrect"),
        ('NAME: str = "a // b"  // it', "correct"),
        (r'NAME: str = "a \x2f\u{2f} b"', "correct"),
        ('NAME: str = "a"', "incorrect"),
        ('NAME: str = "a ${LIMIT}"', "unchecked"),
        ("PI: f64 = std.f64.from_bits(4614500768194494464u64)", "correct"),
        ("PI: f64 = std.f64.from_bits(4_614_500_768_194_494_464)", "correct"),
        ("PI: f64 = std.f64.from_bits(4611686018427387904u64)", "incorrect"),
        ("PI: f64 = std.f64.from_bits(18446744073709551616u64)", "unchecked"),
        ("PI: f64 = std.f64.from_bits(4614500768194494464u32)", "unchecked"),
        ("PI: f64 = std.f64.from_bits(0x400a000000000000u64)", "correct"),
        ("PI: f64 = std.f64.from_bits(0x1u32)", "unchecked"),
        ("SUM: i32 = 6", "correct"),
        ("FIRST: i32 = -1", "correct"),
        ("SECOND: i32 = 1", "incorrect"),
        ("BIG: i32 = 1048576", "correct"),
        ("BIG: i32 = 1 << 20", "correct"),
        ("BIG: u32 = 1u32 << 20", "correct"),
        ("BIG: i32 = 1 << 19", "incorrect"),
        ("BIG: i32 = 1 << 31", "incorrect"),
        ("BIG: i32 = 1 << 80", "unchecked"),
        ("FLAG_RW: u32 = (1 << 0) | (1 << 2)", "correct"),
        ("FLAG_RW: u32 = (1 << 0) | (1 << 3)", "incorrect"),
        ("FLAG_RW: u32 = (0x07 & 0x05) ^ 0x00", "correct"),
        ("FLAG_ALL: u32 = ~0u32", "correct"),
        ("FLAG_ALL: u32 = -1 as u32", "correct"),
        ("FLAG_ALL: u32 = -2 as u32", "incorrect"),
        ("FLAG_ALL: u32 = (~0) as u32", "correct"),
        ("SECOND: usize = 0 as usize", "correct"),
        ("FIRST: i32 = 0xFFFFFFFF as i32", "correct"),
        ("FIRST: i8 = 255 as i8", "correct"),
        ("ONE: i32 = true as i32", "correct"),
        ("ONE: i32 = false as i32", "incorrect"),
        ("SECOND: u8 = false as u8", "correct"),
        ("SECOND: u8 = true as u8", "incorrect"),
        ("FLAG_RW: u32 = (true as u32) | (1 << 2)", "correct"),
        ("FIRST: i32 = -(true as i32)", "correct"),
        ("ONE: i32 = true + 0", "unchecked"),
        ("FIRST: i32 = -true as i32", "unchecked"),
        ("FLAG_ALL: u8 = -1 as u8", "incorrect"),
        ("LIMIT: i32 = -1 as u32", "unchecked"),
        ("FLAG_ALL: u8 = ~0u32", "unchecked"),
        ("FLAG_RW: u32 = FLAG_READ | FLAG_WRITE", "unchecked"),
        ("INSIDE: u32 = 8", "incorrect"),
        ("WHERE: i32 = 7", "unchecked"),
        ("BUFSIZ: i32 = 3", "unchecked"),  # from stdio.h
        ('PAIRS: [(str, i32); 1] = [("a", 1)]', None),
        ("TWICE: i32 = 2", None),
        ("EMPTY: i32 = 2", None),
        ("OTHER: i32 = 2", None),
    ],
)
def test_constants(blood, kind, tmp_path):
    (tmp_path / "x.h").write_text(CONSTANTS)
    text = f"namespace x\n{one('fn f() -> i32')}\npub const {blood}\nfn g() {{\n    const LIMIT = 9\n}}\n"
    (tmp_path / "x.blood").write_text(text)
    code, out, _ = cli("check", "x.h", "x.blood", cwd=tmp_path)
    found = [(k, e["line"]) for k in ("correct", "incorrect", "unchecked") for e in out[k] if "constant" in e]
    assert found == ([(kind, 6)] if kind else []), out
    assert code == (kind == "incorrect")


def test_constant_from_relative_include(tmp_path):
    (tmp_path / "h.h").write_text("")
    (tmp_path / "g.h").write_text("#define K 3\n")
    (tmp_path / "b.blood").write_text("const K: i32 = 4\n")
    (tmp_path / "sub").mkdir()
    for path in ("./g.h", "g.h", "sub/../g.h", tmp_path / "g.h"):
        code, out, _ = cli("check", "h.h", "b.blood", "--include", path, cwd=tmp_path)
        assert code == 1, (path, out)
        assert [e["constant"] for e in out["incorrect"]] == ["K"], out
        assert out["unchecked"] == []


@pytest.mark.parametrize("header, path", [("h.h", "./include/../g.h"), ("include/h.h", "./include/g.h")])
def test_unrelated_constant_in_include_stays_unchecked(tmp_path, header, path):
    if sys.platform == "win32" and ".." in path:
        pytest.skip("Windows resolves .. lexically before symlinks")
    (tmp_path / "sdk/headers").mkdir(parents=True)
    (tmp_path / "include").symlink_to(tmp_path / "sdk/headers", target_is_directory=True)
    (tmp_path / header).write_text("")
    (tmp_path / path).write_text("#define K 3\n")
    (tmp_path / "b.blood").write_text("const K: i32 = 4\n")
    code, out, _ = cli("check", header, "b.blood", "--include", path, cwd=tmp_path)
    assert code == 0, out
    assert [e["constant"] for e in out["unchecked"]] == ["K"], out


def test_constants_with_trailing_semicolon(tmp_path):
    (tmp_path / "x.h").write_text(
        "#define PLAIN 42\n"
        "#define COMMENTED 42\n"
        "#define EXPR ((1 << 2) | (1 << 0))\n"
        "#define NEWLINE_SEMI 42\n"
        "#define HEX_VAL 0x2a\n"
        "#define NEG_VAL -7\n"
        '#define TEXT "a;b"\n'
        "#define FIRST_ONE 1\n"
        "#define SECOND_TWO 2\n"
        "#define WRONG 42\n"
        "#define EMPTY 0\n"
        "#define UNTYPED 42\n"
    )
    (tmp_path / "x.blood").write_text(
        "pub const PLAIN: i32 = 42;\n"
        "pub const COMMENTED: i32 = 42; // comment\n"
        "pub const EXPR: i32 = (1 << 2) | (1 << 0);\n"
        "pub const NEWLINE_SEMI: i32 = 42\n"
        ";\n"
        "pub const HEX_VAL: u32 = 0x2a;\n"
        "pub const NEG_VAL: i32 = -7;\n"
        'pub const TEXT: str = "a;b"; // comment with ;\n'
        "const FIRST_ONE: i32 = 1; const SECOND_TWO: i32 = 2;\n"
        "pub const WRONG: i32 = 99;\n"
        "pub const EMPTY: i32 = ;\n"
        "pub const UNTYPED = 42;\n"
    )
    code, out, _ = cli("check", "x.h", "x.blood", cwd=tmp_path)
    assert code == 1, out
    assert [e["constant"] for e in out["correct"]] == [
        "PLAIN",
        "COMMENTED",
        "EXPR",
        "NEWLINE_SEMI",
        "HEX_VAL",
        "NEG_VAL",
        "TEXT",
        "FIRST_ONE",
        "SECOND_TWO",
        "UNTYPED",
    ], out
    assert [e["constant"] for e in out["incorrect"]] == ["WRONG"], out
    assert [e["constant"] for e in out["unchecked"]] == ["EMPTY"], out


@pytest.mark.parametrize(
    "blood, expected",
    [
        ("pub const A: i32 = 42;", [("A", 42)]),
        ("pub const A: i32 = 42; // comment", [("A", 42)]),
        ("pub const A: i32 = (1 << 2) | (1 << 0);", [("A", 5)]),
        ("pub const A: i32 = 42\n;", [("A", 42)]),
        ("pub const A: i32 = 42\n    // comment\n;", [("A", 42)]),
        ('pub const S: str = "a;b"; // ;', [("S", "a;b")]),
        ("pub const H: u32 = 0x2a;", [("H", 42)]),
        ("pub const N: i32 = -7;", [("N", -7)]),
        ("pub const A: i32 = 42;\r\n", [("A", 42)]),
        ("const A = 42;", [("A", 42)]),
        ("const A: i32 = 1; const B: i32 = 2;", [("A", 1), ("B", 2)]),
        ("const A: i32 = 1; pub const B: i32 = 2;", [("A", 1), ("B", 2)]),
        ("const A: i32 = 42\n; const B: i32 = 7;", [("A", 42), ("B", 7)]),
        ("const A: i32 = 1; fn f() { const INNER: i32 = 9; } const B: i32 = 2;", [("A", 1), ("B", 2)]),
        ("const A: i32 = ;", [("A", None)]),
        ("const A: i32 = 1; const B: i32 = ;", [("A", 1), ("B", None)]),
        ("const A: i32 = 1 + ;", [("A", None)]),
        ("const A: i32 = { 1; 2 };", [("A", None)]),
        ("const A: i32 = 5;\n    | 2", [("A", 5)]),
        ("const A: i32 = 5\n    | 2;", [("A", 7)]),
    ],
)
def test_source_constants_trailing_semicolon_edges(blood, expected):
    got = [(c.name, c.value) for c in source.constants([blood])]
    assert got == expected


SHIM = """#include <cstdint>
#include <string>
#include <vector>
namespace app {
struct Point { float x, y; };
struct Owner { ~Owner(); int a; };
int helper(int a) { return a; }
}
extern "C" {
int32_t shim_sum(const float *v, int32_t n) { std::vector<float> all(v, v + n); return app::helper(n); }
bool shim_move(app::Point *p, double by);
}
namespace app { extern "C" void shim_name(const std::string &s); }
extern "C" void shim_own(app::Owner o);
int not_c(int a);
"""


@pytest.mark.parametrize(
    "blood, kind",
    [
        ("fn shim_sum(v: std.ffi.Ptr<f32>, n: i32) -> i32", "correct"),
        ("fn shim_sum(v: std.ffi.Ptr<f32>, n: i64) -> i32", "incorrect"),
        ("fn shim_sum(v: std.ffi.Ptr<f32>) -> i32", "incorrect"),
        ("fn shim_move(mut p: Point, by: f64) -> bool", "correct"),
        ("fn shim_move(mut p: Point, by: f32) -> bool", "incorrect"),
        ("fn shim_name(s: std.ffi.CStr)", "unchecked"),
        ("fn shim_own(o: std.ffi.MutPtr<()>)", "unchecked"),
        ("fn not_c(a: i32) -> i32", "unchecked"),
    ],
)
def test_functions_of_a_cpp_file(blood, kind, tmp_path):
    (tmp_path / "shim.cpp").write_text(SHIM)
    (tmp_path / "x.blood").write_text(f"{struct('Point', 'x: f32, y: f32')}\n{one(blood)}")
    _, out, r = cli("check", "shim.cpp", "x.blood", cwd=tmp_path)
    assert "error" not in out, out
    [found] = [k for k in ("correct", "incorrect", "unchecked") for e in out[k] if "function" in e]
    assert found == kind, out


@pytest.mark.parametrize("suffix", ["cpp", "mm"])
def test_enumerators_of_a_cpp_file(suffix, tmp_path):
    (tmp_path / "included.h").write_text("enum { INCLUDED = 5 };\n")
    (tmp_path / f"x.{suffix}").write_text(
        '#include "included.h"\n'
        "enum { LIMIT = 5, NEGATIVE = -7, EXPRESSION = LIMIT + 2, SHADOWED = 5 };\n"
        "#define SHADOWED 9\n"
        "enum Wide : unsigned long long { HUGE = 0xFFFFFFFFFFFFFFFFULL };\n"
        "enum class Scoped { SCOPED = 5 };\n"
        "struct Owner { enum { MEMBER = 5 }; };\n"
        "namespace other { enum { NAMESPACED = 5 }; }\n"
        'extern "C" { enum { LINKED = 5 }; }\n'
        'namespace other { extern "C" { enum { NS_LINKED = 5 }; } }\n'
        "#define MACRO 5\n"
        'extern "C" int g(int a);\n'
    )
    (tmp_path / "x.blood").write_text(
        "const LIMIT: i32 = 6\nconst NEGATIVE: i32 = -7\n"
        "const EXPRESSION: i32 = 3 + 4\nconst HUGE: u64 = 18446744073709551615\n"
        "const SCOPED: i32 = 6\nconst MEMBER: i32 = 6\n"
        "const NAMESPACED: i32 = 6\nconst MACRO: i32 = 6\n"
        "const LINKED: i32 = 6\nconst NS_LINKED: i32 = 6\n"
        "const SHADOWED: i32 = 9\nconst INCLUDED: i32 = 6\n" + one("fn g(a: i32) -> i32")
    )
    code, out, _ = cli("check", f"x.{suffix}", "x.blood", cwd=tmp_path)
    assert code == 1, out
    assert [e["constant"] for e in out["incorrect"]] == ["LIMIT", "LINKED"], out
    assert out["incorrect"][0]["differences"] == ["Blood has 6, C has 5"], out
    assert [e["constant"] for e in out["correct"] if "constant" in e] == [
        "NEGATIVE",
        "EXPRESSION",
        "HUGE",
        "SHADOWED",
    ], out
    unchecked = [e["constant"] for e in out["unchecked"]]
    assert unchecked == ["NAMESPACED", "MACRO", "NS_LINKED", "INCLUDED"], out
    assert any(e.get("function") == "S.g" for e in out["correct"]), out


def test_enumerators_of_an_objective_c_file(tmp_path):
    source = "@class Name;\nenum { LIMIT = 5, MATCH = 7 };\n#define SAME 1\n#define OTHER 2\nint g(int a);\n"
    (tmp_path / "x.m").write_text(source)
    constants = "const LIMIT: i32 = 6\nconst MATCH: i32 = 7\nconst SAME: i32 = 1\nconst OTHER: i32 = 1\n"
    (tmp_path / "x.blood").write_text(constants + one("fn g(a: i32) -> i32"))
    code, out, _ = cli("check", "x.m", "x.blood", cwd=tmp_path)
    assert code == 1, out
    assert [e["constant"] for e in out["incorrect"]] == ["LIMIT"], out
    assert [e["constant"] for e in out["correct"] if "constant" in e] == ["MATCH", "SAME"], out
    assert [e["constant"] for e in out["unchecked"]] == ["OTHER"], out


def test_a_c_file_defines_what_it_declares(tmp_path):
    (tmp_path / "x.c").write_text("int f(int a) { return a; }\nstatic int g(int a) { return a; }\nint h(int);\n")
    out = judge_file(tmp_path, "x.c", "fn f(a: i32) -> i32\n fn g(a: i32) -> i32\n fn h(a: i32) -> i32")
    assert (names(out["correct"]), names(out["incorrect"])) == (["S.f", "S.h"], ["S.g"]), out


def test_an_objective_c_file(tmp_path):
    (tmp_path / "x.mm").write_text('extern "C" int f(int a) { return a; }\n@interface A\n- (int)f:(long)a;\n@end\n')
    out = judge_file(tmp_path, "x.mm", "fn f(a: i64) -> i32")
    assert names(out["incorrect"]) == ["S.f"], out


S = struct("S", "a: i32")
OBJC = "@interface A @end\n"
NO_COPY = "S() = default; S(const S &) = delete;"
MOVE_ONLY = "S() = default; S(const S &) = delete; S(S &&) = default;"
NO_MAKER = "S() = default; S &operator=(S &&) = default;"  # it deletes the implicit copy
TEMPLATE = f"template <class T> struct V {{ {NO_COPY.replace('S', 'V')} T a; }};"
NO_COPY_T = f"struct T {{ {NO_COPY.replace('S', 'T')} int a; }};"


@pytest.mark.parametrize(
    "file, c, blood, kind",
    [
        # C++ passes by address what it cannot copy, and `is_pod` does not tell.
        ("x.cpp", f'struct S {{ {NO_COPY} int a; }}; extern "C" int f(S s);', "fn f(move s: S) -> i32", "unchecked"),
        ("x.cpp", f'struct S {{ {NO_COPY} int a; }}; extern "C" S f();', "fn f() -> S", "unchecked"),
        ("x.cpp", f'struct S {{ {NO_MAKER} int a; }}; extern "C" int f(S s);', "fn f(move s: S) -> i32", "unchecked"),
        ("x.cpp", f'struct S {{ {MOVE_ONLY} int a; }}; extern "C" int f(S s);', "fn f(move s: S) -> i32", "unchecked"),
        (
            "x.cpp",
            f'{NO_COPY_T} struct S {{ struct {{ T t; }}; }}; extern "C" void f(S s) {{}}',
            "fn f(move s: S)",
            "unchecked",
        ),
        (
            "x.cpp",
            f'{NO_COPY_T} template <class U> struct V {{ U a; }}; extern "C" void f(V<T> s) {{}}',
            "fn f(move s: S)",
            "unchecked",
        ),
        (
            "x.cpp",
            f'{TEMPLATE} struct W {{ V<int> a[1]; }}; extern "C" int f(W);',
            "fn f(move s: S) -> i32",
            "unchecked",
        ),
        # The same in a callback.
        (
            "x.cpp",
            'struct S { ~S(); int a; }; extern "C" void f(void (*g)(S));',
            f"fn f(g: {CFN.format('move S')})",
            "unchecked",
        ),
        (
            "x.cpp",
            'struct S { int a; }; extern "C" void f(void (*g)(S &));',
            f"fn f(g: {CFN.format('mut S')})",
            "unchecked",
        ),
        (
            "x.cpp",
            'struct S { int a; }; extern "C" void f(void (*g)(S));',
            f"fn f(g: {CFN.format('move S')})",
            "correct",
        ),
        ("x.c", "struct t { int a; }; void f(void (*g)(struct t)) {}", f"fn f(g: {CFN.format('i32')})", "correct"),
        ("x.c", "struct t { int a; }; void f(void (*g)(struct t)) {}", f"fn f(g: {CFN.format('i64')})", "incorrect"),
        # Addresses that are not pointers of C.
        ("x.cpp", 'struct T { int &a; }; extern "C" void f(T *t);', "fn f(mut t: P)", "unchecked"),
        ("x.cpp", 'struct T; extern "C" void f(int T::*p);', "fn f(p: std.ffi.MutPtr<()>)", "unchecked"),
        ("x.cpp", 'extern "C" void f(decltype(nullptr) p);', "fn f(p: std.ffi.MutPtr<()>)", "unchecked"),
        # Objective-C objects are pointers.
        ("x.mm", OBJC + 'extern "C" id f(id a);', "fn f(a: std.ffi.MutPtr<()>) -> std.ffi.MutPtr<()>", "correct"),
        ("x.mm", OBJC + 'extern "C" A *f(id a, Class b);', "fn f(a: H, b: u64) -> Option<H>", "correct"),
        ("x.m", OBJC + "void f(A **a);", "fn f(mut a: Option<std.ffi.MutPtr<()>>)", "correct"),
        ("x.m", OBJC + "void f(A *a);", "fn f(a: i32)", "incorrect"),
        ("x.m", OBJC + "void f(A *a);", "fn f(a: std.ffi.CStr)", "incorrect"),
        # Without values, only the type of an enum tells its sign.
        ("x.cpp", 'enum class id : unsigned {}; extern "C" id f(id a);', "fn f(a: u32) -> u32", "correct"),
        ("x.cpp", 'enum class id : unsigned {}; extern "C" id f(id a);', "fn f(a: i32) -> i32", "incorrect"),
        (
            "x.cpp",
            'enum id {}; extern "C" id f(id a);',
            "fn f(a: u32) -> u32" if sys.platform == "win32" else "fn f(a: i32) -> i32",
            "incorrect" if sys.platform == "win32" else "unchecked",
        ),
        (
            "x.cpp",
            'enum id {}; extern "C" id f(id a);',
            "fn f(a: i32) -> i32" if sys.platform == "win32" else "fn f(a: u32) -> u32",
            "correct",
        ),
        ("x.cpp", 'enum id {}; extern "C" id f(id a);', "fn f(a: i16) -> u32", "incorrect"),
        ("x.cpp", 'enum class id : char16_t {}; extern "C" void f(id a);', "fn f(a: i16)", "unchecked"),
        ("x.cpp", 'enum class id : short; extern "C" void f(id a);', "fn f(a: u16)", "incorrect"),
        ("x.h", "typedef unsigned char u8; enum e : u8 { A = 200 }; void f(enum e a);", "fn f(a: u8)", "correct"),
        ("x.h", "typedef unsigned char u8; enum e : u8 { A = 200 }; void f(enum e a);", "fn f(a: i8)", "incorrect"),
        # Functions that no other file can call by this name.
        ("x.c", "static int f(int a);\nint f(int a) { return a; }", "fn f(a: i32) -> i32", "incorrect"),
        ("x.cpp", 'extern "C" int f(int a) = delete;', "fn f(a: i32) -> i32", "unchecked"),
        ("x.C", "int f(int a) { return a; }", "fn f(a: i32) -> i32", "unchecked"),
        ("x.c++", 'extern "C" int f(int a) { return a; }', "fn f(a: i32) -> i32", "correct"),
    ],
)
def test_what_c_does_not_have(file, c, blood, kind, tmp_path):
    (tmp_path / file).write_text(c)
    (tmp_path / "x.blood").write_text(HANDLE + S + struct("P", "a: std.ffi.MutPtr<i32>") + one(blood))
    _, out, _ = cli("check", file, "x.blood", cwd=tmp_path)
    assert "error" not in out, out
    assert [k for k in ("correct", "incorrect", "unchecked") if any(e.get("function") for e in out[k])] == [kind], out


@pytest.mark.parametrize(
    "c, args, kind",
    [
        ("namespace a { struct S { int a; }; }", [], "correct"),
        ("namespace a { struct S { float a; }; }", [], "incorrect"),
        ("namespace a { class T { int a; }; }", ["--struct", "S=T"], "correct"),
        ("namespace a { struct S { int a; }; } namespace b { struct S { float a; }; }", [], "unchecked"),
        (
            "namespace a { typedef struct { int a; } S; } namespace b { typedef struct { float a; } S; }",
            [],
            "unchecked",
        ),
    ],
)
def test_structs_in_namespaces(c, args, kind, tmp_path):
    (tmp_path / "x.cpp").write_text(c)
    (tmp_path / "x.blood").write_text(S)
    _, out, _ = cli("check", "x.cpp", "x.blood", *args, cwd=tmp_path)
    assert "error" not in out, out
    assert names(out[kind]) == ["S"], out


def judge_file(tmp_path, name, blood):
    (tmp_path / "x.blood").write_text(one(blood))
    return cli("check", name, "x.blood", cwd=tmp_path)[1]


def test_generate_does_not_read_cpp(tmp_path):
    (tmp_path / "x.hpp").write_text("int f(int a);\n")
    code, out, _ = cli("generate", "x.hpp", "--name", "x", "-o", "out", cwd=tmp_path)
    assert (code, out["error"]) == (2, "not a C header")


def test_only_constants_at_the_top_and_for_this_system(tmp_path):
    (tmp_path / "x.h").write_text("#define A 1\n#define B 1\n#define C 1\n#define D 1\n#define E 1\n#define W 1\n")
    (tmp_path / "x.blood").write_text(
        """@target(os: "macos")
pub const A: i32 = 2
@target(os: "linux")
pub const B: i32 = 2
@target(os: "windows")
pub const W: i32 = 2
fn f() -> i32 { const C = 2
    C }
const PAIR: (i32, i32) = (1, 2)
const D: i32 = 2
fn broken( {
const E: i32 = 2
"""
    )
    _, out, _ = cli("check", "x.h", "x.blood", cwd=tmp_path)
    this = "W" if target.windows() else "A" if target.apple() else "B"
    assert [e["constant"] for e in out["incorrect"]] == [this, "D"], out


@pytest.mark.parametrize("platform, system", [("linux", "linux"), ("darwin", "macos")])
def test_the_target_is_the_system_of_the_headers(platform, system, monkeypatch):
    monkeypatch.setattr(sys, "platform", platform)
    text = "".join(
        f'@target(os = "{os}") extern service {os} {{ fn f() }}\n@target(os = "{os}") const {os}: i32 = 1\n'
        for os in ("linux", "macos")
    )
    assert [f.name for f in source.read([text])[0]] == [f"{system}.f"]
    assert [c.name for c in source.constants([text])] == [system]


@pytest.mark.parametrize(
    "before",
    [
        "fn f(os: str) {}",
        'extern service L {\n    @target(os: "macos")\n    fn f() -> i32 = "f"\n}',
        'fn f() -> str { g("${h("{")}") }',
        r'fn f() -> str { g("${h("\"")}") }',
    ],
)
def test_no_code_hides_the_constant_after_it(before, tmp_path):
    (tmp_path / "x.h").write_text("#define LIMIT 5\n")
    (tmp_path / "x.blood").write_text(f"{before}\npub const LIMIT: i32 = 6\n")
    _, out, _ = cli("check", "x.h", "x.blood", cwd=tmp_path)
    assert [e["constant"] for e in out.get("incorrect", [])] == ["LIMIT"], out


def test_the_macros_of_a_source_file_are_its_own(tmp_path):
    (tmp_path / "x.h").write_text("#define SIDE 2\n")
    (tmp_path / "x.c").write_text('#include "x.h"\n#define ROOM 64\nint f(void) { return ROOM; }\n')
    (tmp_path / "x.blood").write_text(one("fn f() -> i32") + "const ROOM: i32 = 128\nconst SIDE: i32 = 3\n")
    code, out, _ = cli("check", "x.c", "x.blood", cwd=tmp_path)
    assert (code, [e["constant"] for e in out["unchecked"]]) == (0, ["ROOM", "SIDE"]), out


UNRELATED = "enum { HEAD = 16, SIDE = 2, KEY = 3 };\nint f(int a) { return a; }\n"


@pytest.mark.parametrize(
    "file, names, binds, kind",
    [
        ("x.c", ["HEAD"], None, "unchecked"),
        ("x.c", ["HEAD", "SIDE"], None, "unchecked"),
        ("x.c", ["HEAD", "SIDE"], "fn g(a: i32) -> i32", "unchecked"),
        ("x.c", ["HEAD"], "fn f(a: i32) -> i32", "incorrect"),
        ("x.c", ["HEAD"], 'fn other(a: i32) -> i32 = "f"', "incorrect"),
        ("x.c", ["HEAD", "SIDE", "KEY"], None, "incorrect"),
        ("x.h", ["HEAD"], None, "incorrect"),
    ],
)
def test_an_enumerator_of_a_source_file_needs_something_else_in_common(file, names, binds, kind, tmp_path):
    (tmp_path / file).write_text(UNRELATED)
    (tmp_path / "x.blood").write_text("".join(f"const {n}: i32 = 7\n" for n in names) + (one(binds) if binds else ""))
    (tmp_path / "y.blood").write_text(one("fn f(a: i32) -> i32"))  # what another file binds says nothing of x.blood
    out = cli("check", file, "x.blood", "y.blood", cwd=tmp_path)[1]
    assert [e["constant"] for e in out[kind] if "constant" in e] == names, out


def test_an_enumerator_is_not_related_by_a_function_of_an_included_header(tmp_path):
    (tmp_path / "x.h").write_text("int g(int a);\n")
    (tmp_path / "x.c").write_text('#include "x.h"\n' + UNRELATED)
    (tmp_path / "x.blood").write_text("const HEAD: i32 = 7\n" + one("fn g(a: i32) -> i32"))
    out = cli("check", "x.c", "x.blood", cwd=tmp_path)[1]
    assert [e["constant"] for e in out["unchecked"]] == ["HEAD"], out


@pytest.mark.parametrize("c, blood", [("5", 'str = "five"'), ('"five"', "i32 = 5")])
def test_a_text_and_a_number_are_two_constants(c, blood, tmp_path):
    (tmp_path / "x.h").write_text(f"#define NAME {c}\n")
    (tmp_path / "x.blood").write_text(f"const NAME: {blood}\n")
    code, out, _ = cli("check", "x.h", "x.blood", cwd=tmp_path)
    assert (code, [e["constant"] for e in out["unchecked"]]) == (0, ["NAME"]), out


@pytest.mark.parametrize(
    "c, blood, kind",
    [
        ("linux/os.c", "macos/os.blood", "unchecked"),
        ("linux/os.c", "os_darwin.blood", "unchecked"),
        ("Windows/os.c", "linux/os.blood", "unchecked"),
        ("linux/os.c", "linux/os.blood", "incorrect"),
        ("darwin/os.c", "macos/os.blood", "incorrect"),
        ("linux/os.c", "os.blood", "incorrect"),
        ("os.c", "macos/os.blood", "incorrect"),
        ("linux/os.c", "linux_macos.blood", "incorrect"),
        ("linux/os.c", "mac/window.blood", "incorrect"),  # `mac` and `win` are also a MAC address and a window
    ],
)
def test_files_for_different_systems(c, blood, kind, tmp_path):
    for file, text in (
        (c, "struct at { int x; };\nint f(struct at *a, int b) { return b; }\n"),
        (blood, struct("At", "x: i64") + one("fn f(mut a: At, b: i64) -> i32")),
    ):
        (tmp_path / file).parent.mkdir(exist_ok=True)
        (tmp_path / file).write_text(text)
    code, out, _ = cli("check", c, blood, cwd=tmp_path)
    assert (code, sorted(names(out[kind]))) == (int(kind == "incorrect"), ["At", "S.f"]), out
    if kind == "unchecked":
        whys = [e["why"] for e in out["unchecked"]]
        assert all("this file is for " in why and " Blood" in why for why in whys), out


def test_a_macro_that_writes_a_definition_without_parameters_stands_in(tmp_path):
    (tmp_path / "x.c").write_text(
        "#define NOTHING(name) int name(void) { return 0; }\n#define EACH(X) X(b) X(c)\n"
        "#define BEGIN(name) int name(void) {\n"
        "NOTHING(a)\nEACH(NOTHING)\nint d(void) { return 0; }\nBEGIN(e) if (1) { } return 0; }\n"
    )
    out = judge_file(tmp_path, "x.c", "\n    ".join(f"fn {n}(x: i32) -> i32" for n in "abcde"))
    assert names(out["unchecked"]) == ["S.a", "S.b", "S.c"], out
    assert "stands in for another function: Blood passes 1 arguments, C takes 0" in out["unchecked"][0]["why"], out
    assert names(out["incorrect"]) == ["S.d", "S.e"], out


def test_an_enum_with_payloads_is_not_compared_with_a_struct(tmp_path):
    c = (
        "typedef struct { uint32_t tag; union { int64_t i; double d; } as; } Value;\n"
        "Value by_value(Value v);\nvoid lent(const Value *v);\nint many(const Value *v, size_t n);\n"
    )
    blood = "@repr(C, u32) pub enum Value { Int(i64), Real(f64) }\n" + one(
        "fn by_value(move v: Value) -> Value\n    fn lent(v: Value)\n    fn many(v: [Value]) -> i32"
    )
    found = judge(tmp_path, c, blood)
    assert {n: kind for n, (kind, _) in found.items()} == dict.fromkeys(
        ("S.by_value", "S.lent", "S.many"), "unchecked"
    ), found


def test_unknown_symbol_suggests_close_match(tmp_path):
    (tmp_path / "x.h").write_text("int window_open(int a);\n")
    (tmp_path / "x.blood").write_text('extern service L { fn open(a: i32) -> i32 = "windw_open" }\n')
    _, out, _ = cli("check", "x.h", "x.blood", cwd=tmp_path)
    reasons = [e["why"] for e in out["unchecked"]]
    assert any("windw_open" in r and "did you mean window_open?" in r for r in reasons), out


def test_unknown_symbol_names_variable_or_macro(tmp_path):
    (tmp_path / "x.h").write_text(
        "extern int counter;\nint add_impl(int a, int b);\n#define add(a, b) add_impl(a, b)\n"
    )
    (tmp_path / "x.blood").write_text(
        "extern service L {\n    fn counter() -> i32\n    fn add(a: i32, b: i32) -> i32\n}\n"
    )
    code, out, _ = cli("check", "x.h", "x.blood", cwd=tmp_path)
    assert (code, out["correct"], out["incorrect"]) == (0, [], []), out
    reasons = {e["function"]: e["why"] for e in out["unchecked"]}
    assert reasons["L.counter"] == "the header declares no function with the symbol counter: it is a variable", out
    assert reasons["L.add"] == "the header declares no function with the symbol add: it is a macro", out


ASM = "_" if target.apple() else ""


@pytest.mark.parametrize("file", ["x.h", "x.cpp"])
@pytest.mark.parametrize(
    "header",
    [
        f'int f(void);\nint f(void) __asm__("{ASM}g");\n',
        f'int f(void) __asm__("{ASM}g");\nint f(void);\n',
        f"int f(void);\n#pragma redefine_extname f {ASM}g\n",
        f"#pragma redefine_extname f {ASM}g\nint f(void);\n",
    ],
)
def test_asm_renames_every_declaration_of_a_function(header, file, tmp_path):
    if file == "x.cpp":
        if header.endswith(f"f {ASM}g\n"):
            pytest.skip("C++ does not apply the pragma to an earlier declaration as C does")
        header = f'extern "C" {{\n{header}}}\n'
    (tmp_path / file).write_text(header)
    blood = one('fn f() -> i32\n    fn g() -> i32 = "g"')
    _, out = check(tmp_path, blood, tmp_path / file)
    assert (names(out["correct"]), names(out["unchecked"])) == (["S.g"], ["S.f"]), out
    assert "C calls g instead" in out["unchecked"][0]["why"], out


def test_a_static_wrapper_does_not_hide_the_function_it_wraps(tmp_path):
    (tmp_path / "x.h").write_text(
        f'extern int real(int a) __asm__("{ASM}f");\nstatic inline int f(int a) {{ return real(a); }}\n'
    )
    _, out = check(tmp_path, one("fn f(a: i32) -> i32"), tmp_path / "x.h")
    assert names(out["correct"]) == ["S.f"] and not out["incorrect"] + out["unchecked"], out


def test_std_reads_newer_c_and_cpp(tmp_path):
    (tmp_path / "x.cpp").write_text(
        "#include <concepts>\ntemplate <std::integral T> consteval T one() { return 1; }\n"
        'extern "C" int f(const char8_t *s, char8_t c, char16_t d, char32_t e, wchar_t w);\n'
    )
    wide = "u16" if target.windows() else "u32" if target.arm() and not target.apple() else "i32"
    good = one(f"fn f(s: std.ffi.CStr, c: u8, d: u16, e: u32, w: {wide}) -> i32")
    code, out = check(tmp_path, good, tmp_path / "x.cpp")
    assert (code, out["error"]) == (2, "clang could not parse the header"), out
    _, out = check(tmp_path, good, tmp_path / "x.cpp", "--std", "c++20")
    assert names(out["correct"]) == ["S.f"], out
    _, out = check(tmp_path, one("fn f(s: std.ffi.CStr, c: i8, d: i16, e: u64, w: i16) -> i32"),
                   tmp_path / "x.cpp", "--std=c++20")  # fmt: skip
    assert [len(e["differences"]) for e in out["incorrect"]] == [4], out
    (tmp_path / "x.h").write_text("bool f(void);\n")
    _, out = check(tmp_path, one("fn f() -> bool"), tmp_path / "x.h", "--std=c2x")
    assert names(out["correct"]) == ["S.f"], out


@pytest.mark.parametrize("file, std", [("x.h", "c++20"), ("x.cpp", "c11"), ("x.h", "none")])
def test_std_of_another_language_is_an_error(file, std, tmp_path):
    (tmp_path / file).write_text("int f(void);\n")
    code, out = check(tmp_path, one("fn f() -> i32"), tmp_path / file, f"--std={std}")
    assert (code, out["error"]) == (2, "clang could not parse the header"), out


@pytest.mark.parametrize("own", [True, False])
@pytest.mark.parametrize("file", ["x.h", "x.cpp"])
def test_another_name_for_a_symbol_does_not_hide_its_function(own, file, tmp_path):
    lines = ["long long f(long long a);", f'int f_narrow(int a) __asm__("{ASM}f");']
    header = "".join(f'extern "C" {x}\n' if file == "x.cpp" else f"{x}\n" for x in lines[:: 1 if own else -1])
    (tmp_path / file).write_text(header)
    _, out = check(tmp_path, one("fn f(a: i32) -> i32"), tmp_path / file)
    assert names(out["incorrect"]) == ["S.f"] and not out["correct"], out


@pytest.mark.parametrize(
    "header",
    [
        "namespace a { struct s { unsigned x:3, y:5, z:24; }; }\n"
        "namespace b { struct s { unsigned x:4, y:4, z:24; }; }\n"
        'extern "C" { void f(a::s *p); void g(b::s *p); }\n',
        "struct A { struct s { unsigned x:3, y:5, z:24; }; };\n"
        "struct B { struct s { unsigned x:4, y:4, z:24; }; };\n"
        'extern "C" { void f(A::s *p); void g(B::s *p); }\n',
    ],
)
def test_bit_fields_of_records_with_the_same_name_are_not_correct(header, tmp_path):
    (tmp_path / "one.h").write_text("struct s { unsigned x:3, y:5, z:24; };\nvoid f(struct s *p);\n")
    code, out, _ = cli("generate", "one.h", "--name", "x", "-o", "out", cwd=tmp_path)
    assert code == 0, out
    (tmp_path / "x.cpp").write_text(header)
    _, out, _ = cli("check", "x.cpp", "out/src/bindings.blood", cwd=tmp_path)
    assert not out["correct"], out


@pytest.mark.parametrize(
    "header, blood",
    [
        (
            "#define TWO(n) struct n { struct { long k; int a; } *x; struct { long k; float a; } *y; };\n"
            "TWO(t) void f(struct t *p);\n",
            struct("s", "k: i64, a: i32") + struct("t", "x: std.ffi.Ptr<s>, y: std.ffi.Ptr<s>") + one("fn f(mut p: t)"),
        ),
        (
            "void g(struct s { long k; int a; } *x);\nstruct s { long k; float a; };\nvoid h(struct s *x);\n",
            struct("mine", "k: i64, a: i32") + one("fn g(mut x: mine)\n    fn h(mut x: mine)"),
        ),
    ],
)
def test_records_that_clang_spells_alike_are_each_compared(header, blood, tmp_path):
    (tmp_path / "x.h").write_text(header)
    _, out = check(tmp_path, blood, tmp_path / "x.h")
    assert names(out["incorrect"]) and not {"s", "mine"} & set(names(out["correct"])), out


def test_a_name_declared_again_without_a_definition_is_no_other_record(tmp_path):
    (tmp_path / "x.cpp").write_text(
        "namespace gfx { struct vec2 { float x, y; }; }\nnamespace audio { struct vec2; }\n"
        "namespace ui { struct vec2 { double x, y; }; }\n"
        'extern "C" float len(gfx::vec2 v);\n'
    )
    _, out = check(tmp_path, struct("vec2", "x: f32, y: f32") + one("fn len(move v: vec2) -> f32"), tmp_path / "x.cpp")
    assert names(out["correct"]) == ["S.len", "vec2"], out


def test_a_struct_of_one_cpp_character_is_passed_as_it(tmp_path):
    (tmp_path / "x.cpp").write_text('struct w { char32_t c; };\nextern "C" w f(w x);\n')
    _, out = check(tmp_path, one("fn f(x: u32) -> u32"), tmp_path / "x.cpp")
    assert names(out["correct"]) == ["S.f"], out


def test_a_typed_alias_of_a_variadic_function_is_compared_as_declared(tmp_path):
    (tmp_path / "x.h").write_text(f'int f(const char *s, ...);\nint f_d(const char *s, double d) __asm__("{ASM}f");\n')
    blood = one('fn f_d(s: std.ffi.CStr, d: f64) -> i32 = "f"')
    _, out = check(tmp_path, blood, tmp_path / "x.h")
    assert names(out["correct"]) == ["S.f_d"], out


@needs_blood
def test_verify_compares_an_alias_with_its_own_declaration(tmp_path):
    (tmp_path / "x.h").write_text(f'long f(long a);\nint f_narrow(int a) __asm__("{ASM}f");\n')
    code, out, _ = cli("generate", "x.h", "--name", "x", "--allow", "f_*", "-o", "out", cwd=tmp_path)
    assert code == 0, out
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out


CPP_CONSTANTS = r"""#include <numbers>
#define INT 5
#define MASK 0xFFFFFFFFu
#define HALF 0.5f
#define TEXT "hi"
#define OPEN {
#define GONE 4
#undef GONE
#define HERE __LINE__
#define ALIAS ns::SPACE
#define SELF SELF
constexpr int SELF = 16;
constexpr unsigned long long BIG = 18446744073709551615ull;
constexpr signed char SMALL = -1;
const int PLAIN = 9;
int changes = 3;
extern const int ELSEWHERE;
struct Converts { constexpr operator int() const { return 2; } };
constexpr Converts CONVERTS{};
enum Color { RED = 1, BLUE = -2 };
enum class Scoped { SCOPED = 1 };
struct Holder { static constexpr int MEMBER = 1; };
constexpr int Holder::MEMBER;
constexpr int OVER = 1;
#define OVER 2
namespace ns { enum { WRAPPED = 3 }; }
#define WRAPPED WRAPPED
#define UNDONE 1
#undef UNDONE
namespace ns { constexpr int UNDONE = 8; }
#define PAIR 1, 2
namespace ns { constexpr int SPACE = 11; enum { ENUMERATOR = 12 }; constexpr int TWICE = 1; }
namespace other { constexpr int TWICE = 2; }
namespace { constexpr int HIDDEN = 14; }
extern "C" { constexpr int LINKED = 15; enum { LATER = 1 }; }
"""
# name -> (type, value, the value is one of a namespace, which may not be the one that Blood means)
CPP_VALUES = {
    "INT": ("i32", 5), "MASK": ("u32", 4294967295), "HALF": ("f32", 0.5), "TEXT": ("str", '"hi"'),
    "ALIAS": ("i32", 11), "SELF": ("i32", 16), "BIG": ("u64", 18446744073709551615), "SMALL": ("i8", -1),
    "PLAIN": ("i32", 9), "RED": ("i32", 1), "BLUE": ("i32", -2), "HIDDEN": ("i32", 14), "LINKED": ("i32", 15),
    "SPACE": ("i32", 11), "ENUMERATOR": ("i32", 12), "OVER": ("i32", 2), "WRAPPED": ("i32", 3), "UNDONE": ("i32", 8),
    "LATER": ("i32", 1),
}  # fmt: skip
CPP_UNKNOWN = ["OPEN", "GONE", "HERE", "ELSEWHERE", "CONVERTS", "TWICE", "PAIR"]
CPP_IGNORED = ["changes", "SCOPED", "MEMBER", "pi"]


def cpp_check(tmp_path, file, values):
    (tmp_path / file).write_text(CPP_CONSTANTS)
    text = "".join(f"const {name}: {kind} = {value}\n" for name, (kind, value) in values.items())
    (tmp_path / "x.blood").write_text(text + "".join(f"const {n}: i32 = 1\n" for n in CPP_UNKNOWN + CPP_IGNORED))
    extra = ["-D_ALLOW_COMPILER_AND_STL_VERSION_MISMATCH"] if sys.platform == "win32" else []
    out = cli("check", file, "x.blood", "--std=c++20", *extra, cwd=tmp_path)[1]
    return {kind: sorted(e["constant"] for e in out[kind]) for kind in ("correct", "incorrect", "unchecked")}


@pytest.mark.parametrize("file", ["x.hpp", "x.cpp", "x.mm"])
def test_constants_of_cpp(file, tmp_path):
    found = cpp_check(tmp_path, file, CPP_VALUES)
    assert found == {"correct": sorted(CPP_VALUES), "incorrect": [], "unchecked": sorted(CPP_UNKNOWN)}


@pytest.mark.parametrize("file", ["x.hpp", "x.cpp"])
def test_other_values_of_cpp_constants_are_not_correct(file, tmp_path):
    values = {n: (kind, '"no"' if kind == "str" else 7) for n, (kind, _) in CPP_VALUES.items()}
    # A source file has its own constants, except enumerators; a header may have others of that name in a namespace.
    sure = sorted(set(CPP_VALUES) - {"SPACE", "ENUMERATOR", "WRAPPED", "UNDONE"})
    sure = sure if file == "x.hpp" else ["BLUE", "LATER", "RED"]
    found = cpp_check(tmp_path, file, values)
    assert (found["correct"], found["incorrect"]) == ([], sure)


def test_cpp_that_cannot_evaluate_constants(tmp_path):
    (tmp_path / "x.hpp").write_text("#define A 1\n")
    (tmp_path / "x.blood").write_text("const A: i32 = 1\n")
    code, out, _ = cli("check", "x.hpp", "x.blood", "--std=c++98", cwd=tmp_path)
    assert (code, [e["constant"] for e in out["unchecked"]]) == (0, ["A"]), out


@pytest.mark.parametrize("file", ["x.h", "x.cpp"])
@pytest.mark.parametrize("first", [True, False])
def test_two_types_for_one_asm_symbol_are_not_correct(file, first, tmp_path):
    lines = [f'int a(int x) __asm__("{ASM}f");', f'long b(long x) __asm__("{ASM}f");'][:: 1 if first else -1]
    (tmp_path / file).write_text("".join(f"{x}\n" for x in lines))
    _, out = check(tmp_path, one('fn f(x: i32) -> i32\n    fn a(x: i32) -> i32 = "f"'), tmp_path / file)
    assert (names(out["correct"]), names(out["unchecked"])) == (["S.a"], ["S.f"]), out
    assert "different types" in out["unchecked"][0]["why"], out


def test_one_name_in_two_namespaces_for_one_asm_symbol(tmp_path):
    (tmp_path / "x.cpp").write_text(
        f'namespace p {{ int g(int) __asm__("{ASM}f"); }}\nnamespace q {{ long g(long) __asm__("{ASM}f"); }}\n'
    )
    _, out = check(tmp_path, one('fn g(x: i32) -> i32 = "f"'), tmp_path / "x.cpp")
    assert names(out["unchecked"]) == ["S.g"] and not out["correct"], out


def test_one_type_twice_for_one_asm_symbol(tmp_path):
    (tmp_path / "x.cpp").write_text(f'int a(int) __asm__("{ASM}f");\nint b(int y) noexcept __asm__("{ASM}f");\n')
    _, out = check(tmp_path, one("fn f(x: i32) -> i32"), tmp_path / "x.cpp")
    assert names(out["correct"]) == ["S.f"], out


def test_cpp_constants_beside_short_macros_and_member_definitions(tmp_path):
    (tmp_path / "x.hpp").write_text(
        "#define T 1\n#define P 2\n#define kind 3\n#define v 4\n#define k 7\nconstexpr int MEMBER = 5;\n"
        "struct S { static constexpr int MEMBER = 6; };\nconstexpr int S::MEMBER;\n"
    )
    (tmp_path / "x.blood").write_text("const MEMBER: i32 = 5\nconst T: i32 = 1\n")
    out = cli("check", "x.hpp", "x.blood", cwd=tmp_path)[1]
    assert sorted(e["constant"] for e in out["correct"]) == ["MEMBER", "T"], out


def test_a_macro_that_opens_a_bracket_does_not_reach_the_next_constant(tmp_path):
    (tmp_path / "x.hpp").write_text("#define OPEN {\n#define AFTER 2\n")
    (tmp_path / "x.blood").write_text("const OPEN: i32 = 1\nconst AFTER: i32 = 2\n")
    out = cli("check", "x.hpp", "x.blood", cwd=tmp_path)[1]
    assert [e["constant"] for e in out["correct"]] == ["AFTER"], out


def test_a_static_alias_does_not_compete_for_its_symbol(tmp_path):
    (tmp_path / "x.h").write_text(f'int a(int) __asm__("{ASM}f");\nstatic long b(long) __asm__("{ASM}f");\n')
    _, out = check(tmp_path, one("fn f(a: i32) -> i32"), tmp_path / "x.h")
    assert names(out["correct"]) == ["S.f"], out


def test_blood_enum_reports_enum_not_missing_declaration(tmp_path):
    (tmp_path / "x.h").write_text("enum color { RED, GREEN };\nint paint(enum color c);\nint draw(int m);\n")
    bindings = (
        "pub enum Color { Red, Green }\n"
        "extern service L {\n    fn paint(c: Color) -> i32\n    fn draw(m: Missing) -> i32\n}\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "x.h")
    assert (code, out["correct"], out["incorrect"]) == (0, [], []), out
    reasons = {e["function"]: e["why"] for e in out["unchecked"]}
    assert "without an integer @repr" in reasons["L.paint"], out
    assert reasons["L.draw"] == "m: Missing is not declared in the files given", out


def test_blood_enum_compared_in_signature_and_with_struct_flag(tmp_path):
    (tmp_path / "x.h").write_text(
        "enum color { RED = 0, GREEN = 2 };\n"
        "typedef enum { FLAG_A = 1, FLAG_B = 4 } flag_t;\n"
        "int paint(enum color c);\n"
        "int apply(flag_t f);\n"
    )
    ok_bindings = (
        "@repr(i32) @derive(Copy)\npub enum Color { Red = 0, Green = 2 }\n"
        "@repr(i32) @derive(Copy)\npub enum Flag { A = 1, B = 4 }\n"
        "extern service L {\n    fn paint(c: Color) -> i32\n    fn apply(f: Flag) -> i32\n}\n"
    )
    code, out = check(tmp_path, ok_bindings, tmp_path / "x.h")
    assert (code, names(out["correct"]), out["incorrect"], out["unchecked"]) == (0, ["L.paint", "L.apply"], [], []), out

    # Wrong variant discriminant
    bad_val = (
        "@repr(i32) @derive(Copy)\npub enum Color { Red = 0, Green = 1 }\n"
        "extern service L { fn paint(c: Color) -> i32 }\n"
    )
    code, out = check(tmp_path, bad_val, tmp_path / "x.h")
    assert code == 1 and names(out["incorrect"]) == ["L.paint"], out
    assert "Green is 1 in Blood, GREEN is 2 in C" in out["incorrect"][0]["differences"][0], out

    # Wrong @repr width
    bad_width = (
        "@repr(u8) @derive(Copy)\npub enum Color { Red = 0, Green = 2 }\n"
        "extern service L { fn paint(c: Color) -> i32 }\n"
    )
    code, out = check(tmp_path, bad_width, tmp_path / "x.h")
    assert code == 1 and names(out["incorrect"]) == ["L.paint"], out
    assert "@repr(u8)" in out["incorrect"][0]["differences"][0], out

    # Uncomparable enums (payload variant and non-literal discriminant) stay unchecked
    uncomparable = (
        "@repr(i32)\npub enum Payload { One(i32), Two }\n"
        "@repr(i32)\npub enum Expr { Red = OTHER, Green = 2 }\n"
        "extern service L {\n    fn paint(c: Payload) -> i32\n    fn apply(f: Expr) -> i32\n}\n"
    )
    code, out = check(tmp_path, uncomparable, tmp_path / "x.h")
    assert (code, out["correct"], out["incorrect"], names(out["unchecked"])) == (0, [], [], ["L.paint", "L.apply"]), out

    # Standalone --struct BloodEnum=CEnum
    (tmp_path / "only_enum.blood").write_text("@repr(i32)\npub enum Color { Red = 0, Green = 2 }\n")
    code, out, _ = cli("check", "x.h", "only_enum.blood", "--struct", "Color=enum color", cwd=tmp_path)
    assert code == 0 and [e["enum"] for e in out["correct"]] == ["Color"], out
    (tmp_path / "bad_enum.blood").write_text("@repr(i32)\npub enum Color { Red = 0, Green = 1 }\n")
    code, out, _ = cli("check", "x.h", "bad_enum.blood", "--struct", "Color=color", cwd=tmp_path)
    assert code == 1 and [e["enum"] for e in out["incorrect"]] == ["Color"], out


def test_overflowing_from_bits_enum_discriminant(tmp_path):
    (tmp_path / "x.h").write_text("enum color { RED };\nint paint(enum color c);\n")
    bindings = (
        "@repr(i32)\npub enum Color { Red = std.f32.from_bits(4294967296u32) }\n"
        "extern service L { fn paint(c: Color) -> i32 }\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "x.h")
    assert code == 0 and names(out["unchecked"]) == ["L.paint"], out
    assert "non-literal discriminant" in out["unchecked"][0]["why"], out


@pytest.mark.parametrize("c_type, expected", [("int", "correct"), ("float", "incorrect")])
def test_refined_struct_field(tmp_path, c_type, expected):
    blood = "type Percent = i32 where self <= 100\n" + struct("Score", "a: Percent")
    result = judge(
        tmp_path, f"struct Score {{ {c_type} a; }}; void f(struct Score s);", blood + one('fn f(move s: Score) = "f"')
    )
    assert result["Score"][0] == result["S.f"][0] == expected, result


def test_refined_struct_field_in_namespace(tmp_path):
    blood = (
        "namespace first\ntype Value = f32 where self >= 0.0f32\n"
        "namespace second\n" + struct("Pair", "x: first.Value, y: Value") + "type Value = i32 where self >= 0\n"
    )
    result = judge(tmp_path, "struct Pair { float x; int y; };", blood)
    assert result["Pair"][0] == "correct", result


def test_non_scalar_refined_struct_field(tmp_path):
    blood = struct("Point", "x: i32") + "type Positive = Point where self.x > 0\n" + struct("Box", "p: Positive")
    result = judge(tmp_path, "struct Point { int x; }; struct Box { struct Point p; };", blood)
    assert result["Box"][0] == "unchecked", result


@pytest.mark.parametrize(
    "fields, tail, expected",
    [
        ("n: i64", "char", "incorrect"),
        ("n: f32", "char", "incorrect"),
        ("n: i32", "char", "unchecked"),
        ("n: i32", "double", "unchecked"),  # the array changes the alignment of the C struct
        ("n: f32, extra: i32", "char", "incorrect"),
        ("n: i32, extra: i32", "char", "unchecked"),
    ],
)
def test_fixed_fields_before_flexible_array(tmp_path, fields, tail, expected):
    c = f"struct msg {{ int n; {tail} data[]; }}; void f(struct msg *m);"
    result = judge(tmp_path, c, struct("msg", fields) + one("fn f(mut m: msg)"))
    for entry in ("msg", "S.f"):
        verdict, why = result[entry]
        assert verdict == expected, result
        if expected == "unchecked":
            assert "flexible array member data" in why, result
        else:
            assert "byte 0" in why, result


@pytest.mark.parametrize("fields", ["n: i32", "n: i32, flags: f32"])
def test_second_fixed_field_missing_or_wrong(tmp_path, fields):
    c = "struct msg { int n, flags; char data[]; }; void f(struct msg *m);"
    result = judge(tmp_path, c, struct("msg", fields) + one("fn f(mut m: msg)"))
    for entry in ("msg", "S.f"):
        verdict, why = result[entry]
        assert verdict == "incorrect" and "byte 4" in why, result


def test_oversized_opaque_buffer_behind_pointer(tmp_path):
    c = (
        "typedef struct { char opaque[80]; } actions_t;\n"
        "typedef union { char __size[40]; long __align; } mutex_t;\n"
        "int actions_init(actions_t *a);\n"
        "int actions_use(const actions_t *a);\n"
        "int mutex_init(mutex_t *m);\n"
    )
    blood = (
        struct("Actions", "words: [u64; 12]")
        + "pub struct Wrapper { raw: Actions }\n"
        + struct("Mutex", "words: [u64; 8]")
        + one(
            "fn actions_init(mut a: Actions) -> i32\n"
            "    fn actions_use(a: Option<Actions>) -> i32\n"
            "    fn mutex_init(m: std.ffi.MutPtr<Mutex>) -> i32"
        )
    )
    (tmp_path / "case.h").write_text(c)
    code, out = check(tmp_path, blood, tmp_path / "case.h")
    assert (code, out["ok"], out["incorrect"], out["unchecked"]) == (0, True, [], []), out
    notes = {e.get("function") or e["struct"]: e.get("not_stated", []) for e in out["correct"]}
    assert set(notes) == {"S.actions_init", "S.actions_use", "S.mutex_init", "Actions", "Mutex"}
    assert any("opaque buffer" in note for note in notes["S.actions_init"]), notes
    assert any("opaque buffer" in note for note in notes["Actions"]), notes
    assert any("opaque buffer" in note for note in notes["S.mutex_init"]), notes

    # Passing read-only to a non-const pointer still reports unchecked.
    readonly = struct("Actions", "words: [u64; 12]") + one("fn actions_init(a: Actions) -> i32")
    report = judge(tmp_path, c, readonly)
    assert report["S.actions_init"][0] == "unchecked", report


@pytest.mark.parametrize(
    "c, blood, entry",
    [
        (
            "typedef struct { char opaque[80]; } actions_t; int actions_init(actions_t *a);",
            struct("Actions", "words: [u64; 8]") + one("fn actions_init(mut a: Actions) -> i32"),
            "S.actions_init",
        ),
        (
            "typedef struct { long words_c[10]; } actions_t; int actions_init(actions_t *a);",
            struct("Actions", "bytes: [u8; 96]") + one("fn actions_init(mut a: Actions) -> i32"),
            "S.actions_init",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; int actions_take(actions_t a);",
            struct("Actions", "words: [u64; 12]") + one("fn actions_take(move a: Actions) -> i32"),
            "S.actions_take",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; "
            "int actions_init(actions_t *a); int actions_take(actions_t a);",
            struct("Actions", "words: [u64; 12]")
            + one("fn actions_init(mut a: Actions) -> i32\n    fn actions_take(move a: Actions) -> i32"),
            "S.actions_init",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; actions_t *actions_get(void);",
            struct("Actions", "words: [u64; 12]") + one("fn actions_get() -> std.ffi.Ptr<Actions>"),
            "S.actions_get",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; "
            "int actions_init(actions_t *a); actions_t *actions_get(void);",
            struct("Actions", "words: [u64; 12]")
            + one("fn actions_init(mut a: Actions) -> i32\n    fn actions_get() -> std.ffi.Ptr<Actions>"),
            "S.actions_init",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; void actions_each(void (*cb)(actions_t *a));",
            struct("Actions", "words: [u64; 12]") + one("fn actions_each(cb: std.ffi.CFn<fn(mut Actions)>)"),
            "S.actions_each",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; "
            "void actions_each(const actions_t *a, void (*cb)(const actions_t *a));",
            struct("Actions", "words: [u64; 12]")
            + one("fn actions_each(a: Actions, cb: std.ffi.CFn<fn(std.ffi.Ptr<Actions>)>)"),
            "S.actions_each",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; int actions_out(actions_t **out);",
            struct("Actions", "words: [u64; 12]") + one("fn actions_out(mut out: std.ffi.Ptr<Actions>) -> i32"),
            "S.actions_out",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; int actions_out(actions_t **out);",
            struct("Actions", "words: [u64; 12]")
            + one("fn actions_out(out: std.ffi.MutPtr<std.ffi.Ptr<Actions>>) -> i32"),
            "S.actions_out",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; int actions_many(actions_t *a, size_t n);",
            struct("Actions", "words: [u64; 12]") + one("fn actions_many(mut a: [Actions]) -> i32"),
            "S.actions_many",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; int actions_many(actions_t *a);",
            struct("Actions", "words: [u64; 12]") + one("fn actions_many(@ptr mut a: [Actions]) -> i32"),
            "S.actions_many",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; int actions_arr(actions_t (*a)[2]);",
            struct("Actions", "words: [u64; 12]") + one("fn actions_arr(a: std.ffi.MutPtr<[Actions; 2]>) -> i32"),
            "S.actions_arr",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; int actions_arr(actions_t a[]);",
            struct("Actions", "words: [u64; 12]") + one("fn actions_arr(mut a: Actions) -> i32"),
            "S.actions_arr",
        ),
        (
            "typedef struct { char opaque[80]; } actions_t; "
            "typedef struct { actions_t a; int x; } wrap_t; int wrap_init(wrap_t *w);",
            struct("Actions", "words: [u64; 12]")
            + struct("Wrap", "a: Actions, x: i32")
            + one("fn wrap_init(mut w: Wrap) -> i32"),
            "S.wrap_init",
        ),
        (
            "typedef struct { char data[80]; } buf_t; int buf_init(buf_t *b);",
            struct("Buf", "data: [u8; 96]") + one("fn buf_init(mut b: Buf) -> i32"),
            "S.buf_init",
        ),
        (
            "typedef struct { int a; } small_t; int small_init(small_t *s);",
            struct("Small", "x: u64, y: u64") + one("fn small_init(mut s: Small) -> i32"),
            "S.small_init",
        ),
    ],
    ids=[
        "smaller",
        "under-aligned",
        "by-value",
        "mixed-pointer-and-by-value",
        "returned-pointer",
        "mixed-input-and-returned-pointer",
        "callback-mut-struct",
        "callback-pointer",
        "out-param-mut-ptr",
        "out-param-double-ptr",
        "slice",
        "ptr-slice",
        "pointer-to-array",
        "incomplete-array-param",
        "embedded-in-repr-c-struct",
        "names-c-member",
        "scalar-fields",
    ],
)
def test_oversized_opaque_buffer_rejects_unsafe_cases(c, blood, entry, tmp_path):
    report = judge(tmp_path, c, blood)
    assert report[entry][0] == "incorrect", report


def test_option_str_return_and_bare_str_reason(tmp_path):
    (tmp_path / "x.h").write_text(
        "const char *get_const(const char *s);\n"
        "char *get_mut(void);\n"
        "int get_int(void);\n"
        "int *get_int_ptr(void);\n"
        "void *get_void_ptr(void);\n"
        "void take_str(const char *s);\n"
        "const char *bare_return(void);\n"
        "void with_cb(const char *(*cb)(void));\n"
    )
    bindings = (
        "extern service C {\n"
        "    fn get_const(s: std.ffi.CStr) -> Option<str>\n"
        "    fn get_mut() -> Option<str>\n"
        "    fn get_int() -> Option<str>\n"
        "    fn get_int_ptr() -> Option<str>\n"
        "    fn get_void_ptr() -> Option<str>\n"
        "    fn take_str(s: str)\n"
        "    fn bare_return() -> str\n"
        "    fn with_cb(cb: std.ffi.CFn<fn() -> Option<str>>)\n"
        "}\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "x.h")
    assert code == 1, out
    assert names(out["correct"]) == ["C.get_const", "C.get_mut"], out
    assert names(out["incorrect"]) == ["C.get_int", "C.get_int_ptr", "C.get_void_ptr"], out
    reasons = {e["function"]: e["why"] for e in out["unchecked"]}
    assert set(reasons) == {"C.take_str", "C.bare_return", "C.with_cb"}, out
    assert "std.ffi.CStr" in reasons["C.take_str"] and "[u8]" in reasons["C.take_str"], out
    assert "not declared" not in reasons["C.take_str"], out
    assert "std.ffi.CStr" in reasons["C.bare_return"] and "[u8]" in reasons["C.bare_return"], out


def test_non_decimal_array_lengths(tmp_path):
    (tmp_path / "x.h").write_text("struct Buf { unsigned char data[16]; };\n")
    for literal in ("0x10", "0X10", "0x1_0", "0o20", "0O20", "0b10000", "0B1_0000"):
        bindings = f"@repr(C)\nstruct Buf {{ data: [u8; {literal}] }}\n"
        code, out = check(tmp_path, bindings, tmp_path / "x.h", "--struct", "Buf=struct Buf")
        assert (code, names(out["correct"]), out["incorrect"], out["unchecked"]) == (0, ["Buf"], [], []), (literal, out)

    mismatch = "@repr(C)\nstruct Buf { data: [u8; 0x11] }\n"
    code, out = check(tmp_path, mismatch, tmp_path / "x.h", "--struct", "Buf=struct Buf")
    assert code == 1 and names(out["incorrect"]) == ["Buf"] and out["unchecked"] == [], out

    for bad in ("16usize", "0x10usize", "0x_", "0_x10", "0o8", "0b2"):
        bindings = f"@repr(C)\nstruct Buf {{ data: [u8; {bad}] }}\n"
        code, out = check(tmp_path, bindings, tmp_path / "x.h", "--struct", "Buf=struct Buf")
        assert code == 0 and out["correct"] == [] and out["incorrect"] == [], (bad, out)
        assert f"array length {bad}" in out["unchecked"][0]["why"], (bad, out)


def test_slice_length_mismatch_diagnostics(tmp_path):
    (tmp_path / "x.h").write_text(
        "#include <stddef.h>\n"
        "int run(const float *flat, size_t len, int ch, int n);\n"
        "int size_of(const char *s, size_t n, float *out);\n"
        "int fill(float *out, int n);\n"
        "int short_call(const float *flat, size_t len, int ch);\n"
    )
    bindings = (
        "extern service C {\n"
        "    fn run(@ptr flat: [f32], ch: i32, n: i32) -> i32\n"
        "    fn size_of(s: [u8], mut out: [f32]) -> i32\n"
        "    fn fill(mut out: [f32], n: i32) -> i32\n"
        "    fn short_call(@ptr flat: [f32], len: std.ffi.CSize) -> i32\n"
        "}\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "x.h")
    assert code == 1 and not out["correct"] and not out["unchecked"], out
    diffs = {e["function"]: e["differences"] for e in out["incorrect"]}

    assert diffs["C.run"] == [
        "flat: @ptr omits the slice length, and C takes size_t after it; remove @ptr",
    ], diffs["C.run"]
    assert diffs["C.size_of"] == [
        "out: [f32] passes a pointer and a size_t, and C has no size_t after it; add @ptr",
    ], diffs["C.size_of"]
    assert diffs["C.fill"] == [
        "out: [f32] passes a pointer and a size_t, and C has no size_t after it; add @ptr",
    ], diffs["C.fill"]
    # Explicit CSize length after @ptr is kept; only the missing trailing argument is reported.
    assert diffs["C.short_call"] == ["Blood passes 2 arguments, C takes 3"], diffs["C.short_call"]


def test_parenthesized_float_constants(tmp_path):
    (tmp_path / "x.h").write_text(
        "#define POS (1.5)\n"
        "#define NEG (-1.5)\n"
        "#define POS_F (1.5f)\n"
        "#define NEG_F (-1.5f)\n"
        "#define SCI (-1.5e-2)\n"
        "#define HEX (-0x1.8p+1)\n"
    )
    bindings = (
        "const POS: f64 = (1.5)\n"
        "const NEG: f64 = -(1.5)\n"
        "const POS_F: f32 = +(1.5)\n"
        "const NEG_F: f32 = -((1.5f32))\n"
        "const SCI: f64 = -(1.5e-2)\n"
        "const HEX: f64 = -(0x1.8p+1)\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "x.h")
    assert (code, [e["constant"] for e in out["correct"]], out["incorrect"], out["unchecked"]) == (
        0,
        ["POS", "NEG", "POS_F", "NEG_F", "SCI", "HEX"],
        [],
        [],
    ), out

    # Nested parens and double negation evaluate accurately; mismatches are caught.
    nested = (
        "const POS: f64 = ((1.5))\nconst POS_F: f32 = -(-1.5f32)\nconst NEG: f64 = (1.5)\nconst NEG_F: f32 = +(1.5)\n"
    )
    code, out = check(tmp_path, nested, tmp_path / "x.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        out["unchecked"],
    ) == (
        1,
        ["POS", "POS_F"],
        ["NEG", "NEG_F"],
        [],
    ), out

    # Malformed or unbalanced parenthesized floats stay unchecked without crashing.
    for bad in ("(1.5", "(1.5))", "()"):
        code, out = check(tmp_path, f"const POS: f64 = {bad}\n", tmp_path / "x.h")
        assert (code, out["correct"], out["incorrect"], [e["constant"] for e in out["unchecked"]]) == (
            0,
            [],
            [],
            ["POS"],
        ), (bad, out)


def test_float_arithmetic_constants(tmp_path):
    (tmp_path / "x.h").write_text(
        "#define HALF (1.0 / 2.0)\n"
        "#define SIX (2.0 * 3.0)\n"
        "#define SUM (1.0 + 2.5)\n"
        "#define PAREN ((1.5) + (1.5))\n"
        "#define NEG (1.0 + -2.0)\n"
        "#define PREC ((1.0 + 2.0) * 3.0)\n"
        "#define HEX_MUL (0x1p2 * 2.0)\n"
        "#define THIRD (1.0f / 3.0f)\n"
        "#define WRONG 2.0\n"
    )
    bindings = (
        "const HALF: f64 = 1.0 / 2.0\n"
        "const SIX: f64 = 2.0 * 3.0\n"
        "const SUM: f64 = 1.0 + 2.5\n"
        "const PAREN: f64 = (1.5) + (1.5)\n"
        "const NEG: f64 = 1.0 + -2.0\n"
        "const PREC: f64 = (1.0 + 2.0) * 3.0\n"
        "const HEX_MUL: f64 = 0x1p2 * 2.0\n"
        "const THIRD: f32 = 1.0f32 / 3.0f32\n"
        "const WRONG: f64 = 1.0 + 2.0\n"
        "const DIV_ZERO: f64 = 1.0 / 0.0\n"
    )
    (tmp_path / "z.h").write_text("#define DIV_ZERO 0.0\n")
    code, out = check(tmp_path, bindings, tmp_path / "x.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        [e["constant"] for e in out["unchecked"]],
    ) == (
        1,
        ["HALF", "SIX", "SUM", "PAREN", "NEG", "PREC", "HEX_MUL", "THIRD"],
        ["WRONG"],
        [],
    ), out
    code, out = check(tmp_path, "const DIV_ZERO: f64 = 1.0 / 0.0\n", tmp_path / "z.h")
    assert (code, out["correct"], out["incorrect"], [e["constant"] for e in out["unchecked"]]) == (
        0,
        [],
        [],
        ["DIV_ZERO"],
    ), out


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("f64", "5.0 % 2.0", 1.0),
        ("f32", "5.5f32 % 2.0f32", 1.5),
        ("f64", "-5.5 % 2.0", -1.5),
        ("f64", "5.5 % -2.0", 1.5),
        ("f64", "(10.0 + 1.0) % 4.0", 3.0),
        ("f64", "10.0 - 5.0 % 2.0", 9.0),
        ("f64", "11.0 % 3.0 * 2.0", 4.0),
        ("f64", "5.0 % 0.0", None),
    ],
)
def test_float_remainder_constants(kind, expr, expected):
    (constant,) = source.constants([f"const A: {kind} = {expr}\n"])
    assert constant.value == expected


def test_method_signed_receivers():
    constants = source.constants(
        [
            "const X: i32 = 5i32;\n"
            "const NAME: i32 = -X .to_u8().to_i32();\n"
            "const LITERAL: i32 = - 5i32.to_u8().to_i32();\n"
            "const PARENS: i32 = -(5i32).to_u8().to_i32();\n"
        ]
    )
    assert [c.value for c in constants] == [5, -5, 251, -5]


def test_method_on_signed_alias():
    constants = source.constants(
        [
            "const X: f64 = -1.5f64;\n"
            "const A: f64 = X;\n"
            "const C: i32 = A .to_i32();\n"
            "const B: f64 = -X;\n"
            "const D: i32 = B .to_i32();\n"
        ]
    )
    assert [c.value for c in constants] == [-1.5, -1.5, -1, 1.5, 1]


def test_int_comparison_constants(tmp_path):
    (tmp_path / "x.h").write_text(
        "#define SAME 1\n"
        "#define GREATER 1\n"
        "#define DIFF 0\n"
        "#define NEQ 1\n"
        "#define GE 1\n"
        "#define LE 1\n"
        "#define COMBO 1\n"
        "#define BAD 1\n"
    )
    bindings = (
        "const SAME: bool = 1i32 == 1i32\n"
        "const GREATER: bool = 2i32 > 1i32\n"
        "const DIFF: bool = 1i32 == 2i32\n"
        "const NEQ: bool = 1i32 != 2i32\n"
        "const GE: bool = 2u32 >= 2u32\n"
        "const LE: bool = 1u32 <= 2u32\n"
        "const COMBO: bool = 1i32 < 2i32 && 3i32 > 2i32\n"
        "const BAD: bool = 1i32 > 2i32\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "x.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        out["unchecked"],
    ) == (
        1,
        ["SAME", "GREATER", "DIFF", "NEQ", "GE", "LE", "COMBO"],
        ["BAD"],
        [],
    ), out


def test_bool_comparison_constants(tmp_path):
    (tmp_path / "x.h").write_text("#define SAME 1\n#define DIFF 1\n#define WRONG 0\n#define MIXED 1\n")
    bindings = (
        "const SAME: bool = true == true\n"
        "const DIFF: bool = true != false\n"
        "const WRONG: bool = SAME == DIFF\n"
        "const MIXED: bool = true == 1\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "x.h")
    assert code == 1, out
    assert [e["constant"] for e in out["correct"]] == ["SAME", "DIFF"]
    assert [e["constant"] for e in out["incorrect"]] == ["WRONG"]
    assert [e["constant"] for e in out["unchecked"]] == ["MIXED"]


def test_integer_references_preserve_the_declared_type(tmp_path):
    header = tmp_path / "mask.h"
    header.write_text(
        "#define MASK 0xF0\n#define INV ((unsigned char)~MASK)\n"
        "#define NEG (-1)\n#define ALIAS NEG\n#define BYTE ((unsigned char)ALIAS)\n"
    )
    bindings = (
        "const MASK: u8 = 0xF0u8\n"
        "const INV: u32 = (~MASK).to_u32()\n"
        "const NEG: i8 = -1i8\n"
        "const ALIAS: i8 = NEG\n"
        "const BYTE: u8 = ALIAS.to_u8()\n"
    )
    code, out = check(tmp_path, bindings, header)
    assert code == 0, out
    assert [e["constant"] for e in out["correct"]] == ["MASK", "INV", "NEG", "ALIAS", "BYTE"]
    assert out["incorrect"] == out["unchecked"] == []


def test_const_references_other_consts(tmp_path):
    (tmp_path / "x.h").write_text(
        "#define READ (1 << 0)\n"
        "#define WRITE (1 << 1)\n"
        "#define RW (READ | WRITE)\n"
        "#define BASE 4\n"
        "#define TWICE (BASE * 2)\n"
        "#define FWD 2\n"
        "#define LATER 2\n"
        "#define CYC_A 1\n"
        "#define CYC_B 1\n"
    )
    bindings = (
        "const READ: u32 = 1 << 0\n"
        "const WRITE: u32 = 1 << 1\n"
        "const RW: u32 = READ | WRITE\n"
        "const BASE: i32 = 4\n"
        "const TWICE: i32 = BASE * 2\n"
        "const FWD: i32 = LATER\n"
        "const LATER: i32 = 2\n"
        "const CYC_A: i32 = CYC_B\n"
        "const CYC_B: i32 = CYC_A\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "x.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        out["incorrect"],
        [e["constant"] for e in out["unchecked"]],
    ) == (
        0,
        ["READ", "WRITE", "RW", "BASE", "TWICE", "FWD", "LATER"],
        [],
        ["CYC_A", "CYC_B"],
    ), out


def test_negative_constant_references():
    constants = source.constants(["const LOW: i32 = -5i32\nconst FIRST: i32 = LOW\nconst HIGH: i32 = -LOW\n"])
    assert [c.value for c in constants] == [-5, -5, 5]


def test_check_float_exponent_underscores(tmp_path):
    """Decimal float constants with underscores in exponents are checked."""
    (tmp_path / "exp.h").write_text("#define BIG 1.0e10\n#define BIG_DEC 1000.0e10\n#define SMALL 1.0e-10\n")
    bindings = "const BIG: f64 = 1e+1_0\nconst BIG_DEC: f64 = 1_000.0e+1_0\nconst SMALL: f64 = 1e-1_0\n"
    code, out = check(tmp_path, bindings, tmp_path / "exp.h")
    assert (code, [e["constant"] for e in out["correct"]], out["incorrect"], out["unchecked"]) == (
        0,
        ["BIG", "BIG_DEC", "SMALL"],
        [],
        [],
    ), out


def test_float_comparison_constants(tmp_path):
    """Typed floating-point comparison const expressions are evaluated."""
    (tmp_path / "x.h").write_text(
        "#define LT_F32 1\n"
        "#define LE_F32 1\n"
        "#define GT_F32 0\n"
        "#define GE_F32 1\n"
        "#define EQ_F32 1\n"
        "#define NE_F32 1\n"
        "#define LT_F64 1\n"
        "#define LE_F64 1\n"
        "#define GT_F64 1\n"
        "#define GE_F64 1\n"
        "#define EQ_F64 1\n"
        "#define NE_F64 1\n"
        "#define ARITH_CMP 1\n"
        "#define REM_CMP 1\n"
        "#define EXP_CMP 1\n"
        "#define HEX_CMP 1\n"
        "#define COMBO_AND 1\n"
        "#define COMBO_OR 1\n"
        "#define COMBO_NOT 1\n"
        "#define BASE_F64 1.5\n"
        "#define REF_CMP 1\n"
        "#define WRONG 1\n"
        "#define UNTYPED_LT 1\n"
        "#define UNTYPED_EQ 1\n"
        "#define HALF_TYPED 1\n"
        "#define MISMATCH 1\n"
        "#define MIXED_INT 1\n"
    )
    bindings = (
        "const LT_F32: bool = 1.0f32 < 2.0f32\n"
        "const LE_F32: bool = 1.0f32 <= 1.0f32\n"
        "const GT_F32: bool = 1.0f32 > 2.0f32\n"
        "const GE_F32: bool = 2.0f32 >= 2.0f32\n"
        "const EQ_F32: bool = 1.5f32 == 1.5f32\n"
        "const NE_F32: bool = 1.0f32 != 2.0f32\n"
        "const LT_F64: bool = -2.0f64 < -1.0f64\n"
        "const LE_F64: bool = 2.0f64 <= 2.0f64\n"
        "const GT_F64: bool = 2.0f64 > 1.0f64\n"
        "const GE_F64: bool = 2.0f64 >= 2.0f64\n"
        "const EQ_F64: bool = 1.0f64 == 1.0f64\n"
        "const NE_F64: bool = 1.0f64 != 2.0f64\n"
        "const ARITH_CMP: bool = (1.0f64 + 2.0f64) == 3.0f64\n"
        "const REM_CMP: bool = (5.0f64 % 2.0f64) == 1.0f64\n"
        "const EXP_CMP: bool = 1.0e-2f64 < 1.0e+1f64\n"
        "const HEX_CMP: bool = 0x1.8p0f64 == 1.5f64\n"
        "const COMBO_AND: bool = 1.0f64 < 2.0f64 && 2.0f32 > 1.0f32\n"
        "const COMBO_OR: bool = 2.0f64 < 1.0f64 || 1.0f32 == 1.0f32\n"
        "const COMBO_NOT: bool = !(2.0f64 < 1.0f64)\n"
        "const BASE_F64: f64 = 1.5\n"
        "const REF_CMP: bool = BASE_F64 < 2.0f64\n"
        "const WRONG: bool = 2.0f64 < 1.0f64\n"
        "const UNTYPED_LT: bool = 1.0 < 2.0\n"
        "const UNTYPED_EQ: bool = 1.0 == 1.0\n"
        "const HALF_TYPED: bool = 1.0f64 < 2.0\n"
        "const MISMATCH: bool = 1.0f32 == 1.0f64\n"
        "const MIXED_INT: bool = 1.0f64 == 1i32\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "x.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        [e["constant"] for e in out["unchecked"]],
    ) == (
        1,
        [
            "LT_F32",
            "LE_F32",
            "GT_F32",
            "GE_F32",
            "EQ_F32",
            "NE_F32",
            "LT_F64",
            "LE_F64",
            "GT_F64",
            "GE_F64",
            "EQ_F64",
            "NE_F64",
            "ARITH_CMP",
            "REM_CMP",
            "EXP_CMP",
            "HEX_CMP",
            "COMBO_AND",
            "COMBO_OR",
            "COMBO_NOT",
            "BASE_F64",
            "REF_CMP",
            "HALF_TYPED",
        ],
        ["WRONG"],
        ["UNTYPED_LT", "UNTYPED_EQ", "MISMATCH", "MIXED_INT"],
    ), out


def test_check_const_if_else_expressions(tmp_path):
    """Top-level constant if/else expressions are evaluated; missing else or unsupported conditions stay unchecked."""
    (tmp_path / "cond.h").write_text(
        "#define FLAG_T 1\n"
        "#define FLAG_F 2\n"
        "#define CMP_T 10\n"
        "#define CMP_F 20\n"
        "#define LOGIC 7\n"
        "#define FLOAT_CMP 3\n"
        "#define NESTED 42\n"
        "#define ELSE_IF 30\n"
        "#define EXPR_BRANCH 12\n"
        "#define FLOAT_BRANCH 1.5\n"
        "#define BOOL_BRANCH 1\n"
        "#define REF_FLAG 1\n"
        "#define REF_IF 99\n"
        "#define WRONG 999\n"
        "#define NO_ELSE 1\n"
        "#define BAD_COND 1\n"
        "#define BAD_BRANCH 1\n"
        "#define TRAILING 3\n"
        "#define ELSE_IF_NO_ELSE 1\n"
    )
    bindings = (
        "const FLAG_T: i32 = if true { 1 } else { 2 }\n"
        "const FLAG_F: i32 = if false { 1 } else { 2 }\n"
        "const CMP_T: i32 = if 1i32 < 2i32 { 10 } else { 20 }\n"
        "const CMP_F: i32 = if 2i32 < 1i32 { 10 } else { 20 }\n"
        "const LOGIC: i32 = if !false && (1i32 == 1i32) { 7 } else { 8 }\n"
        "const FLOAT_CMP: i32 = if 1.0f64 < 2.0f64 { 3 } else { 4 }\n"
        "const NESTED: i32 = if true { if false { 1 } else { 42 } } else { 0 }\n"
        "const ELSE_IF: i32 = if false { 10 } else if true { 30 } else { 40 }\n"
        "const EXPR_BRANCH: i32 = if true { 4 * 3 } else { 0 }\n"
        "const FLOAT_BRANCH: f64 = if true { 1.5 } else { 2.5 }\n"
        "const BOOL_BRANCH: bool = if 1i32 < 2i32 { true } else { false }\n"
        "const REF_FLAG: bool = true\n"
        "const REF_IF: i32 = if REF_FLAG { 99 } else { 0 }\n"
        "const WRONG: i32 = if true { 1 } else { 2 }\n"
        "const NO_ELSE: i32 = if true { 1 }\n"
        "const BAD_COND: i32 = if unknown_flag() { 1 } else { 2 }\n"
        "const BAD_BRANCH: i32 = if true { unknown_val() } else { 2 }\n"
        "const TRAILING: i32 = if true { 1 } else { 2 } + 2\n"
        "const ELSE_IF_NO_ELSE: i32 = if true { 1 } else if false { 2 }\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "cond.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        [e["constant"] for e in out["unchecked"]],
    ) == (
        1,
        [
            "FLAG_T",
            "FLAG_F",
            "CMP_T",
            "CMP_F",
            "LOGIC",
            "FLOAT_CMP",
            "NESTED",
            "ELSE_IF",
            "EXPR_BRANCH",
            "FLOAT_BRANCH",
            "BOOL_BRANCH",
            "REF_FLAG",
            "REF_IF",
            "TRAILING",
        ],
        ["WRONG"],
        ["NO_ELSE", "BAD_COND", "BAD_BRANCH", "ELSE_IF_NO_ELSE"],
    ), out


def test_multiline_const_expressions(tmp_path):
    """Multi-line const expressions with leading/trailing operators or parens are checked."""
    (tmp_path / "ml.h").write_text("#define A 3\n#define B 3\n#define C 3\n#define D 3\n#define BAD 9\n")
    bindings = (
        "const A: i32 = 1\n"
        "    | 2\n"
        "const B: i32 = (\n"
        "    1 | 2\n"
        ")\n"
        "const C: i32 = 1 |\n"
        "    2\n"
        "const D: i32 = (1\n"
        "    | 2)\n"
        "const BAD: i32 = 1\n"
        "    | 2\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "ml.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        out["unchecked"],
    ) == (1, ["A", "B", "C", "D"], ["BAD"], []), out


def test_c_static_const_scalar_constants(tmp_path):
    """C static const scalar declarations are compared against Blood const declarations."""
    (tmp_path / "sc.h").write_text(
        "static const int MY_LIMIT = 100;\n"
        "static const int MY_BAD = 42;\n"
        "static const double MY_RATIO = 1.5;\n"
        "#define MY_OTHER 100\n"
    )
    bindings = (
        "const MY_LIMIT: i32 = 100\nconst MY_BAD: i32 = 41\nconst MY_RATIO: f64 = 1.5\nconst MY_OTHER: i32 = 100\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "sc.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        out["unchecked"],
    ) == (1, ["MY_LIMIT", "MY_RATIO", "MY_OTHER"], ["MY_BAD"], []), out


def test_byte_string_array_constants(tmp_path):
    """Byte-string array constants like b\"hi\" are compared against C string macros."""
    (tmp_path / "bs.h").write_text('#define TAG "hi"\n#define ESC "a\\nb\\x41"\n#define BAD "yo"\n#define UNSUP "x"\n')
    bindings = (
        'const TAG: [u8; 2] = b"hi"\n'
        'const ESC: [u8; 4] = b"a\\nb\\x41"\n'
        'const BAD: [u8; 2] = b"hi"\n'
        'const UNSUP: [u8; 1] = b"\\u{41}"\n'
    )
    code, out = check(tmp_path, bindings, tmp_path / "bs.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        [e["constant"] for e in out["unchecked"]],
    ) == (1, ["TAG", "ESC"], ["BAD"], ["UNSUP"]), out


def test_numeric_to_conversions_in_constants(tmp_path):
    """Blood .to_<int>() and .to_<float>() const conversions are evaluated."""
    (tmp_path / "conv.h").write_text(
        "#define ALL 0xFFFFFFFFU\n"
        "#define LIMIT 10ULL\n"
        "#define TWO 2.0\n"
        "#define HALF_F32 1.5f\n"
        "#define BAD_INT 7\n"
        "#define BAD_ARG 1\n"
    )
    bindings = (
        "const ALL: u32 = (-1i32).to_u32()\n"
        "const LIMIT: u64 = 10u32.to_u64()\n"
        "const TWO: f64 = 2i32.to_f64()\n"
        "const HALF_F32: f32 = 1.5f64.to_f32()\n"
        "const BAD_INT: u32 = 8i32.to_u32()\n"
        "const BAD_ARG: u32 = 1i32.to_u32(2)\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "conv.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        [e["constant"] for e in out["unchecked"]],
    ) == (1, ["ALL", "LIMIT", "TWO", "HALF_F32"], ["BAD_INT"], ["BAD_ARG"]), out


def test_check_float_to_bits(tmp_path):
    """Typed floating-point .to_bits() const methods evaluate to u32/u64 bit patterns."""
    (tmp_path / "bits.h").write_text(
        "#define TB64 0x3FF0000000000000ULL\n"
        "#define TB32 0x3F800000U\n"
        "#define NEG_ZERO32 0x80000000U\n"
        "#define NEG_ZERO64 0x8000000000000000ULL\n"
        "#define SUM32 0x3FC00000U\n"
        "#define BAD32 0x40000000U\n"
        "#define UNTYPED 0x3F800000U\n"
        "#define EXTRA_ARG 0x3F800000U\n"
        "#define WRONG_TY 0x3F800000ULL\n"
    )
    bindings = (
        "const TB64: u64 = 1.0f64.to_bits();\n"
        "const TB32: u32 = 1.0f32.to_bits();\n"
        "const NEG_ZERO32: u32 = (-0.0f32).to_bits();\n"
        "const NEG_ZERO64: u64 = (-0.0f64).to_bits();\n"
        "const SUM32: u32 = (1.0f32 + 0.5f32).to_bits();\n"
        "const BAD32: u32 = 1.0f32.to_bits();\n"
        "const UNTYPED: u32 = 1.0.to_bits();\n"
        "const EXTRA_ARG: u32 = 1.0f32.to_bits(1);\n"
        "const WRONG_TY: u64 = 1.0f32.to_bits();\n"
    )
    code, out = check(tmp_path, bindings, tmp_path / "bits.h")
    assert (
        code,
        [e["constant"] for e in out["correct"]],
        [e["constant"] for e in out["incorrect"]],
        [e["constant"] for e in out["unchecked"]],
    ) == (
        1,
        ["TB64", "TB32", "NEG_ZERO32", "NEG_ZERO64", "SUM32"],
        ["BAD32"],
        ["UNTYPED", "EXTRA_ARG", "WRONG_TY"],
    ), out


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("i32", "(-3.9f64).to_i32()", -3),
        ("u32", "3.9f64.to_u32()", 3),
        ("i8", "(-3.9f64).to_i8()", -3),
        ("u8", "3.9f64.to_u8()", 3),
        ("i64", "(-100.7f64).to_i64()", -100),
        ("i32", "7.8f32.to_i32()", 7),
        ("u64", "7.8f32.to_u64()", 7),
        ("f32", "1.5f64.to_f32()", 1.5),
        ("f64", "1.5f32.to_f64()", 1.5),
        ("u32", "(-1.0f64).to_u32()", None),
        ("i8", "200.0f64.to_i8()", None),
        ("i32", "(1.0f64 / 0.0f64).to_i32()", None),
        ("i32", "3.9f64.to_i32(1)", None),
        ("u32", "3.9f64.to_i32()", None),
    ],
)
def test_float_conversion_constants(kind, expr, expected):
    (constant,) = source.constants([f"const A: {kind} = {expr}\n"])
    assert constant.value == expected


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("i8", "std.i8.MIN", -128),
        ("i8", "std.i8.MAX", 127),
        ("i16", "std.i16.MIN", -32768),
        ("i16", "std.i16.MAX", 32767),
        ("i32", "std.i32.MIN", -2147483648),
        ("i32", "std.i32.MAX", 2147483647),
        ("i64", "std.i64.MAX", 9223372036854775807),
        ("i32", "std.i32.MAX - 1", 2147483646),
        ("i64", "std.i32.MIN as i64", -2147483648),
        ("u8", "std.u8.MIN", 0),
        ("u8", "std.u8.MAX", 255),
        ("u16", "std.u16.MAX", 65535),
        ("u32", "std.u32.MAX", 4294967295),
        ("u64", "std.u64.MAX", 18446744073709551615),
        ("u64", "std.u64.MAX - 1u64", 18446744073709551614),
        ("u32", "std.i32.MAX", None),
        ("f64", "std.f64.PI", math.pi),
        ("f64", "std.f64.E", math.e),
        ("f64", "std.f64.TAU", math.tau),
        ("f64", "std.f64.TAU / 2.0f64", math.pi),
        ("f32", "std.f32.PI", 3.1415927410125732),
        ("f32", "std.f32.E", 2.7182817459106445),
        ("f32", "std.f32.TAU", 6.2831854820251465),
        ("f32", "std.f32.PI + 1.0f32", 4.141592979431152),
        ("f64", "std.f32.PI", None),
        ("f32", "std.f64.PI", None),
        ("bool", "std.f64.INFINITY > std.f64.MAX", 1),
        ("bool", "std.f64.NEG_INFINITY < std.f64.MIN", 1),
        ("bool", "std.f64.NAN != std.f64.NAN", 1),
        ("bool", "std.f32.INFINITY > std.f32.MAX", 1),
        ("bool", "std.f32.NAN != std.f32.NAN", 1),
        ("bool", "std.f32.INFINITY == std.f32.MAX", 0),
        ("f64", "std.f64.INFINITY", None),
        ("f64", "std.f64.NAN", None),
        ("f64", "std.f64.MAX", 1.7976931348623157e308),
        ("f64", "std.f64.MIN", -1.7976931348623157e308),
        ("f64", "std.f64.MIN_POSITIVE", 2.2250738585072014e-308),
        ("f64", "std.f64.EPSILON", 2.220446049250313e-16),
        ("f32", "std.f32.MAX", 3.4028234663852886e38),
        ("f32", "std.f32.MIN", -3.4028234663852886e38),
        ("f32", "std.f32.EPSILON", 1.1920928955078125e-07),
        ("f32", "std.f32.MIN_POSITIVE", 1.1754943508222875e-38),
        ("f32", "f32.from_bits(0x3f800000)", 1.0),
        ("f64", "f64.from_bits(0x3ff0000000000000)", 1.0),
        ("f32", "f32.from_bits(1065353216)", 1.0),
        ("f64", "f64.from_bits(4607182418800017408)", 1.0),
        ("f64", "std.f64.from_bits(0x3ff0000000000000)", 1.0),
        ("f32", "f32.from_bits(0x3ff0000000000000)", None),
        ("f64", "f64.from_bits(0x3ff00000000000000)", None),
    ],
)
def test_std_constants_and_unqualified_from_bits(kind, expr, expected):
    (constant,) = source.constants([f"const A: {kind} = {expr};\n"])
    assert constant.value == expected


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("bool", "(0.0f64 / 0.0f64) != (0.0f64 / 0.0f64)", 1),
        ("bool", "(0.0f64 / 0.0f64) == (0.0f64 / 0.0f64)", 0),
        ("bool", "(0.0f64 / 0.0f64) < 0.0f64", 0),
        ("bool", "(0.0f64 / 0.0f64) <= 0.0f64", 0),
        ("bool", "(0.0f64 / 0.0f64) > 0.0f64", 0),
        ("bool", "(0.0f64 / 0.0f64) >= 0.0f64", 0),
        ("bool", "(0.0f32 / 0.0f32) != (0.0f32 / 0.0f32)", 1),
        ("bool", "(0.0f32 / 0.0f32) == (0.0f32 / 0.0f32)", 0),
        ("bool", "(-1.0f64 / 0.0f64) < 0.0f64", 1),
        ("bool", "(1.0f64 / 0.0f64) > 1e300f64", 1),
        ("bool", "(-1.0f32 / 0.0f32) < 0.0f32", 1),
        ("bool", "(1.0f32 / 0.0f32) > 1e30f32", 1),
        ("bool", "(3.4e38f32 * 2.0f32) > std.f32.MAX", 1),
        ("bool", "(1.0f64 / 0.0f64) > 1e300f32", None),
        ("bool", "(0.0 / 0.0) != (0.0 / 0.0)", None),
        ("i32", "match true { true => 1, false => 0 }", 1),
        ("i32", "match false { true => 1, false => 0 }", 0),
        ("i32", "match false { false => 5, true => 7 }", 5),
        ("i32", "match false { true => 1, _ => 9 }", 9),
        ("i32", "match 1i32 == 1i32 { true => 2, false => 3 }", 2),
        ("f64", "match true { true => 1.5, false => 2.5 }", 1.5),
        ("i32", "match true { true => 1 }", None),
        ("i32", "match true { false => 0 }", None),
        ("i32", "match true { false => 0 }", None),
        ("i32", "match true { true => 1, false => 0,}", 1),
        ("i32", "match true { yes => 1, false => 0 }", None),
        ("i32", "{ let a = 2; a + 3 }", 5),
        ("i32", "{ let v = -3i32; v }", -3),
        ("i32", "{ let a = 2; let b = a * 3; a + b }", 8),
        ("i32", "{ let a: i32 = 2; a + 3 }", 5),
        ("f64", "{ let a: f64 = 1.5f64; a * 2.0f64 }", 3.0),
        ("i32", "{ let a = 2; let b = a + 1; match b == 3 { true => 10, false => 20 } }", 10),
        ("i32", "{ let mut a = 2; a + 3 }", None),
        ("i32", "{ a = 2; a + 3 }", None),
        ("i32", "{ let a = 2; }", None),
    ],
)
def test_nonfinite_comparisons_match_and_block_constants(kind, expr, expected):
    (constant,) = source.constants([f"const A: {kind} = {expr};\n"])
    assert constant.value == expected


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("i32", "match 2i32 { 1i32 => 10, 2i32 => 20, _ => 30 }", 20),
        ("i32", "match -1i32 { -1i32 => 7, _ => 0 }", 7),
        ("i32", "match 99i32 { 1i32 => 10, 2i32 => 20, _ => 30 }", 30),
        ("u64", "match 4u64 { 4u64 => 9u64, _ => 0u64 }", 9),
        ("i32", "match 2i32 { 1i32 => 10, 2i32 => 20 }", None),
        ("i32", "match 2i64 { 2i32 => 1, _ => 0 }", None),
        ("i32", "match 2i32 { 2i32 => 20, 2i32 => 30, _ => 0 }", None),
        ("i32", "match 2i32 { _ => 3 }", 3),
        ("i32", "match 2i32 { 1i32 => 10 }", None),
        ("i32", "match 1i32 {\n    1i32 | 2i32 => 1\n    _ => 0\n}", 1),
        ("i32", "match 2i32 {\n    1i32 | 2i32 => 1\n    _ => 0\n}", 1),
        ("i32", "match 3i32 {\n    1i32 | 2i32 => 1\n    _ => 0\n}", 0),
        ("i32", "match 4i32 {\n    1i32 | 2i32 => 1\n    3i32 | -4i32 | 4i32 => 2\n    _ => 0\n}", 2),
        ("i32", "match -2i32 { -1i32 | -2i32 => 1, _ => 0 }", 1),
        ("i32", "match 5i32 { 1i32 | _ => 1 }", 1),
        ("i32", "match 1i32 { 1i32 | 2i64 => 1, _ => 0 }", None),
        ("i32", "match 1i32 { (1i32 | 2i32) => 1, _ => 0 }", None),
        ("i32", "match 1i32 { | 1i32 | 2i32 => 1, _ => 0 }", None),
        ("i32", "match true { true | false => 4 }", 4),
        ("i32", "match false { true | false => 4 }", 4),
    ],
)
def test_integer_match_constants(kind, expr, expected):
    (constant,) = source.constants([f"const A: {kind} = {expr};\n"])
    assert constant.value == expected


@pytest.mark.parametrize(
    "arms",
    [
        "x if x > 1i32 => 1 _ => 0",
        "x if x > 2i32 => 1, _ => 0",
        "0i32 => 0, x if x == 2i32 => 1, _ => 3",
        "2i32 => 1, x if x < 0i32 => 2, _ => 3",
    ],
)
def test_guarded_match_is_unchecked(arms):
    (constant,) = source.constants([f"const X: i32 = match 2i32 {{ {arms} }};\n"])
    assert constant.value is None


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("f64", "5i32.to_f64() + 2.0f64", 7.0),
        ("f32", "5i32.to_f32() + 2.0f32", 7.0),
        ("bool", "3.9f64.to_i32() == 3i32", 1),
        ("i32", "3.9f64.to_i32() + 1i32", 4),
        ("u32", "3.9f64.to_u32() + 2u32", 5),
        ("f64", "5i32.to_f64() * 2.0f64", 10.0),
        ("bool", "5i32.to_f64() > 4.0f64", 1),
        ("i32", "(-3.9f64).to_i32() + 1i32", -2),
        ("i32", "3.9f64.to_u32() + 1i32", None),
        ("f64", "3.9f64.to_i32() + 1.5f64", None),
    ],
)
def test_mixed_numeric_conversion_constants(kind, expr, expected):
    (constant,) = source.constants([f"const A: {kind} = {expr};\n"])
    assert constant.value == expected


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("bool", "(-5i32).to_f64() < 0.0f64", 1),
        ("bool", "(- 5i32).to_f64() < 0.0f64", 1),
        ("f64", "(-5i32).to_f64() + 2.0f64", -3.0),
        ("bool", "5i32.to_f64() == 5.0f64", 1),
        ("f64", "1i32.to_f64() - 5i32.to_f64()", -4.0),
    ],
)
def test_mixed_numeric_conversion_parenthesized_edge_cases(kind, expr, expected):
    (constant,) = source.constants([f"const A: {kind} = {expr};\n"])
    assert constant.value == expected


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("f64", "(1i32 + 2i32).to_f64() + 1.0f64", 4.0),
        ("f64", "(1i32 + 2i32).to_f64()", 3.0),
        ("f32", "(1i32 + 2i32).to_f32() * 2.0f32", 6.0),
        ("bool", "(1i32 + 1i32).to_f64() == 2.0f64", 1),
        ("f64", "(-5i32 + 1i32).to_f64() + 2.0f64", -2.0),
        ("f64", "(5i32).to_f64() + 2.0f64", 7.0),
    ],
)
def test_parenthesized_integer_expression_conversions(kind, expr, expected):
    (constant,) = source.constants([f"const A: {kind} = {expr};\n"])
    assert constant.value == expected


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("i32", "(match true { true => 2i32, false => 3i32 }) + 1i32", 3),
        ("bool", "match true { true => true, false => false } == true", 1),
        ("i32", "{ let a = 2i32; a } + 3i32", 5),
        ("i32", "(if 1i32 == 1i32 { 2i32 } else { 3i32 }) + 1i32", 3),
        ("f64", "(match true { true => 2.5f64, false => 1.0f64 }) * 2.0f64", 5.0),
        ("bool", "{ let a: bool = true; a } == false", 0),
        ("i32", "match true { true => 2i32, false => 3i32 } + 1i32", 3),
        ("i32", "(match true { true => 2i32, false => 3i32 }) + true", None),
    ],
)
def test_nested_constant_match_if_block_expressions(kind, expr, expected):
    (constant,) = source.constants([f"const A: {kind} = {expr};\n"])
    assert constant.value == expected


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("i32", "(1.0f64 + 2.9f64).to_i32() + 1i32", 4),
        ("u32", "(1.0f64 + 2.9f64).to_u32() * 2u32", 6),
        ("bool", "(1.0f64 + 2.9f64).to_i32() == 3i32", 1),
        ("i32", "(-1.0f64 - 2.9f64).to_i32() + 1i32", -2),
        ("f64", "(1.0f64 + 2.9f64).to_i32() + 1.5f64", None),
        ("i32", "(1.0f64 / 0.0f64).to_i32()", None),
    ],
)
def test_parenthesized_float_expression_to_int_conversions(kind, expr, expected):
    (constant,) = source.constants([f"const A: {kind} = {expr};\n"])
    assert constant.value == expected


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("f64", "(match true { true => 2i32, false => 3i32 }).to_f64() + 1.0f64", 3.0),
        ("f64", "(if true { 2i32 } else { 3i32 }).to_f64() + 1.0f64", 3.0),
        ("i32", "(match true { true => 2i32, false => 3i32 }) + 1i32", 3),
    ],
)
def test_construct_result_conversions_preserve_integer_suffix(kind, expr, expected):
    (constant,) = source.constants([f"const A: {kind} = {expr};\n"])
    assert constant.value == expected


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("u64", "std.f64.PI.to_bits()", 4614256656552045848),
        ("u32", "std.f32.PI.to_bits()", 1078530011),
        ("u64", "1.0f64.to_bits()", 4607182418800017408),
        ("u32", "(1.0f32 + 0.5f32).to_bits()", 1069547520),
        ("u64", "(-0.0f64).to_bits()", 9223372036854775808),
    ],
)
def test_std_float_to_bits_constants(kind, expr, expected):
    (constant,) = source.constants([f"const A: {kind} = {expr};\n"])
    assert constant.value == expected


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("i32", "if (match true { true => true, false => false }) { 1 } else { 2 }", 1),
        ("i32", "match (match 1i32 { 1i32 => true, _ => false }) { true => 3, false => 4 }", 3),
        ("i32", "match (if true { true } else { false }) { true => 3, false => 4 }", 3),
        ("i32", "match (match true { true => true, false => false }) { true => 3, false => 4 }", 3),
    ],
)
def test_nested_constructs_in_conditions_and_scrutinees(kind, expr, expected):
    (constant,) = source.constants([f"const A: {kind} = {expr};\n"])
    assert constant.value == expected


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("u64", "std.f64.NAN.to_bits()", 0x7FF8000000000000),
        ("u64", "std.f64.INFINITY.to_bits()", 0x7FF0000000000000),
        ("u64", "std.f64.NEG_INFINITY.to_bits()", 0xFFF0000000000000),
        ("u32", "std.f32.NAN.to_bits()", 0x7FC00000),
        ("u32", "std.f32.INFINITY.to_bits()", 0x7F800000),
        ("u32", "std.f32.NEG_INFINITY.to_bits()", 0xFF800000),
    ],
)
def test_nonfinite_float_to_bits_constants(kind, expr, expected):
    (constant,) = source.constants([f"const A: {kind} = {expr};\n"])
    assert constant.value == expected


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("u64", "1.0f64.to_bits() + 1u64", 4607182418800017409),
        ("bool", "std.f64.NAN.to_bits() == 0x7ff8000000000000u64", 1),
        ("bool", "std.f32.INFINITY.to_bits() == 0x7f800000u32", 1),
        ("u32", "(1.0f32 + 0.5f32).to_bits() + 1u32", 1069547521),
    ],
)
def test_to_bits_inside_integer_expressions(kind, expr, expected):
    (constant,) = source.constants([f"const A: {kind} = {expr};\n"])
    assert constant.value == expected


@pytest.mark.parametrize(
    "expr, expected",
    [
        ("match Color.Red {\n    Color.Red => 1\n    Color.Green => 2\n}", 1),
        ("match Color.Green {\n    Color.Red => 1\n    Color.Green => 2\n}", 2),
        ("match Color.Red { Color.Red => 1, Color.Green => 2 }", 1),
        ("match Color.Red {\n    Color.Red => 1\n    _ => 0\n}", 1),
        ("match Color.Green {\n    Color.Red => 1\n    _ => 0\n}", 0),
        ("match Color.Red {\n    Color.Red => 1\n}", None),
        ("match Color.Red { Color.Red | Color.Green => 5 }", 5),
        ("match Color.Green { Color.Red | Color.Green => 5 }", 5),
        ("(match Color.Red { Color.Red => 2i32, Color.Green => 3i32 }) + 1i32", 3),
    ],
)
def test_enum_variant_match_constants(expr, expected):
    src = f"@repr(i32) pub enum Color {{\n    Red\n    Green\n}}\nconst A: i32 = {expr}\n"
    (constant,) = source.constants([src])
    assert constant.value == expected


@pytest.mark.parametrize(
    "expr, expected",
    [
        ("A[0]", 1),
        ("A[2] + 1i32", 4),
        ("A[1] == 2i32", 1),
        ("A[5]", None),
        ("A[-1]", None),
    ],
)
def test_const_array_index_expressions(expr, expected):
    src = (
        "const A: [i32; 3] = [1i32, 2i32, 3i32]\n"
        "const B: i32 = A[0]\n"
        "const C: i32 = A[2] + 1i32\n"
        "const D: bool = A[1] == 2i32\n"
        f"const X: i32 = {expr}\n"
    )
    values = {c.name: c.value for c in source.constants([src])}
    assert values["B"] == 1 and values["C"] == 4 and values["D"] == 1
    assert values["X"] == expected


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("i32", "R[0] + 1i32", 8),
        ("i32", "R[2]", 7),
        ("u64", "R.len()", 3),
        ("i32", "R[3]", None),
        ("i32", "R[-1]", None),
        ("i32", "S[3]", -3),
        ("i32", "-S[1].to_u8().to_i32()", -253),
        ("f32", "F[1]", 1.25),
        ("f64", "-F[1].to_f64()", -1.25),
        ("i32", "Hex[3]", 7),
        ("u64", "Empty.len()", None),
    ],
)
def test_repeated_array_constants(kind, expr, expected):
    src = (
        "const R: [i32; 3] = [7i32; 3]\n"
        "const S: [i32; 4] = [-3i32; 4]\n"
        "const F: [f32; 2] = [1.25f32; 2]\n"
        "const Hex: [i32; 4] = [7i32; 0x4]\n"
        "const Empty: [i32; 0] = [9i32; 0]\n"
        f"const X: {kind} = {expr}\n"
    )
    values = {c.name: c.value for c in source.constants([src])}
    assert values["X"] == expected


@pytest.mark.parametrize(
    "decoy", ["// const R: [i32; 3] = [0i32; 3]", 'const S: str = "const R: [i32; 3] = [0i32; 3]"']
)
def test_array_declarations_ignore_comments_and_strings(decoy):
    src = f"const R: [i32; 3] = [7i32; 3]\n{decoy}\nconst X: i32 = R[2]\n"
    values = {c.name: c.value for c in source.constants([src])}
    assert values["X"] == 7


@pytest.mark.parametrize("other", ["[0i32; 3]", "[1i32, 2i32, 3i32]", "[n; 3]"])
def test_duplicate_array_names_stay_unchecked(other):
    src = "const R: [i32; 3] = [7i32; 3]\nconst X: i32 = R[0]\nconst N: u64 = R.len()\n"
    values = {c.name: c.value for c in source.constants([src, f"const R: [i32; 3] = {other}\n"])}
    assert values["X"] is None and values["N"] is None


@pytest.mark.parametrize(
    "body", ["7i32; 2", "n; 3", "1i32 + 2i32; 3", "7u32; 3", "7i32; n", "7i32; +3", "1 // split\n2; 3"]
)
def test_unsupported_array_repeats_stay_unchecked(body):
    src = f"const R: [i32; 3] = [{body}]\nconst X: i32 = R[0]\nconst N: u64 = R.len()\n"
    values = {c.name: c.value for c in source.constants([src])}
    assert values["X"] is None and values["N"] is None


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("u64", "A.len()", 3),
        ("bool", "A.len() == 3u64", 1),
        ("u64", "Empty.len()", 0),
        ("u64", "[].len()", 0),
        ("u64", "[1i32, 2i32].len()", 2),
        ("u64", "[1i32, 2i32,].len()", 2),
        ("u64", "A.len() + [4i32].len()", 4),
        ("bool", "[[1i32, 2i32][1], 3i32].len() < A.len()", 1),
        ("i32", "A[A.len() - 1u64]", 3),
        ("i32", "A.len()", None),
        ("i32", "[1i32, 2i32].len()", None),
        ("u64", "S.len()", None),
        ("u64", "Missing.len()", None),
        ("u64", "A[0].len()", None),
        ("u64", "A.len(1u64)", None),
        ("u64", "[1i32, 2f32].len()", None),
        ("u64", "[1i32,, 2i32].len()", None),
    ],
)
def test_array_length_expressions(kind, expr, expected):
    src = (
        "const A: [i32; 3] = [1i32, 2i32, 3i32]\n"
        "const Empty: [u8; 0] = []\n"
        "const S: i32 = 1i32\n"
        f"const X: {kind} = {expr}\n"
    )
    values = {c.name: c.value for c in source.constants([src])}
    assert values["X"] == expected


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("u64", '"abc".len()', 3),
        ("u64", '"".len()', 0),
        ("u64", "S.len()", 3),
        ("u64", "Empty.len()", 0),
        ("bool", "S.len() == 3u64", 1),
        ("u64", 'S.len() + "de".len()', 5),
        ("u64", r'"a\nb".len()', 3),
        ("u64", '"é".len()', 2),  # bytes, not characters
        ("u64", r'r"a\nb".len()', 4),
        ("u64", "Missing.len()", None),
        ("u64", "N.len()", None),
        ("u64", "S.other()", None),
        ("u64", "S.len(1u64)", None),
        ("i32", "S.len()", None),
        ("u64", '"${S}".len()', None),
        ("u64", r'"\u{110000}".len()', None),  # past the last code point
        ("u32", "'é'.to_u32()", None),  # non-ASCII outside a string
    ],
)
def test_string_length_expressions(kind, expr, expected):
    src = f'const S: str = "abc"\nconst Empty: str = ""\nconst N: i32 = 1i32\nconst X: {kind} = {expr}\n'
    values = {c.name: c.value for c in source.constants([src])}
    assert values["X"] == expected


@pytest.mark.parametrize(
    "expr, expected",
    [
        ("S.byte(1u64)", 98),
        ('"abc".byte(1u64)', 98),
        ('"é".byte(1u64)', 0xA9),
        ("S.byte(S.len() - 1u64)", 99),
        ("S.byte(3u64)", None),
        ('"".byte(0u64)', None),
        ("S.byte(-1i32)", None),
        ("S.byte()", None),
        ("S.byte(0u64, 1u64)", None),
    ],
)
def test_string_byte_expressions(expr, expected):
    src = f'const S: str = "abc"\nconst X: u8 = {expr}\n'
    values = {c.name: c.value for c in source.constants([src])}
    assert values["X"] == expected


def test_duplicate_string_names_stay_unchecked():
    src = 'const S: str = "abc"\nconst X: u64 = S.len()\n'
    values = {c.name: c.value for c in source.constants([src, 'const S: str = "de"\n'])}
    assert values["X"] is None


def test_non_ascii_constant_name():
    src = "const é: i32 = 1i32\nconst X: i32 = é + 1i32\n"
    values = {c.name: c.value for c in source.constants([src])}
    assert values["X"] == 2


@pytest.mark.parametrize(
    "expr, expected",
    [
        ("P.x", 1),
        ("P.y", 2),
        ("P.x + P.y", 3),
        ("P.x == 1i32", 1),
        ("P.missing", None),
    ],
)
def test_const_struct_field_expressions(expr, expected):
    src = (
        "@repr(C) struct Point {\n    x: i32\n    y: i32\n}\n"
        "const P: Point = Point { x: 1i32, y: 2i32 }\n"
        "const X: i32 = P.x\n"
        "const Y: i32 = P.y\n"
        "const Z: i32 = P.x + P.y\n"
        "const W: bool = P.y == 2i32\n"
        f"const Q: i32 = {expr}\n"
    )
    values = {c.name: c.value for c in source.constants([src])}
    assert values["X"] == 1 and values["Y"] == 2 and values["Z"] == 3 and values["W"] == 1
    assert values["Q"] == expected


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("i32", "Point { x: 1i32, y: 2i32 }.x", 1),
        ("i32", "Point { x: 1i32, y: 2i32 }.y + 1i32", 3),
        ("bool", "Point { x: 1i32, y: 2i32 }.x < Point { x: 0i32, y: 2i32 }.y", 1),
        ("i32", "Point { x: (2i32 + 3i32), y: 0i32 }.x", 5),
        ("u32", "Point { x: 1i32, y: 2i32 }.x", None),
        ("i32", "Point { x: 1i32, y: 2i32 }.missing", None),
        ("i32", "Point { x: 1i32 }.y", None),
        ("i32", "Point { x: 1i32 }.x", None),
        ("i32", "Point { x: 1i32, x: 2i32, y: 3i32 }.x", None),
        ("i32", "Point { x: -1i32, y: 0i32 }.x * 2i32", -2),
        ("bool", "Flag { value: true }.value", 1),
        ("i32", "Other { x: 1i32 }.x", None),
        ("f32", "Sample { value: 1.5f32 }.value + 0.5f32", 2.0),
        ("f64", "Sample { value: 1.5f32 }.value", None),
        ("bool", "Sample { value: 1.5f32 }.value > 1.0f32", 1),
    ],
)
def test_inline_struct_field_expressions(kind, expr, expected):
    src = (
        "@repr(C) struct Point { x: i32 y: i32 }\n"
        "@repr(C) struct Flag { value: bool }\n"
        "@repr(C) struct Sample { value: f32 }\n"
        f"const Q: {kind} = {expr}\n"
    )
    assert source.constants([src])[0].value == expected


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("i32", "[1i32, 2i32, 3i32][1]", 2),
        ("i32", "[1i32, 2i32, 3i32][1] + 2i32", 4),
        ("bool", "[1i32, 2i32][0] == 1i32", 1),
        ("i32", "(5i32, 6i32).1", 6),
        ("i32", "(5i32, 6i32).0 + 1i32", 6),
        ("i32", "[1i32, 2i32][5]", None),
        ("i32", "(5i32, 6i32).5", None),
    ],
)
def test_inline_array_and_tuple_indexing(kind, expr, expected):
    (constant,) = source.constants([f"const A: {kind} = {expr};\n"])
    assert constant.value == expected


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("i32", "T.0", 1),
        ("i32", "T.1", 2),
        ("i32", "T.0 + T.1 * 2i32", 5),
        ("i32", "T.2", None),
        ("i32", "T.10", None),
        ("u32", "T.0", None),
        ("i32", "M.0", -3),
        ("bool", "M.0", None),
        ("bool", "(M.0)", None),
        ("i32", "((M.2))", None),
        ("f32", "T.0", None),
        ("i32", "M.2", None),
        ("i32", "-M.0.to_u8().to_i32()", -253),
        ("f32", "M.1 + 0.5f32", 1.75),
        ("f32", "M.3", -2.5),
        ("bool", "M.2", 1),
        ("bool", "M.0 < T.0", 1),
        ("i32", "other.T.0", None),
    ],
)
def test_named_tuple_constant_fields(kind, expr, expected):
    src = (
        "const T: (i32, i32) = (1i32, 2i32)\n"
        "// const T: (i32, i32) = (8i32, 9i32)\n"
        "const M: (i32, f32, bool, f32) = (-3i32, 1.25f32, true, -2.5f32)\n"
        f"const X: {kind} = {expr}\n"
    )
    values = {c.name: c.value for c in source.constants([src])}
    assert values["X"] == expected


@pytest.mark.parametrize("body", ["(1i32, 2i32, 3i32)", "(1i32, unknown)", "(1i32, 2u32)", "(1i32, true)"])
def test_unsupported_tuple_constant_stays_unchecked(body):
    src = f"const T: (i32, i32) = {body}\nconst X: i32 = T.0\n"
    values = {c.name: c.value for c in source.constants([src])}
    assert values["X"] is None


def test_duplicate_tuple_constant_stays_unchecked():
    src = "const T: (i32, i32) = (1i32, 2i32)\nconst X: i32 = T.0\n"
    values = {c.name: c.value for c in source.constants([src, "const T: (i32, i32) = (3i32, 4i32)\n"])}
    assert values["X"] is None


def test_tuple_fields_require_a_valid_declaration():
    src = (
        "const A: i32 = T.0\n"
        "const T: (i32, i32) = (1i32, 2i32)\n"
        "const B: (bool, i32) = (2i32, 7i32)\n"
        "const X: i32 = B.1\n"
        "const F: (f32, i32) = (1i32, 2i32)\n"
        "const Y: i32 = F.1\n"
    )
    values = {c.name: c.value for c in source.constants([src])}
    assert values["A"] == 1 and values["X"] is None and values["Y"] is None


@pytest.mark.parametrize(
    "kind, expr, expected",
    [
        ("i32", 'match "a" { "a" => 1, "b" => 2, _ => 3 }', 1),
        ("i32", 'match "b" { "a" => 1, "b" => 2, _ => 3 }', 2),
        ("i32", 'match "c" { "a" => 1, "b" => 2, _ => 3 }', 3),
        ("i32", 'match "a" { "a" => 1, "b" => 2 }', None),
        ("i32", 'match "a" { "a" | "b" => 1, _ => 3 }', 1),
        ("i32", 'match "b" { "a" | "b" => 1, _ => 3 }', 1),
        ("i32", 'match "c" { "a" | "b" => 1, _ => 3 }', 3),
    ],
)
def test_string_match_constants(kind, expr, expected):
    (constant,) = source.constants([f"const A: {kind} = {expr};\n"])
    assert constant.value == expected


@pytest.mark.parametrize(
    "declaration, value, expected",
    [
        ("type Percent = i32 where self <= 100\n", 8, "incorrect"),
        ("type Percent = i32 where self <= 100\n", 7, "correct"),
        ("namespace ns\ntype Percent = i32 where self <= 100\n", 8, "incorrect"),
    ],
)
def test_constants_of_refined_types(tmp_path, declaration, value, expected):
    (tmp_path / "h.h").write_text("#define M 7\n")
    (tmp_path / "b.blood").write_text(f"{declaration}const M: Percent = {value}\n")
    code, out, _ = cli("check", "h.h", "b.blood", cwd=tmp_path)
    found = [(k, e["constant"]) for k in ("correct", "incorrect", "unchecked") for e in out[k] if "constant" in e]
    assert found == [(expected, "M")], out
    assert code == (expected == "incorrect")


@pytest.mark.parametrize(
    "raw, kind, reason",
    [
        ("u64", "incorrect", "size 8 align 8 in Blood, size 4 align 4 in C"),
        ("u32", "unchecked", "bit-field member"),
    ],
)
def test_bit_field_layout_mismatch(tmp_path, raw, kind, reason):
    results = judge(
        tmp_path,
        "struct bits { unsigned a:3, b:5; }; void tb(struct bits *b);",
        struct("bits", f"raw: {raw}") + one("fn tb(mut b: bits)"),
    )
    assert results["bits"][0] == kind
    assert reason in results["bits"][1]
    assert results["S.tb"][0] == kind
    assert reason in results["S.tb"][1]


def test_bit_field_two_fields_stay_unchecked(tmp_path):
    results = judge(
        tmp_path,
        "struct bits { unsigned a:3, b:5; }; void tb(struct bits *b);",
        struct("bits", "x: u32, y: u32") + one("fn tb(mut b: bits)"),
    )
    assert results["bits"][0] == "unchecked"
    assert "bit-field member" in results["bits"][1]
    assert results["S.tb"][0] == "unchecked"
    assert "bit-field member" in results["S.tb"][1]
