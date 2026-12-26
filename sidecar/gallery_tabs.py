"""Gallery tabs: the named groups a gallery's images are sorted into.

`galleries` on a payload has three states (ADR 0006): missing or None
means the tabs are unknown, `[]` means the gallery has none, a list
means these tabs in this order. Unknown is never read as none: an Upload
from a source with unknown tabs leaves the ones on F-list alone.

Pure functions over payloads; nothing here reads or writes a file. The
window's twin is `renderer/src/state/gallery.ts`.
"""

from __future__ import annotations

import uuid
from typing import Any

#: F-list's own limits.
MAX_TABS = 10
MAX_NAME_LENGTH = 40
#: What F-list calls the tab that keeps the images when the first one is
#: added to a gallery without tabs.
FIRST_TAB = "Gallery"

GALLERIES = "galleries"


def new_tab_id() -> str:
    """Id for a tab made here, until a Pull shows the one F-list gave it."""
    return f"local-{uuid.uuid4().hex[:8]}"


def _position(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def tabs_of(payload: dict[str, Any]) -> list[dict[str, str]] | None:
    """The payload's tabs in order, as `{gallery_id, name}` with string
    ids; None when they are unknown. Reads F-list's own rows (which carry
    a `sort_order`) as well as a Workbench's."""
    raw = payload.get(GALLERIES)
    if not isinstance(raw, list):
        return None
    rows: list[tuple[int, dict[str, str]]] = []
    seen: set[str] = set()
    for index, entry in enumerate(raw):
        if not isinstance(entry, dict) or entry.get("gallery_id") is None:
            continue
        tab_id = str(entry["gallery_id"])
        if tab_id in seen:
            continue
        seen.add(tab_id)
        rows.append(
            (
                _position(entry.get("sort_order"), index),
                {"gallery_id": tab_id, "name": str(entry.get("name") or "")},
            )
        )
    rows.sort(key=lambda r: r[0])
    return [tab for _, tab in rows]


def arrange(
    rows: list[dict[str, Any]], tabs: list[dict[str, str]] | None
) -> list[dict[str, Any]]:
    """Gallery rows, given in their wanted order, as a payload stores
    them: each in a tab that exists (the first one when it names none),
    tab by tab, `sort_order` running 0..n-1 through all of them. With
    unknown tabs no row names one."""
    out = [dict(row) for row in rows]
    if tabs is None:
        for row in out:
            row.pop("gallery_id", None)
    elif not tabs:
        for row in out:
            row["gallery_id"] = None
    else:
        rank = {tab["gallery_id"]: i for i, tab in enumerate(tabs)}
        for row in out:
            tab_id = str(row.get("gallery_id"))
            row["gallery_id"] = tab_id if tab_id in rank else tabs[0]["gallery_id"]
        out.sort(key=lambda row: rank[row["gallery_id"]])
    for index, row in enumerate(out):
        row["sort_order"] = index
    return out


def normalise(payload: dict[str, Any]) -> None:
    """Bring a payload's tabs and gallery rows in line with each other,
    in place. A payload whose tabs are unknown is left as it is."""
    tabs = tabs_of(payload)
    if tabs is None:
        payload.pop(GALLERIES, None)
        return
    payload[GALLERIES] = tabs
    images = payload.get("images")
    if not isinstance(images, list):
        return
    rows = [r for r in images if isinstance(r, dict)]
    ordered = [
        row
        for _, row in sorted(
            enumerate(rows), key=lambda p: _position(p[1].get("sort_order"), p[0])
        )
    ]
    payload["images"] = arrange(ordered, tabs)


def take_from_live(payload: dict[str, Any], live: dict[str, Any]) -> bool:
    """What a Pull tells a Workbench about its tabs, in place; says
    whether anything changed.

    Unknown tabs become Live's: each image both hold goes into its tab on
    F-list, the others into the first one. Known tabs stay the user's
    own. Only a tab whose id F-list does not know, made here and uploaded
    since, takes the id of F-list's tab of the same name.
    """
    live_tabs = tabs_of(live)
    if live_tabs is None:
        return False
    tabs = tabs_of(payload)
    if tabs is None:
        on_live = {
            str(row.get("image_id") or row.get("id")): row.get("gallery_id")
            for row in live.get("images") or []
            if isinstance(row, dict)
        }
        payload[GALLERIES] = live_tabs
        for row in payload.get("images") or []:
            if isinstance(row, dict):
                row["gallery_id"] = on_live.get(str(row.get("image_id")))
        normalise(payload)
        return True

    held = {tab["gallery_id"] for tab in tabs}
    free = [tab for tab in live_tabs if tab["gallery_id"] not in held]
    known = {tab["gallery_id"] for tab in live_tabs}
    renamed: dict[str, str] = {}
    for tab in tabs:
        if tab["gallery_id"] in known or not tab["gallery_id"].startswith("local-"):
            continue
        match = next((t for t in free if t["name"] == tab["name"]), None)
        if match is not None:
            free.remove(match)
            renamed[tab["gallery_id"]] = match["gallery_id"]
            tab["gallery_id"] = match["gallery_id"]
    if not renamed:
        return False
    payload[GALLERIES] = tabs
    for row in payload.get("images") or []:
        if isinstance(row, dict) and str(row.get("gallery_id")) in renamed:
            row["gallery_id"] = renamed[str(row["gallery_id"])]
    normalise(payload)
    return True


def match_tabs(
    before: list[dict[str, str]], after: list[dict[str, str]]
) -> dict[str, str]:
    """`before`'s tab ids -> `after`'s, for the tabs that are the same
    one: by id first, then by name among those left over."""
    after_ids = {tab["gallery_id"] for tab in after}
    pairs = {
        tab["gallery_id"]: tab["gallery_id"]
        for tab in before
        if tab["gallery_id"] in after_ids
    }
    free = [tab for tab in after if tab["gallery_id"] not in pairs]
    for tab in before:
        if tab["gallery_id"] in pairs:
            continue
        match = next((t for t in free if t["name"] == tab["name"]), None)
        if match is not None:
            free.remove(match)
            pairs[tab["gallery_id"]] = match["gallery_id"]
    return pairs
