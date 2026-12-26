"""Refusals: the errors a caller hears as `{code, message, details}`.

Every error the sidecar answers has that one shape, so the app window,
the extension and MCP tooling can show the reason without special
cases: a `code` to switch on, a `message` to show, and a `details`
object with whatever else the situation carries (the etag on disk, the
field that was wrong), empty when there is nothing more to say. Code
that turns a request down raises a subclass of `Refusal`; `server`
registers one handler for the base class and answers with the
subclass's status and body, and an MCP tool reports the same code and
details (`workbench_mcp._registry`).

A code names one situation and answers with one status wherever it is
raised.

A module of its own, like `archive_errors`: tests reload the modules
that raise these, and a class defined there would no longer match the
handler `server` registered for it.
"""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from pydantic import BaseModel

#: The `code` of a failure nothing turned into a refusal: the REST
#: answer's 500, a job that stopped on something nothing expected, a
#: stream's unexpected `error` event, and the MCP tool reporting it.
INTERNAL_ERROR = "internal_error"


class RefusalCode(StrEnum):
    """Every `code` a REST refusal can carry. The OpenAPI schema lists
    them, so the window's `RefusalCode` is a generated union and a
    switch on a code the sidecar never answers fails the type-check.

    A class below names its code where it is defined; this list repeats
    it for the schema. `tests/test_openapi_schema.py` fails when a
    `Refusal` subclass carries a code missing here (its `code`, or the
    keys of `STATUS_BY_CODE` / `CODES` for classes coded per instance).
    """

    # Raised without a Refusal class: the local-access guard
    # (services.local_access), the framework (a path no route serves, a
    # method a route does not take) and server.py's handlers.
    UNAUTHORIZED = "unauthorized"
    FORBIDDEN_ORIGIN = "forbidden_origin"
    FORBIDDEN_HOST = "forbidden_host"
    HTTP_404 = "http_404"
    HTTP_405 = "http_405"
    INTERNAL_ERROR = INTERNAL_ERROR
    INVALID_REQUEST = "invalid_request"
    # Refusal and its subclasses, here and in archive_errors, logs,
    # services.foreign, services.retrieval.
    REFUSED = "refused"
    INVALID_FILE_NAME = "invalid_file_name"
    LOG_NAME_REFUSED = "log_name_refused"
    LOG_CHARACTER_NOT_FOUND = "log_character_not_found"
    PARTNER_NOT_FOUND = "partner_not_found"
    LOG_DIR_UNAVAILABLE = "log_dir_unavailable"
    LOG_NOT_FOUND = "log_not_found"
    BACKUP_NOT_UPLOADABLE = "backup_not_uploadable"
    BACKUP_TOO_OLD = "backup_too_old"
    BACKUP_HOLDS_NO_PROFILE = "backup_holds_no_profile"
    BACKUP_NOT_FOUND = "backup_not_found"
    BACKUP_UNREADABLE = "backup_unreadable"
    BACKUP_NOT_WRITTEN = "backup_not_written"
    NOT_TRASHED = "not_trashed"
    IMAGE_NOT_FOUND = "image_not_found"
    NO_AVATAR = "no_avatar"
    PROFILE_NOT_CACHED = "profile_not_cached"
    JOB_NOT_FOUND = "job_not_found"
    NO_INDEX = "no_index"
    RESOURCE_BUSY = "resource_busy"
    INDEX_BUSY = "index_busy"
    CHARACTER_BUSY = "character_busy"
    INDEX_UNREADABLE = "index_unreadable"
    KEYWORD_BACKFILL_FAILED = "keyword_backfill_failed"
    UNSUPPORTED_TYPE = "unsupported_type"
    TOO_LARGE = "too_large"
    NOT_PAIRED = "not_paired"
    VALIDATION_FAILED = "validation_failed"
    FLIST_ERROR = "flist_error"
    NOT_SIGNED_IN = "not_signed_in"
    SIGN_IN_FAILED = "sign_in_failed"
    NOT_FOUND = "not_found"
    RATE_LIMITED = "rate_limited"
    FLIST_UNREACHABLE = "flist_unreachable"
    FLIST_SERVER_ERROR = "flist_server_error"
    NOT_STOPPABLE = "not_stoppable"
    INVALID_CHARACTER_ID = "invalid_character_id"
    CHARACTER_NOT_FOUND = "character_not_found"
    WORKBENCH_NOT_KEPT = "workbench_not_kept"
    NO_LIVE = "no_live"
    LOCAL_CHARACTER = "local_character"
    NOT_LOCAL = "not_local"
    NAME_TAKEN = "name_taken"
    NO_WORKBENCH = "no_workbench"
    ETAG_REQUIRED = "etag_required"
    ETAG_MISMATCH = "etag_mismatch"
    INVALID_WORKBENCH_PAYLOAD = "invalid_workbench_payload"
    # Image imports (services.image_import.ImportRefused); MCP's
    # import_images raises them today, no REST route does.
    SOURCE_PATH_MISSING = "source_path_missing"
    SOURCE_PATH_NOT_ABSOLUTE = "source_path_not_absolute"
    NO_IMPORT_FOLDERS = "no_import_folders"
    SOURCE_NOT_FOUND = "source_not_found"
    SOURCE_NOT_ALLOWED = "source_not_allowed"
    SOURCE_IN_APP_DATA = "source_in_app_data"
    SOURCE_UNREADABLE = "source_unreadable"
    SOURCE_TOO_LARGE = "source_too_large"
    NOT_AN_IMAGE = "not_an_image"
    STORE_FAILED = "store_failed"


class RefusalBody(BaseModel):
    """What every route answers when it is not ok, as the schema
    declares it (`REFUSAL_RESPONSES`). `Refusal.body()` and server.py's
    handlers build the dict; this only describes it."""

    code: RefusalCode
    message: str
    details: dict[str, Any]


#: The `responses` every router is included with (server.py): a
#: non-2xx answer of any route is a `RefusalBody`. Also keeps FastAPI
#: from declaring its own 422 body, which this app never answers.
REFUSAL_RESPONSES: dict[int | str, dict[str, Any]] = {
    "default": {"model": RefusalBody, "description": "Refused: `{code, message, details}`."}
}


class Refusal(Exception):
    """A request the sidecar turns down.

    `status` and `code` belong to the class. The message is the text the
    error was raised with; a subclass that must not echo its input (an
    id or a name from the URL) sets `fixed_message` instead, and the
    caller hears that. `str(exc)` still carries the input for logs.
    `details` is what else the caller may need, as plain JSON values.
    """

    status: int = 400
    code: str = "refused"
    fixed_message: str | None = None

    def __init__(self, *args: object, details: dict[str, Any] | None = None) -> None:
        super().__init__(*args)
        self.details: dict[str, Any] = dict(details or {})

    @property
    def message(self) -> str:
        return self.fixed_message if self.fixed_message is not None else str(self)

    def body(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}


class InvalidFileName(Refusal, ValueError):
    """A file name from a request that cannot name a file in its folder:
    a Backup, an image, a Log. Raised before any path is built from it."""

    code = "invalid_file_name"


class LogNameRefused(Refusal, LookupError):
    """A log character or partner name the Logs do not know (or cannot
    be read for). Carries the conversation resolver's own code, such as
    `log_character_not_found` or `partner_not_found`, so the window and
    MCP refuse an unknown name the same way."""

    code = "log_name_refused"

    #: The resolver's codes and the status each answers with. A code not
    #: listed here is a request the resolver could not act on: 400.
    STATUS_BY_CODE = {
        "log_character_not_found": 404,
        "partner_not_found": 404,
        "validation_failed": 400,
        "log_dir_unavailable": 503,
    }

    def __init__(self, message: str, *, code: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, details=details)
        self.code = code
        self.status = self.STATUS_BY_CODE.get(code, 400)


class BackupNotUploadable(Refusal):
    """A Backup that must not be an Upload source: one taken without its
    image files would read as "remove every image". It still restores
    into the Workbench."""

    status = 409
    code = "backup_not_uploadable"


class BackupTooOld(Refusal):
    """A Backup an early version of the app took before it stored a
    loadable copy of the profile in the zip. Nothing in it can be loaded
    into the Workbench; it can still be downloaded."""

    status = 409
    code = "backup_too_old"
    fixed_message = (
        "This Backup comes from an early version of the app that did not "
        "yet store a loadable copy of the profile in it, so it cannot be "
        "loaded into the Workbench. Download it to look at what it holds."
    )


class BackupHoldsNoProfile(Refusal):
    """A Backup that holds no profile: the one the move to one Workbench
    made of the files an earlier version left behind (occasion
    `migration`, see `backup_origin.holds_profile`). It is never
    restored, browsed as a profile or uploaded, only downloaded."""

    status = 409
    code = "backup_holds_no_profile"
    fixed_message = (
        "This Backup keeps the older copies an earlier version of the app "
        "left behind before the upgrade, not a profile, so there is "
        "nothing in it to load or upload. Download it to look at them."
    )


class BackupNotFound(Refusal, LookupError):
    """A Backup name the character's backups folder holds no file for."""

    status = 404
    code = "backup_not_found"


class BackupUnreadable(Refusal, ValueError):
    """A Backup whose zip, or the profile stored in it, cannot be read."""

    status = 422
    code = "backup_unreadable"


class BackupNotWritten(Refusal):
    """A Backup that could not be packed: a file it needed went away
    while it was being built. Nothing was written; try again."""

    status = 409
    code = "backup_not_written"


class NotTrashed(Refusal, OSError):
    """Something that could not be moved to the Trash; it is still where
    it was."""

    status = 500
    code = "not_trashed"


class ImageNotFound(Refusal, LookupError):
    """An image (gallery, Pool, inline or in the Trash) that is not there."""

    status = 404
    code = "image_not_found"


class LocalCharacter(Refusal):
    """Something only an F-list character can do, asked of a Local one."""

    status = 409
    code = "local_character"
    fixed_message = "This is a Local character: it exists only in the app, so it cannot be pulled."


class NotLocal(Refusal):
    """Renaming or deleting an F-list character the way a Local one is:
    F-list says what it is called and whether it exists."""

    status = 409
    code = "not_local"
    fixed_message = "Only Local characters can be renamed or deleted in the app."


class NameTaken(Refusal, ValueError):
    """A name one of the user's characters in the app already has."""

    status = 409
    code = "name_taken"


class NoAvatar(Refusal, LookupError):
    """A character with no avatar on F-list, or one that could not be
    fetched: the window shows its initial instead."""

    status = 404
    code = "no_avatar"


class ProfileNotCached(Refusal, LookupError):
    """A Foreign profile asked about before it was ever opened."""

    status = 404
    code = "profile_not_cached"


class JobNotFound(Refusal, LookupError):
    """A job id the sidecar does not know (or no longer remembers)."""

    status = 404
    code = "job_not_found"


class NoIndex(Refusal):
    """The Index is empty: nothing has been ingested yet."""

    status = 409
    code = "no_index"


class ResourceBusy(Refusal):
    """A job holds what the request needs (`services.jobs`). Each
    resource has its own subclass and code; `details` name the job, so
    the caller can poll or cancel it."""

    status = 409
    code = "resource_busy"
    #: The resource, as the message names it.
    what = "This"

    def __init__(self, job_id: str, kind: str, resource: str) -> None:
        super().__init__(
            f"{self.what} is busy: a {kind} job ({job_id}) is running. Wait "
            "for it to finish (get_job) or cancel it (cancel_job), then try again.",
            details={"job_id": job_id, "kind": kind, "resource": resource},
        )


class IndexBusy(ResourceBusy):
    """An ingest (or a wipe) holds the Index."""

    code = "index_busy"
    what = "The Index"


class CharacterBusy(ResourceBusy):
    """A Pull holds the character, or Back up all holds every character."""

    code = "character_busy"
    what = "The character"


class IndexUnreadable(Refusal):
    """The Index is there but could not be read (its folder is held by
    another program, or damaged): not the same as an empty one."""

    status = 500
    code = "index_unreadable"


class KeywordBackfillFailed(Refusal):
    """A hybrid search found the keyword half of the Index empty and
    could not fill it from the vector half."""

    status = 500
    code = "keyword_backfill_failed"


class UnsupportedType(Refusal, ValueError):
    """Bytes of a kind the route does not take (an image that is not
    PNG, JPEG or GIF; a render that is not PNG or JPEG)."""

    status = 415
    code = "unsupported_type"


class TooLarge(Refusal, ValueError):
    """A body over the size the route accepts."""

    status = 413
    code = "too_large"


class NotPaired(Refusal):
    """A browser-extension request without a valid pairing token."""

    status = 401
    code = "not_paired"
    fixed_message = "This browser extension is not paired with F-list Workbench. Pair it in Settings."


class ValidationFailed(Refusal, ValueError):
    """A value the sidecar will not take. `details` names the field, the
    reason and, where there is a fixed set, the allowed values; MCP
    tools report the same (`workbench_mcp._context.validation_failed`)."""

    code = "validation_failed"

    def __init__(self, field: str, reason: str, *, allowed: Any = None) -> None:
        details: dict[str, Any] = {"field": field, "reason": reason}
        if allowed is not None:
            details["allowed"] = allowed
        super().__init__(f"{field}: {reason}", details=details)


class InvalidRequest(Refusal, ValueError):
    """A request missing something it must carry, said the way the
    sidecar answers a request it could not bind at all: 422
    `invalid_request` with the errors in `details.errors`."""

    status = 422
    code = "invalid_request"

    def __init__(self, loc: tuple[str, ...], msg: str) -> None:
        super().__init__(
            f"{'.'.join(loc)}: {msg}",
            details={"errors": [{"loc": list(loc), "msg": msg, "type": "value_error"}]},
        )


class FlistRefused(Refusal):
    """F-list, or the session to it, could not answer. The code says
    why, and each answers with its own status wherever it is raised:
    the Foreign viewer, a Pull, a look-up or the mapping list
    (`flist_api.refusal` turns the client's errors into these)."""

    code = "flist_error"
    status = 502

    STATUS_BY_CODE = {
        "not_signed_in": 401,
        "sign_in_failed": 401,
        "not_found": 404,
        "rate_limited": 429,
        "flist_error": 502,
    }

    def __init__(self, code: str, message: str, **details: Any) -> None:
        super().__init__(message, details=details)
        self.code = code
        self.status = self.STATUS_BY_CODE.get(code, 502)


class NotStoppable(Refusal):
    """A stop asked of a sidecar that runs without the app's server loop
    (in tests, or a hand-started `uvicorn server:app`): there is nothing
    of ours to end, so it keeps running."""

    status = 409
    code = "not_stoppable"
    fixed_message = (
        "This sidecar was not started by F-list Workbench, so it cannot stop "
        "itself. Stop it where it was started."
    )
