"""Editing the Workbench payload, with the rules the renderer enforces.

Until now the only thing that wrote a payload was the React editor, so
a pile of invariants lived in `renderer/src/state.ts` and
`state/flist.ts` and nowhere else. The sidecar happily accepted a PUT
that broke any of them. That was fine while the UI was the only writer;
it is not fine now that a language model can write through MCP.

What this module guarantees, all of it ported from the renderer:

* **Overlay bookkeeping.** `_overlay` lists the dotted paths the user
  has touched. It is what lets a later pull refresh untouched fields
  without clobbering edits — an edit that doesn't extend the overlay is
  silently reverted by the next pull.
* **Clearing a field deletes its key.** Writing `""` into an infotag
  publishes an empty field instead of removing it.
* **`kinks: []` becomes `{}`.** F-list sends an empty list; anything
  that then sets a key on it produces a list with a named property,
  which does not survive a JSON round trip.
* **Gallery order is 0..n-1.** F-list renders by `sort_order`, so gaps
  or duplicates reorder the profile in ways nobody asked for.
* **Every image is in exactly one Gallery tab**, once there are any, and
  the gallery runs tab by tab. Unknown tabs stay unknown (ADR 0006).
* **Deleting a custom kink means two different things.** One that
  exists on F-list gets a `_deleted: true` tombstone, which is how the
  exporter knows to remove it. One that only ever existed locally
  (`local:<uuid>`) is dropped outright — there is nothing to remove.
* **Descriptions normalise CRLF to LF.**

Every mutation goes through `edit()`, which reads the payload, applies
a change function, and writes it back under the etag it read, all
under the character's lock.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable

import archive_registry
import archive_workbench
import gallery_tabs

#: Top-level payload keys that hold content, as opposed to bookkeeping.
CONTAINER_KEYS = (
    "character",
    "settings",
    "infotags",
    "kinks",
    "custom_kinks",
    "images",
    "galleries",
    "inlines",
)

DESCRIPTION_PATH = "character.description"
CUSTOM_KINK_ORDER_PATH = "custom_kinks._order"
IMAGES_PATH = "images"
GALLERIES_PATH = "galleries"

#: Profile-visibility flags, and what each one means. Used to validate
#: `set_profile_settings` and to describe it to a model.
PROFILE_SETTINGS: dict[str, str] = {
    "customs_first": "show custom kinks above the standard ones",
    "show_friends": "show the friends list on the profile",
    "guestbook": "allow guestbook entries",
    "prevent_bookmarks": "stop others bookmarking this character",
    "public": "the profile is visible to guests, not just logged-in users",
}


class PayloadError(ValueError):
    """A change that would leave the payload invalid."""


@dataclass
class EditResult:
    """What an edit did, for reporting back to the caller."""

    etag: str
    changed: list[str] = field(default_factory=list)
    detail: dict[str, Any] = field(default_factory=dict)


def normalise_newlines(text: str) -> str:
    """F-list serves descriptions with literal CRLF; the editor stores
    LF. Mixing them makes a diff show every line as changed."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def new_local_kink_id() -> str:
    """Id for a custom kink that doesn't exist on F-list yet.

    The `local:` prefix is load-bearing: deleting such a kink removes
    it outright, while deleting one F-list knows about leaves a
    tombstone so the exporter removes it from the profile.
    """
    return f"local:{uuid.uuid4()}"


# --------------------------------------------------------------------
# The edit transaction
# --------------------------------------------------------------------


def edit(
    character_id: str,
    mutate: Callable[[dict[str, Any]], EditResult | None],
) -> EditResult:
    """Read the Workbench, apply `mutate`, write it back under its etag.

    `mutate` changes the payload in place and returns an `EditResult`
    carrying the paths it touched (its `etag` is filled in here). The
    read, the change and the write hold the character's lock, so a save
    from the app window waits for the edit and is then refused as stale
    if it read the Workbench before, rather than either one being lost.
    """
    with archive_registry.character_lock(character_id):
        bench = archive_workbench.read_workbench(character_id)
        if bench is None:
            raise PayloadError("the Workbench has no payload on disk")
        payload = bench.payload

        result = mutate(payload) or EditResult(etag="")
        _finalise(payload, result.changed)

        result.etag = archive_workbench.write_workbench(
            character_id, payload, expected_etag=bench.etag
        )
        return result


def _finalise(payload: dict[str, Any], changed: Iterable[str]) -> None:
    """Fold the touched paths into `_overlay` and tidy the payload."""
    overlay = payload.get("_overlay")
    if not isinstance(overlay, list):
        overlay = []
    seen = {p for p in overlay if isinstance(p, str)}
    for path in changed:
        if path not in seen:
            overlay.append(path)
            seen.add(path)
    payload["_overlay"] = [p for p in overlay if isinstance(p, str)]

    # F-list sends `kinks: []` for a character with none set. Setting a
    # key on that would produce a list carrying a named property.
    if isinstance(payload.get("kinks"), list):
        payload["kinks"] = {}


def drop_overlay(payload: dict[str, Any], prefix: str) -> None:
    """Remove overlay entries for a path and everything under it.

    Used when a custom kink is deleted outright: leaving
    `custom_kinks.local:x.name` in the overlay would resurrect the id
    as an empty stub on the next reset.
    """
    overlay = payload.get("_overlay")
    if not isinstance(overlay, list):
        return
    payload["_overlay"] = [
        p
        for p in overlay
        if isinstance(p, str) and p != prefix and not p.startswith(prefix + ".")
    ]


# --------------------------------------------------------------------
# Field-level operations
# --------------------------------------------------------------------


def container(payload: dict[str, Any], key: str) -> dict[str, Any]:
    """A dict container from the payload, created if absent.

    Coerces a list to a dict — see the `kinks: []` note above.
    """
    current = payload.get(key)
    if not isinstance(current, dict):
        current = {}
        payload[key] = current
    return current


def set_description(payload: dict[str, Any], text: str) -> None:
    char = container(payload, "character")
    char["description"] = normalise_newlines(str(text))


def get_description(payload: dict[str, Any]) -> str:
    char = payload.get("character")
    if not isinstance(char, dict):
        return ""
    return str(char.get("description") or "")


def set_infotag(payload: dict[str, Any], field_id: str, value: str) -> str:
    """Store a profile field. Returns the overlay path."""
    tags = container(payload, "infotags")
    tags[str(field_id)] = value
    return f"infotags.{field_id}"


def clear_infotag(payload: dict[str, Any], field_id: str) -> tuple[str, bool]:
    """Remove a profile field entirely. Returns (overlay path, existed).

    The key is deleted rather than set to `""` — an empty string is a
    value F-list publishes, which is not what "clear this" means.
    """
    tags = container(payload, "infotags")
    existed = str(field_id) in tags
    tags.pop(str(field_id), None)
    return f"infotags.{field_id}", existed


def set_kink(payload: dict[str, Any], kink_id: str, choice: str) -> str:
    """Set or unset a standard kink. `undecided` removes the entry —
    that is how F-list represents "no opinion"."""
    kinks = container(payload, "kinks")
    key = str(kink_id)
    if choice == "undecided":
        kinks.pop(key, None)
    else:
        kinks[key] = choice
    return f"kinks.{key}"


# --------------------------------------------------------------------
# Custom kinks
# --------------------------------------------------------------------


def custom_kink_order(payload: dict[str, Any]) -> list[str]:
    """The display order, defaulting to dict insertion order."""
    order = payload.get("_custom_kinks_order")
    kinks = container(payload, "custom_kinks")
    if isinstance(order, list):
        known = [k for k in order if isinstance(k, str) and k in kinks]
        # Anything added without touching the order list still has to
        # appear, or it would silently vanish from the profile.
        known.extend(k for k in kinks if k not in known)
        return known
    return list(kinks)


def add_custom_kink(
    payload: dict[str, Any], name: str, description: str, choice: str
) -> tuple[str, list[str]]:
    """Append a custom kink. Returns (id, overlay paths)."""
    kink_id = new_local_kink_id()
    kinks = container(payload, "custom_kinks")
    kinks[kink_id] = {
        "name": name,
        "description": description,
        "choice": choice,
        "children": [],
    }
    order = custom_kink_order(payload)
    if kink_id not in order:
        order.append(kink_id)
    payload["_custom_kinks_order"] = order
    return kink_id, [
        CUSTOM_KINK_ORDER_PATH,
        f"custom_kinks.{kink_id}.name",
        f"custom_kinks.{kink_id}.description",
        f"custom_kinks.{kink_id}.choice",
    ]


def update_custom_kink(
    payload: dict[str, Any], kink_id: str, **fields: Any
) -> list[str]:
    """Change name / description / choice on an existing custom kink."""
    kinks = container(payload, "custom_kinks")
    entry = kinks.get(kink_id)
    if not isinstance(entry, dict):
        raise PayloadError(f"no custom kink with id {kink_id!r}")
    touched: list[str] = []
    for key, value in fields.items():
        if value is None:
            continue
        entry[key] = value
        touched.append(f"custom_kinks.{kink_id}.{key}")
    return touched


def delete_custom_kink(payload: dict[str, Any], kink_id: str) -> tuple[str, list[str]]:
    """Remove a custom kink. Returns (how, overlay paths).

    `how` is "tombstoned" for a kink F-list knows about — the entry
    stays with `_deleted: true` so the exporter removes it from the
    profile — or "dropped" for a `local:` one that was never uploaded
    and can simply go.
    """
    kinks = container(payload, "custom_kinks")
    if kink_id not in kinks:
        raise PayloadError(f"no custom kink with id {kink_id!r}")

    order = custom_kink_order(payload)
    if kink_id.startswith("local:"):
        del kinks[kink_id]
        payload["_custom_kinks_order"] = [k for k in order if k != kink_id]
        drop_overlay(payload, f"custom_kinks.{kink_id}")
        return "dropped", [CUSTOM_KINK_ORDER_PATH]

    entry = kinks[kink_id]
    if not isinstance(entry, dict):
        entry = {}
        kinks[kink_id] = entry
    entry["_deleted"] = True
    payload["_custom_kinks_order"] = order
    return "tombstoned", [f"custom_kinks.{kink_id}._deleted"]


def put_back_custom_kink(payload: dict[str, Any], kink_id: str) -> list[str]:
    """Undo a tombstone. A dropped `local:` kink cannot be put back —
    nothing was kept."""
    kinks = container(payload, "custom_kinks")
    entry = kinks.get(kink_id)
    if not isinstance(entry, dict):
        raise PayloadError(
            f"no custom kink with id {kink_id!r}. A deleted local kink is "
            "gone for good; add it again."
        )
    if not entry.pop("_deleted", None):
        raise PayloadError(f"custom kink {kink_id!r} is not deleted")
    drop_overlay(payload, f"custom_kinks.{kink_id}._deleted")
    return [f"custom_kinks.{kink_id}.choice"]


def reorder_custom_kinks(payload: dict[str, Any], ids: list[str]) -> list[str]:
    """Set the display order. Every live kink must appear exactly once."""
    kinks = container(payload, "custom_kinks")
    live = {k for k, v in kinks.items() if not (isinstance(v, dict) and v.get("_deleted"))}
    given = list(ids)
    if len(set(given)) != len(given):
        raise PayloadError("the order contains a duplicate id")
    unknown = [k for k in given if k not in kinks]
    if unknown:
        raise PayloadError(f"unknown custom kink id(s): {', '.join(unknown)}")
    missing = live - set(given)
    if missing:
        raise PayloadError(
            "the order must list every custom kink; missing: "
            + ", ".join(sorted(missing))
        )
    # Tombstoned entries keep their place at the end so restoring one
    # doesn't drop it into an arbitrary slot.
    tail = [k for k in custom_kink_order(payload) if k not in given]
    payload["_custom_kinks_order"] = given + tail
    return [CUSTOM_KINK_ORDER_PATH]


# --------------------------------------------------------------------
# Gallery
# --------------------------------------------------------------------


def gallery(payload: dict[str, Any]) -> list[dict[str, Any]]:
    """The gallery rows, sorted by `sort_order`. Each names its Gallery
    tab (`gallery_id`, None without tabs) unless the tabs are unknown."""
    tabs = gallery_tabs.tabs_of(payload)
    raw = payload.get("images")
    if not isinstance(raw, list):
        return []
    rows: list[dict[str, Any]] = []
    for index, entry in enumerate(raw):
        if not isinstance(entry, dict):
            continue
        image_id = entry.get("image_id") or entry.get("id")
        if image_id is None:
            continue
        order = entry.get("sort_order")
        try:
            order_int = int(order)
        except (TypeError, ValueError):
            order_int = index
        rows.append(
            {
                "image_id": str(image_id),
                "description": str(entry.get("description") or ""),
                "sort_order": order_int,
                "gallery_id": entry.get("gallery_id"),
            }
        )
    rows.sort(key=lambda r: r["sort_order"])
    if tabs is None:
        for row in rows:
            del row["gallery_id"]
        return rows
    return gallery_tabs.arrange(rows, tabs)


def set_gallery(payload: dict[str, Any], rows: list[dict[str, Any]]) -> list[str]:
    """Replace the gallery, renumbering `sort_order` to 0..n-1.

    F-list renders by `sort_order`, so a gap or a duplicate silently
    reorders the profile. Rows are given in their wanted order; with
    Gallery tabs they end up tab by tab, and one that names no tab goes
    into the first.
    """
    payload["images"] = gallery_tabs.arrange(
        [
            {
                "image_id": str(row["image_id"]),
                "description": str(row.get("description") or ""),
                "sort_order": index,
                "gallery_id": row.get("gallery_id"),
            }
            for index, row in enumerate(rows)
        ],
        gallery_tabs.tabs_of(payload),
    )
    return [IMAGES_PATH]


# --------------------------------------------------------------------
# Gallery tabs
# --------------------------------------------------------------------


def _tab_name(name: str) -> str:
    cleaned = str(name).strip()
    if not 1 <= len(cleaned) <= gallery_tabs.MAX_NAME_LENGTH:
        raise PayloadError(
            f"a Gallery tab's name has 1 to {gallery_tabs.MAX_NAME_LENGTH} characters"
        )
    return cleaned


def _known_tab(tabs: list[dict[str, str]] | None, tab_id: str) -> dict[str, str]:
    for tab in tabs or []:
        if tab["gallery_id"] == str(tab_id):
            return tab
    raise PayloadError(
        f"there is no Gallery tab {tab_id!r}. list_images shows the tabs."
    )


def set_tabs(
    payload: dict[str, Any],
    wanted: list[tuple[str | None, str]],
    move_to: str | None = None,
) -> list[str]:
    """Make the gallery's tabs these `(gallery_id, name)`, in this order.
    One without an id is new; a tab left out is deleted, never its images:
    they go to the end of the tab `move_to` names (by id, or by name for a
    new one), which has to be given when a deleted tab holds any. In a
    gallery that had no tabs the images go to `move_to` or else stay
    together in a tab "Gallery", put first unless it is listed, as on
    F-list. An empty list leaves the gallery without tabs."""
    if len(wanted) > gallery_tabs.MAX_TABS:
        raise PayloadError(f"a gallery has at most {gallery_tabs.MAX_TABS} Gallery tabs")
    had = gallery_tabs.tabs_of(payload)
    tabs: list[dict[str, str]] = []
    for tab_id, name in wanted:
        if tab_id is None:
            tab_id = gallery_tabs.new_tab_id()
        else:
            tab_id = _known_tab(had, tab_id)["gallery_id"]
            if any(t["gallery_id"] == tab_id for t in tabs):
                raise PayloadError(f"the Gallery tab {tab_id!r} is listed twice")
        tabs.append({"gallery_id": tab_id, "name": _tab_name(name)})

    rows = gallery(payload)
    if tabs and rows and not had and move_to is None:
        move_to = gallery_tabs.FIRST_TAB
        if not any(t["name"] == move_to for t in tabs):
            if len(tabs) >= gallery_tabs.MAX_TABS:
                raise PayloadError(
                    f"with a tab {move_to!r} for the images there are that is more than "
                    f"{gallery_tabs.MAX_TABS} Gallery tabs. Say with move_images_to "
                    "which of the listed tabs takes them."
                )
            tabs.insert(0, {"gallery_id": gallery_tabs.new_tab_id(), "name": move_to})
    kept = {t["gallery_id"] for t in tabs}
    homeless = [r for r in rows if r.get("gallery_id") not in kept]
    if tabs and homeless:
        target = next(
            (t for t in tabs if move_to is not None and t["gallery_id"] == str(move_to)),
            None,
        ) or next((t for t in tabs if t["name"] == move_to), None)
        if target is None:
            raise PayloadError(
                f"{len(homeless)} images need one of the listed tabs. "
                "Say with move_images_to which of the listed tabs takes them, "
                "by gallery_id or, for a new one, by name."
            )
        rows = [r for r in rows if r.get("gallery_id") in kept]
        rows += [{**r, "gallery_id": target["gallery_id"]} for r in homeless]
    payload[gallery_tabs.GALLERIES] = tabs
    set_gallery(payload, rows)
    return [GALLERIES_PATH, IMAGES_PATH]


def move_to_tab(
    payload: dict[str, Any], image_ids: list[str], tab_id: str
) -> list[str]:
    """Move gallery images to the end of a Gallery tab, in the order
    given."""
    target = _known_tab(gallery_tabs.tabs_of(payload), tab_id)["gallery_id"]
    wanted = list(dict.fromkeys(str(i) for i in image_ids))
    by_id = {r["image_id"]: r for r in gallery(payload)}
    unknown = [i for i in wanted if i not in by_id]
    if unknown:
        raise PayloadError(f"not on this profile: {', '.join(unknown)}")
    rows = [r for i, r in by_id.items() if i not in set(wanted)]
    rows += [{**by_id[i], "gallery_id": target} for i in wanted]
    return set_gallery(payload, rows)


# --------------------------------------------------------------------
# Profile settings
# --------------------------------------------------------------------


def set_profile_settings(payload: dict[str, Any], values: dict[str, Any]) -> list[str]:
    settings = container(payload, "settings")
    touched: list[str] = []
    for key, value in values.items():
        if value is None:
            continue
        if key not in PROFILE_SETTINGS:
            raise PayloadError(
                f"unknown profile setting {key!r}; allowed: "
                + ", ".join(sorted(PROFILE_SETTINGS))
            )
        settings[key] = bool(value)
        touched.append(f"settings.{key}")
    if not touched:
        raise PayloadError("no settings given")
    return touched

