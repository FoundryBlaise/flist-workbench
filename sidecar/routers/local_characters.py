"""Local characters: making, renaming and deleting one, the Trash they
wait in, and Loading one character into another's Workbench.

Deleting, and deleting for good, is the window's alone: there is no copy
of a Local character on F-list, so MCP has no tool for either.
"""

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel

import archive_load
from routers.workbench import KeptBackup
from services import local_characters
from wire import WireModel

router = APIRouter()


class LocalCharacter(WireModel):
    id: str
    name: str


class LocalCharacterCreateRequest(BaseModel):
    """`copy_from` is the id of the character whose Workbench the new one
    starts as a copy of; without it, it starts empty."""

    name: str
    copy_from: str | None = None


class LocalCharacterRenameRequest(BaseModel):
    name: str


class TrashedLocalCharacter(WireModel):
    id: str
    name: str
    #: Unix seconds.
    deleted_at: int
    deleted_by: str


class LocalCharactersTrash(WireModel):
    characters: list[TrashedLocalCharacter]


class LocalCharacterIdsRequest(BaseModel):
    ids: list[str]


class LocalCharactersPutBack(WireModel):
    """`restored` says the name each one came back under: another than it
    had when that was taken meanwhile."""

    restored: list[LocalCharacter]
    not_found: list[str]


class LocalCharactersPurged(WireModel):
    purged: list[str]
    not_found: list[str]


class LoadCharacterRequest(BaseModel):
    #: The id of the character whose Workbench is copied.
    source_id: str


class CharacterLoaded(WireModel):
    payload: dict[str, Any]
    etag: str
    #: The Backup of the Workbench this replaced; null when there was none.
    backed_up_first: KeptBackup | None
    images_copied: int
    images_recognised: int
    #: Ids of the source's gallery images whose file is not on disk.
    images_missing: list[str]


@router.post("/local-characters", status_code=201)
def local_character_create(body: LocalCharacterCreateRequest) -> LocalCharacter:
    return LocalCharacter.model_validate(local_characters.create(body.name, body.copy_from))


@router.get("/local-characters/trash")
def local_characters_trash() -> LocalCharactersTrash:
    return LocalCharactersTrash.model_validate({"characters": local_characters.list_trash()})


@router.post("/local-characters/trash/put-back")
def local_characters_put_back(body: LocalCharacterIdsRequest) -> LocalCharactersPutBack:
    return LocalCharactersPutBack.model_validate(local_characters.put_back(body.ids))


@router.post("/local-characters/trash/purge")
def local_characters_purge(body: LocalCharacterIdsRequest) -> LocalCharactersPurged:
    """Delete Local characters in the Trash for good."""
    return LocalCharactersPurged.model_validate(local_characters.purge(body.ids))


@router.patch("/local-characters/{character_id}")
def local_character_rename(character_id: str, body: LocalCharacterRenameRequest) -> LocalCharacter:
    return LocalCharacter.model_validate(local_characters.rename(character_id, body.name))


@router.delete("/local-characters/{character_id}")
def local_character_trash(character_id: str) -> TrashedLocalCharacter:
    """Move a Local character, with everything it has, into the Trash."""
    return TrashedLocalCharacter.model_validate(local_characters.trash(character_id))


@router.post("/flist/character/{character_id}/workbench/load-character")
def flist_character_workbench_load_character(
    character_id: str, body: LoadCharacterRequest
) -> CharacterLoaded:
    """Load: replace this character's Workbench with a copy of another's.

    The Workbench it replaces is saved as a `before-load` Backup first;
    when that cannot be written nothing is replaced (500
    `workbench_not_kept`). This character keeps its name and id, and the
    other one is not changed.
    """
    done = archive_load.load_character(character_id, body.source_id)
    return CharacterLoaded(
        payload=done.replaced.payload,
        etag=done.replaced.etag,
        backed_up_first=(
            KeptBackup.model_validate(done.replaced.kept) if done.replaced.kept else None
        ),
        images_copied=done.images_copied,
        images_recognised=done.images_recognised,
        images_missing=done.images_missing,
    )
