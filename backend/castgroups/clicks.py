"""Click track on the group, to tune delays by ear (CAST-69xxg8, docs/api.md "POST /api/test-click").

One sharp click per second, generated here as a WAV and served by castgroupsd at an unguessable
`/click/<nonce>.wav` (the speakers fetch it without the bearer token). Cast to the group with the Default
Media Receiver. Before it plays: refuse if any member (or the soundbar, through the TV or a WiiM preset) is
already playing something; set every member to `volume` and put the old volumes back when it stops (Stop,
or on its own a few seconds after the track ends).
"""
from __future__ import annotations

import io
import logging
import math
import secrets
import socket
import struct
import threading
import wave
from pathlib import Path

from . import config
from .castctl import CastError
from .discovery import Device
from .groups import ApiError, Controller, wiim_source

log = logging.getLogger(__name__)
RATE = 44100
DEFAULT_S, MAX_S = 20, 120
DEFAULT_VOLUME = 0.2
END_GRACE_S = 4.0     # after the track's length, stop + restore volumes if nobody pressed Stop
TEST_PREFIX = "cg-test"
TITLE = "Cast groups: click track"


def _one_second() -> bytes:
    """16-bit mono PCM: 0.25 s silence, a 4 ms decaying 3 kHz click (sharp onset, easy to place by ear), silence."""
    n_click = int(RATE * 0.004)
    click = [int(30000 * math.exp(-i / (RATE * 0.0008)) * math.sin(2 * math.pi * 3000 * i / RATE))
             for i in range(n_click)]
    lead = RATE // 4
    samples = [0] * lead + click + [0] * (RATE - lead - n_click)
    return struct.pack(f"<{RATE}h", *samples)


def click_wav(seconds: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(_one_second() * seconds)
    return buf.getvalue()


def local_ip_towards(ip: str) -> str:
    """This machine's address on the route to `ip` (no packet is sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((ip, 9))
        return s.getsockname()[0]
    finally:
        s.close()


def parse_body(body: dict) -> tuple[int, float, str | None]:
    seconds = body.get("seconds", DEFAULT_S)
    volume = body.get("volume", DEFAULT_VOLUME)
    group = body.get("group")
    if isinstance(seconds, bool) or not isinstance(seconds, int) or not 1 <= seconds <= MAX_S:
        raise ApiError(400, f"seconds must be an integer 1-{MAX_S}")
    if isinstance(volume, bool) or not isinstance(volume, (int, float)) or not 0 < volume <= 1:
        raise ApiError(400, "volume must be a number above 0, at most 1")
    if group is not None and (not isinstance(group, str) or not group.startswith(TEST_PREFIX)):
        raise ApiError(400, f"group may only name a test group ({TEST_PREFIX}...)")
    return seconds, float(volume), group


class Clicks:
    def __init__(self, ctrl: Controller, port: int, state_dir: Path | None = None, end_grace_s: float = END_GRACE_S):
        self.ctrl = ctrl
        self.cast = ctrl.cast
        self.port = port
        self.dir = (state_dir or config.STATE_DIR) / "clicks"
        self.end_grace_s = end_grace_s
        self.lock = threading.Lock()
        self.session: dict | None = None  # nonce, path, url, group, volumes {Device: old}, timer

    # ---------- serving ----------

    def file_for(self, nonce: str) -> Path | None:
        s = self.session
        if s and secrets.compare_digest(nonce, s["nonce"]):
            return s["path"]
        return None

    def _wav(self, seconds: int) -> Path:
        p = self.dir / f"clicks-{seconds}s.wav"
        if not p.exists():
            self.dir.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(".tmp")
            tmp.write_bytes(click_wav(seconds))
            tmp.replace(p)
        return p

    # ---------- start / stop ----------

    def _target(self, group_name: str | None) -> Device:
        if group_name is None:
            g = self.ctrl._group_service()
            if g is None:
                raise ApiError(409, f"{self.ctrl.settings.group_name!r} is not on the network (no speaker in it)")
            return g
        g = next((d for d in self.ctrl.discovery.groups().values() if d.name == group_name), None)
        if g is None:
            raise ApiError(404, f"no group named {group_name!r}")
        return g

    def _members(self, group: Device) -> list[Device]:
        snap = self.ctrl._snapshot(backoff=False)
        out = []
        for did, mz in snap["reads"].items():
            if isinstance(mz, dict) and any(g.get("uuid") == group.id for g in mz.get("groups", [])):
                out.append(snap["devs"][did])
        anchor = next((d for d in out if d.id == self.ctrl.anchor_id), None)
        if anchor is not None:
            if self.ctrl.tv_in_use(anchor):
                raise ApiError(409, "the TV is using the soundbar")
            src = wiim_source(snap.get("wiim"))
            if src is not None:
                raise ApiError(409, f"the soundbar is playing {src}")
        return out

    def start(self, seconds: int, volume: float, group_name: str | None = None) -> dict:
        with self.lock:
            self._stop_locked()  # a click track already going is replaced
            group = self._target(group_name)
            members = self._members(group)
            if not members:
                raise ApiError(409, f"{group.name!r} has no members online")

            def check(d: Device):
                try:
                    return self.cast.busy_and_volume(d)
                except CastError as e:
                    raise ApiError(502, f"{d.name}: cannot tell whether it is playing ({e})") from e
            results = list(self.ctrl.pool.map(check, members))
            for d, (busy, _) in zip(members, results):
                if busy:
                    raise ApiError(409, f"{d.name} is already playing {busy}")
            nonce = secrets.token_urlsafe(16)
            url = f"http://{local_ip_towards(group.ip)}:{self.port}/click/{nonce}.wav"
            sess = {"nonce": nonce, "path": self._wav(seconds), "url": url, "group": group,
                    "volumes": {}, "timer": None, "seconds": seconds, "volume": volume}
            self.session = sess
            try:
                for d, (_, old) in zip(members, results):
                    self.cast.set_volume(d, volume)
                    sess["volumes"][d] = old
                self.cast.play_url(group, url, "audio/wav", TITLE)
            except CastError as e:
                self._stop_locked()
                raise ApiError(502, str(e)) from e
            t = threading.Timer(seconds + self.end_grace_s, self._auto_stop, args=(nonce,))
            t.daemon = True
            t.start()
            sess["timer"] = t
            log.info("click track: %d s at volume %.2f on %r (%d members)", seconds, volume, group.name,
                     len(members))
            return self.status()

    def _auto_stop(self, nonce: str) -> None:
        with self.lock:
            if self.session and self.session["nonce"] == nonce:
                self._stop_locked()

    def stop(self) -> dict:
        with self.lock:
            self._stop_locked()
            return self.status()

    def _stop_locked(self) -> None:
        s = self.session
        if s is None:
            return
        self.session = None
        if s["timer"]:
            s["timer"].cancel()
        try:
            self.cast.stop_url(s["group"], s["url"])
        except CastError as e:
            log.warning("click track: stop on %r failed: %s", s["group"].name, e)
        for d, old in s["volumes"].items():
            try:
                self.cast.set_volume(d, old)
            except CastError as e:
                log.warning("click track: volume of %s not restored (%.2f): %s", d.name, old, e)
        log.info("click track stopped on %r", s["group"].name)

    def status(self) -> dict:
        s = self.session
        if s is None:
            return {"playing": False}
        return {"playing": True, "group": s["group"].name, "seconds": s["seconds"], "volume": s["volume"]}
