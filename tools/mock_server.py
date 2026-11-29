#!/usr/bin/env python3
"""Mock castgroupsd for the app and the emulator: serves docs/api.md from memory (stdlib only).

  tools/mock_server.py [--port 8391] [--host 127.0.0.1] [--offline-ids ID,ID] [--delay-not-applied] [--soundbar-solo "YouTube Music"] [--token test]

Fake state starts with the soundbar as anchor in the group, everyone else out. Toggling changes GET /api/state.
Speakers are the ones in docs/devices.md (the office bathroom pair is one speaker; the TVs are hidden, as in castgroupsd).
"""
import argparse
import json
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# (id, name, model, anchor, hidden)
SPEAKERS = [
    ("c3eb844accb90f27ab7fb8c58d3a7c14", "soundbar", "WiiM Amp Ultra", True, False),
    ("bac92099552c76a15cbf885b1b774fec", "bedroom speaker", "Google Nest Mini", False, False),
    ("d4f514982a1453cae8b02c426684532e", "Hallway Bathroom speaker", "Google Home", False, False),
    ("287fc938-6c04-418f-be6b-d92c925ebfdb", "office bathroom pair", "Google Home (stereo pair)", False, False),
    ("66c5abeb20d6fe0ba2d4c82280911091", "office display", "Google Nest Hub", False, False),
    ("eb96ad76f61103c2c3d2648494901737", "Master bath display", "Google Nest Hub", False, False),
    ("16530f4b3b7e26d361b7d615c40d1c40", "kitchen display", "Google Nest Hub", False, False),
    ("94941dd2b459415a4bc18e32253d45b4", "Garage display2", "Google Nest Hub", False, False),
    ("d001e4fffd93e9b209c61ce3968991fd", "gym display", "Google Nest Hub", False, False),
    ("ebfb3d4e35253bfc1a6406eea46efb28", "Entryway Display", "Google Nest Hub", False, False),
    ("bb2026c258c6983bec595bc83fb5481e", "77", "Chromecast with Google TV", False, True),
    ("c60c0c3764ce34d8b0c6686188374a6f", "55 office", "Chromecast with Google TV", False, True),
]
DELAY_RANGE = (0, 200)


class Model:
    def __init__(self, offline, delay_applied=True, solo_source=None, click_busy=None):
        self.delay_applied = delay_applied
        self.click_busy = click_busy  # POST /api/test-click answers 409 with this
        self.clicks = None            # the running click track's status, or None
        self.solo_source = solo_source
        self.lock = threading.Lock()
        self.speakers = [
            {"id": i, "name": n, "model": m, "anchor": a, "online": i not in offline, "in_group": a,
             "delay_ms": 0, "hidden": h}
            for i, n, m, a, h in SPEAKERS
        ]

    def find(self, sid):
        return next((s for s in self.speakers if s["id"] == sid), None)

    def state(self):
        return {
            "group": {"name": "soundbar group", "uuid": "00000000-0000-4000-8000-000000000001",
                      "exists": True, "playing": False,
                      "soundbar_solo": self.solo_source is not None, "soundbar_source": self.solo_source},
            "speakers": self.speakers,
            "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }


def make_handler(model, token):
    class H(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            print("%s %s" % (self.address_string(), fmt % args), flush=True)

        def send(self, code, obj):
            data = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def err(self, code, msg):
            self.send(code, {"error": msg})

        def body(self):
            try:
                n = int(self.headers.get("Content-Length") or 0)
                obj = json.loads(self.rfile.read(n) or b"{}")
                return obj if isinstance(obj, dict) else None
            except ValueError:
                return None

        def authed(self):
            if self.headers.get("Authorization") == "Bearer " + token:
                return True
            self.err(401, "unauthorized")
            return False

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/api/health":
                return self.send(200, {"ok": True, "version": "mock", "tokens_age_s": 0})
            if not self.authed():
                return
            if path == "/api/state":
                with model.lock:
                    return self.send(200, model.state())
            self.err(404, "not found")

        def do_POST(self):
            path = self.path.split("?")[0]
            if not self.authed():
                return
            body = self.body()
            if body is None:
                return self.err(400, "bad json")
            parts = path.strip("/").split("/")
            with model.lock:
                if path == "/api/test-click":  # nothing plays; just the contract
                    sec, vol = body.get("seconds", 20), body.get("volume", 0.2)
                    if isinstance(sec, bool) or not isinstance(sec, int) or not 1 <= sec <= 120:
                        return self.err(400, "seconds must be an integer 1-120")
                    if isinstance(vol, bool) or not isinstance(vol, (int, float)) or not 0 < vol <= 1:
                        return self.err(400, "volume must be a number above 0, at most 1")
                    if model.click_busy:
                        return self.err(409, model.click_busy)
                    model.clicks = {"playing": True, "group": "soundbar group", "seconds": sec, "volume": vol}
                    print("click track: %r" % model.clicks, flush=True)
                    return self.send(200, model.clicks)
                if path == "/api/test-click/stop":
                    model.clicks = None
                    print("click track: stopped", flush=True)
                    return self.send(200, {"playing": False})
                if path == "/api/all":
                    if not isinstance(body.get("in_group"), bool):
                        return self.err(400, "in_group must be a boolean")
                    for s in model.speakers:
                        if s["online"] and not s["anchor"] and not s["hidden"]:
                            s["in_group"] = body["in_group"]
                    return self.send(200, model.state())
                if len(parts) == 4 and parts[:2] == ["api", "speakers"]:
                    s = model.find(parts[2])
                    if s is None:
                        return self.err(404, "unknown speaker")
                    what = parts[3]
                    if what == "membership":
                        if not isinstance(body.get("in_group"), bool):
                            return self.err(400, "in_group must be a boolean")
                        if s["anchor"]:
                            return self.err(400, "the anchor cannot be toggled")
                        if not s["online"]:
                            return self.err(409, "speaker offline")
                        s["in_group"] = body["in_group"]
                        return self.send(200, model.state())
                    if what == "delay":
                        d = body.get("delay_ms")
                        if isinstance(d, bool) or not isinstance(d, (int, float)) or not DELAY_RANGE[0] <= d <= DELAY_RANGE[1]:
                            return self.err(400, "delay_ms must be %d-%d" % DELAY_RANGE)
                        s["delay_ms"] = int(d)
                        out = model.state()
                        out["applied"] = model.delay_applied
                        return self.send(200, out)
                    if what == "settings":
                        if "hidden" in body:
                            if not isinstance(body["hidden"], bool):
                                return self.err(400, "hidden must be a boolean")
                            s["hidden"] = body["hidden"]
                        if "position" in body:
                            p = body["position"]
                            if isinstance(p, bool) or not isinstance(p, int) or p < 0:
                                return self.err(400, "position must be a non-negative integer")
                            model.speakers.remove(s)
                            model.speakers.insert(min(p, len(model.speakers)), s)
                        return self.send(200, model.state())
            self.err(404, "not found")

    return H


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", type=int, default=8391)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--token", default="test")
    ap.add_argument("--offline-ids", default="", help="comma-separated speaker ids to report offline")
    ap.add_argument("--delay-not-applied", action="store_true",
                    help="delay answers say applied=false (stored but not written to the device)")
    ap.add_argument("--soundbar-solo", metavar="SOURCE", default=None,
                    help='report the soundbar playing SOURCE by itself (e.g. "YouTube Music")')
    ap.add_argument("--click-busy", metavar="MSG", default=None,
                    help='POST /api/test-click answers 409 MSG (e.g. "gym display is already playing Spotify")')
    a = ap.parse_args()
    offline = {x.strip() for x in a.offline_ids.split(",") if x.strip()}
    srv = ThreadingHTTPServer((a.host, a.port), make_handler(
        Model(offline, not a.delay_not_applied, a.soundbar_solo, a.click_busy), a.token))
    print("mock castgroupsd on http://%s:%d (token %r)" % (a.host, a.port, a.token), flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
