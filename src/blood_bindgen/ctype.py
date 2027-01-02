"""Facts about C types that the reader, its pointer rules and `check` share."""

import ctypes
import functools
import re

from clang import cindex
from clang.cindex import CursorKind as K
from clang.cindex import TypeKind as T

from . import target
from .comments import kind
from .model import FIXED, Array, Scalar

INTS = {
    T.SCHAR: "i8",
    T.CHAR_S: "i8",
    T.UCHAR: "u8",
    T.CHAR_U: "u8",
    T.SHORT: "i16",
    T.USHORT: "u16",
    T.INT: "i32",
    T.UINT: "u32",
    T.LONGLONG: "i64",
    T.ULONGLONG: "u64",
    T.LONG: "long",
    T.ULONG: "ulong",
    T.BOOL: "bool",
    T.FLOAT: "f32",
    T.DOUBLE: "f64",
}
NAMED = {t: t for t in ("size_t", "ssize_t", "off_t")} | {t: "off_t" for t in ("__off_t", "__off64_t", "off64_t")}
CHARS = (T.CHAR_S, T.CHAR_U)  # plain `char`: signed, or unsigned as on arm64 Linux
FUNCTION_TYPES = (T.FUNCTIONPROTO, T.FUNCTIONNOPROTO)
ARRAY_TYPES = (T.CONSTANTARRAY, T.INCOMPLETEARRAY, T.VARIABLEARRAY)
VA_LIST = re.compile(r"\b(__builtin_|__gnuc_)?va_list\b|\b__va_list_tag\b")
VA_LIST_STRUCTS = ("__va_list_tag", "__va_list")  # x86-64, arm64 Linux. On macOS it is a `char *`.


class Skip(Exception):
    pass


def settle():
    """Blood has no `long` in a C struct on Windows, where it is another 32-bit integer, as is `off_t`."""
    if target.windows():
        INTS.update({T.LONG: "i32", T.ULONG: "u32"})
        for name in [name for name, to in NAMED.items() if to == "off_t"]:
            del NAMED[name]


def const_target(p) -> bool:
    """Whether what a pointer points to is const. Of an array, `const` is on the elements."""
    return p.is_const_qualified() or innermost(p)[0].is_const_qualified()


def read_only(t) -> bool:
    """Whether a pointer or array parameter is const. The canonical type of `const S items[]` loses it."""
    c = t.get_canonical()
    if c.kind not in ARRAY_TYPES:
        return const_target(c.get_pointee())
    while t.kind in (T.ELABORATED, T.TYPEDEF) and not t.is_const_qualified():
        t = t.get_declaration().underlying_typedef_type
    if t.is_const_qualified() or t.kind not in ARRAY_TYPES:
        return t.is_const_qualified()
    element = t.element_type
    if element.get_canonical().kind in ARRAY_TYPES:
        return read_only(element)
    return element.get_canonical().is_const_qualified()


def innermost(t) -> tuple:
    """What an array holds in the end, and its sizes: `int` and `[2][3]` for `int x[2][3]`."""
    t, sizes = t.get_canonical(), ""
    while t.kind in ARRAY_TYPES:
        sizes += f"[{t.element_count if t.kind == T.CONSTANTARRAY else ''}]"
        t = t.element_type.get_canonical()
    return t, sizes


def contains(t, wanted) -> bool:
    """Whether `wanted` is true of a type that is stored in `t`, at any depth."""
    t = innermost(t)[0]
    return wanted(t) or any(contains(f.type, wanted) for f in t.get_fields())


def c_convention(t) -> bool:
    """Whether a function type is called as C calls by default, the only way Blood knows: not `ms_abi` and the like."""
    convention = cindex.conf.lib.clang_getFunctionTypeCallingConv
    convention.argtypes, convention.restype = [cindex.Type], ctypes.c_int
    return convention(t) == 1  # CXCallingConv_C


def is_va_list(t) -> bool:
    """Also behind typedefs, pointers and arrays: on macOS only the spelling tells."""
    while not VA_LIST.search(t.spelling):
        d = t.get_declaration()
        if d.kind == K.TYPEDEF_DECL:
            t = d.underlying_typedef_type
        elif t.kind == T.POINTER:
            t = t.get_pointee()
        elif t.kind in ARRAY_TYPES:
            t = t.element_type
        elif t.kind == T.FUNCTIONPROTO:  # a callback that gets one
            return any(map(is_va_list, t.argument_types()))
        else:
            return False
    return True


def empty_array(t) -> bool:
    c = t.get_canonical()
    return c.kind == T.CONSTANTARRAY and not c.element_count


def open_ended(t) -> bool:
    """Whether it ends, at any depth, in an empty array, after which C puts more data."""
    c = innermost(t)[0]
    fields = [f.type for f in c.get_fields()]
    last = fields if c.get_declaration().kind == K.UNION_DECL else fields[-1:]
    return empty_array(t) or any(map(open_ended, last))


def fixed(t):
    """Blood refuses a typed pointer to CLong, CSize or COff, or to a struct that has one."""
    if isinstance(t, Array):
        return Array(fixed(t.element), t.count)
    return Scalar(FIXED[t.kind], t.size) if isinstance(t, Scalar) and t.kind in FIXED else t


def anonymous(t) -> bool:
    """A member of this type has no name in C."""
    c = t.get_canonical()
    return c.kind == T.RECORD and bool(cindex.conf.lib.clang_Cursor_isAnonymousRecordDecl(c.get_declaration()))


@functools.lru_cache(maxsize=1)
def typedef_alignments(unit) -> dict[str, int]:
    """{USR of a record: the most that a typedef aligns it to}"""
    found: dict[str, int] = {}
    for c in unit.cursor.get_children():
        if kind(c) == K.TYPEDEF_DECL and (record := c.underlying_typedef_type.get_canonical()).kind == T.RECORD:
            usr = record.get_declaration().get_usr()
            found[usr] = max(found.get(usr, 0), c.type.get_align())
    return found


def typedef_aligned(t) -> bool:
    """Whether a typedef asks more alignment of a record than Blood, which sees only the record, would give it."""
    d = t.get_declaration()
    return typedef_alignments(d.translation_unit).get(d.get_usr(), 0) > t.get_align()


def transparent(t) -> bool:
    """Whether a union is `transparent_union`: C passes it as an argument the way it passes its first member."""
    printed = cindex.conf.lib.clang_getCursorPrettyPrinted
    printed.argtypes, printed.restype = [cindex.Cursor, ctypes.c_void_p], cindex._CXString
    printed.errcheck = cindex._CXString.from_result
    return "transparent_union" in printed(t.get_declaration(), None).split("{")[0]
