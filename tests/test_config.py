"""Config/base URL tests (root-owned)."""
from __future__ import annotations

import json

import pytest

from ayla_cli import config
from ayla_cli.api.client import AylaClient


def test_normalize_base_url_strips_api_prefix() -> None:
    assert config.normalize_base_url("https://a.example.com/api/v1/") == "https://a.example.com"
    assert config.normalize_base_url("a.example.com:8100") == "http://a.example.com:8100"


def test_config_file_roundtrip(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "SESSION_PATH", tmp_path / "session.json")
    monkeypatch.delenv("AYLA_BASE_URL", raising=False)

    assert config.get_base_url() == config.DEFAULT_BASE_URL
    assert config.set_base_url("https://server.example.com/api/v1") == "https://server.example.com"
    assert config.get_base_url() == "https://server.example.com"
    payload = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert payload["base_url"] == "https://server.example.com"


def test_env_overrides_config(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(config, "SESSION_PATH", tmp_path / "session.json")
    config.set_base_url("https://from-file.example")
    monkeypatch.setenv("AYLA_BASE_URL", "https://from-env.example/api/v1")
    assert config.get_base_url() == "https://from-env.example"
    client = AylaClient(token_path=tmp_path / "session.json")
    try:
        assert client.base_url == "https://from-env.example"
        assert client.api_base == "https://from-env.example/api/v1"
    finally:
        client.close()


def test_invalid_base_url_rejected() -> None:
    with pytest.raises(ValueError):
        config.normalize_base_url("ftp://example.com")
