"""Which tests does the changed code reach? pytest-testmon knows it from data of a run of every test.

    uv run --extra map --extra ddl python tests/reached.py record     every test, and the data of the commit that is here
    uv run --extra map --extra ddl python tests/reached.py pick --since COMMIT --out FILE     what CI hands to its parts

The data lies in the folder of git that every worktree shares (`reached/`), and in CI in a cache that only a push to a
release branch writes. It is never committed. The choice only adds to the one by names in `tests/ready_for_pr.py`:
data that is missing, unfit or unreadable is said, and then the choice by names stands alone.
"""
from __future__ import annotations

import argparse
import importlib.metadata
import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))

import verify  # noqa: E402

DATA, ABOUT = "testmondata", "about.json"
BEHIND = 100  # commits between the data and the base; older data still chooses soundly, but far too much
MANY = 150  # picked tests of one file; their names would not fit on a command line of Windows
PICKS = dict[str, set[str]]  # test file -> the names of its tests that are reached; none named means the whole file


def _git(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_") or name.startswith("GIT_CONFIG_")}
    return subprocess.run(["git", *args], cwd=root, env=env, capture_output=True, encoding="utf-8", errors="replace")


def folder(root: Path) -> Path:
    said = _git(root, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(said.stdout.strip()) / "reached" if said.returncode == 0 else root / ".git" / "reached"


def _environment(data_file: Path, given: dict[str, str] | None = None) -> dict[str, str]:
    """Nothing of a run of testmon or coverage around this one reaches the run that is started here."""
    clean = {name: value for name, value in (given or os.environ).items() if not name.startswith(("TESTMON_", "COVERAGE_", "COV_", "PYTEST_", "GIT_DIR"))}
    return clean | {"TESTMON_DATAFILE": str(data_file), "PYTHONUTF8": "1", verify.RUNS: "1"}


def _pytest(code: Path, data_file: Path, env: dict[str, str], *options: str, capture: bool = True) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, "-m", "pytest", "--rootdir", ".", "-p", "no:cacheprovider", "-q", *options, "tests"]
    return subprocess.run(command, cwd=code, env=env, capture_output=capture, encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)


def _about(root: Path, commit: str) -> dict[str, str]:
    """What has to be the same for data to serve another commit."""
    return {"python": "{}.{}".format(*sys.version_info[:2]), "testmon": importlib.metadata.version("pytest-testmon"),
            "packages": " ".join(_git(root, "rev-parse", "--verify", f"{commit}:{name}").stdout.strip()
                                 for name in ("uv.lock", "tests/reached-requirements.txt"))}


def _unfit(root: Path, data: Path, base: str) -> str:
    """Why the data does not serve this base; nothing when it does."""
    if not (data / DATA).is_file() or not (data / ABOUT).is_file():
        return f"no stored data in {data}"
    if importlib.util.find_spec("testmon") is None or importlib.util.find_spec("pytest") is None:
        return "pytest-testmon is not installed; add --with-requirements tests/reached-requirements.txt after uv run"
    try:
        about = json.loads((data / ABOUT).read_text(encoding="utf-8"))
        with closing(sqlite3.connect(f"{(data / DATA).resolve().as_uri()}?mode=ro", uri=True)) as base_of_data:
            if not base_of_data.execute("SELECT count(*) FROM test").fetchone()[0]:
                return "the stored data holds no test"
        commit = str(about["commit"])
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as why:
        return f"the stored data cannot be read: {why}"
    if _git(root, "merge-base", "--is-ancestor", commit, base).returncode:
        return f"the commit of the stored data, {commit[:9]}, is not in the history of the base"
    behind = int(_git(root, "rev-list", "--count", f"{commit}..{base}").stdout or 0)
    if behind > BEHIND:
        return f"the stored data is {behind} commits behind the base; {BEHIND} are allowed"
    wanted = _about(root, base)
    other = [name for name, value in wanted.items() if about.get(name) != value]
    return f"the stored data was made with other {', '.join(other)}" if other else ""


def named(output: str) -> PICKS:
    """The names that `pytest --collect-only -q` prints, as unittest names the same tests."""
    picks: PICKS = {}
    for line in output.splitlines():
        parts = line.split("::")
        if len(parts) > 1 and parts[0].startswith("tests/test_") and parts[0].endswith(".py"):
            file = Path(parts[0]).stem
            picks.setdefault(file, set()).add(".".join([file, *parts[1:]]))
    return picks


def whole_when_many(chosen: set[str], source: str) -> set[str]:
    """None named, which means the whole file, when most of it is picked anyway."""
    count = sum(line.lstrip().startswith(("def test_", "async def test_")) for line in source.splitlines())
    return set() if len(chosen) > MANY or 2 * len(chosen) > count else chosen


def pick(code: Path, data: Path, base: str, root: Path | None = None, env: dict[str, str] | None = None) -> tuple[PICKS | None, str]:
    """(the tests that what lies in `code` reaches, what to say about it). None: the data could not serve, and the words
    say why. `root` is where git knows the history; `code` may be a copy that holds the commit only."""
    why = _unfit(root or code, data, base)
    if why:
        return None, f"testmon was not used: {why}"
    with tempfile.TemporaryDirectory(prefix="reached-", ignore_cleanup_errors=True) as place:
        copy = Path(place) / DATA  # testmon writes into the data that it reads
        shutil.copyfile(data / DATA, copy)
        done = _pytest(code, copy, _environment(copy, env), "--testmon", "--testmon-nocollect", "--collect-only")
    if done.returncode not in (0, 5):  # 5: no test collected
        said = " | ".join((done.stdout + done.stderr).strip().splitlines()[-4:])
        return None, f"testmon was not used: pytest ended with {done.returncode}: {said[-400:]}"
    picks = named(done.stdout)
    for file, chosen in picks.items():
        source = (code / "tests" / f"{file}.py").read_text(encoding="utf-8")
        # What runs once for a whole file is recorded for its first test only.
        whole = "def setUpClass" in source or "def setUpModule" in source
        picks[file] = set() if whole else whole_when_many(chosen, source)
    commit = json.loads((data / ABOUT).read_text(encoding="utf-8"))["commit"]
    return picks, f"testmon data of {commit[:9]} names tests in {len(picks)} file(s)"


def record(code: Path, data: Path, jobs: int = 4) -> int:
    """Run every test and keep what each one ran. Data that fits is brought up to date: only what it reaches runs."""
    status = _git(code, "status", "--porcelain")
    if status.returncode or status.stdout.strip():
        print("not recorded: the data belongs to one commit, and the folder holds changes that are in none", file=sys.stderr)
        return 2
    commit = _git(code, "rev-parse", "HEAD").stdout.strip()
    old = not _unfit(code, data, commit)
    with tempfile.TemporaryDirectory(prefix="reached-", ignore_cleanup_errors=True) as place:
        made = Path(place) / DATA
        if old:
            shutil.copyfile(data / DATA, made)
        env = _environment(made) | {"PYTHONPATH": str(Path(__file__).resolve().parent)}
        done = _pytest(code, made, env, "--testmon", "-p", "reached_children", "-n", str(jobs), "--dist", "loadfile", capture=False)
        if done.returncode not in (0, 1, 5) or not made.is_file():
            print(f"not recorded: pytest ended with {done.returncode}", file=sys.stderr)
            return 2
        with closing(sqlite3.connect(made)) as base_of_data:
            base_of_data.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        data.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(made, data / DATA)
    (data / ABOUT).write_text(json.dumps(_about(code, commit) | {"commit": commit}, indent=1), encoding="utf-8")
    if done.returncode == 1:
        print("recorded, with failures under pytest: testmon chooses those tests every time")
    print(f"recorded {commit[:9]} in {data}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Which tests does the changed code reach?")
    parser.add_argument("action", choices=("record", "pick"))
    parser.add_argument("--data", type=Path, help="the folder of the data (default: reached/ in the folder of git)")
    parser.add_argument("--since", help="with pick: the base commit")
    parser.add_argument("--out", type=Path, help="with pick: the file for the picks; none is written when the data cannot serve")
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 4)
    args = parser.parse_args(argv)
    if os.environ.get(verify.RUNS):
        print("a script or test of this repository is running already and started this one", file=sys.stderr)
        return 2
    data = args.data or folder(ROOT)
    if args.action == "record":
        return record(ROOT, data, args.jobs)
    if not args.since or not args.out:
        parser.error("pick takes --since and --out")
    picks, said = pick(ROOT, data, args.since)
    print(said)
    if picks is not None:
        args.out.write_text(json.dumps({file: sorted(chosen) for file, chosen in sorted(picks.items())}), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
