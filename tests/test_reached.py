"""`tests/reached.py` names the tests that changed code reaches, from data of pytest-testmon. Each case is a small invented repository."""
from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

import reached  # noqa: E402

import tests  # noqa: E402,F401 - its settings folders are its own

PRODUCT = "def double(x):\n    return x * 2\n\n\ndef half(x):\n    return x / 2\n"
TESTS = {
    "test_double": "import unittest\nimport product\n\n\nclass T(unittest.TestCase):\n    def test_double(self):\n        self.assertTrue(product.double(2))\n\n    def test_nothing(self):\n        pass\n",
    "test_half": "import unittest\nimport product\n\n\nclass T(unittest.TestCase):\n    def test_half(self):\n        self.assertTrue(product.half(2))\n",
    "test_started": "import subprocess, sys, unittest\nfrom pathlib import Path\n\n\nclass T(unittest.TestCase):\n    def test_started(self):\n"
                    "        code = 'import child; child.run()'\n        subprocess.run([sys.executable, '-c', code], cwd=Path(__file__).parents[1], check=True)\n",
    "test_set_up": "import unittest\nimport product\n\n\nclass T(unittest.TestCase):\n    @classmethod\n    def setUpClass(cls):\n        cls.made = product.half(8)\n\n"
                   "    def test_one(self):\n        pass\n\n    def test_two(self):\n        self.assertTrue(self.made)\n",
}
READY = all(importlib.util.find_spec(name) for name in ("pytest", "testmon", "xdist"))


def git(root: Path, *args: str) -> str:
    nobody = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1", "GIT_AUTHOR_NAME": "a", "GIT_AUTHOR_EMAIL": "a@example.invalid",
              "GIT_COMMITTER_NAME": "a", "GIT_COMMITTER_EMAIL": "a@example.invalid"}
    return subprocess.run(["git", *args], cwd=root, env=os.environ | nobody, capture_output=True, encoding="utf-8", check=True).stdout


def make(root: Path) -> None:
    (root / "tests").mkdir(parents=True)
    (root / "product.py").write_text(PRODUCT, encoding="utf-8")
    (root / "child.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    (root / "uv.lock").write_text("one\n", encoding="utf-8")
    (root / ".gitignore").write_text("__pycache__/\n.testmondata*\n.coverage*\n", encoding="utf-8")
    for name, text in TESTS.items():
        (root / "tests" / f"{name}.py").write_text(text, encoding="utf-8")
    git(root, "init", "-q")
    commit(root, "one")


def commit(root: Path, message: str) -> str:
    git(root, "add", "-A")
    git(root, "commit", "-qm", message)
    return git(root, "rev-parse", "HEAD").strip()


@unittest.skipUnless(READY, "pytest-testmon is of the group dev")
class PickTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.place = Path(tempfile.mkdtemp(prefix="reached-")).resolve()
        cls.addClassCleanup(shutil.rmtree, cls.place, True)
        make(cls.place / "repo")
        cls.base = git(cls.place / "repo", "rev-parse", "HEAD").strip()
        cls.recorded = reached.record(cls.place / "repo", cls.place / "data")

    def setUp(self) -> None:
        self.root = self.place / f"copy-{self.id().rpartition('.')[2]}"
        shutil.copytree(self.place / "repo", self.root)

    def change(self, name: str, old: str, new: str) -> None:
        path = self.root / name
        path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")

    def pick(self, data: Path | None = None, base: str = "") -> tuple[dict[str, set[str]] | None, str]:
        return reached.pick(self.root, data or self.place / "data", base or self.base)

    def test_a_changed_function_names_the_tests_that_ran_it(self) -> None:
        self.assertEqual(self.recorded, 0)
        self.change("product.py", "x * 2", "x * 3")
        picks, said = self.pick()
        self.assertEqual(picks, {"test_double": {"test_double.T.test_double"}}, said)

    def test_what_a_child_process_ran_counts(self) -> None:
        self.change("child.py", "return 1", "return 2")
        picks, said = self.pick()
        self.assertEqual(picks, {"test_started": set()}, said)

    def test_a_file_with_a_set_up_for_all_of_it_is_named_whole(self) -> None:
        self.change("product.py", "x / 2", "x // 2")
        picks, said = self.pick()
        self.assertEqual(picks, {"test_half": set(), "test_set_up": set()}, said)

    def test_nothing_changed_names_nothing_and_leaves_the_data_as_it_was(self) -> None:
        before = (self.place / "data" / reached.DATA).read_bytes()
        picks, said = self.pick()
        self.assertEqual(picks, {}, said)
        self.assertEqual((self.place / "data" / reached.DATA).read_bytes(), before)

    def unfit(self, word: str, data: Path | None = None, base: str = "") -> None:
        picks, said = self.pick(data, base)
        self.assertIsNone(picks, said)
        self.assertIn(word, said)

    def spoiled(self) -> Path:
        data = self.root.with_name(self.root.name + "-data")
        shutil.copytree(self.place / "data", data)
        return data

    def test_no_data_is_said_and_not_taken_for_nothing_to_run(self) -> None:
        self.unfit("no stored data", self.place / "nowhere")

    def test_data_that_cannot_be_read_is_said(self) -> None:
        data = self.spoiled()
        (data / reached.DATA).write_bytes(b"not a database" * 100)
        self.unfit("cannot be read", data)

    def test_data_of_a_commit_that_the_base_does_not_hold_is_said(self) -> None:
        git(self.root, "checkout", "-q", "--orphan", "other")
        other = commit(self.root, "other")
        self.unfit("not in the history", base=other)

    def test_data_too_far_behind_is_said(self) -> None:
        for number in range(reached.BEHIND + 1):
            git(self.root, "commit", "-q", "--allow-empty", "-m", str(number))
        self.unfit("behind", base=git(self.root, "rev-parse", "HEAD").strip())

    def test_data_made_with_other_packages_is_said(self) -> None:
        (self.root / "uv.lock").write_text("two\n", encoding="utf-8")
        self.unfit("packages", base=commit(self.root, "two"))

    def test_data_is_only_made_of_a_clean_folder(self) -> None:
        self.change("product.py", "x * 2", "x * 3")
        self.assertEqual(reached.record(self.root, self.root.with_name("never")), 2)
        self.assertFalse(self.root.with_name("never").exists())


class IdTest(unittest.TestCase):
    def test_a_name_of_pytest_becomes_the_name_of_unittest(self) -> None:
        self.assertEqual(reached.named("tests/test_a.py::T::test_one\nnot a test\n\n3 tests collected"), {"test_a": {"test_a.T.test_one"}})

    def test_many_picks_of_a_file_are_the_whole_file(self) -> None:
        source = "".join(f"    def test_{number}(self):\n        pass\n" for number in range(4))
        half = {"test_a.T.test_0", "test_a.T.test_1"}
        self.assertEqual(reached.whole_when_many(half, source), half)
        self.assertEqual(reached.whole_when_many(half | {"test_a.T.test_2"}, source), set())


class WorkflowTest(unittest.TestCase):
    """Who may write the data that other pull requests read."""

    def test_only_a_push_to_a_release_branch_saves_it(self) -> None:
        folder = Path(__file__).resolve().parents[1] / ".github"
        texts = {path.relative_to(folder).as_posix(): path.read_text(encoding="utf-8") for path in folder.rglob("*.yml")}
        saving = [name for name, text in texts.items() if "actions/cache/save@" in text or "actions/cache@" in text]
        self.assertEqual(saving, ["workflows/test-data.yml"])
        on = texts["workflows/test-data.yml"].split("\non:\n")[1].split("\npermissions:")[0]
        self.assertEqual(on.split(), ["push:", "branches:", '["release/**"]'])


if __name__ == "__main__":
    unittest.main()
