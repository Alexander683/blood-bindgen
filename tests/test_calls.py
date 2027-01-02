"""Calls a small C library, because a wrong idea of what a pointer means passes every other check."""

import subprocess
import sys

import pytest
from test_cli import blood_test, cli, edit, needs_blood

HEADER = """
typedef struct { long a, b; } pair;
typedef struct { int size; } file;
typedef struct { int id; } node;
long sum(const pair *p);
int grow(pair *p, long by);
long total(const pair *items, int count);
void each(int count, void (*callback)(pair p, void *context), void *context);
file *file_open(int size);
int file_size(const file *f);
int file_live(void);
void file_close(file *f);
int fill(void *out, unsigned long size);
int find(int wanted, node **out);
"""

SOURCE = """
#include <stdlib.h>
#include "calls.h"
static int live;
static node found = {5};
long sum(const pair *p) { return p ? p->a + p->b : -1; }
int grow(pair *p, long by) { if (!p) return 0; p->a += by; return 1; }
long total(const pair *items, int count) { long t = 0; while (count--) t += sum(items++); return t; }
void each(int count, void (*callback)(pair p, void *context), void *context) {
    for (int i = 0; i < count; i++) callback((pair){i, 10}, context);
}
file *file_open(int size) { file *f = malloc(sizeof *f); f->size = size; live++; return f; }
int file_size(const file *f) { return f->size; }
int file_live(void) { return live; }
void file_close(file *f) { live--; free(f); }
int fill(void *out, unsigned long size) { for (unsigned long i = 0; i < size; i++) ((char *)out)[i] = 7; return 1; }
int find(int wanted, node **out) { *out = wanted ? &found : 0; return wanted; }
"""

TESTS = """namespace calls

test "a struct can be lent, changed or NULL" {
    provide { C } {
        assert C.sum(.Some(pair { a: 1, b: 2 })).to_i64() == 3 && C.sum(.None).to_i64() == -1
        let p: Option<pair> = .Some(pair { a: 1, b: 2 })
        assert C.grow(mut p, std.ffi.CLong.from_i64(4)) == 1
        assert (p ?? pair { a: 0, b: 0 }).a == 5
        let none: Option<pair> = .None
        assert C.grow(mut none, std.ffi.CLong.from_i64(4)) == 0 && none.is_none()
    }
}

test "arrays and buffers" {
    provide { C } {
        let items: [pair; 2] = [pair { a: 1, b: 2 }, pair { a: 3, b: 4 }]
        assert C.total(.Some(items), 2).to_i64() == 10
        let buffer: Vec<u8> = Vec.filled(3, 0u8)
        assert C.fill(mut buffer, std.ffi.CULong.from_u64(3)) == 1 && buffer[2] == 7
    }
}

test "C gets its own pointer back" {
    provide { C } {
        let f = C.file_open(9)
        assert C.file_size(f.map({ move p => std.ffi.Ptr.as_const(p) })) == 9 && C.file_live() == 1
        C.file_close(f)
        assert C.file_live() == 0
    }
}

@c_fn("calls_check_pair")
fn check_pair(move p: pair, context: Option<std.ffi.MutPtr<()>>) {
    assert p.b == 10 && context.is_none()
}

extern service Callbacks {
    @c_symbol("calls_check_pair") fn check_pair() -> std.ffi.CFn<fn(move pair, Option<std.ffi.MutPtr<()>>)>
}

test "C calls back with a struct by value and a NULL context" {
    provide { C, Callbacks } { C.each(3, .Some(Callbacks.check_pair()), .None) }
}

test "an output pointer can stay NULL" {
    provide { C } {
        let out: Option<std.ffi.MutPtr<node>> = .None
        assert C.find(0, mut out) == 0 && out.is_none()
        assert C.find(1, mut out) == 1 && out.is_some()
    }
}
"""


@needs_blood
def test_calls(tmp_path):
    (tmp_path / "calls.h").write_text(HEADER)
    code, out, _ = cli("generate", "calls.h", "--name", "calls", "-o", "out", cwd=tmp_path)
    assert (code, out["skipped"]) == (0, {}), out
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out
    if sys.platform == "win32":
        tests = (
            TESTS.replace(".to_i64()", "")
            .replace("std.ffi.CLong.from_i64(4)", "4")
            .replace("std.ffi.CULong.from_u64(3)", "3u32")
        )
    else:
        tests = TESTS
    blood_test(tmp_path / "out", "calls", HEADER, SOURCE, tests)


ABI_HEADER = """
typedef struct { float x, y, z, w; } f4;
typedef struct { double x, y; } d2;
typedef struct { long a, b; } l2;
typedef struct { long a, b, c; } big;
typedef struct { signed char a[3]; } c3;
typedef union { float f[4]; float x; } any;
float floats(double a, double b, double c, double d, double e, double f, f4 x, d2 y, float z, f4 w);
f4 scale(f4 x, float by);
long longs(int a, int b, int c, int d, int e, int f, int g, l2 x, c3 y, int h, big z, signed char i, short j);
big twice(big x);
c3 next3(c3 x);
any same(any x, double a, double b, double c, double d, double e, any y);
signed char negate(signed char x);
unsigned short wrap(unsigned short x);
_Bool both(_Bool a, _Bool b);
char succ(char c);
"""

ABI_SOURCE = """
#include "abi.h"
float floats(double a, double b, double c, double d, double e, double f, f4 x, d2 y, float z, f4 w) {
    return a + b + c + d + e + f + x.x + x.w * 10 + y.y * 100 + z * 1000 + w.w * 10000;
}
f4 scale(f4 x, float by) { return (f4){x.x * by, x.y * by, x.z * by, x.w * by}; }
long longs(int a, int b, int c, int d, int e, int f, int g, l2 x, c3 y, int h, big z, signed char i, short j) {
    return a + b + c + d + e + f + g + x.b * 10 + y.a[2] * 100 + h * 1000 + z.c * 10000 + i * 100000 + j * 10000000L;
}
big twice(big x) { return (big){x.a * 2, x.b * 2, x.c * 2}; }
c3 next3(c3 x) { return (c3){{x.a[0] + 1, x.a[1] + 1, x.a[2] + 1}}; }
any same(any x, double a, double b, double c, double d, double e, any y) {
    x.f[3] = y.f[3] + a + b + c + d + e;
    return x;
}
signed char negate(signed char x) { return -x; }
unsigned short wrap(unsigned short x) { return x + 1; }
_Bool both(_Bool a, _Bool b) { return a && b; }
char succ(char c) { return c + 1; }
"""

ABI_TESTS = """namespace abi

test "arguments and results arrive on this ABI" {
    provide { C } {
        let x = f4 { x: 1.0f32, y: 2.0f32, z: 3.0f32, w: 4.0f32 }
        let w = C.scale(x, 2.0f32)
        assert C.floats(1.0, 1.0, 1.0, 1.0, 1.0, 1.0, x, d2 { x: 5.0, y: 6.0 }, 7.0f32, w) == 87647.0f32
        let big3 = C.twice(big { a: 1, b: 2, c: 3 })
        assert big3.a == 2 && big3.c == 6
        let n = C.next3(c3 { a: [1, 2, 3] })
        assert n.a[0] == 2 && n.a[2] == 4
        let y = c3 { a: [0, 0, 3] }
        let sum = C.longs(1, 1, 1, 1, 1, 1, 1, l2 { a: 9, b: 2 }, y, 4, big3, -5, 6)
        assert sum.to_i64() == 59564327
        let u = any { f: [1.0f32, 2.0f32, 3.0f32, 4.0f32] }
        let v = C.same(u, 1.0, 1.0, 1.0, 1.0, 1.0, any { f: [0.0f32, 0.0f32, 0.0f32, 9.0f32] })
        assert v.f[0] == 1.0f32 && v.f[3] == 14.0f32
        assert C.negate(5) == -5 && C.wrap(65535) == 0 && C.succ(65) == 66
        assert C.both(true, true) && !C.both(true, false)
    }
}
"""


@needs_blood
def test_calls_of_every_register_class(tmp_path):
    (tmp_path / "abi.h").write_text(ABI_HEADER)
    code, out, _ = cli("generate", "abi.h", "--name", "abi", "-o", "out", cwd=tmp_path)
    assert (code, out["skipped"]) == (0, {}), out
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out
    package = tmp_path / "out"
    (package / "abi.h").write_text(ABI_HEADER)
    (package / "abi.c").write_text(ABI_SOURCE)
    manifest = package / "package.blood"
    manifest.write_text(manifest.read_text().replace("libs: []", 'c_sources: ["abi.c"]'))
    (package / "src/abi_tests.blood").write_text(
        ABI_TESTS.replace(".to_i64()", "") if sys.platform == "win32" else ABI_TESTS
    )
    r = subprocess.run(["blood", "test", "--db", tmp_path / ".store"], cwd=package, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


WRAPPED_HEADER = """
typedef int (*operation)(int);
typedef struct box { int side; } box;
static inline int square(int x) { return x * x; }
static inline box box_of(int side) { box b = {side}; return b; }
operation choose(int which);
int apply(operation op, int x);
int install(operation *slot);
extern int counter;
extern const char *label;
extern box origin;
extern operation hook;
int read_counter(void);
"""

WRAPPED_SOURCE = """
#include "wrapped.h"
static int twice(int x) { return 2 * x; }
int counter = 3;
const char *label = "from C";
box origin = {4};
operation hook;
operation choose(int which) { return which ? twice : 0; }
int apply(operation op, int x) { return op ? op(x) : -1; }
int install(operation *slot) { *slot = twice; return 1; }
int read_counter(void) { return counter; }
"""

WRAPPED_TESTS = """namespace wrapped

test "static inline functions" {
    provide { C } { assert C.square(7) == 49 && C.box_of(5).side == 5 }
}

test "function pointers come out of C and go back in" {
    provide { C } {
        assert C.apply(C.choose(1), 21) == 42 && C.apply(C.choose(0), 21) == -1
        let slot: Option<std.ffi.CFn<fn(i32) -> i32>> = .None
        assert C.install(mut slot) == 1 && C.apply(slot, 4) == 8
    }
}

test "global variables are read and written in the library" {
    provide { C } {
        assert C.counter() == 3
        C.set_counter(10)
        assert C.counter() == 10 && C.read_counter() == 10
        assert C.label().is_some()
        C.set_origin(box { side: 9 })
        assert C.origin().side == 9
        assert C.apply(C.hook(), 1) == -1
        C.set_hook(C.choose(1))
        assert C.apply(C.hook(), 6) == 12
    }
}
"""


@needs_blood
def test_wrapper_calls(tmp_path):
    (tmp_path / "wrapped.h").write_text(WRAPPED_HEADER)
    code, out, _ = cli("generate", "wrapped.h", "--name", "wrapped", "--wrap", "-o", "out", cwd=tmp_path)
    assert (code, out["skipped"]) == (0, {"variable": 1}), out  # no set_label
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out
    package = tmp_path / "out"
    (package / "wrapped.h").write_text(WRAPPED_HEADER)
    (package / "wrapped.c").write_text(WRAPPED_SOURCE)
    manifest = package / "package.blood"
    text = manifest.read_text().replace('c_sources: ["', 'c_sources: ["wrapped.c", "')
    manifest.write_text(text.replace("symbols: [", 'symbols: ["read_counter", "apply",'))
    (package / "src/wrapped_tests.blood").write_text(WRAPPED_TESTS)
    r = subprocess.run(["blood", "test", "--db", tmp_path / ".store"], cwd=package, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


BITS_HEADER = """
typedef struct { signed char tag; int level : 3; unsigned ready : 1; unsigned big : 20; long long rest : 40; } flags;
typedef struct __attribute__((packed)) { signed char kind; unsigned id; double ratio; short list[2]; } record;
void fill_flags(flags *f);
int check_flags(const flags *f);
void fill_record(record *r);
int check_record(const record *r);
"""

BITS_SOURCE = """
#include "bits.h"
void fill_flags(flags *f) { *f = (flags){'x', -3, 1, 0xabcde, -2}; }
int check_flags(const flags *f) {
    return f->tag == 'y' && f->level == -4 && !f->ready && f->big == 0x54321 && f->rest == 0x123456789;
}
void fill_record(record *r) { *r = (record){7, 0xfeedbeef, 0.5, {-1, 2}}; }
int check_record(const record *r) {
    return r->kind == 8 && r->id == 0xdeadbeef && r->ratio == -2.5 && r->list[0] == 3 && r->list[1] == -4;
}
"""

BITS_TESTS = """namespace bits

test "Blood reads and writes what C does" {
    provide { C } {
        let f: Option<flags> = .Some(flags { bits0_: [0u64; 2] })
        C.fill_flags(mut f)
        let x = f ?? flags { bits0_: [0u64; 2] }
        assert x.tag() == 120i8 && x.level() == -3 && x.ready() == 1u32 && x.big() == 703710u32 && x.rest() == -2i64
        flags.set_tag(mut x, 121i8)
        flags.set_level(mut x, -4)
        flags.set_ready(mut x, 0u32)
        flags.set_big(mut x, 344865u32)
        flags.set_rest(mut x, 4886718345i64)
        assert C.check_flags(.Some(x)) == 1

        let r: Option<record> = .Some(record { kind: 0i8, bits1_: [0u8; 16] })
        C.fill_record(mut r)
        let y = r ?? record { kind: 0i8, bits1_: [0u8; 16] }
        assert y.kind == 7i8 && y.id() == 4276993775u32 && y.ratio() == 0.5 && y.list(0) == -1i16 && y.list(1) == 2i16
        y.kind = 8i8
        record.set_id(mut y, 3735928559u32)
        record.set_ratio(mut y, -2.5)
        record.set_list(mut y, 0, 3i16)
        record.set_list(mut y, 1, -4i16)
        assert C.check_record(.Some(y)) == 1
    }
}
"""


@needs_blood
def test_bit_fields_and_packed_members(tmp_path):
    (tmp_path / "bits.h").write_text(BITS_HEADER)
    code, out, _ = cli("generate", "bits.h", "--name", "bits", "-o", "out", cwd=tmp_path)
    assert (code, out["structs"], out["skipped"]) == (0, 2, {}), out
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out
    package = tmp_path / "out"
    (package / "bits.h").write_text(BITS_HEADER)
    (package / "bits.c").write_text(BITS_SOURCE)
    manifest = package / "package.blood"
    manifest.write_text(manifest.read_text().replace("libs: []", 'c_sources: ["bits.c"]'))
    (package / "src/bits_tests.blood").write_text(BITS_TESTS)
    r = subprocess.run(["blood", "test", "--db", tmp_path / ".store"], cwd=package, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


# A wrong offset or width in one accessor, in either direction.
@needs_blood
@pytest.mark.parametrize(
    "old, new",
    [
        ("(bindgen_get32(s.bits0_, 0, 3)", "(bindgen_get32(s.bits0_, 1, 3)"),  # reads other bits
        ("bindgen_set32(mut s.bits0_, 0, 3,", "bindgen_set32(mut s.bits0_, 0, 2,"),  # writes too little
        ("bindgen_set32(mut s.bits0_, 3, 1,", "bindgen_set32(mut s.bits0_, 3, 2,"),  # writes over a neighbor
        (".to_i32() }", ".to_u8().to_i32() }"),  # loses the sign
    ],
)
def test_verify_rejects_a_wrong_accessor(tmp_path, old, new):
    (tmp_path / "s.h").write_text(
        "struct s { int low : 3; unsigned on : 1; unsigned rest : 4; };\nint f(struct s *x);\n"
    )
    code, out, _ = cli("generate", "s.h", "--name", "case", "-o", "out", cwd=tmp_path)
    assert code == 0, out
    bindings = tmp_path / "out/src/bindings.blood"
    text = bindings.read_text()
    assert text.count(old) == 1, text
    bindings.write_text(text.replace(old, new))
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert (code, out["error"]) == (1, "struct layouts differ from C"), out


@needs_blood
def test_verify_tells_apart_what_blood_refuses(tmp_path):
    (tmp_path / "s.h").write_text("struct s { int a; };\nint f(struct s *x);\n")
    code, out, _ = cli("generate", "s.h", "--name", "case", "-o", "out", cwd=tmp_path)
    assert code == 0, out
    # Among the types, which the layout tests are built from.
    edit(tmp_path / "out/src/bindings.blood", "pub extern", "pub fn s.copy(s: s) -> i32 { s.a }\npub extern")
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert (code, out["error"]) == (1, "Blood rejects the bindings"), out


BY_VALUE_HEADER = """
struct flags { unsigned a : 3; unsigned b : 5; };
struct __attribute__((packed)) tagged { char tag; int more[0]; };
const struct flags make_flags(int a);
#define make(a) make_flags(a)
int read_flags(struct flags f, struct flags g);
#define read_both read_flags
struct tagged next(struct tagged t);
int in_order(int a, struct tagged t, int b);
"""

BY_VALUE_SOURCE = """
#include "byvalue.h"
const struct flags make_flags(int a) { struct flags f = {a, a + 1}; return f; }
int read_flags(struct flags f, struct flags g) { return f.a * 1000 + f.b * 100 + g.a * 10 + g.b; }
struct tagged next(struct tagged t) { t.tag++; return t; }
int in_order(int a, struct tagged t, int b) { return a * 100 + t.tag * 10 + b; }
"""

BY_VALUE_TESTS = """namespace byvalue

test "structs that Blood passes through a pointer" {
    provide { C } {
        let (f, g) = (flags.zero(), flags.zero())
        C.make_flags(1, mut f)
        C.make(3, mut g)
        assert C.read_both(f, g) == 1234
        let t = tagged.zero()
        C.next(tagged { tag: 4 }, mut t)
        assert t.tag == 5 && C.in_order(1, t, 3) == 153
    }
}
"""


@needs_blood
def test_wrappers_that_take_and_fill_structs(tmp_path):
    (tmp_path / "byvalue.h").write_text(BY_VALUE_HEADER)
    code, out, _ = cli("generate", "byvalue.h", "--name", "byvalue", "--wrap", "-o", "out", cwd=tmp_path)
    assert (code, out["skipped"]) == (0, {}), out
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out
    package = tmp_path / "out"
    edit(package / "package.blood", 'c_sources: ["', 'c_sources: ["byvalue.c", "')
    (package / "byvalue.h").write_text(BY_VALUE_HEADER)
    (package / "byvalue.c").write_text(BY_VALUE_SOURCE)
    (package / "src/byvalue_tests.blood").write_text(BY_VALUE_TESTS)
    r = subprocess.run(["blood", "test", "--db", tmp_path / ".store"], cwd=package, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
