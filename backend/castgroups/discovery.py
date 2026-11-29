"""Continuous mDNS browse of _googlecast._tcp. Devices are keyed on the cast id (TXT `id`); IPs change.

Groups (`md=Google Cast Group`) are kept apart, keyed on their uuid (TXT `id`, with dashes), at the leader's
IP and the group's cast port.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field, replace

log = logging.getLogger(__name__)
SERVICE = "_googlecast._tcp.local."
GROUP_MODEL = "Google Cast Group"


@dataclass(frozen=True)
class Device:
    id: str             # mDNS cast id (32 hex), or the group uuid for groups
    name: str           # friendly name (TXT fn)
    model: str          # TXT md
    ip: str
    cast_port: int = 8009
    setup_port: int = 8443
    online: bool = True
    last_seen: float = field(default=0.0, compare=False)

    @property
    def is_group(self) -> bool:
        return self.model == GROUP_MODEL


class StaticDiscovery:
    """A fixed device list (tests, or when mDNS is not wanted)."""

    def __init__(self, devices: list[Device] | None = None):
        self._devs = {d.id: d for d in devices or []}
        self.lock = threading.Lock()

    def put(self, dev: Device) -> None:
        with self.lock:
            self._devs[dev.id] = dev

    def mark_offline(self, did: str) -> None:
        with self.lock:
            if did in self._devs:
                self._devs[did] = replace(self._devs[did], online=False)

    def devices(self) -> dict[str, Device]:
        with self.lock:
            return {k: v for k, v in self._devs.items() if not v.is_group}

    def groups(self) -> dict[str, Device]:
        with self.lock:
            return {k: v for k, v in self._devs.items() if v.is_group and v.online}

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass


class Discovery(StaticDiscovery):
    """zeroconf ServiceBrowser; a device that disappears stays listed with online=False."""

    def __init__(self):
        super().__init__()
        self._names: dict[str, str] = {}  # service name -> id
        self.zc = None
        self.browser = None

    def start(self) -> None:
        from zeroconf import ServiceBrowser, Zeroconf

        self.zc = Zeroconf()
        self.browser = ServiceBrowser(self.zc, SERVICE, handlers=[self._on_change])

    def stop(self) -> None:
        if self.browser:
            self.browser.cancel()
        if self.zc:
            self.zc.close()

    def wait_ready(self, timeout: float = 4.0, settle: float = 1.5) -> None:
        """Blocks until no new device has shown up for `settle` s (at most `timeout` s)."""
        t0 = time.time()
        n, last = -1, time.time()
        while time.time() - t0 < timeout:
            cur = len(self._devs)
            if cur != n:
                n, last = cur, time.time()
            elif cur and time.time() - last > settle:
                return
            time.sleep(0.2)

    def _on_change(self, zeroconf, service_type, name, state_change) -> None:
        from zeroconf import ServiceStateChange

        if state_change is ServiceStateChange.Removed:
            did = self._names.get(name)
            if did:
                self.mark_offline(did)
            return
        # Resolve off the browser thread so one slow device does not hold up the others.
        threading.Thread(target=self._resolve, args=(zeroconf, service_type, name), daemon=True).start()

    def _resolve(self, zc, service_type, name) -> None:
        try:
            info = zc.get_service_info(service_type, name, 3000)
        except Exception as e:  # noqa: BLE001
            log.warning("resolve %s: %s", name, e)
            return
        if not info or not info.parsed_addresses():
            return
        p = {k.decode(): (v or b"").decode(errors="replace") for k, v in info.properties.items()}
        did = p.get("id")
        if not did:
            return
        ips = [a for a in info.parsed_addresses() if ":" not in a] or info.parsed_addresses()
        dev = Device(id=did, name=p.get("fn", ""), model=p.get("md", ""), ip=ips[0], cast_port=info.port or 8009,
                     online=True, last_seen=time.time())
        self._names[name] = did
        self.put(dev)
