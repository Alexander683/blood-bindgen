"""--wrap leaves out what a wrapper would not bind as the header means it."""

import json
import platform
import subprocess

import pytest
from test_cli import cli, generated, needs_blood


def generate(tmp_path, header):
    generated(header, tmp_path, "--wrap")
    report = json.loads((tmp_path / "out/report.json").read_text())
    return {s["name"]: (s["kind"], s["why"]) for s in report["skipped"]}


def bindings(tmp_path):
    return (tmp_path / "out/src/bindings.blood").read_text()


SLOT = ("function", "pointer to a function pointer")
MACRO = "a macro replaces the name"
TAKEN = "the wrapper symbol is taken"
DEFINES = "the header defines {}, which wrappers.c would define again"

CASES = {
    "an array of callbacks is not one slot": (
        """typedef int (*op)(int);
        void a(op *slots, unsigned long capacity);
        void b(op *slots, int max_ops);
        void c(op *slots, void *context, unsigned long room);
        void d(unsigned entries, op *slots);
        int e(op *list, unsigned long *count);
        int f(op *, void *, unsigned long);
        void g(op *list, void *context, int entries);
        void h(op slot[2]);
        int install(op *slot, const char *name, int flags);
        int find(int type, int *nid, op *keygen);""",
        {k: SLOT for k in "abcdefgh"},
    ),
    "a macro with the name": (
        """static inline int add(int a) { return a; }
        static inline int other(int a) { return -a; }
        #define add other
        extern int counter;
        extern int spare;
        #define counter spare
        extern int self;
        #define self self""",
        {"add": ("function", MACRO), "counter": ("variable", MACRO), "set_counter": ("variable", MACRO)},
    ),
    "a macro with the name of a type": (
        """typedef unsigned char num;
        extern num level;
        static inline num twice(num x) { return x; }
        #define num _Bool""",
        {"level": None, "set_level": None, "twice": ("function", MACRO), "num": ("macro", "type")},
    ),
    "a macro named like a setter": (
        "extern int level;\nvoid update(int v);\n#define set_level(v) update(v)",
        {"set_level": ("variable", "the name is taken")},
    ),
    "a variable named like a setter": (
        "extern int foo;\nextern const int set_foo;",
        {"set_foo": ("variable", "the name is taken")},
    ),
    "a skipped function named like a setter": (
        "extern int foo;\nint set_foo(const char *format, ...);",
        {"set_foo": ("variable", "the name is taken")},
    ),
    "the wrapper symbol is in the header": (
        """extern int foo;
        int case_wrap_foo(void);
        static inline int bar(void) { return 1; }
        #ifdef __APPLE__
        extern int renamed(void) __asm__("_case_wrap_bar");
        #else
        extern int renamed(void) __asm__("case_wrap_bar");
        #endif""",
        {"foo": ("variable", TAKEN), "bar": ("function", TAKEN), "set_foo": None},
    ),
    "the header defines a variable": (
        "int shared;\nstatic inline int one(void) { return 1; }",
        {
            k: (v, DEFINES.format("shared"))
            for k, v in {"shared": "variable", "set_shared": "variable", "one": "function"}.items()
        },
    ),
    "the header defines a function": (
        "int two(void) { return 2; }\nstatic inline int one(void) { return 1; }",
        {"two": ("function", "inline"), "one": ("function", DEFINES.format("two"))},
    ),
    "a hidden variable": (
        """extern __attribute__((visibility("hidden"))) int one;
        extern __attribute__((visibility("internal"))) int two[2];
        #pragma GCC visibility push(hidden)
        extern int three;
        #pragma GCC visibility pop
        extern int shown;""",
        {k: ("variable", "hidden symbol") for k in ("one", "two", "three")},
    ),
    "a register, and a void": (
        """#ifdef __aarch64__
        register unsigned long long stack __asm__("sp");
        #else
        register unsigned long long stack __asm__("rsp");
        #endif
        extern void end;""",
        {"stack": ("variable", "register variable"), "end": ("variable", "type void")},
    ),
    "C that only fails without optimization": (
        """void too_big(void) __attribute__((error("too big")));
        static inline int check(int n) { int limit = 4; if (limit > 8) too_big(); return n; }""",
        {"check": ("function", "C cannot compile the wrapper")},
    ),
    "a poisoned name": (
        "static inline int old(void) { return 1; }\n#pragma GCC poison old",
        {"old": ("function", "C cannot compile the wrapper")},
    ),
    "C that only fails when compiled": (
        """int nope(void);
        static inline __attribute__((always_inline, target("sse4a"))) int fast(int x) { return x; }""",
        {"fast": ("function", "C cannot compile the wrapper")},
    ),
    "a poisoned name beside a macro": (
        """static inline int old(void) { return 1; }
        static inline int add(int a) { return a; }
        int other(int a);
        #define add other
        #pragma GCC poison old""",
        {"old": ("function", "C cannot compile the wrapper"), "add": ("function", MACRO)},
    ),
    "errors inside the header, found in two stages": (
        """void refuse(void) __attribute__((error("no")));
        static inline void old_api(void) { refuse(); }
        static inline int fine(void) { return 1; }
        struct box { const int side; };
        extern struct box current;""",
        {
            "old_api": ("function", "C cannot compile the wrapper"),
            "set_current": ("variable", "C cannot compile the wrapper"),
        },
    ),
    "static const pointers into the C file": (
        """static int own;
        static int *const to_static = &own;
        static const int *const view = &own;
        static int *const to_literal = &(int){1};
        static int *const decayed = (int[]){1, 2};
        typedef struct { int *p; } holder;
        static const holder held = { &own };
        static const char *const text = "x";
        static const int number = 3;
        extern int shared;
        static int *const to_shared = &shared;""",
        {
            k: ("variable", "static variable")
            for k in ("own", "to_static", "view", "to_literal", "decayed", "held", "to_shared")
        },
    ),
}


@pytest.mark.parametrize("header, expected", CASES.values(), ids=CASES)
def test_left_out(tmp_path, header, expected):
    skipped = generate(tmp_path, header)
    assert skipped == {k: v for k, v in expected.items() if v}
    if all(v != ("function", "inline") for v in expected.values() if v):
        code, out, _ = cli("verify", "out", cwd=tmp_path)
        assert code == 0 or out["error"] == "blood is not available", out


def test_a_global_that_holds_structs_keeps_them_in_c(tmp_path):
    generate(
        tmp_path,
        """struct s { int x; }; struct u { int x; };
        extern struct s **table; extern struct u *many[4];
        int touch_s(struct s *x); int touch_u(struct u *x);""",
    )
    text = bindings(tmp_path)
    assert "fn touch_s(x: Option<std.ffi.MutPtr<s>>)" in text, text
    assert "fn touch_u(x: Option<std.ffi.MutPtr<u>>)" in text, text


def test_read_only_static_data_and_unnamed_prototypes(tmp_path):
    skipped = generate(
        tmp_path,
        """static const char text[] = "hi";
        static const char *const message = text;
        typedef struct { long a; } pair;
        static inline long sum(const pair *, int);
        static inline long sum(const pair *items, int count) { return count ? items->a : 0; }
        typedef void (*logger)(const char *, ...);
        int load(void (*plugin)(logger log));""",
    )
    assert skipped == {}, skipped
    out = bindings(tmp_path)
    assert "fn text() -> std.ffi.Ptr<" in out, out
    assert "fn sum(@ptr items: Option<[pair]>, count: i32)" in out, out
    assert "fn load(plugin: Option<std.ffi.CFn<fn(Option<std.ffi.MutPtr<()>>)>>)" in out, out


@pytest.mark.skipif(platform.machine() != "x86_64", reason="uses x86 intrinsics")
def test_wrappers_are_compiled_for_the_processor_blood_builds_for(tmp_path):
    skipped = generate(
        tmp_path,
        """#include <smmintrin.h>
        static inline int low(int a) {
            return _mm_cvtsi128_si32(_mm_mullo_epi32(_mm_set1_epi32(a), _mm_set1_epi32(a)));
        }""",
    )
    assert skipped == {}, skipped


def test_array_parameters_that_only_make_sense_in_their_list(tmp_path):
    skipped = generate(
        tmp_path,
        """static inline int sized(int n, int items[n]) { return items[n - 1]; }
        static inline int star(int, int[*]);
        static inline int star(int n, int items[n]) { return items[0]; }
        static inline int at_least(const int items[static 4]) { return items[3]; }
        static inline int fixed_address(int items[const 4]) { return items[3]; }""",
    )
    assert skipped == {}, skipped
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0 or out["error"] == "blood is not available", out


def test_a_noreturn_parameter(tmp_path):
    header = "typedef void (*handler)(int);\nhandler install(handler h __attribute__((noreturn)));"
    assert generate(tmp_path, header) == {}
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0 or out["error"] == "blood is not available", out


def test_a_variadic_function_that_needs_a_wrapper(tmp_path):
    (tmp_path / "x.h").write_text("typedef int (*op)(int);\nop lookup(const char *name, ...);")
    args = ("generate", "x.h", "--name", "x", "--wrap", "--variadic", "lookup=i32", "-o", "out")
    code, out, _ = cli(*args, cwd=tmp_path)
    assert (code, out["functions"], out["skipped"]) == (0, 0, {"function": 1}), out
    report = json.loads((tmp_path / "out/report.json").read_text())
    assert report["skipped"][0]["why"] == "variadic function that needs a wrapper"


@needs_blood
@pytest.mark.skipif(platform.system() in ("Darwin", "Windows"), reason="Mach-O and COFF wrappers share one section")
def test_a_variable_that_the_library_lacks_spares_the_other_wrappers(tmp_path):
    generate(tmp_path, "extern int missing;\nstatic inline int one(void) { return 1; }")
    package = tmp_path / "out"
    (package / "src/case_tests.blood").write_text(
        'namespace case\n\ntest "one" {\n    provide { C } { assert C.one() == 1 }\n}\n'
    )
    r = subprocess.run(["blood", "test", "--db", tmp_path / ".store"], cwd=package, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


@needs_blood
def test_callbacks_inside_callbacks_keep_their_type(tmp_path):
    generate(
        tmp_path,
        """typedef int (*op)(int);
        typedef op (*factory)(int);
        factory get(void);
        void use(void (*takes)(op o));""",
    )
    inner = "Option<std.ffi.CFn<fn(i32) -> i32>>"
    text = bindings(tmp_path)
    assert f"fn get() -> Option<std.ffi.CFn<fn(i32) -> {inner}>>" in text, text
    assert f"fn use(takes: Option<std.ffi.CFn<fn({inner})>>)" in text, text
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert code == 0, out


def test_getters_have_the_comments_of_the_header(tmp_path):
    generate(tmp_path, "/** How many. */\nextern int count;\nextern int level; /**< The level. */\n")
    text = bindings(tmp_path)
    assert "    /// How many.\n    fn count()" in text, text
    assert "    /// The level.\n    fn level()" in text, text


def test_the_doc_of_an_array_of_arrays_says_its_size(tmp_path):
    generate(tmp_path, "/** The board. */\nextern int grid[2][3];\n\nextern char cube[][2][4];\n\nextern int row[3];\n")
    text = bindings(tmp_path)
    assert "    /// The board.\n    /// The first element of `grid[2][3]`.\n    fn grid()" in text, text
    assert "    /// The first element of `cube[][2][4]`.\n    fn cube()" in text, text
    assert "`row[3]`" not in text, text


def test_time_does_not_change_the_wrappers(tmp_path):
    generate(tmp_path, "static inline const char *built(void) { return __DATE__ __TIME__; }")
    assert "Jan  1 1970" in (tmp_path / "out/native/wrappers.c").read_text()


def test_a_warning_that_the_header_makes_an_error_spares_the_wrappers(tmp_path):
    generate(tmp_path, '#pragma GCC diagnostic error "-Wmissing-prototypes"\nstatic inline int one(void) { return 1; }')
    subprocess.run(["clang", "-fsyntax-only", tmp_path / "out/native/wrappers.c"], check=True)


@needs_blood
def test_verify_wants_wrappers_c_in_the_manifest(tmp_path):
    generate(tmp_path, "extern int counter;")
    manifest = tmp_path / "out/package.blood"
    manifest.write_text(manifest.read_text().replace("common: Link {", "common: Link { // ") + "// ")
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert (code, out["error"]) == (1, "the package is not what generate writes"), out


def test_an_alias_does_not_change_a_type_named_like_the_wrapper(tmp_path):
    source = "struct s { unsigned a : 3; };\ntypedef struct s case_wrap_f_t;\nint f(case_wrap_f_t x);\n#define g f\n"
    assert generate(tmp_path, source) == {}
    wrappers = (tmp_path / "out/native/wrappers.c").read_text()
    assert "case_wrap_g(__typeof__(case_wrap_f_t) *bindgen_0)" in wrappers
