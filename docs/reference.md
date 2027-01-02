# Reference

Everything that the [README](../README.md) leaves out: each option, how C types become Blood types, and the limits.

## Commands

```
blood-bindgen generate HEADER --name NAME [-o DIR | --dry-run] [--lib LIB] [--allow GLOB]
                       [--exclude GLOB] [--include HEADER] [-I DIR] [-D MACRO] [--wrap]
                       [--pointer FUNCTION.PARAM] [--array FUNCTION.PARAM]
                       [--variadic FUNCTION=TYPE,...] [--pkg-config NAME] [--std STD]
blood-bindgen verify DIR [--link] [-L DIR]
blood-bindgen check HEADER BINDINGS... [--include HEADER] [-I DIR] [-D MACRO] [--struct BLOOD=C] [--only GLOB]
                    [--exclude GLOB] [--fail-on-unchecked] [--allow-unchecked GLOB] [--pkg-config NAME]
                    [--std STD] [--format json|text|markdown|sarif] [--quiet]
```

- With `--fail-on-unchecked`, `check` exits with status 1 if it cannot verify a declaration. By default it lists
  these declarations in `unchecked` and fails only for incorrect declarations or errors. Pass `--allow-unchecked GLOB`
  (repeatable) to accept known unchecked names while still failing on new unchecked entries and any `incorrect` entry.
- `--only GLOB` (repeatable) makes `check` report only declarations whose names match, and `--exclude GLOB`
  (repeatable) skips matching declarations, overriding `--only`. Filtering happens before `--allow-unchecked` and
  `--fail-on-unchecked` are evaluated, so a filtered-out incorrect declaration does not fail the check. An `--only`
  pattern that matches nothing is a usage error (exit code 2).
- `--std c23` reads the header as that standard of its language.
- `check --format text` prints one line per problem instead of JSON, and `--format markdown`, tables for a pull request.
  With `-q` / `--quiet`, both show only declarations that fail the check, and nothing if it passes.
- `check --format sarif` prints one SARIF 2.1.0 log with what fails the check, for GitHub code scanning.
- `--lib` is the linker name, as in `-lz`. Only `verify --link` checks it: it links a small C program, and says which
  functions the installed library lacks: `--exclude` leaves them out. `-L` is its folder, if the linker does not find it.
- `--pkg-config gobject-2.0` adds the `-I`, `-D` and `--lib` that `pkg-config` gives, and `verify --link` uses its `-L`.
  For a library from Homebrew, add `-I /opt/homebrew/include`, and put
  `macos: Link { ld_flags: ["-L/opt/homebrew/lib"] }` in the `ffi` of your own package.
- `generate` binds what `HEADER` itself declares. For declarations in included headers, use `--allow`: SDL2 needs
  `--allow 'SDL_*'`. It then picks everything by name, constants too: Lua needs `--allow 'lua*' --allow 'LUA*'`.
- `--variadic 'printf=str,f64'` binds a variadic function for these arguments after the fixed ones, as
  `printf_str_f64`. Repeat it for other calls. The types are `i32`, `u32`, `i64`, `u64`, `f64`, `str` and `ptr`.
- If the header needs another one before it, add `--include stdio.h`.
- Run `verify` from the same folder as `generate`.
- `--wrap` also binds `static inline` functions, functions that return a function pointer or take a pointer to one, those
  that pass a struct with bit-fields by value, and global variables. Such a struct goes behind a pointer, and a result is
  written to the last parameter: `C.make_flags(1, mut flags)`. `counter` is read with `C.counter()` and, unless it is `const`, written with `C.set_counter(x)`. An
  array gives a pointer to its first element, also if it is an array of arrays. Generate on the system that builds the package. Blood can pass a function
  pointer back to C, but cannot call it.

`DIR` gets `package.blood`, `src/bindings.blood`, `report.json` and, with `--wrap`, `native/wrappers.c`. `generate`
replaces the files that it wrote before, with your changes to them. It does not replace a package that it did not write.

Each entry in `report.json` under `skipped` gives the declaration's `file` and one-based `line` (both null when clang
has no source file). If there is a suggested `fix`, try it when generating again. For example, `--wrap` lets
`generate` bind a `static inline` function.

`generate` and `check` run nothing from the header (clang only compiles it). `verify` builds and runs the package in
`DIR` with C from the header: run it only on a header and a folder that you trust.

Commands print one JSON object on stdout (not `check --format text`), and messages for people on stderr. Errors have
`error`, `details` and `fix`. The exit code is 0 for success, 1 for wrong bindings, 2 for a bad command or header.

## What verify checks

A wrong binding often compiles, and then corrupts memory. `verify` compares the bindings with C, without the compiled
library: it fills every struct field in C and reads it back in Blood, compares how Blood and clang pass the arguments
and result of every function, and compares every constant, floats bit by bit.

## Calling C

Functions and constants keep their C names. A function-like macro is left out.

C may keep the address of a struct or a buffer, as zlib does with `z_stream`. Make those in C memory, with `calloc`,
`malloc` or `strdup`, declared in your own package and listed in its `ffi` symbols, as the
[zlib](../examples/zlib/main.blood) and [libuv](../examples/libuv/main.blood) examples do. Do not add them to the generated
`package.blood`: `verify` then fails, and the next `generate` removes them.

`.None` is NULL. To have C fill a struct, pass a variable: `let s = Option.Some(T.zero())`, then `f(mut s)`. If `f`
takes a `MutPtr<T>` that C does not keep, generate with `--array` and pass `let s = [T.zero()]`.

## Check bindings written by hand

`check` compares the `extern service` declarations and `@repr(C)` structs of any Blood files with a C header. Pass
every file that declares a type the services use, as [below](#your-own-types), or a folder with all of them.
Constants with the name of a macro or an enumerator are compared by value. `check` evaluates constant expressions
(arithmetic, comparisons, conversions such as `to_i32()`, standard-library constants, `match`/`if`/block expressions,
constant array indexing, and constant struct field access) so those values are compared too; expressions it cannot evaluate are reported in `unchecked`, never guessed. In place of
a header, `check` also takes a C, C++ (`.cpp`) or Objective-C (`.mm`) file, for the `extern "C"` functions of a shim:
pass the `-I` that its includes need. The JSON has three lists: `correct`, `incorrect` and `unchecked`, with reasons, files and lines. The exit code is
1 only if something is incorrect, unless you pass `--fail-on-unchecked`: read `unchecked` too. A correct entry says that the types agree, not who frees a
pointer or how long a buffer lives. [AGENTS.md](../AGENTS.md#details) says how `check` pairs functions and structs.

What only looks like the same declaration is `unchecked` too, with the difference in its reason: an enumerator of a
source file, if the Blood file binds no function of it and shares at most two names with it; files for two systems, as
in `linux/os.c` and `macos/os.blood`; and a function that a macro defines without parameters, as in `STUB(name)`.

For a field of a refined scalar type such as `type Percent = i32 where self <= 100`, `check` compares
the field as `i32`. It does not evaluate the condition. A field refined from a non-scalar stays `unchecked`.

For a C struct ending in a flexible array, `check` reports mismatches in the fields before the array.
If those fields agree, the struct stays `unchecked` because the Blood declaration leaves out the flexible array.

### In a pull request

In GitHub Actions, this checks the bindings on each push, and marks what is wrong on its line:

```yaml
- uses: actions/checkout@v7
- uses: DiegoCraft26/blood-bindgen@v1.0.2
  with:
    header: native/shim.h  # or the .c or .cpp file
    bindings: src
    args: -I native
    warn-on-unchecked: "true"  # optional: emit ::warning annotations
    allow-unchecked: "L.legacy_*"  # optional: space-separated globs to allow
    std: c23  # optional: language standard of the header
    struct: "'Color=enum color'"  # optional: BLOOD=C pairs, each in quotes if it has a space
    sarif: blood-bindgen.sarif  # optional: write a SARIF 2.1.0 log for code scanning
```

To upload the SARIF log to GitHub code scanning even when the check fails:

```yaml
- uses: github/codeql-action/upload-sarif@v4  # the job needs `permissions: {security-events: write}`
  if: always()
  with:
    sarif_file: blood-bindgen.sarif
```

Its outputs are `ok`, `correct`, `incorrect` and `unchecked`. It needs no Blood: only clang, which the Ubuntu and macOS
machines of GitHub have.

### With pre-commit

```yaml
- repo: https://github.com/DiegoCraft26/blood-bindgen
  rev: v1.0.2
  hooks:
    - id: blood-bindgen-check
      args: [native/shim.h, src, -I, native]
```

## Your own types

C says `void *` or `char *` where you know more. Declare the function again with your type, list its symbol in `ffi`,
and run `check`. A Blood function needs a symbol (`@c_fn`) before C can call it. If it has no `needs`, it can
`provide { sqlite.C, std.Unsafe }` itself. In a workspace, run `blood run app.main`:

```blood
// workspace.blood
Workspace { members: ["app", "sqlite"] }
// app/package.blood
Package {
    name: "app"
    entry: "app.main"
    ffi: Ffi { symbols: ["sqlite3_exec", "app_on_row"] }
    deps: [Dep { name: "sqlite", source: .Path { path: "../sqlite" }, allow_ffi: true }]
}
// app/main.blood
namespace app
@repr(C) @derive(Copy)
struct Rows { count: i32 }
extern service Sql {
    fn exec(
        db: Option<std.ffi.MutPtr<sqlite.sqlite3>>, sql: std.ffi.CStr,
        row: std.ffi.CFn<fn(mut Rows, i32, std.ffi.Ptr<std.ffi.Ptr<u8>>, std.ffi.Ptr<std.ffi.Ptr<u8>>) -> i32>,
        mut rows: Rows, error: Option<std.ffi.MutPtr<std.ffi.MutPtr<i8>>>,
    ) -> i32 = "sqlite3_exec"
    @c_symbol("app_on_row")
    fn on_row() -> std.ffi.CFn<fn(mut Rows, i32, std.ffi.Ptr<std.ffi.Ptr<u8>>, std.ffi.Ptr<std.ffi.Ptr<u8>>) -> i32>
}
@c_fn("app_on_row")
fn on_row(
    mut rows: Rows, columns: i32, values: std.ffi.Ptr<std.ffi.Ptr<u8>>, names: std.ffi.Ptr<std.ffi.Ptr<u8>>,
) -> i32 {
    rows.count += 1
    0
}
pub fn main() needs { std.sys.Stdio } fails { std.sys.IoError } {
    provide { sqlite.C, Sql } {
        let db: Option<std.ffi.MutPtr<sqlite.sqlite3>> = .None
        assert sqlite.C.sqlite3_open(.Some(c":memory:"), mut db) == sqlite.SQLITE_OK
        let rows = Rows { count: 0 }
        assert Sql.exec(db, c"select 4 union all select 5", Sql.on_row(), mut rows, .None) == sqlite.SQLITE_OK
        std.sys.Stdio.write_out("${rows.count} rows\n")?
        assert sqlite.C.sqlite3_close(db) == sqlite.SQLITE_OK
    }
}
```

```console
$ blood-bindgen check /usr/include/sqlite3.h app/main.blood sqlite/src/bindings.blood
```

## Types

| C | Blood |
|---|---|
| `int`, `unsigned char`, `double` | `i32`, `u8`, `f64` |
| `long`, `size_t` | `std.ffi.CLong`, `std.ffi.CSize` (`from_i64`, `to_u64`, ...) |
| `long`, `size_t` in a struct | `i64`, `u64` |
| Pointer in a struct | `Address` |
| `const char *` | `Option<std.ffi.CStr>`, as in `.Some(c"text")` |
| `const T *`, `const void *` | `@ptr x: Option<[T]>`, `@ptr x: Option<[u8]>` |
| `T *` to numbers | `@ptr mut x: [T]` |
| `const struct S *`, `struct S *`, `struct S` | `x: Option<S>`, `mut x: Option<S>`, `move x: S` |
| Output `T **` | `mut x: Option<std.ffi.MutPtr<T>>` |
| Function pointer | `Option<std.ffi.CFn<fn(...) -> R>>` |
| Any other pointer | `Option<std.ffi.MutPtr<T>>`, or `Ptr<T>` if it is `const` |

A union is a `@repr(C, union)` struct: build it with one field, as in `number { f: 1.5 }`. Blood asks for
`std.Unsafe` to read a `bool`, a struct or a union out of it.

## Pointers

C does not say what a pointer means, so `generate` guesses. A pointer that C may keep stays C's, `Ptr<T>` or
`MutPtr<T>`. The rest is lent to C for the call, as a slice or a struct.
The rules are in [AGENTS.md](../AGENTS.md#details).

If a guess is wrong, `--pointer FUNCTION.PARAM` passes C's pointer and `--array FUNCTION.PARAM` lends a slice (not of
pointers). Both take globs, can be repeated, are repeated by `verify`, and fail if they match nothing. `--pointer` wins:

```console
$ blood-bindgen generate /usr/include/zlib.h --name zlib --lib z -o zlib \
    --pointer 'compress*.source' --array 'crc32.buf'
```

## Limits

- Some headers do not show what C does: `LZ4_loadDict` and `ZSTD_CCtx_refPrefix` keep the buffer for a later call,
  `png_read_image` takes many rows through a `T **`, and `strcpy` returns a pointer into your buffer. Use `--pointer`.
- Blood frees a buffer or a string after its last use. If C keeps its address, as `sqlite3_bind_text` with
  `SQLITE_STATIC` does, use C memory or `defer` a use of it.
- A slice that C writes cannot be NULL, and C does not know its length: pass at least what the function writes. A C
  array type, such as `uuid_t`, is a slice too, and its length is not checked.
- `inline` functions that are not `static`, packed unions and bit-fields directly in a union are left out. A struct or
  union that cannot be translated still works behind a pointer.
- Plain `char` is `u8` on Linux arm64 and `i8` elsewhere, and `uint64_t` is `CULong` on Linux and `u64` on macOS, as in
  C. Generate the bindings again on each platform.
- [AGENTS.md](../AGENTS.md#details) covers bit-fields, packed structs and addresses kept in structs.
