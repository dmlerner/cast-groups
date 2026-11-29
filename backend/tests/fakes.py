"""Fake speakers (local HTTP servers answering eureka_info / join_group / leave_group like docs/cast-local-api.md),
fake tokens and a fake Cast control. No real device is touched."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from castgroups.discovery import Device


class FakeSpeaker:
    def __init__(self, name: str, token: str = "tok", multizone: bool = True, delay_us: float = 0.0,
                 groups: list[dict] | None = None):
        self.name = name
        self.token = token
        self.has_multizone = multizone
        self.delay_us = delay_us
        self.groups: list[dict] = groups or []
        self.ignore_delay = False
        # Stereo pair: join/leave on the pair's leader are mirrored to `follower`; a speaker with follows=True ignores
        # join/leave posted to it (200, no effect), like the real right half (docs/cast-local-api.md).
        self.follower: FakeSpeaker | None = None
        self.follows = False
        self.read_delay = 0.0  # seconds eureka_info hangs (a dead or slow device)
        self.posts: list[tuple[str, dict, int]] = []
        me = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body=b""):
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                if not self.path.startswith("/setup/eureka_info"):
                    return self._send(404)
                if me.read_delay:
                    time.sleep(me.read_delay)
                out = {"name": me.name}
                if me.has_multizone:
                    out["multizone"] = {"audio_output_delay": me.delay_us, "audio_output_delay_oem": 0.0,
                                        "dynamic_groups": [], "groups": list(me.groups), "max_static_groups": 100}
                self._send(200, json.dumps(out).encode())

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                path = self.path
                if path not in ("/setup/multizone/join_group", "/setup/multizone/leave_group",
                                "/setup/multizone/set_audio_output_delay"):
                    return self._send(404)
                if self.headers.get("cast-local-authorization-token") != me.token:
                    me.posts.append((path, body, 401))
                    return self._send(401)
                me.posts.append((path, body, 200))
                if path.endswith("set_audio_output_delay"):
                    if not me.ignore_delay:
                        me.delay_us = float(int(body["delay"]))
                elif not me.follows:
                    for sp in (me, me.follower):
                        if sp is not None:
                            sp.apply(path, body)
                self._send(200)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def apply(self, path: str, body: dict) -> None:
        if path.endswith("join_group"):
            if not any(g["uuid"] == body["uuid"] for g in self.groups):
                self.groups.append({"cast_port": None, "elected_leader": "self", "leader": "",
                                    "multichannel_group": False, "name": body["name"], "uuid": body["uuid"]})
        else:
            self.groups = [g for g in self.groups if g["uuid"] != body["uuid"]]

    def in_group(self, uuid: str) -> bool:
        return any(g["uuid"] == uuid for g in self.groups)

    def device(self, did: str, model: str) -> Device:
        return Device(id=did, name=self.name, model=model, ip="127.0.0.1", setup_port=self.port)

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class FakeTokens:
    def __init__(self, tokens: dict[str, str]):
        self.tokens = {k.lower(): v for k, v in tokens.items()}
        self.refreshed = 0
        self.after_refresh: dict[str, str] | None = None

    def get(self, name):
        return self.tokens.get(name.lower())

    def refresh(self):
        self.refreshed += 1
        if self.after_refresh:
            self.tokens.update({k.lower(): v for k, v in self.after_refresh.items()})
        return True

    def age_s(self):
        return 42.0


class FakeCast:
    def __init__(self):
        self.playing = False
        self.muted: dict[str, bool] = {}
        self.calls: list = []
        self.busy, self.volumes, self.played = {}, {}, []

    def group_playing(self, group):
        self.calls.append(("playing", group.id))
        return self.playing

    def forget(self):
        pass

    def set_muted(self, dev, muted):
        self.calls.append(("mute", dev.name, muted))
        self.muted[dev.id] = muted

    # click track (castgroups/clicks.py)

    def busy_and_volume(self, dev):
        self.calls.append(("check", dev.name))
        return self.busy.get(dev.id), self.volumes.get(dev.id, 0.5)

    def set_volume(self, dev, volume):
        self.calls.append(("volume", dev.name, volume))
        self.volumes[dev.id] = volume

    def play_url(self, group, url, mime, title):
        self.calls.append(("play", group.name, url, mime))
        self.played.append(url)

    def stop_url(self, group, url):
        self.calls.append(("stop", group.name, url))
        return True

    # YouTube Music (castgroups/ytmusic.py)

    def play_ytmusic(self, group, list_id, video_id=""):
        self.calls.append(("ytmusic", group.name, list_id, video_id))
        if getattr(self, "ytmusic_error", None):
            from castgroups.castctl import CastError
            raise CastError(self.ytmusic_error)
        return {"video": video_id or "first", "title": "Burn the Ships", "state": "BUFFERING"}
