"""Spike helpers for the Cast local multizone API (CAST-grhpyj). Never prints tokens.

Run from backend/: ../backend/run spike <script> (or: cd backend && $VENV/bin/python -m spike.<name>).
"""
from __future__ import annotations

import json
import subprocess
import time

import requests
import urllib3

from castgroups.discover import mdns_ips
from castgroups.tokens import token_map

urllib3.disable_warnings()
HDR = "cast-local-authorization-token"


def ips_by_name() -> dict[str, str]:
    return {fn.lower(): ip for fn, ip in mdns_ips().values()}


def token(name: str) -> str | None:
    m = {k.lower(): v for k, v in token_map().items()}
    return m.get(name.lower())


def post(ip: str, path: str, body: dict, tok: str | None, port: int = 8443, scheme: str = "https",
         timeout: float = 10.0) -> tuple[int, str]:
    headers = {"content-type": "application/json"}
    if tok:
        headers[HDR] = tok
    r = requests.post(f"{scheme}://{ip}:{port}/setup/{path}", headers=headers, data=json.dumps(body),
                      verify=False, timeout=timeout)
    return r.status_code, r.text[:500]


def join(ip: str, tok: str | None, uuid: str, name: str, **extra) -> tuple[int, str]:
    body = {"uuid": uuid, "name": name, "leader": ""}
    body.update(extra)
    return post(ip, "multizone/join_group", body, tok)


def leave(ip: str, tok: str | None, uuid: str) -> tuple[int, str]:
    return post(ip, "multizone/leave_group", {"uuid": uuid}, tok)


def multizone(ip: str) -> dict:
    r = requests.get(f"https://{ip}:8443/setup/eureka_info?params=multizone", verify=False, timeout=10)
    return r.json().get("multizone", {})


def groups(ip: str) -> list[dict]:
    return multizone(ip).get("groups", [])


def show(label: str, ip: str) -> None:
    mz = multizone(ip)
    gs = [{k: g.get(k) for k in ("name", "uuid", "leader", "elected_leader", "cast_port", "multichannel_group")}
          for g in mz.get("groups", [])]
    print(f"  {label:<20} {ip:<15} groups={gs} dynamic={mz.get('dynamic_groups')}")


def mdns_groups() -> list[str]:
    """avahi-browse lines for Google-Cast-Group-* services: (name, host, ip, port, fn)."""
    out = subprocess.run(["avahi-browse", "-rtp", "_googlecast._tcp"], capture_output=True, text=True,
                         timeout=30).stdout
    res = []
    for line in out.splitlines():
        f = line.split(";")
        if f[0] == "=" and "Google-Cast-Group" in f[3] and f[2] == "IPv4":
            fn = next((t.strip('"')[3:] for t in f[9].split('" "') if t.strip('"').startswith("fn=")), "")
            res.append(f"{f[3]} host={f[6]} ip={f[7]} port={f[8]} fn={fn}")
    return sorted(set(res))


def wait_until(pred, timeout: float = 20.0, step: float = 0.5) -> float | None:
    t0 = time.time()
    while time.time() - t0 < timeout:
        if pred():
            return time.time() - t0
        time.sleep(step)
    return None
