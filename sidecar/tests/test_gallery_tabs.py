"""Gallery tabs (ADR 0006): kept from Live to the Workbench, a Backup and
back, with "unknown" and "none" told apart all the way."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest

import archive_backups
import archive_live
import archive_registry
import archive_workbench
import gallery_tabs
import zip_serialise
from services import diff, payload_ops

TABS = [
    # As F-list sends them: numbers for ids, and out of order.
    {"gallery_id": 12, "name": "Sketches", "sort_order": 1},
    {"gallery_id": 11, "name": "Portraits", "sort_order": 0},
]


def _live(**extra: Any) -> dict[str, Any]:
    return {
        "character": {"id": 42, "name": "Test Char", "description": "Hi"},
        "images": [
            {"image_id": 1, "extension": "png", "sort_order": 0, "gallery_id": 12},
            {"image_id": 2, "extension": "png", "sort_order": 1, "gallery_id": 11},
            {"image_id": 3, "extension": "png", "sort_order": 2, "gallery_id": 11},
        ],
        **extra,
    }


@pytest.fixture
def char(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("FLIST_WORKBENCH_DATA_DIR", str(tmp_path))
    archive_registry.register_character("42", "Test Char")
    return "42"


def _layout(payload: dict[str, Any]) -> list[tuple[str, Any]]:
    return [(r["image_id"], r.get("gallery_id", "-")) for r in payload["images"]]


def _bench(cid: str) -> dict[str, Any]:
    bench = archive_workbench.read_workbench(cid, create=True)
    assert bench is not None
    return bench.payload


def test_a_new_workbench_takes_the_tabs_from_live(char: str) -> None:
    archive_live.write_live(char, _live(galleries=TABS))
    payload = _bench(char)
    assert payload["galleries"] == [
        {"gallery_id": "11", "name": "Portraits"},
        {"gallery_id": "12", "name": "Sketches"},
    ]
    assert _layout(payload) == [("2", "11"), ("3", "11"), ("1", "12")]
    assert [r["sort_order"] for r in payload["images"]] == [0, 1, 2]


def test_no_tabs_and_unknown_tabs_stay_apart(char: str) -> None:
    archive_live.write_live(char, _live(galleries=[]))
    assert _bench(char)["galleries"] == []
    seeded = archive_workbench._seed_payload_from_live(_live())
    assert "galleries" not in seeded
    assert all("gallery_id" not in r for r in seeded["images"])


@pytest.mark.parametrize("galleries", [TABS, [], None])
def test_a_backup_carries_the_tabs_there_and_back(
    char: str, tmp_path: Path, galleries: Any
) -> None:
    live = _live() if galleries is None else _live(galleries=galleries)
    payload = archive_workbench._seed_payload_from_live(live)
    images = tmp_path / "files"
    images.mkdir()
    for i in (1, 2, 3):
        (images / f"{i}.png").write_bytes(b"\x89PNG\r\n\x1a\n" + bytes([i]))
    data = zip_serialise.build_zip(char, payload, images_dir=images)

    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        section = json.loads(zf.read("character.json"))["images"]
        working = json.loads(zf.read("working.json"))
    assert archive_workbench.checked_payload(working) == payload
    if galleries is None:
        assert "galleries" not in section
        assert all("gallery_id" not in e for e in section["list"])
    else:
        assert section["galleries"] == payload["galleries"]
        assert [e["gallery_id"] for e in section["list"]] == [
            r["gallery_id"] for r in payload["images"]
        ]


def test_a_backup_of_live_carries_the_tabs() -> None:
    made = archive_backups._live_to_zip_payload(_live(galleries=TABS))
    section = zip_serialise.to_zip_character_json(made)["images"]
    assert [t["name"] for t in section["galleries"]] == ["Portraits", "Sketches"]
    assert [e["gallery_id"] for e in section["list"]] == ["11", "11", "12"]
    assert "galleries" not in archive_backups._live_to_zip_payload(_live())


def test_the_first_pull_gives_an_old_workbench_its_tabs(char: str) -> None:
    archive_live.write_live(char, _live())
    payload = _bench(char)
    assert "galleries" not in payload
    payload["images"].append(
        {"image_id": "local-aa", "description": "mine", "sort_order": 3}
    )
    bench = archive_workbench.read_workbench(char)
    assert bench is not None
    archive_workbench.write_workbench(char, payload, expected_etag=bench.etag)

    archive_live.write_live(char, _live(galleries=TABS))
    assert archive_workbench.take_tabs_from_live(char) is True
    # The image only the Workbench holds goes into the first tab.
    assert _layout(_bench(char)) == [
        ("2", "11"),
        ("3", "11"),
        ("local-aa", "11"),
        ("1", "12"),
    ]
    assert archive_workbench.take_tabs_from_live(char) is False


def test_a_pull_leaves_known_tabs_alone_but_brings_their_ids(char: str) -> None:
    archive_live.write_live(char, _live(galleries=[]))
    _bench(char)

    def add(payload: dict[str, Any]) -> payload_ops.EditResult:
        changed = payload_ops.set_tabs(
            payload, [(None, "Portraits"), (None, "Only here")], "Portraits"
        )
        return payload_ops.EditResult(etag="", changed=changed)

    payload_ops.edit(char, add)
    made = _bench(char)["galleries"]
    archive_live.write_live(char, _live(galleries=TABS))
    assert archive_workbench.take_tabs_from_live(char) is True
    payload = _bench(char)
    assert payload["galleries"] == [
        {"gallery_id": "11", "name": "Portraits"},
        {"gallery_id": made[1]["gallery_id"], "name": "Only here"},
    ]
    assert {r["gallery_id"] for r in payload["images"]} == {"11"}


def test_a_live_without_tab_data_changes_nothing(char: str) -> None:
    archive_live.write_live(char, _live())
    _bench(char)
    assert archive_workbench.take_tabs_from_live(char) is False


def _payload() -> dict[str, Any]:
    return archive_workbench._seed_payload_from_live(_live(galleries=TABS))


def test_new_tabs_are_empty_and_the_images_stay_in_gallery() -> None:
    payload = archive_workbench._seed_payload_from_live(_live(galleries=[]))
    changed = payload_ops.set_tabs(payload, [(None, "  All  "), (None, "Later")])
    first, *others = payload["galleries"]
    assert [first["name"], *(t["name"] for t in others)] == ["Gallery", "All", "Later"]
    assert {r["gallery_id"] for r in payload["images"]} == {first["gallery_id"]}
    assert changed == ["galleries", "images"]


def test_the_images_of_a_gallery_without_tabs_can_go_elsewhere() -> None:
    for wanted, move_to, names in (
        ([(None, "A"), (None, "B")], "B", ["A", "B"]),
        ([(None, "A"), (None, "Gallery")], None, ["A", "Gallery"]),
        ([(None, f"t{i}") for i in range(10)], "t3", [f"t{i}" for i in range(10)]),
    ):
        payload = archive_workbench._seed_payload_from_live(_live(galleries=[]))
        payload_ops.set_tabs(payload, wanted, move_to)
        assert [t["name"] for t in payload["galleries"]] == names
        target = next(t for t in payload["galleries"] if t["name"] == (move_to or "Gallery"))
        assert {r["gallery_id"] for r in payload["images"]} == {target["gallery_id"]}
    payload = archive_workbench._seed_payload_from_live(_live(galleries=[]))
    with pytest.raises(payload_ops.PayloadError, match="move_images_to"):
        payload_ops.set_tabs(payload, [(None, f"t{i}") for i in range(10)])
    assert payload["galleries"] == []


def test_deleting_a_tab_never_deletes_its_images() -> None:
    payload = _payload()
    with pytest.raises(payload_ops.PayloadError, match="move_images_to"):
        payload_ops.set_tabs(payload, [("12", "Sketches")])
    payload_ops.set_tabs(payload, [("12", "Sketches")], "12")
    assert _layout(payload) == [("1", "12"), ("2", "12"), ("3", "12")]
    payload_ops.set_tabs(payload, [(None, "New")], "New")
    assert len(payload["images"]) == 3
    payload_ops.set_tabs(payload, [])
    assert payload["galleries"] == []
    assert _layout(payload) == [("1", None), ("2", None), ("3", None)]


def test_a_refused_tab_edit_changes_nothing() -> None:
    payload = _payload()
    before = json.dumps(payload)
    for wanted in (
        [("11", " ")],
        [("11", "x" * 41)],
        [("99", "x")],
        [("11", "a"), ("11", "b")],
        [(None, f"tab {i}") for i in range(11)],
        [("11", "Portraits")],  # tab 12 holds an image
    ):
        with pytest.raises(payload_ops.PayloadError):
            payload_ops.set_tabs(payload, wanted)
    for ids, tab in ((["1", "99"], "11"), (["1"], "99")):
        with pytest.raises(payload_ops.PayloadError):
            payload_ops.move_to_tab(payload, ids, tab)
    assert json.dumps(payload) == before


def test_moving_and_reordering_keeps_the_gallery_tab_by_tab() -> None:
    payload = _payload()
    payload_ops.move_to_tab(payload, ["3"], "12")
    assert _layout(payload) == [("2", "11"), ("1", "12"), ("3", "12")]
    payload_ops.set_tabs(payload, [("12", "Sketches"), ("11", "Portraits")])
    assert _layout(payload) == [("1", "12"), ("3", "12"), ("2", "11")]


def test_an_edit_of_the_gallery_keeps_unknown_tabs_unknown() -> None:
    payload = archive_workbench._seed_payload_from_live(_live())
    payload_ops.set_gallery(payload, payload_ops.gallery(payload)[1:])
    assert "galleries" not in payload
    assert all("gallery_id" not in r for r in payload["images"])


def _images_diff(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    out = diff.Diff()
    diff._compare_images(before, after, out)
    return out.images


def test_the_diff_tells_tab_changes_apart() -> None:
    live = _live(galleries=TABS)
    assert _images_diff(live, _payload()) == {}

    renamed = _payload()
    payload_ops.set_tabs(renamed, [("11", "Faces"), ("12", "Sketches")])
    assert _images_diff(live, renamed) == {
        "gallery_tabs": {"renamed": [{"before": "Portraits", "after": "Faces"}]}
    }

    swapped = _payload()
    payload_ops.set_tabs(swapped, [("12", "Sketches"), ("11", "Portraits")])
    assert _images_diff(live, swapped) == {
        "gallery_tabs": {
            "order_before": ["Portraits", "Sketches"],
            "order_after": ["Sketches", "Portraits"],
        }
    }

    moved = _payload()
    payload_ops.move_to_tab(moved, ["2"], "12")
    assert _images_diff(live, moved) == {
        "gallery_tabs": {
            "moved_images": [{"image_id": "2", "from": "Portraits", "to": "Sketches"}]
        }
    }


def test_the_diff_reports_unknown_tabs_as_unknown() -> None:
    old = archive_workbench._seed_payload_from_live(_live())
    # The same order on both sides, so only the tabs are left to tell.
    old["images"] = [
        {**r, "sort_order": i}
        for i, r in enumerate(sorted(old["images"], key=lambda r: r["image_id"] == "1"))
    ]
    assert _images_diff(old, _payload()) == {"gallery_tabs": {"unknown_in": "before"}}


def test_normalise_repairs_rows_that_name_no_tab() -> None:
    payload = {
        "galleries": [{"gallery_id": 5, "name": "A"}, {"gallery_id": 5, "name": "again"}],
        "images": [{"image_id": "1", "gallery_id": "gone"}, {"image_id": "2"}],
    }
    gallery_tabs.normalise(payload)
    assert payload["galleries"] == [{"gallery_id": "5", "name": "A"}]
    assert [r["gallery_id"] for r in payload["images"]] == ["5", "5"]
