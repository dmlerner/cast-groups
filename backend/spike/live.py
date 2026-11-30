"""CAST-grhpyj step 6/7: change group membership while the group plays.

python -m spike.live [--third NAME] [--members A,B] [--port 8799]
Builds a fresh cg-test group from --members, plays tools audio quietly (vol 0.1, < 60 s),
joins --third mid-playback, then leaves it, logging what the multizone namespace, the third
device's own receiver status and HA report, with timings. Restores volumes, deletes the group.
CLAUDE.md rules (time window, volume, idle devices) are checked by the caller before running.
"""
from __future__ import annotations

import argparse
import functools
import http.server
import os
import threading
import time
import uuid as uuidlib

import pychromecast
import requests
from pychromecast.controllers.multizone import MultizoneController, MultiZoneControllerListener

from spike.mz import groups, ips_by_name, join, leave, show, token

AUDIO_DIR = os.path.expanduser(
    "~/gdrive/life/home-automation/tv-cast-tests/mypychromecast")
HA = "http://192.168.0.10:8123"
HA_TOKEN = open("/home/you/homeassistant/ha_token.txt").read().strip()
T0 = time.time()
BROWSERS: list = []


def log(msg: str) -> None:
    print(f"[{time.time() - T0:6.2f}] {msg}", flush=True)


def ha_state(entity: str) -> str:
    try:
        r = requests.get(f"{HA}/api/states/{entity}", headers={"Authorization": f"Bearer {HA_TOKEN}"}, timeout=5)
        d = r.json()
        return f"{d['state']} src={d['attributes'].get('source')} app={d['attributes'].get('app_name')}"
    except Exception as e:  # noqa: BLE001
        return f"? {type(e).__name__}"


class MZL(MultiZoneControllerListener):
    def multizone_member_added(self, group_uuid):
        log(f"mz event: member_added {group_uuid}")

    def multizone_member_removed(self, group_uuid):
        log(f"mz event: member_removed {group_uuid}")

    def multizone_status_received(self):
        log("mz event: status_received")


def serve(port: int) -> http.server.ThreadingHTTPServer:
    h = functools.partial(http.server.SimpleHTTPRequestHandler, directory=AUDIO_DIR)
    httpd = http.server.ThreadingHTTPServer(("0.0.0.0", port), h)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def connect(name: str, timeout: float = 15) -> pychromecast.Chromecast:
    ccs, br = pychromecast.get_listed_chromecasts(friendly_names=[name], timeout=timeout)
    BROWSERS.append(br)  # zeroconf must outlive the connection; stopped at exit
    if not ccs:
        raise RuntimeError(f"not found: {name}")
    c = ccs[0]
    c.wait(timeout=10)
    return c


def receiver(c: pychromecast.Chromecast) -> str:
    s = c.status
    return (f"app={s.display_name!r} active_input={s.is_active_input} vol={s.volume_level:.2f}"
            f"{' MUTED' if s.volume_muted else ''}") if s else "none"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--members", default="gym display,Garage display2")
    ap.add_argument("--third", default="Entryway Display")
    ap.add_argument("--third-entity", default="media_player.entryway_display")
    ap.add_argument("--port", type=int, default=8799)
    ap.add_argument("--play-s", type=float, default=12)
    ap.add_argument("--vol", type=float, default=0.1)
    ap.add_argument("--off-mode", choices=["leave", "mute"], default="leave",
                    help="how to take the third device out mid-playback")
    a = ap.parse_args()
    assert a.vol <= 0.2
    members = [m.strip() for m in a.members.split(",")]
    ips = ips_by_name()
    u = str(uuidlib.uuid4())
    name = f"cg-test-{u[:4]}"
    log(f"group {name} uuid {u}")
    httpd = serve(a.port)
    devs, orig_vol = {}, {}
    try:
        for m in members + [a.third]:
            devs[m] = connect(m)
            orig_vol[m] = devs[m].status.volume_level
            log(f"{m}: before {receiver(devs[m])}")
            if devs[m].status.display_name not in (None, "Backdrop", "Ambient"):
                raise RuntimeError(f"{m} is busy ({devs[m].status.display_name}); not playing on it")
        for m in members + [a.third]:
            devs[m].set_volume(a.vol)
        time.sleep(1)
        for m in members + [a.third]:
            log(f"{m}: test volume {receiver(devs[m])}")
        by_uuid = {str(d.uuid): m for m, d in devs.items()}

        def names(mzc):
            return sorted(by_uuid.get(x, x) for x in mzc.members)
        for m in members:
            log(f"join {m}: {join(ips[m.lower()], token(m), u, name)}")
        t = time.time()
        grp = None
        while time.time() - t < 30 and grp is None:
            try:
                grp = connect(name, timeout=5)
            except RuntimeError:
                pass
        if grp is None:
            raise RuntimeError("group never advertised")
        log(f"group connected via {grp.cast_info.host}:{grp.cast_info.port}")
        mz = MultizoneController(u)
        grp.register_handler(mz)
        mz.register_listener(MZL())
        mz.update_members()
        mc = grp.media_controller
        url = f"http://192.168.0.10:{a.port}/audio.mp3"
        mc.play_media(url, "audio/mp3")
        mc.block_until_active(timeout=15)
        t = time.time()
        while time.time() - t < 15 and mc.status.player_state != "PLAYING":
            time.sleep(0.3)
        log(f"group playing: {mc.status.player_state}; members={names(mz)}")
        for m in members:
            log(f"  {m}: {receiver(devs[m])}")
        time.sleep(3)

        # live join
        third = devs[a.third]
        tj = time.time()
        log(f"JOIN {a.third}: {join(ips[a.third.lower()], token(a.third), u, name)}")
        seen = None
        while time.time() - tj < a.play_s:
            mz.update_members()
            time.sleep(1)
            r = receiver(third)
            log(f"  third: {r} | HA {ha_state(a.third_entity)} | members={names(mz)} "
                f"| group player={mc.status.player_state}")
            if seen is None and a.third in names(mz) and third.status.display_name not in (
                    None, "Backdrop", "Ambient"):
                seen = time.time() - tj
        log(f"third receiver busy after join: {seen if seen is None else round(seen, 1)} s")

        # live leave
        tl = time.time()
        if a.off_mode == "leave":
            log(f"LEAVE {a.third}: {leave(ips[a.third.lower()], token(a.third), u)}")
        else:
            third.set_volume_muted(True)
            log(f"MUTE {a.third} (member volume muted, still in group)")
        gone = None
        while time.time() - tl < a.play_s:
            mz.update_members()
            time.sleep(1)
            log(f"  third: {receiver(third)} | HA {ha_state(a.third_entity)} | members={names(mz)}"
                f" | group player={mc.status.player_state} | group app={grp.status.display_name if grp.status else None}")
            for m in members:
                log(f"    {m}: {receiver(devs[m])}")
            if gone is None and third.status.display_name in (None, "Backdrop", "Ambient"):
                gone = time.time() - tl
        log(f"third receiver idle after leave: {gone if gone is None else round(gone, 1)} s")
        log(f"group still playing after leave: {[m for m in members if devs[m].status.display_name == 'Default Media Receiver']}")
        mc.stop()
        time.sleep(1)
        log(f"stopped; group player={mc.status.player_state}")
        grp.disconnect()
    finally:
        for m, d in devs.items():
            if m not in orig_vol:
                continue
            try:
                d.set_volume(orig_vol[m])
            except Exception as e:  # noqa: BLE001
                log(f"VOLUME RESTORE FAILED {m}: {e}")
        time.sleep(1)
        for m, d in devs.items():
            if d.status and d.status.volume_muted:
                d.set_volume_muted(False)
                time.sleep(0.5)
            log(f"{m}: after {receiver(d)} muted={d.status.volume_muted if d.status else None} "
                f"(orig vol {orig_vol.get(m, -1):.2f})")
            d.disconnect()
        for m in members + [a.third]:
            ip = ips[m.lower()]
            if any(g["uuid"] == u for g in groups(ip)):
                log(f"cleanup leave {m}: {leave(ip, token(m), u)}")
            show(m, ip)
        httpd.shutdown()
        for br in BROWSERS:
            br.stop_discovery()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
