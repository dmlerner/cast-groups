"""CAST-grhpyj: add and remove one device from a fresh cg-test group, printing before/after read-back.

python -m spike.join_leave [--device "gym display"]
Read-back: eureka_info?params=multizone on the device, and mDNS (avahi-browse) Google-Cast-Group-* records.
No audio is played. The group exists only while the device is in it.
"""
from __future__ import annotations

import argparse
import time
import uuid as uuidlib

from spike.mz import groups, ips_by_name, join, leave, mdns_groups, show, token, wait_until


def mdns(label: str) -> None:
    print(f"  mDNS {label}:")
    for line in mdns_groups():
        print(f"    {line}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--device", default="gym display")
    a = ap.parse_args()
    ip = ips_by_name()[a.device.lower()]
    tok = token(a.device)
    u = str(uuidlib.uuid4())
    name = f"cg-test-{u[:4]}"
    print(f"device {a.device} ip {ip}; group {name} uuid {u}")

    print("BEFORE")
    show(a.device, ip)
    mdns("before")

    t = time.time()
    print(f"POST join_group -> {join(ip, tok, u, name)} in {time.time() - t:.2f}s")
    dt = wait_until(lambda: any(name in line for line in mdns_groups()), timeout=20, step=1)
    print(f"AFTER JOIN (advertised in mDNS after {dt and round(dt, 1)}s)")
    show(a.device, ip)
    mdns("after join")

    t = time.time()
    print(f"POST leave_group -> {leave(ip, tok, u)} in {time.time() - t:.2f}s")
    dt = wait_until(lambda: not any(name in line for line in mdns_groups()), timeout=20, step=1)
    print(f"AFTER LEAVE (gone from mDNS after {dt and round(dt, 1)}s)")
    show(a.device, ip)
    mdns("after leave")
    return 0 if not any(g["uuid"] == u for g in groups(ip)) else 1


if __name__ == "__main__":
    raise SystemExit(main())
