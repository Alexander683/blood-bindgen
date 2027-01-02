"""Unions and nameless members: real calls, and bindings that `verify` must reject."""

import sys

import pytest
from test_cli import blood_test, cli, edit, generated, needs_blood

HEADER = """
#include <stdbool.h>
typedef union { int i; float f; } word;
typedef union { double d[2]; float f[4]; } wide;
typedef union { unsigned char raw[16]; struct { char tag; long at; } s; } padded;
typedef union { bool on; unsigned all; } flag;
typedef union { long n[3]; char first; } large;
typedef struct { int kind; union { long l; double d; }; struct { short x, y; } pos; } event;
word word_of(float f);
int word_bits(word w);
wide wide_swap(wide w);
padded padded_fill(void);
void padded_bump(padded *p);
int padded_sum(padded p);
flag flag_of(unsigned all);
unsigned flag_bits(flag f);
large large_of(long n);
long large_sum(large v);
event event_next(event e);
int event_poll(event *out);
long events_total(const event *items, int count);
void words(void (*callback)(word w, void *context), void *context);
"""

SOURCE = """
#include "unions.h"
word word_of(float f) { word w; w.f = f; return w; }
int word_bits(word w) { return w.i; }
wide wide_swap(wide w) { wide r = {{w.d[1], w.d[0]}}; return r; }
void padded_bump(padded *p) { for (int i = 0; i < 16; i++) p->raw[i]++; }
padded padded_fill(void) { padded p; for (int i = 0; i < 16; i++) p.raw[i] = i + 1; return p; }
int padded_sum(padded p) { int t = 0; for (int i = 0; i < 16; i++) t += p.raw[i]; return t; }
flag flag_of(unsigned all) { flag f; f.all = all; return f; }
unsigned flag_bits(flag f) { return f.all; }
large large_of(long n) { large v = {{n, n + 1, n + 2}}; return v; }
long large_sum(large v) { return v.n[0] + v.n[1] + v.n[2]; }
event event_next(event e) { e.kind++; e.l++; e.pos.y++; return e; }
int event_poll(event *out) { out->kind = 2; out->d = 2.5; out->pos.x = 3; out->pos.y = 4; return 1; }
long events_total(const event *items, int count) { long t = 0; while (count--) t += items++->l; return t; }
void words(void (*callback)(word w, void *context), void *context) { callback(word_of(1.0f), context); }
"""

TESTS = """namespace unions

test "unions by value, in both directions" {
    provide { C } {
        assert C.word_of(1.0f32).i == 0x3f800000 && C.word_bits(word { f: 1.0f32 }) == 0x3f800000
        let w = C.wide_swap(wide { d: [1.5, 2.5] })
        assert w.d[0] == 2.5 && w.d[1] == 1.5
        let v = C.large_of(std.ffi.CLong.from_i64(1))
        assert C.large_sum(v).to_i64() == 6
    }
}

test "bytes that only one member covers survive" {
    provide { C } {
        let p = C.padded_fill()
        assert p.raw[1] == 2u8 && p.raw[15] == 16u8 && C.padded_sum(p) == 136
        let q: Option<padded> = .Some(p)
        C.padded_bump(mut q)
        assert C.padded_sum(q ?? p) == 152
        let f = C.flag_of(0x12345678u32)
        assert f.all == 0x12345678u32 && C.flag_bits(f) == 0x12345678u32
    }
}

test "a struct with nameless members" {
    provide { C, std.Unsafe } {
        let e = C.event_next(event { kind: 1, anon0: event_anon0 { l: 41i64 }, pos: event_pos { x: 1i16, y: 2i16 } })
        assert e.kind == 2 && e.anon0.l == 42i64 && e.pos.y == 3i16
        let out: Option<event> = .Some(e)
        assert C.event_poll(mut out) == 1
        let got = out ?? e
        assert got.anon0.d == 2.5 && got.pos.x == 3i16 && got.pos.y == 4i16
        let items: [event; 2] = [e, e]
        assert C.events_total(.Some(items), 2).to_i64() == 84
    }
}

@c_fn("unions_check_word")
fn check_word(move w: word, context: Option<std.ffi.MutPtr<()>>) {
    assert w.i == 0x3f800000 && context.is_none()
}

extern service Callbacks {
    @c_symbol("unions_check_word") fn check_word() -> std.ffi.CFn<fn(move word, Option<std.ffi.MutPtr<()>>)>
}

test "C calls back with a union by value" {
    provide { C, Callbacks } { C.words(.Some(Callbacks.check_word()), .None) }
}
"""


def generate(tmp_path):
    (tmp_path / "unions.h").write_text(HEADER)
    code, out, _ = cli("generate", "unions.h", "--name", "unions", "-o", "out", cwd=tmp_path)
    assert (code, out["skipped"]) == (0, {}), out
    return tmp_path / "out"


@needs_blood
def test_union_calls(tmp_path):
    package = generate(tmp_path)
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out
    if sys.platform == "win32":
        tests = (
            TESTS.replace(".to_i64()", "")
            .replace("std.ffi.CLong.from_i64(1)", "1")
            .replace("41i64", "41i32")
            .replace("42i64", "42i32")
        )
    else:
        tests = TESTS
    blood_test(package, "unions", HEADER, SOURCE, tests)


@needs_blood
@pytest.mark.parametrize(
    "right, wrong",
    [
        ("pub f: f32", "pub f: i32"),  # the second member of a union
        ("@repr(C, union) @derive(Copy)\npub struct word", "@repr(C) @derive(Copy)\npub struct word"),
        ("pub d: f64", "pub d: i64"),  # inside a nameless union
        ("pub x: i16\n    pub y: i16", "pub y: i16\n    pub x: i16"),
        ("pub raw: [u8; 16]", "pub raw: [u8; 8]"),
    ],
)
def test_verify_rejects_a_wrong_union(tmp_path, right, wrong):
    edit(generate(tmp_path) / "src/bindings.blood", right, wrong)
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert (code, out["error"]) == (1, "struct layouts differ from C"), out
    assert any(".layout of " in x for x in out["details"]), out


@needs_blood
def test_a_transparent_union_is_by_value_only_if_c_passes_it_as_one(tmp_path):
    """C passes a `transparent_union` as its first member: a pointer for an array, `signext` for a `char`."""
    header = """
    typedef union { long n[3]; } array __attribute__((transparent_union));
    typedef union { char c; } narrow __attribute__((transparent_union));
    typedef union { int *i; long *l; } pointers __attribute__((transparent_union));
    int f(array v);
    int g(narrow v);
    int h(pointers v);
    """
    _, skipped = generated(header, tmp_path)
    why = "transparent union that C passes as its first member"
    gone = {name: "by-value field of unsupported type " + name for name in ("array", "narrow")}
    assert skipped == {"array": why, "narrow": why, "f": gone["array"], "g": gone["narrow"]}
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert (code, out.get("functions_checked")) == (0, 1), out
