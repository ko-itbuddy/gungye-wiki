"""A read that failed is not taken for "there is nothing", where that would lose, send or skip something."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import tests  # noqa: E402, F401 - isolated test settings
from gungye_wiki.adapters import uninstall  # noqa: E402
from gungye_wiki.adapters.codec import sqldump6  # noqa: E402
from gungye_wiki.adapters.fs import LocalFS  # noqa: E402
from gungye_wiki.adapters.vcs.push_hook import GitPushHook  # noqa: E402
from gungye_wiki.domain.model import DumpFormatError  # noqa: E402
from scripts import push_check, words  # noqa: E402
from tests.test_sqldump6_merge_deletions import _RepoCase  # noqa: E402

_UNREADABLE_LIST = ValueError("knowledge-bases.toml cannot be read: broken")


class TestUnreadableListOfWikis(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.top = Path(temporary.name).resolve()

    def test_uninstall_deletes_no_folder(self) -> None:
        folder = self.top / "share"
        (folder / "wiki").mkdir(parents=True)
        with mock.patch.object(uninstall, "listed_kb_paths", side_effect=_UNREADABLE_LIST):
            outcome = uninstall.remove_dir_safely("config", folder, dry_run=False, home_dir=self.top / "home")
        self.assertTrue((folder / "wiki").is_dir())
        self.assertEqual(outcome.status, "failed")
        self.assertIn("knowledge-bases.toml cannot be read", outcome.detail)

    def test_the_word_chooser_is_told_that_it_was_not_read(self) -> None:
        unit = mock.MagicMock()
        unit.__enter__.return_value.everything.return_value.table.return_value = []
        ctx = SimpleNamespace(
            cfg=None, kb_dir=str(self.top), dump_dir=self.top / "dumps",
            codec=SimpleNamespace(look=lambda _: unit),
        )
        with mock.patch.object(words, "read_list", side_effect=_UNREADABLE_LIST):
            _, _, error = words._jev_scope(ctx)
        self.assertIn("knowledge-bases.toml cannot be read", error)


class TestOwnFileThatCannotBeRead(unittest.TestCase):
    def test_it_is_kept_under_another_name(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            file = Path(temporary) / "mine" / "answers.txt"
            file.parent.mkdir(mode=0o700)
            file.write_bytes(b"off for every knowledge base\n\xff\n")
            LocalFS().change_private(str(file), lambda text: text + "new\n")
            self.assertEqual(file.read_text(encoding="utf-8"), "new\n")
            aside = list(file.parent.glob("answers.txt.unreadable-*"))
            self.assertEqual([p.read_bytes() for p in aside], [b"off for every knowledge base\n\xff\n"])


class TestGitThatDoesNotAnswer(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.top = Path(temporary.name).resolve()
        subprocess.run(["git", "init", "-q", str(self.top)], check=True)

    def test_hooks_path_that_git_cannot_read_is_not_taken_for_unset(self) -> None:
        with (self.top / ".git" / "config").open("a", encoding="utf-8") as config:
            config.write("[core]\n\thooksPath = ~no_such_user_here/hooks\n")
        with self.assertRaises(OSError):
            GitPushHook(self.top, ROOT).state()

    def test_a_remote_without_settings_is_still_read(self) -> None:
        hook = GitPushHook(self.top, ROOT)
        self.assertEqual(hook.push_addresses(), [])
        self.assertEqual(hook.state(), "missing")

    def test_a_folder_outside_git_has_no_push_address(self) -> None:
        with tempfile.TemporaryDirectory() as outside:
            self.assertEqual(GitPushHook(Path(outside), ROOT).push_addresses(), [])

    def test_public_question_says_that_it_could_not_be_asked(self) -> None:
        with mock.patch.object(push_check, "public_addresses", side_effect=OSError("git does not answer")):
            said = push_check.already_public(self.top)
        self.assertIn("could not check", said)


class TestDeletionsThatCannotBeFollowed(_RepoCase):
    def test_deleted_rows_are_not_taken_for_live_ones(self) -> None:
        self.branch("broken-move-table")
        self.delete("node:m1")
        (self.kb / "id-migration-1.json").write_text("{ broken", encoding="utf-8")
        files = {p.stem: p.read_bytes() for p in self.dumps.glob("*.sql")}
        with self.assertRaisesRegex(DumpFormatError, "which rows are deleted"):
            sqldump6.parse_files(files, strict=True, uids={}, kb_dir=self.kb)
        named = "id-migration-1.json cannot be read"
        with self.assertRaisesRegex(DumpFormatError, named):
            sqldump6.parse_files(files, strict=True, uids={}, kb_dir=self.kb)
        _, errors = sqldump6.parse_files(files, strict=False, uids={}, kb_dir=self.kb)
        self.assertTrue(any(named in error and "which rows are deleted" in error for error in errors), errors)


if __name__ == "__main__":
    unittest.main()
