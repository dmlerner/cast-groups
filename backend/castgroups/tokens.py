"""Local Cast auth tokens from the Google home graph (glocaltokens).

Never prints or logs token values. Cache: ~/.local/share/cast-groups/tokens.json (0600).
CLI: python -m castgroups.tokens [--refresh] [--probe]
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

USERNAME = "you@example.com"
MASTER_TOKEN_PATH = Path(os.environ.get("CAST_MASTER_TOKEN", "~/.config/google-keep/.master_token")).expanduser()
STATE_DIR = Path(os.environ.get("CAST_GROUPS_STATE", "~/.local/share/cast-groups")).expanduser()
CACHE_PATH = STATE_DIR / "tokens.json"
MAX_AGE_S = 12 * 3600  # plan.md risk 5


def read_master_token() -> str:
    return MASTER_TOKEN_PATH.read_text().strip()


def _android_id() -> str:
    """Stable fake android id, persisted so Google sees one 'device'."""
    p = STATE_DIR / "android_id"
    if p.exists():
        return p.read_text().strip()
    import secrets
    aid = secrets.token_hex(8)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    p.write_text(aid)
    os.chmod(p, 0o600)
    return aid


def fetch_homegraph_tokens() -> dict:
    """Returns {device_id: {name, cast_id, model, token, ...}} for every home-graph device."""
    from glocaltokens.client import GLocalAuthenticationTokens

    client = GLocalAuthenticationTokens(
        username=USERNAME, master_token=read_master_token(), android_id=_android_id(),
        password="unused",  # glocaltokens 0.7.6 refuses to use master_token without a non-None password
    )
    hg = client.get_homegraph()
    if hg is None:
        raise RuntimeError("home graph fetch failed (master token rejected or network error)")
    out = {}
    for d in hg.home.devices:
        did = d.device_info.device_id
        out[did] = {
            "name": d.device_name,
            "device_id": did,
            "cast_id": d.device_info.agent_info.unique_id,
            "model": d.hardware.model,
            "token": d.local_auth_token or "",
        }
    return out


def _write_cache(devices: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CACHE_PATH.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"fetched_at": time.time(), "devices": devices}, f)
    os.replace(tmp, CACHE_PATH)


def load(refresh: bool = False, max_age: float = MAX_AGE_S) -> dict:
    """Cache-aware load. Returns {"fetched_at": ts, "devices": {device_id: {...}}}."""
    if not refresh and CACHE_PATH.exists():
        c = json.loads(CACHE_PATH.read_text())
        if time.time() - c["fetched_at"] < max_age:
            return c
    _write_cache(fetch_homegraph_tokens())
    return json.loads(CACHE_PATH.read_text())


def token_map(refresh: bool = False) -> dict:
    """{cast id -> token} and {name -> token} merged (only devices with a token)."""
    m = {}
    for d in load(refresh)["devices"].values():
        if d["token"]:
            m[d["cast_id"]] = d["token"]
            m[d["name"]] = d["token"]
    return m


def get_token(key: str) -> str | None:
    return token_map().get(key)


def _age(ts: float) -> str:
    s = int(time.time() - ts)
    return f"{s // 3600}h{(s % 3600) // 60:02d}m"


def probe(ip: str, token: str, timeout: float = 5.0) -> int:
    """GET /setup/bluetooth/status with the token. Read-only. Returns HTTP status."""
    import requests
    import urllib3
    urllib3.disable_warnings()
    r = requests.get(
        f"https://{ip}:8443/setup/bluetooth/status",
        headers={"cast-local-authorization-token": token},
        verify=False, timeout=timeout,
    )
    return r.status_code


def main(argv: list[str]) -> int:
    c = load(refresh="--refresh" in argv)
    age = _age(c["fetched_at"])
    for d in sorted(c["devices"].values(), key=lambda d: d["name"].lower()):
        print(f"{d['name']:<34} {d['model']:<28} cast_id={d['cast_id']}  "
              f"token={'yes' if d['token'] else 'NO '}  age={age}")
    if "--probe" in argv:
        from .discover import mdns_ips
        # home-graph ids differ from mDNS ids: match on friendly name (fn)
        by_name = {n.lower(): ip for n, ip in mdns_ips().values()}
        for d in sorted(c["devices"].values(), key=lambda d: d["name"].lower()):
            if not d["token"]:
                continue
            ip = by_name.get(d["name"].lower())
            if not ip:
                print(f"probe {d['name']:<30} not on LAN via mDNS")
                continue
            try:
                print(f"probe {d['name']:<30} {ip:<15} -> {probe(ip, d['token'])}")
            except Exception as e:  # noqa: BLE001
                print(f"probe {d['name']:<30} {ip:<15} -> {type(e).__name__}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
