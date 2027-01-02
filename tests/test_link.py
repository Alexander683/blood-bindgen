"""--pkg-config, `verify --link` and what the command line does with bad input."""

import json
import pathlib
import shlex
import subprocess
import sys

import pytest
from test_cli import cli, needs_blood, needs_pkg_config

from blood_bindgen import target

SO = "dylib" if sys.platform == "darwin" else "so"


def library(folder, source):
    folder.mkdir(exist_ok=True)
    (folder.parent / "demo.c").write_text(source)
    subprocess.run(["clang", "-shared", "-fPIC", "-o", folder / f"libdemo.{SO}", folder.parent / "demo.c"], check=True)


def pc(tmp_path, cflags, libs):
    (tmp_path / "demo.pc").write_text(f"Name: demo\nDescription: test\nVersion: 1\nCflags: {cflags}\nLibs: {libs}\n")
    return {"PKG_CONFIG_PATH": str(tmp_path)}


def options(tmp_path):
    return json.loads((tmp_path / "out/report.json").read_text())["options"]


@needs_pkg_config
def test_a_flag_and_its_value_as_two_words(tmp_path):
    (tmp_path / "inc").mkdir()
    (tmp_path / "inc/part.h").write_text("int use(char (*p)[SIZE]);\n")
    (tmp_path / "demo.h").write_text("#include <part.h>\nint f(void);\n")
    inc = tmp_path / "inc"
    env = pc(tmp_path, f"-I {inc} -D SIZE=2 -isystem{tmp_path}", "-l demo")
    code, out, _ = cli(
        "generate", "demo.h", "--name", "demo", "--pkg-config", "demo", "-o", "out", cwd=tmp_path, env=env
    )
    assert code == 0, out
    got = options(tmp_path)
    assert (got["include"], got["define"], got["lib"]) == ([str(inc), str(tmp_path)], ["SIZE=2"], ["demo"])


@needs_pkg_config
def test_pkg_config_paths_that_are_not_ascii(tmp_path):
    folder = tmp_path / "año nuevo"
    (folder / "inc").mkdir(parents=True)
    (folder / "inc/part.h").write_text("int f(void);\n")
    (tmp_path / "demo.h").write_text("#include <part.h>\nint g(void);\n")
    env = pc(tmp_path, shlex.quote(f"-I{folder}/inc"), "-ldemo")
    code, out, _ = cli(
        "generate", "demo.h", "--name", "demo", "--pkg-config", "demo", "-o", "out", cwd=tmp_path, env=env
    )
    assert code == 0, out
    assert options(tmp_path)["include"] == [f"{folder}/inc"]


@needs_pkg_config
def test_the_define_of_the_user_wins_over_pkg_config(tmp_path):
    (tmp_path / "demo.h").write_text("#define ANSWER SIZE\n")
    env = pc(tmp_path, "-DSIZE=4", "")
    args = ("generate", "demo.h", "--name", "demo", "-D", "SIZE=8", "--pkg-config", "demo", "-o", "out")
    code, out, _ = cli(*args, cwd=tmp_path, env=env)
    assert code == 0, out
    assert "ANSWER: i32 = 8" in (tmp_path / "out/src/bindings.blood").read_text()


@needs_blood
@needs_pkg_config
def test_link_looks_in_the_folders_of_pkg_config(tmp_path):
    library(tmp_path / "the lib", "int f(void) { return 0; }\n")
    (tmp_path / "demo.h").write_text("int f(void);\n")
    env = pc(tmp_path, "", shlex.quote(f"-L{tmp_path}/the lib") + " -ldemo")
    args = ("generate", "demo.h", "--name", "demo", "--pkg-config", "demo", "-o", "out")
    code, _, r = cli(*args, cwd=tmp_path, env=env)
    assert code == 0 and "LIBRARY_PATH" in r.stderr and options(tmp_path)["folders"] == [f"{tmp_path}/the lib"]
    code, out, _ = cli("verify", "out", "--link", cwd=tmp_path)
    assert (code, out.get("linked")) == (0, 1), out


@needs_blood
@pytest.mark.skipif(sys.platform == "win32", reason="ELF/Mach-O shared library and weak symbol semantics")
def test_link_does_not_trust_a_weak_declaration(tmp_path):
    asm = "_" if target.apple() else ""
    library(tmp_path / "lib", "int there(void) { return 0; }\n")
    (tmp_path / "demo.h").write_text(
        "int there(void);\n__attribute__((weak)) int attribute(void);\n"
        "int by_pragma(void);\n#pragma weak by_pragma\n"
        f'int renamed(void) __asm__("{asm}renamed_v2") __attribute__((weak));\n'
        "extern __attribute__((weak)) int variable;\n"
        "extern __thread __attribute__((weak)) int per_thread;\n"
        "struct extern_weak_s { int a; };\nstatic inline int zero(struct extern_weak_s s) { return s.a; }\n"
    )
    generate = ("generate", "demo.h", "--name", "demo", "--lib", "demo", "--wrap", "-o", "out")
    assert cli(*generate, cwd=tmp_path)[0] == 0
    code, out, _ = cli("verify", "out", "--link", "-L", "lib", cwd=tmp_path)
    gone = ["attribute", "by_pragma", "per_thread", "renamed_v2", "variable"]
    assert (code, out.get("details")) == (1, gone), (out, (tmp_path / "out/report.json").read_text())
    library(
        tmp_path / "lib",
        "int there(void) { return 0; }\nint attribute(void) { return 0; }\nint by_pragma(void) { return 0; }\n"
        f'int renamed(void) __asm__("{asm}renamed_v2");\nint renamed(void) {{ return 0; }}\nint variable;\n'
        "__thread int per_thread;\n",
    )
    code, out, _ = cli("verify", "out", "--link", "-L", "lib", cwd=tmp_path)
    assert (code, out["ok"]) == (0, True), out


@needs_blood
@pytest.mark.skipif(not target.codegen_flags(), reason="Blood adds no flags on this processor")
def test_link_compiles_wrappers_with_the_flags_of_blood(tmp_path):
    (tmp_path / "demo.h").write_text(
        "#include <immintrin.h>\nstatic inline int twice(int a) {\n"
        "    return _mm256_extract_epi32(_mm256_set1_epi32(2 * a), 0);\n}\n"
    )
    generate = ("generate", "demo.h", "--name", "demo", "--wrap", "--allow", "twice", "-o", "out")
    assert cli(*generate, cwd=tmp_path)[0] == 0
    code, out, _ = cli("verify", "out", "--link", cwd=tmp_path)
    assert (code, out.get("linked")) == (0, 1), out


@pytest.mark.parametrize("key, value", [("lib", None), ("lib", [1]), ("include", "x"), ("pointer", None), ("name", 5)])
def test_verify_with_an_option_of_the_wrong_type(key, value, tmp_path):
    (tmp_path / "demo.h").write_text("int f(void);\n")
    assert cli("generate", "demo.h", "--name", "demo", "-o", "out", cwd=tmp_path)[0] == 0
    report = json.loads((tmp_path / "out/report.json").read_text())
    report["options"][key] = value
    (tmp_path / "out/report.json").write_text(json.dumps(report))
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert (code, out["error"]) == (2, "report.json not found or invalid"), out


@needs_blood
def test_folders_without_link_are_mentioned(tmp_path):
    (tmp_path / "demo.h").write_text("int f(void);\n")
    assert cli("generate", "demo.h", "--name", "demo", "-o", "out", cwd=tmp_path)[0] == 0
    code, _, r = cli("verify", "out", "-L", "lib", cwd=tmp_path)
    assert code == 0 and "without --link" in r.stderr, r.stderr


def test_a_closed_stdout_leaves_no_traceback(tmp_path):
    command = [sys.executable, "-m", "blood_bindgen", "verify", "nowhere"]
    with subprocess.Popen(command, cwd=tmp_path, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as p:
        p.stdout.close()
        errors = p.stderr.read().decode()
    assert p.returncode == 2 and "Traceback" not in errors and "BrokenPipe" not in errors, errors


@needs_pkg_config
def test_include_of_pkg_config(tmp_path):
    (tmp_path / "wide.h").write_text("#define WIDE long\n")
    (tmp_path / "demo.h").write_text("int f(WIDE x);\n")
    (tmp_path / "demo.blood").write_text('extern service D { fn f(x: std.ffi.CLong) -> i32 = "f" }\n')
    env = pc(tmp_path, f"-include {tmp_path}/wide.h -UNOTHING", "")
    code, out, r = cli("check", "demo.h", "demo.blood", "--pkg-config", "demo", cwd=tmp_path, env=env)
    assert (code, len(out["correct"])) == (0, 1), out
    assert "ignored from pkg-config: -UNOTHING" in r.stderr, r.stderr


@needs_pkg_config
def test_a_file_from_pkg_config_is_not_a_library_name(tmp_path):
    (tmp_path / "demo.h").write_text("int f(void);\n")
    env = pc(tmp_path, "", "-l:libdemo.a -ldemo")
    code, out, r = cli(
        "generate", "demo.h", "--name", "demo", "--pkg-config", "demo", "-o", "out", cwd=tmp_path, env=env
    )
    assert code == 0 and options(tmp_path)["lib"] == ["demo"] and "-l:libdemo.a" in r.stderr, out


@needs_blood
@pytest.mark.parametrize("name", ["", "-lz", ":libz.a", "/usr/lib/libz.so", "a b"])
def test_verify_rejects_a_lib_that_blood_rejects(name, tmp_path):
    (tmp_path / "demo.h").write_text("int f(void);\n")
    assert cli("generate", "demo.h", "--name", "demo", f"--lib={name}", "-o", "out", cwd=tmp_path)[0] == 0
    code, out, _ = cli("verify", "out", cwd=tmp_path)
    assert (code, out["error"], out["details"]) == (1, "Blood rejects a --lib", [name]), out


@needs_blood
def test_link_with_a_header_that_declares_main(tmp_path):
    (tmp_path / "demo.h").write_text("int main(int argc, char **argv);\nint abs(int a);\n")
    assert cli("generate", "demo.h", "--name", "demo", "-o", "out", cwd=tmp_path)[0] == 0
    code, out, _ = cli("verify", "out", "--link", cwd=tmp_path)
    assert (code, out["ok"]) == (0, True), out


@pytest.mark.skipif(not pathlib.Path("/dev/full").exists(), reason="there is no /dev/full")
@pytest.mark.parametrize("full", ["stdout", "stderr"])
def test_a_full_disk_leaves_no_traceback(full, tmp_path):
    command = [sys.executable, "-m", "blood_bindgen", "verify", "nowhere"]
    with open("/dev/full", "w") as device:
        r = subprocess.run(command, cwd=tmp_path, **{"stdout": -1, "stderr": -1, full: device}, text=True)
    assert r.returncode == 2 and "Traceback" not in (r.stderr or ""), r.stderr
    assert full == "stdout" or json.loads(r.stdout)["ok"] is False
