"""The C side: clang evaluates the constants, and struct values are built by C."""

import os
import pathlib
import re
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor

from .model import Array, Constant, Failure, Member, Record, Storage, has_storage, holds

TIMEOUT = 600  # seconds for one run of clang or Blood
QUIET = '#pragma clang diagnostic ignored "-Weverything"\n'  # a header may make errors of warnings
# A header may leave a macro called `return` or `int` behind, which would change the C that follows it.
KEYWORDS = "".join(f"#undef {w}\n" for w in "const if int long return sizeof struct union unsigned void".split())
SIGNED = ("i8", "i16", "i32", "i64", "long", "ssize_t", "off_t")

# The order of `BINDGEN_NUMBER`: kind 1 is i8.
KINDS = ("i8", "u8", "i16", "u16", "bool", "i32", "u32", "i64", "u64", "f32", "f64")

# Nothing is run: each constant initializes a static variable, whose value is read in the IR of clang.
GLOBALS = r"""
// Every name here has a prefix: a macro of the header may be called `n` or `v`. These would change the result.
#undef static
#undef _Bool
#ifdef __cplusplus
#undef bool
#undef constexpr
#define _Bool bool
// Before C++11, each line is an error, so nothing is told.
#define BINDGEN_STATIC static constexpr
#else
#define BINDGEN_STATIC static
#endif
#undef _Generic
#undef __builtin_bit_cast
// A second argument is an error: `#define RGB 1, 2, 3` is not one value.
static void bindgen_one(_Bool bindgen_v) {}
// The kind and the value: integers are extended to 64 bits and floats are their bits, so nothing is lost.
// `+ 0` promotes the narrow types that a cast gives, so they are matched first. No braces around `x`: a macro
// with a `;` would end the function there, and the next line would be blamed too.
// In C++, a class or union (12 and 13) that converts to a number is not one.
#define BINDGEN_NUMBER(i, x) { (void)sizeof((bindgen_one(x), 0)); \
    _Static_assert(__builtin_classify_type(x) < 12, ""); BINDGEN_STATIC int bindgen_k##i = \
    _Generic((x), char: (char)-1 < 0 ? 1 : 2, signed char: 1, unsigned char: 2, short: 3, unsigned short: 4, \
    _Bool: 5, default: _Generic((x) + 0, int: 6, unsigned: 7, long: 8, long long: 8, unsigned long: 9, \
    unsigned long long: 9, float: 10, double: 11)); BINDGEN_STATIC unsigned long long bindgen_v##i = _Generic((x) + 0, \
    float: __builtin_bit_cast(unsigned, _Generic((x) + 0, float: (x), default: 0.f)), \
    double: __builtin_bit_cast(unsigned long long, _Generic((x) + 0, double: (x), default: 0.)), \
    default: (x)); }
// Only a string literal can initialize an array.
#define BINDGEN_STRING(i, x) { (void)sizeof(x); BINDGEN_STATIC const char bindgen_v##i[] = x; }
#ifdef __cplusplus
extern "C"
#endif
void bindgen_constants(void) {
"""
# A variable in the IR. An address, as in `(long)&errno`, is not a number, so it does not match.
# C++ mangles its name.
VARIABLE = (
    r"^@(?:bindgen_constants\.|_ZZ17bindgen_constantsE\d+|\"\?)bindgen_{}(\d+)(?:@\?[^\"]*bindgen_constants@[^\"]*\")?"
    r" = internal (?:global|constant) "
)


def evaluate(header: str, cflags: list[str], names: list[str]) -> tuple[dict, set]:
    """({name: Constant} of what is one number or string, the names whose value depends on where they are)."""
    values, checks = {}, []
    with ThreadPoolExecutor() as pool:  # each run of clang reads the whole header again
        for macro in ("BINDGEN_NUMBER", "BINDGEN_STRING"):
            first = compile_constants(header, cflags, [n for n in names if n not in values], macro)
            values |= first
            # A second time, as if from another file, line and day: `__LINE__` and friends are not constants.
            again = pool.submit(compile_constants, header, cflags, list(first), macro, moved=True)
            checks.append((first, again))
        return values, {n for first, again in checks for n, c in first.items() if again.result().get(n) != c}


def evaluate_constants(header: str, cflags: list[str], names: list[str]):
    """Returns ([Constant], {rejected_name: why}). clang computes every value and its type."""
    values, moved = evaluate(header, cflags, names)
    rejected = rejection_reasons(header, cflags, [n for n in names if n not in values])
    rejected |= dict.fromkeys([n for n in names if n in moved], "depends on where it is used")
    return [values[n] for n in names if n in values and n not in moved], rejected


def clang(*args: str, source: str | None = None, errors: str = "replace", env: dict | None = None):
    run = {
        "input": source,
        "encoding": "utf-8",
        "errors": errors,
        "env": env,
        "capture_output": True,
        "timeout": TIMEOUT,
    }
    return subprocess.run(["clang", "-w", *args], **run)


def broken(error: str, stderr: str) -> Failure:
    return Failure(error, "check that the header compiles on its own with clang", stderr.strip().splitlines()[-10:])


def drop_failing(
    items: list, build, where: str, first: int, orphans
) -> tuple[list, subprocess.CompletedProcess | None]:
    """Drop what does not compile until the rest does, as an error can hide those of a later stage.

    `build(items)` puts item i on line `first + i` of `where`; `orphans` blames the errors on no such line."""
    while items:
        r = build(items)
        if not r.returncode:
            return items, r
        errors = re.findall(rf"^{re.escape(where)}:(\d+):\d+: (?:fatal )?error", r.stderr, re.M)
        lines = {int(n) - first for n in errors}
        bad = [x for i, x in enumerate(items) if i in lines] or orphans(items, r)
        items = [x for x in items if x not in bad]
    return items, None


def compile_constants(header: str, cflags: list[str], names: list[str], macro: str, moved: bool = False) -> dict:
    """Compile one line per name, drop the lines that fail, and read the values of the rest."""
    head = f'#include "{header}"\n{GLOBALS}'
    epoch = "86401" if os.environ.get("SOURCE_DATE_EPOCH") == "0" else "0"
    env = {**os.environ, "SOURCE_DATE_EPOCH": epoch} if moved else None
    with tempfile.TemporaryDirectory() as tmp:
        source = pathlib.Path(tmp, "constants.c")
        # Moved, the lines are in an included file: another `__INCLUDE_LEVEL__`, `__FILE__` and `__LINE__`.
        lines_file = pathlib.Path(tmp, "elsewhere.h") if moved else source
        first_line = 9000 if moved else head.count("\n") + 1

        def build(some):
            body = "".join(f"{macro}({i}, {n})\n" for i, n in enumerate(some)) + "}\n"
            if moved:
                source.write_text(f'{head}(void)__COUNTER__;\n#include "elsewhere.h"\n', encoding="utf-8")
                lines_file.write_text("#line 9000\n" + body, encoding="utf-8")
            else:
                source.write_text(head + body, encoding="utf-8")
            return clang("-ferror-limit=0", *cflags, "-S", "-emit-llvm", "-O0", str(source), "-o", "-", env=env)

        def orphans(some, r):
            raise broken("could not evaluate constants", r.stderr.replace(tmp, "<tmp>"))

        left, r = drop_failing(names, build, str(lines_file), first_line, orphans)
        if not left:
            return {}
        return read_constants(r.stdout, left, macro)


def read_constants(ir: str, names: list[str], macro: str) -> dict:
    """{name: Constant} from the variables of `compile_constants`."""
    # An `__asm__` label of the header may take the name of a variable, and clang then renames ours to `name.1`.
    if re.search(r"^@(bindgen_constants\.\w+|_ZZ17bindgen_constantsE\w+)\.\d", ir, re.M):
        raise Failure("could not evaluate constants", "the header must not define symbols named bindgen_*", [])
    if macro == "BINDGEN_NUMBER":
        kinds = dict(re.findall(VARIABLE.format("k") + r"i32 (\d+)", ir, re.M))
        numbers = re.findall(VARIABLE.format("v") + r"i64 (-?\d+)", ir, re.M)
        found = [(i, KINDS[int(kinds[i]) - 1], int(v)) for i, v in numbers]
        return {names[int(i)]: Constant(names[int(i)], k, v if k[0] == "i" else v % 2**64) for i, k, v in found}
    out = {}
    for i, size, text in re.findall(VARIABLE.format("v") + r'\[(\d+) x i8\] (?:zeroinitializer|c"([^"]*)")', ir, re.M):
        # LLVM writes `\\` and `\xx`, and all zeros as `zeroinitializer`. The last byte is the NUL.
        text = text.replace(r"\\", r"\5C").encode()
        value = re.sub(rb"\\(..)", lambda m: bytes.fromhex(m[1].decode()), text) or bytes(int(size))
        out[names[int(i)]] = Constant(names[int(i)], "string", value[:-1])
    return out


# Why a macro is not a constant: the first test that compiles names it. Each asks C about the macro `x`.
REASONS = (
    ("type", "__builtin_types_compatible_p({x}, {x})"),
    ("function alias", "__builtin_types_compatible_p(__typeof__({x}), __typeof__(*({x})))"),
    ("wide string", '_Generic(&({x})[0], int *: 1, unsigned *: 1, unsigned short *: 1) && sizeof("" {x})'),
    ("initializer list", "sizeof((int[]) {{{x}}}) > sizeof(int)"),  # `#define OID 1, 2`
    ("pointer", "__builtin_classify_type({x}) == 5"),
    ("long double", "_Generic(({x}), long double: 1)"),
    ("unsupported number type", "_Generic(({x}) + 0, __int128: 1, unsigned __int128: 1, default: 0)"),
    (
        "unsupported number type",  # not float or double: one that is rejected is just not constant
        "_Generic(({x}), float: 0, double: 0, "
        "default: __builtin_classify_type({x}) == 8 || __builtin_classify_type({x}) == 9)",
    ),
    ("struct or union value", "__builtin_classify_type({x}) == 12 || __builtin_classify_type({x}) == 13"),
    ("void expression", "__builtin_types_compatible_p(__typeof__({x}), void)"),
    ("not a constant", "sizeof(__typeof__({x}))"),
    ("initializer list", "sizeof((int[]) {x})"),
)


def defined(header: str, cflags: list[str], names: list[str]) -> set[str]:
    """The names that are still macros after the header: `#undef` removes one."""
    tests = "".join(f"#ifdef {n}\nbindgen_defined_{n}\n#endif\n" for n in names)
    return set(re.findall(r"^bindgen_defined_(\S+)$", preprocess(f'#include "{header}"\n{tests}', cflags), re.M))


def rejection_reasons(header: str, cflags: list[str], names: list[str]) -> dict[str, str]:
    with ThreadPoolExecutor() as pool:  # all tests at once, on all names: the first of REASONS still wins
        passed = list(pool.map(lambda reason: compiling(header, cflags, names, reason[1]), REASONS))
    reasons = {}
    for (why, _), found in zip(REASONS, passed, strict=True):
        for n in found:
            reasons.setdefault(n, why)
    return {n: reasons.get(n, "not a value") for n in names}


def compiling(header: str, cflags: list[str], names: list[str], test: str) -> list[str]:
    """The names for which `_Static_assert(test)` compiles."""
    head = f'#include "{header}"\n'

    def build(some):
        source = head + "".join(f'_Static_assert({test.format(x=n)}, "");\n' for n in some)
        return clang("-ferror-limit=0", *cflags, "-fsyntax-only", "-x", "c", "-", source=source)

    # An error that no line explains leaves nothing to tell them apart.
    return drop_failing(names, build, "<stdin>", head.count("\n") + 1, lambda some, _: some)[0]


def fill(size: int, kind: str, k: int) -> int:
    """A value that uses every byte and the sign bit, so a narrower type or a wrong sign cannot match."""
    v = int.from_bytes(bytes([0x81, *range(2, size), 0]), "big") + k if size > 1 else 0x80 + k % 127
    return v - (1 << 8 * size) if kind in SIGNED else v


def patterns(k: int, width: int, signed: bool, bits: int) -> tuple:
    """Values of the k-th bit-field, one per round, so that no two bit-fields or parts of one can trade places."""
    ones, top = (1 << width) - 1, 1 << (width - 1)
    raw = [ones * (k >> r & 1) for r in range(bits)]
    raw += [ones ^ v for v in raw] + [1, top, fill(8, "u64", k % 256) & ones]
    return tuple(v - (1 << width) if signed and v & top else v for v in raw)


def case_count(structs, t) -> int:
    """How many values it takes to set every member of every union in a type."""
    if isinstance(t, Array):
        return case_count(structs, t.element)
    if isinstance(t, Record):
        s = structs[t.name]
        counts = [case_count(structs, x) for _, x in s.fields]
        return sum(counts) if s.union else max(counts)
    return 1


def reads(structs, t) -> int:
    """How many values a type holds, as `leaves` counts them when it checks all of a short array."""
    if isinstance(t, Array):
        return min(t.count, 8) * reads(structs, t.element)
    if isinstance(t, Record):
        s = structs[t.name]
        return len(s.members) + sum(reads(structs, x) for _, x in s.fields)
    return 1


def cases(structs, struct):
    """(path, C path, type, value) of each checked member, per case: a union has one member in each.

    A path holds field names, array indexes and accessors; behind an accessor, an integer has one value per round."""
    return [leaves(structs, struct, case) for case in range(case_count(structs, Record(struct.name)))]


def leaves(structs, struct, case: int):
    out, k = [], 0
    # Blood cannot compile a test with some 32,000 reads, which short arrays inside others soon make.
    short = 8 if reads(structs, Record(struct.name)) <= 4096 else 3

    def walk(path, c_path, t, n, width=0):
        nonlocal k
        if isinstance(t, Array):
            # All of a short array or of bools, as Blood traps on one that is not 0 or 1; else the ends and the middle.
            whole = t.count <= short or holds(structs, t.element, lambda x: getattr(x, "kind", "") == "bool")
            for i in range(t.count) if whole else (0, t.count // 2, t.count - 1):
                walk([*path, i], [*c_path, i], t.element, n, width)
        elif isinstance(t, Record):
            record(path, c_path, structs[t.name], n)
        else:
            k += 1
            kind = getattr(t, "kind", "address")
            # A bool has room for one bit, so it gets the bits of k over several rounds.
            if kind in ("f32", "f64"):  # a sign and a long mantissa, both exact in the type
                value = -(k % 2000 + 5461 / 8192) if kind == "f32" else -(k + 0x5555555555 / 2**40)
            else:
                value = k if kind == "bool" else fill(t.size, kind, k)
            # A bit-field gets its values below, when the number of them is known.
            out.append(
                (path, c_path, t, (width,) if width and kind not in ("bool", "f32", "f64", "address") else value)
            )

    def record(path, c_path, s, n):
        fields = s.fields
        if s.union:
            n %= case_count(structs, Record(s.name))
            for field in s.fields:
                count = case_count(structs, field[1])
                if n < count:
                    fields = [field]
                    break
                n -= count
        for name, inner in fields:
            if not isinstance(inner, Storage):
                walk([*path, name], c_path if name in s.unnamed else [*c_path, name], inner, n)
        for m in s.members:
            walk([*path, m], [*c_path, m], m.type, n, m.width)

    record([], [], struct, case)
    fields = [i for i, (*_, value) in enumerate(out) if isinstance(value, tuple)]
    for number, i in enumerate(fields, 1):
        path, c_path, t, (width,) = out[i]
        out[i] = path, c_path, t, patterns(number, width, t.kind in SIGNED, len(fields).bit_length())
    return out


def member_of(path) -> str:
    return "".join(f"[{p}]" if isinstance(p, int) else f".{getattr(p, 'name', p)}" for p in path)


def lengths(paths: list) -> dict[str, int]:
    """{array: its length}: the leaves always hold the last element. An index past the end in C could reach padding."""
    found: dict[str, int] = {}
    for path in paths:
        for i, p in enumerate(path):
            if isinstance(p, int):
                array = member_of(path[:i])
                found[array] = max(found.get(array, 0), p + 1)
                if p:  # the elements of an array are alike
                    break
    return found


def case_name(struct, case: int) -> str:
    # No C name starts with a digit, so these cannot collide.
    return f"{case}_{struct.name}" if case else struct.name


def c_literal(v: int | float) -> str:
    if isinstance(v, float):
        return repr(v)
    return f"{v}ull" if v >= 0 else f"({v + 1}ll - 1)"


def c_value(t, value, prefix: str) -> str:
    """The expected value of a leaf, as a C expression of the round."""
    if isinstance(value, tuple):
        values = ", ".join(map(c_literal, value))
        return f"(((const unsigned long long[]){{{values}}})[{prefix}_round % {len(value)}])"
    return f"(({value} >> {prefix}_round) & 1)" if getattr(t, "kind", "") == "bool" else c_literal(value)


def makers(header: str, lib) -> str:
    """probe.c: makes each struct with a distinct value in each member, and checks one that Blood wrote."""
    structs, our = lib.structs, lib.probe  # no name of the header is `our` and `_s`, `_p`, ...
    out = [f'#include "{header}"\n{QUIET}{KEYWORDS}']
    # A macro defined after a struct may have the name of one of its members: `s.b` must stay `s.b`.
    used = {
        x for s in structs.values() for x in [*dict(s.fields), *(m.name for m in s.members), *str(s.c_name).split()]
    }
    out += [f"#undef {n}" for n in sorted(used & lib.macros)]
    for s in structs.values():
        if s.c_name is None:
            continue
        stored = has_storage(structs, Record(s.name))
        for case, checked in enumerate(cases(structs, s)):
            sets, checks, name = [], [], case_name(s, case)
            for member, count in lengths([path for _, path, *_ in checked]).items():
                size = f"sizeof {our}_s{member}"
                sets.append(
                    f'  _Static_assert({size} == {count} * {size}[0], "{s.name}{member}: the length differs from C");'
                )
            for n, (_, path, t, value) in enumerate(checked, 1):
                member, expected = member_of(path), c_value(t, value, our)
                address = getattr(t, "kind", "address") == "address"
                if any(isinstance(p, Member) for p in path):
                    # A bit-field has no __typeof__ and no address. The struct that owns it may be const,
                    # so write a copy, which `__auto_type` makes without the const.
                    first = next(i for i, p in enumerate(path) if isinstance(p, Member))
                    owner, inner = f"{our}_s" + member_of(path[:first]), member_of(path[first:])
                    cast = f"(__typeof__({our}_o{inner}))" if address else ""
                    sets.append(
                        f"  {{ __auto_type {our}_o = {owner}; {our}_o{inner} = {cast}{expected}; "
                        f"__builtin_memcpy((void *)&{owner}, &{our}_o, sizeof {our}_o); }}"
                    )
                else:
                    # memcpy, because the member may be const.
                    sets.append(
                        f"  {{ __typeof__({our}_s{member}) {our}_v = (__typeof__({our}_s{member})){expected}; "
                        f"__builtin_memcpy((void *)&{our}_s{member}, &{our}_v, sizeof {our}_v); }}"
                    )
                read = f"(unsigned long long)(*{our}_p){member}" if address else f"(*{our}_p){member}"
                kind = getattr(t, "kind", "bool")
                if kind not in ("bool", "f32", "f64") and not any(isinstance(p, Member) for p in path):
                    # The values do not show a wrong sign: the cast makes any of them fit.
                    sets.append(
                        f"  _Static_assert(((__typeof__({our}_s{member}))-1 < 1) == {int(kind in SIGNED)}, "
                        f'"{s.name}{member}: the sign differs from C");'
                    )
                checks.append(f"  if ({read} != {expected}) return {n};")
            body = f"  {s.c_name} {our}_s; __builtin_memset(&{our}_s, 0xAA, sizeof {our}_s);\n" + "\n".join(sets)
            if stored:
                out.append(
                    f"void {our}_make_{name}({s.c_name} *{our}_out, int {our}_round) {{\n{body}\n"
                    f"  __builtin_memcpy((void *){our}_out, &{our}_s, sizeof {our}_s);\n}}"
                )
                out.append(
                    f"int {our}_check_{name}(const {s.c_name} *{our}_p, int {our}_round) {{\n"
                    + "\n".join(checks)
                    + "\n  return 0;\n}"
                )
            else:
                out.append(f"{s.c_name} {our}_make_{name}(int {our}_round) {{\n{body}\n  return {our}_s;\n}}")
    return "\n".join(out) + "\n"


def compile_c(source: str, *args: str, env: dict | None = None) -> str:
    # surrogateescape: the bytes of a string in the header that is not UTF-8 go through as they are.
    r = clang("-x", "c", *args, "-", "-o", "-", source=source, errors="surrogateescape", env=env)
    if r.returncode:
        raise broken("clang could not compile the checks", r.stderr)
    return r.stdout


def preprocess(source: str, cflags: list[str], env: dict | None = None) -> str:
    return QUIET + compile_c(source, "-E", "-P", *cflags, env=env)


def declarations_ir(header: str, cflags: list[str], names: list[str], prototypes: str = "") -> str:
    """LLVM IR in which clang declares every function."""
    # A macro may have the name of the function: `#define SDL_memcpy memcpy`.
    undefine = "\n".join(f"#undef {n}" for n in names)
    table = ", ".join(f"(void *){n}" for n in names)
    source = f'#include "{header}"\n{KEYWORDS}{prototypes}{undefine}\nvoid *bindgen_table[] = {{{table}}};\n'
    return compile_c(source, "-S", "-emit-llvm", "-O0", *cflags)
