---
name: blood-bindgen
description: Check or generate the C bindings of Blood code. Use when you write or change an `extern service`, a `@repr(C)` struct or enum, or a constant that copies a C header, or when you need to call a C library from Blood.
---

# C bindings for Blood

Do not trust bindings that were written from memory: C layouts and integer widths are easy to get wrong, and Blood
compiles them anyway. Check them against the header.

Needs clang and Python 3.11 or newer, on Linux, macOS or Windows: `pip install blood-bindgen`.

## You wrote or changed bindings

```bash
blood-bindgen check /usr/include/LIB.h path/to/bindings --fail-on-unchecked
```

Run it before you say that the work is done. It prints one JSON object:

- `incorrect`: the declaration does not match C. Fix each one from its `why`, and run again.
- `unchecked`: nothing says it is right. Read it against the header yourself, and tell the user which ones remain.
- `correct`: the types agree. It does not say who frees a pointer, or how long C keeps it.

A struct is paired with the C struct of the same or a similar name: name the pair with `--struct Blood=C` if the guess
is wrong. A header that needs flags takes `-I`, `-D`, `--include` or `--pkg-config NAME`.

## You need bindings that do not exist yet

Generate them instead of writing them:

```bash
blood-bindgen generate /usr/include/LIB.h --name NAME --lib LINKNAME -o NAME
blood-bindgen verify NAME
```

Never edit the generated files: change the command and generate again. For what was left out, read `report.json`, and
[AGENTS.md](https://github.com/DiegoCraft26/blood-bindgen/blob/main/AGENTS.md) says what to do for each reason.

## Keep it checked in CI

```yaml
- uses: actions/checkout@v7
- uses: DiegoCraft26/blood-bindgen@v1.0.2
  with:
    header: /usr/include/LIB.h
    bindings: path/to/bindings
```

Add the step that installs the library of the header before it.

## The tool is wrong

A wrong verdict is a bug worth reporting: open an issue at
<https://github.com/DiegoCraft26/blood-bindgen/issues> with the smallest header and Blood code that show it. Ask the
user before you open it.
