"""Texts of passages into the database of this computer, and what is remembered of those that could not be found. No file says any of it."""

from __future__ import annotations

import sqlite3
from collections.abc import Collection, Mapping, Sequence
from typing import Any

from peewee import chunked

from gungye_wiki.adapters.store.file_tables import RefusedRowField, TextTried
from gungye_wiki.adapters.store.import_files import FileImport
from gungye_wiki.adapters.store.living import end_rows, put_sum
from gungye_wiki.adapters.store.opened import ask, numbered
from gungye_wiki.adapters.store.read_models import CHUNK, REFUSED_ROW
from gungye_wiki.adapters.store.refused import Refused, refused_in
from gungye_wiki.adapters.store.rows import Writing, add, put, take
from gungye_wiki.adapters.store.stored_text import unquoted
from gungye_wiki.adapters.store.sync import Change, apply
from gungye_wiki.domain.model import row_pk_tuple
from gungye_wiki.domain.row_hash import KEY_SEP
from gungye_wiki.ports.rows import Tried


def keep(way: FileImport, texts: Mapping[str, str], tried: Collection[Tried]) -> int:
    """`TextKeeper.keep_texts`, in a transaction of its own. The caller has a lock of the files, shared or not."""
    if empty := sorted(key for key, text in texts.items() if not text):
        raise ValueError(f"an empty text is none: {', '.join(empty)}")
    with unquoted(way.database.path):
        unit, db = way.begin()
        with unit:
            count = _put_texts(db, way, texts) + _put_beside(db, texts)
            put(db, TextTried, ((t.source, t.state, t.reason, t.count) for t in tried))
            take(db, TextTried, {t.source for t in tried_in(db.connection())} - _sources_without(db.connection()))
            put_sum(db.connection())
            done = way.database.ready(unit, db)
        with done:
            return count


def empty(way: FileImport, ids: Collection[str]) -> bool:
    """`TextKeeper.empty_texts`, as `keep`."""
    with unquoted(way.database.path):
        unit, db = way.begin()
        with unit:
            if _take_texts(db, way, ids):
                end_rows(db, True)
                put_sum(db.connection())
            done = way.database.ready(unit, db)
        with done:
            pass
        way.database.clean()  # also what a run before could not
        return way.database.is_clean()


def _take_texts(db: Writing, way: FileImport, ids: Collection[str]) -> bool:
    conn = db.connection()
    rows = {uid: row for some in chunked(sorted(ids), 500) for uid, row in numbered(conn, "chunk", CHUNK.chunk_id.in_(some), CHUNK.text.is_null(False)).items()}
    if rows:
        apply(db, way.database.pack, Change(rows={"chunk": {uid: {**row, "text": None} for uid, row in rows.items()}}))
    beside = [r for r in refused_in(conn, ["chunk"]) if r.row.get("text") is not None and r.row["chunk_id"] in ids]
    add(db, RefusedRowField, [("chunk", key, seq, "text", "null", None, None, None) for _, key, seq in _take_beside(db, beside)])
    return bool(rows or beside)


def _put_texts(db: Writing, way: FileImport, texts: Mapping[str, str]) -> int:
    rows = numbered(db.connection(), "chunk", CHUNK.text.is_null())
    change = Change(rows={"chunk": {uid: {**row, "text": texts[row["chunk_id"]]} for uid, row in rows.items() if row["chunk_id"] in texts}})
    if len(change):
        apply(db, way.database.pack, change)
        end_rows(db, False)
    return len(change)


def _put_beside(db: Writing, texts: Mapping[str, str]) -> int:
    """Those of passages that are refused."""
    conn = db.connection()
    found = [r for r in refused_in(conn, ["chunk"]) if r.row.get("text") is None and r.row["chunk_id"] in texts]
    places = _take_beside(db, found)
    add(db, RefusedRowField, [("chunk", key, seq, "text", "str", texts[ref.row["chunk_id"]], None, None) for ref, key, seq in places])
    return len(found)


def _take_beside(db: Writing, found: Sequence[Refused]) -> list[tuple[Refused, str, int]]:
    """Takes out what is kept of the text of these refused passages. Returns the place of each: (row, key, number)."""
    if not found:
        return []
    conn = db.connection()
    seq_by = {
        (str(key), int(uid)): int(seq)
        for key, seq, uid in ask(conn, REFUSED_ROW.select(REFUSED_ROW.row_key, REFUSED_ROW.seq, REFUSED_ROW.uid).where(REFUSED_ROW.tbl == "chunk"))
    }
    places = []
    for ref in found:
        key = KEY_SEP.join(str(p) for p in row_pk_tuple("chunk", ref.row))
        seq = seq_by.get((key, ref.uid), 0)
        RefusedRowField.delete().where(
            (RefusedRowField.tbl == "chunk") & (RefusedRowField.row_key == key) & (RefusedRowField.seq == seq) & (RefusedRowField.field == "text")
        ).execute(db)
        places.append((ref, key, seq))
    return places


def _sources_without(conn: sqlite3.Connection) -> set[str]:
    beside = {r.row["source"] for r in refused_in(conn, ["chunk"]) if r.row["text"] is None}
    return {source for (source,) in ask(conn, CHUNK.select(CHUNK.source).where(CHUNK.text.is_null()).distinct())} | beside


def tried_in(conn: sqlite3.Connection) -> list[Tried]:
    held: Any = TextTried
    return [Tried(*line) for line in ask(conn, held.select(held.source, held.state, held.reason, held.count).order_by(held.source))]
