"""Characters, their Workbench and Live, and descriptions (design §3.2–3.4).

Addressing note that runs through all of these: `character` takes a
name or an id. A read that can look at either copy takes `source`:
`"workbench"` (the default) for the character's Workbench, or `"live"`
for the read-only profile last pulled from F-list; nothing else is
accepted. Results do not name the copy back; `read_only` is true for
Live.
"""

from __future__ import annotations

from typing import Any

import archive_backups
import archive_images
import eicons
import gallery_tabs
import archive_registry

from ._context import (
    LIVE,
    WORKBENCH,
    ToolError,
    load_payload,
    page,
    resolve_character,
    resolve_workbench_or_live,
    validation_failed,
)
from ._registry import NO_PUSH_NOTE, TAG_CHARACTER, TAG_CORE, tool

#: The most rows one call of a list tool returns; `offset` pages on.
MAX_CHARACTERS = 100
MAX_PROFILE_FIELDS = 100
MAX_KINKS = 100
MAX_BACKUPS = 50
#: Lower than the rest: a pool image is read from disk for its hash and
#: size, and each row says a lot.
MAX_IMAGES = 50
MAX_EICONS = 100
#: Names are short, but a common word finds thousands.
DEFAULT_EICONS = 40


@tool(tags=(TAG_CORE, TAG_CHARACTER), title="List characters", read_only=True)
def list_characters(
    include_log_only: bool = True, limit: int = MAX_CHARACTERS, offset: int = 0
) -> dict[str, Any]:
    """Every character the app has locally.

    Characters with a local archive can be edited; ones that only
    appear in the F-Chat logs can be read about but have no profile
    stored yet (pull_character fixes that). `is_local` marks a Local
    character: it exists only in the app, so it has a Workbench but no
    Live, no Pull and no Logs.
    """
    import flist_api
    from logs import LogDirError
    from logs import list_characters as list_log_characters

    archived = archive_registry.list_archived_characters()
    rows: list[dict[str, Any]] = []
    for row in archived:
        cid = str(row.get("id") or "")
        rows.append(
            {
                "name": row.get("name"),
                "id": cid,
                "has_archive": True,
                "is_local": bool(row.get("is_local")),
                "last_pulled_at": row.get("last_pulled_at"),
                "backup_count": row.get("backup_count"),
            }
        )

    known = {str(r["name"]).lower() for r in rows if r.get("name") and not r["is_local"]}
    if include_log_only:
        try:
            for char in list_log_characters():
                if char.name.lower() not in known:
                    rows.append(
                        {
                            "name": char.name,
                            "id": None,
                            "has_archive": False,
                            "note": "only seen in F-Chat logs; no profile pulled yet",
                        }
                    )
        except LogDirError:
            pass

    account = flist_api.ticket_store().characters()
    on_account = {str(c.get("name", "")).lower() for c in (account or [])}
    for row in rows:
        if row.get("name"):
            row["on_account"] = (
                not row.get("is_local") and str(row["name"]).lower() in on_account
            )

    rows.sort(key=lambda r: str(r.get("name") or "").lower())
    rows, paged = page(rows, offset=offset, limit=limit, cap=MAX_CHARACTERS)
    return {"characters": rows, "page": paged}


#: What `get_workbench` can be asked for. Descriptions are excluded by
#: default because a single one can run to 30 KB.
SECTIONS = ("summary", "infotags", "kinks", "custom_kinks", "images", "settings")


@tool(tags=TAG_CHARACTER, title="Read the Workbench", read_only=True)
async def get_workbench(
    character: str,
    source: str = WORKBENCH,
    include: list[str] | None = None,
) -> dict[str, Any]:
    """The Workbench's contents, by section; source="live" reads Live
    instead, the profile as last pulled from F-list.

    `include` picks from summary, infotags, kinks, custom_kinks, images
    and settings; the default is summary only. Live's summary says when
    it was pulled (`fetched_at`). The description is not in here at any
    setting — use get_description, which can page through it.
    """
    target = resolve_character(character)
    resolved = resolve_workbench_or_live(target, source)
    payload = load_payload(resolved)
    sections = [s.strip().lower() for s in (include or ["summary"])]
    unknown = [s for s in sections if s not in SECTIONS]
    if unknown:
        raise ToolError(
            "validation_failed",
            f"unknown section(s): {', '.join(unknown)}",
            allowed=list(SECTIONS),
        )

    from services import mapping as mapping_service
    from services import payload_ops

    catalogue = await mapping_service.catalogue()

    char = payload.get("character") if isinstance(payload.get("character"), dict) else {}
    infotags = payload.get("infotags") or {}
    kinks = payload.get("kinks") or {}
    custom_kinks = payload.get("custom_kinks") or {}
    images = payload.get("images") or []

    out: dict[str, Any] = {
        "character": target.name,
        "id": target.id,
        "read_only": resolved.is_live,
    }

    if "summary" in sections:
        out["summary"] = {
            "custom_title": (char or {}).get("custom_title"),
            "description_length": len((char or {}).get("description") or ""),
            "profile_fields_set": len(infotags),
            "kinks_set": len(kinks),
            "custom_kinks": sum(
                1
                for v in custom_kinks.values()
                if isinstance(v, dict) and not v.get("_deleted")
            ),
            "images": len(images),
            "edited_paths": len(payload.get("_overlay") or []),
        }
        if resolved.is_live:
            out["summary"]["fetched_at"] = payload.get("fetched_at")

    if "infotags" in sections:
        out["profile_fields"] = [
            _describe_infotag(catalogue, str(key), value)
            for key, value in sorted(infotags.items())
        ]

    if "kinks" in sections:
        out["kinks"] = [
            {
                "kink": catalogue.kinks.get(str(k), f"kink#{k}"),
                "id": str(k),
                "choice": str(v),
            }
            for k, v in sorted(kinks.items())
        ]

    if "custom_kinks" in sections:
        out["custom_kinks"] = [
            {
                "id": str(key),
                "name": entry.get("name"),
                "description": entry.get("description"),
                "choice": entry.get("choice"),
            }
            for key, entry in custom_kinks.items()
            if isinstance(entry, dict) and not entry.get("_deleted")
        ]

    if "images" in sections:
        out["images"] = [
            {
                "image_id": row.get("image_id"),
                "description": row.get("description"),
                "sort_order": row.get("sort_order"),
                **({"gallery_id": row["gallery_id"]} if "gallery_id" in row else {}),
            }
            for row in payload_ops.gallery(payload)
        ]
        out["gallery_tabs"] = gallery_tabs.tabs_of(payload)

    if "settings" in sections:
        out["settings"] = payload.get("settings") or {}

    return out


def _describe_infotag(catalogue, key: str, value: Any) -> dict[str, Any]:  # noqa: ANN001
    field_def = catalogue.resolve_field(key)
    if field_def is None:
        return {
            "id": key,
            "label": f"info_{key}",
            "value": value,
            "note": "not in the mapping list",
        }
    return field_def.to_dict(value=value)


@tool(tags=TAG_CHARACTER, title="Read the description", read_only=True)
def get_description(
    character: str,
    source: str = WORKBENCH,
    offset: int = 0,
    length: int | None = None,
) -> dict[str, Any]:
    """The profile description, in F-list BBCode.

    Descriptions run long; `offset` and `length` page through one.
    Reads the Workbench; pass source="live" to read what is currently
    published.
    """
    target = resolve_character(character)
    resolved = resolve_workbench_or_live(target, source)
    payload = load_payload(resolved)
    char = payload.get("character") if isinstance(payload.get("character"), dict) else {}
    text = (char or {}).get("description") or ""

    start = max(0, int(offset))
    end = len(text) if length is None else min(len(text), start + max(0, int(length)))
    slice_ = text[start:end]
    return {
        "character": target.name,
        "read_only": resolved.is_live,
        "total_length": len(text),
        "offset": start,
        "returned_length": len(slice_),
        "has_more": end < len(text),
        "description": slice_,
    }


@tool(tags=TAG_CHARACTER, title="Profile fields", read_only=True)
async def list_profile_fields(
    character: str,
    source: str = WORKBENCH,
    group: str | None = None,
    only_set: bool = False,
    query: str | None = None,
    limit: int = MAX_PROFILE_FIELDS,
    offset: int = 0,
) -> dict[str, Any]:
    """The structured profile fields — species, height, orientation and
    the rest — with each field's type, allowed options and current value.

    Every field F-list offers is listed, so this is also how to find out
    what *can* be set. `only_set=true` narrows to fields that have a
    value; `group` and `query` filter by category and by name.
    """
    target = resolve_character(character)
    resolved = resolve_workbench_or_live(target, source)
    payload = load_payload(resolved)
    values = payload.get("infotags") or {}

    from services import mapping as mapping_service

    catalogue = await mapping_service.catalogue()
    if catalogue.is_empty:
        raise ToolError(
            "mapping_unavailable",
            "F-list's field catalogue isn't cached yet and couldn't be "
            "fetched. Field names and options are unknown until it is.",
        )

    needle = (query or "").strip().lower()
    group_needle = (group or "").strip().lower()

    rows: list[dict[str, Any]] = []
    for field_def in catalogue.fields:
        value = values.get(field_def.id)
        if only_set and value is None:
            continue
        if group_needle and (field_def.group or "").lower() != group_needle:
            continue
        if needle and needle not in field_def.label.lower():
            continue
        rows.append(field_def.to_dict(value=value))

    # Fields the user set that F-list no longer describes. Worth
    # surfacing: they are still in the payload and will be uploaded.
    unknown = [
        {"id": str(k), "value": v, "note": "not in the mapping list"}
        for k, v in values.items()
        if catalogue.field_by_id(str(k)) is None
    ]

    rows, paged = page(rows, offset=offset, limit=limit, cap=MAX_PROFILE_FIELDS)
    return {
        "character": target.name,
        "read_only": resolved.is_live,
        "fields": rows,
        "page": paged,
        "unknown_fields": unknown,
        "groups": sorted({f.group for f in catalogue.fields if f.group}),
    }


@tool(tags=TAG_CHARACTER, title="Kinks", read_only=True)
async def list_kinks(
    character: str,
    source: str = WORKBENCH,
    choice: str | None = None,
    query: str | None = None,
    include_unset: bool = False,
    limit: int = MAX_KINKS,
    offset: int = 0,
) -> dict[str, Any]:
    """The character's kink choices, by name.

    Shows only kinks that have a choice unless `include_unset=true`,
    which lists F-list's whole catalogue (~560 entries). `choice`
    filters to fave / yes / maybe / no. Custom kinks are included
    separately — they are free text the user wrote.
    """
    target = resolve_character(character)
    resolved = resolve_workbench_or_live(target, source)
    payload = load_payload(resolved)
    chosen = payload.get("kinks") or {}

    from services import mapping as mapping_service

    catalogue = await mapping_service.catalogue()
    wanted = (choice or "").strip().lower()
    needle = (query or "").strip().lower()

    rows: list[dict[str, Any]] = []
    ids = catalogue.kinks.keys() if include_unset else chosen.keys()
    for kink_id in ids:
        key = str(kink_id)
        value = chosen.get(key)
        if wanted and str(value or "").lower() != wanted:
            continue
        name = catalogue.kinks.get(key, f"kink#{key}")
        if needle and needle not in name.lower():
            continue
        group_id = catalogue.kink_group_of.get(key)
        rows.append(
            {
                "kink": name,
                "id": key,
                "choice": value or "undecided",
                "group": catalogue.kink_groups.get(group_id or "", group_id),
            }
        )
    rows.sort(key=lambda r: (str(r["group"] or ""), str(r["kink"]).lower()))
    rows, paged = page(rows, offset=offset, limit=limit, cap=MAX_KINKS)

    custom = [
        {
            "id": str(key),
            "name": entry.get("name"),
            "description": entry.get("description"),
            "choice": entry.get("choice"),
        }
        for key, entry in (payload.get("custom_kinks") or {}).items()
        if isinstance(entry, dict) and not entry.get("_deleted")
    ]

    return {
        "character": target.name,
        "read_only": resolved.is_live,
        "kinks": rows,
        "page": paged,
        "custom_kinks": custom,
        "counts": _choice_counts(chosen),
    }


def _choice_counts(chosen: dict[str, Any]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for value in chosen.values():
        key = str(value or "undecided")
        counts[key] = counts.get(key, 0) + 1
    return counts


@tool(tags=(TAG_CORE, TAG_CHARACTER), title="F-list field catalogue", read_only=True)
async def get_mapping_list(section: str = "infotags") -> dict[str, Any]:
    """F-list's own catalogue of what a profile can contain.

    `section` is one of infotags, infotag_groups, kinks, kink_groups or
    listitems. Mostly useful for looking up what a field or kink is
    called before setting it — list_profile_fields and list_kinks
    already resolve names for a specific character.
    """
    allowed = ("infotags", "infotag_groups", "kinks", "kink_groups", "listitems")
    wanted = (section or "").strip().lower()
    if wanted not in allowed:
        raise ToolError(
            "validation_failed",
            f"unknown section {section!r}",
            allowed=list(allowed),
        )
    from services import mapping as mapping_service

    payload = await mapping_service.raw()
    return {"section": wanted, "entries": payload.get(wanted) or []}


@tool(tags=(TAG_CORE, TAG_CHARACTER), title="BBCode reference", read_only=True)
def get_bbcode_reference() -> dict[str, Any]:
    """F-list's BBCode dialect — the markup a profile description uses.

    Worth reading before writing or editing a description: F-list's
    dialect is not the same as any other forum's, and unsupported tags
    are rendered as literal text on the profile.
    """
    return {
        "tags": _BBCODE_TAGS,
        "notes": [
            "F-list has no [img] tag. Images are attached to the profile "
            "as gallery entries, or referenced with [eicon].",
            "[icon]name[/icon] renders a character's avatar and links to "
            "their profile. [eicon]name[/eicon] renders an uploaded "
            "eicon — no link.",
            "Unsupported tags are shown literally, brackets and all.",
            "Newlines are preserved; there is no paragraph tag.",
            "Close every tag you open, in the reverse order you opened "
            "them: [color=green][b]x[/b][/color], not "
            "[color=green][b]x[/color][/b]. F-list shows a tag left open "
            "or closed out of order as plain text, everything inside it "
            "included, so a description write with one is refused.",
            "Nesting is not free: F-list's own parser refuses [color] "
            "inside a size tag and answers 'The [color] tag is not "
            "allowed here'. Put the colour outermost — "
            "[color=cyan][big][b]Name[/b][/big][/color], not "
            "[big][b][color=cyan]Name[/color][/b][/big]. A description "
            "write that breaks this is refused too, naming the tag.",
        ],
        "note": NO_PUSH_NOTE,
    }


_BBCODE_TAGS: list[dict[str, str]] = [
    {"tag": "[b]…[/b]", "does": "bold"},
    {"tag": "[i]…[/i]", "does": "italic"},
    {"tag": "[u]…[/u]", "does": "underline"},
    {"tag": "[s]…[/s]", "does": "strikethrough"},
    {"tag": "[sub]…[/sub]", "does": "subscript"},
    {"tag": "[sup]…[/sup]", "does": "superscript"},
    {"tag": "[big]…[/big]", "does": "larger text"},
    {"tag": "[small]…[/small]", "does": "smaller text"},
    {
        "tag": "[color=name]…[/color]",
        "does": "coloured text; F-list accepts a fixed palette of names "
        "(red, orange, yellow, green, cyan, blue, purple, pink, black, "
        "brown, white, gray) — not hex codes",
    },
    {"tag": "[heading]…[/heading]", "does": "section heading"},
    {"tag": "[center]…[/center]", "does": "centred block"},
    {"tag": "[quote]…[/quote]", "does": "quoted block"},
    {"tag": "[hr]", "does": "horizontal rule; no closing tag"},
    {
        "tag": "[collapse=Title]…[/collapse]",
        "does": "collapsible section with a clickable title — the usual "
        "way to keep a long profile navigable",
    },
    {"tag": "[noparse]…[/noparse]", "does": "show BBCode literally"},
    {"tag": "[url=https://…]…[/url]", "does": "link"},
    {"tag": "[icon]Character Name[/icon]", "does": "avatar, links to that profile"},
    {"tag": "[eicon]name[/eicon]", "does": "uploaded eicon image"},
    {"tag": "[user]Character Name[/user]", "does": "plain link to a profile"},
]


@tool(tags=TAG_CHARACTER, title="Search eicons", read_only=True)
def search_eicons(
    query: str, limit: int = DEFAULT_EICONS, offset: int = 0
) -> dict[str, Any]:
    """Find eicons, F-list's small animated images, by a piece of their
    name: names starting with `query` first, then names holding it.
    Names are all there is to search, so try one short word at a time.
    An eicon goes into a description as [eicon]name[/eicon].
    """
    if not query.strip():
        raise validation_failed("query", "give a piece of an eicon's name")
    catalogue = eicons.store_snapshot()
    if not catalogue.records:
        raise ToolError(
            "eicons_unavailable",
            "The eicon catalogue is still loading; try again in a moment."
            if catalogue.status == "loading"
            else "The eicon catalogue could not be downloaded.",
        )
    names, paged = page(
        eicons.matches(query), offset=offset, limit=limit, cap=MAX_EICONS
    )
    return {"eicons": names, "page": paged}


@tool(tags=TAG_CHARACTER, title="Compare the Workbench with Live", read_only=True)
async def diff_workbench(
    character: str,
    source: str = WORKBENCH,
    against: str = LIVE,
) -> dict[str, Any]:
    """What differs between the Workbench and Live.

    Compares the Workbench against Live, what F-list shows, which
    answers "what would change if I uploaded this". Pass source="live"
    and against="workbench" to read the change the other way round.

    The description is summarised rather than diffed line by line;
    read both with get_description if the text itself matters.
    """
    target = resolve_character(character)
    left = resolve_workbench_or_live(target, source)
    right = resolve_workbench_or_live(target, against, param="against")
    if left.is_live == right.is_live:
        raise ToolError(
            "validation_failed",
            "both sides are the same version; nothing to compare",
        )

    from services import diff as diff_service
    from services import mapping as mapping_service

    catalogue = await mapping_service.catalogue()
    result = diff_service.compare(
        load_payload(right), load_payload(left), catalogue
    )
    return {
        "character": target.name,
        "from": right.name,
        "to": left.name,
        "changes": result.to_dict(),
        "note": (
            f"{left.name} matches {right.name} exactly."
            if result.is_empty
            else NO_PUSH_NOTE
        ),
    }


@tool(tags=TAG_CHARACTER, title="List backups", read_only=True)
def list_backups(
    character: str, limit: int = MAX_BACKUPS, offset: int = 0
) -> dict[str, Any]:
    """ZIP backups of a character, newest first.

    Each entry says what it holds, `source`: `live` or `workbench`
    (`unknown` for older Backups), and why it was made, `occasion`:
    `manual`, `before-upload`, `before-restore`, `before-replace`, `before-load`,
    `migration` or `backup-all` (null for older Backups).

    Backups include images and the avatar. load_backup_into_workbench
    restores one into the Workbench.
    """
    target = resolve_character(character)
    backups, paged = page(
        archive_backups.list_zip_backups(target.id),
        offset=offset,
        limit=limit,
        cap=MAX_BACKUPS,
    )
    return {"character": target.name, "backups": backups, "page": paged}


@tool(tags=TAG_CHARACTER, title="List images", read_only=True)
def list_images(
    character: str,
    source: str = WORKBENCH,
    limit: int = MAX_IMAGES,
    offset: int = 0,
) -> dict[str, Any]:
    """The character's gallery, plus any images on disk that are not
    currently on the profile.

    `sort_order` is the position on the profile page, counting from 0.
    `gallery_tabs` lists the Gallery tabs in order and each image's
    `gallery_id` names its tab: an empty list means the gallery has no
    tabs, null that they are unknown until the next pull.
    Each `not_on_profile` entry also carries `width`, `height`, `sha256`,
    `source_name` (the file name it was imported under, when known) and
    `referenced_by`: whether the Workbench's gallery and Live use it,
    how many Backups hold it (each with its own copy of the file), and
    whether the older copies from before the upgrade name it
    (`migration_backup`; that Backup holds no image files).

    Pages run through the gallery first, then the rest.
    """
    from services import image_import, payload_ops

    target = resolve_character(character)
    resolved = resolve_workbench_or_live(target, source)
    payload = load_payload(resolved)

    gallery = [
        {
            "image_id": str(row.get("image_id")),
            "description": row.get("description") or "",
            "sort_order": row.get("sort_order"),
            **({"gallery_id": row["gallery_id"]} if "gallery_id" in row else {}),
            "on_profile": True,
        }
        for row in payload_ops.gallery(payload)
    ]
    on_profile = {row["image_id"] for row in gallery}
    rest = [
        row
        for row in archive_images.list_character_images(target.id)
        if _image_id(row) and _image_id(row) not in on_profile
    ]
    # One page over both lists; only the pool rows on it are read from
    # disk.
    window, paged = page(gallery + rest, offset=offset, limit=limit, cap=MAX_IMAGES)

    meta = image_import.read_meta(target.id)
    refs = image_import.references(target.id)
    images_dir = archive_images.images_dir(target.id)
    pool = []
    for row in window:
        if row.get("on_profile"):
            continue
        image_id = _image_id(row)
        path = images_dir / f"{image_id}.{row.get('extension')}"
        try:
            sha = archive_images.file_sha256(path)
            width, height = image_import.dimensions(path)
        except OSError:
            sha, width, height = None, None, None
        ref = refs.get(image_id, {})
        pool.append(
            {
                "image_id": image_id,
                "extension": row.get("extension"),
                "bytes": row.get("bytes") or row.get("size"),
                "width": width,
                "height": height,
                "sha256": sha,
                "source_name": (meta.get(sha or "") or {}).get("source_name"),
                "referenced_by": {
                    "workbench": ref.get("workbench", False),
                    "live": ref.get("live", False),
                    "backups": ref.get("backups", 0),
                    "migration_backup": ref.get("migration_backup", False),
                },
                "on_profile": False,
            }
        )

    return {
        "character": target.name,
        "gallery_tabs": gallery_tabs.tabs_of(payload),
        "gallery": [row for row in window if row.get("on_profile")],
        "not_on_profile": pool,
        "page": paged,
    }


def _image_id(row: dict[str, Any]) -> str:
    return str(row.get("image_id") or row.get("id") or "")
