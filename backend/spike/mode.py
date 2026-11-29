"""CAST-tp3alg: which WiiM getPlayerStatus mode/vendor does Cast playback report?

python -m spike.mode
Only while the TV is idle and nothing plays on the soundbar. Casts ~8 quiet seconds (volume 0.1) to 'soundbar',
then to 'soundbar group' (its current members), logging the WiiM's mode/vendor/status each second; restores
volumes and the WiiM source afterwards.
"""
from __future__ import annotations

import time

import requests
import urllib3

from spike.live import BROWSERS, connect, log, serve
from spike.soundbar import H, HA, ha, tv_in_use

urllib3.disable_warnings()
WIIM = "https://192.168.1.214/httpapi.asp?command=getPlayerStatus"


def wiim() -> str:
    st = requests.get(WIIM, verify=False, timeout=3).json()
    return f"mode={st.get('mode')} vendor={st.get('vendor')!r} status={st.get('status')} type={st.get('type')}"


def play(target: str, members: list[str]) -> None:
    devs = {m: connect(m) for m in members}
    vol = {m: d.status.volume_level for m, d in devs.items()}
    tgt = devs[target] if target in devs else connect(target)
    try:
        for d in devs.values():
            d.set_volume(0.1)
        time.sleep(1)
        log(f"{target}: before cast: {wiim()}")
        mc = tgt.media_controller
        mc.play_media("http://192.168.1.40:8799/audio.mp3", "audio/mp3")
        mc.block_until_active(timeout=15)
        for _ in range(8):
            time.sleep(1)
            log(f"{target}: {mc.status.player_state} app={tgt.status.display_name} | {wiim()}")
        mc.stop()
        time.sleep(2)
        log(f"{target}: after stop: {wiim()}")
        tgt.quit_app()
        time.sleep(2)
        log(f"{target}: after quit: {wiim()}")
    finally:
        for m, d in devs.items():
            d.set_volume(vol[m])
            log(f"{m}: volume back to {vol[m]:.2f}")


def main() -> int:
    if tv_in_use() or ha("media_player.soundbar")["state"] == "playing":
        log("soundbar in use; not touching it")
        return 1
    if ha("input_boolean.girlfriend_mode")["state"] == "on":
        log("girlfriend_mode on; group may include the bedroom speaker: stop")
        return 1
    src = ha("media_player.soundbar")["attributes"].get("source")
    log(f"before: {wiim()} HA source={src}")
    httpd = serve(8799)
    try:
        play("soundbar", ["soundbar"])
        play("soundbar group", ["soundbar", "bedroom speaker", "Entryway Display"])
    finally:
        time.sleep(2)
        if src and ha("media_player.soundbar")["attributes"].get("source") != src:
            r = requests.post(f"{HA}/api/services/media_player/select_source", headers=H, timeout=10,
                              json={"entity_id": "media_player.soundbar", "source": src})
            log(f"restore source {src}: HA {r.status_code}")
            time.sleep(3)
        log(f"end: {wiim()} HA source={ha('media_player.soundbar')['attributes'].get('source')}")
        httpd.shutdown()
        for br in BROWSERS:
            br.stop_discovery()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
