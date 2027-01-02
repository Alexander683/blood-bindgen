"""Mistakes that `verify` once accepted, found by altering bindings and the model behind them."""

import shutil
from dataclasses import replace

import pytest
from test_cli import edit, needs_blood

from blood_bindgen import cli, probes
from blood_bindgen.model import Address, Array, Failure, First, Pointer, Record, Scalar, Struct

HEADER = """
typedef struct pair { int left; char *name; } pair;
union number { int i; float f; };
struct __attribute__((packed)) wire { char tag; int list[3]; };
typedef struct { int x; int X; } caps;  // two fields
#define LIMIT 3
int first(int a, int b);
int second(int a, int b);
void fill(int *items, int count);
int read_all(pair *p, union number *n, struct wire *w, caps *c);
int sum_all(union number *items, int count);
"""


def command(*args):
    a = cli.arguments([str(x) for x in args])
    return getattr(cli, a.command)(a)


@pytest.fixture(scope="module")
def package(tmp_path_factory):
    folder = tmp_path_factory.mktemp("mutants")
    (folder / "m.h").write_text(HEADER)
    command("generate", folder / "m.h", "--name", "m", "--lib", "m", "-o", folder / "out")
    assert command("verify", folder / "out")["ok"]
    return folder / "out"


BINDINGS, MANIFEST = "src/bindings.blood", "package.blood"
SECOND = "    fn second(a: i32, b: i32) -> i32 = "


@needs_blood
@pytest.mark.parametrize(
    "file, good, bad",
    [
        (BINDINGS, '"first"\n' + SECOND + '"second"', '"second"\n' + SECOND + '"first"'),
        (BINDINGS, "    fn first(", '    fn ghost(a: i64) = "second"\n    fn first('),
        (BINDINGS, "Address { bits: p.raw() }", "Address { bits: 0 }"),
        (BINDINGS, "pub fn Address.of<", "//\vpub fn Address.of<"),  # a comment: \v ends no line in Blood
        (MANIFEST, 'libs: ["m"]', "libs: []"),
    ],
    ids=["symbol", "added", "helper", "hidden", "lib"],
)
def test_verify_rejects_an_edit_that_c_cannot_see(package, tmp_path, file, good, bad):
    shutil.copytree(package, tmp_path, dirs_exist_ok=True)
    edit(tmp_path / file, good, bad, 1)
    with pytest.raises(Failure) as e:
        command("verify", tmp_path)
    assert (e.value.code, e.value.error) == (1, "the package is not what generate writes")


@needs_blood
def test_comments_may_change(package, tmp_path):
    shutil.copytree(package, tmp_path, dirs_exist_ok=True)
    edit(tmp_path / BINDINGS, "pub const LIMIT", "/// Added by hand.\npub const LIMIT")
    assert command("verify", tmp_path)["ok"]


DECLARATIONS = """
typedef struct { long a, b; } l2;
typedef struct { unsigned long a, b; } u2;
typedef struct { unsigned char flag; } flags;
typedef struct { long long x; } wide;
typedef struct { unsigned char on; } lone;
typedef struct { short list[3]; long end; } padded;
typedef struct { int grid[2][1]; } matrix;
extern unsigned char level;
union number { int i; float f; };
void count(int n);
void seventh(int a, int b, int c, int d, int e, int f, l2 g);
void use(u2 x);
void byte(unsigned char x);
void write(int *out);
void three(const int sizes[3]);
void hold(flags *f, wide *w, union number *n);
void later(void (*call)(union number a, double b, long c));
static inline void inlined(int n) {}
"""


def retype(name, type, how=None):
    """A generator that gets the last parameter of one function wrong."""

    def mutate(lib):
        f = next(f for f in lib.functions if f.name == name)
        p = f.params[-1]
        f.params[-1] = replace(p, type=type, how=how or p.how)

    return mutate


def refield(name, type):
    def mutate(lib):
        lib.structs[name].fields[0] = (lib.structs[name].fields[0][0], type)

    return mutate


def swap_in_callback(lib):
    f = next(f for f in lib.functions if f.name == "later")
    a, b, c = f.params[0].type.args
    f.params[0] = replace(f.params[0], type=replace(f.params[0].type, args=(a, c, b)))


SECOND_WAY = "the declarations differ from the header"


@needs_blood
@pytest.mark.parametrize(
    "mutate, error",
    [
        (retype("count", Scalar("u32", 4)), SECOND_WAY),
        (retype("count", Scalar("f64", 8)), "function signatures differ from C"),
        (retype("seventh", Record("u2")), SECOND_WAY),
        (retype("byte", Scalar("bool", 1)), SECOND_WAY),
        (retype("write", Scalar("i32", 4), "slice"), SECOND_WAY),
        (retype("three", Pointer(True, Scalar("u32", 4))), SECOND_WAY),
        (retype("three", Pointer(False, Scalar("i32", 4))), SECOND_WAY),
        (retype("inlined", Scalar("u32", 4)), SECOND_WAY),
        (retype("set_level", Scalar("bool", 1)), SECOND_WAY),
        (refield("flags", Scalar("bool", 1)), SECOND_WAY),
        (refield("lone", Scalar("bool", 1)), SECOND_WAY),
        (refield("wide", Address()), SECOND_WAY),
        (refield("number", Scalar("u32", 4)), "struct layouts differ from C"),
        (refield("padded", Array(Scalar("i16", 2), 4)), "struct layouts differ from C"),
        (refield("matrix", Array(Array(Scalar("i32", 4), 2), 1)), "struct layouts differ from C"),
        (swap_in_callback, "function signatures differ from C"),
    ],
    ids=[
        "sign",
        "register",
        "struct",
        "bool",
        "lent",
        "array",
        "const",
        "wrapper",
        "variable",
        "flag",
        "unused",
        "address",
        "union",
        "padding",
        "shape",
        "callback",
    ],
)
def test_verify_rejects_a_mistake_of_the_generator(mutate, error, tmp_path, monkeypatch):
    (tmp_path / "m.h").write_text(DECLARATIONS)
    read = cli.read

    def wrong(*args, **options):
        reader, lib = read(*args, **options)
        mutate(lib)
        return reader, lib

    monkeypatch.setattr(cli, "read", wrong)
    command("generate", tmp_path / "m.h", "--name", "m", "--wrap", "-o", tmp_path / "out")
    with pytest.raises(Failure) as e:
        command("verify", tmp_path / "out")
    assert (e.value.code, e.value.error) == (1, error), e.value.details


def test_probe_values_tell_members_apart():
    fields = [(f"f{i}", Scalar("u32", 4)) for i in range(300)]
    fields += [("x", Scalar("f32", 4)), ("y", Scalar("f64", 8)), ("long", Array(Scalar("u8", 1), 9))]
    struct = Struct("s", "struct s", 0, 1, fields)
    values = {probes.member_of(path): value for path, _, _, value in probes.cases({"s": struct}, struct)[0]}
    assert len({v for name, v in values.items() if name.startswith(".f")}) == 300
    assert all(v < 0 and v != int(v) for v in (values[".x"], values[".y"]))
    assert ".long[4]" in values


NEWER = """
typedef struct bits { unsigned lo : 3; unsigned hi : 5; } bits;
extern int grid[2][3];
static inline int minus(int a, int b) { return a - b; }
int take(int a);
int other(int a);
#define renamed take
int print(const char *format, ...);
void use(bits *b);
"""
OPTIONS = ("--name", "m", "--wrap", "--variadic", "print=i32")


@pytest.fixture(scope="module")
def newer(tmp_path_factory):
    folder = tmp_path_factory.mktemp("newer")
    (folder / "m.h").write_text(NEWER)
    command("generate", folder / "m.h", *OPTIONS, "-o", folder / "out")
    assert command("verify", folder / "out")["ok"]
    return folder / "out"


NOT_OURS = "the package is not what generate writes"
WRAPPERS = "native/wrappers.c"


REJECTS, SIGNATURES = "Blood rejects the bindings", "function signatures differ from C"


@needs_blood
@pytest.mark.parametrize(
    "file, good, bad, error",
    [
        (BINDINGS, "...arg0: i32", "...arg0: u32", REJECTS),
        (BINDINGS, "...arg0: i32", "arg0: i32", SIGNATURES),
        (BINDINGS, 'i32 = "print"', 'i32 = "printf"', REJECTS),
        (BINDINGS, "grid() -> std.ffi.MutPtr", "grid() -> std.ffi.Ptr", REJECTS),
        (WRAPPERS, "return &grid[0][0]", "return &grid[0][1]", NOT_OURS),
        (WRAPPERS, "(bindgen_0, bindgen_1)", "(bindgen_1, bindgen_0)", NOT_OURS),
    ],
    ids=["variadic-type", "dots", "variadic-symbol", "array-const", "array-element", "inline-arguments"],
)
def test_verify_rejects_an_edit_of_newer_bindings(newer, tmp_path, file, good, bad, error):
    shutil.copytree(newer, tmp_path, dirs_exist_ok=True)
    edit(tmp_path / file, good, bad, 1)
    with pytest.raises(Failure) as e:
        command("verify", tmp_path)
    assert (e.value.code, e.value.error) == (1, error), e.value.details


def rebind(name, **changes):
    def mutate(lib):
        f = next(f for f in lib.functions if f.name == name)
        for key, value in changes.items():
            setattr(f, key, value)

    return mutate


def widen(lib):
    m = lib.structs["bits"].members[0]
    lib.structs["bits"].members[0] = replace(m, width=m.width + 1)


@needs_blood
@pytest.mark.parametrize(
    "mutate, error",
    [
        (rebind("print_i32", fixed=None), "function signatures differ from C"),
        (rebind("renamed", symbol="other"), "function signatures differ from C"),
        (rebind("grid", result=First(False, Scalar("i64", 8))), SECOND_WAY),
        (widen, "struct layouts differ from C"),
    ],
    ids=["dots", "alias", "array", "bit-field"],
)
def test_verify_rejects_a_mistake_in_newer_bindings(mutate, error, tmp_path, monkeypatch):
    (tmp_path / "m.h").write_text(NEWER)
    read = cli.read

    def wrong(*args, **options):
        reader, lib = read(*args, **options)
        mutate(lib)
        return reader, lib

    monkeypatch.setattr(cli, "read", wrong)
    command("generate", tmp_path / "m.h", *OPTIONS, "-o", tmp_path / "out")
    with pytest.raises(Failure) as e:
        command("verify", tmp_path / "out")
    assert (e.value.code, e.value.error) == (1, error), e.value.details
