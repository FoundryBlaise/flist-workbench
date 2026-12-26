"""Local characters: they exist only in the app, and Load copies one
character's Workbench into another's."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sidecar_client import app_client

import archive_backups
import archive_images
import archive_live
import archive_load
import archive_registry
import archive_workbench
import flist_api
from archive_errors import WorkbenchNotKept
from refusals import LocalCharacter, NameTaken, NotLocal, ValidationFailed
from services import backup_all, jobs, local_characters, pull, upload

FLIST = "42"


def _png(colour: int) -> bytes:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (8, 8), (colour, 0, 0)).save(out, "PNG")
    return out.getvalue()


@pytest.fixture
def account(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """The characters on the signed-in account."""
    rows: list[dict[str, Any]] = []
    monkeypatch.setattr(flist_api.ticket_store(), "characters", lambda: rows)
    return rows


@pytest.fixture
def dieter(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, account) -> str:
    """An F-list character with a profile, two pictures and a tab."""
    monkeypatch.setenv("FLIST_WORKBENCH_DATA_DIR", str(tmp_path))
    archive_registry._invalidate_registry_cache()
    archive_live.write_live(
        FLIST,
        {
            "id": 42,
            "name": "Dieter",
            "description": "Published",
            "custom_title": "The Old",
            "settings": {"public": True},
            "infotags": {"1": "Human"},
            "kinks": {"7": "fave"},
            "custom_kinks": {"900": {"name": "Tea", "description": "hot", "choice": "yes"}},
            "images": [
                {"image_id": 1, "sort_order": 0, "gallery_id": 5},
                {"image_id": 2, "sort_order": 1, "gallery_id": 5},
            ],
            "galleries": [{"gallery_id": 5, "name": "Portraits", "sort_order": 0}],
        },
    )
    archive_images.write_character_image(FLIST, "1", "png", _png(10))
    archive_images.write_character_image(FLIST, "2", "png", _png(20))
    return FLIST


def _payload(cid: str) -> dict[str, Any]:
    bench = archive_workbench.read_workbench(cid, create=True)
    assert bench is not None
    return bench.payload


def _edit(cid: str, **changes: Any) -> None:
    bench = archive_workbench.read_workbench(cid, create=True)
    assert bench is not None
    archive_workbench.write_workbench(cid, {**bench.payload, **changes}, expected_etag=bench.etag)


def _tree(cid: str) -> dict[str, bytes]:
    root = archive_registry.character_dir(cid)
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def _local(name: str = "Sketch") -> str:
    """A Local character with a profile of its own."""
    cid = local_characters.create(name)["id"]
    archive_images.write_character_image(cid, "local-aaaaaaaa", "png", _png(20))
    archive_images.write_character_image(cid, "local-bbbbbbbb", "png", _png(30))
    _edit(
        cid,
        character={**_payload(cid)["character"], "description": "Mine", "custom_title": "New"},
        infotags={"1": "Elf"},
        custom_kinks={
            "local:x": {"name": "tea", "description": "iced", "choice": "fave"},
            "local:y": {"name": "Rain", "description": "", "choice": "yes"},
        },
        _custom_kinks_order=["local:y", "local:x"],
        galleries=[
            {"gallery_id": "local-1", "name": "Sketches"},
            {"gallery_id": "local-2", "name": "Portraits"},
        ],
        images=[
            {"image_id": "local-bbbbbbbb", "description": "b", "sort_order": 0, "gallery_id": "local-1"},
            {"image_id": "local-aaaaaaaa", "description": "a", "sort_order": 1, "gallery_id": "local-2"},
        ],
    )
    return cid


# ---- making one ------------------------------------------------------------


def test_a_new_one_is_empty_and_listed_as_local(dieter: str) -> None:
    made = local_characters.create("  Sketch  ")
    assert archive_registry.is_local(made["id"])
    assert made["name"] == "Sketch"
    payload = _payload(made["id"])
    assert payload["character"] == {
        "id": made["id"], "name": "Sketch", "description": "", "custom_title": "",
    }
    assert payload["images"] == [] and payload["galleries"] == []
    rows = {r["name"]: r for r in archive_registry.merge_roster([], ["Sketch"])}
    by_id = {str(r["id"]): r for r in archive_registry.merge_roster([], ["Sketch"])}
    assert by_id[made["id"]]["is_local"] and not by_id[made["id"]]["has_logs"]
    # The Log folder of the same name stays a row of its own.
    assert by_id["None"]["has_logs"] and by_id["None"]["name"] == "Sketch"
    assert not rows["Dieter"]["is_local"]


def test_a_copy_starts_as_the_other_characters_workbench(dieter: str) -> None:
    before = _tree(dieter)
    cid = local_characters.create("Copy", copy_from=dieter)["id"]
    payload = _payload(cid)
    assert payload["character"]["description"] == "Published"
    assert payload["character"]["name"] == "Copy"
    assert payload["infotags"] == {"1": "Human"}
    assert [t["name"] for t in payload["galleries"]] == ["Portraits"]
    assert len(payload["images"]) == 2
    assert all(r["image_id"].startswith("local-") for r in payload["images"])
    # Not even a Workbench was made for the source, and no Backup here.
    assert _tree(dieter) == before
    assert archive_backups.list_zip_backups(cid) == []


def test_a_name_is_free_or_refused(dieter: str, account: list[dict[str, Any]]) -> None:
    account.append({"id": 77, "name": "Elsewhere"})
    for taken in ("dieter", "ELSEWHERE"):
        with pytest.raises(NameTaken):
            local_characters.create(taken)
    for bad in ("  ", "x" * 61, "a\x00b"):
        with pytest.raises(ValidationFailed):
            local_characters.create(bad)
    made = local_characters.create("Sketch")
    with pytest.raises(NameTaken):
        local_characters.rename(made["id"], "Dieter")
    assert local_characters.rename(made["id"], "SKETCH")["name"] == "SKETCH"
    assert _payload(made["id"])["character"]["name"] == "SKETCH"
    with pytest.raises(NotLocal):
        local_characters.rename(dieter, "Other")


def test_a_copy_of_nobody_leaves_nothing_behind(dieter: str) -> None:
    with pytest.raises(LookupError):
        local_characters.create("Copy", copy_from="999")
    assert [r["name"] for r in archive_registry.list_archived_characters()] == ["Dieter"]


# ---- an F-list character of the same name ----------------------------------


def test_a_pulled_character_of_the_same_name_takes_the_name_not_the_folder(dieter: str) -> None:
    cid = _local("Twin")
    mine = _tree(cid)
    archive_live.write_live("43", {"id": 43, "name": "twin", "description": "Theirs"})
    assert _tree(cid) == mine
    assert archive_registry.character_dir("43") != archive_registry.character_dir(cid)
    assert _payload("43")["character"]["description"] == "Theirs"
    assert archive_registry.character_name(cid) == "Twin (Local)"
    assert archive_registry.character_name("43") == "twin"


def test_pulling_a_local_one_is_refused_unless_the_account_has_the_name(
    dieter: str, account: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    cid = local_characters.create("Sketch")["id"]
    for name in ("sketch", cid):
        with pytest.raises(LocalCharacter):
            pull.start(name)
    account.append({"id": 44, "name": "Sketch"})
    pull._refuse_local("Sketch")
    assert pull.resource_for_name("Sketch") == "character:44"


# ---- Load ------------------------------------------------------------------


def test_load_replaces_the_whole_workbench_and_keeps_the_old_one(dieter: str) -> None:
    source = _local()
    _edit(dieter, infotags={"1": "Dwarf"})
    mine = _tree(source)

    done = archive_load.load_character(dieter, source)

    payload = _payload(dieter)
    assert payload["character"]["name"] == "Dieter"
    assert str(payload["character"]["id"]) == "42"
    assert payload["character"]["description"] == "Mine"
    assert payload["infotags"] == {"1": "Elf"} and payload["kinks"] == {}
    # The picture both have goes by F-list's id, the tab and the custom
    # kink of the same name by theirs; the rest is new here.
    assert payload["images"][1]["image_id"] == "2"
    assert payload["images"][0]["image_id"].startswith("local-")
    assert (done.images_copied, done.images_recognised, done.images_missing) == (1, 1, [])
    assert payload["galleries"][1] == {"gallery_id": "5", "name": "Portraits"}
    assert payload["galleries"][0]["gallery_id"] not in ("local-1", "5")
    assert payload["images"][1]["gallery_id"] == "5"
    assert payload["custom_kinks"]["900"]["description"] == "iced"
    assert payload["_custom_kinks_order"][1] == "900"
    # The target's own pictures stay in its Pool.
    pool = {i["image_id"] for i in archive_images.list_character_images(dieter)}
    assert {"1", "2", payload["images"][0]["image_id"]} <= pool
    # All of it counts as the user's edits, so a Pull reports no drift.
    assert {"character.description", "infotags.1", "kinks.7", "images", "galleries"} <= set(
        payload["_overlay"]
    )
    assert _tree(source) == mine

    [backup] = archive_backups.list_zip_backups(dieter)
    assert (backup["source"], backup["occasion"]) == ("workbench", "before-load")
    assert done.replaced.kept is not None
    archive_backups.load_zip_backup_into_workbench(dieter, done.replaced.kept["filename"])
    assert _payload(dieter)["infotags"] == {"1": "Dwarf"}


@pytest.mark.invariant_exempt(
    "nothing_vanishes", reason="a failed Load takes back the copies it had just made; the source has them"
)
def test_load_leaves_everything_alone_when_the_backup_fails(
    dieter: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _local()
    _edit(dieter, infotags={"1": "Dwarf"})
    before = _tree(dieter)

    def full(*_a: Any, **_k: Any) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(archive_backups, "write_backup_zip", full)
    with pytest.raises(WorkbenchNotKept):
        archive_load.load_character(dieter, source)
    assert _tree(dieter) == before


def test_load_leaves_out_images_without_a_file(dieter: str) -> None:
    source = _local()
    (archive_images.images_dir(source) / "local-bbbbbbbb.png").unlink()
    done = archive_load.load_character(dieter, source)
    assert done.images_missing == ["local-bbbbbbbb"]
    assert [r["image_id"] for r in _payload(dieter)["images"]] == ["2"]


def test_load_goes_from_f_list_to_local_and_never_into_itself(dieter: str) -> None:
    target = _local()
    archive_load.load_character(target, dieter)
    payload = _payload(target)
    assert payload["character"]["description"] == "Published"
    assert payload["character"]["name"] == "Sketch"
    with pytest.raises(ValidationFailed):
        archive_load.load_character(target, target)


def test_unknown_tabs_are_none_for_a_local_character_and_stay_unknown_elsewhere(
    dieter: str,
) -> None:
    archive_live.write_live("43", {"id": 43, "name": "Old", "images": []})
    cid = local_characters.create("Copy", copy_from="43")["id"]
    assert _payload(cid)["galleries"] == []
    archive_load.load_character(dieter, "43")
    assert "galleries" not in _payload(dieter)


# ---- the Trash -------------------------------------------------------------


def test_deleting_waits_in_the_trash_and_comes_back_whole(dieter: str) -> None:
    cid = _local()
    before = _tree(cid)
    local_characters.trash(cid)
    assert [r["name"] for r in archive_registry.list_archived_characters()] == ["Dieter"]
    with pytest.raises(LookupError):
        archive_registry.character_dir(cid)
    [entry] = local_characters.list_trash()
    assert (entry["id"], entry["name"], entry["deleted_by"]) == (cid, "Sketch", "ui")

    # The name was taken meanwhile.
    local_characters.create("Sketch")
    back = local_characters.put_back([cid, "local-000000000000", "../x"])
    assert back["restored"] == [{"id": cid, "name": "Sketch (put back)"}]
    assert back["not_found"] == ["local-000000000000", "../x"]
    assert _tree(cid) == before
    assert local_characters.list_trash() == []


@pytest.mark.invariant_exempt(
    "nothing_vanishes", reason="a human empties the Trash"
)
def test_purging_deletes_only_what_is_in_the_trash(dieter: str) -> None:
    gone, kept = _local("Gone"), _local("Kept")
    local_characters.trash(gone)
    assert local_characters.purge([gone, kept, FLIST])["purged"] == [gone]
    assert local_characters.list_trash() == []
    assert archive_registry.character_dir(kept).is_dir()
    assert archive_registry.character_dir(FLIST).is_dir()


def test_an_f_list_character_cannot_be_deleted(dieter: str) -> None:
    with pytest.raises(NotLocal):
        local_characters.trash(dieter)
    assert archive_registry.character_dir(dieter).is_dir()


# ---- the rest of the app ---------------------------------------------------


def test_the_extension_gets_a_local_character_as_a_source_only(dieter: str) -> None:
    cid = _local()
    assert {"name": "Sketch", "character_id": cid} in upload.list_archived_characters()
    assert [s["id"] for s in upload.list_upload_sources("Sketch")] == ["workbench"]
    data = upload.fetch_upload_source("Sketch", "workbench")
    assert data is not None
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        character = json.loads(zf.read("character.json"))
        assert len([n for n in zf.namelist() if n.startswith("images/")]) == 2
    assert character["character"]["description"] == "Mine"
    # The page being edited is on F-list, so it never means the Local one.
    assert upload.character_id_for_name("Sketch") is None
    assert upload.write_pre_upload_backup("Sketch", {})["ok"] is False


async def test_back_up_all_keeps_local_workbenches_even_when_f_list_fails(
    dieter: str, account: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    cid = _local()
    account.append({"id": 42, "name": "Dieter"})

    async def expired(**_k: Any) -> None:
        raise flist_api.TicketRequired("expired")

    monkeypatch.setattr(flist_api, "ensure_fresh_ticket", expired)
    events = [e async for e in backup_all.run()]
    assert events[0] == ("start", {"total": 2})
    assert events[-1][0] == jobs.ERROR
    [backup] = archive_backups.list_zip_backups(cid)
    assert (backup["source"], backup["occasion"]) == ("workbench", "backup-all")


@pytest.fixture
def client(dieter: str) -> TestClient:
    import server

    return app_client(server.app)


@pytest.mark.invariant_exempt(
    "nothing_vanishes", reason="a human empties the Trash"
)
def test_the_routes(client: TestClient) -> None:
    made = client.post("/local-characters", json={"name": "Sketch"}).json()
    cid = made["id"]
    renamed = client.patch(f"/local-characters/{cid}", json={"name": "Draft"})
    assert renamed.json() == {"id": cid, "name": "Draft"}
    assert client.post("/local-characters", json={"name": "draft"}).json()["code"] == "name_taken"

    loaded = client.post(
        f"/flist/character/{FLIST}/workbench/load-character", json={"source_id": cid}
    )
    assert loaded.status_code == 200, loaded.text
    assert loaded.json()["payload"]["character"]["name"] == "Dieter"

    roster = client.get("/flist/characters").json()["characters"]
    assert [r["name"] for r in roster if r["is_local"]] == ["Draft"]

    assert client.delete(f"/local-characters/{FLIST}").json()["code"] == "not_local"
    assert client.delete(f"/local-characters/{cid}").status_code == 200
    trash = client.get("/local-characters/trash").json()["characters"]
    assert [t["id"] for t in trash] == [cid]
    back = client.post("/local-characters/trash/put-back", json={"ids": [cid]}).json()
    assert back["restored"][0]["name"] == "Draft"
    client.delete(f"/local-characters/{cid}")
    purged = client.post("/local-characters/trash/purge", json={"ids": [cid]}).json()
    assert purged["purged"] == [cid]


def test_routes_that_need_a_live_refuse_a_local_character(client: TestClient) -> None:
    cid = client.post("/local-characters", json={"name": "Sketch"}).json()["id"]
    base = f"/flist/character/{cid}"
    for answer in (
        client.get(f"{base}/live"),
        client.post(f"{base}/workbench/reset-to-live"),
    ):
        assert answer.status_code == 404
        assert answer.json()["code"] == "no_live"
        assert "Local character" in answer.json()["message"]
    pulled = client.post("/flist/character/Sketch/pull")
    assert (pulled.status_code, pulled.json()["code"]) == (409, "local_character")
    # Everything that needs none works.
    for path in ("workbench", "workbench/payload", "images", "trash", "zip-backups"):
        assert client.get(f"{base}/{path}").status_code == 200, path
    assert client.post(f"{base}/zip-backup").json()["saved"] is True
    assert client.get(f"{base}/export.zip").status_code == 200
