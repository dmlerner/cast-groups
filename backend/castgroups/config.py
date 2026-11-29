"""Paths, settings.json and the API bearer token. Nothing here lives in Google Drive."""
from __future__ import annotations

import json
import os
import secrets
import uuid as uuidlib
from pathlib import Path

VERSION = "0.1.0"
CONFIG_DIR = Path(os.environ.get("CAST_GROUPS_CONFIG", "~/.config/cast-groups")).expanduser()
STATE_DIR = Path(os.environ.get("CAST_GROUPS_STATE", "~/.local/share/cast-groups")).expanduser()
DEFAULT_GROUP_NAME = "soundbar group"
ANCHOR_ID = "c3eb844accb90f27ab7fb8c58d3a7c14"  # soundbar (WiiM Amp Ultra), docs/devices.md
# Never listed: the LG TV's built-in cast (no multizone). Chromecasts are listed but hidden (api.md).
NEVER_LIST = {"7feb1d18083140d6b4d210f57bbf0e26"}
HIDDEN_MODELS = {"Chromecast"}  # mDNS md of the two Chromecasts with Google TV


def _write_private(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.replace(tmp, path)


class Settings:
    """~/.config/cast-groups/settings.json: {"group_name", "group_uuid", "speakers": {id: {"hidden", "position"}}}."""

    def __init__(self, path: Path | None = None):
        self.path = path or CONFIG_DIR / "settings.json"
        self.data: dict = json.loads(self.path.read_text()) if self.path.exists() else {}
        changed = False
        if not self.data.get("group_name"):
            self.data["group_name"] = DEFAULT_GROUP_NAME
            changed = True
        if not self.data.get("group_uuid"):  # made once, never again
            self.data["group_uuid"] = str(uuidlib.uuid4())
            changed = True
        self.data.setdefault("speakers", {})
        if changed:
            self.save()

    @property
    def group_name(self) -> str:
        return self.data["group_name"]

    @property
    def group_uuid(self) -> str:
        return self.data["group_uuid"]

    def speaker(self, sid: str) -> dict:
        return self.data["speakers"].get(sid, {})

    def set_speaker(self, sid: str, **kv) -> None:
        self.data["speakers"].setdefault(sid, {}).update(kv)
        self.save()

    def save(self) -> None:
        _write_private(self.path, json.dumps(self.data, indent=2) + "\n")


def api_token(path: Path | None = None) -> str:
    """The app's bearer token; created on first start (chmod 600)."""
    path = path or CONFIG_DIR / "token"
    if path.exists():
        return path.read_text().strip()
    tok = secrets.token_urlsafe(32)
    _write_private(path, tok + "\n")
    return tok
