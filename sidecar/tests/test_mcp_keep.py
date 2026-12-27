"""What a model can do to whole Local characters and Backups, the reset
to Live, and the eicon search: each through the client session a real
MCP client uses."""

from __future__ import annotations

from typing import Any

import pytest

import archive_backups
import archive_registry
import archive_workbench
import eicons
from mcp_helpers import call_tool, mcp_client, tool_error_text
from services import backup_trash
from test_mcp_edit import workbench  # noqa: F401

CHAR = "Lady Amber Blaise"
CID = "42"


pytestmark = pytest.mark.usefixtures("workbench")


async def _ok(tool: str, **arguments: Any) -> dict[str, Any]:
    async with mcp_client("character") as client:
        result, body = await call_tool(client, tool, **arguments)
    assert not result.isError, (tool, body)
    return body


async def _refused(tool: str, **arguments: Any) -> str:
    async with mcp_client("character") as client:
        result, _ = await call_tool(client, tool, **arguments)
    return tool_error_text(result)


def _description() -> str:
    bench = archive_workbench.read_workbench(CID)
    assert bench is not None
    return bench.payload["character"]["description"]


def _names() -> set[str]:
    return {e["name"] for e in archive_registry.load_registry().values()}


# ---- Local characters ------------------------------------------------


async def test_a_trashed_local_character_comes_back_with_what_it_had() -> None:
    made = await _ok("create_local_character", name="Sketch")
    await _ok("set_description", character="Sketch", text="Hers.")

    await _ok("trash_local_character", character="Sketch", confirm=True)
    assert "Sketch" not in _names()
    [entry] = (await _ok("list_trash"))["local_characters"]
    assert (entry["id"], entry["name"], entry["deleted_by"]) == (made["id"], "Sketch", "mcp")

    back = await _ok("put_back_local_character", id=entry["id"])
    assert back["character"] == "Sketch"
    text = await _ok("get_description", character="Sketch")
    assert "Hers." in str(text)
    assert (await _ok("list_trash"))["local_characters"] == []


async def test_one_put_back_under_another_name_says_which() -> None:
    made = await _ok("create_local_character", name="Sketch")
    await _ok("trash_local_character", character="Sketch", confirm=True)
    await _ok("create_local_character", name="Sketch")

    back = await _ok("put_back_local_character", id=made["id"])

    assert back["character"] != "Sketch"
    assert back["character"] in _names()


async def test_an_flist_character_is_neither_renamed_nor_trashed() -> None:
    before = _names()
    assert "not_local" in await _refused("trash_local_character", character=CHAR, confirm=True
    )
    assert "not_local" in await _refused("rename_local_character", character=CHAR, name="Other"
    )
    assert _names() == before


async def test_a_local_character_takes_a_free_name_only() -> None:
    await _ok("create_local_character", name="Sketch")
    renamed = await _ok("rename_local_character", character="Sketch", name="Draft"
    )
    assert (renamed["was"], renamed["character"]) == ("Sketch", "Draft")
    assert "name_taken" in await _refused("rename_local_character", character="Draft", name=CHAR
    )
    assert "Draft" in _names()


async def test_putting_back_what_is_not_in_the_trash_is_an_error() -> None:
    # One still in use is not in the Trash either.
    made = await _ok("create_local_character", name="Sketch")
    for gone in (made["id"], "local-000000000000", "42"):
        assert "character_not_found" in await _refused("put_back_local_character", id=gone
        )
    assert "backup_not_found" in await _refused("put_back_backups", character=CHAR, backup_ids=["nope.zip"]
    )
    assert "validation_failed" in await _refused("put_back_backups", character=CHAR, backup_ids=[]
    )


# ---- Backups ---------------------------------------------------------


async def test_a_backup_is_named_trashed_by_the_user_and_put_back() -> None:
    await _ok("get_workbench", character=CHAR)
    backup = (await _ok("create_backup", character=CHAR))["filename"]
    named = await _ok("rename_backup", character=CHAR, backup=backup, name="  Before spring "
    )
    assert named["name"] == "Before spring"

    backup_trash.trash_backup(CID, backup)
    [entry] = (await _ok("list_trash", character=CHAR))["backups"]
    back = await _ok("put_back_backups", character=CHAR, backup_ids=[entry["id"]]
    )

    assert back["put_back"] == [backup]
    rows = (await _ok("list_backups", character=CHAR))["backups"]
    assert {r["filename"]: r["name"] for r in rows}[backup] == "Before spring"
    cleared = await _ok("rename_backup", character=CHAR, backup=backup, name="")
    assert cleared["name"] is None


async def test_naming_a_backup_that_is_not_there_is_an_error() -> None:
    assert "backup_not_found" in await _refused("rename_backup",
        character=CHAR,
        backup="2026-01-01T000000Z.zip",
        name="x",
    )


# ---- reset to Live ---------------------------------------------------


async def test_a_reset_brings_live_back_and_keeps_the_edits() -> None:
    await _ok("get_workbench", character=CHAR)
    live = _description()
    await _ok("set_description", character=CHAR, text="Mine.", confirm=True)

    assert "confirm_required" in await _refused("reset_workbench_to_live", character=CHAR
    )
    assert _description() == "Mine."
    done = await _ok("reset_workbench_to_live", character=CHAR, confirm=True)

    assert _description() == live
    assert done["kept_as"] in {
        b["filename"] for b in archive_backups.list_zip_backups(CID)
    }
    await _ok("load_backup_into_workbench",
        character=CHAR,
        backup=done["kept_as"],
        confirm=True,
    )
    assert _description() == "Mine."


async def test_a_local_character_has_no_live_to_reset_to() -> None:
    await _ok("create_local_character", name="Sketch")
    text = await _refused("reset_workbench_to_live", character="Sketch", confirm=True
    )
    assert "no_live" in text


# ---- eicons ----------------------------------------------------------


async def test_eicons_starting_with_the_word_come_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = eicons.EiconStore(
        records=["redwolf", "wolfhowl", "cat", "wolf"], status="ready"
    )
    monkeypatch.setattr(eicons, "_store", store)
    found = await _ok("search_eicons", query=" Wolf ")
    assert found["eicons"] == ["wolf", "wolfhowl", "redwolf"]
    assert (await _ok("search_eicons", query="zebra"))["eicons"] == []
    assert "validation_failed" in await _refused("search_eicons", query=" ")


async def test_a_missing_catalogue_is_not_an_empty_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for status in ("loading", "error"):
        monkeypatch.setattr(eicons, "_store", eicons.EiconStore(status=status))
        assert "eicons_unavailable" in await _refused("search_eicons", query="wolf"
        )
