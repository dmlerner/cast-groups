"""CAST-grhpyj step 7 + token check on the WiiM and Chromecast '77'.

python -m spike.soundbar
Only run while the TV is idle (CLAUDE.md): refuses if media_player.77 is not off and media_player.soundbar is playing.
1. join_group / leave_group on 'soundbar' and '77' without and with the token header (proves whether they enforce it).
2. Group cg-test-<x> = soundbar + gym display; play 10 quiet seconds; log HA media_player.soundbar; leave.
3. Restore the WiiM source to what it was (HA media_player.select_source) and all volumes.
"""
from __future__ import annotations

import sys
import time
import uuid as uuidlib

import requests

from spike.live import BROWSERS, HA, HA_TOKEN, connect, log, receiver, serve
from spike.mz import groups, ips_by_name, join, leave, show, token

H = {"Authorization": f"Bearer {HA_TOKEN}"}


def ha(entity: str) -> dict:
    return requests.get(f"{HA}/api/states/{entity}", headers=H, timeout=5).json()


def ha_line(entity: str) -> str:
    d = ha(entity)
    at = d["attributes"]
    return f"{entity}={d['state']} source={at.get('source')} vol={at.get('volume_level')} app={at.get('app_name')}"


def tv_in_use() -> bool:
    return ha("media_player.77")["state"] != "off" and ha("media_player.soundbar")["state"] == "playing"


def token_check(name: str, ip: str) -> None:
    u = str(uuidlib.uuid4())
    gname = f"cg-test-{u[:4]}"
    log(f"token check {name}: uuid {u} name {gname}")
    log(f"  join no header : {join(ip, None, u, gname)}")
    if not any(g['uuid'] == u for g in groups(ip)):
        log(f"  join with token: {join(ip, token(name), u, gname)}")
    log(f"  member now: {any(g['uuid'] == u for g in groups(ip))}")
    show(name, ip)
    log(f"  leave no header : {leave(ip, None, u)}")
    if any(g['uuid'] == u for g in groups(ip)):
        log(f"  leave with token: {leave(ip, token(name), u)}")
    show(name, ip)


def main() -> int:
    if tv_in_use():
        log("TV in use; not touching the soundbar")
        return 1
    ips = ips_by_name()
    sb_before = ha("media_player.soundbar")
    log("before: " + ha_line("media_player.soundbar"))
    log("before: " + ha_line("media_player.77"))
    if "--skip-token" not in sys.argv:
        token_check("soundbar", ips["soundbar"])
        token_check("77", ips["77"])

    u = str(uuidlib.uuid4())
    name = f"cg-test-{u[:4]}"
    members = ["soundbar", "gym display"]
    log(f"group {name} uuid {u}")
    httpd = serve(8799)
    devs, vol = {}, {}
    try:
        for m in members:
            devs[m] = connect(m)
            vol[m] = devs[m].status.volume_level
            log(f"{m}: before {receiver(devs[m])}")
        for m in members:
            log(f"join {m}: {join(ips[m.lower()], token(m), u, name)}")
        time.sleep(2)
        for m in members:
            show(m, ips[m.lower()])
        grp = None
        t = time.time()
        while time.time() - t < 30 and grp is None:
            try:
                grp = connect(name, timeout=5)
            except RuntimeError:
                pass
        log(f"group advertised at {grp.cast_info.host}:{grp.cast_info.port}" if grp else "group NOT advertised")
        if grp is None:
            return 1
        for m in members:
            devs[m].set_volume(0.1)
        time.sleep(1)
        log("volumes: " + ", ".join(f"{m}={devs[m].status.volume_level:.2f}" for m in members))
        mc = grp.media_controller
        mc.play_media("http://192.168.0.10:8799/audio.mp3", "audio/mp3")
        mc.block_until_active(timeout=15)
        for i in range(10):
            time.sleep(1)
            if i == 3:
                devs["soundbar"].set_volume(0.1)
                log("set soundbar member volume 0.1 during playback")
            if i == 6 and devs["soundbar"].status.volume_level < 0.05:
                grp.set_volume(0.1)
                log("soundbar still ~0: set GROUP volume 0.1")
            log(f"  group={mc.status.player_state} | {ha_line('media_player.soundbar')} | "
                + " | ".join(f"{m}: {receiver(devs[m])}" for m in members))
        mc.stop()
        time.sleep(1)
        grp.disconnect()
    finally:
        for m in members:
            ip = ips[m.lower()]
            if any(g["uuid"] == u for g in groups(ip)):
                log(f"leave {m}: {leave(ip, token(m), u)}")
        for m, d in devs.items():
            if m in vol:
                d.set_volume(vol[m])
        time.sleep(2)
        src = sb_before["attributes"].get("source")
        if src and ha("media_player.soundbar")["attributes"].get("source") != src:
            r = requests.post(f"{HA}/api/services/media_player/select_source", headers=H, timeout=10,
                              json={"entity_id": "media_player.soundbar", "source": src})
            log(f"restore source {src}: HA {r.status_code}")
            time.sleep(3)
        for m, d in devs.items():
            log(f"{m}: after {receiver(d)} (orig vol {vol.get(m, -1):.2f})")
            d.disconnect()
            show(m, ips[m.lower()])
        log("after: " + ha_line("media_player.soundbar"))
        httpd.shutdown()
        for br in BROWSERS:
            br.stop_discovery()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
