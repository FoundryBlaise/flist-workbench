"""Upload: pairing with the browser extension and serving it what to upload.

State:
  - Accepted pairing token: persisted to `restore-state.json` in the
    user-data dir. Loaded on first call, then held in RAM. The file
    keeps its old name: renaming it would unpair every user.
  - Pending handshakes: RAM only, lost on sidecar restart (a stale
    handshake just times out client-side).
  - The Backup before an Upload ("back up first" option): a Backup like
    any other in the character's `backups/` directory, recorded as
    taken before an Upload.

The extension's routes stay under `/restore/` (routers/upload.py): the
released extension calls them, and only an extension release that
knows new paths can move them.

The pairing model is OBS-style: extension posts /restore/handshake,
sidecar generates a fresh token + handshake_id, returns both, marks
the handshake `pending`. Workbench renderer polls
/restore/handshake/pending, surfaces an Accept-this-extension modal,
calls /restore/handshake/accept|reject. Extension polls
/restore/handshake-status to learn the outcome.
"""

from __future__ import annotations

import io
import json
import secrets
import tempfile
import threading
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import archive_backups
import archive_images
import archive_live
import archive_registry
import archive_workbench
import atomic_write
import backup_origin
import paths
import zip_serialise
from refusals import BackupHoldsNoProfile, BackupNotUploadable, Refusal

#: `backup-meta.json` kind of the Backup taken before an Upload.
PRE_UPLOAD_BACKUP_KIND = "pre_upload"

#: How the note of a Backup taken without its images begins. Backups an
#: earlier version took that way carry only this note, no mark.
IMAGES_NOT_PACKED_NOTE = "Full backup failed"


def _upload_refused(character_id: str, filename: str) -> Refusal | None:
    """The refusal a Backup meets as an Upload source, or None when it
    can be one. One that holds no profile is refused as everywhere
    else. One taken without its image files lists no image in
    character.json, which an Upload reads as "remove every image"."""
    meta = archive_backups.zip_backup_meta(character_id, filename)
    if not backup_origin.holds_profile(meta):
        return BackupHoldsNoProfile(filename)
    note = meta.get("note")
    if meta.get("images_missing") or (
        meta.get("kind") == PRE_UPLOAD_BACKUP_KIND
        and isinstance(note, str)
        and note.startswith(IMAGES_NOT_PACKED_NOTE)
    ):
        return BackupNotUploadable(
            "This Backup was taken without its image files, so uploading it "
            "would remove every image from the profile. Load it into the "
            "Workbench instead, and upload the Workbench."
        )
    return None


def upload_refusal(character_id: str, filename: str) -> str | None:
    """Why a Backup must not be an Upload source, or None when it can
    be: the message fetching it for an Upload is refused with."""
    refused = _upload_refused(character_id, filename)
    return refused.message if refused is not None else None


_STATE_FILENAME = "restore-state.json"
_HANDSHAKE_TTL_SEC = 300  # five minutes; client polls every 1.5s


@dataclass
class _PendingHandshake:
    handshake_id: str
    token: str
    fingerprint: str
    created_at: float
    status: str = "pending"  # pending | accepted | rejected


@dataclass
class _State:
    accepted_token: str | None = None
    pending: dict[str, _PendingHandshake] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)


_STATE = _State()
_LOADED = False


def _state_path() -> Path:
    return paths.user_data_dir() / _STATE_FILENAME


def _load_if_needed() -> None:
    global _LOADED
    if _LOADED:
        return
    path = _state_path()
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            tok = data.get("accepted_token")
            if isinstance(tok, str) and tok:
                _STATE.accepted_token = tok
        except (OSError, ValueError):
            pass
    _LOADED = True


def _persist() -> None:
    atomic_write.write_json(
        _state_path(), {"accepted_token": _STATE.accepted_token}, indent=2
    )


def _prune_expired_handshakes() -> None:
    now = time.time()
    expired = [
        hid for hid, h in _STATE.pending.items()
        if now - h.created_at > _HANDSHAKE_TTL_SEC
    ]
    for hid in expired:
        del _STATE.pending[hid]


def _fingerprint(token: str) -> str:
    return f"WB-{token[:8]}...{token[-4:]}"


# ---- handshake API ----------------------------------------------------


def begin_handshake() -> dict[str, str]:
    """Mint a fresh token + handshake_id. Token is NOT yet authoritative;
    the renderer must call accept_handshake() first. Extension stores
    the token locally and polls handshake_status() until accepted."""
    _load_if_needed()
    with _STATE.lock:
        _prune_expired_handshakes()
        token = secrets.token_urlsafe(32)
        handshake_id = secrets.token_urlsafe(16)
        _STATE.pending[handshake_id] = _PendingHandshake(
            handshake_id=handshake_id,
            token=token,
            fingerprint=_fingerprint(token),
            created_at=time.time(),
        )
    return {"handshake_id": handshake_id, "token": token}


def handshake_status(handshake_id: str) -> dict[str, str]:
    _load_if_needed()
    with _STATE.lock:
        _prune_expired_handshakes()
        h = _STATE.pending.get(handshake_id)
        if h is None:
            return {"status": "expired"}
        return {"status": h.status}


def list_pending_handshakes() -> list[dict[str, Any]]:
    """For the Workbench renderer to surface the accept modal."""
    _load_if_needed()
    with _STATE.lock:
        _prune_expired_handshakes()
        return [
            {
                "handshake_id": h.handshake_id,
                "fingerprint": h.fingerprint,
                "created_at": h.created_at,
            }
            for h in _STATE.pending.values()
            if h.status == "pending"
        ]


def accept_handshake(handshake_id: str) -> dict[str, str]:
    _load_if_needed()
    with _STATE.lock:
        _prune_expired_handshakes()
        h = _STATE.pending.get(handshake_id)
        if h is None:
            return {"ok": False, "error": "expired_or_unknown"}
        h.status = "accepted"
        _STATE.accepted_token = h.token
        _persist()
        return {"ok": True}


def reject_handshake(handshake_id: str) -> dict[str, str]:
    _load_if_needed()
    with _STATE.lock:
        h = _STATE.pending.get(handshake_id)
        if h is None:
            return {"ok": False, "error": "expired_or_unknown"}
        h.status = "rejected"
        return {"ok": True}


def revoke_token() -> None:
    """Settings → Security → Rotate pairing token."""
    _load_if_needed()
    with _STATE.lock:
        _STATE.accepted_token = None
        _STATE.pending.clear()
        _persist()


def is_paired() -> bool:
    """Whether an accepted pairing token is stored. Settings → Security
    shows this; the token itself never leaves this module."""
    _load_if_needed()
    with _STATE.lock:
        return _STATE.accepted_token is not None


def auth_token_valid(token: str | None) -> bool:
    _load_if_needed()
    if not token:
        return False
    with _STATE.lock:
        return _STATE.accepted_token is not None and secrets.compare_digest(
            _STATE.accepted_token, token
        )


# ---- extension version ------------------------------------------------

# The version the paired extension last reported, RAM only. Workbench
# ships the extension as an unpacked folder that Chrome reads once per
# browser start, so after an app update the files on disk can be newer
# than what the browser is running. Comparing the two is the only way
# to tell the user to reload it.
_EXTENSION_SEEN: dict[str, Any] | None = None


def note_extension_version(version: str | None) -> None:
    """Record the version an authenticated request carried. Called only
    after the token checked out, so an arbitrary local page cannot
    plant a version."""
    global _EXTENSION_SEEN
    if not version:
        return
    _EXTENSION_SEEN = {"version": version[:32], "seen_at": time.time()}


def extension_seen() -> dict[str, Any]:
    return _EXTENSION_SEEN or {"version": None, "seen_at": None}


# ---- Upload sources --------------------------------------------------


def list_archived_characters() -> list[dict[str, Any]]:
    """Names of every character with an archive on disk. Lets the
    extension show a cross-character source picker — "edit Spielwiesending
    but load MainChar's Workbench."""
    root = archive_registry.root()
    if not root.exists():
        return []
    out: list[dict[str, Any]] = []
    for entry in root.iterdir():
        if not entry.is_dir():
            continue
        if archive_registry.is_local(entry.name):
            out.append({
                "name": archive_registry.character_name(entry.name) or entry.name,
                "character_id": entry.name,
            })
            continue
        live_path = entry / "live.json"
        if not live_path.exists():
            continue
        try:
            live = json.loads(live_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        name = live.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        out.append({
            "name": name,
            "character_id": entry.name,
        })
    out.sort(key=lambda r: r["name"].lower())
    return out


def _source_character_id(name: str) -> str | None:
    """The character an Upload source is asked of: unlike the character
    being edited on f-list.net, it can be a Local one."""
    character_id = character_id_for_name(name)
    if character_id is not None:
        return character_id
    for row in archive_registry.list_archived_characters():
        if row["is_local"] and archive_registry.same_character_name(row["name"], name):
            return str(row["id"])
    return None


def character_id_for_name(name: str) -> str | None:
    """Resolve F-list character name → local archive character_id by
    scanning live.json files. Returns None if no archive matches.

    live.json is the raw F-list API payload — name lives at the top
    level, not nested under "character". (zip_serialise wraps it under
    "character" for the userscript export shape; in-archive storage
    keeps the flat F-list shape.)
    """
    root = archive_registry.root()
    if not root.exists():
        return None
    for entry in root.iterdir():
        if not entry.is_dir():
            continue
        live_path = entry / "live.json"
        if not live_path.exists():
            continue
        try:
            payload = json.loads(live_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        char_name = payload.get("name")
        if isinstance(char_name, str) and archive_registry.same_character_name(
            char_name, name
        ):
            return entry.name
    return None


def list_upload_sources(character_name: str) -> list[dict[str, Any]]:
    """Everything the extension can push into the F-list form, its
    Upload sources:

    1. **The Workbench** — the character's one editable copy. This is
       what a user means when they say "put my changes up".
    2. **Backups**, newest first — full ZIP archives under `backups/`,
       including the ones taken before an Upload by
       `/restore/snapshot/fresh`.

    Live is not one: it already is what the site shows.

    Any archived character's sources can be listed, not only the one
    whose edit page is open: one profile can serve as the template for
    another.
    """
    character_id = _source_character_id(character_name)
    if character_id is None:
        return []

    out: list[dict[str, Any]] = []

    bench = _workbench(character_id)
    if bench is not None:
        images = bench.payload.get("images")
        image_count = len(images) if isinstance(images, list) else 0
        out.append({
            "id": WORKBENCH_SOURCE_ID,
            # Extension 0.1.1 finds the Workbench entry by this kind.
            "kind": "set",
            "label": "Workbench (your edits)",
            "created_at": _iso_from_unix(bench.updated_at),
            "image_count": image_count,
            "upload_refused": None,
        })

    for entry in archive_backups.list_zip_backups(character_id):
        filename = entry.get("filename") if isinstance(entry, dict) else None
        if not filename:
            continue
        # Surface the user-set name (from _names.json) and the backup
        # provenance sub-kind (manual_single / manual_bulk / scheduled /
        # import / pre_upload / unknown) so the extension's tab UI can
        # bucket backups the same way the in-app sidebar does. The
        # extension keeps the Backups taken before an Upload under their
        # own heading, which it calls "pre-restore".
        backup_kind = entry.get("kind") if isinstance(entry, dict) else None
        kind = "pre-restore" if backup_kind == PRE_UPLOAD_BACKUP_KIND else "backup"
        backup_name = entry.get("name") if isinstance(entry, dict) else None
        label = (
            entry.get("label")
            or backup_name
            or filename
        )
        created_at_raw = entry.get("created_at") or entry.get("mtime")
        created_at_iso = (
            _iso_from_unix(created_at_raw)
            if isinstance(created_at_raw, (int, float))
            else created_at_raw
        )
        out.append({
            "id": filename,
            "kind": kind,
            "label": label,
            "created_at": created_at_iso,
            "image_count": entry.get("image_count", 0),
            "backup_kind": backup_kind,
            "name": backup_name,
            # Listed, so the extension can say why it cannot be picked;
            # fetching it for an Upload is refused with the same reason.
            "upload_refused": upload_refusal(character_id, filename),
        })

    return out


#: The Workbench's id in the source list.
WORKBENCH_SOURCE_ID = "workbench"


@dataclass(frozen=True)
class _UploadableWorkbench:
    """The Workbench as the extension's source list needs it."""

    updated_at: float
    payload: dict[str, Any]


def _workbench(character_id: str) -> _UploadableWorkbench | None:
    """The character's Workbench, or None when it has none yet. Never
    creates one: listing or fetching what can be uploaded must not bring
    a Workbench into existence."""
    bench = archive_workbench.read_workbench(character_id)
    info = archive_workbench.workbench_info(character_id)
    if bench is None or info is None:
        return None
    return _UploadableWorkbench(updated_at=info.updated_at, payload=bench.payload)


def _iso_from_unix(ts: float | int | None) -> str | None:
    if ts is None:
        return None
    import datetime as _dt
    return _dt.datetime.fromtimestamp(float(ts), tz=_dt.timezone.utc).isoformat()


def fetch_upload_source(character_name: str, source_id: str) -> bytes | None:
    """The ZIP of one Upload source from `list_upload_sources`, or None
    when the character or the source is unknown. A Backup that cannot
    be uploaded is refused with the reason the list gives."""
    character_id = _source_character_id(character_name)
    if character_id is None:
        return None

    images_dir = archive_images.images_dir(character_id)
    avatar = _avatar_path(character_id, character_name)

    if source_id == WORKBENCH_SOURCE_ID:
        bench = _workbench(character_id)
        if bench is None:
            return None
        return zip_serialise.build_zip(
            character_id,
            bench.payload,
            images_dir=images_dir,
            avatar_path=avatar,
        )

    # Backup ZIP — already on disk; just return bytes. Only a name the
    # listing above offered: the id comes from a request, and joined
    # onto backups/ as given it could name any zip on the disk.
    listed = {
        entry.get("filename")
        for entry in archive_backups.list_zip_backups(character_id)
    }
    if source_id not in listed:
        return None
    candidate = archive_backups.backups_dir(character_id) / source_id
    if not candidate.is_file():
        return None
    refused = _upload_refused(character_id, source_id)
    if refused is not None:
        raise refused
    return _with_form_state_translated(candidate.read_bytes())


def _with_form_state_translated(data: bytes) -> bytes:
    """A Backup an earlier version took before an Upload holds the edit
    form with the form's own field names (`fetish_<id>`, `info_<id>`) in
    character.json. The extension looks kinks and infotags up by bare id,
    so it would read every kink as unset and clear them on the page.
    Such a Backup is served translated; the file on disk stays as it is.
    """
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            working = json.loads(zf.read("working.json").decode("utf-8"))
    except (KeyError, ValueError, zipfile.BadZipFile):
        return data
    if not isinstance(working, dict) or not archive_workbench.is_form_state(working):
        return data
    return zip_serialise.repack_with_payload(
        data, archive_workbench.payload_from_form_state(working)
    )


def _avatar_path(character_id: str, character_name: str) -> Path | None:
    """The avatar an Upload source carries. A Local character has none,
    even when an avatar of that name is there."""
    if archive_registry.is_local(character_id):
        return None
    return _avatar_path_for_name(character_name)


def _avatar_path_for_name(character_name: str) -> Path | None:
    """Workbench stores avatars at `<userdata>/avatars/<lowercase_name>.png`
    (keyed by character name, not character id). Earlier this function
    looked under `avatars/<id>.<ext>` which always missed, so the
    extension's apply path never received an avatar and was a no-op."""
    p = archive_images.avatar_path_for(character_name)
    if p.exists():
        return p
    return None


# ---- the Backup before an Upload --------------------------------------


def write_pre_upload_backup(
    character_name: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Keep the F-list edit form, as the extension read it just before
    an Upload, as a Backup: the way back if the Upload goes wrong.

    It is a Backup like any other — same file name, listed by the window,
    MCP and the extension, restorable into the Workbench — so the form
    is translated into a Workbench payload first (`payload_from_form_state`).
    The gallery and the avatar come from the archive: gallery edits can
    only reach F-list through a save, so Live's images are what the
    profile has. The form fields are the page's, unsaved edits included.
    It is recorded as `source: live, occasion: before-upload`: what it
    holds is what F-list shows, not the Workbench about to be uploaded.
    """
    character_id = character_id_for_name(character_name)
    if character_id is None:
        return {"ok": False, "error": "unknown_character"}

    working = archive_workbench.payload_from_form_state(
        payload, archive_live.read_live(character_id)
    )
    try:
        zip_bytes = zip_serialise.build_zip(
            character_id,
            working,
            images_dir=archive_images.images_dir(character_id),
            avatar_path=_avatar_path_for_name(character_name),
            backup_source=backup_origin.LIVE,
            backup_occasion=backup_origin.BEFORE_UPLOAD,
        )
    except Exception as exc:  # noqa: BLE001 — a partial Backup beats none
        # Without the image files if packing them fails: a partial
        # Backup beats none when the user is about to overwrite the
        # profile. working.json still lists the gallery, so it restores
        # into the Workbench; character.json lists no image, so it is
        # marked and refused as an Upload source, where it would read as
        # "remove every image".
        with tempfile.TemporaryDirectory() as no_images:
            zip_bytes = zip_serialise.build_zip(
                character_id,
                working,
                images_dir=Path(no_images),
                backup_source=backup_origin.LIVE,
                backup_occasion=backup_origin.BEFORE_UPLOAD,
                backup_note=f"{IMAGES_NOT_PACKED_NOTE} ({exc}); form fields only.",
                images_missing=True,
            )

    target = archive_backups.write_backup_zip(character_id, zip_bytes)

    return {
        "ok": True,
        # The extension's name for the Backup's id.
        "snapshot_id": target.name,
        "path": str(target),
        "bytes": len(zip_bytes),
    }
