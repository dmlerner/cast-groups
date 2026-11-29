"""Cast-protocol side (pychromecast, port 8009 / the group's cast port): is the group playing, mute a member.

Short-lived connections: open, read or set, close. No token needed.
"""
from __future__ import annotations

import logging
import threading
import time
import uuid as uuidlib

import requests

from .discovery import Device

log = logging.getLogger(__name__)
IDLE_APPS = {None, "E8C28D3C"}  # no app / Backdrop
DEFAULT_MEDIA_RECEIVER = "CC1AD845"
ACTIVE_STATES = {"PLAYING", "BUFFERING", "PAUSED"}  # leaving would end these sessions


class CastError(Exception):
    pass


def _connect(dev: Device, cast_type: str, timeout: float):
    import pychromecast
    from pychromecast.const import SERVICE_TYPE_HOST
    from pychromecast.models import CastInfo, ServiceInfo

    try:
        u = uuidlib.UUID(dev.id)
    except ValueError:
        u = None
    info = CastInfo([ServiceInfo(SERVICE_TYPE_HOST, (dev.ip, dev.cast_port))], u, dev.model, dev.name,
                    dev.ip, dev.cast_port, cast_type, None)
    cc = pychromecast.Chromecast(cast_info=info, tries=1, timeout=timeout, retry_wait=1)
    cc.wait(timeout=timeout)
    if cc.status is None:
        cc.disconnect(timeout=2)
        raise CastError(f"{dev.name}: no receiver status")
    return cc


class CastControl:
    def __init__(self, timeout: float = 5.0, cache_s: float = 2.0):
        self.timeout = timeout
        self.cache_s = cache_s
        self._cache: tuple[float, tuple, bool] | None = None

    def group_playing(self, group: Device) -> bool:
        """True if an app (a cast session) runs on the group. Raises CastError if it cannot tell."""
        key = (group.ip, group.cast_port)
        if self._cache and self._cache[1] == key and time.time() - self._cache[0] < self.cache_s:
            return self._cache[2]
        try:
            cc = _connect(group, "group", self.timeout)
        except CastError:
            raise
        except Exception as e:  # noqa: BLE001  (pychromecast raises several kinds)
            raise CastError(f"group {group.name}: {type(e).__name__}") from e
        try:
            playing = self._session_active(cc)
        finally:
            cc.disconnect(timeout=2)
        self._cache = (time.time(), key, playing)
        return playing

    def _session_active(self, cc) -> bool:
        """An app is up AND its media is playing, buffering or paused. The Default Media Receiver stays up for a
        while after a stop with player_state IDLE; leaving then is harmless (seen live 2026-11-15)."""
        if cc.status.app_id in IDLE_APPS:
            return False
        mc = cc.media_controller
        got = threading.Event()

        class L:  # a MEDIA_STATUS with an empty list (no session) leaves mc.status untouched but still fires this
            def new_media_status(self, status):
                got.set()

            def load_media_failed(self, item, error_code):
                pass

        mc.register_status_listener(L())
        if mc.status.last_updated is None:
            try:
                mc.update_status()
            except Exception:  # noqa: BLE001  (channel still connecting: channel_connected asks anyway)
                pass
            if not got.wait(self.timeout) and mc.status.last_updated is None:
                raise CastError(f"app {cc.status.display_name!r} running, no media status")
        return mc.status.player_state in ACTIVE_STATES

    def forget(self) -> None:
        self._cache = None

    def set_muted(self, dev: Device, muted: bool) -> None:
        try:
            cc = _connect(dev, "audio", self.timeout)
        except CastError:
            raise
        except Exception as e:  # noqa: BLE001
            raise CastError(f"{dev.name}: {type(e).__name__}") from e
        try:
            cc.set_volume_muted(muted)
            t0 = time.time()
            while time.time() - t0 < self.timeout and bool(cc.status.volume_muted) != muted:
                time.sleep(0.2)
            if bool(cc.status.volume_muted) != muted:
                raise CastError(f"{dev.name}: mute={muted} not confirmed")
        finally:
            cc.disconnect(timeout=2)

    # ---------- click track (castgroups/clicks.py) ----------

    def _open(self, dev: Device, cast_type: str):
        try:
            return _connect(dev, cast_type, self.timeout)
        except CastError:
            raise
        except Exception as e:  # noqa: BLE001
            raise CastError(f"{dev.name}: {type(e).__name__}") from e

    def busy_and_volume(self, dev: Device) -> tuple[str | None, float]:
        """(what it is playing, or None when idle; its volume 0-1). An app left up after a stop counts as idle."""
        cc = self._open(dev, "audio")
        try:
            vol = float(cc.status.volume_level or 0.0)
            try:
                active = self._session_active(cc)
            except CastError:
                active = True  # an app is up and we cannot tell whether it plays: treat as busy
            return (cc.status.display_name or cc.status.app_id or "something") if active else None, vol
        finally:
            cc.disconnect(timeout=2)

    def set_volume(self, dev: Device, volume: float) -> None:
        cc = self._open(dev, "audio")
        try:
            cc.set_volume(volume)
            t0 = time.time()
            while time.time() - t0 < self.timeout and abs((cc.status.volume_level or 0.0) - volume) > 0.01:
                time.sleep(0.2)
        finally:
            cc.disconnect(timeout=2)

    def play_url(self, group: Device, url: str, mime: str, title: str) -> None:
        cc = self._open(group, "group")
        try:
            mc = cc.media_controller
            mc.play_media(url, mime, title=title)
            mc.block_until_active(timeout=self.timeout)
            if not mc.is_active:
                raise CastError(f"{group.name}: media did not start")
        finally:
            cc.disconnect(timeout=2)
        self.forget()

    def play_ytmusic(self, group: Device, list_id: str, video_id: str = "", start_s: float = 20.0) -> dict:
        """Start a YouTube Music playlist on the group (castgroups/ytmusic.py). Returns what started;
        raises CastError if nothing is buffering or playing within `start_s`."""
        from pychromecast.controllers.youtube import YouTubeController

        from . import ytmusic

        cc = self._open(group, "group")
        try:
            yt = YouTubeController()
            yt.supporting_app_id = ytmusic.APP_YTMUSIC
            cc.register_handler(yt)
            if cc.status.app_id != ytmusic.APP_YTMUSIC:
                cc.start_app(ytmusic.APP_YTMUSIC)
            t0 = time.time()
            while time.time() - t0 < self.timeout * 2 and cc.status.app_id != ytmusic.APP_YTMUSIC:
                time.sleep(0.2)
            if cc.status.app_id != ytmusic.APP_YTMUSIC:
                raise CastError(f"{group.name}: YouTube Music did not start")
            yt._screen_id = None
            t0 = time.time()
            while time.time() - t0 < self.timeout and not yt._screen_id:
                yt.update_screen_id()
                time.sleep(0.5)
            if not yt._screen_id:
                raise CastError(f"{group.name}: no YouTube screen id")
            try:
                ytmusic.play_list(yt._screen_id, list_id, video_id)
            except (requests.RequestException, ytmusic.LoungeError, KeyError, ValueError) as e:
                raise CastError(f"YouTube lounge: {type(e).__name__}") from e
            mc = cc.media_controller
            t0 = time.time()
            while time.time() - t0 < start_s:
                time.sleep(1)
                try:
                    mc.update_status()
                except Exception:  # noqa: BLE001
                    pass
                st = mc.status
                if st.player_state in ("BUFFERING", "PLAYING") and st.content_id:
                    return {"video": st.content_id, "title": st.title, "state": st.player_state}
            raise CastError(f"{group.name}: YouTube Music did not start playing")
        finally:
            cc.disconnect(timeout=2)
            self.forget()

    def stop_url(self, group: Device, url: str) -> bool:
        """Quit the Default Media Receiver on the group if it is still playing `url` (and nothing Alex cast since)."""
        cc = self._open(group, "group")
        try:
            if cc.status.app_id != DEFAULT_MEDIA_RECEIVER:
                return False
            mc = cc.media_controller
            if mc.status.last_updated is None:
                try:
                    mc.update_status()
                except Exception:  # noqa: BLE001
                    pass
                t0 = time.time()
                while time.time() - t0 < self.timeout and mc.status.last_updated is None:
                    time.sleep(0.1)
            if mc.status.content_id != url:
                return False
            cc.quit_app()
            return True
        finally:
            cc.disconnect(timeout=2)
            self.forget()
