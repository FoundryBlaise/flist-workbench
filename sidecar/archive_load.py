"""Load: one character's Workbench copied into another's.

The whole profile goes over: description, title, infotags, kinks, custom
kinks, settings, images and Gallery tabs. The target keeps its name and
id, and its old Workbench as a Backup (ADR 0003). The source is only
read. A character Loaded into is never linked to its source.

What carries an id on F-list is matched to what the target already has,
so the Diff and an Upload see the same picture, custom kink or tab as
the same one: images by their bytes, custom kinks and tabs by name.
Everything else gets an id made here, as if it had been added by hand.
"""

from __future__ import annotations

import copy
import hashlib
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import archive_backups
import archive_images
import archive_live
import archive_registry
import archive_workbench
import backup_origin
import gallery_tabs
from refusals import ValidationFailed

#: The parts of a profile whose entries are edited one by one.
_FIELD_GROUPS = ("settings", "infotags", "kinks", "custom_kinks")


@dataclass(frozen=True)
class CharacterLoaded:
    """What a Load did. `images_missing` are the source's gallery rows
    whose file is not on disk; they are left out."""

    replaced: archive_backups.WorkbenchReplaced
    images_copied: int
    images_recognised: int
    images_missing: list[str]


def load_character(
    target_id: int | str, source_id: int | str, *, keep: bool = True
) -> CharacterLoaded:
    """Replace the target's Workbench with a copy of the source's.

    Raises `WorkbenchNotKept` when the target's Workbench cannot be saved
    as a Backup first; then nothing is replaced and the image files
    copied for it are taken away again. `keep=False` is for a character
    just made, whose Workbench is still empty.
    """
    target, source = str(target_id), str(source_id)
    if target == source:
        raise ValidationFailed("source", "a character cannot be loaded into itself")
    # Both locks, always in the same order: nothing else holds two.
    first, second = sorted((target, source))
    with archive_registry.character_lock(first), archive_registry.character_lock(second):
        # Never makes a Workbench for the source: it is not changed.
        wanted = archive_workbench.export_payload(source)
        if wanted is None:
            raise archive_live.no_live(
                source, "the character to load has no profile yet; pull it first"
            )
        # Asked before any file is copied, so a target that cannot take
        # the profile keeps an untouched Pool.
        current = archive_workbench.read_workbench(target, create=True)
        if current is None:
            raise archive_live.no_live(target, "no Live to make a Workbench from")
        written: list[Path] = []
        try:
            ids, copied, missing = _copy_images(source, target, wanted, written)
            _copy_inlines(source, target, written)
            payload = _payload_for(target, wanted, current.payload, ids)
            if keep:
                replaced = archive_backups.replace_workbench(
                    target, payload, occasion=backup_origin.BEFORE_LOAD
                )
            else:
                etag = archive_workbench.write_workbench(
                    target, payload, expected_etag=current.etag
                )
                replaced = archive_backups.WorkbenchReplaced(payload, etag, None)
        except BaseException:
            for path in written:
                path.unlink(missing_ok=True)
            raise
        return CharacterLoaded(
            replaced=replaced,
            images_copied=copied,
            images_recognised=len(set(ids.values())) - copied,
            images_missing=missing,
        )


def _files_by_id(folder: Path) -> dict[str, Path]:
    if not folder.is_dir():
        return {}
    found: dict[str, Path] = {}
    for entry in sorted(folder.iterdir()):
        match = archive_images._IMAGE_FILE_RE.fullmatch(entry.name)
        if match and entry.is_file():
            found[match.group(1)] = entry
    return found


def _copy_images(
    source: str, target: str, payload: dict[str, Any], written: list[Path]
) -> tuple[dict[str, str], int, list[str]]:
    """Copy the gallery's files into the target's images. Returns the
    source's ids -> the target's, how many files were new to it, and the
    ids without a file."""
    rows = payload.get("images")
    wanted = [str(r["image_id"]) for r in rows or [] if isinstance(r, dict) and r.get("image_id")]
    if not wanted:
        return {}, 0, []
    files = _files_by_id(archive_images.images_dir(source))
    held: dict[str, str] = {}
    for image_id, path in _files_by_id(archive_images.images_dir(target)).items():
        sha = archive_images.file_sha256(path)
        # A picture kept twice goes by the id F-list knows it under.
        if sha not in held or held[sha].startswith("local-"):
            held[sha] = image_id
    ids: dict[str, str] = {}
    copied = 0
    missing: list[str] = []
    for image_id in wanted:
        path = files.get(image_id)
        if path is None:
            missing.append(image_id)
            continue
        data = path.read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if sha in held:
            ids[image_id] = held[sha]
            continue
        new_id = f"local-{sha[:8]}"
        ext = path.suffix.lstrip(".").lower()
        written.append(archive_images.image_path(target, new_id, ext))
        archive_images.write_character_image(target, new_id, ext, data)
        ids[image_id] = held[sha] = new_id
        copied += 1
    return ids, copied, missing


def _copy_inlines(source: str, target: str, written: list[Path]) -> None:
    """Inline images are named by their bytes, so a name the target has
    is the same picture."""
    folder = archive_images.inlines_dir(source)
    if not folder.is_dir():
        return
    into = archive_images.inlines_dir(target)
    for path in sorted(folder.iterdir()):
        if path.is_file() and not (into / path.name).exists():
            into.mkdir(parents=True, exist_ok=True)
            written.append(into / path.name)
            shutil.copyfile(path, into / path.name)


def _payload_for(
    target: str,
    wanted: dict[str, Any],
    current: dict[str, Any],
    image_ids: dict[str, str],
) -> dict[str, Any]:
    """The source's payload as the target's Workbench."""
    out = copy.deepcopy(wanted)
    live = archive_live.read_live(target)
    published = archive_workbench._seed_payload_from_live(live) if live is not None else {}

    character = dict(current.get("character") or {})
    profile = out.get("character") or {}
    character["description"] = profile.get("description") or ""
    character["custom_title"] = profile.get("custom_title") or ""
    out["character"] = character

    _match_custom_kinks(out, published)

    rows: list[dict[str, Any]] = []
    placed: set[str] = set()
    for row in out.get("images") or []:
        image_id = image_ids.get(str(row.get("image_id"))) if isinstance(row, dict) else None
        if image_id is None or image_id in placed:
            continue
        placed.add(image_id)
        rows.append({**row, "image_id": image_id})
    out["images"] = rows
    _match_tabs(out, published, local=archive_registry.is_local(target))

    out["_overlay"] = _edited_paths(out, published)
    return out


def _match_custom_kinks(out: dict[str, Any], published: dict[str, Any]) -> None:
    def named(kinks: Any) -> list[tuple[str, dict[str, Any]]]:
        if not isinstance(kinks, dict):
            return []
        return [
            (str(key), kink)
            for key, kink in kinks.items()
            if isinstance(kink, dict) and not kink.get("_deleted")
        ]

    free = {str(k.get("name") or "").strip().lower(): key for key, k in named(published.get("custom_kinks"))}
    kinks = dict(named(out.get("custom_kinks")))
    order = [str(k) for k in out.get("_custom_kinks_order") or [] if str(k) in kinks]
    order += [key for key in kinks if key not in order]
    renamed: dict[str, dict[str, Any]] = {}
    for key in order:
        name = str(kinks[key].get("name") or "").strip().lower()
        renamed[free.pop(name, None) or f"local:{uuid.uuid4()}"] = kinks[key]
    out["custom_kinks"] = renamed
    out["_custom_kinks_order"] = list(renamed)


def _match_tabs(out: dict[str, Any], published: dict[str, Any], *, local: bool) -> None:
    tabs = gallery_tabs.tabs_of(out)
    if tabs is None:
        out.pop(gallery_tabs.GALLERIES, None)
        for row in out["images"]:
            row.pop("gallery_id", None)
        if local:
            # No Pull will ever say what they are, so there are none.
            out[gallery_tabs.GALLERIES] = []
        return
    # By name only: the source's ids are tabs of another gallery.
    pairs = gallery_tabs.match_tabs(
        [{**t, "gallery_id": f"source:{t['gallery_id']}"} for t in tabs],
        gallery_tabs.tabs_of(published) or [],
    )
    ids = {
        t["gallery_id"]: pairs.get(f"source:{t['gallery_id']}") or gallery_tabs.new_tab_id()
        for t in tabs
    }
    out[gallery_tabs.GALLERIES] = [{**t, "gallery_id": ids[t["gallery_id"]]} for t in tabs]
    for row in out["images"]:
        row["gallery_id"] = ids.get(str(row.get("gallery_id")))


def _edited_paths(out: dict[str, Any], published: dict[str, Any]) -> list[str]:
    """The paths in which the loaded profile differs from what the target
    has on F-list: all of them are the user's choice now, so a Pull must
    not report them as changed on F-list's side."""
    paths: list[str] = []
    before, after = published.get("character") or {}, out["character"]
    for key in ("description", "custom_title"):
        if (before.get(key) or "") != after[key]:
            paths.append(f"character.{key}")
    for group in _FIELD_GROUPS:
        old = published.get(group) if isinstance(published.get(group), dict) else {}
        new = out.get(group) if isinstance(out.get(group), dict) else {}
        for key in dict.fromkeys([*new, *old]):
            if old.get(key) == new.get(key):
                continue
            if group == "custom_kinks" and isinstance(new.get(key), dict):
                was = old.get(key) or {}
                paths += [
                    f"custom_kinks.{key}.{part}"
                    for part, value in new[key].items()
                    if was.get(part) != value
                ]
            else:
                paths.append(f"{group}.{key}")
    if list(published.get("custom_kinks") or {}) != out["_custom_kinks_order"]:
        paths.append("custom_kinks._order")
    if (published.get("images") or []) != out["images"]:
        paths.append("images")
    if gallery_tabs.tabs_of(published) != gallery_tabs.tabs_of(out):
        paths.append(gallery_tabs.GALLERIES)
    return paths
