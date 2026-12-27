"""Local characters: full characters that exist only in the app.

One has a Workbench, a Pool, Backups and a Trash like any other, but no
Live, no Pull and no Logs, and it is never linked to a character on
F-list. Its id (`archive_registry.new_local_id`) can never be one of
F-list's, and its folder is named by that id, so no Pull can want it.

A deleted Local character waits as a whole folder in
`characters/_trash/<id>/`. Only the window empties that: there is no
copy of it on F-list. A connected model may
trash one and put it back; no MCP tool calls `purge`.
"""

from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path
from typing import Any

import archive_load
import archive_registry
import archive_workbench
import flist_api
from refusals import NameTaken, NotLocal, NotTrashed, ValidationFailed

from . import trash_ledger

MAX_NAME_LENGTH = 60
INDEX_FILENAME = "index.json"

#: Taken around every change of names or of the Trash's index, before
#: any character's lock.
_lock = threading.RLock()


def _clean_name(name: str) -> str:
    cleaned = " ".join(str(name).split())
    if not cleaned:
        raise ValidationFailed("name", "a character needs a name")
    if len(cleaned) > MAX_NAME_LENGTH:
        raise ValidationFailed("name", f"at most {MAX_NAME_LENGTH} characters")
    if not cleaned.isprintable():
        raise ValidationFailed("name", "must be plain text")
    return cleaned


def _names(*, but: str | None = None) -> set[str]:
    """The names of the user's characters in the app: archived ones and
    those on the account they are signed in to."""
    rows = [r for r in archive_registry.list_archived_characters() if str(r["id"]) != but]
    rows += [c for c in flist_api.ticket_store().characters() if isinstance(c, dict)]
    return {str(r.get("name") or "").strip().lower() for r in rows}


def _require_free(name: str, *, but: str | None = None) -> None:
    if name.lower() in _names(but=but):
        raise NameTaken(f"You already have a character named {name}.")


def _require_local(character_id: str) -> None:
    archive_registry.character_dir(character_id)
    if not archive_registry.is_local(character_id):
        raise NotLocal(character_id)


def _answer(character_id: str) -> dict[str, str]:
    return {
        "id": character_id,
        "name": archive_registry.character_name(character_id) or "",
    }


def create(name: str, copy_from: str | None = None) -> dict[str, str]:
    """Make a Local character: empty, or with a copy of the Workbench of
    one of the user's characters. A copy that fails leaves nothing."""
    with _lock:
        name = _clean_name(name)
        _require_free(name)
        if copy_from is not None:
            archive_registry.character_dir(copy_from)
        character_id = archive_registry.new_local_id()
        archive_registry.register_local(character_id, name)
        try:
            archive_workbench.make_empty_workbench(character_id)
            if copy_from is not None:
                archive_load.load_character(character_id, copy_from, keep=False)
        except BaseException:
            shutil.rmtree(archive_registry.character_dir(character_id), ignore_errors=True)
            archive_registry.unregister_local(character_id)
            raise
        return _answer(character_id)


def rename(character_id: str, name: str) -> dict[str, str]:
    with _lock:
        _require_local(character_id)
        name = _clean_name(name)
        _require_free(name, but=character_id)
        archive_registry.register_local(character_id, name)
        return _answer(character_id)


# ---- the Trash -------------------------------------------------------


def _trash_root() -> Path:
    root = archive_registry.root() / archive_registry.TRASH_DIRNAME
    root.mkdir(parents=True, exist_ok=True)
    return root


def _index() -> dict[str, dict[str, Any]]:
    return trash_ledger.read_index(_trash_root() / INDEX_FILENAME)


def _write_index(index: dict[str, dict[str, Any]]) -> None:
    trash_ledger.write_index(_trash_root() / INDEX_FILENAME, index)


def _trashed_folder(character_id: str) -> Path | None:
    if not archive_registry.is_local(character_id):
        return None
    folder = _trash_root() / character_id
    return folder if folder.is_dir() else None


def trash(character_id: str) -> dict[str, Any]:
    """Move a whole Local character into the Trash."""
    with _lock, archive_registry.character_lock(character_id):
        _require_local(character_id)
        entry = {
            **_answer(character_id),
            "deleted_at": int(time.time()),
            "deleted_by": trash_ledger.actor(),
        }
        # The index first: a folder that then fails to move is not
        # listed, because the listing goes by the folders.
        _write_index({**_index(), character_id: entry})
        try:
            archive_registry.character_dir(character_id).rename(_trash_root() / character_id)
        except OSError as exc:
            raise NotTrashed(f"{entry['name']} could not be moved to the Trash: {exc}") from exc
        archive_registry.unregister_local(character_id)
        return entry


def list_trash() -> list[dict[str, Any]]:
    """The Local characters in the Trash, most recently deleted first."""
    with _lock:
        index = _index()
        rows = []
        for folder in _trash_root().iterdir():
            if not folder.is_dir() or not archive_registry.is_local(folder.name):
                continue
            entry = index.get(folder.name) or {}
            rows.append(
                {
                    "id": folder.name,
                    "name": entry.get("name") or folder.name,
                    "deleted_at": entry.get("deleted_at") or int(folder.stat().st_mtime),
                    "deleted_by": entry.get("deleted_by") or "ui",
                }
            )
        return sorted(rows, key=lambda r: r["deleted_at"], reverse=True)


def put_back(ids: list[str]) -> dict[str, Any]:
    """Put Local characters back into the character list. One whose name
    is taken by now comes back under a free one (`name` says which)."""
    with _lock:
        found, not_found = trash_ledger.resolve_ids(ids, _trashed_folder)
        restored = []
        for character_id, folder in found:
            index = _index()
            entry = index.pop(character_id, None) or {}
            name = archive_registry.free_name(
                str(entry.get("name") or character_id), _names(), suffix="put back"
            )
            try:
                folder.rename(archive_registry.root() / character_id)
            except OSError as exc:
                raise NotTrashed(f"{name} could not be put back: {exc}") from exc
            archive_registry.register_local(character_id, name)
            _write_index(index)
            restored.append(_answer(character_id))
        return {"restored": restored, "not_found": not_found}


def purge(ids: list[str]) -> dict[str, list[str]]:
    """Delete Local characters in the Trash for good."""

    def drop(character_id: str, folder: Path) -> None:
        shutil.rmtree(folder)
        index = _index()
        index.pop(character_id, None)
        _write_index(index)

    with _lock:
        return trash_ledger.purge(ids, _trashed_folder, drop)
