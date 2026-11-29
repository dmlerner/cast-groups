"""CAST-flqtbd / CAST-2ik6zp: read and write a speaker's group delay correction (multizone.audio_output_delay).

Write = POST /setup/multizone/set_audio_output_delay {"delay": <int us>} (what the Google Home app sends; found by
decompiling it, CAST-2ik6zp). The old set_eureka_info write is kept as write_eureka() for reference: it is a no-op.

python -m spike.delay get  [--device NAME ...]
python -m spike.delay set  --device NAME --us 50000
python -m spike.delay demo [--device "gym display"] [--us 50000]   # read, set, read back, restore, verify
python -m spike.delay probe --device NAME --values 0 200000 250000 -1000   # explore range; restores original
Value is microseconds. Never prints tokens.
"""
from __future__ import annotations

import argparse
import sys

import requests

from spike.mz import HDR, ips_by_name, multizone, token

DEFAULT = ["gym display", "soundbar", "bedroom speaker"]


def read(ip: str) -> float | None:
    return multizone(ip).get("audio_output_delay")


def write(ip: str, tok: str, us) -> tuple[int, str]:
    r = requests.post(f"https://{ip}:8443/setup/multizone/set_audio_output_delay",
                      headers={"content-type": "application/json", HDR: tok},
                      json={"delay": int(us)}, verify=False, timeout=10)
    return r.status_code, r.text[:300]


def write_eureka(ip: str, tok: str, us) -> tuple[int, str]:
    """Silently ignored by every device (CAST-flqtbd)."""
    r = requests.post(f"https://{ip}:8443/setup/set_eureka_info",
                      headers={"content-type": "application/json", HDR: tok},
                      json={"multizone": {"audio_output_delay": us}}, verify=False, timeout=10)
    return r.status_code, r.text[:300]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["get", "set", "demo", "probe"])
    ap.add_argument("--device", nargs="*", default=None)
    ap.add_argument("--us", type=float, default=50000)
    ap.add_argument("--values", nargs="*", type=float, default=[0, 200000, 250000, -1000])
    a = ap.parse_args()
    ips = ips_by_name()
    devs = a.device or DEFAULT
    for d in devs:
        ip, tok = ips[d.lower()], token(d)
        orig = read(ip)
        mz = multizone(ip)
        print(f"{d} ({ip}): audio_output_delay={orig} oem={mz.get('audio_output_delay_oem')} hdmi={mz.get('audio_output_delay_hdmi')}")
        if a.cmd == "get":
            continue
        try:
            if a.cmd == "set":
                print("  set", write(ip, tok, a.us), "->", read(ip))
            elif a.cmd == "demo":
                print("  set", a.us, write(ip, tok, a.us), "-> readback", read(ip))
                print("  restore", orig, write(ip, tok, orig), "-> readback", read(ip))
                assert read(ip) == orig
            else:
                for v in a.values:
                    print(f"  try {v}: {write(ip, tok, v)} -> readback {read(ip)}")
        finally:
            if a.cmd in ("probe",):
                print("  restore", orig, write(ip, tok, orig), "->", read(ip))
    return 0


if __name__ == "__main__":
    sys.exit(main())
