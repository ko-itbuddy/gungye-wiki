"""A plugin of pytest for `tests/reached.py record`: what the child processes of a test ran is added to what pytest-testmon
records for that test. Without it, whatever a test starts as a process of its own is not seen. It writes into testmon's own record, so try it again after testmon changes.

Not seen: a process that gets a clean environment, one started with `python -S`, and code of a copy of the repository in
another folder. The choice by names in `tests/ready_for_pr.py` is joined to the one by data for these.
"""
from __future__ import annotations

import glob
import os
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from coverage import CoverageData
from testmon import testmon_core

ROOT = Path.cwd()
WORK = Path(tempfile.mkdtemp(prefix="testmon-children-"))
SETTINGS = WORK / "rc"
SETTINGS.write_text(f"[run]\ndata_file = ${{TESTMON_CHILD}}\ninclude = {ROOT}/*\nomit = {ROOT}/.venv/*\nparallel = True\nsigterm = True\n", encoding="utf-8")
folders: dict[str, Path] = {}


@pytest.hookimpl(tryfirst=True, hookwrapper=True)
def pytest_runtest_protocol(item: Any) -> Iterator[None]:
    """A folder for each test. coverage starts in a child process that finds these two in its environment."""
    folder = WORK / str(len(folders))
    folder.mkdir()
    folders[item.nodeid] = folder
    os.environ["COVERAGE_PROCESS_START"] = str(SETTINGS)
    os.environ["TESTMON_CHILD"] = str(folder / "data")
    yield


def lines_of_children(test: str) -> dict[str, set[int]]:
    found: dict[str, set[int]] = {}
    folder = folders.get(test)
    for name in glob.glob(str(folder / "data*")) if folder else ():
        data = CoverageData(basename=name)
        try:
            data.read()
        except Exception as error:  # a child that was ended while it wrote
            print(f"testmon children: {test}: {error}")
            continue
        for file in data.measured_files():
            found.setdefault(os.path.relpath(file, ROOT), set()).update(data.lines(file) or ())
        data.close()
    return found


_of_the_test_itself = testmon_core.TestmonCollector.get_nodes_files_lines


def _with_children(self: Any, dont_include: Any) -> Any:
    nodes, files = _of_the_test_itself(self, dont_include)
    for test, seen in nodes.items():
        for file, lines in lines_of_children(test).items():
            seen.setdefault(file, set()).update(lines)
        if test in folders:
            shutil.rmtree(folders[test], ignore_errors=True)
    return nodes, files


testmon_core.TestmonCollector.get_nodes_files_lines = _with_children


def pytest_unconfigure() -> None:
    shutil.rmtree(WORK, ignore_errors=True)
