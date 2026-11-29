"""mDNS discovery of Cast devices: {mDNS cast id -> (friendly name, ip)}. Never key on IP; DHCP changes it."""
from __future__ import annotations

import time

from zeroconf import ServiceBrowser, Zeroconf


def mdns_ips(timeout: float = 4.0) -> dict[str, tuple[str, str]]:
    found: dict[str, tuple[str, str]] = {}

    class L:
        def add_service(self, zc, t, name):
            info = zc.get_service_info(t, name, 3000)
            if info and info.properties.get(b"id") and info.parsed_addresses():
                found[info.properties[b"id"].decode()] = (
                    info.properties.get(b"fn", b"").decode(), info.parsed_addresses()[0])
        update_service = remove_service = lambda self, *a: None

    zc = Zeroconf()
    try:
        ServiceBrowser(zc, "_googlecast._tcp.local.", L())
        time.sleep(timeout)
    finally:
        zc.close()
    return found
