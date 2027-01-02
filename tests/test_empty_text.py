"""A person empties the stored text of passages that they name: no file of this computer says it then."""

from __future__ import annotations

import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import tests  # noqa: F401 - settings of its own
from scripts._wiring import load_kb_context
from tests.old_form import commit
from tests.wiki_without_texts import ROOT, shop

VALUE = "AKIA" + "QWERTYUIOP123456"  # invented; in two parts, so that no scanner takes this file for one that holds a key
HARMLESS = "Quinces ripen late in the garden."


class EmptyText(unittest.TestCase):
    def setUp(self) -> None:
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        root = Path(home.name).resolve()  # the cache refuses a folder behind a link
        self.cache = root / "cache"
        self.enterContext(mock.patch.dict(os.environ, {"GUNGYE_WIKI_CACHE_DIR": str(self.cache)}))
        self.kb = shop(root)
        ctx = load_kb_context(str(self.kb), sources="skip")
        with ctx.codec.look(str(ctx.dump_dir)) as look:
            self.held, self.other = sorted(str(row["chunk_id"]) for row in look.missing_texts())[:2]
        self.database = next(one.path for one in ctx.codec._first.databases() if one.path.is_file())  # the rows, with the texts
        ctx.codec.keep_texts(str(ctx.dump_dir), {self.held: f"The upload key is {VALUE} here.", self.other: HARMLESS})
        self.run_script("query.py", "quinces")  # makes what this computer keeps beside the database

    def run_script(self, script: str, *args: str) -> tuple[int, str]:
        done = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / script), *args, "--kb", str(self.kb)],
            cwd=ROOT, capture_output=True, text=True, encoding="utf-8",
        )
        return done.returncode, done.stdout + done.stderr

    def empty(self, *args: str, code: int = 0) -> str:
        got, said = self.run_script("delete.py", "--empty-text", *args)
        self.assertEqual(got, code, said)
        self.assertNotIn(VALUE, said)
        return said

    def holding(self, word: str) -> list[str]:
        """The files of this computer whose bytes say the word."""
        beside = [*self.database.parent.glob(f"{self.database.name}*"), *self.kb.glob("kb.db*")]
        places = [*beside, *(f for f in self.cache.rglob("*") if f.is_file())]
        return sorted(f.name for f in places if word.encode() in f.read_bytes())

    def text_of(self, chunk: str) -> str | None:
        with closing(sqlite3.connect(self.database)) as conn:
            return conn.execute("SELECT text FROM chunk WHERE chunk_id = ?", (chunk,)).fetchone()[0]

    def test_a_preview_names_the_place_and_changes_nothing(self) -> None:
        said = self.empty(self.held)
        self.assertIn(self.held, said)
        self.assertIn("--apply", said)
        self.assertIn(VALUE, self.text_of(self.held) or "")

    def test_no_file_of_this_computer_says_the_text_afterwards(self) -> None:
        self.assertIn(self.database.name, self.holding(VALUE))
        self.empty(self.held, "--apply")
        self.assertEqual(self.holding(VALUE), [])
        self.assertIsNone(self.text_of(self.held))
        self.assertEqual(self.text_of(self.other), HARMLESS)
        self.assertIn("no text", self.empty(self.held, "--apply"))

    def test_a_database_that_another_program_reads_is_told_and_a_second_run_finishes(self) -> None:
        with closing(sqlite3.connect(self.database, isolation_level=None)) as reader:
            reader.execute("BEGIN")
            reader.execute("SELECT count(*) FROM chunk").fetchone()
            self.assertIn("may still", self.empty(self.held, "--apply", code=1))
        self.empty(self.held, "--apply")
        self.assertEqual(self.holding(VALUE), [])

    def test_a_passage_that_is_not_there_stops_all(self) -> None:
        self.assertIn("nobody#0", self.empty(self.held, "nobody#0", "--apply", code=1))
        self.assertIn(VALUE, self.text_of(self.held) or "")

    def test_check_tells_the_command_and_the_next_update_keeps_it_empty(self) -> None:
        _, told = self.run_script("check.py")
        self.assertIn(f"delete.py --empty-text {self.held}", told)
        self.assertNotIn(VALUE, told)
        self.empty(self.held, "--apply")
        self.run_script("query.py", "quinces")  # a question looks for texts that are missing
        self.assertIsNone(self.text_of(self.held))
        (self.kb.parent.parent / ".git").rename(self.kb.parent.parent / "away.git")  # the originals cannot be read
        _, after = self.run_script("update.py")
        self.assertNotIn("--empty-text", after)
        self.assertIsNone(self.text_of(self.held))
        (self.kb.parent.parent / "away.git").rename(self.kb.parent.parent / ".git")
        self.run_script("update.py")  # what is read again from the original is not what stood here
        self.assertEqual(self.holding(VALUE), [])

    def test_a_moved_wiki_has_the_passage_empty(self) -> None:
        self.empty(self.held, "--apply")
        moved = self.kb.parent.parent / "moved" / "kb"
        code, said = self.run_script("move_wiki.py", "--to", str(moved), "--apply")
        self.assertEqual(code, 0, said)
        self.kb = moved
        self.run_script("query.py", "quinces")  # the moved wiki makes what it needs on this computer
        ctx = load_kb_context(str(moved), sources="skip")
        self.database = next(one.path for one in ctx.codec._first.databases() if one.path.is_file())
        self.assertIsNone(self.text_of(self.held))
        self.assertEqual(self.holding(VALUE), [])

    def test_no_answer_says_it_while_the_originals_are_gone(self) -> None:
        for script in ("query.py", "answer.py"):
            for stale in ((), ("--include-stale",)):
                with self.subTest(script, stale=stale):
                    self.assertNotIn(VALUE, self.run_script(script, "upload key", *stale)[1])
        for args in (("answer.py", "upload key", "--in-parts"), ("context_pack.py", "preview", "upload key")):
            with self.subTest(args):
                self.assertNotIn(VALUE, self.run_script(*args)[1])

    def test_it_takes_no_options_of_a_deletion(self) -> None:
        for other in ("--purge", "--list", "--reason=why"):
            with self.subTest(other):
                self.assertEqual(self.run_script("delete.py", "--empty-text", self.held, other)[0], 2)


class StoredTextInAnswers(unittest.TestCase):
    """The originals can be read, and every stored passage says the value: what is answered comes from the originals."""

    run_script = EmptyText.run_script

    def setUp(self) -> None:
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        root = Path(home.name).resolve()
        self.enterContext(mock.patch.dict(os.environ, {"GUNGYE_WIKI_CACHE_DIR": str(root / "cache")}))
        shutil.copytree(ROOT / "examples" / "shop", root / "shop", ignore=shutil.ignore_patterns(".state", "kb.db*"))
        self.kb = root / "shop" / "kb"
        commit(root, {".gitignore": ".state/\nkb.db*\n"})
        self.assertEqual(self.run_script("update.py")[0], 0)
        ctx = load_kb_context(str(self.kb), sources="skip")
        database = next(one.path for one in ctx.codec._first.databases() if one.path.is_file())
        with closing(sqlite3.connect(database)) as conn:
            planted = conn.execute("UPDATE chunk_row SET text = ?", (f"refund upload key {VALUE}",)).rowcount
            conn.commit()
        self.assertGreater(planted, 0)

    def said(self, script: str, *args: str) -> str:
        code, said = self.run_script(script, *args)
        self.assertEqual(code, 0, said)
        self.assertNotIn(VALUE, said)
        return said

    def test_no_answer_says_the_stored_text(self) -> None:
        for script in ("query.py", "answer.py"):
            for stale in ((), ("--include-stale",)):
                with self.subTest(script, stale=stale):
                    self.said(script, "refund", *stale)
        begun = self.said("answer.py", "refund", "--in-parts")
        found = re.search(r"--of (\w+)", begun)
        assert found, begun
        part = self.said("answer.py", "refund", "--in-parts", "--of", found.group(1), "--part", "1")
        self.assertIn("written fact", part)
        self.said("context_pack.py", "preview", "refund")


if __name__ == "__main__":
    unittest.main()
