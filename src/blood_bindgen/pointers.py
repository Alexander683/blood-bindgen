"""The pointer rules of docs/reference.md: what C does with an address, so how Blood may pass it."""

import fnmatch
import re

from clang.cindex import TypeKind as T

from . import names
from .ctype import ARRAY_TYPES, CHARS, FUNCTION_TYPES, INTS, Skip, contains, fixed, is_va_list, open_ended, read_only
from .model import CString, Failure, Param, Pointer, Record

# An integer with one of these names counts the pointer next to it.
COUNT = re.compile(
    r"(?i:^(n|sz|argc|nmemb|nfds|nr|rank|cap|max|nelems?)$|(count|cnt|len|length|size|capacity|bytes?|num)(_in|_out|_inout)?_*$"
    r"|(^|_)(n|nb|num)(_|$)|(^|_)avail(able)?(_|$)"
    r"|^_*n_?[a-z]+s$|^max_?[a-z]*s$)|[a-z]Num$|^_*(n|num)[A-Z]"
)
PLURAL = re.compile(r"(?i:((?<![su])s|argv|envp|strv|iov|list|array)(_in|_out|_inout|_return)?_*$)")
FREES = re.compile(r"(?i:free(?!type|ze)|(?<!f)unmap|release|realloc|dallocx)")  # it wants its own buffers back
SETS = re.compile(r"(?i:(^|_)set)|Set(?![a-z])")  # not `reset`, `offset` or `memset`
KEY = re.compile(r"(?i:(^|_)key$)")


def lend(lent: set, types, by, allowed: bool):
    for t in types:
        p = t.get_pointee()
        while p.kind == T.POINTER:  # also `const S **all(void)`, an array of C's own
            p = p.get_pointee().get_canonical()
        if t.kind == T.POINTER and p.kind == T.RECORD:
            d = p.get_declaration()
            # An unbound constructor counts if it is next to the struct, unlike `S *copy(const S *s)`.
            taken = (a.type.get_canonical().get_pointee().get_declaration() for a in by.get_arguments())
            file, full = by.location.file, d.get_definition()
            near = file and full and full.location.file and file.name == full.location.file.name
            if allowed or (near and d.get_usr() not in (x.get_usr() for x in taken)):
                lent.add(d.get_usr())


def params(reader, function) -> list[Param]:
    arguments = list(function.get_arguments())
    given = names.parameters([a.spelling for a in arguments])
    counts = [count(a) for a in arguments]
    params = []
    for i, a in enumerate(arguments):
        key = f"{function.spelling}.{given[i]}"
        t = a.type.get_canonical()
        pointer = t.kind in (T.POINTER, *ARRAY_TYPES) and t.get_pointee().kind not in FUNCTION_TYPES
        hits = [(x, how) for x, how in reader.overrides if pointer and fnmatch.fnmatchcase(key, x)]
        how, near = hits[-1][1] if hits else None, any(counts[max(i - 1, 0) : i] + counts[i + 1 : i + 2])
        passed, kind = parameter(reader, function, i, near, any(counts), how)
        lends = "slice" in passed or "bytes" in passed
        if hits and not (lends if how == "array" else passed == "nullable"):
            raise Failure("--pointer or --array cannot apply here", "fix the pattern", [key])
        reader.matched.update(x for x, _ in hits)
        params.append(Param(given[i], passed, kind))
    return params


def pointee(t):
    """What a pointer parameter, or an array one, points to."""
    c = t.get_canonical()
    if c.kind in ARRAY_TYPES:
        return c.element_type.get_canonical()
    return c.get_pointee().get_canonical() if c.kind == T.POINTER else None


def count(a) -> bool:
    """Whether the parameter may be the length of an array, passed as it is or behind a pointer."""
    t = pointee(a.type) or a.type.get_canonical()
    return INTS.get(t.kind) not in (None, "bool", "f32", "f64") and bool(not a.spelling or COUNT.search(a.spelling))


def holds_pointer(t) -> bool:
    return contains(t, lambda x: x.kind == T.POINTER)


def holds_callback(t) -> bool:
    return contains(t, lambda x: x.get_pointee().kind in FUNCTION_TYPES)


def keeps(function, i: int, element) -> bool:
    """Whether C may use the address after the call, or wants its own back, as far as the header tells."""
    arguments = list(function.get_arguments())
    others = [(pointee(a.type), read_only(a.type)) for j, a in enumerate(arguments) if j != i]
    # A stream may store it in its state: a struct that C writes and that holds pointers.
    state = any(p and p.kind == T.RECORD and not const and holds_pointer(p) for p, const in others)
    others = [p for p, _ in others if p]
    if element.kind == T.RECORD:  # see also `lendable`
        # A key is known by its address.
        stored = state and SETS.search(function.spelling)
        return bool(KEY.search(arguments[i].spelling) or FREES.search(function.spelling) or stored)
    result = function.result_type.get_canonical()
    made = result.get_pointee().kind in (T.RECORD, T.VOID) or result.kind == T.RECORD and holds_pointer(result)
    calls = any(p.kind in FUNCTION_TYPES for p in others)
    if element.kind in CHARS and read_only(arguments[i].type):  # text is copied more often than kept
        return bool(FREES.search(function.spelling)) or calls and (made or state)
    if FREES.search(function.spelling) or state or SETS.search(function.spelling):  # or a setter may store it
        return True
    if element.kind == T.POINTER:
        return False
    # Or a new object holds it, C calls back with it, or a position inside it comes out through a `T **`.
    return made or calls or any(p.get_pointee().kind in (T.RECORD, element.kind) for p in others)


def lendable(reader, p, const: bool) -> bool:
    """Whether Blood may pass the address of its own copy of this struct."""
    usr = p.get_declaration().get_usr()
    fields = [f.type.get_canonical() for f in p.get_fields()]
    # One that ends in text, like `sockaddr`, or in `T data[1]` starts a longer one.
    last = fields[-1] if fields and fields[-1].kind == T.CONSTANTARRAY else None
    longer = last and (last.element_type.kind in CHARS or last.element_count == 1)
    # C remembers a table of functions, as `sqlite3_create_module` does.
    if usr in reader.lent or longer or open_ended(p) or const and holds_callback(p):
        return False
    # C may remember a struct that it writes and that holds pointers. Its readers get the same pointer.
    return not ((not const or usr in reader.written) and holds_pointer(p))


def parameter(reader, function, i: int, near: bool, counted: bool, how: str | None) -> tuple[str, object]:
    """`near`: a count is next to it. `counted`: the function has one. `how`: what the user wants."""
    argument = list(function.get_arguments())[i]
    name, t = argument.spelling, argument.type
    c = t.get_canonical()
    if is_va_list(t):
        raise Skip("va_list")
    if c.kind in FUNCTION_TYPES:  # `int f(int g(int))` is a pointer too
        return "value", reader.callback(c)
    if c.kind in ARRAY_TYPES:
        p = c.element_type
    elif c.kind == T.POINTER:
        p = c.get_pointee()
    else:
        if reader.package and (record := reader.behind(t)):
            return "address", record
        return "move" if c.kind == T.RECORD else "value", reader.value(t)
    const = read_only(t)
    p = p.get_canonical()
    if c.kind in ARRAY_TYPES and p.kind not in (*INTS, T.ENUM, T.RECORD, T.POINTER, T.CONSTANTARRAY):
        raise Skip("array parameter")
    if p.kind in FUNCTION_TYPES:
        return "value", reader.callback(p)
    # Not the canonical pointee, which would turn size_t into unsigned long.
    element = c.element_type if c.kind in ARRAY_TYPES else t.get_pointee() if t.kind == T.POINTER else p
    raw = "nullable", Pointer(const, fixed(reader.pointee(element)))
    if how == "pointer" or p.kind == T.CONSTANTARRAY:  # C may keep it, as a plan of FFTW does
        return raw
    if p.kind == T.POINTER and p.get_pointee().kind in FUNCTION_TYPES:
        if not reader.package or const or counted or not name or c.kind in ARRAY_TYPES or PLURAL.search(name):
            raise Skip("pointer to a function pointer")
        return "out_callback", reader.callback(p.get_pointee())
    if not how and keeps(function, i, p):
        return raw
    if p.kind == T.POINTER:  # `T **` is one pointer that C writes, unless it looks like an array
        array = near and p.get_pointee().get_canonical().kind != T.RECORD or PLURAL.search(name)
        return raw if const or array or not name or c.kind in ARRAY_TYPES else ("out", reader.pointer(p))
    if p.kind == T.VOID:
        return ("bytes" if const else "mut_bytes", None) if how or near or const else raw
    if p.kind == T.RECORD:
        target = reader.pointee(element)
        defined = isinstance(target, Record) and target.name in reader.lib.structs
        if not (defined and (how or lendable(reader, p, const))):
            return raw
        if not how and holds_pointer(function.result_type):  # a result may point into the struct
            return raw
        # A slice also holds one struct, so it is the safe guess.
        if how or counted or c.kind in ARRAY_TYPES or PLURAL.search(name):
            return "slice" if const else "mut_slice", target
        return "nullable" if const else "out", target
    if const and p.kind in CHARS:  # text, or bytes: `char tag[4]`, or what the user asked for
        return ("bytes", None) if how or c.kind == T.CONSTANTARRAY else ("nullable", CString())
    return "slice" if const else "mut_slice", reader.pointee(element)
