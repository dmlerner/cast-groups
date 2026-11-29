"""CAST-1015vt: can the stereo pair 'office bathroom pair' be in a normal group without breaking the pair?

python -m spike.pair [--play] [--other "gym display"] [--port 8799]
Joins both pair members (and --other) to a fresh cg-test group, checks the pair object on both members after
every call (aborts and leaves at once if it changes), optionally plays ~12 s at volume 0.1 and logs each member's
own receiver, then leaves and checks again. Restores volumes. Never touches the pair itself.
CLAUDE.md rules (time window, nothing playing on the pair / --other) are checked here too.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import time
import uuid as uuidlib

from spike.live import HA_TOKEN, connect, log, receiver, serve, BROWSERS  # noqa: F401
from spike.mz import groups, ips_by_name, join, leave, mdns_groups, token

import requests

PAIR_UUID = "287fc938-6c04-418f-be6b-d92c925ebfdb"
PAIR_NAME = "office bathroom pair"
MEMBERS = ["office bathroom speaker", "office bathroom r"]
PAIR_KEYS = ("name", "uuid", "multichannel_group", "channel_selection", "stereo_balance", "created_by_cloud")


def ha(entity: str) -> str:
    r = requests.get(f"http://192.168.1.40:8123/api/states/{entity}",
                     headers={"Authorization": f"Bearer {HA_TOKEN}"}, timeout=5)
    return r.json().get("state", "?")


def pair_entry(ip: str) -> dict | None:
    return next((g for g in groups(ip) if g.get("uuid") == PAIR_UUID), None)


def snapshot(ips: dict[str, str]) -> dict[str, dict | None]:
    return {m: pair_entry(ips[m]) for m in MEMBERS}


def intact(before: dict, now: dict) -> list[str]:
    """Differences in the pair's identity fields (empty = intact). Other fields (multichannel_status...) are logged."""
    bad = []
    for m in MEMBERS:
        if now[m] is None:
            bad.append(f"{m}: pair entry GONE")
            continue
        for k in PAIR_KEYS:
            if before[m].get(k) != now[m].get(k):
                bad.append(f"{m}: {k} {before[m].get(k)!r} -> {now[m].get(k)!r}")
        other = {k: (before[m].get(k), now[m].get(k)) for k in set(before[m]) | set(now[m])
                 if k not in PAIR_KEYS and before[m].get(k) != now[m].get(k)}
        if other:
            log(f"  {m}: pair entry other changes {other}")
    return bad


def show_all(ips: dict[str, str], names: list[str]) -> None:
    for n in names:
        gs = [{k: g.get(k) for k in ("name", "uuid", "elected_leader", "cast_port", "multichannel_group",
                                     "multichannel_status", "channel_selection")} for g in groups(ips[n])]
        log(f"  {n:<24} {json.dumps(gs)}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--play", action="store_true")
    ap.add_argument("--other", default="gym display")
    ap.add_argument("--port", type=int, default=8799)
    ap.add_argument("--secs", type=float, default=12)
    a = ap.parse_args()

    if not 9 <= dt.datetime.now().hour < 21:
        print("outside 09:00-21:00"); return 2
    for e in ("media_player.office_bathroom_pair", "media_player.googlehome8416", "media_player.googlehome7343"):
        if ha(e) == "playing":
            print(f"{e} is playing; not now"); return 2

    ips = ips_by_name()
    tok = token(PAIR_NAME)
    names = MEMBERS + ([a.other] if a.other else [])
    for n in names:
        if n.lower() not in ips:
            print(f"not on mDNS: {n}"); return 2
    ips = {n: ips[n.lower()] for n in names}
    toks = {m: tok for m in MEMBERS}
    if a.other:
        toks[a.other] = token(a.other)

    before = snapshot(ips)
    if any(v is None for v in before.values()):
        print("pair not intact before starting; stop"); return 2
    gu = str(uuidlib.uuid4())
    gname = f"cg-test-{gu[:4]}"
    log(f"TEST GROUP {gname} uuid {gu}")
    joined: list[str] = []
    rc = 0

    def check(after: str) -> bool:
        bad = intact(before, snapshot(ips))
        log(f"after {after}: pair {'INTACT' if not bad else 'CHANGED ' + '; '.join(bad)}")
        return not bad

    def leave_all() -> None:
        for n in reversed(list(joined)):
            st, _ = leave(ips[n], toks[n], gu)
            log(f"leave {n}: {st}")
            joined.remove(n)
            time.sleep(1)
            check(f"leave {n}")

    try:
        order = ([a.other] if a.other else []) + MEMBERS
        for n in order:
            st, body = join(ips[n], toks[n], gu, gname)
            log(f"join {n}: {st} {body!r}")
            if st != 200:
                raise RuntimeError(f"join {n} failed")
            joined.append(n)
            time.sleep(1.5)
            show_all(ips, names)
            if not check(f"join {n}"):
                rc = 1
                raise RuntimeError("pair changed")
        time.sleep(2)
        for line in mdns_groups():
            log(f"  mdns {line}")

        if a.play:
            httpd = serve(a.port)
            devs = {n: connect(n) for n in names}
            orig = {n: d.status.volume_level for n, d in devs.items()}
            log(f"original volumes {orig}")
            try:
                for d in devs.values():
                    d.set_volume(0.1)
                g = connect(gname)
                g.media_controller.play_media(f"http://192.168.1.40:{a.port}/audio.mp3", "audio/mp3")
                t0 = time.time()
                while time.time() - t0 < a.secs:
                    time.sleep(2)
                    ms = g.media_controller.status
                    log(f"group media {ms.player_state if ms else None}; "
                        + " | ".join(f"{n}: {receiver(d)}" for n, d in devs.items()))
                g.media_controller.stop()
                time.sleep(2)
                g.quit_app()
            finally:
                for n, d in devs.items():
                    d.set_volume(orig[n])
                time.sleep(1)
                log("volumes back: " + ", ".join(f"{n}={d.status.volume_level:.2f}" for n, d in devs.items()))
                httpd.shutdown()
            if not check("playback"):
                rc = 1
    except Exception as e:  # noqa: BLE001
        log(f"ABORT: {e}")
        rc = rc or 1
    finally:
        leave_all()
        time.sleep(3)
        final = snapshot(ips)
        bad = intact(before, final)
        log(f"FINAL pair {'INTACT' if not bad else 'CHANGED ' + '; '.join(bad)}")
        show_all(ips, names)
        for line in mdns_groups():
            log(f"  mdns {line}")
        for br in BROWSERS:
            try:
                br.stop_discovery()
            except Exception:  # noqa: BLE001
                pass
    return rc or (1 if bad else 0)


if __name__ == "__main__":
    sys.exit(main())
