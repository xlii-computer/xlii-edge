"""Tests for the keyless deps-dev card (xlii/stock_plugins/deps-dev.md,
xlii/instrument_scripts/deps_dev.py) and the Google wave-2 seat/task loadouts
(gemini-music on dj + film.toml, gemini-study on scribe, osv + deps-dev on
doctor).

Every test runs against a loopback HTTP server (XLII_DEPS_DEV_BASE); nothing
reaches api.deps.dev."""

from __future__ import annotations

import contextlib
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from xlii.instrument_scripts import deps_dev as dd
from xlii.plugin import Plugin


class FakeDepsDev:
    def __init__(self) -> None:
        self.routes: dict[str, tuple[int, Any]] = {}
        self.requests: list[str] = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:
                pass

            def do_GET(self) -> None:
                fake.requests.append(self.path)
                status, body = fake.routes.get(self.path, (404, {"message": "not found"}))
                raw = json.dumps(body).encode("utf-8")
                self.send_response(status)
                if status in (301, 302, 307, 308):
                    self.send_header("Location", "https://evil.example/x")
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}/v3alpha"
        threading.Thread(
            target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        ).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def deps_api(monkeypatch):
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    srv = FakeDepsDev()
    monkeypatch.setenv("XLII_DEPS_DEV_BASE", srv.base)
    try:
        yield srv
    finally:
        srv.close()


def _run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = dd.main(argv)
    return code, out.getvalue(), err.getvalue()


# source: spec proposals/antigravity-google-parity.md (deps-dev card is keyless, read-only, and fences output as untrusted)
def test_deps_dev_card_manifest_is_keyless_observe_and_untrusted():
    from xlii.plugin import parse_frontmatter

    p = Plugin(id="deps-dev")
    meta, _ = parse_frontmatter(p.read_raw())
    m = p.manifest()
    assert not meta.get("requires_key") and meta.get("effect") == "read-only"
    assert [a.id for a in m.actions] == ["package", "version"]
    for a in m.actions:
        assert a.risk == "act"
        assert a.untrusted_output is True
        assert a.plan is False


# source: spec proposals/antigravity-google-parity.md (deps-dev package queries versions and OpenSSF Scorecard health)
def test_package_fetches_versions_and_openssf_scorecard(deps_api):
    deps_api.routes["/v3alpha/systems/PYPI/packages/requests"] = (
        200,
        {
            "packageKey": {"system": "PYPI", "name": "requests"},
            "versions": [
                {"versionKey": {"version": "2.31.0"}, "isDefault": False, "publishedAt": "2023-05-22T15:12:00Z"},
                {"versionKey": {"version": "2.32.3"}, "isDefault": True, "publishedAt": "2024-05-29T10:00:00Z"},
            ],
        },
    )
    deps_api.routes["/v3alpha/systems/PYPI/packages/requests/versions/2.32.3"] = (
        200,
        {
            "licenses": ["Apache-2.0"],
            "advisoryKeys": [],
            "relatedProjects": [
                {"projectKey": {"id": "github.com/psf/requests"}, "relationType": "SOURCE_REPO"}
            ],
        },
    )
    deps_api.routes["/v3alpha/projects/github.com%2Fpsf%2Frequests"] = (
        200,
        {
            "openIssuesCount": 142,
            "starsCount": 52000,
            "forksCount": 9300,
            "scorecard": {
                "date": "2026-10-01",
                "overallScore": 8.4,
                "checks": [
                    {"name": "Code-Review", "score": 10},
                    {"name": "Branch-Protection", "score": 3},
                ],
            },
        },
    )
    code, out, err = _run(["package", "--ecosystem", "pypi", "--package", "requests"])
    assert code == 0, err
    assert "deps.dev: pypi/requests" in out
    assert "default version: 2.32.3" in out
    assert "source repo: github.com/psf/requests" in out
    assert "OpenSSF Scorecard: 8.4/10 (2026-10-01)" in out
    assert "low/failing checks: Branch-Protection=3" in out


# source: spec proposals/antigravity-google-parity.md (deps-dev version queries licenses, advisories, and transitive dependency graph)
def test_version_fetches_advisories_and_dependency_graph_counts(deps_api):
    deps_api.routes["/v3alpha/systems/NPM/packages/%40babel%2Fcore/versions/7.24.0"] = (
        200,
        {
            "publishedAt": "2024-03-01T00:00:00Z",
            "isDefault": True,
            "licenses": ["MIT"],
            "advisoryKeys": [{"id": "GHSA-1234-5678-90ab"}],
            "links": [{"label": "HOMEPAGE", "url": "https://babel.dev/"}],
        },
    )
    deps_api.routes["/v3alpha/systems/NPM/packages/%40babel%2Fcore/versions/7.24.0:dependencies"] = (
        200,
        {
            "nodes": [
                {"versionKey": {"system": "NPM", "name": "@babel/core", "version": "7.24.0"}, "relation": "SELF"},
                {"versionKey": {"system": "NPM", "name": "@babel/parser", "version": "7.24.0"}, "relation": "DIRECT"},
                {"versionKey": {"system": "NPM", "name": "@babel/types", "version": "7.24.0"}, "relation": "INDIRECT"},
            ],
            "edges": [{"fromNode": 0, "toNode": 1, "requirement": "^7.24.0"}],
        },
    )
    code, out, err = _run(["version", "--ecosystem", "npm", "--package", "@babel/core", "--version", "7.24.0"])
    assert code == 0, err
    assert "deps.dev: npm/@babel/core@7.24.0" in out
    assert "licenses: MIT" in out
    assert "advisories (1): GHSA-1234-5678-90ab" in out
    assert "dependency graph: 1 direct, 1 indirect (2 total)" in out
    assert "@babel/parser@7.24.0" in out


# source: invariant deps-dev validates inputs, refuses redirects, and respects HouseDark
def test_validation_redirect_and_house_dark_refusals(deps_api, monkeypatch):
    code, _out, err = _run(["package", "--ecosystem", "conda", "--package", "numpy"])
    assert code == 1 and "ecosystem must be one of" in err
    code, _out, err = _run(["package", "--ecosystem", "pypi", "--package", "../etc/passwd"])
    assert code == 1 and ".." in err
    code, _out, err = _run(["version", "--ecosystem", "pypi", "--package", "requests", "--version", "bad ver"])
    assert code == 1 and "control characters or spaces" in err

    deps_api.routes["/v3alpha/systems/PYPI/packages/redir"] = (302, {})
    code, _out, err = _run(["package", "--ecosystem", "pypi", "--package", "redir"])
    assert code == 1 and "redirected" in err

    monkeypatch.setattr("xlii.power.house_is_dark", lambda: True)
    code, _out, err = _run(["package", "--ecosystem", "pypi", "--package", "requests"])
    assert code == 1 and "dark" in err.lower()


# source: spec proposals/antigravity-google-parity.md (gemini-music on dj + film.toml, gemini-study on scribe, osv + deps-dev on doctor)
def test_wave2_loadouts_wire_gemini_music_gemini_study_osv_and_deps_dev():
    from xlii.seat_caps import document_cards_only
    from xlii.stock_seats import CORE_SEATS, STOCK_SEATS, stock_loadout
    from xlii.tasks.store import load_stock_pipeline

    dj = STOCK_SEATS["dj"]
    assert "gemini-music" in stock_loadout(dj)
    assert "GOOGLE MUSIC." in dj.role and "gemini-music generate-clip" in dj.role

    scribe = STOCK_SEATS["scribe"]
    assert "gemini-study" in stock_loadout(scribe)
    assert document_cards_only(stock_loadout(scribe))
    assert "LONG FILES." in scribe.role and "gemini-study ask" in scribe.role

    doctor = CORE_SEATS["doctor"]
    assert stock_loadout(doctor) == ["osv", "deps-dev"]
    assert doctor.plugins is True and doctor.loadout_only is True
    assert "DEPENDENCIES:" in doctor.role and "deps-dev" in doctor.role and "osv" in doctor.role

    film = load_stock_pipeline("film")
    assert "gemini-music" in film.description
    track_param = next(p for p in film.params if p.name == "track")
    assert "gemini-music" in track_param.help
