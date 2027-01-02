"""Pointers that real libraries showed to be easy to get wrong."""

import sys

import pytest
from system import native
from test_cli import REJECTED, blood_test, cli, generated, needs_blood

from blood_bindgen import pointers


def raw(t, mut="Mut"):
    return f"Option<std.ffi.{mut}Ptr<{t}>>"


# One case for each thing that tells two rules apart, after `struct s { int x; };`.
CASES = [
    # Nothing says that C keeps it: it is lent.
    ("int f(const int *v);", "@ptr v: Option<[i32]>"),
    ("int f(const char *text);", "text: Option<std.ffi.CStr>"),
    ("int f(struct s *a);", "mut a: Option<s>"),
    ("int f(int **out);", "mut out: Option<std.ffi.MutPtr<i32>>"),
    # A new object, a callback, a `T **` to point into it, a stream that may store it, or it is freed.
    ("struct o; struct o *f(const int *v);", f"v: {raw('i32', '')}"),
    ("void *f(unsigned char *v, int n);", f"v: {raw('u8')}"),
    ("struct o; int f(const int *v, struct o **out);", f"v: {raw('i32', '')}"),
    ("int f(const void *v, int n, void (*done)(void *));", f"v: {raw('()', '')}"),
    ("int f(const char *s, const char **end);", "s: Option<std.ffi.CStr>"),
    ("int f(const unsigned char *v, const unsigned char **end);", f"v: {raw('u8', '')}"),
    ("struct z { char *next; }; int f(struct z *z, const unsigned char *d);", f"d: {raw('u8', '')}"),
    ("struct z { char *next; }; int f(struct z *z, const char *version);", "version: Option<std.ffi.CStr>"),
    ("struct z { char *next; }; int f(struct z z[1], const int *v);", f"v: {raw('i32', '')}"),
    ("struct z { char *next; }; typedef struct z zs[1]; int f(const zs z, const int *v);", "@ptr v: Option<[i32]>"),
    ("struct z { char *next; }; int f(const struct z *z, const int *v);", "z: Option<z>, @ptr v: Option<[i32]>"),
    ("void s_free(const int *ids);", f"ids: {raw('i32', '')}"),
    ("int s_realloc(void *p, int size);", f"p: {raw('()')}"),
    ("int FreeType_init(const int *v);", "@ptr v: Option<[i32]>"),
    # Text is kept less often.
    ("struct o; struct o *f(const char *s);", "s: Option<std.ffi.CStr>"),
    ("struct o; struct o *f(const char *s, void (*done)(void *));", f"s: {raw('i8', '')}"),
    # A `void *` that C writes needs a count next to it.
    ("int f(void *d);", f"d: {raw('()')}"),
    ("int f(const void *d);", "@ptr d: Option<[u8]>"),
    ("int f(void *d, int size);", "@ptr mut d: [u8]"),
    ("int f(int *count, void *d);", "@ptr mut d: [u8]"),
    # Structs that stay C's.
    ("const struct s *g(void); int f(const struct s *a);", f"a: {raw('s', '')}"),
    ("struct s **g(void); int f(struct s *a);", f"a: {raw('s')}"),
    ("struct m { void (*go)(void); int n; int k; }; int f(const struct m *v);", f"v: {raw('m', '')}"),
    ("struct a { short family; char data[14]; }; int f(const struct a *v);", f"v: {raw('a', '')}"),
    ("int f(const struct s *key);", f"key: {raw('s', '')}"),
    ("struct z { char *next; }; void f(struct z z[1], const unsigned char *d);", f"d: {raw('u8', '')}"),
    ("void s_free(struct s *a);", f"a: {raw('s')}"),
    ("struct z { const struct s *s; }; void z_set(struct z *z, const struct s *a);", f"a: {raw('s', '')}"),
    ("int f(struct s *a, unsigned long total[1], int max_items);", "@ptr mut a: [s]"),
    ("int *f(struct s *items, int count);", f"items: {raw('s')}"),
    (
        "struct m { void (*go)(void); }; struct c { int v; struct m m; }; int f(const struct c *c);",
        f"c: {raw('c', '')}",
    ),
    ("struct p { int n; unsigned char data[1]; }; int f(const struct p *p);", f"p: {raw('p', '')}"),
    ("int f(const struct s *pkey);", "pkey: Option<s>"),
    ("int thing_set(const int *v);", f"v: {raw('i32', '')}"),
    ("int thing_reset(const int *v);", "@ptr v: Option<[i32]>"),
    ("struct z { char *next; }; int init(struct z a[1]); int f(const struct z *a);", f"f(a: {raw('z', '')})"),
    (
        "struct h { int n; }; struct a { struct h h; }; struct b { struct h h; }; struct c { struct h h; }; "
        "int f(const struct h *p);",
        f"p: {raw('h', '')}",
    ),
    (
        "struct h { int n; }; struct a { struct h h; }; struct b { struct h h; }; int f(struct h *p);",
        "mut p: Option<h>",
    ),
    ("struct z { char *v; }; struct z f(struct s *a);", f"a: {raw('s')}"),
    # One struct, or several.
    ("int f(const struct s *a, int flags, int len);", "@ptr a: Option<[s]>"),
    ("int f(struct s *, int);", "@ptr mut arg0_: [s]"),
    ("int f(int *count, struct s *out);", "@ptr mut out: [s]"),
    ("int f(const struct s *iov);", "@ptr iov: Option<[s]>"),
    ("typedef const struct s cs3[3]; int f(cs3 v);", "@ptr v: Option<[s]>"),
    # One output pointer, or several.
    ("int f(int count, void **block);", f"block: {raw('std.ffi.MutPtr<()>')}"),
    ("struct o; int f(const char *sql, int len, struct o **out);", "mut out: Option<std.ffi.MutPtr<o>>"),
    ("int f(char **strv);", f"strv: {raw('std.ffi.MutPtr<i8>')}"),
    ("int f(char **, int);", f"arg0_: {raw('std.ffi.MutPtr<i8>')}"),
]


def test_words():
    for rule, yes, no in (
        (pointers.COUNT, "nmemb buf_len avail_out numItems n_rows", "on kind long_name"),
        (pointers.PLURAL, "items argv envp iov str_array names_out", "bus class status"),
        (pointers.FREES, "s_free unmap_file mydallocx s_realloc", "freeze freetype_init funmap"),
    ):
        assert all(map(rule.search, yes.split())) and not any(map(rule.search, no.split()))


@pytest.mark.parametrize("c, blood", CASES)
def test_what_c_may_keep(c, blood, tmp_path):
    text, _ = generated(f"struct s {{ int x; }};\n{c}\n", tmp_path)
    assert native(blood) in text


@pytest.mark.parametrize(
    "constructor, blood",
    [
        ("struct s *s_new(void);", "a: Option<std.ffi.MutPtr<s>>"),
        ("struct s *s_copy(const struct s *a);", "mut a: Option<s>"),
    ],
)
def test_constructor_next_to_the_struct(constructor, blood, tmp_path):
    (tmp_path / "dep.h").write_text(f"struct s {{ int x; }};\n{constructor}\n")
    text, _ = generated('#include "dep.h"\nvoid f(struct s *a);\n', tmp_path)
    assert f"fn f({blood})" in text


HEADER = """
typedef struct { long value; } item;
long total(item *fds, unsigned long nfds);
void draw(void *display, item *, int);
char *name_new(void);
void name_free(char *name);
void *block_new(unsigned long size);
void block_free_sized(void *block, unsigned long size);
char **names_new(void);
int names_length(char **str_array);
void names_free_strv(char **str_array);
__attribute__((weak)) int live(void);
"""

SOURCE = """
#include <stdlib.h>
#include <string.h>
#include "meaning.h"
static int count;
static void *last;
long total(item *fds, unsigned long nfds) { long t = 0; while (nfds--) t += fds[nfds].value; return t; }
void draw(void *display, item *items, int n) { while (n--) items[n].value += 1; }
char *name_new(void) { count++; return last = strdup("x"); }
void name_free(char *name) { if (name == last) count--; free(name); }
void *block_new(unsigned long size) { count++; return last = malloc(size); }
void block_free_sized(void *block, unsigned long size) { if (block == last) count--; free(block); }
char **names_new(void) {
    char **n = calloc(3, sizeof *n);
    n[0] = strdup("a"); n[1] = strdup("b"); count++;
    return n;
}
int names_length(char **n) { int i = 0; while (n[i]) i++; return i; }
void names_free_strv(char **n) { for (int i = 0; n[i]; i++) free(n[i]); free(n); count--; }
int live(void) { return count; }
"""

TESTS = """namespace meaning

test "C reads and writes every element" {
    provide { C } {
        let items: Vec<item> = Vec.filled(3, item { value: 5 })
        assert C.total(mut items, std.ffi.CULong.from_u64(3)).to_i64() == 15
        C.draw(.None, mut items, 3)
        assert items[0].value == 6 && items[2].value == 6
    }
}

test "C frees its own pointers" {
    provide { C } {
        C.name_free(C.name_new())
        let size = std.ffi.CULong.from_u64(16)
        C.block_free_sized(C.block_new(size), size)
        let names = C.names_new()
        assert C.names_length(names) == 2
        C.names_free_strv(names)
        assert C.live() == 0
    }
}
"""


@needs_blood
def test_calls(tmp_path):
    (tmp_path / "meaning.h").write_text(HEADER)
    code, out, _ = cli("generate", "meaning.h", "--name", "meaning", "-o", "out", cwd=tmp_path)
    assert (code, out["skipped"]) == (0, {}), out
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out
    package = tmp_path / "out"
    if sys.platform == "win32":
        tests = (
            TESTS.replace(".to_i64()", "")
            .replace("std.ffi.CULong.from_u64(3)", "3u32")
            .replace("std.ffi.CULong.from_u64(16)", "16u32")
        )
    else:
        tests = TESTS
    blood_test(package, "meaning", HEADER, SOURCE, tests)

    # Sabotage: a narrower count for the array, and a wrong result of a weak function.
    bindings = package / "src/bindings.blood"
    good = bindings.read_text(encoding="utf-8")
    nfds = ("nfds: u32", "nfds: u64") if sys.platform == "win32" else ("nfds: std.ffi.CULong", "nfds: u32")
    for old, new in [nfds, ("fn live() -> i32", "fn live() -> i64")]:
        assert old in good
        bindings.write_text(good.replace(old, new))
        code, out, _ = cli("verify", "out", cwd=tmp_path)
        assert (code, out["error"]) == (1, REJECTED), out


def test_check_accepts_a_const_array(tmp_path):
    generated("struct s { int x; };\nint f(const int v[2], const struct s items[], int n);\n", tmp_path)
    code, out, _ = cli("check", "case.h", "out/src/bindings.blood", cwd=tmp_path)
    assert (code, out["unchecked"]) == (0, []), out
