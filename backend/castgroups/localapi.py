"""The speakers' local setup API (docs/cast-local-api.md): eureka_info read, join_group, leave_group.

Tokens are looked up by friendly name; a 401 refetches them once and retries. Token values are never logged.
"""
from __future__ import annotations

import json
import logging
import threading
import time

import requests
import urllib3

from .discovery import Device

urllib3.disable_warnings()
log = logging.getLogger(__name__)
HDR = "cast-local-authorization-token"


class LocalApiError(Exception):
    pass


class HomeGraphTokens:
    """Tokens from castgroups.tokens (cache refetched when older than 12 h, or on refresh())."""

    MIN_REFRESH_S = 60.0

    def __init__(self):
        self._last_refresh = 0.0
        self._lock = threading.Lock()

    def get(self, name: str) -> str | None:
        from . import tokens
        return {k.lower(): v for k, v in tokens.token_map().items()}.get(name.lower())

    def refresh(self) -> bool:
        """Refetch from the home graph (at most once a minute). True if a fetch happened."""
        from . import tokens
        with self._lock:
            if time.time() - self._last_refresh < self.MIN_REFRESH_S:
                return False
            self._last_refresh = time.time()
            tokens.load(refresh=True)
            return True

    def age_s(self) -> float | None:
        from . import tokens
        try:
            return time.time() - json.loads(tokens.CACHE_PATH.read_text())["fetched_at"]
        except (OSError, ValueError, KeyError):
            return None


class LocalApi:
    def __init__(self, tokens, scheme: str = "https", timeout: float = 5.0,
                 read_timeout: float | None = None):
        self.tokens = tokens
        self.scheme = scheme
        self.timeout = timeout
        self.read_timeout = read_timeout or timeout  # eureka_info reads: short, a dead device must not stall state

    def _url(self, dev: Device, path: str) -> str:
        return f"{self.scheme}://{dev.ip}:{dev.setup_port}/setup/{path}"

    def multizone(self, dev: Device) -> dict | None:
        """`multizone` block of eureka_info (no token needed). None if the device has no multizone support.
        Raises requests.RequestException if unreachable."""
        r = requests.get(self._url(dev, "eureka_info?params=multizone"), verify=False,
                         timeout=self.read_timeout)
        r.raise_for_status()
        return r.json().get("multizone")

    def _post(self, dev: Device, path: str, body: dict, token_name: str | None = None) -> None:
        name = token_name or dev.name
        for attempt in (0, 1):
            tok = self.tokens.get(name)
            if tok is None and attempt == 0 and self.tokens.refresh():
                tok = self.tokens.get(name)
            if tok is None:
                raise LocalApiError(f"no local token for {name!r}")
            try:
                r = requests.post(self._url(dev, path), headers={HDR: tok, "content-type": "application/json"},
                                  data=json.dumps(body), verify=False, timeout=self.timeout)
            except requests.RequestException as e:
                raise LocalApiError(f"{name}: {type(e).__name__}") from e
            if r.status_code == 401 and attempt == 0:
                log.info("%s: 401 on %s, refetching tokens", name, path)
                self.tokens.refresh()
                continue
            if r.status_code != 200:
                raise LocalApiError(f"{name}: {path} answered {r.status_code}")
            return
        raise LocalApiError(f"{name}: token rejected")

    # token_name: the home-graph name whose token to use; a stereo pair's members have no entry of their own and take
    # the pair's (docs/cast-local-api.md).
    def join(self, dev: Device, uuid: str, name: str, token_name: str | None = None) -> None:
        self._post(dev, "multizone/join_group", {"uuid": uuid, "name": name, "leader": ""}, token_name)

    def set_delay(self, dev: Device, delay_us: int, token_name: str | None = None) -> None:
        self._post(dev, "multizone/set_audio_output_delay", {"delay": int(delay_us)}, token_name)

    def leave(self, dev: Device, uuid: str, token_name: str | None = None) -> None:
        self._post(dev, "multizone/leave_group", {"uuid": uuid}, token_name)
