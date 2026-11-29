import json
from castgroups import tokens


def test_token_map_uses_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(tokens, "CACHE_PATH", tmp_path / "t.json")
    monkeypatch.setattr(tokens, "STATE_DIR", tmp_path)
    tokens._write_cache({"d1": {"name": "n", "device_id": "d1", "cast_id": "c1", "model": "m", "token": "x"},
                         "d2": {"name": "w", "device_id": "d2", "cast_id": "c2", "model": "m", "token": ""}})
    m = tokens.token_map()
    assert m == {"c1": "x", "n": "x"}
    assert oct((tmp_path / "t.json").stat().st_mode & 0o777) == "0o600"
