"""--wrap: C functions for what Blood cannot link to; each keeps the C name and has the wrapper's symbol."""

import os
import re
from dataclasses import replace

from . import names, probes, target
from .model import CString, Failure, First, Function, Param, Pointer, Record, Struct

SOURCE = "native/wrappers.c"


def typeof(t) -> str:
    """A C type that is valid before any name, also for function and array pointers."""
    # clang spells this one where C does not take it. It changes nothing about the call.
    return f"__typeof__({t.spelling.replace(' __attribute__((noreturn))', '')})"


def parameter(t) -> str:
    """Its type. An array one is a pointer, and its `[n]` or `[static 4]` means nothing in the wrapper."""
    return f"{typeof(t.element_type)} *" if t.kind.name.endswith("ARRAY") else typeof(t)


def arguments(count: int, taken: set[str]) -> list[str]:
    """A macro of the header may be called `bindgen_0`, and a variable that a parameter must not hide."""
    return names.unique([f"bindgen_{i}" for i in range(count)], set(taken))


def symbol(package: str, name: str) -> str:
    return f"{package}_wrap_{name}"


def function(package: str, c, f: Function, taken: set[str], given_back: Struct | None = None):
    """Make `f` call the C function through a wrapper, which writes a result of type `given_back` through a pointer."""
    f.symbol = symbol(package, f.name)
    *args, out = arguments(len(f.params) + 1, taken)
    address = [p.how == "address" for p in f.params]
    declared = [
        f"{parameter(a.type)} {'*' if by else ''}{n}" for a, n, by in zip(c.get_arguments(), args, address, strict=True)
    ]
    # The parentheses skip a function-like macro of the same name.
    call = f"({f.name})({', '.join('*' + n if by else n for n, by in zip(args, address, strict=True))});"
    result = "void" if f.result is None else typeof(c.result_type)
    if given_back:
        # Not `typeof(c.result_type)`: nothing can be written to the `const struct s` that a function may return.
        declared.append(f"__typeof__({given_back.c_name}) *{out}")
        f.params.append(
            Param(names.unique(["result"], {p.name for p in f.params})[0], "result", Record(given_back.name))
        )
    f.prototype = f"{result} {f.symbol}({', '.join(declared) or 'void'})"
    f.body = f"*{out} = {call}" if given_back else call if f.result is None else f"return {call}"


def alias(package: str | None, f: Function, name: str) -> Function:
    """`f` under the name that a macro gives it. `variadic` is the C name that `verify` asks clang for."""
    if not f.body:
        return replace(f, name=name, variadic=f.name)
    own = symbol(package, name)
    return replace(
        f, name=name, variadic=f.name, symbol=own, prototype=f.prototype.replace(f" {f.symbol}(", f" {own}(", 1)
    )


def getter(package: str, c, result, sizes: str = "") -> Function:
    s = f"{package}_wrap_{c.spelling}"
    # Refer to the variable itself so anonymous types remain valid in the wrapper. C cannot return an array.
    first = f"&{c.spelling}{'[0]' * (sizes.count('[') or 1)}"
    t = first if isinstance(result, First) else c.spelling
    value = first if sizes else c.spelling
    prototype = f"__typeof__({t}) {s}(void)"
    return Function(c.spelling, s, [], result, prototype, f"return {value};", c.spelling, sizes=sizes)


def setter(package: str, c, value, taken: set[str]) -> Function:
    if isinstance(value, CString):
        # Blood frees its copy of a string after the call, and C would keep the address.
        raise ValueError("the pointer would outlive the call")
    how = "move" if isinstance(value, Record) else "nullable" if isinstance(value, Pointer) else "value"
    name = f"set_{c.spelling}"
    s = f"{package}_wrap_{name}"
    [arg] = arguments(1, taken)
    # `c.type.spelling` is not a valid C type for an anonymous enum/struct.
    prototype = f"void {s}(__typeof__({c.spelling}) {arg})"
    return Function(name, s, [Param("value", how, value)], None, prototype, f"{c.spelling} = {arg};", c.spelling)


def defined(header: str, cflags: list[str]) -> list[str]:
    """The global symbols that the header itself defines. wrappers.c, which includes it, would define them too."""
    ir = probes.compile_c(f'#include "{header}"\n', "-S", "-emit-llvm", "-O0", *cflags)
    variable = r'^@"?(?:\\01)?([\w.$]+)"? = (?:dso_local |hidden |protected |thread_local(?:\(\w+\))? |unnamed_addr )*'
    function = r'^define (?!internal|private|weak|linkonce|available_externally)[^@\n]*@"?(?:\\01)?([\w.$]+)'
    patterns = (variable + r"(?:common |global|constant|alias)", function)
    return [name for pattern in patterns for name in re.findall(pattern, ir, re.M)]


def replaced(header: str, cflags: list[str], names: list[str]) -> set[str]:
    """The names that an object-like macro turns into something else, so a wrapper would not reach them."""
    source = f'#include "{header}"\n' + "".join(f'"{n}" {n}\n' for n in names)
    try:
        lines = set(probes.preprocess(source, cflags).splitlines())
    except Failure:
        # `#pragma GCC poison` refuses a name: one by one, and `rejected` finds the wrapper that uses it.
        return set().union(*(replaced(header, cflags, [n]) for n in names)) if len(names) > 1 else set()
    return {n for n in names if f'"{n}" {n}' not in lines}


def definitions(header: str, functions: list[Function]) -> str:
    """The unpreprocessed source: the header, then one wrapper per line."""
    top = f'#include "{header}"\n{probes.QUIET}{probes.KEYWORDS}'
    # A section each: the linker then drops an unused one, with what it needs from the library. Not Mach-O syntax.
    own = "" if target.apple() else '__attribute__((section(".text.{}"))) '
    return top + "".join(f"{own.format(f.symbol)}{f.prototype} {{ {f.body} }}\n" for f in functions if f.body)


def rejected(header: str, cflags: list[str], functions: list[Function]) -> list[Function]:
    """The wrappers that C does not compile, for example an assignment to a struct with a const member."""
    # To an object, with Blood's flags: some errors only show up in code generation, and depend on the target.
    flags = ["-ferror-limit=0", *target.codegen_flags(), "-c", "-o", os.devnull, *cflags, "-x", "c", "-"]

    def build(some):
        # `blood test` compiles with -O0, which keeps dead code that -O3 drops.
        for level in ("-O0", "-O3"):
            if (r := probes.clang(level, *flags, source=definitions(header, some))).returncode:
                break
        return r

    def orphans(left, r):
        # An error inside an inline function of the header does not say which wrapper uses it.
        if not build([]).returncode and (blamed := [f for f in left if build([f]).returncode]):
            return blamed
        raise probes.broken("clang could not compile the wrappers", r.stderr)

    wrapped = [f for f in functions if f.body]
    left, _ = probes.drop_failing(wrapped, build, "<stdin>", 3 + probes.KEYWORDS.count("\n"), orphans)
    return [f for f in wrapped if f not in left]


def source(header: str, cflags: list[str], functions: list[Function]) -> str:
    """native/wrappers.c, preprocessed: Blood compiles it without -I, -D and --include."""
    # A fixed date: `__TIME__` in an inline function must not change the file from one run to the next.
    return probes.preprocess(definitions(header, functions), cflags, {**os.environ, "SOURCE_DATE_EPOCH": "0"})
