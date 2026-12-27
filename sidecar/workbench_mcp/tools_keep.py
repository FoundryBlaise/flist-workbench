"""Renaming, trashing and putting back whole things: Local characters
and Backups, and the Workbench reset to Live.

What these leave out is on purpose. Nothing here deletes for good:
emptying the Trash is the user's, in the window. And no tool deletes a
Backup: Backups are what the user goes back to when a model got
something wrong.
"""

from __future__ import annotations

from typing import Any

import archive_backups
from refusals import BackupNotFound
from services import backup_trash, local_characters

from ._context import ToolError, audit, resolve_character, validation_failed
from ._registry import TAG_CHARACTER, tool

# ---- Local characters ------------------------------------------------


@tool(tags=TAG_CHARACTER, title="Rename a Local character", idempotent=True)
def rename_local_character(character: str, name: str) -> dict[str, Any]:
    """Give a Local character another name, free among the user's
    characters. An F-list character is renamed on F-list only."""
    target = resolve_character(character)
    renamed = local_characters.rename(target.id, name)
    audit("rename_local_character", character=renamed["name"], was=target.name)
    return {"character": renamed["name"], "id": renamed["id"], "was": target.name}


@tool(
    tags=TAG_CHARACTER,
    title="Move a Local character to the Trash",
    destructive=True,
    warning=(
        "This moves the whole Local character to the Trash, with its "
        "Workbench, images and Backups. F-list has no copy of it."
    ),
)
def trash_local_character(character: str, confirm: bool = False) -> dict[str, Any]:
    """Delete a Local character: move it to the Trash with everything it
    has. put_back_local_character brings it back; only the user can
    empty the Trash, in the window. An F-list character cannot be
    deleted here. Needs `confirm=true`.
    """
    target = resolve_character(character)
    entry = local_characters.trash(target.id)
    audit("trash_local_character", character=target.name)
    return {"trashed": entry["name"], "id": entry["id"]}


@tool(tags=TAG_CHARACTER, title="Put a Local character back from the Trash")
def put_back_local_character(id: str) -> dict[str, Any]:
    """Bring a Local character back from the Trash with everything it
    had. `id` is from list_trash called without a character. When its
    name is taken by now it comes back under another; `character` says
    which."""
    result = local_characters.put_back([id])
    if not result["restored"]:
        raise ToolError(
            "character_not_found",
            f"No Local character {id!r} in the Trash. list_trash without a "
            "character shows what is there.",
        )
    back = result["restored"][0]
    audit("put_back_local_character", character=back["name"])
    return {"character": back["name"], "id": back["id"], "is_local": True}


# ---- Backups ---------------------------------------------------------


@tool(tags=TAG_CHARACTER, title="Rename a Backup", idempotent=True)
def rename_backup(character: str, backup: str, name: str) -> dict[str, Any]:
    """Give a Backup a name the user recognises in the Backup list. The
    file keeps its name: `backup` is a filename from list_backups, there
    and in every other tool. An empty `name` removes the name.
    """
    target = resolve_character(character)
    archive_backups.rename_zip_backup(target.id, backup, name)
    now = archive_backups.backup_name(target.id, backup)
    audit("rename_backup", character=target.name, backup=backup, name=now)
    return {"character": target.name, "backup": backup, "name": now}


@tool(tags=TAG_CHARACTER, title="Put Backups back from the Trash")
def put_back_backups(character: str, backup_ids: list[str]) -> dict[str, Any]:
    """Move Backups from the character's Trash back into the Backup
    list, under the names they had. `backup_ids` are the `id`s of
    list_trash's `backups`. `put_back` has their filenames now, for
    load_backup_into_workbench; `conflicts` stay in the Trash, having no
    usable filename. The Workbench is not changed.
    """
    target = resolve_character(character)
    ids = list(dict.fromkeys(str(i) for i in backup_ids))
    if not ids:
        raise validation_failed("backup_ids", "give at least one Backup id")
    result = backup_trash.restore_backups(target.id, ids)
    if result["not_found"] and not (result["restored"] or result["conflicts"]):
        raise BackupNotFound(
            f"Not in {target.name}'s Trash: {result['not_found']}. "
            "list_trash shows what is there."
        )
    audit("put_back_backups", character=target.name, backups=result["restored"])
    return {
        "character": target.name,
        "put_back": result["restored"],
        "not_found": result["not_found"],
        "conflicts": result["conflicts"],
    }


# ---- the Workbench ---------------------------------------------------


@tool(
    tags=TAG_CHARACTER,
    title="Reset the Workbench to Live",
    destructive=True,
    warning=(
        "Resetting to Live throws away every edit in the Workbench; the "
        "Workbench is saved as a Backup first."
    ),
)
def reset_workbench_to_live(character: str, confirm: bool = False) -> dict[str, Any]:
    """Undo every edit at once: the Workbench becomes a fresh copy of
    Live, the profile as last pulled.

    The Workbench this replaces is saved as a Backup first (occasion
    `before-restore`), named in `kept_as`; if that cannot be written,
    nothing is replaced. It does not pull: when F-list may have changed,
    pull_character first. A Local character has no Live to reset to.
    Needs `confirm=true`.
    """
    target = resolve_character(character)
    replaced = archive_backups.reset_workbench_to_live(target.id)
    kept = replaced.kept["filename"] if replaced.kept else None
    audit("reset_workbench_to_live", character=target.name, kept_as=kept)
    return {"character": target.name, "kept_as": kept}
