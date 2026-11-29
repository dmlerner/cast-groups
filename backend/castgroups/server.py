"""castgroupsd: the HTTP API in docs/api.md (aiohttp).

python -m castgroups.server [--port 8391] [--host 0.0.0.0]
"""
from __future__ import annotations

import argparse
import asyncio
import hmac
import json
import logging
import re

from aiohttp import web

from . import config
from .clicks import Clicks, parse_body
from .groups import ApiError, Controller

log = logging.getLogger("castgroupsd")
TICK_S = 5.0
REFRESH_S = 2.0  # state cache refresh; GET /api/state is served from it
CTRL = web.AppKey("ctrl", Controller)
TOKEN = web.AppKey("token", str)
TOKEN_AGE = web.AppKey("token_age", object)
CLICKS = web.AppKey("clicks", object)


def err(status: int, msg: str) -> web.Response:
    return web.json_response({"error": msg}, status=status)


@web.middleware
async def middleware(request: web.Request, handler):
    if request.path != "/api/health" and not request.path.startswith("/click/"):
        auth = request.headers.get("Authorization", "")
        if not hmac.compare_digest(auth.encode(), f"Bearer {request.app[TOKEN]}".encode()):
            return err(401, "unauthorized")
    try:
        return await handler(request)
    except ApiError as e:
        return err(e.status, e.msg)
    except web.HTTPException as e:
        return err(e.status, e.reason.lower())
    except Exception as e:  # noqa: BLE001
        log.exception("unhandled")
        return err(500, type(e).__name__)


async def _bool_body(request: web.Request, key: str) -> bool:
    try:
        body = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise ApiError(400, "bad json")
    if not isinstance(body, dict) or not isinstance(body.get(key), bool):
        raise ApiError(400, f"{key} must be a boolean")
    return body[key]


async def health(request: web.Request) -> web.Response:
    age = request.app[TOKEN_AGE]()
    return web.json_response({"ok": True, "version": config.VERSION,
                              "tokens_age_s": int(age) if age is not None else None})


async def state(request: web.Request) -> web.Response:
    return web.json_response(await asyncio.to_thread(request.app[CTRL].state))


async def membership(request: web.Request) -> web.Response:
    want = await _bool_body(request, "in_group")
    ctrl = request.app[CTRL]
    return web.json_response(await asyncio.to_thread(ctrl.set_membership, request.match_info["id"], want))


async def all_(request: web.Request) -> web.Response:
    want = await _bool_body(request, "in_group")
    return web.json_response(await asyncio.to_thread(request.app[CTRL].set_all, want))


async def _json_obj(request: web.Request) -> dict:
    try:
        body = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise ApiError(400, "bad json")
    if not isinstance(body, dict):
        raise ApiError(400, "body must be a JSON object")
    return body


async def delay(request: web.Request) -> web.Response:
    body = await _json_obj(request)
    st, applied = await asyncio.to_thread(request.app[CTRL].set_delay, request.match_info["id"],
                                          body.get("delay_ms"))
    return web.json_response({**st, "applied": applied})


async def settings(request: web.Request) -> web.Response:
    body = await _json_obj(request)
    return web.json_response(await asyncio.to_thread(
        request.app[CTRL].set_settings, request.match_info["id"], body.get("hidden"), body.get("position")))


async def play_ytmusic(request: web.Request) -> web.Response:
    """Start a YouTube Music playlist (default: My Supermix) on the managed group (castgroups/ytmusic.py)."""
    from .castctl import CastError
    from .ytmusic import SUPERMIX

    body = await _json_obj(request) if request.can_read_body else {}
    list_id = body.get("list", SUPERMIX)
    video_id = body.get("video", "")
    if not (isinstance(list_id, str) and re.fullmatch(r"[A-Za-z0-9_-]{2,80}", list_id)):
        raise ApiError(400, "list must be a YouTube playlist id")
    if not (isinstance(video_id, str) and re.fullmatch(r"[A-Za-z0-9_-]{0,20}", video_id)):
        raise ApiError(400, "video must be a YouTube video id")
    ctrl = request.app[CTRL]
    group = ctrl._group_service()
    if group is None:
        raise ApiError(409, f"{ctrl.settings.group_name!r} is not on the network (no speaker in it)")
    try:
        started = await asyncio.to_thread(ctrl.cast.play_ytmusic, group, list_id, video_id)
    except CastError as e:
        raise ApiError(502, str(e))
    log.info("ytmusic %s on %r: %s", list_id, group.name, started.get("video"))
    return web.json_response({"ok": True, "group": group.name, "list": list_id, **started})


async def test_click(request: web.Request) -> web.Response:
    clicks = request.app[CLICKS]
    if clicks is None:
        raise ApiError(503, "click track not available")
    seconds, volume, group = parse_body(await _json_obj(request))
    return web.json_response(await asyncio.to_thread(clicks.start, seconds, volume, group))


async def test_click_stop(request: web.Request) -> web.Response:
    clicks = request.app[CLICKS]
    if clicks is None:
        raise ApiError(503, "click track not available")
    return web.json_response(await asyncio.to_thread(clicks.stop))


async def click_file(request: web.Request) -> web.StreamResponse:
    """The WAV the speakers fetch (no bearer token: the nonce in the path is the secret)."""
    clicks = request.app[CLICKS]
    path = clicks.file_for(request.match_info["nonce"]) if clicks else None
    if path is None:
        raise web.HTTPNotFound()
    return web.FileResponse(path, headers={"Content-Type": "audio/wav", "Cache-Control": "no-store"})


async def _ticker(app: web.Application):
    async def loop():
        while True:
            await asyncio.sleep(TICK_S)
            try:
                await asyncio.to_thread(app[CTRL].tick)
            except Exception:  # noqa: BLE001
                log.exception("tick")
    async def refresher():
        while True:
            try:
                await asyncio.to_thread(app[CTRL].refresh)
            except Exception:  # noqa: BLE001
                log.exception("refresh")
            await asyncio.sleep(REFRESH_S)
    tasks = [asyncio.create_task(loop())]
    if app[CTRL].state_ttl > 0:
        tasks.append(asyncio.create_task(refresher()))
    yield
    for t in tasks:
        t.cancel()


def make_app(ctrl: Controller, token: str, token_age=lambda: None, tick: bool = True,
             clicks: Clicks | None = None) -> web.Application:
    app = web.Application(middlewares=[middleware])
    app[CTRL] = ctrl
    app[TOKEN] = token
    app[TOKEN_AGE] = token_age
    app[CLICKS] = clicks
    if clicks is not None:  # a click track still going: stop it and put the volumes back
        app.on_shutdown.append(lambda _app: asyncio.to_thread(clicks.stop))
    app.add_routes([
        web.get("/api/health", health),
        web.get("/api/state", state),
        web.post("/api/speakers/{id}/membership", membership),
        web.post("/api/all", all_),
        web.post("/api/speakers/{id}/delay", delay),
        web.post("/api/speakers/{id}/settings", settings),
        web.post("/api/play/ytmusic", play_ytmusic),
        web.post("/api/test-click", test_click),
        web.post("/api/test-click/stop", test_click_stop),
        web.get("/click/{nonce}.wav", click_file),
    ])
    if tick:
        app.cleanup_ctx.append(_ticker)
    return app


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="castgroupsd")
    ap.add_argument("--port", type=int, default=8391)
    ap.add_argument("--host", default="0.0.0.0")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from .castctl import CastControl
    from .discovery import Discovery
    from .localapi import HomeGraphTokens, LocalApi

    disc = Discovery()
    disc.start()
    disc.wait_ready()
    toks = HomeGraphTokens()
    settings = config.Settings()
    ctrl = Controller(disc, LocalApi(toks, read_timeout=1.5), CastControl(), settings, state_ttl=3.0)
    log.info("group %r uuid %s; %d devices in mDNS", settings.group_name, settings.group_uuid,
             len(disc.devices()))
    try:
        web.run_app(make_app(ctrl, config.api_token(), toks.age_s, clicks=Clicks(ctrl, a.port)),
                    host=a.host, port=a.port,
                    print=lambda *_: log.info("listening on %s:%d", a.host, a.port))
    finally:
        disc.stop()


if __name__ == "__main__":
    main()
