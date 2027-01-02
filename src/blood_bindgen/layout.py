"""Where the members of a C record are, in C and in the Blood struct that stands for it."""

from clang.cindex import CursorKind as K
from clang.cindex import TypeKind as T

from . import names, target
from .ctype import ARRAY_TYPES, Skip, anonymous, innermost, transparent, typedef_aligned
from .model import Address, Array, Member, Record, Scalar, Storage, has_storage


def round_up(n: int, to: int) -> int:
    return -(-n // to) * to


def extent(structs, t) -> tuple[int, int]:
    """(size, alignment) of a type of the model."""
    if isinstance(t, Array):
        size, align = extent(structs, t.element)
        return t.count * size, align
    if isinstance(t, Storage):
        return t.count * t.unit, t.unit
    return (structs[t.name].size, structs[t.name].align) if isinstance(t, Record) else (t.size, t.size)


def offsets(parts: list[tuple[int, int]], union: bool = False) -> tuple[list[int], int, int]:
    """(offsets, size, alignment) of members of these (size, alignment) in a repr(C) struct or union."""
    found, end, widest = [], 0, 1
    for size, align in parts:
        found.append(0 if union else round_up(end, align))
        end, widest = max(end, found[-1] + size), max(widest, align)
    return found, round_up(end, widest), widest


def scalars(structs, t, at: int = 0):
    """(start, end, is a float) of each value below byte 16, which is all that registers hold."""
    if at >= 16:
        return
    if isinstance(t, Array):
        size = extent(structs, t.element)[0]
        for i in range(min(t.count, 16)):
            yield from scalars(structs, t.element, at + i * size)
    elif isinstance(t, Record):
        s = structs[t.name]
        where = offsets([extent(structs, x) for _, x in s.fields], s.union)[0]
        for offset, (field, member) in zip(where, s.fields, strict=True):
            if not isinstance(member, Storage):
                yield from scalars(structs, member, at + offset)
                continue
            for m in s.members:  # the rest of the storage is padding
                if m.storage == field:
                    kind, count = (m.type.element, m.type.count) if isinstance(m.type, Array) else (m.type, 1)
                    first, last = at + offset + m.offset // 8, at + offset - (-(m.offset + m.width * count) // 8)
                    yield first, last, getattr(kind, "kind", "") in ("f32", "f64")
    else:
        yield at, at + t.size, getattr(t, "kind", "") in ("f32", "f64")


def eightbytes(structs, t) -> tuple[int, int]:
    """The bytes that hold data in each of the two registers of a struct."""
    found = list(scalars(structs, t))
    return tuple(max((b - i for a, b, _ in found if i <= a < i + 8), default=0) for i in (0, 8))


def members(t, union: bool, start: int = 0, end: int = 0):
    """(cursor, bit offset, stays unnamed) per member: anonymous ones join the parent only if nothing moves."""
    out = []
    for f in t.get_fields():
        if f.is_bitfield():
            if union:
                raise Skip(f"bit-field {f.spelling} in a union".replace("  ", " "))
            offset = start + f.get_field_offsetof()
            out.append((f, offset, False))
            end = -(-(offset + f.get_bitfield_width()) // 8)
            continue
        record = f.type.get_canonical()
        d, offset = record.get_declaration(), start + f.get_field_offsetof()
        unnamed = anonymous(record)
        if unnamed and d.kind == (K.UNION_DECL if union else K.STRUCT_DECL):
            inner = members(record, union, offset, end)
            if union or joins(inner, end, offset // 8 + record.get_size()):
                out += inner
                end = 0 if union else offset // 8 + record.get_size()
                continue
        out.append((f, offset, unnamed))
        end = 0 if union else offset // 8 + f.type.get_size()
    return out


def joins(members, end: int, stop: int) -> bool:
    """Whether the members would stay in place if they followed `end` directly."""
    for f, offset, _ in members:
        if f.is_bitfield():
            return False
        end = round_up(end, f.type.get_align())
        if offset != 8 * end:
            return False
        end += f.type.get_size()
    return end == stop


def drops_bytes(structs, members: list) -> bool:
    """clang passes eight bytes of floats as one `float` if the member that it goes by has padding after it."""
    used = [{i: f for a, b, f in scalars(structs, t) for i in range(a, b)} for t in members]  # byte -> float
    for start in (0, 8):
        floats = all(u.get(i, True) for u in used for i in range(start, start + 8))
        high = start + 4
        holes = any(extent(structs, t)[0] > high and high not in u for t, u in zip(members, used, strict=True))
        # clang goes by the most aligned member, which a packed one may be longer than.
        holes |= high not in used[max(range(len(members)), key=lambda i: extent(structs, members[i])[::-1])]
        if floats and holes and any(high in u for u in used):
            return True
    return False


def loses_bytes(structs, t) -> bool:
    """Whether a wrapper that passes `t` by value may lose bytes of a union in it."""
    if isinstance(t, Array):
        return loses_bytes(structs, t.element)
    if not isinstance(t, Record):
        return False
    types = [x for _, x in structs[t.name].fields]
    return structs[t.name].union and drops_bytes(structs, types) or any(loses_bytes(structs, x) for x in types)


def kinds(t, at: int = 0):
    """(first bit, end, kind) of each member at any depth: kind is "float", "other", or None if it holds no data."""
    for f in t.get_canonical().get_fields():
        c, start = f.type.get_canonical(), at + f.get_field_offsetof()
        if f.is_bitfield():
            yield start, start + f.get_bitfield_width(), "other" if f.spelling else None
            continue
        element, count = innermost(c)[0], c.get_size() // max(innermost(c)[0].get_size(), 1)
        if element.kind == T.RECORD and count:
            for i in range(min(count, 16)):
                yield from kinds(element, start + 8 * i * element.get_size())
        elif element.kind in (T.FLOAT, T.DOUBLE):
            yield start, start + 8 * c.get_size(), "float"
        else:
            yield start, start + max(8 * c.get_size(), 1), "other" if count else None


def disputed(t) -> bool:
    """Whether GCC may pass a struct of up to 16 bytes in other x86-64 registers than clang, which compiles the wrapper.

    For GCC, a nameless bit-field or an empty array is an integer. clang looks only at what holds data.
    """
    found = list(kinds(t))
    for start in range(0, 8 * t.get_size(), 64):
        here = {kind for a, b, kind in found if a < start + 64 and b > max(a, start)}
        if None in here and "other" not in here:
            return True
    return False


def union_fields(structs, t, named):
    fields = [(field, value) for _, field, _, value in named]
    if not fields:
        raise Skip("empty union")
    size, widest = max(f.type.get_size() for f, *_ in named), max(extent(structs, x)[1] for _, x in fields)
    if (t.get_size(), t.get_align()) != (round_up(size, widest), widest) or typedef_aligned(t):
        raise Skip("packed or aligned union")
    by_value = not any(has_storage(structs, x) for _, x in fields)
    if by_value and not target.arm() and t.get_size() <= 16 and drops_bytes(structs, [x for _, x in fields]):
        raise Skip("clang loses bytes of this union when it is passed by value")
    # Only an integer or pointer of its own size, and not under 4 bytes, goes as the union does.
    first = named[0][0].type.get_canonical()
    alike = first.kind not in (*ARRAY_TYPES, T.RECORD) and first.get_size() == t.get_size() >= 4
    if by_value and not alike and transparent(t):
        raise Skip("transparent union that C passes as its first member")
    return fields


def struct_fields(structs, t, named):
    size, align = t.get_size(), t.get_align()
    if typedef_aligned(t):
        raise Skip("packed or aligned struct")
    plain, others, end, widest = [], [], 0, 1  # plain and others: (offset in bytes or bits, ...)
    bitfields = packed = shifted = False
    for f, field, offset, value in named:
        # What Blood aligns to, which `aligned` on a typedef can make differ from C.
        natural = f.type.get_align() if f.is_bitfield() else extent(structs, value)[1]
        if f.is_bitfield():
            bitfields = True
            if not f.spelling:  # only padding, but on arm64 Linux its type aligns the struct
                widest = max(widest, min(natural, align))
                continue
            if not value:
                raise Skip(f"type {f.type.spelling}")
            if f.type.get_canonical().is_const_qualified():
                raise Skip(f"const bit-field {f.spelling}")
            others.append((f.spelling, value, offset, f.get_bitfield_width()))
        else:
            # clang passes a struct by value in memory if a field is off the alignment of its C type.
            aligned = offset % (8 * max(natural, f.type.get_align())) == 0
            packed |= not aligned
            shifted |= offset != 8 * round_up(end, natural)
            end = offset // 8 + f.type.get_size()
            if aligned and natural <= align:
                plain.append((offset // 8, field, value, f.type.get_size(), natural))
            else:
                others.append(unaligned(f, value, offset))
        widest = max(widest, natural)
    if not plain and not others:
        raise Skip("empty struct")
    # An aligned attribute stays out. A packed struct, or one with bit-fields, is laid out below.
    packed |= align < widest
    natural_layout = not shifted and (size, align) == (round_up(end, widest), widest)
    if align > min(widest, 8) or not (bitfields or packed or natural_layout):
        raise Skip("packed or aligned struct")
    unit = 1
    if align > max([1, *(x[4] for x in plain)]):
        # Only a bit-field asks for this alignment, so the whole struct is one array of that unit.
        whole = {x[1] for x in plain}
        others += [unaligned(f, value, offset) for f, field, offset, value in named if field in whole]
        plain, unit = [], align
    fields, members, cursor = [], [], 0
    used = {x[1] for x in plain}
    wanted = [n for n, *_ in others]
    getters = dict(zip(wanted, names.unique(wanted, {"copy", "clone"}, set(wanted)), strict=True))  # Blood's methods
    setters = dict(zip(wanted, names.unique([f"set_{n}" for n in wanted], set(getters.values())), strict=True))
    if why := names.unwritable(max(setters.values(), key=len, default="")):
        raise Skip(why)
    for offset, field, value, width, natural in [*plain, (size, None, None, 0, align)]:
        inside = [m for m in others if 8 * cursor <= m[2] < 8 * offset]
        if inside or offset != round_up(cursor, natural):
            storage = names.unique([f"bits{cursor}_"], used)[0]
            fields.append((storage, Storage((offset - cursor) // unit, unit)))
            members += [Member(n, v, storage, at - 8 * cursor, w, setters[n], getters[n]) for n, v, at, w in inside]
        if field is not None:
            fields.append((field, value))
        cursor = offset + width
    return fields, members


def unaligned(f, value, offset: int):
    """A member that gets accessors: (name, type, offset in bits, bits of one value)."""
    element = value.element if isinstance(value, Array) else value
    if not isinstance(element, (Scalar, Address)):
        raise Skip(f"unaligned member {f.spelling}")
    c = f.type.get_canonical()  # sees the const of a typedef, and of the elements of an array
    if c.is_const_qualified():
        raise Skip(f"const unaligned member {f.spelling}")
    width = c.element_type.get_size() if isinstance(value, Array) else c.get_size()
    return f.spelling, value, offset, 8 * width
