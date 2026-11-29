"""POST /api/play/ytmusic (CAST-gqsgq7) and the lounge request builders."""
from __future__ import annotations

import pytest

from castgroups import ytmusic
from castgroups.server import make_app
from test_clicks import managed
from test_server import ANCHOR, AUTH, GYM, World


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path)
    yield w
    w.close()


@pytest.fixture
async def client(world, aiohttp_client):
    return await aiohttp_client(make_app(world.ctrl, "secret", world.tokens.age_s, tick=False))


async def test_supermix_by_default_on_the_managed_group(client, world):
    managed(world, ANCHOR, GYM)
    r = await client.post("/api/play/ytmusic", headers=AUTH)
    assert r.status == 200, await r.text()
    body = await r.json()
    assert body["ok"] and body["group"] == "soundbar group" and body["list"] == ytmusic.SUPERMIX
    assert ("ytmusic", "soundbar group", ytmusic.SUPERMIX, "") in world.cast.calls


async def test_other_list_and_video(client, world):
    managed(world, ANCHOR, GYM)
    r = await client.post("/api/play/ytmusic", json={"list": "PLabc-_1", "video": "gMmGYmMqC0Q"}, headers=AUTH)
    assert r.status == 200
    assert ("ytmusic", "soundbar group", "PLabc-_1", "gMmGYmMqC0Q") in world.cast.calls


@pytest.mark.parametrize("body", [{"list": "a b"}, {"list": 5}, {"video": "x&y=1"}, [1]])
async def test_bad_body(client, world, body):
    managed(world, ANCHOR, GYM)
    r = await client.post("/api/play/ytmusic", json=body, headers=AUTH)
    assert r.status == 400


async def test_needs_token_group_and_reports_cast_errors(client, world):
    assert (await client.post("/api/play/ytmusic")).status == 401
    assert (await client.post("/api/play/ytmusic", headers=AUTH)).status == 409  # group not advertised
    managed(world, ANCHOR, GYM)
    world.cast.ytmusic_error = "soundbar group: YouTube Music did not start playing"
    r = await client.post("/api/play/ytmusic", headers=AUTH)
    assert r.status == 502 and "did not start" in (await r.json())["error"]


def test_lounge_payloads():
    b = ytmusic.bind_data("dev1")
    assert b["theme"] == "m" and b["device"] == "REMOTE_CONTROL"
    p = ytmusic.set_playlist_data("RDX", "")
    assert p["req0__sc"] == "setPlaylist" and p["req0_listId"] == "RDX" and p["req0_videoId"] == ""
    assert ytmusic.parse_bind('[[0,["c","SIDX","",8]],[1,["S","GSID"]]]') == ("SIDX", "GSID")
    with pytest.raises(ytmusic.LoungeError):
        ytmusic.parse_bind("nope")
