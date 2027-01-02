"""`--fail-on-skip`, so that the CI does not pass because something that it should have is missing."""

import zlib

import pytest

# What the CI on Linux cannot run.
EXPECTED = {
    "SDL3/SDL.h is not installed",  # Ubuntu 24.04 has no package of it
    "C++ does not apply the pragma to an earlier declaration as C does",
    "uses x86 intrinsics",
    "Blood adds no flags on this processor",
}


def pytest_addoption(parser):
    parser.addoption("--fail-on-skip", action="store_true", help="fail if a test that the CI can run is skipped")
    parser.addoption("--part", metavar="I/N", help="run only one of N parts, so that several machines share the tests")


def pytest_collection_modifyitems(config, items):
    if part := config.getoption("--part"):
        i, n = map(int, part.split("/"))
        items[:] = [x for x in items if zlib.crc32(x.nodeid.encode()) % n == i - 1]


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item, call):
    report = yield
    skip = call.excinfo.value if call.excinfo else None
    if item.config.getoption("--fail-on-skip") and isinstance(skip, pytest.skip.Exception) and skip.msg not in EXPECTED:
        report.outcome, report.longrepr = "failed", f"skipped: {skip.msg}"
    return report
