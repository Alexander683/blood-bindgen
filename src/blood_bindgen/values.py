"""Compare the constants of Blood files with the macros and enumerators of a C header."""

import collections
import math
import pathlib
import re
import struct
from dataclasses import replace

from clang import cindex
from clang.cindex import CursorKind as K
from clang.cindex import TypeKind as T

from . import comments, probes, source
from .ctype import INTS, innermost
from .header import Reader, balanced, body
from .model import Failure

SOURCES = (".c", ".cc", ".cpp", ".cxx", ".c++", ".m", ".mm")


def scoped(cursor, prefix: str = ""):
    """(qualified name, cursor) of each constant and enumerator that C++ has at namespace scope."""
    for c in cursor.get_children():
        kind = comments.kind(c)
        if kind == K.NAMESPACE:  # one without a name adds nothing to a qualified name
            named = c.spelling and not c.is_anonymous()
            yield from scoped(c, f"{prefix}::{c.spelling}" if named else prefix)
        elif kind in (K.LINKAGE_SPEC, K.UNEXPOSED_DECL):  # `extern "C"` is not a scope
            yield from scoped(c, prefix)
        elif kind == K.ENUM_DECL and not c.is_scoped_enum():
            yield from ((f"{prefix}::{e.spelling}", e) for e in c.get_children())
        elif kind == K.VAR_DECL and innermost(c.type)[0].is_const_qualified():
            if c.semantic_parent != c.lexical_parent:  # defines a member of a class or of another namespace
                continue
            yield f"{prefix}::{c.spelling}", c


def evaluate_cpp(header: str, cflags: list[str], exprs: list[str]) -> dict:
    """{expression: Constant} of those that are one number or string, in the C++ of the file."""
    try:
        values, moved = probes.evaluate(header, cflags, exprs)
    except Failure:  # an error that no expression explains: nothing can be told
        return {}
    return {x: c for x, c in values.items() if x not in moved}


def cpp_names(reader: Reader, cflags: list[str], wanted: list, macros: dict):
    """(name -> cursor, name -> expression, name -> why not compared) for the constants of a C++ file."""
    declared: dict[str, dict] = {}
    for qualified, c in scoped(reader.tu.cursor):
        system = cindex.conf.lib.clang_Location_isInSystemHeader(c.location)
        if c.spelling in wanted and not (system and qualified.count("::") > 1):  # not the insides of `std`
            declared.setdefault(c.spelling, {})[qualified] = c
    defined = probes.defined(reader.header, cflags, macros)
    brackets: dict = {}
    theirs, exprs, why = {}, {}, {}
    for name in wanted:
        macro, found = macros.get(name), declared.get(name, {})
        itself = macro and body(macro) in ([name], ["(", name, ")"])
        if macro and not itself and (name in defined or not found):  # the macro replaces the name everywhere
            theirs[name] = macro
            if balanced(name, reader.macros, brackets):
                exprs[name] = name
            else:  # it would break the lines after it
                why[name] = "not a value"
        elif len(found) > 1:
            theirs[name], why[name] = macro, f"C++ has {' and '.join(sorted(found))}"
        elif found:
            ((qualified, c),) = found.items()
            theirs[name], exprs[name] = c, qualified
    return theirs, exprs, why


def same_value(ours: source.Constant, theirs) -> bool:
    value, other = ours.value, number(theirs)
    if theirs.kind == "string":
        return (value.encode(errors="surrogatepass") if isinstance(value, str) else value) == other
    if isinstance(value, float) and isinstance(other, float):  # bit by bit: 0.1 is not 0.1f
        return struct.pack("d", value) == struct.pack("d", other)
    # `#define ALL 0xFFFFFFFF` is -1 in an i32.
    return value == other or same_bits(ours, other) and bits(ours.type) == bits(theirs.kind)


def bits(scalar: str) -> int:
    """Of an integer type of Blood or of the header. The names without a number have 64."""
    number = re.fullmatch(r"[iu](\d+)", scalar)
    return int(number[1]) if number else 64


def same_bits(ours: source.Constant, other) -> bool:
    size = bits(ours.type)
    whole = isinstance(ours.value, int) and isinstance(other, int) and -(1 << size - 1) <= other < 1 << size
    return whole and (ours.value - other) % (1 << size) == 0


def close(ours: source.Constant, theirs) -> bool:
    """A float written with fewer digits or computed with another precision, or an integer in a smaller type."""
    value, other = ours.value, number(theirs)
    near = isinstance(value, float) and not isinstance(other, bytes) and math.isclose(value, other, rel_tol=1e-6)
    return near or same_bits(ours, other)


def number(c) -> int | float | bytes:
    """The value of a C constant, which has the bits of a float."""
    if c.kind not in ("f32", "f64"):
        return c.value
    size = "f" if c.kind == "f32" else "d"
    return struct.unpack(size, c.value.to_bytes(struct.calcsize(size), "little"))[0]


def constants(reader: Reader, ours: list[source.Constant], bound: set[int]):
    """(constant, kind, more of its entry) of each that has the name of a macro or an enumerator.

    `bound`: the Blood files that bind a function of the C file."""
    wanted, theirs = dict.fromkeys(c.name for c in ours), {}  # in the order of the files, so that runs agree
    cpp = "++" in reader.language
    cflags = [*reader.cflags, *(["-x", reader.language] if reader.language != "c" else [])]
    for c in reader.top:
        macro = c.kind == K.MACRO_DEFINITION and c.spelling in wanted and c.location.file
        if macro and not cindex.conf.lib.clang_Cursor_isMacroFunctionLike(c) and len(list(c.get_tokens())) > 1:
            theirs[c.spelling] = c
    if cpp:
        theirs, exprs, rejected = cpp_names(reader, cflags, wanted, theirs)
    else:
        for e in (e for c in reader.enums() for e in c.get_children()):
            if e.spelling in wanted:
                theirs.setdefault(e.spelling, e)
        for c in reader.top:
            if (
                c.kind == K.VAR_DECL
                and c.spelling in wanted
                and c.location.file
                and c.storage_class == cindex.StorageClass.STATIC
                and c.type.is_const_qualified()
                and c.type.get_canonical().kind in (*INTS, T.ENUM)
            ):
                theirs.setdefault(c.spelling, c)
    names = [n for n in wanted if n in theirs]
    if not names:
        return
    if cpp:
        got = evaluate_cpp(reader.header, cflags, list(dict.fromkeys(exprs.values())))
        found = [replace(got[x], name=n) for n, x in exprs.items() if x in got]
        rejected |= {n: "not a number or a string that C++ can compute" for n, x in exprs.items() if x not in got}
    else:
        found, rejected = probes.evaluate_constants(reader.header, cflags, names)
    values = {c.name: c for c in found}
    header = pathlib.Path(reader.header)
    folder = header.parent.resolve()
    # A symlink to or from an include directory must not make its siblings local.
    local = header.parent.name != "include" and folder.name != "include"
    names_of = collections.Counter(c.at[0] for c in ours if c.name in theirs)
    for c in ours:
        if c.name in rejected:
            yield c, "unchecked", {"why": rejected[c.name] if cpp else f"C: {rejected[c.name]}"}
        elif c.name in values and c.value is None:
            yield c, "unchecked", {"why": "the value in Blood is not a literal of its type"}
        elif c.name in values:
            theirs_is, file = values[c.name], theirs[c.name].location.file.name
            if same_value(c, theirs_is):
                yield c, "correct", {}
                continue
            differ = f"Blood has {c.value!r}, C has {shown(theirs_is)}"
            # In a namespace of C++ it may be another constant than the one that Blood means.
            inside = cpp and exprs[c.name].count("::") > 1
            # A name such as `BUFSIZ` may come from any header that this one includes, and a macro `MAX` in a source
            # file is its own business. An enumerator of that file is not if a shim declares it for its callers: one or
            # two names that a Blood file shares with it, and no function, say nothing.
            origin = pathlib.Path(file)
            same_folder = origin.parent.resolve() == folder
            same_file = same_folder and origin.name == header.name
            near = same_file or local and same_folder
            enumerator = theirs[c.name].kind == K.ENUM_CONSTANT_DECL and same_file
            related = c.at[0] in bound or names_of[c.at[0]] > 2
            shared = enumerator and related or header.suffix.lower() not in SOURCES
            alike = isinstance(c.value, (str, bytes)) == (theirs_is.kind == "string")
            sure = near and not inside and shared and alike
            if sure and not close(c, theirs_is):
                yield c, "incorrect", {"differences": [differ]}
            else:
                where = f"{exprs[c.name][2:]} in {file}" if inside else f"in {file}"
                other = "almost the same" if close(c, theirs_is) else f"{where}: it may be another constant"
                yield c, "unchecked", {"why": f"{differ}, {other}"}


def shown(c) -> str:
    if c.kind in ("f32", "f64"):
        return repr(number(c))
    return repr(c.value.decode(errors="replace")) if c.kind == "string" else str(c.value)
