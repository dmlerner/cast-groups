"""The managed group ("soundbar group"): state read-back, membership, all on/off.

Rules from the join/leave spike (docs/cast-local-api.md):
- The anchor (soundbar) is joined whenever any speaker is toggled on and never leaves, so "all off" is the soundbar
  alone (one-member groups advertise, so Alex can always cast to the group).
- Leaving a group that is playing stops it everywhere. So "off" while the group plays = mute that speaker on its own
  Cast connection, remember it in pending_leave.json, and leave + unmute once the group is idle (tick()).
- The soundbar is not joined while the TV uses it (WiiM on HDMI and playing); tick() retries later.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import datetime, timezone
from pathlib import Path

import requests

from . import config
from .castctl import CastError
from .discovery import Device
from .localapi import LocalApiError

log = logging.getLogger(__name__)
CONFIRM_S = 6.0
READ_DEADLINE_S = 2.0   # one slow or dead device must not hold up a read of the others
STALE_OK_S = 60.0       # a device that failed reads is still reported from its last good read for this long (no blinking offline)
BACKOFF_S = 10.0        # a device whose read failed is not read again for this long (state refresh only)
MAX_DELAY_MS = 200


class ApiError(Exception):
    def __init__(self, status: int, msg: str):
        super().__init__(msg)
        self.status = status
        self.msg = msg


def wiim_player_status(dev: Device, timeout: float = 3.0) -> dict | None:
    """The WiiM's own API (getPlayerStatus): {"mode": "49", "status": "play", "vendor": "", ...}; None if unreadable."""
    try:
        r = requests.get(f"https://{dev.ip}/httpapi.asp?command=getPlayerStatus", verify=False, timeout=timeout)
        st = r.json()
    except (requests.RequestException, ValueError):
        return None
    return st if isinstance(st, dict) else None


def wiim_tv_in_use(dev: Device, timeout: float = 3.0) -> bool:
    """Input HDMI (mode 49) and playing = the TV is using the soundbar."""
    st = wiim_player_status(dev, timeout)
    if st is None:
        return True  # cannot tell: leave the soundbar alone for now
    return st.get("mode") == "49" and st.get("status") == "play"


# getPlayerStatus "mode" -> what the widget calls the source (LinkPlay API; 5 = Google Cast, measured 2026-11-18
# for a cast to the soundbar and to the group alike, docs/cast-local-api.md "WiiM source while casting").
WIIM_CAST_MODE = "5"
WIIM_MODES = {"1": "AirPlay", "2": "DLNA", "5": 'a cast to "soundbar"', "31": "Spotify Connect",
              "32": "TIDAL Connect", "40": "line in", "41": "Bluetooth", "43": "optical in", "47": "line in 2",
              "49": "TV sound", "51": "USB audio"}
WIIM_VENDORS = {"youtubemusic": "YouTube Music", "spotify": "Spotify", "tidal": "TIDAL", "amazonmusic": "Amazon Music",
                "qobuz": "Qobuz", "deezer": "Deezer", "pandora": "Pandora", "tunein": "TuneIn", "iheartradio": "iHeartRadio"}


def wiim_source(st: dict | None) -> str | None:
    """What the WiiM is playing, in words, or None when it is not playing (or unreadable)."""
    if not st or st.get("status") != "play":
        return None
    mode = str(st.get("mode", ""))
    vendor = str(st.get("vendor") or "").strip()
    if mode != WIIM_CAST_MODE and vendor:
        return WIIM_VENDORS.get(vendor.replace(" ", "").replace("_", "").casefold(), vendor)
    return WIIM_MODES.get(mode, "network music" if mode.isdigit() and 10 <= int(mode) <= 29 else f"source {mode}")


class Controller:
    def __init__(self, discovery, api, cast, settings: config.Settings, pending_path: Path | None = None,
                 anchor_id: str = config.ANCHOR_ID, tv_in_use=wiim_tv_in_use, confirm_s: float = CONFIRM_S,
                 state_ttl: float = 0.0, anchor_status=wiim_player_status):
        self.discovery = discovery
        self.api = api
        self.cast = cast
        self.settings = settings
        self.pending_path = pending_path or config.STATE_DIR / "pending_leave.json"
        self.anchor_id = anchor_id
        self.tv_in_use = tv_in_use
        self.anchor_status = anchor_status  # the WiiM's getPlayerStatus, for "soundbar playing on its own"
        self.confirm_s = confirm_s
        self.lock = threading.RLock()
        self._plock = threading.Lock()  # pending set + file (set_all changes it from pool threads)
        self.pool = ThreadPoolExecutor(max_workers=16)
        self.pending: set[str] = set(json.loads(self.pending_path.read_text())) if self.pending_path.exists() else set()
        self.anchor_deferred = False
        self.state_ttl = state_ttl           # >0: GET state is served from a cache this young (refresh() keeps it warm)
        self._cache: tuple[float, dict] | None = None  # (monotonic time the read started, state)
        self._cache_lock = threading.Lock()
        self._refresh_lock = threading.Lock()  # concurrent refreshes coalesce; never held by mutations
        self._down: dict[str, float] = {}      # device id -> monotonic time of its last failed read
        self._last_good: dict[str, tuple[float, dict | None]] = {}  # device id -> (monotonic time, last good multizone read)

    @property
    def uuid(self) -> str:
        return self.settings.group_uuid

    # ---------- read-back ----------

    def _read(self, devs: list[Device], backoff: bool = True) -> dict[str, dict | None | Exception]:
        """All devices read in parallel, with one overall deadline. With backoff=True a device that failed lately is not tried again for BACKOFF_S."""
        now = time.monotonic()

        def one(d: Device):
            # Tried even when mDNS said goodbye (d.online False): Nest Hubs send goodbyes and are not always
            # re-resolved, so the read on the last known address decides (tj6x). Dead ones fail fast and back off.
            try:
                r = self.api.multizone(d)
                self._down.pop(d.id, None)
                self._last_good[d.id] = (time.monotonic(), r)
                return r
            except Exception as e:  # noqa: BLE001
                self._down[d.id] = time.monotonic()
                return e

        out: dict[str, dict | None | Exception] = {}
        futs = {}
        for d in devs:
            if backoff and now - self._down.get(d.id, -1e9) < BACKOFF_S:
                out[d.id] = ConnectionError("recently unreachable")
            else:
                futs[d.id] = self.pool.submit(one, d)
        deadline = time.monotonic() + READ_DEADLINE_S
        for did, f in futs.items():
            try:
                out[did] = f.result(timeout=max(0.0, deadline - time.monotonic()))
            except FutureTimeout:
                self._down[did] = time.monotonic()
                out[did] = TimeoutError("read timed out")
        # Hysteresis: one failed read must not flip a speaker offline (HA switches blinked unavailable, CAST-efedq8);
        # report its last good read until it has failed for STALE_OK_S. Stale reads also keep stereo pairs intact.
        t = time.monotonic()
        for d in devs:
            if isinstance(out[d.id], Exception):
                lg = self._last_good.get(d.id)
                if lg and lg[1] is not None and t - lg[0] < STALE_OK_S:
                    out[d.id] = lg[1]
        return {d.id: out[d.id] for d in devs}

    def _snapshot(self, backoff: bool = True) -> dict:
        """Devices + their multizone read-back, with stereo pairs folded into one speaker."""
        devs = [d for d in self.discovery.devices().values() if d.id not in config.NEVER_LIST]
        anchor = next((d for d in devs if d.id == self.anchor_id), None)
        wiim_f = self.pool.submit(self.anchor_status, anchor, READ_DEADLINE_S) if anchor else None
        reads = self._read(devs, backoff)
        try:
            wiim = wiim_f.result(timeout=READ_DEADLINE_S) if wiim_f else None
        except Exception:  # noqa: BLE001
            wiim = None
        pairs: dict[str, dict] = {}   # pair uuid -> {"name", "members": [Device], "leader": Device}
        for d in devs:
            mz = reads[d.id]
            if isinstance(mz, dict):
                for g in mz.get("groups", []):
                    if g.get("multichannel_group"):
                        p = pairs.setdefault(g["uuid"], {"name": g.get("name", ""), "members": [], "leader": None})
                        p["members"].append(d)
                        if g.get("elected_leader") == "self":
                            p["leader"] = d
        in_pair = {m.id for p in pairs.values() for m in p["members"]}
        speakers = []
        for d in devs:
            mz = reads[d.id]
            if d.id in in_pair or mz is None:  # pair members are listed as the pair; None = no multizone (LG TV)
                continue
            ok = isinstance(mz, dict)
            speakers.append({"dev": d, "members": [d], "lead": d, "pair": False, "online": ok, "token": None,
                             "mz": mz if ok else {}, "hidden_default": d.model in config.HIDDEN_MODELS})
        for pu, p in pairs.items():
            leader = p["leader"] or p["members"][0]
            dev = Device(id=pu, name=p["name"], model=f"{leader.model} (stereo pair)", ip=leader.ip,
                         cast_port=leader.cast_port, setup_port=leader.setup_port)
            ok = all(isinstance(reads[m.id], dict) for m in p["members"])
            # Both halves join/leave the managed group and keep their pair (CAST-1015vt, docs/cast-local-api.md):
            # join/leave go to the pair's leader only and the other half follows it (posts to the follower are
            # 200 but ignored). Their token is the pair's: the home graph has no entry for the halves.
            speakers.append({"dev": dev, "members": p["members"], "lead": leader, "pair": True, "online": ok,
                             "token": p["name"],
                             "mz": reads[leader.id] if ok else {}, "hidden_default": False})
        return {"speakers": speakers, "reads": reads, "devs": {d.id: d for d in devs}, "wiim": wiim}

    def _in_group_dev(self, mz) -> bool:
        return isinstance(mz, dict) and any(g.get("uuid") == self.uuid for g in mz.get("groups", []))

    def _member_in(self, snap: dict, m: Device) -> bool:
        return self._in_group_dev(snap["reads"].get(m.id))

    def _in_group_spk(self, snap: dict, s: dict) -> bool:
        """A speaker is in the group when all its members are (a pair half-in counts as out)."""
        return s["online"] and all(self._member_in(snap, m) for m in s["members"])

    def _group_service(self) -> Device | None:
        return self.discovery.groups().get(self.uuid)

    def _playing(self) -> bool:
        """Is a cast session running on the managed group? Unknown counts as playing (a wrong 'leave' would
        stop Alex's music; a wrong 'mute' only delays the leave until tick() can tell)."""
        g = self._group_service()
        if g is None:
            return False  # not advertised: nothing can be playing on it
        try:
            return self.cast.group_playing(g)
        except CastError as e:
            log.warning("group playing unknown (%s); treating as playing", e)
            return True

    def state(self, snap: dict | None = None) -> dict:
        """The docs/api.md state. Without `snap`, a cached copy no older than state_ttl is returned, else a fresh
        read. Takes no mutation lock: reads never wait behind a toggle."""
        if snap is None:
            if self.state_ttl > 0:
                c = self._cache
                if c and time.monotonic() - c[0] < self.state_ttl:
                    return c[1]
                return self.refresh()
            return self._build_state(self._snapshot())
        return self._build_state(snap)

    def refresh(self) -> dict:
        """Re-read everything and cache it (called by the server every couple of seconds, and on a cache miss)."""
        with self._refresh_lock:
            c = self._cache
            if c and time.monotonic() - c[0] < 0.3:  # a request that queued behind another refresh shares its result
                return c[1]
            return self._store(time.monotonic(), self._build_state(self._snapshot()))

    def _store(self, read_at: float, st: dict) -> dict:
        """Cache `st`, read starting at `read_at`, unless a read that started later is cached already (a refresh that
        began before a toggle must not put the old state back after the toggle cached the new one)."""
        with self._cache_lock:
            c = self._cache
            if c and c[0] > read_at:
                return c[1]
            self._cache = (read_at, st)
            return st

    def _build_state(self, snap: dict) -> dict:
        out = []
        for s in snap["speakers"]:
            d = s["dev"]
            over = self.settings.speaker(d.id)
            mz = s["mz"]
            delay = mz.get("audio_output_delay") if isinstance(mz, dict) else None
            if not isinstance(delay, (int, float)):  # offline: the last value we were asked to set
                delay = over.get("delay_ms", 0) * 1000
            out.append({
                "id": d.id, "name": d.name, "model": d.model,
                "anchor": d.id == self.anchor_id,
                "online": s["online"],
                "in_group": self._in_group_spk(snap, s) and d.id not in self.pending,
                "delay_ms": round(delay / 1000) if isinstance(delay, (int, float)) else 0,  # device stores µs
                "hidden": bool(over.get("hidden", s["hidden_default"])),
                "_pos": over.get("position"),
            })
        out.sort(key=lambda x: (not x["anchor"], x["_pos"] if x["_pos"] is not None else 1_000,
                                x["name"].casefold()))
        for x in out:
            del x["_pos"]
        exists = any(self._in_group_dev(r) for r in snap["reads"].values())
        playing = self._playing() if exists else False
        wiim = snap.get("wiim")
        source = wiim_source(wiim)
        # The soundbar plays something other than the group's cast (a WiiM preset, the TV, a cast straight to it):
        # the toggled speakers are not playing along, and the widget says why (CAST-tp3alg).
        solo = source is not None and not (playing and str(wiim.get("mode")) == WIIM_CAST_MODE)
        return {
            "group": {"name": self.settings.group_name, "uuid": self.uuid, "exists": exists,
                      "playing": playing, "soundbar_solo": solo, "soundbar_source": source},
            "speakers": out,
            "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }

    def _fresh_state(self) -> dict:
        """State after a change: always a new read, and it replaces the cache."""
        return self._store(time.monotonic(), self._build_state(self._snapshot()))

    # ---------- changes ----------

    def _pend(self, sid: str, add: bool) -> None:
        with self._plock:
            (self.pending.add if add else self.pending.discard)(sid)
            self._save_pending()

    def _save_pending(self) -> None:
        self.pending_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.pending_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(sorted(self.pending)))
        os.replace(tmp, self.pending_path)

    def _confirm(self, dev: Device, want: bool) -> None:
        t0 = time.time()
        while time.time() - t0 < self.confirm_s:
            try:
                if self._in_group_dev(self.api.multizone(dev)) == want:
                    return
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.3)
        raise ApiError(504, f"{dev.name}: {'join' if want else 'leave'} not confirmed by the device")

    def _join(self, dev: Device, token_name: str | None = None) -> None:
        try:
            self.api.join(dev, self.uuid, self.settings.group_name, token_name)
        except LocalApiError as e:
            raise ApiError(502, str(e)) from e
        self._confirm(dev, True)

    def _leave(self, dev: Device, token_name: str | None = None) -> None:
        try:
            self.api.leave(dev, self.uuid, token_name)
        except LocalApiError as e:
            raise ApiError(502, str(e)) from e
        self._confirm(dev, False)
        self.cast.forget()

    # A speaker = its members (one device, or both halves of a stereo pair).
    def _join_spk(self, snap: dict, s: dict) -> None:
        """Post to the speaker (a pair: its leader), then wait for every member (a pair's other half follows)."""
        if not self._in_group_spk(snap, s):
            self._join(s["lead"], s["token"])
            for m in s["members"]:
                if m is not s["lead"]:
                    self._confirm(m, True)

    def _leave_spk(self, snap: dict, s: dict) -> None:
        if any(self._member_in(snap, m) for m in s["members"]):
            self._leave(s["lead"], s["token"])
            for m in s["members"]:
                if m is not s["lead"]:
                    self._confirm(m, False)

    def _mute_spk(self, s: dict, muted: bool) -> None:
        """Each member on its own Cast connection (a pair's halves have their own volume inside a group)."""
        for m in s["members"]:
            self.cast.set_muted(m, muted)

    def _ensure_anchor(self, snap: dict) -> None:
        a = snap["devs"].get(self.anchor_id)
        if a is None or not isinstance(snap["reads"].get(self.anchor_id), dict):
            log.warning("anchor offline; will join it later")
            self.anchor_deferred = True
            return
        if self._in_group_dev(snap["reads"][self.anchor_id]):
            self.anchor_deferred = False
            return
        if self.tv_in_use(a):
            log.info("TV is using the soundbar; joining it to the group later")
            self.anchor_deferred = True
            return
        self._join(a)
        snap["reads"][self.anchor_id] = {"groups": [{"uuid": self.uuid}]}
        self.anchor_deferred = False

    def _find(self, snap: dict, sid: str) -> dict:
        s = next((s for s in snap["speakers"] if s["dev"].id == sid), None)
        if s is None:
            raise ApiError(404, "unknown speaker")
        return s

    def _apply(self, snap: dict, s: dict, want: bool, playing: bool | None) -> bool | None:
        """One speaker to `want`. Returns the playing flag (looked up lazily, at most once per request)."""
        d = s["dev"]
        if not s["online"]:
            raise ApiError(409, "speaker offline")
        inside = self._in_group_spk(snap, s)
        any_in = any(self._member_in(snap, m) for m in s["members"])
        if want:
            self._join_spk(snap, s)
            if d.id in self.pending:  # was muted waiting to leave: it never left, just unmute
                self._unmute(s)
                self._pend(d.id, False)
            return playing
        if not any_in or d.id in self.pending:
            return playing
        if playing is None:
            playing = self._playing()
        if playing:
            try:
                self._mute_spk(s, True)
            except CastError as e:
                self._unmute(s)  # a pair must not stay half muted
                raise ApiError(502, f"could not mute {d.name} ({e}); not leaving while the group plays") from e
            self._pend(d.id, True)
        else:
            self._leave_spk(snap, s)
        return playing

    def _unmute(self, s: dict) -> None:
        for m in s["members"]:
            try:
                self.cast.set_muted(m, False)
            except CastError as e:
                log.warning("unmute %s failed: %s", m.name, e)

    def set_membership(self, sid: str, want: bool) -> dict:
        with self.lock:
            self._down.pop(sid, None)  # the one being toggled is always tried, whatever failed lately
            snap = self._snapshot()
            s = self._find(snap, sid)
            if s["dev"].id == self.anchor_id:
                raise ApiError(400, "the anchor cannot be toggled")
            if want:
                if not s["online"]:
                    raise ApiError(409, "speaker offline")
                self._ensure_anchor(snap)
            self._apply(snap, s, want, None)
            return self._fresh_state()

    def set_all(self, want: bool) -> dict:
        with self.lock:
            snap = self._snapshot()
            targets = [s for s in snap["speakers"] if s["online"]
                       and s["dev"].id != self.anchor_id
                       and not self.settings.speaker(s["dev"].id).get("hidden", s["hidden_default"])]
            if want:
                self._ensure_anchor(snap)
            playing = None if want else (self._playing() if any(
                self._member_in(snap, m) for s in targets for m in s["members"]) else False)
            errors = []
            for f in [self.pool.submit(self._apply, snap, s, want, playing) for s in targets]:
                try:
                    f.result()
                except ApiError as e:
                    errors.append(e.msg)
            if errors:
                log.warning("all %s: %s", want, "; ".join(errors))
            return self._fresh_state()

    def set_delay(self, sid: str, delay_ms) -> tuple[dict, bool]:
        """Write the group delay correction (integer 0-200 ms), read it back. Returns (state, applied).
        The value is stored in settings.json either way (shown while the speaker is offline)."""
        if isinstance(delay_ms, bool) or not isinstance(delay_ms, int) or not 0 <= delay_ms <= MAX_DELAY_MS:
            raise ApiError(400, f"delay_ms must be an integer 0-{MAX_DELAY_MS}")
        with self.lock:
            snap = self._snapshot()
            s = self._find(snap, sid)
            d = s["dev"]
            self.settings.set_speaker(d.id, delay_ms=delay_ms)
            applied = False
            if s["online"]:
                try:  # a pair: the same delay on both halves (read back from the leader)
                    for m in s["members"]:
                        self.api.set_delay(m, delay_ms * 1000, s["token"])
                    applied = all([self._delay_confirmed(m, delay_ms * 1000) for m in s["members"]])
                except LocalApiError as e:
                    log.warning("delay %s: %s", d.name, e)
            else:
                log.warning("delay %s: offline, stored only", d.name)
            return self._fresh_state(), applied

    def _delay_confirmed(self, dev: Device, want_us: int) -> bool:
        t0 = time.time()
        while time.time() - t0 < 2.0:
            try:
                got = (self.api.multizone(dev) or {}).get("audio_output_delay")
                if isinstance(got, (int, float)) and round(got) == want_us:
                    return True
            except Exception:  # noqa: BLE001
                pass
            time.sleep(0.2)
        return False

    def set_settings(self, sid: str, hidden, position) -> dict:
        with self.lock:
            if hidden is not None and not isinstance(hidden, bool):
                raise ApiError(400, "hidden must be a boolean")
            if position is not None and (isinstance(position, bool) or not isinstance(position, int) or position < 0):
                raise ApiError(400, "position must be a non-negative integer")
            if hidden is None and position is None:
                raise ApiError(400, "give hidden and/or position")
            snap = self._snapshot()
            d = self._find(snap, sid)["dev"]
            if hidden is not None:
                self.settings.set_speaker(d.id, hidden=hidden)
            if position is not None:
                self.settings.set_speaker(d.id, position=position)
            return self._fresh_state()

    def tick(self) -> None:
        """Background step: leave + unmute muted speakers once the group is idle; join a deferred anchor."""
        with self.lock:
            if not self.pending and not self.anchor_deferred:
                return
            snap = self._snapshot()
            if self.anchor_deferred:
                try:
                    self._ensure_anchor(snap)
                except ApiError as e:
                    log.warning("anchor join: %s", e.msg)
            if not self.pending:
                return
            self.cast.forget()
            if self._playing():
                return
            for sid in sorted(self.pending):
                s = next((x for x in snap["speakers"] if x["dev"].id == sid), None)
                if s is None or not s["online"]:
                    continue  # offline: try again later
                try:
                    self._leave_spk(snap, s)
                except ApiError as e:
                    log.warning("pending leave %s: %s", s["dev"].name, e.msg)
                    continue
                self._unmute(s)
                self._pend(sid, False)
                log.info("%s left the group after playback stopped", s["dev"].name)
