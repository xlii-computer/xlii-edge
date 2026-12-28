"""Offline tests for paperbot full weather forecast (now + today + hours + days; speak-easy #81).

source: xlii/stock_plugins/open-meteo.md, xlii/pool_sources.py, xlii/paperbot_desk.py
"""

from __future__ import annotations

import http.client
import http.server
import json
import threading
import urllib.parse
import urllib.request
import pytest

from xlii import paperbot_desk, plugin_call, pool_sources, radio, url_safe
from xlii.plugin import install_stock_cards


def _start_server(handler_cls):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    server.daemon_threads = True
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}", thread


def _route_open_meteo_to_loopback(monkeypatch, base_url: str) -> None:
    real_http_connect = http.client.HTTPConnection.connect

    def _guard_http(self):
        if self.host != "127.0.0.1":
            raise AssertionError(f"test must never connect outside loopback; attempted {self.host}")
        return real_http_connect(self)

    def _forbid_https(self):
        raise AssertionError(f"test must never make live HTTPS requests; attempted {self.host}")

    monkeypatch.setattr(http.client.HTTPConnection, "connect", _guard_http)
    monkeypatch.setattr(http.client.HTTPSConnection, "connect", _forbid_https)

    real_validate = url_safe.validate_url_host
    parsed_ok = urllib.parse.urlparse(base_url)

    def _wrapped_validate(url: str):
        p = urllib.parse.urlparse(url)
        if p.hostname in ("geocoding-api.open-meteo.com", "api.open-meteo.com"):
            return None
        if p.hostname == parsed_ok.hostname and p.port == parsed_ok.port and p.scheme == "http":
            return None
        return real_validate(url)

    monkeypatch.setattr(url_safe, "validate_url_host", _wrapped_validate)
    monkeypatch.setattr(plugin_call, "validate_url_host", _wrapped_validate)

    real_open = plugin_call._open_plugin_url

    def _rewriting_open(req, timeout, *, check_host=True):
        url = req.full_url
        if url.startswith("https://api.open-meteo.com/v1/forecast"):
            url = url.replace("https://api.open-meteo.com/v1/forecast", f"{base_url}/forecast", 1)
            req = urllib.request.Request(url, data=req.data, headers=dict(req.header_items()), method=req.get_method())
        return real_open(req, timeout, check_host=check_host)

    monkeypatch.setattr(plugin_call, "_open_plugin_url", _rewriting_open)


def _sample_open_meteo_payload() -> dict:
    # 15 hourly points starting 2026-12-19T22:00 so cutoff at 23:00 yields 12 hours
    hourly_times = [
        "2026-12-19T22:00",
        "2026-12-19T23:00",
        "2026-12-20T00:00",
        "2026-12-20T01:00",
        "2026-12-20T02:00",
        "2026-12-20T03:00",
        "2026-12-20T04:00",
        "2026-12-20T05:00",
        "2026-12-20T06:00",
        "2026-12-20T07:00",
        "2026-12-20T08:00",
        "2026-12-20T09:00",
        "2026-12-20T10:00",
        "2026-12-20T11:00",
        "2026-12-20T12:00",
    ]
    return {
        "latitude": 12.34,
        "longitude": -56.78,
        "timezone": "Etc/UTC",
        "current_weather": {
            "temperature": 5.0,          # 41 °F
            "windspeed": 16.0934,        # 10 mph
            "winddirection": 315.0,      # NW
            "weathercode": 0,            # Clear sky
            "time": "2026-12-19T23:00",
        },
        "current": {
            "time": "2026-12-19T23:00",
            "temperature_2m": 5.0,       # 41 °F
            "apparent_temperature": 2.0, # 36 °F
            "relative_humidity_2m": 64,
            "weather_code": 0,
            "wind_speed_10m": 16.0934,   # 10 mph
            "wind_direction_10m": 315.0, # NW
        },
        "hourly": {
            "time": hourly_times,
            "temperature_2m": [0.0 + i * 0.5 for i in range(len(hourly_times))],
            "precipitation_probability": [0, 5, 10, 15, 20, 25, 30, 10, 0, 0, 5, 10, 15, 20, 25],
            "weather_code": [0, 0, 1, 2, 3, 61, 61, 2, 1, 0, 0, 0, 1, 2, 3],
            "wind_speed_10m": [10.0] * len(hourly_times),
        },
        "daily": {
            "time": [
                "2026-12-19",
                "2026-12-20",
                "2026-12-21",
                "2026-12-22",
                "2026-12-23",
                "2026-12-24",
                "2026-12-25",
            ],
            "weather_code": [2, 0, 61, 3, 71, 1, 0],
            "temperature_2m_max": [10.0, 12.0, 8.0, 6.0, 2.0, 9.0, 11.0],
            "temperature_2m_min": [0.0, 2.0, 1.0, -1.0, -4.0, 0.0, 3.0],
            "precipitation_probability_max": [20, 5, 80, 30, 70, 10, 0],
            "sunrise": [f"2026-12-{19 + i}T07:21" for i in range(7)],
            "sunset": [f"2026-12-{19 + i}T16:32" for i in range(7)],
        },
    }


def test_one_open_meteo_pool_call_feeds_now_today_hours_days_without_coordinates(tmp_path, monkeypatch):
    """source: spec speak-easy #81 (one open-meteo call per pool pass populates now with humidity
    and wind_dir, today, next 12 hours, and next 5 days through paperbot's weather wire, using
    real Vault and loopback stand-in, with zero coordinates anywhere on disk or on the wire)."""
    from xlii import plugin as plugin_mod
    from xlii import power as power_mod
    from xlii import vault as vault_mod

    cfg_dir = tmp_path / "cfg"
    pdir = tmp_path / "plugins"
    rdir = cfg_dir / "radio"
    cfg_dir.mkdir()
    pdir.mkdir()
    rdir.mkdir()

    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("XLII_POWER_FILE", str(tmp_path / "power"))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    monkeypatch.setattr(plugin_mod, "PLUGINS_DIR", pdir)
    monkeypatch.setattr(radio, "state_dir", lambda: rdir)
    monkeypatch.setattr(power_mod, "house_is_dark", lambda: False)

    # Real Vault in a scratch file (no keyring)
    pytest.importorskip("cryptography")
    monkeypatch.setattr(vault_mod, "VAULT_FILE", tmp_path / "vault.enc")
    monkeypatch.setattr(vault_mod, "KEY_FILE", tmp_path / ".vault-key")
    monkeypatch.delenv(vault_mod.ENV_VAR, raising=False)
    monkeypatch.delenv(vault_mod.ENV_VAR_LEGACY, raising=False)
    monkeypatch.setattr(vault_mod, "_KEYRING_DEAD", threading.Event())
    monkeypatch.setattr(vault_mod, "_read_keyring_key", lambda: None)
    monkeypatch.setattr(vault_mod, "_write_keyring_key", lambda _k: False)
    v = vault_mod.Vault.unlock(create_if_missing=True)
    v.set("open-meteo", "OPEN_METEO_PLACE", "Sampletown")
    v.set("open-meteo", "OPEN_METEO_LAT", "12.34")
    v.set("open-meteo", "OPEN_METEO_LON", "-56.78")

    install_stock_cards(["open-meteo"])
    pool_sources.register_pool_source("open-meteo", base=rdir)

    seen_requests: list[dict[str, list[str]]] = []

    class _ForecastHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            seen_requests.append(qs)
            raw = json.dumps(_sample_open_meteo_payload()).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *_a):
            pass

    server, base_url, _t = _start_server(_ForecastHandler)
    try:
        _route_open_meteo_to_loopback(monkeypatch, base_url)
        stats = pool_sources.refresh_registered_sources(now=1_700_000_000.0, force=True, base=rdir)
    finally:
        server.shutdown()
        server.server_close()

    # Exactly ONE open-meteo call per pool pass
    assert stats["fetched"] == 1
    assert stats["errors"] == 0
    assert len(seen_requests) == 1
    qs = seen_requests[0]
    assert "current" in qs
    assert "hourly" in qs
    assert "daily" in qs

    # Pool file on disk holds NO coordinates
    raw_pool = (rdir / pool_sources.READINGS_FILE).read_text(encoding="utf-8")
    assert "12.34" not in raw_pool
    assert "-56.78" not in raw_pool

    # Paperbot weather wire returns now (+ humidity, wind_dir), today, hours (12), days (5)
    monkeypatch.setattr(pool_sources, "fresh_weather", lambda **kw: pool_sources.fresh_readings(kind="weather", now=1_700_000_060.0, base=rdir)[0])
    doc, audit = paperbot_desk.run("paperbot", {"paper": 1, "cmd": "weather", "id": "w-fc"})
    assert audit == "weather ok"
    assert doc["ack"] == "weather"
    assert doc["id"] == "w-fc"

    w = doc["weather"]
    assert w["place"] == "Sampletown"
    assert w["units"] == "F"
    assert w["now"] == {
        "temp": 41,
        "feels": 36,
        "sky": "Clear sky",
        "wind": 10,
        "humidity": 64,
        "wind_dir": "NW",
    }
    assert w["today"] == {
        "high": 50,
        "low": 32,
        "rain": 20,
        "sky": "Partly cloudy",
        "sunrise": "7:21 AM",
        "sunset": "4:32 PM",
    }
    assert len(w["hours"]) == 12
    assert w["hours"][0] == {"h": "11 PM", "temp": 33, "rain": 5, "sky": "Clear sky"}
    assert w["hours"][1]["h"] == "12 AM"
    assert len(w["days"]) == 5
    assert w["days"][0] == {"day": "Sun", "high": 54, "low": 36, "rain": 5, "sky": "Clear sky"}
    assert w["days"][1] == {"day": "Mon", "high": 46, "low": 34, "rain": 80, "sky": "Slight rain"}
    assert "alert" not in w

    # Wire reply holds NO coordinates
    wire_text = json.dumps(doc)
    assert "12.34" not in wire_text
    assert "-56.78" not in wire_text


def test_compass_and_clock_formatting_helpers():
    """source: spec speak-easy #81 (compass direction and 12-hour clock helpers handle boundaries)."""
    assert pool_sources._compass_dir(0.0) == "N"
    assert pool_sources._compass_dir(359.0) == "N"
    assert pool_sources._compass_dir(90.0) == "E"
    assert pool_sources._compass_dir(225.0) == "SW"
    assert pool_sources._compass_dir(315.0) == "NW"
    assert pool_sources._compass_dir(None) == ""

    assert pool_sources._format_local_clock("2026-12-19T00:05", include_minutes=True) == "12:05 AM"
    assert pool_sources._format_local_clock("2026-12-19T07:21", include_minutes=True) == "7:21 AM"
    assert pool_sources._format_local_clock("2026-12-19T12:00", include_minutes=True) == "12:00 PM"
    assert pool_sources._format_local_clock("2026-12-19T16:32", include_minutes=True) == "4:32 PM"
    assert pool_sources._format_local_clock("2026-12-19T23:00", include_minutes=False) == "11 PM"
    assert pool_sources._format_local_clock("2026-12-20T00:00", include_minutes=False) == "12 AM"
