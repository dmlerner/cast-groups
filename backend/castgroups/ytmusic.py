"""Start a YouTube Music playlist on a Cast group, the way the YouTube Music phone app does (CAST-gqsgq7).

The YouTube Music receiver (Cast app 2DB7CC49, the one Google speakers run; the plain YouTube app
233637DE is not available on audio groups) is driven over YouTube's "lounge" (MDX) API: launch the app,
ask it for its screen id on the mdx namespace, get a lounge token for that screen, bind, then
setPlaylist. The bind must carry theme "m" (music): without it the receiver accepts the playlist and
stays IDLE. The receiver fetches the list as the account the speakers are linked to, so "My Supermix"
is Alex's own mix (checked 2026-11-19: track 2 matched his web Supermix). An empty video id starts
the list at its first track. Details: docs/cast-local-api.md, "YouTube Music on the group".
"""
from __future__ import annotations

import re
import secrets

import requests

APP_YTMUSIC = "2DB7CC49"
SUPERMIX = "RDTMAK5uy_kset8DisdE7LSD4TNjEVvrKRTmG7a56sY"  # "My Supermix" (per-account contents)
LOUNGE = "https://www.youtube.com/api/lounge"
HEADERS = {"Origin": "https://www.youtube.com/", "Content-Type": "application/x-www-form-urlencoded"}


class LoungeError(Exception):
    pass


def bind_data(device_id: str) -> dict:
    return {"device": "REMOTE_CONTROL", "id": device_id, "name": "castgroups", "mdx-version": 3,
            "pairing_type": "cast", "app": "android-music-6.0", "theme": "m"}


def set_playlist_data(list_id: str, video_id: str = "") -> dict:
    return {"count": 1, "req0__sc": "setPlaylist", "req0_listId": list_id, "req0_videoId": video_id,
            "req0_currentIndex": 0, "req0_currentTime": 0, "req0_audioOnly": "true"}


def parse_bind(text: str) -> tuple[str, str]:
    """(SID, gsessionid) from the bind response."""
    sid = re.search(r'"c","(.*?)",', text)
    gsid = re.search(r'"S","(.*?)"]', text)
    if not (sid and gsid):
        raise LoungeError("lounge bind: no session ids in the answer")
    return sid.group(1), gsid.group(1)


def play_list(screen_id: str, list_id: str, video_id: str = "", timeout: float = 10.0) -> None:
    """Tell the receiver behind `screen_id` to play `list_id` (from `video_id`, or its first track)."""
    s = requests.Session()
    s.headers.update(HEADERS)
    r = s.post(f"{LOUNGE}/pairing/get_lounge_token_batch", data={"screen_ids": screen_id}, timeout=timeout)
    r.raise_for_status()
    token = r.json()["screens"][0]["loungeToken"]
    s.headers["X-YouTube-LoungeId-Token"] = token
    r = s.post(f"{LOUNGE}/bc/bind", data=bind_data(secrets.token_hex(13)),
               params={"RID": 0, "VER": 8, "CVER": 1}, timeout=timeout)
    r.raise_for_status()
    sid, gsid = parse_bind(r.text)
    r = s.post(f"{LOUNGE}/bc/bind", data=set_playlist_data(list_id, video_id),
               params={"SID": sid, "gsessionid": gsid, "RID": 1, "VER": 8, "CVER": 1}, timeout=timeout)
    r.raise_for_status()
