"""All that differs between targets, by clang's: it compiles the C here and is Blood's too."""

import functools
import subprocess


def output(*command: str) -> str:
    return subprocess.run(command, capture_output=True, encoding="utf-8", check=True, timeout=600).stdout.strip()


@functools.cache
def triple() -> str:
    return output("clang", "-dumpmachine")


def apple() -> bool:
    return "-apple-" in triple()


def windows() -> bool:
    """`long` has 32 bits, and a struct of any size but 1, 2, 4 or 8 goes behind a pointer."""
    return "-windows-" in triple()


def sysv() -> bool:
    """x86-64 but on Windows: a struct of up to 16 bytes goes in registers, by what it holds."""
    return not arm() and not windows()


def arm() -> bool:
    """AArch64: other registers than x86-64, and `signext` only on Apple."""
    return triple().startswith(("aarch64", "arm64"))


def libclang_args() -> list[str]:
    """libclang has its own default target, and does not look for the macOS SDK by itself."""
    return ["-target", triple(), *(["-isysroot", output("xcrun", "--show-sdk-path")] if apple() else [])]


def codegen_flags() -> list[str]:
    """What Blood compiles C with that decides whether a file compiles at all."""
    return ["-march=x86-64-v3"] if triple().startswith("x86_64") else []


def symbol(mangled: str) -> str | None:
    """The name that Blood links, to which Apple's linker adds `_`. None if no such name exists."""
    if not apple():
        return mangled
    return mangled[1:] if mangled.startswith("_") else None
