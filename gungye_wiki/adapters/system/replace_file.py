"""Put a file in place in one step: a reader sees the old one whole or the new one whole."""

from __future__ import annotations

import os
import secrets
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path

from gungye_wiki.adapters.system.open_files import can_rename_open_file

# Where a file that a reader holds open cannot be replaced: a reader is gone within a few milliseconds, but the next one may be there
# already, so many short pauses come first. Together 0.31 s.
_PAUSES = (*(0.001,) * 20, 0.01, 0.02, 0.04, 0.08, 0.14)


def mode_of(path: Path) -> int:
    """Who may read, write and run what is there."""
    return path.stat().st_mode & 0o777


def rewrite_file(path: Path, text: str, mode: int | None = None) -> None:
    """A file of the user's gets a new text and stays what it was: its mode (or `mode`, when it is not there yet), and a link to it."""
    replace_file(path, text, mode=mode_of(path.resolve()) if mode is None else mode, follow_link=True, prefix=f"{path.name}.")


def replace_file(path: Path, content: str | bytes, *, mode: int | None, follow_link: bool, newline: str | None = "\n",
                 prefix: str = ".new-", still_wanted: Callable[[], bool] | None = None) -> bool:
    """`mode` None: what a new file gets here. `follow_link`: write what a link at `path` names and let the link stand; else the link is
    replaced. `newline` is that of `open`, for a text. The folder has to be there. A write that fails leaves the old file and nothing else,
    and raises. False: `still_wanted`, asked when the new file is ready, said no."""
    target = path.resolve() if follow_link else path
    temporary = target.parent / f"{prefix}{secrets.token_hex(8)}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
    handle = os.open(temporary, flags, 0o666 if mode is None else 0o600)
    try:
        if isinstance(content, bytes):
            with open(handle, "wb") as out:
                out.write(content)
        else:
            with open(handle, "w", encoding="utf-8", newline=newline) as text:
                text.write(content)
        if mode is not None:
            os.chmod(temporary, mode)
        pauses = iter(_PAUSES)
        while True:
            if still_wanted is not None and not still_wanted():
                temporary.unlink()
                return False
            try:
                os.replace(temporary, target)
                return True
            except PermissionError:
                pause = next(pauses, None)
                if pause is None or can_rename_open_file():
                    raise
                time.sleep(pause)
    except BaseException:
        with suppress(OSError):
            temporary.unlink()
        raise
