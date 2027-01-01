# blood-bindgen

[![ci](https://github.com/DiegoCraft26/blood-bindgen/actions/workflows/ci.yml/badge.svg)](https://github.com/DiegoCraft26/blood-bindgen/actions/workflows/ci.yml)
[![pypi](https://img.shields.io/pypi/v/blood-bindgen)](https://pypi.org/project/blood-bindgen/)
[![license](https://img.shields.io/github/license/DiegoCraft26/blood-bindgen)](https://github.com/DiegoCraft26/blood-bindgen/blob/main/LICENSE)

**A wrong C binding can compile in [Blood](https://github.com/anomalyco/blood), run, and give wrong numbers.**
blood-bindgen compares your bindings with the C header and shows the line that is wrong. It can also write them for you.

![Blood accepts a wrong binding and prints 1.875 instead of 3.0. blood-bindgen check finds the line. With f64 the result is right.](https://raw.githubusercontent.com/DiegoCraft26/blood-bindgen/main/docs/demo.gif)

```sh
pip install blood-bindgen
blood-bindgen check mylib.h src/                                       # check the bindings that you have
blood-bindgen generate mylib.h --name mylib --lib mylib -o mylib       # or generate them
```

It needs clang and Python 3.11 or newer, on Linux or macOS. [More about installing](#install).

## Bugs that it found

In published Blood projects, and since fixed there:

- [sherpa-onnx-blood](https://github.com/sankity/sherpa-onnx-blood/pull/1): separating audio crashed with SIGSEGV. One
  length was not passed, so C read every later argument one place off.
- [bloodengine](https://github.com/4cecoder/bloodengine/pull/2): C took the size of a buffer from a register that nobody
  had set.
- [sudu](https://github.com/Bernardxu123/sudu/pull/2): C would take the length of one buffer as the address of the next
  one, and write there.

[chdb-blood](https://github.com/thash/chdb-blood) runs `check` on its bindings to the ClickHouse engine. Do you use
blood-bindgen too? [Tell us](https://github.com/DiegoCraft26/blood-bindgen/issues) and we add you here.

## Check bindings

The header of the animation above:

```c
/* Smallest and largest value. */
typedef struct { double low, high; } range;
range stats_range(const double *values, size_t n);
```

And its bindings, with `f32` where C has `double`:

```blood
@repr(C)
struct Range { low: f32, high: f32 }

extern service Stats {
    fn range(values: [f64]) -> Range = "stats_range"
}
```

`blood-bindgen check stats.h mine.blood` prints JSON, or one line per problem with `--format text`:

```json
{
  "function": "Stats.range",
  "symbol": "stats_range",
  "file": "mine.blood",
  "line": 5,
  "differences": ["result: struct Range differs from range: size 8 align 4 in Blood, size 16 align 8 in C"]
}
```

It compares functions, structs and constants. What it cannot compare is listed as `unchecked`, never guessed.
It only reads the code: it runs nothing and does not need Blood.

### On each pull request

This GitHub Action marks what is wrong on its line:

```yaml
- uses: actions/checkout@v7
- uses: DiegoCraft26/blood-bindgen@v1.0.1
  with:
    header: native/shim.h  # or the .c or .cpp file
    bindings: src
    args: -I native
```

[All its options](https://github.com/DiegoCraft26/blood-bindgen/blob/main/docs/reference.md#in-a-pull-request), such as SARIF for code scanning, are in the reference.

## Generate bindings

`blood-bindgen generate stats.h --name stats --lib stats -o stats` writes a Blood package:

```blood
/// Smallest and largest value.
@repr(C) @derive(Copy)
pub struct range {
    pub low: f64
    pub high: f64
}

pub extern service C {
    fn stats_range(@ptr values: Option<[f64]>, n: std.ffi.CSize) -> range = "stats_range"
}
```

`blood-bindgen verify stats` then tests it against clang: C fills every struct field and Blood reads it back, and the
way each function passes its arguments is compared too.

### With a real library

Install the development package of the library too (here `libzstd-dev`):

```console
$ blood-bindgen generate /usr/include/zstd.h --name zstd --lib zstd -o zstd
{"ok": true, "functions": 66, "structs": 3, "opaque": 4, "constants": 74, "skipped": {"macro": 8}}

$ blood-bindgen verify zstd
{"ok": true, "structs_checked": 3, "functions_checked": 66}
```

This calls the real library:

```blood
// zstd/src/zstd_tests.blood, then run `blood test` in zstd
namespace zstd

test "compress" {
    provide { C } {
        let text: [u8] = "blood blood blood blood blood blood blood blood"
        let size = std.ffi.CSize.from_u64(text.len())
        let packed: Vec<u8> = Vec.filled(C.ZSTD_compressBound(size).to_u64(), 0u8)
        let room = std.ffi.CSize.from_u64(packed.len())
        let written = C.ZSTD_compress(mut packed, room, .Some(text), size, ZSTD_CLEVEL_DEFAULT)
        assert C.ZSTD_isError(written) == 0 && written.to_u64() < text.len()
    }
}
```

The counts depend on the version of the library. The programs in [examples](https://github.com/DiegoCraft26/blood-bindgen/tree/main/examples) do more.

## Before you choose

- It needs Linux (x86-64 or arm64) or macOS (arm64), Python 3.11 or newer, clang, and Blood 0.0.21 to 0.0.30.
  With another Blood version, `verify` still runs, and says so if it fails.
- C++, Intel Macs and Windows are not supported. Only `check` reads C++, for its `extern "C"` functions.
- The result is an ordinary Blood package. Its signatures follow C: you may need C memory, `calloc` and `std.Unsafe`.
- `verify` checks layouts and calls. It does not check who frees a pointer, or how long C keeps it.
- `generate` leaves out variadic functions without `--variadic`, `static inline` ones without `--wrap`, and more.
  `report.json` says why.

## Install

If you have Blood and clang: `pip install blood-bindgen`.

From nothing, on Ubuntu 24.04:

```sh
sudo apt-get install clang git curl python3-venv
curl -fsSLO https://raw.githubusercontent.com/anomalyco/blood/v0.0.30/tools/install/install.sh
sh install.sh --version 0.0.30
python3 -m venv ~/.venvs/blood-bindgen
~/.venvs/blood-bindgen/bin/pip install blood-bindgen
export PATH="$HOME/.venvs/blood-bindgen/bin:$HOME/.blood/bin:$PATH"
```

## Reference

[docs/reference.md](https://github.com/DiegoCraft26/blood-bindgen/blob/main/docs/reference.md) has every
[command and option](https://github.com/DiegoCraft26/blood-bindgen/blob/main/docs/reference.md#commands), how
[C types](https://github.com/DiegoCraft26/blood-bindgen/blob/main/docs/reference.md#types) and [pointers](https://github.com/DiegoCraft26/blood-bindgen/blob/main/docs/reference.md#pointers) are translated, how to
[use your own types](https://github.com/DiegoCraft26/blood-bindgen/blob/main/docs/reference.md#your-own-types), and the [limits](https://github.com/DiegoCraft26/blood-bindgen/blob/main/docs/reference.md#limits).

## For coding agents

Copy [skills/blood-bindgen](https://github.com/DiegoCraft26/blood-bindgen/blob/main/skills/blood-bindgen/SKILL.md) into the skills folder of your agent, for example
`.claude/skills/` or `.agents/skills/`, and it checks the bindings that it writes. To change blood-bindgen with an
agent, point it to [AGENTS.md](https://github.com/DiegoCraft26/blood-bindgen/blob/main/AGENTS.md).

## Tested

`verify` passes for the 18,098 functions and 1,784 structs that blood-bindgen binds in the 77 libraries of
[tests/libraries.txt](https://github.com/DiegoCraft26/blood-bindgen/blob/main/tests/libraries.txt), on Ubuntu 24.04 x86-64 with clang 18.1.3, Blood 0.0.25 and the headers of
SDL 3.2.0. The CI installs all of them but SDL3.

A library that does not work is the best bug report.
[Open an issue](https://github.com/DiegoCraft26/blood-bindgen/issues), or [add it to the tests](https://github.com/DiegoCraft26/blood-bindgen/blob/main/CONTRIBUTING.md).

Want to help? Start with a [good first issue](https://github.com/DiegoCraft26/blood-bindgen/labels/good%20first%20issue).

Thanks to those who already did: @dmulizhihui, [@FuzzyLogic112](https://github.com/FuzzyLogic112),
[@ZZ-ux16](https://github.com/ZZ-ux16), [@gravion-ux](https://github.com/gravion-ux),
[@Anshieee](https://github.com/Anshieee), [@shi1720](https://github.com/shi1720),
[@shumaimai](https://github.com/shumaimai) and [@AnkitPandit120](https://github.com/AnkitPandit120).

## License

[MIT](https://github.com/DiegoCraft26/blood-bindgen/blob/main/LICENSE)
