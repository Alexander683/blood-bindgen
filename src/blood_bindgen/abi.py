"""Compare how Blood and clang pass every argument and result, as spelled in their LLVM IR."""

import re

ATTRIBUTES = re.compile(
    r"\b(noundef|nonnull|noalias|nocapture|readonly|writeonly|writable|dead_on_unwind|dso_local|"
    r"captures\([^)]*\)|dereferenceable\(\d+\)|extern_weak|hidden|protected|alignstack\(8\))\s*"
)
INTEGER_REGISTERS = 6  # x86-64 System V, the only ABI here with byval


def split(text: str) -> list[str]:
    """Split at top-level commas."""
    parts, depth, current = [], 0, ""
    for c in text:
        depth += (c in "<([{") - (c in ">)]}")
        if c == "," and depth == 0:
            parts.append(current.strip())
            current = ""
        else:
            current += c
    return parts + ([current.strip()] if current.strip() else [])


def normal(text: str, windows: bool = False) -> str:
    text = ATTRIBUTES.sub("", text)
    text = re.sub(r"\b(byval|sret)\((?:[^()]|\([^()]*\))*\)", r"\1", text)
    text = re.sub(r"%[\w.]+", "", text)
    if windows:
        text = re.sub(r"\bi1 zeroext\b|\bzeroext i1\b", "i8", text)  # Win64 ABI passes bool as an 8-bit integer
    text = re.sub(r"\bi1 zeroext\b|\bzeroext i1\b|\bzeroext i8\b", "i8 zeroext", text)  # bool
    text = re.sub(r"\bi1\b", "i8", text)  # bool on arm64 Linux, which does not extend it
    text = re.sub(r"\bptr align \d+", "ptr", text)  # arm64: a large struct is a plain pointer to a copy
    text = re.sub(r"\bptr\b(?! (?:byval|sret))", "i64", text)  # pointers travel as integers
    return " ".join(text.split())


def leaves(types: dict[str, str], t: str) -> list[str]:
    """The scalars of an LLVM type."""
    if t.startswith("%"):
        return [x for field in split(types[t]) for x in leaves(types, field)]
    if m := re.fullmatch(r"\[(\d+) x (.+)\]", t):
        return leaves(types, m[2]) * int(m[1])
    return [t]


def floats(types: dict[str, str], result: str) -> str:
    """arm64 clang returns a struct of equal floats by name, and Blood as an array."""
    if m := re.search(r"%[\w.]+$", result.strip()):
        found = leaves(types, m[0])
        if len(set(found)) == 1 and found[0] in ("float", "double"):
            return f"[{len(found)} x {found[0]}]"
    return result


def declarations(ir: str) -> dict[str, tuple[str, list[str]]]:
    """{function: (result, arguments)}"""
    found = {}
    triple = re.search(r'^target triple = "(.*)"', ir, re.M)
    arm = bool(triple) and triple[1].startswith(("aarch64", "arm64"))
    apple = bool(triple) and "-apple-" in triple[1]
    windows = bool(triple) and "-windows-" in triple[1]
    types = dict(re.findall(r"^(%[\w.]+) = type \{ (.*) \}$", ir, re.M))
    # clang writes an __asm__ name as "\01name": the linker symbol, which on Apple has one more _ than Blood's.
    for m in re.finditer(r'^declare (.*?)@"?(\\01)?([\w.$]+)"?\((.*)\)[^()]*$', ir, re.M):
        name = m[3].removeprefix("_") if m[2] and apple else m[3]
        result = floats(types, m[1]) if arm else m[1]
        found[name] = normal(result, windows), [normal(a, windows) for a in split(m[4])]
    return found


def pieces(argument: str) -> list[str]:
    """A struct passed as {a, b} uses the same registers as the arguments a, b."""
    return split(argument[1:-1]) if argument.startswith("{") else [argument]


def register(piece: str) -> tuple[str, int] | None:
    """(register class, bytes) of a part of a struct."""
    if re.fullmatch(r"i\d+", piece):
        return "integer", int(piece[1:]) // 8
    return {"float": ("sse", 4), "double": ("sse", 8), "<2 x float>": ("sse", 8)}.get(piece)


def fits(a: str, b: str, need: int) -> bool:
    """Blood and clang may give a part of a struct different widths, if both hold its `need` bytes of data."""
    x, y = register(a), register(b)
    return a == b or bool(need and x and y and x[0] == y[0] and min(x[1], y[1]) >= need)


def same(ours, theirs, needs=((0, 0), [])) -> bool:
    """`needs`: the bytes of data in each eightbyte of a by-value struct, for the result and each argument."""
    if ours is None or theirs is None:
        return False
    result, needed = needs
    a, b = pieces(ours[0]), pieces(theirs[0])
    if len(a) != len(b) or not all(map(fits, a, b, result)):
        return False
    wanted, params = [], iter(needed)
    for argument in ours[1]:
        need = (0, 0) if argument.startswith("ptr sret") else next(params, (0, 0))
        if argument.startswith("ptr byval") and need[1]:
            need = (0, 0)  # over eight bytes: no single integer holds it
        wanted += zip(pieces(argument), need, strict=False)
    other = [p for argument in theirs[1] for p in pieces(argument)]
    if len(wanted) != len(other):
        return False
    used = 0
    for (a, need), b in zip(wanted, other, strict=True):
        # Once the registers run out, clang spells a small struct on the stack as an integer and Blood as byval.
        stacked = used >= INTEGER_REGISTERS and a.startswith("ptr byval") and re.fullmatch(r"i\d+", b)
        stacked = stacked and 0 < 8 * need <= int(b[1:])
        if not fits(a, b, need) and not stacked:
            return False
        used += bool(re.match(r"i\d+|ptr sret", b))
    return True


def differences(names: list[str], ours: str, theirs: str, needs: dict) -> list[str]:
    a, b = declarations(ours), declarations(theirs)
    return [
        f"{n}: Blood passes {a.get(n)}, C expects {b.get(n)}" for n in names if not same(a.get(n), b.get(n), needs[n])
    ]
