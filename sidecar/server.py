"""The sidecar app: lifespan, middleware, error handlers, and the
routers in `routers/` that make up the REST surface."""

import os
from contextlib import asynccontextmanager
from http import HTTPStatus
from typing import AsyncIterator

from fastapi import Depends, FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

import archive_backups
import archive_registry
import eicons as eicons_catalog
import flist_activity
import flist_api
import model_weights
import wire
import workbench_mcp
import workbench_migration
from refusals import INTERNAL_ERROR, REFUSAL_RESPONSES, Refusal
from routers import (
    aliases,
    flist_session,
    foreign,
    health,
    images_trash,
    index,
    jobs,
    labels,
    live,
    local_characters,
    logs,
    lookups,
    pull_backups,
    render,
    settings,
    upload,
    workbench,
)
from services import avatars, local_access, password_idle
from services import events as event_bus


# Tests (and anyone running the sidecar air-gapped) set this to skip
# the one startup step that blocks on the network: the eicon catalog
# warm-up fetches from xariah.net when no disk cache exists.
OFFLINE_STARTUP = os.environ.get("FLIST_WORKBENCH_OFFLINE_STARTUP") == "1"

# The port Electron spawns the sidecar on. Fixed at 27384 by default —
# the browser extension and every MCP client config hardcode it too.
SIDECAR_PORT = int(os.environ.get("SIDECAR_PORT", "27384"))


@asynccontextmanager
async def sidecar_lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Sidecar startup work, in the order the four former
    `@app.on_event("startup")` hooks ran.

    This has to be a lifespan rather than `on_event` because the MCP
    sub-app mounted at `/mcp` needs its session manager started, and
    FastAPI silently ignores every `on_event` handler as soon as a
    lifespan is present. The startup routines themselves live next to
    the code they belong to; the steps below only name and sequence
    them.
    """
    import asyncio as _asyncio

    local_access.require_configured()
    event_bus.bind_loop(_asyncio.get_running_loop())
    if not OFFLINE_STARTUP:
        await _eicons_warm_up()
    await _hydrate_activity_log_on_startup()
    await _avatar_cleanup_on_startup()
    await _adopt_old_pre_upload_backups_on_startup()
    workbench_migration.migrate_all()
    await _stale_model_weights_on_startup()
    await _password_idle_watchdog()
    async with workbench_mcp.session_manager_lifespan(_MCP_SERVERS):
        yield


async def _eicons_warm_up() -> None:
    """Warm the eicon catalog. Sequenced by `sidecar_lifespan`."""
    await eicons_catalog.start()


async def _hydrate_activity_log_on_startup() -> None:
    """Load the on-disk redacted activity log into the in-memory
    buffer so a restart-after-incident still surfaces audit context
    in the Help → F-list Activity Log modal."""
    loaded = flist_activity.hydrate_from_disk()
    if loaded > 0:
        print(
            f"[flist] hydrated {loaded} activity events from disk",
            flush=True,
        )


async def _avatar_cleanup_on_startup() -> None:
    count = avatars.cleanup_placeholder_avatars()
    if count > 0:
        print(
            f"[flist] cleaned {count} placeholder avatars from cache "
            "(left over from pre-URL-fix sidecar)",
            flush=True,
        )


async def _adopt_old_pre_upload_backups_on_startup() -> None:
    count = archive_backups.adopt_old_pre_upload_backups()
    if count > 0:
        print(
            f"[flist] {count} Backups taken before an Upload by an earlier "
            "version are now in the Backup list",
            flush=True,
        )


async def _stale_model_weights_on_startup() -> None:
    """Remove the weights of models the settings no longer name, which a
    switch could not take while an encoder held them open. Off the event
    loop: a reranker is over a gigabyte to delete."""
    import asyncio

    try:
        await asyncio.to_thread(model_weights.remove_stale)
    except Exception as exc:  # noqa: BLE001 - weights are a cache; start anyway
        print(f"[models] stale weights stay for now: {exc}", flush=True)


async def _password_idle_watchdog() -> None:
    await password_idle.start_watchdog()


# Sub-servers keyed by mount suffix: "" (everything), "character"
# (profile editing only) and "logs" (logs, labels, retrieval). Small
# local models choke on a 75-tool list, so the narrow ones exist as
# separate endpoints over the same implementations.
_MCP_SERVERS = workbench_mcp.build_mcp_servers()


def _known_character(request: Request) -> None:
    """Every route with a `{character_id}` names a character the archive
    already holds. Only the Pull, keyed by name, brings one in.

    Checked before the route's own parameters and body, so an unknown
    id is refused the same way however complete the request is, and
    before anything could create a folder for it.
    """
    character_id = request.path_params.get("character_id")
    if character_id is None:
        return
    archive_registry.character_dir(character_id)


app = FastAPI(
    title="F-list Workbench sidecar",
    dependencies=[Depends(_known_character)],
    # Electron passes its own version when it spawns us, so /health
    # reports what the user actually installed. Standalone runs
    # (tests, a bare `uv run`) have no app around to ask.
    version=os.environ.get("FLIST_WORKBENCH_VERSION") or "0.0.0-dev",
    lifespan=sidecar_lifespan,
)
# For `/mcp-info`, which describes the endpoints mounted below.
app.state.mcp_servers = _MCP_SERVERS
app.state.sidecar_port = SIDECAR_PORT

workbench_mcp.mount(app, _MCP_SERVERS)


_TOUCH_EXEMPT_PATHS = {
    # Renderer's heartbeat poll — would defeat the idle timer trivially.
    ("/flist/session", "GET"),
    # Audit-log fetch — reading the log is not session work; if the
    # user only opens the activity modal, they're auditing, not using.
    # (QA verification pass 2026-05-30 explicitly flagged this.)
    ("/flist/activity", "GET"),
}


@app.middleware("http")
async def _flist_touch_middleware(request, call_next):
    """Mark TicketStore as touched on any user-initiated /flist/*
    request. Heartbeat polls and audit-log reads are excluded so a
    backgrounded app window can't keep the password cached
    just by polling or auditing.
    """
    path = request.url.path
    if path.startswith("/flist/") and (path, request.method) not in _TOUCH_EXEMPT_PATHS:
        flist_api.ticket_store().touch()
    return await call_next(request)


# Added last, so it is the outermost layer: a refused request touches
# nothing above. CORS is answered there too, per caller.
app.add_middleware(local_access.LocalAccessGuard, port=SIDECAR_PORT)


@app.exception_handler(Refusal)
async def _refusal(_request: Request, exc: Refusal) -> JSONResponse:
    """Wherever a typed refusal is raised (a hostile character id, a
    bad file name, a missing Log), the caller hears it as
    `{code, message, details}` rather than as a 500."""
    return JSONResponse(status_code=exc.status, content=exc.body())


@app.exception_handler(StarletteHTTPException)
async def _http_exception(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
    """What the framework itself refuses (a path no route serves, a
    method a route does not take) answers in the same shape, coded
    `http_<status>`. The routes raise `Refusal`s, not HTTPException
    (tests/test_conventions.py, rule typed-refusal)."""
    try:
        message = HTTPStatus(exc.status_code).phrase
    except ValueError:
        message = "refused"
    if isinstance(exc.detail, str) and exc.detail:
        message = exc.detail
    return JSONResponse(
        status_code=exc.status_code,
        content={"code": f"http_{exc.status_code}", "message": message, "details": {}},
        headers=getattr(exc, "headers", None),
    )


@app.exception_handler(RequestValidationError)
async def _invalid_request(_request: Request, exc: RequestValidationError) -> JSONResponse:
    """A request FastAPI could not bind (a missing query parameter, a
    body of the wrong shape). `details.errors` keeps FastAPI's list."""
    errors = jsonable_encoder(exc.errors())
    first = errors[0] if errors else {}
    where = ".".join(str(part) for part in first.get("loc", ()))
    message = f"{where}: {first.get('msg', 'invalid request')}" if where else "invalid request"
    return JSONResponse(
        status_code=422,
        content={"code": "invalid_request", "message": message, "details": {"errors": errors}},
    )


@app.exception_handler(Exception)
async def _internal_error(_request: Request, _exc: Exception) -> JSONResponse:
    """A failure nothing turned into a refusal still answers in the
    shape. The traceback goes to the sidecar's log (Starlette re-raises
    after this answer), not to the caller."""
    return JSONResponse(
        status_code=500,
        content={
            "code": INTERNAL_ERROR,
            "message": "Something went wrong inside the sidecar; its log has the details.",
            "details": {},
        },
    )


# The schema also carries the event streams' events models, which
# FastAPI does not collect (`wire.declare_events`).
_fastapi_openapi = app.openapi


def _openapi() -> dict:
    if app.openapi_schema is None:
        wire.declare_events(_fastapi_openapi())
    return app.openapi_schema


app.openapi = _openapi


for _area in (
    health,
    lookups,
    flist_session,
    pull_backups,
    live,
    workbench,
    local_characters,
    images_trash,
    upload,
    foreign,
    logs,
    render,
    labels,
    index,
    jobs,
    aliases,
    settings,
):
    # Every route's non-2xx answer is a RefusalBody, in the schema too.
    app.include_router(_area.router, responses=REFUSAL_RESPONSES)


# Entry point: the packaged app spawns sidecar.exe (this script frozen),
# a dev build runs `python server.py`; both read SIDECAR_PORT from the
# environment. Run this way, `POST /shutdown` can end the server loop.
# A hand-started `uvicorn server:app` imports `app` and skips this.
if __name__ == "__main__":
    from services import lifecycle

    lifecycle.serve(app, SIDECAR_PORT)
