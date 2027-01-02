"""What a C header declares, independent of clang and of Blood syntax."""

from dataclasses import dataclass, field

# The types whose size C leaves open, with the one that they have on every supported platform.
FIXED = {"long": "i64", "ulong": "u64", "size_t": "u64", "ssize_t": "i64", "off_t": "i64"}


class Failure(Exception):
    """An error reported to the caller as JSON."""

    def __init__(self, error: str, fix: str, details: list[str] | None = None, code: int = 2):
        super().__init__(error)
        self.error, self.fix, self.details, self.code = error, fix, details or [], code


@dataclass(frozen=True)
class Scalar:
    kind: str  # i8..u64, f32, f64, bool, long, ulong, size_t, ssize_t, off_t
    size: int


@dataclass(frozen=True)
class Array:
    element: object
    count: int


@dataclass(frozen=True)
class Record:
    name: str


@dataclass(frozen=True)
class Storage:
    """Bytes that only accessors read, and padding."""

    count: int
    unit: int = 1


@dataclass(frozen=True)
class Member:
    """A bit-field or an unaligned member, read and written by generated functions."""

    name: str  # in C
    type: object  # a Scalar, an Address, or an Array of them
    storage: str
    offset: int  # in bits, from the start of the storage
    width: int  # bits of one value
    setter: str
    getter: str  # `name`, unless Blood reserves it


@dataclass(frozen=True)
class Void:
    """A pointee that Blood cannot describe: void, unions, functions."""


@dataclass(frozen=True)
class Pointer:
    const: bool
    target: object


@dataclass(frozen=True)
class First(Pointer):
    """The first element of a global array, so never NULL."""


@dataclass(frozen=True)
class Address:
    """A pointer stored inside a struct."""

    size: int = 8


@dataclass(frozen=True)
class Callback:
    args: tuple
    result: object | None
    prototype: str = field(default="", compare=False)  # its type in C


@dataclass(frozen=True)
class CString:
    pass


@dataclass(frozen=True)
class Param:
    name: str
    how: str  # see blood.PARAMS
    type: object = None


@dataclass
class Function:
    name: str
    symbol: str  # differs from the name if the header renames it with __asm__
    params: list[Param]
    result: object | None
    prototype: str = ""  # these three only for a C wrapper, see wrap.py
    body: str = ""
    variable: str = ""  # the global variable that a wrapper reads or writes
    variadic: str = ""  # the C name of a variadic function, of which this is one shape
    fixed: int | None = None  # then, how many parameters come before `...`
    sizes: str = ""  # `[2][3]`, if it gives the first element of an array of arrays

    @property
    def c_name(self) -> str:
        """The name under which the header, or the prototype of a wrapper, declares what it calls."""
        return self.symbol if self.body else self.variadic or self.name


@dataclass
class Struct:
    name: str
    c_name: str | None  # None for a type without a C name, which its parent's checks cover
    size: int
    align: int
    fields: list[tuple[str, object]]
    members: list[Member] = field(default_factory=list)
    union: bool = False
    unnamed: frozenset[str] = frozenset()  # fields that hold a C anonymous member, so C paths skip them
    tail: bool = False  # an empty array at its end is left out, which C may count to choose the registers


def holds(structs, t, wanted) -> bool:
    """Whether `wanted` is true of a type that is in `t`, at any depth."""
    if isinstance(t, Array):
        return holds(structs, t.element, wanted)
    if isinstance(t, Record):
        return any(holds(structs, x, wanted) for _, x in structs[t.name].fields)
    return wanted(t)


def has_storage(structs, t) -> bool:
    """Such a struct is bound behind pointers only: C may pass it in other registers than Blood."""
    return holds(structs, t, lambda x: isinstance(x, Storage)) or has_tail(structs, t)


def has_tail(structs, t) -> bool:
    if isinstance(t, Array):
        return has_tail(structs, t.element)
    s = structs[t.name] if isinstance(t, Record) else None
    return s is not None and (s.tail or any(has_tail(structs, x) for _, x in s.fields))


@dataclass
class Constant:
    name: str
    kind: str  # an integer Scalar.kind, "bool", "f32", "f64" or "string"
    value: int | bytes  # the bits of a float
    blood: str = ""  # its name in Blood, see names.py


@dataclass
class Library:
    structs: dict[str, Struct] = field(default_factory=dict)
    opaque: dict[str, bool] = field(default_factory=dict)  # a dict keeps insertion order
    functions: list[Function] = field(default_factory=list)
    constants: list[Constant] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)
    docs: dict[tuple, str] = field(default_factory=dict)  # see comments.collect
    macros: set[str] = field(default_factory=set)
    probe: str = "bindgen"  # the start of the symbols of probe.c
