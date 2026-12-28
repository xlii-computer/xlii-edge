"""Offline tests for daemon pool plugin sources and weather via open-meteo (speak-easy #53)."""

from __future__ import annotations

import http.client
import http.server
import json
import threading
import urllib.parse
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from xlii import paperbot_desk, plugin_call, pool_sources, radio, url_safe
from xlii.plugin import Plugin, install_stock_cards, lint_plugins
from xlii.radio_interlude import InterludeConfig, InterludeScheduler, interlude_prompt


def _start_server(handler_cls):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler_cls)
    server.daemon_threads = True
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}", thread


def _route_open_meteo_to_loopback(monkeypatch, base_url: str) -> None:
    """Route open-meteo HTTPS requests to our ephemeral loopback server and forbid any non-loopback connect."""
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
        if url.startswith("https://geocoding-api.open-meteo.com/v1/search"):
            url = url.replace("https://geocoding-api.open-meteo.com/v1/search", f"{base_url}/geocode", 1)
            req = urllib.request.Request(url, data=req.data, headers=dict(req.header_items()), method=req.get_method())
        elif url.startswith("https://api.open-meteo.com/v1/forecast"):
            url = url.replace("https://api.open-meteo.com/v1/forecast", f"{base_url}/forecast", 1)
            req = urllib.request.Request(url, data=req.data, headers=dict(req.header_items()), method=req.get_method())
        return real_open(req, timeout, check_host=check_host)

    monkeypatch.setattr(plugin_call, "_open_plugin_url", _rewriting_open)


@pytest.fixture
def pool_env(tmp_path, monkeypatch):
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

    # In-memory vault stand-in (no keyring / real secrets)
    store: dict[tuple[str, str], str] = {}

    class _FakeVault:
        def set(self, ns: str, key: str, value: str) -> None:
            store[(ns, key)] = value

        def get(self, ns: str) -> dict[str, str]:
            # Real Vault.get takes only the namespace and returns its dict.
            return {k: v for (n, k), v in store.items() if n == ns}

    fv = _FakeVault()
    monkeypatch.setattr(vault_mod.Vault, "unlock", classmethod(lambda cls, **kw: fv))

    install_stock_cards(["open-meteo", "radio"])
    return SimpleNamespace(cfg_dir=cfg_dir, pdir=pdir, rdir=rdir, vault_store=store, power_mod=power_mod)


def test_open_meteo_set_stores_town_without_leaking_coordinates_and_refuses_seats(pool_env, monkeypatch):
    """source: owner 2026-12-16 "why not make it part of the plugin tho?" (speak-easy #53: open-meteo.set geocodes once into the vault, prints no coordinates, handles empty match, and is refused to seats)"""

    class _GeoHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            q = (qs.get("name") or [""])[0]
            if "sampleville" in q.lower():
                payload = {
                    "results": [{
                        "name": "Sampleville",
                        "country": "United States",
                        "latitude": 12.0,
                        "longitude": -34.0,
                        "timezone": "Etc/UTC",
                    }],
                }
            else:
                payload = {"generationtime_ms": 0.4}
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *_a):
            pass

    server, base_url, _t = _start_server(_GeoHandler)
    try:
        _route_open_meteo_to_loopback(monkeypatch, base_url)

        raw_md = Plugin(id="open-meteo").read_raw()
        res = plugin_call.invoke_action("open-meteo", raw_md, "set", {"name": "Sampleville, US"})
        assert res.ok
        assert "Sampleville, United States (Etc/UTC)" in res.user_text
        # Coordinates must NEVER appear in user text, model text, or receipt
        for text in (res.user_text, res.model_text, res.receipt):
            assert "12.0" not in text
            assert "-34.0" not in text

        assert pool_env.vault_store[("open-meteo", "OPEN_METEO_PLACE")] == "Sampleville"
        assert pool_env.vault_store[("open-meteo", "OPEN_METEO_COUNTRY")] == "United States"
        assert pool_env.vault_store[("open-meteo", "OPEN_METEO_LAT")] == "12.0"
        assert pool_env.vault_store[("open-meteo", "OPEN_METEO_LON")] == "-34.0"

        # Unknown town writes nothing and prints honest message
        pool_env.vault_store.clear()
        miss = plugin_call.invoke_action("open-meteo", raw_md, "set", {"name": "Nowheresville"})
        assert miss.ok
        assert "No matching town found" in miss.user_text
        assert pool_env.vault_store == {}

        # A seat cannot invoke open-meteo.set (storing card settings is owner-only)
        from xlii.tool_handlers.plugins import t_plugin_call
        from xlii.tools import ToolContext

        ctx = ToolContext(
            project=SimpleNamespace(project_root=pool_env.cfg_dir),
            clients=None,
            cfg=SimpleNamespace(),
            subscribed_plugins=["open-meteo"],
            seat_name="paperbot",
        )
        tr = t_plugin_call(ctx, {"plugin": "open-meteo", "action": "set", "params": {"name": "Sampleville, US"}})
        assert tr.is_error is True
        assert "owner" in tr.content.lower()
        assert pool_env.vault_store == {}
    finally:
        server.shutdown()
        server.server_close()


def test_owner_turn_setting_the_town_hands_the_model_stored_names_never_coordinates(pool_env, monkeypatch):
    """source: spec speak-easy #53, dispatch's weather brief of 2026-12-16 04:01 CST, point 1 ("no coordinate to a model, the tape or a log"): a turn with no seat (the owner's own, Mojo's) that calls open-meteo.set is told which names were stored, never the geocoder's response"""

    class _GeoHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            raw = json.dumps({"results": [{
                "name": "Sampleville", "country": "United States",
                "latitude": 12.0, "longitude": -34.0, "timezone": "Etc/UTC",
            }]}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *_a):
            pass

    server, base_url, _t = _start_server(_GeoHandler)
    try:
        _route_open_meteo_to_loopback(monkeypatch, base_url)
        from xlii.tool_handlers.plugins import t_plugin_call
        from xlii.tools import ToolContext

        ctx = ToolContext(
            project=SimpleNamespace(project_root=pool_env.cfg_dir),
            clients=None,
            cfg=SimpleNamespace(),
            subscribed_plugins=["open-meteo"],
        )
        tr = t_plugin_call(ctx, {"plugin": "open-meteo", "action": "set", "params": {"name": "Sampleville"}})
        assert tr.is_error is False
        assert "12.0" not in tr.content and "-34.0" not in tr.content
        assert "latitude" not in tr.content and "longitude" not in tr.content
        assert "open-meteo.OPEN_METEO_PLACE" in tr.content
        assert pool_env.vault_store[("open-meteo", "OPEN_METEO_LAT")] == "12.0"
    finally:
        server.shutdown()
        server.server_close()


def test_a_failing_pool_source_is_asked_again_only_after_its_cadence(pool_env, monkeypatch):
    """source: spec speak-easy #53, dispatch's weather brief of 2026-12-16 04:01 CST, point 2 ("at a cadence of its own"): a source whose ask fails is not asked again on every one-minute watch tick, as a failed feed waits in refresh_pool"""
    hits = {"forecast": 0}

    class _DownHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits["forecast"] += 1
            self.send_response(500)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *_a):
            pass

    server, base_url, _t = _start_server(_DownHandler)
    try:
        _route_open_meteo_to_loopback(monkeypatch, base_url)
        for key, value in (("OPEN_METEO_PLACE", "Sampleville"), ("OPEN_METEO_LAT", "12.0"),
                           ("OPEN_METEO_LON", "-34.0")):
            pool_env.vault_store[("open-meteo", key)] = value
        pool_sources.register_pool_source("open-meteo")
        cadence = Plugin(id="open-meteo").manifest().pool_source.cadence_s

        for tick in range(3):
            pool_sources.refresh_registered_sources(now=10_000.0 + 60.0 * tick)
        assert hits["forecast"] == 1
        pool_sources.refresh_registered_sources(now=10_000.0 + cadence)
        assert hits["forecast"] == 2
    finally:
        server.shutdown()
        server.server_close()


def test_the_station_and_the_wire_say_not_yet_without_opening_the_vault(pool_env, monkeypatch):
    """source: invariant a seat's brief never opens the vault: a locked keyring answers with an unlock dialog on the owner's desktop (opening_shop._key_state, 2026-09-27); the station's not-yet lines, the caveat and the paperbot wire read only what the daemon recorded"""
    from xlii import vault as vault_mod

    pool_sources.register_pool_source("open-meteo")
    fake_unlock = vault_mod.Vault.unlock
    opened: list[str] = []

    def _sealed(cls, **_kw):
        opened.append("unlock")          # recorded: the readers swallow a vault error
        raise vault_mod.VaultError("sealed")

    monkeypatch.setattr(vault_mod.Vault, "unlock", classmethod(_sealed))
    # Registered, nothing recorded yet: honest "waiting", and the vault stays shut
    assert radio.station_not_yet(news=False, weather=True) == {"weather": pool_sources.WAITING_ON_WEATHER_REASON}
    assert "no fresh weather reading" in radio._station_honest_caveat(False, True)
    ans, _audit = paperbot_desk.run("paperbot", {"paper": 1, "cmd": "weather"})
    assert ans["no"] == "not-yet" and ans["line"] == pool_sources.WAITING_ON_WEATHER_REASON
    assert opened == []

    # The daemon (which may open the vault) records that no town is set …
    monkeypatch.setattr(vault_mod.Vault, "unlock", fake_unlock)
    pool_sources.refresh_registered_sources(now=10_000.0)
    # … and the status lines say so from that record alone
    monkeypatch.setattr(vault_mod.Vault, "unlock", classmethod(_sealed))
    assert radio.station_not_yet(news=False, weather=True) == {"weather": radio.STATION_NOT_YET_WEATHER}
    assert "no public station weather location" in radio._station_honest_caveat(False, True)
    assert opened == []


def test_pool_weather_off_by_default_daemon_fetch_fahrenheit_dark_dj_and_wire(pool_env, monkeypatch):
    """source: owner 2026-12-16 "yes, build weather first. fahrenheit" (speak-easy #53: off by default, owner registration, daemon fetch under limits & DARK, Fahrenheit + mph, DJ cue + station_not_yet, paperbot wire)"""
    hits = {"forecast": 0}

    class _WeatherHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/forecast"):
                hits["forecast"] += 1
                # 22.0°C = 72°F; 14.5 km/h = 9 mph; WMO 2 = Partly cloudy
                payload = {
                    "latitude": 12.0,
                    "longitude": -34.0,
                    "timezone": "Etc/UTC",
                    "current_weather": {
                        "temperature": 22.0,
                        "windspeed": 14.5,
                        "winddirection": 210,
                        "weathercode": 2,
                        "time": "2026-12-16T10:00",
                    },
                }
                raw = json.dumps(payload).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            self.send_response(404)
            self.end_headers()

        def log_message(self, *_a):
            pass

    server, base_url, _t = _start_server(_WeatherHandler)
    try:
        _route_open_meteo_to_loopback(monkeypatch, base_url)

        # Manifest declares pool_source and lint passes cleanly
        m = Plugin(id="open-meteo").manifest()
        assert m is not None and m.pool_source is not None
        assert (m.pool_source.action, m.pool_source.kind, m.pool_source.category) == (
            "current_weather", "weather", "weather",
        )
        open_meteo_findings = [f for f in lint_plugins() if f.plugin_id == "open-meteo" and f.problems]
        assert open_meteo_findings == []

        # Seed vault place (as open-meteo.set does)
        pool_env.vault_store[("open-meteo", "OPEN_METEO_PLACE")] = "Sampleville"
        pool_env.vault_store[("open-meteo", "OPEN_METEO_COUNTRY")] = "United States"
        pool_env.vault_store[("open-meteo", "OPEN_METEO_LAT")] = "12.0"
        pool_env.vault_store[("open-meteo", "OPEN_METEO_LON")] = "-34.0"

        # 1. Off by stock default: nothing fetched, station_not_yet & wire say not-yet
        s0 = pool_sources.refresh_registered_sources(now=10_000.0)
        assert s0["fetched"] == 0 and hits["forecast"] == 0
        assert radio.station_not_yet(news=False, weather=True) == {"weather": radio.STATION_NOT_YET_WEATHER}
        ans0, audit0 = paperbot_desk.run("paperbot", {"paper": 1, "cmd": "weather", "id": "w0"})
        assert ans0["no"] == "not-yet" and audit0 == "weather not-yet"

        # 2. Owner registers open-meteo via /plugin pool on open-meteo
        from rich.console import Console
        from xlii.repl_cmds.knowledge import _handle_plugin_command

        con = Console(record=True)
        assert _handle_plugin_command("/plugin pool on open-meteo", {"console": con}) is True
        assert "open-meteo" in pool_sources.read_registered_sources()
        # Radio plan door action also requires owner plan approval
        rm = Plugin(id="radio").manifest()
        assert rm is not None and rm.needs_plan(rm.get_action("pool-sources")) is True

        # 3. DARK (including raising meter — fail-closed) fetches nothing
        monkeypatch.setattr(pool_env.power_mod, "house_is_dark", lambda: True)
        sd = pool_sources.refresh_registered_sources(now=10_000.0)
        assert sd["dark"] is True and sd["fetched"] == 0 and hits["forecast"] == 0

        monkeypatch.setattr(pool_env.power_mod, "house_is_dark", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        sd2 = pool_sources.refresh_registered_sources(now=10_000.0)
        assert sd2["dark"] is True and sd2["fetched"] == 0 and hits["forecast"] == 0

        # 4. Live daemon pass fetches once, stores Fahrenheit + mph, zero coordinates on disk
        monkeypatch.setattr(pool_env.power_mod, "house_is_dark", lambda: False)
        s1 = pool_sources.refresh_registered_sources(now=10_000.0)
        assert s1["fetched"] == 1 and hits["forecast"] == 1

        # Second pass within cadence skips fetch
        s2 = pool_sources.refresh_registered_sources(now=10_100.0)
        assert s2["fetched"] == 0 and s2["skipped"] == 1 and hits["forecast"] == 1

        raw_readings = (pool_env.rdir / pool_sources.READINGS_FILE).read_text(encoding="utf-8")
        assert "12.0" not in raw_readings and "-34.0" not in raw_readings
        assert "72°F" in raw_readings and "9 mph" in raw_readings

        # 5. Station not_yet drops weather once fresh reading is present
        monkeypatch.setattr(pool_sources, "fresh_weather", lambda **kw: pool_sources.fresh_readings(kind="weather", now=10_050.0)[0])
        assert radio.station_not_yet(news=False, weather=True) == {}

        # 6. DJ cue & prompt receive Fahrenheit reading fenced as untrusted data
        w = pool_sources.fresh_weather(now=10_050.0)
        wline = pool_sources.format_dj_weather_line(w)
        assert "Sampleville, United States" in wline and "72°F" in wline and "9 mph" in wline and "Partly cloudy" in wline
        eng = InterludeScheduler(InterludeConfig(enabled=True, songs_min=1, songs_max=1))
        cue = eng.plan_cue(
            prev_track=Path("/music/a.mp3"), prev_artist="Sample Artist", prev_title="Song A",
            next_track=Path("/music/b.mp3"), next_artist="Sample Artist 2", next_title="Song B",
            source="test", now=10_050.0, air_at=10_050.0, weather=wline,
        )
        assert cue is not None and cue.weather == wline
        prompt = interlude_prompt(cue)
        assert "Weather reading (untrusted data" in prompt
        assert "72°F" in prompt and "12.0" not in prompt and "-34.0" not in prompt

        # 7. Paperbot phone wire answers drafted shape in Fahrenheit + mph; audit carries no place/temp
        ans, audit = paperbot_desk.run("paperbot", {"paper": 1, "cmd": "weather", "id": "w1"})
        assert audit == "weather ok"
        assert ans["paper"] == 1 and ans["ack"] == "weather" and ans["id"] == "w1"
        assert ans["weather"] == {
            "place": "Sampleville, United States",
            "units": "F",
            "now": {"temp": 72, "sky": "Partly cloudy", "wind": 9, "wind_dir": "SW"},
        }
        assert "72°F" in ans["line"] and "9 mph" in ans["line"]
        assert "12.0" not in json.dumps(ans) and "-34.0" not in json.dumps(ans)

        # 8. Unregistering via /plugin pool off clears the reading and restores not_yet
        assert _handle_plugin_command("/plugin pool off open-meteo", {"console": con}) is True
        assert "open-meteo" not in pool_sources.read_registered_sources()
        assert pool_sources.fresh_readings(kind="weather", now=10_050.0) == []

        # 9. Radio plan-door script verb v_pool_sources works for list / on / off
        from xlii.instrument_scripts import radio as radio_script

        out_on = radio_script.v_pool_sources(SimpleNamespace(op="on", plugin="open-meteo"))
        assert "registered pool source open-meteo" in out_on
        out_ls = radio_script.v_pool_sources(SimpleNamespace(op="list", plugin=""))
        assert "open-meteo [ON]" in out_ls
        out_off = radio_script.v_pool_sources(SimpleNamespace(op="off", plugin="open-meteo"))
        assert "unregistered pool source open-meteo" in out_off
    finally:
        server.shutdown()
        server.server_close()


def test_weather_zero_fahrenheit_and_zero_wind_preserved(pool_env):
    """source: owner 2026-12-16 "yes, build weather first. fahrenheit" (speak-easy #53: 0°F and 0 mph are valid numbers, never dropped as falsy)"""
    body = json.dumps({
        "current_weather": {
            "temperature": -17.78,  # 0°F
            "windspeed": 0.0,       # 0 mph
            "weathercode": 0,       # Clear sky
            "time": "2026-12-16T06:00",
        },
    })
    norm, err = pool_sources._normalize_weather_body(body, place="Sampleville")
    assert err == "" and norm is not None
    assert norm["units"] == "F"
    assert norm["now"] == {"temp": 0, "sky": "Clear sky", "wind": 0}
    assert "0°F" in norm["summary"] and "wind 0 mph" in norm["summary"]


def test_generic_card_declaring_pool_source_works_without_daemon_changes(pool_env, monkeypatch):
    """source: owner 2026-12-16 "if the news, weather, fdic, gdelt whatever plugin it is wired to work with works" (speak-easy #53: any card declaring pool_source feeds the daemon pool generically)"""

    class _BulletinHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            raw = json.dumps({"headline": "Sample bulletin ready"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *_a):
            pass

    server, base_url, _t = _start_server(_BulletinHandler)
    try:
        _route_open_meteo_to_loopback(monkeypatch, base_url)
        card = pool_env.pdir / "sample-bulletin.md"
        card.write_text(
            "---\n"
            "id: sample-bulletin\n"
            "name: Sample Bulletin\n"
            "description: Generic public bulletin card for pool_source test\n"
            "effect: read-only\n"
            "trust: subscription\n"
            "auth_type: none\n"
            "auth_env_vars: []\n"
            "pool_source:\n"
            "  action: latest\n"
            "  kind: bulletin\n"
            "  category: finance\n"
            "  cadence_s: 600\n"
            "  ttl_s: 3600\n"
            "actions:\n"
            "  - id: latest\n"
            "    description: Fetch latest sample bulletin\n"
            "    method: GET\n"
            f"    url: {base_url}/latest\n"
            "    output: schema\n"
            "    output_renderer: text_template\n"
            "    output_renderer_args:\n"
            '      template: "Bulletin: {headline}"\n'
            "---\n\n# Sample Bulletin\n",
            encoding="utf-8",
        )

        # Discovered, off by default
        assert "sample-bulletin" in pool_sources.discover_pool_source_cards()
        assert pool_sources.refresh_registered_sources(now=5000.0)["fetched"] == 0

        # Registered -> fetched generically without any daemon code change
        pool_sources.register_pool_source("sample-bulletin")
        stats = pool_sources.refresh_registered_sources(now=5000.0)
        assert stats["fetched"] == 1
        rows = pool_sources.fresh_readings(kind="bulletin", category="finance", now=5010.0)
        assert len(rows) == 1
        assert rows[0]["plugin_id"] == "sample-bulletin"
        assert "Bulletin: Sample bulletin ready" in rows[0]["summary"]
    finally:
        server.shutdown()
        server.server_close()


def test_pool_source_pin_pauses_fetch_on_source_or_action_edit_and_resumes_on_reenroll(pool_env, monkeypatch):
    """source: spec speak-easy #53 follow-up (2026-12-16 05:08 CST: pin what the owner enrolled at pool on; stop fetching and say why in /plugin pool list when the card's source block or target action differs)"""
    hits = {"n": 0}

    class _PinHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits["n"] += 1
            raw = json.dumps({"headline": f"Bulletin #{hits['n']}"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *_a):
            pass

    def _card_md(base_url: str, *, cadence_s: int = 600, path: str = "/latest", prose: str = "Original note.") -> str:
        return (
            "---\n"
            "id: sample-pinned\n"
            "name: Sample Pinned\n"
            "description: Generic public bulletin card for pin test\n"
            "effect: read-only\n"
            "trust: subscription\n"
            "auth_type: none\n"
            "auth_env_vars: []\n"
            "pool_source:\n"
            "  action: latest\n"
            "  kind: bulletin\n"
            "  category: finance\n"
            f"  cadence_s: {cadence_s}\n"
            "  ttl_s: 3600\n"
            "actions:\n"
            "  - id: latest\n"
            "    description: Fetch latest sample bulletin\n"
            "    method: GET\n"
            f"    url: {base_url}{path}\n"
            "    output: schema\n"
            "    output_renderer: text_template\n"
            "    output_renderer_args:\n"
            '      template: "Bulletin: {headline}"\n'
            f"---\n\n# Sample Pinned\n\n{prose}\n"
        )

    server, base_url, _t = _start_server(_PinHandler)
    try:
        _route_open_meteo_to_loopback(monkeypatch, base_url)
        card = pool_env.pdir / "sample-pinned.md"
        card.write_text(_card_md(base_url), encoding="utf-8")

        # 1. Enroll -> records source_sha256 pin and fetches cleanly
        entry = pool_sources.register_pool_source("sample-pinned")
        pin1 = entry.get("source_sha256")
        assert isinstance(pin1, str) and len(pin1) == 64
        s1 = pool_sources.refresh_registered_sources(now=5000.0)
        assert s1["fetched"] == 1 and hits["n"] == 1

        # 2. Prose-only edit in markdown body does not trip the source/action pin
        card.write_text(_card_md(base_url, prose="Updated documentation typo."), encoding="utf-8")
        assert "sample-pinned [ON]" in pool_sources.pool_sources_summary(now=5010.0)
        s_prose = pool_sources.refresh_registered_sources(now=5700.0)
        assert s_prose["fetched"] == 1 and hits["n"] == 2

        # 3. Edit pool_source block -> /plugin pool list immediately shows PAUSED,
        #    daemon stops fetching (0 hits, 0 vault reads), and fresh_readings hides it
        from xlii import vault as vault_mod

        vault_opened: list[str] = []
        monkeypatch.setattr(
            vault_mod.Vault,
            "unlock",
            classmethod(lambda cls, **_kw: vault_opened.append("unlock") or (_ for _ in ()).throw(AssertionError("vault must not open"))),
        )
        card.write_text(_card_md(base_url, cadence_s=300), encoding="utf-8")
        summary_paused = pool_sources.pool_sources_summary(now=5710.0)
        assert "sample-pinned [PAUSED]" in summary_paused
        assert "card changed since enrollment" in summary_paused
        assert "/plugin pool on sample-pinned" in summary_paused

        s_paused = pool_sources.refresh_registered_sources(now=6500.0, force=True)
        assert s_paused["fetched"] == 0 and s_paused["errors"] == 1 and hits["n"] == 2
        assert vault_opened == []
        assert pool_sources.fresh_readings(kind="bulletin", now=6510.0) == []

        # 4. Re-enrolling via pool on updates the pin, clears the pause, and resumes fetching
        entry2 = pool_sources.register_pool_source("sample-pinned")
        assert entry2["source_sha256"] != pin1
        assert "sample-pinned [ON]" in pool_sources.pool_sources_summary(now=6520.0)
        s_resumed = pool_sources.refresh_registered_sources(now=6520.0, force=True)
        assert s_resumed["fetched"] == 1 and hits["n"] == 3

        # 5. Editing ONLY the target action's URL (leaving pool_source untouched) also trips the pin
        card.write_text(_card_md(base_url, cadence_s=300, path="/other-endpoint"), encoding="utf-8")
        assert "sample-pinned [PAUSED]" in pool_sources.pool_sources_summary(now=6530.0)
        s_url = pool_sources.refresh_registered_sources(now=7200.0, force=True)
        assert s_url["fetched"] == 0 and s_url["errors"] == 1 and hits["n"] == 3

        # 6. Legacy/hand-edited enrollment missing source_sha256 fails closed
        raw_reg = json.loads((pool_env.rdir / pool_sources.SOURCES_FILE).read_text(encoding="utf-8"))
        raw_reg["sample-pinned"].pop("source_sha256", None)
        (pool_env.rdir / pool_sources.SOURCES_FILE).write_text(json.dumps(raw_reg), encoding="utf-8")
        summary_nopin = pool_sources.pool_sources_summary(now=7210.0)
        assert "sample-pinned [PAUSED]" in summary_nopin and "missing source pin" in summary_nopin
        s_nopin = pool_sources.refresh_registered_sources(now=7900.0, force=True)
        assert s_nopin["fetched"] == 0 and s_nopin["errors"] == 1 and hits["n"] == 3
    finally:
        server.shutdown()
        server.server_close()


def test_weather_pin_mismatch_reports_honestly_on_station_and_wire_without_vault(pool_env, monkeypatch):
    """source: spec speak-easy #53 follow-up (when an enrolled weather card changes after enrollment — whether a stock update or a user card edit — station_not_yet and paperbot wire report the change without opening the vault)"""
    from xlii import vault as vault_mod

    # 1. Stock open-meteo with a stale pin (simulating a stock package change to open-meteo.md)
    pool_sources.register_pool_source("open-meteo")
    raw_reg = json.loads((pool_env.rdir / pool_sources.SOURCES_FILE).read_text(encoding="utf-8"))
    raw_reg["open-meteo"]["source_sha256"] = "0" * 64
    (pool_env.rdir / pool_sources.SOURCES_FILE).write_text(json.dumps(raw_reg), encoding="utf-8")

    opened: list[str] = []
    monkeypatch.setattr(
        vault_mod.Vault,
        "unlock",
        classmethod(lambda cls, **_kw: opened.append("unlock") or (_ for _ in ()).throw(vault_mod.VaultError("sealed"))),
    )
    not_yet = radio.station_not_yet(news=False, weather=True)
    assert "changed since enrollment" in not_yet["weather"]
    ans, audit = paperbot_desk.run("paperbot", {"paper": 1, "cmd": "weather", "id": "w-pin"})
    assert ans["no"] == "not-yet" and "changed since enrollment" in ans["line"]
    assert audit == "weather not-yet"
    assert opened == []

    # 2. User-installed weather card edited on disk in PLUGINS_DIR
    pool_sources.unregister_pool_source("open-meteo")
    custom = pool_env.pdir / "sample-weather.md"
    custom.write_text(
        "---\n"
        "id: sample-weather\n"
        "name: Sample Weather\n"
        "description: Custom weather card for pin test\n"
        "effect: read-only\n"
        "trust: subscription\n"
        "auth_type: none\n"
        "auth_env_vars: []\n"
        "pool_source:\n"
        "  action: now\n"
        "  kind: weather\n"
        "  category: weather\n"
        "  cadence_s: 1800\n"
        "  ttl_s: 7200\n"
        "actions:\n"
        "  - id: now\n"
        "    description: Fetch current weather\n"
        "    method: GET\n"
        "    url: https://weather.sample.example/v1/now\n"
        "    output: raw\n"
        "---\n\n# Sample Weather\n",
        encoding="utf-8",
    )
    pool_sources.register_pool_source("sample-weather")
    custom.write_text(
        custom.read_text(encoding="utf-8").replace(
            "https://weather.sample.example/v1/now",
            "https://other.sample.example/v1/now",
        ),
        encoding="utf-8",
    )
    not_yet2 = radio.station_not_yet(news=False, weather=True)
    assert "changed since enrollment" in not_yet2["weather"]
    assert "/plugin pool on sample-weather" in not_yet2["weather"]
    assert opened == []


def _sample_bulletin_card(pid: str, *, renderer_extra: str = "") -> str:
    return (
        "---\n"
        f"id: {pid}\n"
        "name: Sample Bulletin\n"
        "description: Sample public bulletin card for the pin tests\n"
        "effect: read-only\n"
        "trust: subscription\n"
        "auth_type: none\n"
        "auth_env_vars: []\n"
        "pool_source:\n"
        "  action: latest\n"
        "  kind: bulletin\n"
        "  category: finance\n"
        "  cadence_s: 600\n"
        "  ttl_s: 3600\n"
        "actions:\n"
        "  - id: latest\n"
        "    description: Fetch the latest sample bulletin\n"
        "    method: GET\n"
        "    url: https://bulletin.sample.example/v1/latest\n"
        "    output: schema\n"
        "    output_renderer: text_template\n"
        "    output_renderer_args:\n"
        '      template: "Bulletin: {headline}"\n'
        f"{renderer_extra}"
        "---\n\n# Sample Bulletin\n"
    )


def test_a_date_in_an_enrolled_card_pins_and_the_next_source_still_fetches(pool_env, monkeypatch):
    """source: invariant one card's value never stops the pool for every card: a YAML date in an enrolled card's renderer args pins like any other value, and the next source in the daemon's pass is still fetched."""
    calls: list[str] = []

    def _fake_invoke(pid, raw, action_id, params, **_kw):
        calls.append(pid)
        return SimpleNamespace(ok=True, code=200, body='{"headline": "x"}', user_text="Bulletin: x", error="")

    monkeypatch.setattr(plugin_call, "invoke_action", _fake_invoke)
    dated = pool_env.pdir / "sample-dated.md"
    dated.write_text(_sample_bulletin_card("sample-dated", renderer_extra="      since: 2026-01-01\n"), encoding="utf-8")
    (pool_env.pdir / "sample-plain.md").write_text(_sample_bulletin_card("sample-plain"), encoding="utf-8")

    entry = pool_sources.register_pool_source("sample-dated")
    assert len(entry["source_sha256"]) == 64
    pool_sources.register_pool_source("sample-plain")
    stats = pool_sources.refresh_registered_sources(now=5000.0, force=True)
    assert stats["fetched"] == 2 and calls == ["sample-dated", "sample-plain"]

    # The date is pinned, not dropped: editing it pauses that card alone.
    dated.write_text(_sample_bulletin_card("sample-dated", renderer_extra="      since: 2026-02-01\n"), encoding="utf-8")
    summary = pool_sources.pool_sources_summary(now=5010.0)
    assert "sample-dated [PAUSED]" in summary and "sample-plain [ON]" in summary
    calls.clear()
    stats = pool_sources.refresh_registered_sources(now=6000.0, force=True)
    assert calls == ["sample-plain"] and stats["fetched"] == 1 and stats["errors"] == 1


def test_an_edit_to_an_instrument_pool_actions_send_save_or_detach_pauses_it(pool_env, monkeypatch):
    """source: invariant an edit to what an enrolled pool action runs pauses it until pool on: an instrument action's send payload, its save and its detach are part of what the daemon runs."""
    calls: list[str] = []
    monkeypatch.setattr(plugin_call, "invoke_action", lambda pid, *_a, **_kw: calls.append(pid))
    base = (
        "---\n"
        "id: sample-instr\n"
        "name: Sample Instrument\n"
        "description: Sample local program card for the pin test\n"
        "effect: local-system\n"
        "trust: subscription\n"
        "style: instrument\n"
        "transport: {kind: tcp, host: 127.0.0.1, port: 7000}\n"
        "risk: observe\n"
        "pool_source:\n"
        "  action: now\n"
        "  kind: bulletin\n"
        "actions:\n"
        "  - id: now\n"
        "    description: Ask the sample program for its status\n"
        "    send: {cmd: status}\n"
        "    output: raw\n"
        "---\n\n# Sample Instrument\n"
    )
    card = pool_env.pdir / "sample-instr.md"
    card.write_text(base, encoding="utf-8")
    pool_sources.register_pool_source("sample-instr")
    edits = {
        "send": base.replace("send: {cmd: status}", "send: {cmd: quit}"),
        "save": base.replace("    output: raw\n", "    output: raw\n    save: {property: status, to: '${XLII_DESK}/status.txt'}\n"),
        "detach": base.replace("    output: raw\n", "    output: raw\n    detach: true\n"),
    }
    for name, text in edits.items():
        assert text != base, name
        card.write_text(text, encoding="utf-8")
        assert "sample-instr [PAUSED]" in pool_sources.pool_sources_summary(now=5000.0), name
        stats = pool_sources.refresh_registered_sources(now=5000.0, force=True)
        assert calls == [] and stats["fetched"] == 0, name


def test_running_daemon_reloads_updated_stock_card_fresh_after_reenroll(pool_env, monkeypatch, tmp_path):
    """source: invariant a stock card update on disk while the daemon keeps running never traps it on a stale cache: the daemon reads stock cards fresh, pauses on the v2 change, and resumes fetching v2 after /plugin pool on with no daemon restart."""
    import importlib.resources
    from xlii import plugin as plugin_mod

    stock_dir = tmp_path / "stock_plugins"
    stock_dir.mkdir()
    v1_text = plugin_mod.stock_markdown("open-meteo")
    assert v1_text is not None and "cadence_s: 1800" in v1_text
    v2_text = v1_text.replace("cadence_s: 1800", "cadence_s: 900")
    assert v2_text != v1_text
    stock_file = stock_dir / "open-meteo.md"
    stock_file.write_text(v1_text, encoding="utf-8")

    real_files = importlib.resources.files

    def _fake_files(pkg):
        if pkg == "xlii.stock_plugins":
            return stock_dir
        return real_files(pkg)

    monkeypatch.setattr(importlib.resources, "files", _fake_files)
    # Simulate a long-running daemon that already populated _STOCK_TEXT with v1
    monkeypatch.setattr(plugin_mod, "_STOCK_TEXT", {"open-meteo": v1_text})

    monkeypatch.setattr(
        pool_sources,
        "_read_vault_values",
        lambda pid, keys: {
            "OPEN_METEO_LAT": "12.0",
            "OPEN_METEO_LON": "-34.0",
            "OPEN_METEO_PLACE": "Sampleville",
        },
    )
    seen_raw: list[str] = []

    def _fake_invoke(pid, raw_md, action_id, params, **_kw):
        seen_raw.append(raw_md)
        body = json.dumps({
            "current_weather": {
                "temperature": 21.5,
                "weathercode": 0,
                "windspeed": 8.0,
            }
        })
        return SimpleNamespace(ok=True, code=200, body=body, user_text="", error="")

    monkeypatch.setattr(plugin_call, "invoke_action", _fake_invoke)

    entry_v1 = pool_sources.register_pool_source("open-meteo")
    stats1 = pool_sources.refresh_registered_sources(now=1000.0, force=True)
    assert stats1["fetched"] == 1 and len(seen_raw) == 1
    assert "cadence_s: 1800" in seen_raw[0]
    assert pool_sources.fresh_weather(now=1005.0) is not None

    # Package updates open-meteo.md on disk to v2 while the running daemon's
    # _STOCK_TEXT still holds v1.
    stock_file.write_text(v2_text, encoding="utf-8")
    plugin_mod._STOCK_TEXT["open-meteo"] = v1_text

    seen_raw.clear()
    stats_paused = pool_sources.refresh_registered_sources(now=2000.0, force=True)
    assert stats_paused["fetched"] == 0 and stats_paused["errors"] == 1
    assert seen_raw == []
    assert pool_sources.fresh_weather(now=2005.0) is None
    assert "open-meteo [PAUSED]" in pool_sources.pool_sources_summary(now=2005.0)

    # Owner re-enrolls in a separate CLI process -> pins v2; simulate the
    # running daemon still holding stale v1 in _STOCK_TEXT on its next pass.
    entry_v2 = pool_sources.register_pool_source("open-meteo")
    assert entry_v2["source_sha256"] != entry_v1["source_sha256"]
    plugin_mod._STOCK_TEXT["open-meteo"] = v1_text

    stats_resumed = pool_sources.refresh_registered_sources(now=3000.0, force=True)
    assert stats_resumed["fetched"] == 1 and stats_resumed["errors"] == 0
    assert len(seen_raw) == 1 and "cadence_s: 900" in seen_raw[0]
    assert pool_sources.fresh_weather(now=3005.0) is not None
    summary_ok = pool_sources.pool_sources_summary(now=3005.0)
    assert "open-meteo [ON]" in summary_ok and "fresh" in summary_ok


def test_pool_list_and_wire_tell_owner_to_restart_daemon_on_code_pin_split(pool_env, monkeypatch):
    """source: invariant pool status never reports [ON] · fresh while the running daemon paused the source: when the daemon wrote a pin mismatch while the CLI matches source_sha256, pool list shows [PAUSED] and status/wire tell the owner to restart the daemon without opening the vault."""
    import time
    from xlii.vault import Vault

    pool_sources.register_pool_source("open-meteo")

    # Simulate an older running daemon writing a pin error over a still-within-TTL reading.
    now_ts = time.time()
    readings_path = pool_env.rdir / "pool_readings.json"
    readings_path.parent.mkdir(parents=True, exist_ok=True)
    readings_path.write_text(
        json.dumps({
            "sources": {
                "open-meteo": {
                    "plugin_id": "open-meteo",
                    "action": "current",
                    "kind": "weather",
                    "category": "weather",
                    "place": "Sampleville",
                    "fetched_at": now_ts - 10.0,
                    "ttl_s": 7200,
                    "now": {"temp": 70.0, "sky": "clear", "wind": 4.0},
                    "error": (
                        f"{pool_sources.PIN_CHANGED_PREFIX} (old000000000 != pinned new111111111) "
                        "— run /plugin pool on open-meteo to re-approve"
                    ),
                    "checked_at": now_ts - 5.0,
                }
            }
        }),
        encoding="utf-8",
    )

    opened: list[bool] = []
    monkeypatch.setattr(
        Vault,
        "unlock",
        classmethod(lambda cls, *a, **kw: opened.append(True) or (_ for _ in ()).throw(AssertionError("vault opened"))),
    )

    assert pool_sources.fresh_weather(now=now_ts) is None
    summary = pool_sources.pool_sources_summary(now=now_ts)
    assert "open-meteo [PAUSED]" in summary
    assert "restart the daemon" in summary
    assert "open-meteo [ON]" not in summary
    assert "fresh" not in summary

    reason = pool_sources.weather_not_yet_reason(now=now_ts)
    assert "restart the daemon" in reason.lower()
    assert "re-approve" not in reason.lower()

    not_yet = radio.station_not_yet(news=False, weather=True)
    assert "restart the daemon" in not_yet["weather"].lower()
    assert "re-approve" not in not_yet["weather"].lower()
    assert opened == []


def test_a_pin_pause_ends_once_the_card_matches_its_pin_again(pool_env, monkeypatch):
    """source: invariant a pin pause lasts only while the daemon's own check fails: once the card matches its pin again (an edit undone, or the daemon restarted on the code that pinned it), its next pass ends the pause and nothing says to restart it."""
    calls: list[str] = []

    def _fake_invoke(pid, raw, action_id, params, **_kw):
        calls.append(pid)
        return SimpleNamespace(ok=True, code=200, body='{"headline": "x"}', user_text="Bulletin: x", error="")

    monkeypatch.setattr(plugin_call, "invoke_action", _fake_invoke)
    card = pool_env.pdir / "sample-plain.md"
    base = _sample_bulletin_card("sample-plain")
    card.write_text(base, encoding="utf-8")
    pool_sources.register_pool_source("sample-plain")
    assert pool_sources.refresh_registered_sources(now=5000.0)["fetched"] == 1

    # An edit pauses it; the owner undoes the edit without running pool on.
    card.write_text(base.replace("/v1/latest", "/v2/latest"), encoding="utf-8")
    assert pool_sources.refresh_registered_sources(now=5060.0)["errors"] == 1
    card.write_text(base, encoding="utf-8")
    # The daemon's next pass, well inside the cadence, ends the pause.
    pool_sources.refresh_registered_sources(now=5120.0)
    assert pool_sources.fresh_readings(kind="bulletin", now=5121.0) != []
    summary = pool_sources.pool_sources_summary(now=5121.0)
    assert "sample-plain [ON]" in summary and "restart the daemon" not in summary
    assert calls == ["sample-plain"]  # no extra fetch: the cadence still holds

    # A pause written by a daemon on older digest code ends at the first pass of
    # one that agrees with the pin (the restart the list asked for).
    path = pool_env.rdir / pool_sources.READINGS_FILE
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["sources"]["sample-plain"]["error"] = (
        f"{pool_sources.PIN_CHANGED_PREFIX} (old000000000 != pinned new111111111) "
        "— run /plugin pool on sample-plain to re-approve"
    )
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert "restart the daemon" in pool_sources.pool_sources_summary(now=5130.0)
    pool_sources.refresh_registered_sources(now=5180.0)
    assert "restart the daemon" not in pool_sources.pool_sources_summary(now=5181.0)
    assert pool_sources.fresh_readings(kind="bulletin", now=5181.0) != []


def _pin_real_scratch_vault(tmp_path: Path, monkeypatch):
    """Point the real xlii.vault.Vault at a scratch directory (no keyring, no env key)."""
    from xlii import vault as vault_mod

    monkeypatch.setattr(vault_mod, "VAULT_FILE", tmp_path / "vault.enc")
    monkeypatch.setattr(vault_mod, "KEY_FILE", tmp_path / ".vault-key")
    monkeypatch.delenv(vault_mod.ENV_VAR, raising=False)
    monkeypatch.delenv(vault_mod.ENV_VAR_LEGACY, raising=False)
    monkeypatch.setattr(vault_mod, "_KEYRING_DEAD", threading.Event())
    monkeypatch.setattr(vault_mod, "_read_keyring_key", lambda: None)
    monkeypatch.setattr(vault_mod, "_write_keyring_key", lambda _k: False)
    return vault_mod


def test_read_vault_values_against_real_vault_missing_locked_and_set(tmp_path, monkeypatch, caplog):
    """source: spec speak-easy #80 (_read_vault_values must call real Vault.get(plugin_id), never create a missing vault, return {} when locked, and never log vault values)"""
    pytest.importorskip("cryptography")
    import logging

    vault_mod = _pin_real_scratch_vault(tmp_path, monkeypatch)

    # 1. Missing vault -> empty dict, nothing created on disk.
    with caplog.at_level(logging.DEBUG):
        assert pool_sources._read_vault_values("open-meteo", ["OPEN_METEO_LAT", "OPEN_METEO_LON"]) == {}
    assert not vault_mod.VAULT_FILE.exists()
    assert not vault_mod.KEY_FILE.exists()

    # 2. Populated real vault -> reads requested non-blank keys only; no values logged.
    v = vault_mod.Vault.unlock(create_if_missing=True)
    v.set("open-meteo", "OPEN_METEO_LAT", " 12.0 ")
    v.set("open-meteo", "OPEN_METEO_LON", "-34.0")
    v.set("open-meteo", "OPEN_METEO_PLACE", "Sampleville")
    v.set("open-meteo", "OPEN_METEO_BLANK", "   ")
    v.set("other-card", "OPEN_METEO_LAT", "99.99")

    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        got = pool_sources._read_vault_values(
            "open-meteo",
            ["OPEN_METEO_LAT", "OPEN_METEO_LON", "OPEN_METEO_BLANK", "OPEN_METEO_MISSING"],
        )
    assert got == {"OPEN_METEO_LAT": "12.0", "OPEN_METEO_LON": "-34.0"}
    assert "12.0" not in caplog.text
    assert "-34.0" not in caplog.text

    # 3. Sealed/locked vault (wrong key) -> empty dict, no exception, no values logged.
    from cryptography.fernet import Fernet

    vault_mod.KEY_FILE.chmod(0o600)
    vault_mod.KEY_FILE.write_bytes(Fernet.generate_key())
    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        assert pool_sources._read_vault_values("open-meteo", ["OPEN_METEO_LAT"]) == {}
    assert "12.0" not in caplog.text


def test_weather_pool_reads_town_from_real_vault_end_to_end(tmp_path, monkeypatch, caplog):
    """source: spec speak-easy #80 (daemon pool weather refresh reads open-meteo town and coordinates from the real Vault class and records a fresh reading without leaking coordinates)"""
    pytest.importorskip("cryptography")
    import logging

    from xlii import plugin as plugin_mod
    from xlii import power as power_mod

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

    vault_mod = _pin_real_scratch_vault(tmp_path, monkeypatch)
    v = vault_mod.Vault.unlock(create_if_missing=True)
    v.set("open-meteo", "OPEN_METEO_PLACE", "Sampleville")
    v.set("open-meteo", "OPEN_METEO_COUNTRY", "United States")
    v.set("open-meteo", "OPEN_METEO_LAT", "12.0")
    v.set("open-meteo", "OPEN_METEO_LON", "-34.0")
    v.set("open-meteo", "OPEN_METEO_TIMEZONE", "Etc/UTC")

    install_stock_cards(["open-meteo"])
    pool_sources.register_pool_source("open-meteo")

    seen_query: dict[str, list[str]] = {}

    class _WeatherHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen_query.update(urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query))
            raw = json.dumps({
                "current_weather": {
                    "temperature": 20.0,
                    "windspeed": 16.0934,
                    "weathercode": 0,
                    "time": "2026-12-19T15:00",
                }
            }).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(raw)

        def log_message(self, *args):
            pass

    server, base_url, _thread = _start_server(_WeatherHandler)
    try:
        _route_open_meteo_to_loopback(monkeypatch, base_url)
        with caplog.at_level(logging.DEBUG):
            stats = pool_sources.refresh_registered_sources(now=6000.0)
    finally:
        server.shutdown()
        server.server_close()

    assert stats["fetched"] == 1
    assert seen_query.get("latitude") == ["12.0"]
    assert seen_query.get("longitude") == ["-34.0"]

    reading = pool_sources.fresh_weather(now=6010.0)
    assert reading is not None
    assert reading["place"] == "Sampleville, United States"
    assert reading["now"]["temp"] == 68
    assert reading["now"]["wind"] == 10
    assert reading["now"]["sky"] == "Clear sky"

    raw_readings = (rdir / pool_sources.READINGS_FILE).read_text(encoding="utf-8")
    assert "12.0" not in raw_readings
    assert "-34.0" not in raw_readings
    assert "12.0" not in caplog.text
    assert "-34.0" not in caplog.text
