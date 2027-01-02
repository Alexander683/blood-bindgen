"""`verify`: the generated package against what C does, and against a second reading of the header."""

import itertools
import json
import os
import pathlib
import re
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from . import abi, blood, check, layout, probes, target, wrap
from .model import Callback, Failure, Function, Library, Param, Record

REGENERATE = (
    "run generate again with the header, -I and -D that the library was built with; do not edit "
    "bindings.blood; if it persists, report a blood-bindgen bug"
)


def needs(lib: Library, f) -> tuple:
    """What `abi.same` must know about one function."""
    if not target.sysv():  # there, Blood and clang spell every struct the same
        return (0, 0), [(0, 0)] * len(f.params)
    result = layout.eightbytes(lib.structs, f.result) if isinstance(f.result, Record) else (0, 0)
    return result, [layout.eightbytes(lib.structs, p.type) if p.how == "move" else (0, 0) for p in f.params]


ABI = "bindgen_abi_"


def layers(functions: list) -> list[list]:
    """The functions in groups in which a symbol has one C name. `__asm__` can give two names one symbol, as glibc
    does for `pthread_mutexattr_getrobust_np`, and each must be compared with its own declaration."""
    names: dict[str, dict] = {}  # symbol -> {C name: its group}
    out: list[list] = []
    for f in functions:
        known = names.setdefault(f.symbol, {})
        i = known.setdefault(f.c_name, len(known))
        if i == len(out):
            out.append([])
        out[i].append(f)
    return out


def verify(folder: pathlib.Path, name: str, reader, libs: list[str], lib: Library) -> dict:
    """Check the bindings in `folder` against C. Works in a temporary folder and needs no compiled library."""
    header, cflags = reader.header, reader.cflags
    source = folder / "src/bindings.blood"
    if not source.is_file():
        raise Failure("bindings not found", "pass the folder that `generate -o` wrote", [str(source)])
    try:
        text, head = source.read_text(encoding="utf-8"), blood.heading(name, header)
    except UnicodeDecodeError as e:
        raise Failure("the package is not what generate writes", REGENERATE, [f"{source}: {e}"], code=1) from e
    doubt = blood.version_doubt()
    if doubt:
        print(f"blood-bindgen: {doubt}", file=sys.stderr)
    try:
        compare(text, head, name, header, cflags, lib)
    except Failure as e:
        if doubt:
            e.details.insert(0, f"{doubt}: the version may be the cause")
        raise
    # C cannot tell if the symbol, the mode or the name is the right one, so nothing may differ.
    if wrong := edits(folder, blood.package(name, header, cflags, libs, lib)[0]):
        raise Failure("the package is not what generate writes", REGENERATE, wrong, code=1)
    done = {"ok": True, "structs_checked": len(lib.structs), "functions_checked": len(lib.functions)}
    # Last, because it may read more types into `lib`.
    if wrong := check.contradictions(reader, lib, text):
        raise Failure("the declarations differ from the header", REGENERATE, wrong[:10], code=1)
    return done


MISSING = re.compile(
    r"(?:undefined (?:reference to|symbol:)|unresolved external symbol) [`']?([\w.$]+)"
    r'|^\s*"_([\w.$]+)", referenced from',
    re.M,
)  # GNU ld and gold, lld, Microsoft's, Apple's


def weak(program: str, flags: list[str]) -> dict[str, str]:
    """What `program` declares weak, and `__thread` if it is: the linker takes it as 0 if no library has it."""
    ir = probes.clang(*flags, "-S", "-emit-llvm", "-o", "-", "-x", "c", "-", source=program).stdout
    name = rf'@"?(?:\\01{"_" if target.apple() else ""})?([\w.$]+)'  # \01: a name from __asm__
    declared = re.compile(
        rf"^(?:declare [^\n]*\bextern_weak\b[^\n@]*{name}|{name}\S* = [^\n]*\bextern_weak\b (thread_local)?)", re.M
    )
    return {m[1] or m[2]: "__thread " if m[3] else "" for m in declared.finditer(ir)}


def link(header: str, cflags: list[str], libs: list[str], folders: list[str], lib: Library) -> int:
    """Link a program that uses the address of every function, as Blood would only do for those that are called."""
    names = list(dict.fromkeys(f.c_name for f in lib.functions))
    undefine = "".join(f"#undef {n}\n" for n in names)
    table = ", ".join(f"(void *){n}" for n in names)
    program = f"{wrap.definitions(header, lib.functions)}{undefine}void *bindgen_table[] = {{{table}}};\n"
    with tempfile.TemporaryDirectory(prefix="blood-bindgen-") as tmp:
        given = [*(f"-L{pathlib.Path(p).absolute()}" for p in folders), *(f"-l{x}" for x in libs)]
        flags = [*target.codegen_flags(), *cflags]  # Blood's, which the wrappers may need
        wanted = {n for f in lib.functions for n in (f.symbol, f.name, f.variadic, f.variable)}
        # A second file, which the header and `-include` cannot change: it has `main`, and asks strongly for every
        # symbol.
        prefix = "_" if target.apple() else ""
        weak_syms = weak(program, flags)
        direct = dict.fromkeys(f.symbol for f in lib.functions if not f.body and f.symbol != "main")
        vars_weak = [(n, thread) for n, thread in weak_syms.items() if n in wanted and n not in direct]
        found = [*((n, "") for n in direct), *vars_weak]
        strong = "".join(
            f'extern {thread}char bindgen_{i}[] __asm__("{prefix}{n}");\n' for i, (n, thread) in enumerate(found)
        )
        uses = "".join(f"to[{i}] = bindgen_{i}; " for i in range(len(found)))
        call = f"void *to[{len(found)}]; bindgen_strong(to); return !to[0];" if found else "return 0;"
        strong += f"void bindgen_strong(void **to) {{ {uses}}}\nint main(void) {{ {call} }}\n"
        pathlib.Path(tmp, "main.i").write_text("int main(void) { return 0; }\n", encoding="utf-8")
        second = ["-x", "cpp-output", f"{tmp}/main.i"]  # no -include of the user gets in
        arguments = [*flags, "-x", "c", "-", *second, "-x", "none", "-o", f"{tmp}/linked", *given]
        env = {**os.environ, "LC_ALL": "C"}
        r = probes.clang(*arguments, source=program, env=env)
        rc, stderr = r.returncode, r.stderr
        if found:
            pathlib.Path(tmp, "strong.i").write_text(strong, encoding="utf-8")
            check_strong = [*flags, "-x", "cpp-output", f"{tmp}/strong.i", "-x", "none", "-o", f"{tmp}/strong", *given]
            r2 = probes.clang(*check_strong, env=env)
            rc = rc or r2.returncode
            stderr += "\n" + r2.stderr
    if not rc:
        return len(names)
    if absent := sorted({a or b for a, b in MISSING.findall(stderr)}):
        more = [f"and {len(absent) - 20} more"] if len(absent) > 20 else []
        fix = (
            "if you do not need them, generate again with --exclude; otherwise pass the header of the installed "
            "version, or each --lib that it needs"
        )
        raise Failure("the library does not have some functions", fix, absent[:20] + more, code=1)
    fix = "install the library, pass its folder with -L, or generate again with the right --lib, as z for libz.so"
    lines = list(dict.fromkeys(filter(None, stderr.splitlines())))  # both programs may say the same
    raise Failure("the library could not be linked", fix, lines[-10:], code=1)


def callbacks(lib: Library) -> list[Function]:
    """Each type of callback as a function that Blood calls: Blood and C pass the same way in both directions."""
    found: dict[tuple, Function] = {}
    todo = [t for f in lib.functions for t in (f.result, *(p.type for p in f.params))]
    for t in todo:  # it grows: a callback may get another one
        if not isinstance(t, Callback) or (t.prototype, t) in found:
            continue
        todo += [t.result, *t.args]
        name = f"{lib.probe}_callback_{len(found)}"
        hows = ["move" if isinstance(a, Record) else "nullable" if blood.nullable(a) else "value" for a in t.args]
        params = [Param(f"a{i}", how, a) for i, (how, a) in enumerate(zip(hows, t.args, strict=True))]
        macros = sorted(lib.macros & set(re.findall(r"\w+", t.prototype)))
        prototype = "".join(f"#undef {m}\n" for m in macros) + f"{t.prototype} {name}"
        found[t.prototype, t] = Function(name, name, params, t.result, prototype)
    return [
        f for (t, _), f in found.items() if not re.search(r"\((unnamed|anonymous) ", t)
    ]  # C cannot write those types


def compare(text: str, head: str, name: str, header: str, cflags: list[str], lib: Library):
    with tempfile.TemporaryDirectory(prefix="blood-bindgen-") as tmp:
        types = {"src/bindings.blood": text.split("\npub extern service C {")[0] + "\n"}
        checks = []  # (error, arguments of `run`)

        def package(error: str, command: tuple, folder: str, files: dict, symbols: list[str], link: str = "libs: []"):
            """Write a package with the types, unless `files` has its own bindings, and the command that checks it."""
            path = pathlib.Path(tmp, folder)
            blood.write(path, {"package.blood": blood.manifest(name, symbols, link), **types, **files})
            checks.append((error, (path, *command)))

        test = ("test", "--json")
        if lib.structs:
            # Blood compiles C without our -I and -D, so it gets the preprocessed probe.
            probe = probes.preprocess(probes.makers(header, lib), cflags)
            files = {"src/layout_tests.blood": blood.layout_tests(head, lib), "native/probe.c": probe}
            symbols = [f"{lib.probe}_make_*", f"{lib.probe}_check_*"]
            package("struct layouts differ from C", test, "layouts", files, symbols, 'c_sources: ["native/probe.c"]')
        if not all(map(blood.omission, lib.constants)):
            files = {"src/constant_tests.blood": blood.constant_tests(head, lib)}
            package("constants differ from C", test, "constants", files, [])
        lib = replace(lib, functions=[*lib.functions, *(more := callbacks(lib))])
        text = text.replace("service C {\n", "\n".join(["service C {", *map(blood.declaration, more), ""]))
        # Blood declares a symbol once, so each layer gets its own names: `bindgen_abi_1_read`.
        groups, renamed = layers(lib.functions), text
        prefixes = [f"{ABI}{i}_" if i else ABI for i in range(len(groups))]
        for i, group in enumerate(groups[1:], 1):
            for f in group:
                line = blood.declaration(f)
                renamed = renamed.replace(line, line.replace(f'= "{f.symbol}"', f'= "{prefixes[i]}{f.symbol}"'))
        # Calls of one variadic function may share a name.
        symbols = list(dict.fromkeys(p + f.symbol for p, group in zip(prefixes, groups, strict=True) for f in group))
        # Under its own name, a symbol like `free` would mix with the runtime's declaration of it.
        renamed = re.sub(rf'(?m)^( *fn .*= )"(?!{ABI}\d)', rf'\1"{ABI}', renamed)
        files = {"src/bindings.blood": renamed, "src/calls.blood": blood.calls(head, lib)}
        build = ("build", f"{name}.main", "--emit", "ir", "-o", f"{tmp}/ir", "--json")
        command = build if lib.functions else ("check", "--format=json")
        package("Blood rejects the bindings", command, "signatures", files, symbols)
        with ThreadPoolExecutor() as pool:
            for (error, arguments), out in zip(checks, pool.map(lambda c: blood.run(*c[1]), checks), strict=True):
                # Without optimization clang may keep an unused `static inline` of the header, and ask for its library.
                if not out["ok"] and re.search("undefined (symbol|reference)", json.dumps(out), re.I):
                    out = blood.run(*arguments, "--release")
                if not out["ok"]:
                    ran = out.get("choices") or error[:6] != "struct"  # else no layout test did
                    raise Failure(error if ran else "Blood rejects the bindings", REGENERATE, blood.problems(out), 1)
        wrong = []
        if lib.functions:
            ir = "\n".join(p.read_text(encoding="utf-8") for p in sorted(pathlib.Path(tmp, "ir").glob("*.ll")))
            # Blood calls a wrapper, so C declares the wrapper: its types are those of the header.
            prototypes = "".join(f"{f.prototype};\n" for f in lib.functions if f.prototype)
            for prefix, group in zip(prefixes, groups, strict=True):
                # Only the declarations of the renamed symbols, with the prefix taken off again.
                found = re.findall(rf'^(declare .*@"?){prefix}(?!\d)(.*)$', ir, re.M)
                ours = "\n".join(before + after for before, after in found)
                theirs = probes.declarations_ir(header, cflags, [f.c_name for f in group], prototypes)
                symbols = list(dict.fromkeys(f.symbol for f in group))
                wrong += abi.differences(symbols, ours, theirs, {f.symbol: needs(lib, f) for f in group})
        if wrong:
            raise Failure("function signatures differ from C", REGENERATE, wrong[:10], code=1)


def edits(folder: pathlib.Path, files: dict[str, str]) -> list[str]:
    """For each file that is not what `generate` writes, the first line that differs. Comments of Blood do not count."""
    found = []
    for name, expected in files.items():
        path = folder / name
        actual = path.read_text(encoding="utf-8", errors="surrogateescape") if path.is_file() else ""
        ours, theirs = (
            [line for line in text.split("\n") if name == wrap.SOURCE or not line.lstrip().startswith("//")]
            for text in (actual, expected)
        )
        for a, b in itertools.zip_longest(ours, theirs, fillvalue="nothing"):
            if a != b:
                found.append(f"{name}: found `{a.strip()}`, generate writes `{b.strip()}`")
                break
    return found
