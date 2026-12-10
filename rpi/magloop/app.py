"""FastAPI application: REST API, WebSocket live state, static web UI."""
from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
from pathlib import Path
from typing import Any, Dict, Optional, Set

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .backends import make_backend
from .config import Config
from .controller import BusyError, Controller, MotionSettings, NotFoundError
from .store import SettingsStore

log = logging.getLogger("magloop.app")
STATIC = Path(__file__).parent / "static"


# ---------------------------------------------------------------- request models
class JogReq(BaseModel):
    steps: int = Field(..., description="relative half-steps, negative = counter-clockwise")


class GotoReq(BaseModel):
    position: int


class HoldReq(BaseModel):
    direction: int = Field(..., description="+1 or -1")
    speed: Optional[float] = Field(None, description="half-steps/s, capped at max_speed")


class ZeroReq(BaseModel):
    position: int = 0


class PresetCreate(BaseModel):
    name: str
    position: Optional[int] = Field(None, description="defaults to the current position")


class PresetUpdate(BaseModel):
    name: Optional[str] = None
    position: Optional[int] = None
    to_current: bool = False


# ---------------------------------------------------------------- live state hub
class Hub:
    """Coalesces controller snapshots (from the motor thread) and fans them out to WebSockets."""

    def __init__(self) -> None:
        self.clients: Set[WebSocket] = set()
        self.latest: Optional[Dict[str, Any]] = None
        self.loop: Optional[asyncio.AbstractEventLoop] = None
        self.event: Optional[asyncio.Event] = None

    def attach(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop
        self.event = asyncio.Event()

    def push(self, snap: Dict[str, Any]) -> None:  # called from any thread
        self.latest = snap
        if self.loop and self.event:
            with contextlib.suppress(RuntimeError):
                self.loop.call_soon_threadsafe(self.event.set)

    async def run(self) -> None:
        assert self.event is not None
        while True:
            await self.event.wait()
            self.event.clear()
            if not self.clients or self.latest is None:
                continue
            msg = json.dumps({"type": "state", **self.latest})
            for ws in list(self.clients):
                try:
                    await asyncio.wait_for(ws.send_text(msg), timeout=2)
                except Exception:
                    self.clients.discard(ws)


# ---------------------------------------------------------------- auth
def _extract_token(headers, query, cookies) -> str:
    auth = headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return headers.get("x-magloop-token") or query.get("token") or cookies.get("magloop_token") or ""


def _token_ok(expected: str, provided: str) -> bool:
    if not expected:
        return True
    return bool(provided) and hmac.compare_digest(provided.encode(), expected.encode())


# ---------------------------------------------------------------- app factory
def create_app(cfg: Config, controller: Optional[Controller] = None) -> FastAPI:
    hub = Hub()

    def build_controller() -> Controller:
        backend = make_backend(cfg.gpio.backend, cfg.gpio.pins, cfg.gpio.pin_factory)
        m, lim = cfg.motor, cfg.limits
        defaults = MotionSettings(
            max_speed=m.max_speed, start_speed=m.start_speed, accel=m.accel, backlash=m.backlash,
            approach_dir=m.approach_dir, invert=m.invert, limits_enabled=lim.enabled,
            min_steps=lim.min, max_steps=lim.max, fine_speed=cfg.jog.fine_speed,
        )
        realtime = True if backend.name != "mock" else cfg.mock.realtime
        return Controller(backend, SettingsStore(cfg.settings_file), defaults, steps_per_rev=m.steps_per_rev,
                          hold_timeout=cfg.jog.hold_timeout, realtime=realtime)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        ctl = controller or build_controller()
        app.state.ctl = ctl
        hub.attach(asyncio.get_running_loop())
        ctl.add_listener(hub.push)
        task = asyncio.create_task(hub.run())
        log.info("MagLoop controller %s ready (backend=%s, settings=%s, auth=%s); "
                 "position unknown until Set zero", __version__,
                 ctl.backend.name, cfg.settings_file, "on" if cfg.auth.token else "off")
        try:
            yield
        finally:
            task.cancel()
            ctl.close()

    app = FastAPI(title="MagLoop Controller", version=__version__, lifespan=lifespan,
                  docs_url="/api/docs", redoc_url=None, openapi_url="/api/openapi.json")
    app.state.hub = hub

    def ctl(request: Request) -> Controller:
        return request.app.state.ctl

    async def require_auth(request: Request) -> None:
        if not _token_ok(cfg.auth.token, _extract_token(request.headers, request.query_params, request.cookies)):
            raise HTTPException(status_code=401, detail="invalid or missing token")

    @app.exception_handler(ValueError)
    async def _value_error(_: Request, exc: ValueError):
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(BusyError)
    async def _busy(_: Request, exc: BusyError):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(NotFoundError)
    async def _nf(_: Request, exc: NotFoundError):
        return JSONResponse(status_code=404, content={"detail": f"preset {exc.args[0]} not found"})

    api = APIRouter(prefix="/api", dependencies=[Depends(require_auth)])

    @app.get("/api/health", tags=["meta"])
    async def health(request: Request):
        c = ctl(request)
        return {"ok": True, "version": __version__, "backend": c.backend.name,
                "auth_required": bool(cfg.auth.token)}

    @api.get("/status", tags=["motion"])
    async def status(request: Request):
        return ctl(request).snapshot()

    @api.post("/jog", tags=["motion"])
    async def jog(body: JogReq, request: Request):
        return ctl(request).jog(body.steps)

    @api.post("/goto", tags=["motion"])
    async def goto(body: GotoReq, request: Request):
        return ctl(request).goto(body.position)

    @api.post("/stop", tags=["motion"])
    async def stop(request: Request):
        return ctl(request).stop()

    @api.post("/hold", tags=["motion"])
    async def hold(body: HoldReq, request: Request):
        return ctl(request).hold(body.direction, body.speed)

    @api.post("/release", tags=["motion"])
    async def release(request: Request):
        return ctl(request).release()

    @api.post("/zero", tags=["motion"])
    async def zero(request: Request, body: Optional[ZeroReq] = None):
        return ctl(request).set_zero((body or ZeroReq()).position)

    @api.get("/presets", tags=["presets"])
    async def list_presets(request: Request):
        return ctl(request).snapshot()["presets"]

    @api.post("/presets", tags=["presets"], status_code=201)
    async def add_preset(body: PresetCreate, request: Request):
        return ctl(request).add_preset(body.name, body.position)

    @api.patch("/presets/{pid}", tags=["presets"])
    async def update_preset(pid: str, body: PresetUpdate, request: Request):
        return ctl(request).update_preset(pid, body.name, body.position, body.to_current)

    @api.delete("/presets/{pid}", tags=["presets"], status_code=204)
    async def delete_preset(pid: str, request: Request):
        ctl(request).delete_preset(pid)

    @api.post("/presets/{pid}/goto", tags=["presets"])
    async def goto_preset(pid: str, request: Request):
        return ctl(request).goto_preset(pid)

    @api.get("/settings", tags=["settings"])
    async def get_settings(request: Request):
        c = ctl(request)
        return {**c.snapshot()["settings"], "steps_per_rev": c.steps_per_rev}

    @api.patch("/settings", tags=["settings"])
    async def patch_settings(body: Dict[str, Any], request: Request):
        body.pop("steps_per_rev", None)
        return ctl(request).update_settings(body)

    @api.delete("/settings", tags=["settings"])
    async def reset_settings(request: Request):
        return ctl(request).reset_settings()

    app.include_router(api)

    # ------------------------------------------------------------ WebSocket
    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        await ws.accept()
        if not _token_ok(cfg.auth.token, _extract_token(ws.headers, ws.query_params, ws.cookies)):
            await ws.close(code=4401, reason="unauthorized")
            return
        c: Controller = ws.app.state.ctl
        hub.clients.add(ws)
        held = False
        try:
            await ws.send_text(json.dumps({"type": "state", **c.snapshot()}))
            while True:
                raw = await ws.receive_text()
                try:
                    msg = json.loads(raw)
                    cmd = msg.get("cmd")
                    if cmd == "ping":
                        await ws.send_text(json.dumps({"type": "pong", "t": msg.get("t")}))
                    elif cmd == "jog":
                        c.jog(int(msg["steps"]))
                    elif cmd == "goto":
                        c.goto(int(msg["position"]))
                    elif cmd == "stop":
                        held = False
                        c.stop()
                    elif cmd == "hold":
                        held = True
                        sp = msg.get("speed")
                        c.hold(int(msg["direction"]), float(sp) if sp else None)
                    elif cmd == "release":
                        held = False
                        c.release()
                    elif cmd == "zero":
                        c.set_zero(int(msg.get("position", 0)))
                    elif cmd == "preset_go":
                        c.goto_preset(str(msg["id"]))
                    else:
                        raise ValueError(f"unknown command {cmd!r}")
                except WebSocketDisconnect:
                    raise
                except NotFoundError as exc:
                    await ws.send_text(json.dumps({"type": "error", "message": f"preset {exc.args[0]} not found"}))
                except (BusyError, ValueError, KeyError, TypeError, AttributeError) as exc:
                    await ws.send_text(json.dumps({"type": "error", "message": str(exc) or exc.__class__.__name__}))
        except WebSocketDisconnect:
            pass
        finally:
            hub.clients.discard(ws)
            if held:
                c.release()  # dead-man: client went away mid-hold

    # ------------------------------------------------------------ static UI
    @app.get("/", include_in_schema=False)
    async def index():
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
