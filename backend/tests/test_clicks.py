"""POST /api/test-click and /stop (CAST-69xxg8) against fake speakers and a fake Cast control."""
from __future__ import annotations

import io
import wave

import pytest

from castgroups.clicks import RATE, Clicks, click_wav
from castgroups.discovery import GROUP_MODEL, Device
from castgroups.server import make_app
from test_server import ANCHOR, AUTH, GARAGE, GYM, World  # noqa: F401  (world fixture below)

TEST_UUID = "11111111-2222-3333-4444-555555555555"


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path)
    w.clicks = Clicks(w.ctrl, port=8391, state_dir=tmp_path, end_grace_s=60)
    yield w
    w.close()


@pytest.fixture
async def client(world, aiohttp_client):
    return await aiohttp_client(make_app(world.ctrl, "secret", world.tokens.age_s, tick=False, clicks=world.clicks))


def join(world, did, uuid, name):
    world.s(did).apply("/setup/multizone/join_group", {"uuid": uuid, "name": name})


def managed(world, *dids):
    for d in dids:
        join(world, d, world.uuid, "soundbar group")
    world.advertise_group()


def test_click_wav_has_one_click_per_second():
    with wave.open(io.BytesIO(click_wav(3))) as w:
        assert (w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()) == (1, 2, RATE, 3 * RATE)
        frames = w.readframes(w.getnframes())
    loud = [i for i in range(0, len(frames), 2)
            if abs(int.from_bytes(frames[i:i + 2], "little", signed=True)) > 10000]
    starts = [loud[0]] + [b for a, b in zip(loud, loud[1:]) if b - a > 2000]
    assert len(starts) == 3
    assert [round((b - a) / 2) for a, b in zip(starts, starts[1:])] == [RATE, RATE]


async def test_play_and_stop_on_managed_group(client, world):
    managed(world, ANCHOR, GYM)
    world.cast.volumes = {GYM: 0.4, ANCHOR: 0.35}
    r = await client.post("/api/test-click", json={"seconds": 5, "volume": 0.15}, headers=AUTH)
    assert r.status == 200, await r.text()
    assert await r.json() == {"playing": True, "group": "soundbar group", "seconds": 5, "volume": 0.15}
    url = world.cast.played[-1]
    assert url.startswith("http://127.0.0.1:8391/click/") and url.endswith(".wav")
    assert world.cast.volumes == {GYM: 0.15, ANCHOR: 0.15}
    # the speakers fetch the WAV without the bearer token; a wrong nonce is 404
    path = url.split(":8391", 1)[1]
    f = await client.get(path)
    assert f.status == 200 and f.headers["Content-Type"] == "audio/wav"
    assert len(await f.read()) == 44 + 5 * RATE * 2
    assert (await client.get("/click/nope.wav")).status == 404
    r = await client.post("/api/test-click/stop", headers=AUTH)
    assert await r.json() == {"playing": False}
    assert ("stop", "soundbar group", url) in world.cast.calls
    assert world.cast.volumes == {GYM: 0.4, ANCHOR: 0.35}
    assert (await client.get(path)).status == 404


async def test_refuses_when_a_member_is_playing(client, world):
    managed(world, ANCHOR, GYM)
    world.cast.busy = {GYM: "Spotify"}
    r = await client.post("/api/test-click", json={}, headers=AUTH)
    assert r.status == 409
    assert "gym display is already playing Spotify" in (await r.json())["error"]
    assert not world.cast.played and not any(c[0] == "volume" for c in world.cast.calls)


@pytest.mark.parametrize("tv,wiim,msg", [
    (True, None, "TV is using the soundbar"),
    (False, {"mode": "10", "vendor": "YouTubeMusic", "status": "play"}, "soundbar is playing YouTube Music"),
])
async def test_refuses_when_soundbar_busy(client, world, tv, wiim, msg):
    managed(world, ANCHOR, GYM)
    world.tv, world.wiim = tv, wiim
    r = await client.post("/api/test-click", json={}, headers=AUTH)
    assert r.status == 409 and msg in (await r.json())["error"]
    assert not world.cast.played


async def test_test_group_only_cg_test(client, world):
    for d in (GYM, GARAGE):
        join(world, d, TEST_UUID, "cg-test-clicks")
    world.disc.put(Device(id=TEST_UUID, name="cg-test-clicks", model=GROUP_MODEL, ip="127.0.0.1", cast_port=32200))
    r = await client.post("/api/test-click", json={"group": "cg-test-clicks", "seconds": 3}, headers=AUTH)
    assert r.status == 200, await r.text()
    assert world.cast.calls[-1][:2] == ("play", "cg-test-clicks")
    assert {c[1] for c in world.cast.calls if c[0] == "volume"} == {"gym display", "Garage display2"}
    r = await client.post("/api/test-click", json={"group": "office bathroom pair"}, headers=AUTH)
    assert r.status == 400


async def test_validation_auth_and_missing_group(client, world):
    assert (await client.post("/api/test-click", json={})).status == 401
    for body in ({"seconds": 0}, {"seconds": 121}, {"seconds": 2.5}, {"volume": 0}, {"volume": 1.5},
                 {"volume": True}):
        assert (await client.post("/api/test-click", json=body, headers=AUTH)).status == 400, body
    r = await client.post("/api/test-click", json={}, headers=AUTH)  # managed group not advertised
    assert r.status == 409


async def test_new_start_replaces_running_one(client, world):
    managed(world, GYM)
    world.cast.volumes = {GYM: 0.4}
    await client.post("/api/test-click", json={"volume": 0.1}, headers=AUTH)
    first = world.cast.played[-1]
    r = await client.post("/api/test-click", json={"volume": 0.2}, headers=AUTH)
    assert r.status == 200
    assert ("stop", "soundbar group", first) in world.cast.calls
    await client.post("/api/test-click/stop", headers=AUTH)
    assert world.cast.volumes == {GYM: 0.4}  # the original, not the first run's 0.1


def test_stops_by_itself_after_the_track(world):
    managed(world, GYM)
    world.cast.volumes = {GYM: 0.4}
    world.clicks.end_grace_s = 0.0
    world.clicks.start(1, 0.1)
    import time
    t0 = time.time()
    while world.clicks.session and time.time() - t0 < 5:
        time.sleep(0.05)
    assert world.clicks.session is None and world.cast.volumes == {GYM: 0.4}
