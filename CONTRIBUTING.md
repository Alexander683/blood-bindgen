# Contributing

The most useful contribution is a C header that blood-bindgen gets wrong.

To write code, take a [good first issue](https://github.com/DiegoCraft26/blood-bindgen/labels/good%20first%20issue) and say
there that you want it. Each one has the smallest case, what should happen and where the code is. If something is not
clear, ask there.

- **It is kept for you for 3 hours**, and for longer with a draft pull request. You can also send the pull request directly.
- **Your pull request is looked at when it arrives**, usually within the hour. If it lacks something small, it is completed
  here, with your commits, and merged. Your name goes in the [changelog](CHANGELOG.md): you do not have to edit it.
- **Several ready pull requests go in together**, in one batch. GitHub shows yours as merged, with your commits. If it
  says that yours conflicts with `main`, you can leave it: that is solved here.
- Please ask for at most **8 issues at a time**, so that there are some for others.
- You do not need Blood installed: the CI has it. Many fixes need only Python and clang.

## Before you open it

```bash
python tools/preflight.py
```

It runs what the CI runs, and also says if your test passes without your change and what a person would have to read by
hand. `--quick` runs only the tests that you changed.

To reproduce a case in one command:

```bash
python tools/probe.py const i32 "T.0.1" 2 --decl "const T: ((i32, i32), i32) = ((1i32, 2i32), 3i32);"
python tools/probe.py comment "One.<p>Two."
```

## Set up

The quickest way, also on Windows, is the dev container: open the repository in GitHub Codespaces, or in VS Code with
Docker. It has all that the tests need. The processor must be arm64, or x86-64 of 2013 or later (AVX2).

Without it, install git, clang and [Blood](README.md#install) 0.0.30. On Ubuntu 24.04,
[tests/install-libraries.sh](tests/install-libraries.sh) installs the libraries of all the tests but SDL3's. Then:

```sh
git clone https://github.com/DiegoCraft26/blood-bindgen && cd blood-bindgen
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[test]' ruff
pytest -rs -n auto
ruff check . && ruff format --check .  # the CI runs it too
```

`pytest -n auto -m "not blood"` runs most of the tests in under a minute. It needs clang, but not Blood.

Tests that need Blood or a system library are skipped if it is missing. A skipped test is not a pass: the CI fails if
it skips one that `tests/conftest.py` does not expect.

`pytest tests/test_comments.py` needs only Python. If you cannot run them all, open the
pull request anyway and say so: the CI runs them on Linux. macOS is tested once a day and before each release.

## Add a case

A case is one file in `tests/headers`. Reduce the header to the few lines that show the problem, and list what must be
left out:

```c
// skipped: p: packed or aligned struct
struct __attribute__((aligned(16))) p { char a; int b; };
int f(struct p *x);
```

`pytest tests/test_headers.py -k NAME` generates the bindings for `tests/headers/NAME.h` and verifies them against C.
A `// flags: ...` line adds options to `generate`. The TEXT of a `// has: TEXT` line must be in the bindings. A
`// skipped on x86-64:` or `// skipped on apple:` line counts only there. Fix the problem, or open the pull request with
only the failing case.

To add a library, add a line to `tests/libraries.txt` and its package to `tests/install-libraries.sh`.

## Where things are

| Module | Job |
|---|---|
| `header.py` | Walks the header with libclang and fills the model |
| `pointers.py` | The pointer rules of AGENTS.md |
| `layout.py` | Sizes, alignment, registers, unions and bit-fields |
| `ctype.py` | Questions about C types that several modules ask |
| `model.py` | What the header declares |
| `names.py` | Names everything in Blood, without collisions |
| `comments.py` | Finds the comment of each declaration |
| `doxygen.py` | Turns a comment and its Doxygen commands into Markdown |
| `wrap.py` | The C wrappers of `--wrap` |
| `blood.py` | Blood's syntax and command line |
| `verify.py` | `verify`: runs the checks of a generated package |
| `probes.py` | The C side of the checks, and how clang is run |
| `abi.py` | Compares how Blood and clang pass arguments |
| `source.py` | Reads Blood declarations |
| `consteval.py` | Evaluates Blood constant expressions, with a type for every value |
| `check.py` | Compares them with the header, for `check` and `verify` |
| `values.py` | Compares constants with the header, for `check` |
| `cli.py` | The commands and their JSON |
| `target.py` | What differs between platforms |

## Rules

- Evaluate no numeric method or `std.num` function in `check`: 1.0.0 removed them because no real binding used them.
- If a declaration cannot be translated correctly, leave it out and report why.
- Every fix has a test that fails without it.
- The same input gives the same output, byte for byte.
- One change per pull request.
- Reuse what `src/` has before you add to it. `tests/test_size.py` enforces the ceiling in `.github/size.json`, which has
  room for new features.
