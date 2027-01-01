"""HTTP layer. Listens on this computer only."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from nightshift.responder.runbook import CAUSES
from nightshift.sim.faults import FAULTS, HARMLESS
from nightshift.web.session import SPEEDS, Session, menu

STATIC = Path(__file__).with_name("static")
RESULTS = Path(__file__).resolve().parents[2] / "results"
log = logging.getLogger("nightshift")


def _exact_shares(node: Any) -> None:
    """Saved shares are rounded to four digits. Rounding them again on the page can be off by 0.1."""
    if isinstance(node, list):
        for item in node:
            _exact_shares(item)
    elif isinstance(node, dict):
        if node.get("n") and "hits" in node and "value" in node:
            node["value"] = node["hits"] / node["n"]
        for item in node.values():
            _exact_shares(item)
        if node.get("old_rate") and node.get("new_rate"):
            node["old"], node["new"] = node["old_rate"]["value"], node["new_rate"]["value"]


def _results(name: str) -> dict[str, Any]:
    path = RESULTS / f"{name}.json"
    if not path.exists():
        return {}
    found: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return found


class Break(BaseModel):
    kind: str
    component: str | None = None
    severity: float = Field(0.7, ge=0.0, le=1.0)


class Speed(BaseModel):
    speed: int


def create_app(session: Session | None = None, run_clock: bool = True) -> FastAPI:
    live = session or Session()

    async def tick_forever() -> None:
        while True:
            await asyncio.sleep(1 / live.speed if live.speed else 0.25)
            if live.speed:
                try:
                    await asyncio.to_thread(live.advance)
                except Exception:
                    log.exception("the simulation step failed")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        task = asyncio.create_task(tick_forever()) if run_clock else None
        yield
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    app = FastAPI(title="Nightshift", lifespan=lifespan, docs_url=None, redoc_url=None)
    # Together these stop a web page elsewhere from steering the local demo.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])

    @app.middleware("http")
    async def same_origin(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        origin = request.headers.get("origin")
        if origin and origin.split("://")[-1] != request.headers.get("host"):
            return JSONResponse({"detail": "Requests from other sites are refused"}, 403)
        return await call_next(request)

    @app.get("/api/state")
    def state() -> dict[str, Any]:
        return live.snapshot()

    @app.get("/api/menu")
    def buttons() -> dict[str, Any]:
        return menu()

    @app.post("/api/break")
    def break_it(body: Break) -> dict[str, Any]:
        if body.kind not in FAULTS and body.kind not in HARMLESS:
            raise HTTPException(404, "No such fault")
        try:
            live.break_it(body.kind, body.component, body.severity)
        except ValueError as error:
            raise HTTPException(400, str(error)) from error
        return live.snapshot()

    @app.post("/api/{command}")
    def command(command: str) -> dict[str, Any]:
        commands: dict[str, Callable[[], object]] = {
            "approve": live.responder.approve,
            "decline": live.responder.decline,
            "repair": live.repair_by_hand,
            "plant-log": live.plant_log,
            "reset": lambda: live.reset(live.seed + 1),
        }
        if command not in commands:
            raise HTTPException(404, "No such command")
        with live.lock:
            if commands[command]() is False:
                raise HTTPException(409, "Nothing is waiting for a decision")
        return live.snapshot()

    @app.put("/api/speed")
    def speed(body: Speed) -> dict[str, Any]:
        if body.speed not in SPEEDS:
            raise HTTPException(400, f"Speed must be one of {SPEEDS}")
        live.speed = body.speed
        return live.snapshot()

    @app.get("/api/scores")
    def scores() -> dict[str, Any]:
        report = _results("fresh3")
        if not report:
            raise HTTPException(404, "Run: python -m nightshift.evaluation fresh3")
        report.pop("failures", None)
        old, previous = _results("fresh3_v1"), _results("fresh3_v2")
        first = _results("v1/heldout")
        report["old"] = {k: old[k] for k in ("commit", "summary")}
        report["previous"] = {k: previous[k] for k in ("commit", "summary")}
        report["versus"] = report.pop("versus_v2")  # against the version before
        report["silent"] = _results("silent_changes")
        report["published"] = {k: first[k] for k in ("commit", "when", "summary")}
        report["notes"] = _results("failure_notes").get("notes", [])
        report["practice_top1"] = _results("tune")["summary"]["all_known"]["top1"]
        report["ai"] = _results("ai") or None
        ledger = (RESULTS / "heldout_ledger.jsonl").read_text(encoding="utf-8").splitlines()
        report["looks"] = sum(json.loads(x)["seed"] == report["seed"] for x in ledger)
        report["titles"] = {k: s.title for k, s in FAULTS.items()}
        report["unlisted"] = [k for k in FAULTS if k not in CAUSES]
        _exact_shares(report)
        return report

    @app.get("/")
    @app.get("/scores")
    def page() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
