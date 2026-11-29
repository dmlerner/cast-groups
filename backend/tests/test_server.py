"""castgroupsd against fake speakers: the docs/api.md contract, membership, mute-while-playing, all on/off."""
from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

import pytest

from castgroups import config
from castgroups.discovery import GROUP_MODEL, Device, StaticDiscovery
from castgroups.groups import Controller
from castgroups.localapi import LocalApi
from castgroups.server import make_app
from fakes import FakeCast, FakeSpeaker, FakeTokens

API_MD = Path(__file__).resolve().parents[2] / "docs" / "api.md"
ANCHOR = config.ANCHOR_ID
GYM = "d001e4fffd93e9b209c61ce3968991fd"
GARAGE = "94941dd2b459415a4bc18e32253d45b4"
CC77 = "bb2026c258c6983bec595bc83fb5481e"
LGTV = "7feb1d18083140d6b4d210f57bbf0e26"
PAIR_L, PAIR_R = "d42ba638b3de8f77d75af84bff99b8fa", "273d0ee8b641f783adf8c903ab18fe53"
PAIR_UUID = "287fc938-6c04-418f-be6b-d92c925ebfdb"
AUTH = {"Authorization": "Bearer secret"}


class World:
    def __init__(self, tmp_path: Path):
        pair = {"cast_port": 32000, "elected_leader": "self", "leader": "", "multichannel_group": True,
                "name": "office bathroom pair", "uuid": PAIR_UUID}
        self.spk = {
            ANCHOR: (FakeSpeaker("soundbar", "t-sb"), "WiiM Amp Ultra"),
            GYM: (FakeSpeaker("gym display", "t-gym", delay_us=40000.0), "Google Nest Hub"),
            GARAGE: (FakeSpeaker("Garage display2", "t-gar"), "Google Nest Hub"),
            CC77: (FakeSpeaker("77", "t-77"), "Chromecast"),
            LGTV: (FakeSpeaker("[LG] webOS TV", "t-lg", multizone=False), "OLED77C2PUA"),
            PAIR_L: (FakeSpeaker("office bathroom speaker", "t-pair", groups=[dict(pair)]), "Google Home"),
            PAIR_R: (FakeSpeaker("office bathroom r", "t-pair", groups=[dict(pair, elected_leader="x:10001")]),
                     "Google Home"),
        }
        self.s(PAIR_L).follower = self.s(PAIR_R)
        self.s(PAIR_R).follows = True
        self.disc = StaticDiscovery([s.device(i, m) for i, (s, m) in self.spk.items()])
        # Like the real home graph: the pair has one entry (and token) under its own name, its halves none.
        self.tokens = FakeTokens({s.name: s.token for i, (s, _) in self.spk.items() if i not in (PAIR_L, PAIR_R)}
                                 | {"office bathroom pair": "t-pair"})
        self.cast = FakeCast()
        self.settings = config.Settings(tmp_path / "settings.json")
        self.tv = False
        self.wiim = None  # the soundbar's getPlayerStatus (None = unreadable)
        self.ctrl = Controller(self.disc, LocalApi(self.tokens, scheme="http", timeout=2), self.cast,
                               self.settings, pending_path=tmp_path / "pending.json",
                               tv_in_use=lambda d: self.tv, confirm_s=2,
                               anchor_status=lambda d, timeout: self.wiim)
        self.uuid = self.settings.group_uuid

    def s(self, did) -> FakeSpeaker:
        return self.spk[did][0]

    def advertise_group(self):
        self.disc.put(Device(id=self.uuid, name="soundbar group", model=GROUP_MODEL, ip="127.0.0.1",
                             cast_port=32100))

    def kill(self, did):
        """The device is really gone: mDNS says goodbye and nothing answers on its address."""
        self.disc.mark_offline(did)
        self.s(did).close()
        self.ctrl._last_good.clear()  # long enough gone that the 60 s grace of CAST-efedq8 has run out

    def close(self):
        for s, _ in self.spk.values():
            s.close()


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path)
    yield w
    w.close()


@pytest.fixture
async def client(world, aiohttp_client):
    return await aiohttp_client(make_app(world.ctrl, "secret", world.tokens.age_s, tick=False))


def by_id(state):
    return {s["id"]: s for s in state["speakers"]}


def doc_example_state() -> dict:
    """The JSON example under '## GET /api/state' in docs/api.md."""
    md = API_MD.read_text()
    sec = md.split("## GET /api/state", 1)[1]
    return json.loads(re.search(r"```json\n(.*?)\n```", sec, re.S).group(1))


# ---------- contract ----------

async def test_state_has_exactly_the_api_md_fields(client):
    doc = doc_example_state()
    r = await client.get("/api/state", headers=AUTH)
    assert r.status == 200
    st = await r.json()
    assert set(st) == set(doc)
    assert set(st["group"]) == set(doc["group"])
    for s in st["speakers"]:
        assert set(s) == set(doc["speakers"][0])
        for k, v in doc["speakers"][0].items():
            assert type(s[k]) is type(v), k
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", st["updated"])


async def test_auth(client):
    assert (await client.get("/api/state")).status == 401
    assert (await client.get("/api/state", headers={"Authorization": "Bearer nope"})).status == 401
    r = await client.post(f"/api/speakers/{GYM}/membership", json={"in_group": True})
    assert r.status == 401
    assert (await r.json()) == {"error": "unauthorized"}
    h = await client.get("/api/health")
    assert h.status == 200
    assert (await h.json()) == {"ok": True, "version": config.VERSION, "tokens_age_s": 42}


async def test_listing_hidden_and_pairs(client, world):
    st = await (await client.get("/api/state", headers=AUTH)).json()
    ids = [s["id"] for s in st["speakers"]]
    assert ids[0] == ANCHOR  # anchor first
    assert LGTV not in ids  # no multizone: never listed
    assert PAIR_L not in ids and PAIR_R not in ids  # pair members fold into the pair
    sp = by_id(st)
    assert sp[ANCHOR]["anchor"] and not sp[ANCHOR]["hidden"]
    assert sp[CC77]["hidden"]  # Chromecasts hidden by default
    assert not sp[PAIR_UUID]["hidden"] and sp[PAIR_UUID]["name"] == "office bathroom pair"
    assert sp[GYM]["delay_ms"] == 40 and not sp[GYM]["hidden"]
    assert st["group"] == {"name": "soundbar group", "uuid": world.uuid, "exists": False, "playing": False,
                           "soundbar_solo": False, "soundbar_source": None}


async def test_bad_requests(client):
    r = await client.post(f"/api/speakers/{GYM}/membership", headers=AUTH, data=b"{not json")
    assert r.status == 400 and "error" in await r.json()
    r = await client.post(f"/api/speakers/{GYM}/membership", headers=AUTH, json={"in_group": "yes"})
    assert r.status == 400
    r = await client.post("/api/speakers/ffffffffffffffffffffffffffffffff/membership", headers=AUTH,
                          json={"in_group": True})
    assert r.status == 404
    r = await client.post(f"/api/speakers/{ANCHOR}/membership", headers=AUTH, json={"in_group": False})
    assert r.status == 400


# ---------- membership ----------

async def test_join_brings_the_anchor_and_reads_back(client, world):
    r = await client.post(f"/api/speakers/{GYM}/membership", headers=AUTH, json={"in_group": True})
    assert r.status == 200
    st = await r.json()
    assert world.s(GYM).in_group(world.uuid) and world.s(ANCHOR).in_group(world.uuid)
    join = world.s(GYM).posts[-1]
    assert join == ("/setup/multizone/join_group", {"uuid": world.uuid, "name": "soundbar group", "leader": ""}, 200)
    sp = by_id(st)
    assert sp[GYM]["in_group"] and sp[ANCHOR]["in_group"] and not sp[GARAGE]["in_group"]
    assert st["group"]["exists"]
    # in_group comes from the device, not from memory
    world.s(GYM).groups.clear()
    st = await (await client.get("/api/state", headers=AUTH)).json()
    assert not by_id(st)[GYM]["in_group"]


async def test_leave_when_idle_leaves_at_once(client, world):
    await client.post(f"/api/speakers/{GYM}/membership", headers=AUTH, json={"in_group": True})
    world.advertise_group()
    r = await client.post(f"/api/speakers/{GYM}/membership", headers=AUTH, json={"in_group": False})
    st = await r.json()
    assert not world.s(GYM).in_group(world.uuid)
    assert world.s(ANCHOR).in_group(world.uuid)  # the anchor stays: "all off" = soundbar alone
    assert not by_id(st)[GYM]["in_group"]
    assert ("mute", "gym display", True) not in world.cast.calls


async def test_leave_while_playing_mutes_then_leaves_when_idle(client, world, tmp_path):
    await client.post(f"/api/speakers/{GYM}/membership", headers=AUTH, json={"in_group": True})
    world.advertise_group()
    world.cast.playing = True
    st = await (await client.post(f"/api/speakers/{GYM}/membership", headers=AUTH,
                                  json={"in_group": False})).json()
    assert world.s(GYM).in_group(world.uuid)  # still a member: leaving would stop the group
    assert world.cast.muted[GYM] is True
    assert not by_id(st)[GYM]["in_group"]  # but reported out
    assert st["group"]["playing"] is True
    assert json.loads((tmp_path / "pending.json").read_text()) == [GYM]
    world.ctrl.tick()  # still playing: nothing happens
    assert world.s(GYM).in_group(world.uuid)
    world.cast.playing = False
    world.ctrl.tick()
    assert not world.s(GYM).in_group(world.uuid)
    assert world.cast.muted[GYM] is False
    assert json.loads((tmp_path / "pending.json").read_text()) == []


async def test_toggle_back_on_while_muted_just_unmutes(client, world):
    await client.post(f"/api/speakers/{GYM}/membership", headers=AUTH, json={"in_group": True})
    world.advertise_group()
    world.cast.playing = True
    await client.post(f"/api/speakers/{GYM}/membership", headers=AUTH, json={"in_group": False})
    n_posts = len(world.s(GYM).posts)
    st = await (await client.post(f"/api/speakers/{GYM}/membership", headers=AUTH,
                                  json={"in_group": True})).json()
    assert world.cast.muted[GYM] is False
    assert len(world.s(GYM).posts) == n_posts  # no leave, no re-join
    assert by_id(st)[GYM]["in_group"]


async def test_pending_survives_restart(client, world, tmp_path):
    await client.post(f"/api/speakers/{GYM}/membership", headers=AUTH, json={"in_group": True})
    world.advertise_group()
    world.cast.playing = True
    await client.post(f"/api/speakers/{GYM}/membership", headers=AUTH, json={"in_group": False})
    c2 = Controller(world.disc, world.ctrl.api, world.cast, config.Settings(tmp_path / "settings.json"),
                    pending_path=tmp_path / "pending.json", tv_in_use=lambda d: False, confirm_s=2)
    assert c2.uuid == world.uuid and c2.pending == {GYM}
    world.cast.playing = False
    c2.tick()
    assert not world.s(GYM).in_group(world.uuid) and world.cast.muted[GYM] is False


# ---------- stereo pair (CAST-1015vt) ----------

async def test_pair_toggle_joins_and_leaves_both_halves_and_keeps_the_pair(client, world):
    st = await (await client.post(f"/api/speakers/{PAIR_UUID}/membership", headers=AUTH,
                                  json={"in_group": True})).json()
    assert by_id(st)[PAIR_UUID]["in_group"] and by_id(st)[ANCHOR]["in_group"]
    for half in (PAIR_L, PAIR_R):
        sp = world.s(half)
        assert sp.in_group(world.uuid) and sp.in_group(PAIR_UUID)
        assert [g for g in sp.groups if g["uuid"] == PAIR_UUID][0]["multichannel_group"] is True
    assert world.s(PAIR_L).posts and all(code == 200 for _, _, code in world.s(PAIR_L).posts)  # the pair's token
    assert not [p for p in world.s(PAIR_R).posts if "group" in p[0]]  # the right half follows the leader
    st = await (await client.post(f"/api/speakers/{PAIR_UUID}/membership", headers=AUTH,
                                  json={"in_group": False})).json()
    assert not by_id(st)[PAIR_UUID]["in_group"]
    for half in (PAIR_L, PAIR_R):
        assert not world.s(half).in_group(world.uuid) and world.s(half).in_group(PAIR_UUID)


async def test_pair_half_in_shows_out_and_on_joins_through_the_leader(client, world):
    world.s(PAIR_R).groups.append({"uuid": world.uuid, "name": "soundbar group", "multichannel_group": False})
    st = await (await client.get("/api/state", headers=AUTH)).json()
    assert not by_id(st)[PAIR_UUID]["in_group"]
    st = await (await client.post(f"/api/speakers/{PAIR_UUID}/membership", headers=AUTH,
                                  json={"in_group": True})).json()
    assert by_id(st)[PAIR_UUID]["in_group"]
    assert world.s(PAIR_L).in_group(world.uuid) and world.s(PAIR_R).in_group(world.uuid)


async def test_pair_off_while_playing_mutes_both_then_both_leave(client, world, tmp_path):
    await client.post(f"/api/speakers/{PAIR_UUID}/membership", headers=AUTH, json={"in_group": True})
    world.advertise_group()
    world.cast.playing = True
    st = await (await client.post(f"/api/speakers/{PAIR_UUID}/membership", headers=AUTH,
                                  json={"in_group": False})).json()
    assert world.cast.muted == {PAIR_L: True, PAIR_R: True}
    assert world.s(PAIR_L).in_group(world.uuid) and world.s(PAIR_R).in_group(world.uuid)
    assert not by_id(st)[PAIR_UUID]["in_group"]
    assert json.loads((tmp_path / "pending.json").read_text()) == [PAIR_UUID]
    world.cast.playing = False
    world.ctrl.tick()
    assert not world.s(PAIR_L).in_group(world.uuid) and not world.s(PAIR_R).in_group(world.uuid)
    assert world.cast.muted == {PAIR_L: False, PAIR_R: False}
    assert world.s(PAIR_L).in_group(PAIR_UUID) and world.s(PAIR_R).in_group(PAIR_UUID)


async def test_offline_is_409(client, world):
    world.kill(GARAGE)
    r = await client.post(f"/api/speakers/{GARAGE}/membership", headers=AUTH, json={"in_group": True})
    assert r.status == 409
    st = await (await client.get("/api/state", headers=AUTH)).json()
    assert by_id(st)[GARAGE]["online"] is False and by_id(st)[GARAGE]["in_group"] is False


async def test_mdns_goodbye_but_still_answering_is_online(client, world):
    """tj6x: Nest Hubs send mDNS goodbyes and stayed 'offline' for hours while they answered fine."""
    await client.post(f"/api/speakers/{GARAGE}/membership", headers=AUTH, json={"in_group": True})
    world.disc.mark_offline(GARAGE)
    world.disc.mark_offline(GYM)
    st = await (await client.get("/api/state", headers=AUTH)).json()
    assert by_id(st)[GARAGE]["online"] and by_id(st)[GARAGE]["in_group"]
    r = await client.post(f"/api/speakers/{GYM}/membership", headers=AUTH, json={"in_group": True})
    assert r.status == 200 and world.s(GYM).in_group(world.uuid)


async def test_soundbar_not_joined_while_tv_in_use(client, world):
    world.tv = True
    await client.post(f"/api/speakers/{GYM}/membership", headers=AUTH, json={"in_group": True})
    assert world.s(GYM).in_group(world.uuid) and not world.s(ANCHOR).in_group(world.uuid)
    world.ctrl.tick()
    assert not world.s(ANCHOR).in_group(world.uuid)
    world.tv = False
    world.ctrl.tick()
    assert world.s(ANCHOR).in_group(world.uuid)


# ---------- soundbar playing on its own (CAST-tp3alg) ----------

async def solo(client) -> tuple[bool, str | None]:
    g = (await (await client.get("/api/state", headers=AUTH)).json())["group"]
    return g["soundbar_solo"], g["soundbar_source"]


async def test_soundbar_solo_idle_or_unreadable_is_false(client, world):
    assert await solo(client) == (False, None)
    world.wiim = {"mode": "10", "vendor": "YouTubeMusic", "status": "pause"}
    assert await solo(client) == (False, None)


async def test_soundbar_solo_wiim_preset(client, world):
    world.wiim = {"mode": "10", "vendor": "YouTubeMusic", "status": "play"}
    assert await solo(client) == (True, "YouTube Music")
    world.wiim = {"mode": "31", "vendor": "", "status": "play"}
    assert await solo(client) == (True, "Spotify Connect")
    world.wiim = {"mode": "49", "vendor": "", "status": "play"}
    assert await solo(client) == (True, "TV sound")


async def test_soundbar_solo_not_flagged_for_the_groups_own_cast(client, world):
    await client.post(f"/api/speakers/{GYM}/membership", headers=AUTH, json={"in_group": True})
    world.advertise_group()
    world.cast.playing = True
    world.wiim = {"mode": "5", "vendor": "", "status": "play"}
    assert await solo(client) == (False, 'a cast to "soundbar"')
    world.cast.playing = False  # the WiiM plays a cast, but not the group's: someone cast straight to "soundbar"
    assert await solo(client) == (True, 'a cast to "soundbar"')
    world.cast.playing = True  # the group has a session but the WiiM switched to a preset
    world.wiim = {"mode": "10", "vendor": "YouTubeMusic", "status": "play"}
    assert await solo(client) == (True, "YouTube Music")


async def test_token_refetched_on_401(client, world):
    world.tokens.tokens["gym display"] = "stale"
    world.tokens.after_refresh = {"gym display": "t-gym"}
    r = await client.post(f"/api/speakers/{GYM}/membership", headers=AUTH, json={"in_group": True})
    assert r.status == 200
    assert world.tokens.refreshed == 1
    assert [p[2] for p in world.s(GYM).posts] == [401, 200]


async def test_token_still_rejected_is_502(client, world):
    world.tokens.tokens["gym display"] = "stale"
    r = await client.post(f"/api/speakers/{GYM}/membership", headers=AUTH, json={"in_group": True})
    assert r.status == 502
    assert "error" in await r.json()


# ---------- all ----------

async def test_all_on_then_off(client, world):
    st = await (await client.post("/api/all", headers=AUTH, json={"in_group": True})).json()
    sp = by_id(st)
    assert sp[GYM]["in_group"] and sp[GARAGE]["in_group"] and sp[ANCHOR]["in_group"]
    assert not world.s(CC77).in_group(world.uuid)  # hidden: untouched
    assert sp[PAIR_UUID]["in_group"]  # the pair: both halves, pair kept
    assert world.s(PAIR_L).in_group(world.uuid) and world.s(PAIR_R).in_group(world.uuid)
    assert world.s(PAIR_L).in_group(PAIR_UUID) and world.s(PAIR_R).in_group(PAIR_UUID)
    world.advertise_group()
    st = await (await client.post("/api/all", headers=AUTH, json={"in_group": False})).json()
    sp = by_id(st)
    assert not sp[GYM]["in_group"] and not sp[GARAGE]["in_group"]
    assert sp[ANCHOR]["in_group"]  # all off = soundbar alone
    assert [s.name for s, _ in world.spk.values() if s.in_group(world.uuid)] == ["soundbar"]


async def test_all_off_while_playing_mutes_everyone(client, world):
    await client.post("/api/all", headers=AUTH, json={"in_group": True})
    world.advertise_group()
    world.cast.playing = True
    st = await (await client.post("/api/all", headers=AUTH, json={"in_group": False})).json()
    assert world.cast.muted == {GYM: True, GARAGE: True, PAIR_L: True, PAIR_R: True}
    assert not by_id(st)[GYM]["in_group"] and not by_id(st)[GARAGE]["in_group"]
    world.cast.playing = False
    world.ctrl.tick()
    assert [s.name for s, _ in world.spk.values() if s.in_group(world.uuid)] == ["soundbar"]


# ---------- speed: one dead device or a running toggle must not slow reads ----------

async def test_state_not_held_up_by_a_hung_device_and_cached(client, world):
    world.s(GARAGE).read_delay = 6.0
    world.ctrl.state_ttl = 3.0
    t0 = time.monotonic()
    st = await (await client.get("/api/state", headers=AUTH)).json()
    assert time.monotonic() - t0 < 3.5
    assert not by_id(st)[GARAGE]["online"] and by_id(st)[GYM]["online"]
    t0 = time.monotonic()  # served from the cache
    await client.get("/api/state", headers=AUTH)
    assert time.monotonic() - t0 < 0.3
    world.ctrl.state_ttl = 0.0
    t0 = time.monotonic()  # the hung device is in backoff: not waited for again
    await client.get("/api/state", headers=AUTH)
    assert time.monotonic() - t0 < 1.0


def test_slow_refresh_does_not_overwrite_a_change(world):
    """A background refresh that read the devices before a toggle and finishes after it must not put the old
    state back in the cache (HA re-reads GET /api/state right after a toggle; CAST-qbjkab)."""
    ctrl = world.ctrl
    ctrl.state_ttl = 30.0
    real = ctrl._snapshot
    read, release = threading.Event(), threading.Event()

    def snapshot(*a, **k):
        snap = real(*a, **k)
        if threading.current_thread().name == "slow-refresh":
            read.set()
            release.wait(5)
        return snap

    ctrl._snapshot = snapshot
    t = threading.Thread(target=ctrl.refresh, name="slow-refresh")
    t.start()
    assert read.wait(5)
    assert by_id(ctrl.set_membership(GYM, True))[GYM]["in_group"]
    release.set()
    t.join(5)
    assert by_id(ctrl.state())[GYM]["in_group"]


async def test_state_does_not_wait_for_a_running_change(client, world):
    done = threading.Event()
    held = threading.Event()

    def hold():
        with world.ctrl.lock:  # what a toggle in progress holds
            held.set()
            done.wait(5)
    th = threading.Thread(target=hold)
    th.start()
    held.wait(2)
    try:
        t0 = time.monotonic()
        r = await client.get("/api/state", headers=AUTH)
        assert r.status == 200
        assert time.monotonic() - t0 < 1.0
    finally:
        done.set()
        th.join()


# ---------- config ----------

def test_settings_uuid_made_once_and_token_private(tmp_path):
    s1 = config.Settings(tmp_path / "settings.json")
    s2 = config.Settings(tmp_path / "settings.json")
    assert s1.group_uuid == s2.group_uuid and s1.group_name == "soundbar group"
    t1 = config.api_token(tmp_path / "token")
    assert t1 == config.api_token(tmp_path / "token") and len(t1) >= 32
    assert oct(os.stat(tmp_path / "token").st_mode & 0o777) == "0o600"


# ---------- delay and settings ----------

async def test_delay_writes_microseconds_and_reads_back(client, world):
    r = await client.post(f"/api/speakers/{GARAGE}/delay", headers=AUTH, json={"delay_ms": 40})
    assert r.status == 200
    body = await r.json()
    assert body["applied"] is True
    assert world.s(GARAGE).delay_us == 40000.0
    assert by_id(body)[GARAGE]["delay_ms"] == 40
    assert by_id((await (await client.get("/api/state", headers=AUTH)).json()))[GARAGE]["delay_ms"] == 40
    assert (await (await client.post(f"/api/speakers/{GARAGE}/delay", headers=AUTH, json={"delay_ms": 0})).json())[
        "applied"] is True
    assert world.s(GARAGE).delay_us == 0.0


async def test_pair_delay_goes_to_both_halves(client, world):
    r = await client.post(f"/api/speakers/{PAIR_UUID}/delay", headers=AUTH, json={"delay_ms": 25})
    body = await r.json()
    assert r.status == 200 and body["applied"] is True
    assert world.s(PAIR_L).delay_us == 25000.0 and world.s(PAIR_R).delay_us == 25000.0


@pytest.mark.parametrize("bad", [-1, 201, 40.5, "40", True, None])
async def test_delay_validation(client, world, bad):
    r = await client.post(f"/api/speakers/{GARAGE}/delay", headers=AUTH, json={"delay_ms": bad})
    assert r.status == 400
    assert not [p for p in world.s(GARAGE).posts if p[0].endswith("delay")]
    assert (await client.post(f"/api/speakers/{GARAGE}/delay", headers=AUTH, json={"delay_ms": 200})).status == 200


async def test_delay_unknown_pair_and_bad_body(client):
    r = await client.post("/api/speakers/ffffffffffffffffffffffffffffffff/delay", headers=AUTH, json={"delay_ms": 5})
    assert r.status == 404
    r = await client.post(f"/api/speakers/{GARAGE}/delay", headers=AUTH, data=b"nope")
    assert r.status == 400


async def test_delay_not_applied_when_readback_mismatches(client, world):
    world.s(GARAGE).ignore_delay = True
    r = await client.post(f"/api/speakers/{GARAGE}/delay", headers=AUTH, json={"delay_ms": 30})
    assert r.status == 200 and (await r.json())["applied"] is False


async def test_delay_not_applied_without_token_or_offline(client, world):
    world.tokens.tokens.pop("garage display2")
    r = await client.post(f"/api/speakers/{GARAGE}/delay", headers=AUTH, json={"delay_ms": 30})
    assert (await r.json())["applied"] is False
    world.kill(GYM)
    r = await client.post(f"/api/speakers/{GYM}/delay", headers=AUTH, json={"delay_ms": 70})
    body = await r.json()
    assert r.status == 200 and body["applied"] is False
    assert by_id(body)[GYM]["delay_ms"] == 70  # stored value shown while offline


async def test_settings_hidden_position_and_all_skips_hidden(client, world):
    r = await client.post(f"/api/speakers/{GARAGE}/settings", headers=AUTH, json={"hidden": True, "position": 2})
    assert r.status == 200
    assert by_id(await r.json())[GARAGE]["hidden"] is True
    assert json.loads(world.settings.path.read_text())["speakers"][GARAGE] == {"hidden": True, "position": 2}
    await client.post(f"/api/speakers/{GYM}/settings", headers=AUTH, json={"position": 0})
    st = await (await client.post("/api/all", headers=AUTH, json={"in_group": True})).json()
    sp = by_id(st)
    assert sp[GYM]["in_group"] and not sp[GARAGE]["in_group"]
    assert [s["id"] for s in st["speakers"]][:2] == [ANCHOR, GYM]
    r = await client.post(f"/api/speakers/{GARAGE}/settings", headers=AUTH, json={"hidden": False})
    assert by_id(await r.json())[GARAGE]["hidden"] is False
    for bad in ({}, {"hidden": "yes"}, {"position": -1}, {"position": 1.5}):
        assert (await client.post(f"/api/speakers/{GARAGE}/settings", headers=AUTH, json=bad)).status == 400
    assert (await client.post("/api/speakers/ffffffffffffffffffffffffffffffff/settings", headers=AUTH,
                              json={"hidden": True})).status == 404


# ---------- hysteresis (CAST-efedq8): one failed read must not make a speaker offline ----------

async def test_one_failed_read_keeps_speaker_online_until_grace_ends(client, world):
    await client.get("/api/state", headers=AUTH)
    world.s(GARAGE).close()
    world.ctrl._down.clear()
    st = await (await client.get("/api/state", headers=AUTH)).json()
    assert by_id(st)[GARAGE]["online"]
    # failing for longer than STALE_OK_S: offline
    t, mz = world.ctrl._last_good[GARAGE]
    world.ctrl._last_good[GARAGE] = (t - 61, mz)
    world.ctrl._down.clear()
    st = await (await client.get("/api/state", headers=AUTH)).json()
    assert not by_id(st)[GARAGE]["online"]


async def test_pair_survives_leader_blip(client, world):
    st0 = await (await client.get("/api/state", headers=AUTH)).json()
    assert PAIR_UUID in by_id(st0)
    world.s(PAIR_L).close()
    world.s(PAIR_R).close()
    world.ctrl._down.clear()
    st = await (await client.get("/api/state", headers=AUTH)).json()
    assert PAIR_UUID in by_id(st) and by_id(st)[PAIR_UUID]["online"]
