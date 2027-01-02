"""One job, one place. A file outside the shared module of a job does not do that job itself.

A row that fails: call the shared module. Only when it cannot do what is needed, add the place to the row's list with the reason.
The lists only get shorter."""

from __future__ import annotations

import ast
import os
import stat
import sys
import tempfile
import unittest
from collections import Counter
from collections.abc import Callable, Iterator
from pathlib import Path
from unittest import mock

import tests  # noqa: F401 - settings of its own

ROOT = Path(__file__).resolve().parents[1]
REPLACE = "gungye_wiki/adapters/system/replace_file.py"


def sources() -> Iterator[tuple[str, ast.Module]]:
    for top in ("gungye_wiki", "scripts", "agent-src"):
        for path in sorted((ROOT / top).rglob("*.py")):
            yield path.relative_to(ROOT).as_posix(), ast.parse(path.read_text(encoding="utf-8"))


def places(tree: ast.Module, does_it: Callable[[ast.AST], bool]) -> Iterator[str]:
    """The function around every node that does the job, once for each such node; '' outside any function."""

    def walk(node: ast.AST, inside: str) -> Iterator[str]:
        for child in ast.iter_child_nodes(node):
            if does_it(child):
                yield inside
            yield from walk(child, child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else inside)

    yield from walk(tree, "")


def gives_another_name(node: ast.AST) -> bool:
    """A rename or a replace of a file. `str.replace` takes two values and `datetime.replace` takes named ones: neither is one."""
    if isinstance(node, ast.ImportFrom):
        return node.module in ("os", "shutil") and any(one.name in ("replace", "rename", "renames", "move") for one in node.names)
    if isinstance(node, ast.Attribute):  # also handed on without a call, as in `partial(os.replace, a, b)`
        return _of_a_module(node) and node.attr in ("replace", "rename", "renames", "move")
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)) or _of_a_module(node.func):
        return False
    return node.func.attr == "rename" or node.func.attr == "replace" and len(node.args) == 1 and not node.keywords


def _of_a_module(node: ast.Attribute) -> bool:
    return isinstance(node.value, ast.Name) and node.value.id in ("os", "shutil")


# The places that rename something else than a text or some bytes held in memory, and why the shared function is not for them.
_HOOK = "a hook is copied out as one file and runs without the package"
_BUILT = "a database, built beside the old one by SQLite"
_FOLDER = "a whole folder takes the place of another"
_MOVES = "moves a file that is there already"
NOT_A_WHOLE_FILE: dict[tuple[str, str], tuple[int, str]] = {
    ("agent-src/hooks/activity.py", "_write_json"): (1, _HOOK),
    ("agent-src/hooks/activity.py", "pop_agy_lines"): (1, _HOOK),
    ("gungye_wiki/adapters/cache/passing_folder.py", "make_folder"): (1, "the file gets its name while this process holds its lock"),
    ("gungye_wiki/adapters/cache/view_cache.py", "_publish_view"): (3, _FOLDER),
    ("gungye_wiki/adapters/cache/view_cache.py", "_touch"): (1, "an empty file whose time is set before it gets its name"),
    ("gungye_wiki/adapters/cache/view_cache.py", "restore"): (2, _FOLDER),
    ("gungye_wiki/adapters/codec/document_cache.py", "_write_pieces_at"): (1, "both names are given inside an open folder, `dir_fd`"),
    ("gungye_wiki/adapters/codec/document_cache.py", "_supports_dir_fd"): (2, "asks whether the system can do it, renames nothing"),
    ("gungye_wiki/adapters/codec/journal.py", "_recover"): (1, "the journal: several files change as one, and a broken run is finished"),
    ("gungye_wiki/adapters/codec/journal.py", "_replace"): (1, "the journal: several files change as one, and a broken run is finished"),
    ("gungye_wiki/adapters/codec/journal.py", "with_ids"): (1, "the journal: several files change as one, and a broken run is finished"),
    ("gungye_wiki/adapters/codec/old_dumps.py", "back_up"): (1, _FOLDER),
    ("gungye_wiki/adapters/connectors/tool_import.py", "import_tool"): (1, "`write_unit` writes the file and checks it; this moves it"),
    ("gungye_wiki/adapters/debug_log.py", "_append"): (1, _MOVES),
    ("gungye_wiki/adapters/format_moves.py", "put_back_database"): (1, "a copy that keeps the times of the file it is a copy of"),
    ("gungye_wiki/adapters/format_moves.py", "set_database_aside"): (1, _MOVES),
    ("gungye_wiki/adapters/fs.py", "change_private"): (1, _MOVES),
    ("gungye_wiki/adapters/lsp/installer.py", "_fetch"): (1, "a download that is read in pieces and checked"),
    ("gungye_wiki/adapters/lsp/installer.py", "install"): (1, _FOLDER),
    ("gungye_wiki/adapters/plugin_sync.py", "_update_gemini_local_dir"): (3, _FOLDER),
    ("gungye_wiki/adapters/plugin_sync.py", "persistent_plugin_bundle"): (3, _FOLDER),
    ("gungye_wiki/adapters/store/findings_store.py", "write_findings"): (1, _BUILT),
    ("gungye_wiki/adapters/store/following.py", "rebuild"): (1, _BUILT),
    ("gungye_wiki/adapters/store/living.py", "copy_to"): (1, _BUILT),
    ("gungye_wiki/adapters/store/sqlite_store.py", "rebuild"): (1, _BUILT),
    ("gungye_wiki/adapters/table_access/sql_values.py", "_named"): (1, "a node of a parsed statement, no file"),
    ("gungye_wiki/adapters/table_access/sql_values.py", "_on_conflict"): (1, "a node of a parsed statement, no file"),
    ("gungye_wiki/adapters/vcs/annex_fill.py", "_copy"): (1, "a large file, read in pieces and compared with its sum"),
    ("gungye_wiki/adapters/vcs/annex_fill.py", "_link"): (1, "a hard link takes the place of the file"),
    ("scripts/pack.py", "_publish_pack"): (4, _FOLDER),
    ("scripts/split.py", "_make"): (1, _FOLDER),
}


class ReplaceAFileInOnePlaceTest(unittest.TestCase):
    def test_every_way_of_renaming_is_found(self) -> None:
        source = ("import os, shutil\nfrom os import replace as put\n"
                  "os.replace(a, b)\nos.rename(a, b)\nshutil.move(a, b)\na.rename(b)\na.replace(b)\n"
                  "text.replace('a', 'b')\nwhen.replace(tzinfo=None)\ndataclasses.replace(a, name=b)\n"
                  "def f():\n    partial(os.replace, a, b)\n")
        self.assertEqual(list(places(ast.parse(source), gives_another_name)), ["", "", "", "", "", "", "f"])

    def test_no_other_file_renames(self) -> None:
        found = Counter((where, function) for where, tree in sources() if where != REPLACE
                        for function in places(tree, gives_another_name))
        self.assertEqual(dict(found), {place: count for place, (count, _) in NOT_A_WHOLE_FILE.items()},
                         f"write a file with {REPLACE}; the list is only for what it cannot do")


class ReplaceFileTest(unittest.TestCase):
    def setUp(self) -> None:
        held = tempfile.TemporaryDirectory()
        self.addCleanup(held.cleanup)
        self.folder = Path(held.name).resolve()
        self.target = self.folder / "kept.txt"

    def put(self, content: str | bytes, **asked: object) -> bool:
        from gungye_wiki.adapters.system.replace_file import replace_file
        return replace_file(self.target, content, **{"mode": None, "follow_link": False, **asked})

    def names(self) -> list[str]:
        return sorted(path.name for path in self.folder.iterdir())

    def test_text_and_bytes_and_line_ends(self) -> None:
        self.assertTrue(self.put("a\nb\n"))
        self.assertEqual(self.target.read_bytes(), b"a\nb\n")
        self.put("a\nb\n", newline="\r\n")
        self.assertEqual(self.target.read_bytes(), b"a\r\nb\r\n")
        self.put("a\r\nb\n", newline="")
        self.assertEqual(self.target.read_bytes(), b"a\r\nb\n")
        self.put("a\n", newline=None)
        self.assertEqual(self.target.read_bytes(), ("a" + os.linesep).encode())
        self.put(b"\x00\r\n\xff")
        self.assertEqual(self.target.read_bytes(), b"\x00\r\n\xff")
        self.assertEqual(self.names(), ["kept.txt"])

    @unittest.skipIf(sys.platform == "win32", "Windows keeps no such bits")
    def test_the_mode_is_the_asked_one_or_that_of_a_new_file(self) -> None:
        new = self.folder / "new.txt"
        new.write_text("x", encoding="utf-8")
        for before in (None, 0o600, 0o644):
            for asked, after in ((0o600, 0o600), (0o755, 0o755), (None, stat.S_IMODE(new.stat().st_mode))):
                with self.subTest(before=before, asked=asked):
                    self.target.unlink(missing_ok=True)
                    if before is not None:
                        self.target.write_text("old", encoding="utf-8")
                        self.target.chmod(before)
                    self.put("new", mode=asked)
                    self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), after)

    def test_a_link_is_replaced_or_followed_as_asked(self) -> None:
        aim = self.folder / "aim.txt"
        for follow, link_stays, held in ((False, False, "old"), (True, True, "new")):
            with self.subTest(follow_link=follow):
                self.target.unlink(missing_ok=True)
                aim.write_text("old", encoding="utf-8")
                try:
                    self.target.symlink_to(aim)
                except OSError as error:
                    self.skipTest(f"no links here: {error}")
                self.put("new", follow_link=follow)
                self.assertEqual((self.target.is_symlink(), aim.read_text(encoding="utf-8")), (link_stays, held))
                self.assertEqual(self.target.read_text(encoding="utf-8"), "new")

    def test_a_write_that_fails_halfway_leaves_the_old_file_and_nothing_else(self) -> None:
        self.target.write_text("old", encoding="utf-8")
        with self.assertRaises(UnicodeEncodeError):
            self.put("half" * 10000 + "\ud800")
        self.assertEqual((self.target.read_text(encoding="utf-8"), self.names()), ("old", ["kept.txt"]))

    def test_a_refused_replace_raises_and_leaves_nothing(self) -> None:
        self.target.mkdir()
        with self.assertRaises(OSError):
            self.put("new")
        self.assertEqual(self.names(), ["kept.txt"])

    def test_a_replace_refused_for_a_moment_is_tried_again_where_an_open_file_cannot_be_replaced(self) -> None:
        """Windows refuses while a reader holds the file open: tried again, many short times first (readers that come one after another refuse
        most attempts), then the error."""
        module = "gungye_wiki.adapters.system.replace_file"
        real = os.replace
        for open_files_can_be_renamed, refusals, asked, ends in ((False, 20, 21, "new"), (False, 99, 26, "old"), (True, 2, 1, "old")):
            with self.subTest(renamed=open_files_can_be_renamed, refusals=refusals):
                self.target.write_text("old", encoding="utf-8")
                calls: list[None] = []

                def refuse(source: Path, target: Path, calls: list[None] = calls, refusals: int = refusals) -> None:
                    calls.append(None)
                    if len(calls) <= refusals:
                        raise PermissionError(13, "held open")
                    real(source, target)

                with mock.patch(f"{module}.can_rename_open_file", return_value=open_files_can_be_renamed), \
                        mock.patch(f"{module}.os.replace", refuse), mock.patch(f"{module}.time.sleep") as sleep:
                    if ends == "new":
                        self.put("new")
                    else:
                        with self.assertRaises(PermissionError):
                            self.put("new")
                self.assertEqual((len(calls), self.target.read_text(encoding="utf-8"), self.names()), (asked, ends, ["kept.txt"]))
                self.assertLess(sum(call.args[0] for call in sleep.call_args_list), 0.32)  # what is asked for, not what the clock says

    def test_no_longer_wanted_is_not_put_there(self) -> None:
        self.target.write_text("old", encoding="utf-8")
        self.assertFalse(self.put("new", still_wanted=lambda: False))
        self.assertEqual((self.target.read_text(encoding="utf-8"), self.names()), ("old", ["kept.txt"]))


if __name__ == "__main__":
    unittest.main()
