"""The osv card (proposals/antigravity-google-parity.md §4.4, phase A4):
known vulnerabilities in a project's locked dependencies from OSV.dev,
keyless — ``scan`` reads uv.lock (and package-lock.json where there is one),
``query`` asks about one package. Only packages from PyPI and npm are sent;
every answer is fenced as strangers' words.

Every test talks to a fake OSV on 127.0.0.1 (``XLII_OSV_BASE``, loopback
only — every process a test starts inherits the suite's dead port,
conftest); nothing reaches api.osv.dev."""

from __future__ import annotations

import contextlib
import io
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

import xlii.plugin as plugin_mod
from xlii.instrument_scripts import osv

UV_LOCK = '''version = 1
revision = 3
requires-python = ">=3.11"

[[package]]
name = "requests"
version = "2.31.0"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "urllib3"
version = "2.2.1"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "rich"
version = "13.7.1"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "myproject"
version = "0.1.0"
source = { editable = "." }

[[package]]
name = "internal-tools"
version = "1.0.0"
source = { registry = "https://pypi.corp.example/simple" }

[[package]]
name = "forked-lib"
version = "0.3.0"
source = { git = "https://github.com/someone/forked-lib?rev=abc#abc" }
'''

PACKAGE_LOCK_V3 = {
    "name": "site", "version": "1.0.0", "lockfileVersion": 3, "requires": True,
    "packages": {
        "": {"name": "site", "version": "1.0.0"},
        "node_modules/lodash": {"version": "4.17.20", "resolved": "https://registry.npmjs.org/lodash/-/lodash-4.17.20.tgz"},
        "node_modules/@babel/core": {"version": "7.24.0",
                                     "resolved": "https://registry.npmjs.org/@babel/core/-/core-7.24.0.tgz"},
        "node_modules/mine": {"resolved": "../mine", "link": True},
        "node_modules/private-pkg": {"version": "1.0.0", "resolved": "https://npm.corp.example/private-pkg-1.0.0.tgz"},
        "node_modules/a/node_modules/lodash": {"version": "4.17.20",
                                               "resolved": "https://registry.npmjs.org/lodash/-/lodash-4.17.20.tgz"},
    },
}

PACKAGE_LOCK_V1 = {
    "name": "old", "version": "1.0.0", "lockfileVersion": 1,
    "dependencies": {
        "minimist": {"version": "1.2.5", "resolved": "https://registry.npmjs.org/minimist/-/minimist-1.2.5.tgz",
                     "dependencies": {"left-pad": {"version": "1.3.0"}}},
        "local-thing": {"version": "file:../local-thing"},
    },
}

URLLIB3_ADV = {
    "id": "GHSA-34jh-p97f-mpxf", "aliases": ["CVE-2024-37891"],
    "summary": "urllib3's Proxy-Authorization request header isn't stripped during cross-origin redirects",
    "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:H/PR:H/UI:N/S:U/C:H/I:N/A:N"}],
    "database_specific": {"severity": "MODERATE"},
    "affected": [{"package": {"ecosystem": "PyPI", "name": "urllib3"},
                  "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "1.26.19"}]},
                             {"type": "ECOSYSTEM", "events": [{"introduced": "2.0.0"}, {"fixed": "2.2.2"}]}]}],
}
REQUESTS_ADV = {
    "id": "PYSEC-2024-99", "aliases": ["CVE-2024-35195"],
    "details": "Requests Session object does not verify requests after making first request with verify=False\nmore",
    "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:L/AC:H/PR:H/UI:R/S:U/C:H/I:H/A:N"}],
    "affected": [{"package": {"ecosystem": "PyPI", "name": "requests"},
                  "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "2.32.0"}]}]}],
}
OLD_ADV = {"id": "GHSA-old0-0000-0000", "withdrawn": "2024-01-01T00:00:00Z", "summary": "withdrawn one",
           "affected": [{"package": {"ecosystem": "PyPI", "name": "rich"}}]}
LODASH_ADV = {
    "id": "GHSA-35jh-r3h4-6jhm", "aliases": ["CVE-2021-23337"], "summary": "Command Injection in lodash",
    "severity": [{"type": "CVSS_V3", "score": "CVSS:3.1/AV:N/AC:L/PR:H/UI:N/S:U/C:H/I:H/A:H"}],
    "database_specific": {"severity": "HIGH"},
    "affected": [{"package": {"ecosystem": "npm", "name": "lodash"},
                  "ranges": [{"type": "SEMVER", "events": [{"introduced": "0"}, {"fixed": "4.17.21"}]}]}],
}
ADVISORIES = {a["id"]: a for a in (URLLIB3_ADV, REQUESTS_ADV, OLD_ADV, LODASH_ADV)}
HITS = {("PyPI", "urllib3", "2.2.1"): ["GHSA-34jh-p97f-mpxf"], ("PyPI", "requests", "2.31.0"): ["PYSEC-2024-99"],
        ("PyPI", "rich", "13.7.1"): ["GHSA-old0-0000-0000"], ("npm", "lodash", "4.17.20"): ["GHSA-35jh-r3h4-6jhm"]}


class FakeOSV:
    """``/v1/querybatch`` answers ids from HITS in the order asked,
    ``/v1/vulns/<id>`` the advisory, ``/v1/query`` full advisories. Every
    request is kept as ``(method, path, json body)``."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, str, Any]] = []
        self.page_once: set[tuple[str, str, str]] = set()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a: Any) -> None:
                pass

            def _send(self, status: int, payload: Any) -> None:
                raw = json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self) -> None:
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"null")
                fake.requests.append(("POST", self.path, body))
                if self.path == "/v1/querybatch":
                    results = []
                    for q in body["queries"]:
                        key = (q["package"]["ecosystem"], q["package"]["name"], q["version"])
                        ids = HITS.get(key, [])
                        if key in fake.page_once and not q.get("page_token"):
                            results.append({"vulns": [{"id": "GHSA-page-0000-0001", "modified": "x"}],
                                            "next_page_token": "p2"})
                            continue
                        results.append({"vulns": [{"id": i, "modified": "2024-06-17T00:00:00Z"} for i in ids]}
                                       if ids else {})
                    return self._send(200, {"results": results})
                if self.path == "/v1/query":
                    key = (body["package"]["ecosystem"], body["package"]["name"], body["version"])
                    return self._send(200, {"vulns": [ADVISORIES[i] for i in HITS.get(key, [])]})
                return self._send(404, {"code": 5, "message": "Not Found"})

            def do_GET(self) -> None:
                fake.requests.append(("GET", self.path, None))
                vid = self.path.rsplit("/", 1)[-1]
                if self.path.startswith("/v1/vulns/") and vid in ADVISORIES:
                    return self._send(200, ADVISORIES[vid])
                if vid == "GHSA-page-0000-0001":
                    return self._send(200, {**URLLIB3_ADV, "id": vid})
                return self._send(404, {"code": 5, "message": "Bug not found."})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def sent_names(self) -> list[str]:
        return [q["package"]["name"] for m, p, b in self.requests if p == "/v1/querybatch" for q in b["queries"]]


@pytest.fixture
def fake_osv(monkeypatch):
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: False)
    fake = FakeOSV()
    monkeypatch.setenv("XLII_OSV_BASE", fake.base)
    yield fake
    fake.close()


@pytest.fixture
def project(tmp_path):
    (tmp_path / "uv.lock").write_text(UV_LOCK, encoding="utf-8")
    return tmp_path


def _run(argv: list[str]) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = osv.main(argv)
    return code, out.getvalue().strip(), err.getvalue().strip()


def _manifest():
    from xlii.plugin import Plugin
    from xlii.plugin_manifest import parse_manifest

    return parse_manifest(Plugin(id="osv").read_raw())


# --------------------------------------------------------------------------- #
#  the card
# --------------------------------------------------------------------------- #

def test_the_card_passes_the_lint_keyless_with_every_answer_fenced():
    """source: spec proposals/antigravity-google-parity.md (A4 gate: xlii plugin --lint passes; osv untrusted_output: true, zero API key)"""
    findings = {f.plugin_id: f.problems for f in plugin_mod.lint_plugins() if f.origin == "stock"}
    assert findings["osv"] == []
    m = _manifest()
    assert m.is_instrument and m.effect == "read-only" and m.trust == "subscription" and m.plan is False
    assert m.action_ids == ["scan", "query"] and not plugin_mod.Plugin(id="osv").auth_env_vars()
    for aid in m.action_ids:
        a = m.get_action(aid)
        assert a.untrusted_output is True and a.risk == "act" and not m.needs_plan(a), aid
        assert a.argv[:4] == ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.osv", aid]
    assert m.get_action("scan").params["path"].kind == "path" and m.get_action("scan").params["path"].default == "."


def test_the_script_is_read_as_the_network_and_spends_nothing():
    """source: spec xlii/shellgate.py (a network card script run by hand is NETWORK; only capture-class scripts spend)"""
    from xlii.house_view import paid_actions
    from xlii.shellgate import NETWORK, NETWORK_INSTRUMENT_SCRIPTS, SPENDING_INSTRUMENT_SCRIPTS, classify_command

    assert "xlii.instrument_scripts.osv" in NETWORK_INSTRUMENT_SCRIPTS
    assert "xlii.instrument_scripts.osv" not in SPENDING_INSTRUMENT_SCRIPTS
    assert classify_command("python -P -m xlii.instrument_scripts.osv scan --path .") == NETWORK
    assert paid_actions("osv") == []


# --------------------------------------------------------------------------- #
#  the lockfiles
# --------------------------------------------------------------------------- #

def test_uv_lock_sends_only_pypi_packages_and_names_what_it_held_back(tmp_path):
    """source: spec proposals/antigravity-google-parity.md §4.4 (audit uv.lock dependencies) + uv's lockfile (source registry / editable / git)"""
    lock = osv.parse_uv_lock(UV_LOCK, tmp_path / "uv.lock")
    assert [(p.ecosystem, p.name, p.version) for p in lock.packages] == [
        ("PyPI", "requests", "2.31.0"), ("PyPI", "urllib3", "2.2.1"), ("PyPI", "rich", "13.7.1")]
    assert lock.held == {"editable": ["myproject"], "another index": ["internal-tools"], "git": ["forked-lib"]}


def test_the_repos_own_uv_lock_parses_and_holds_back_xlii_itself():
    """source: invariant the repo's own uv.lock parses — every PyPI package is sent, the project itself never"""
    root = Path(__file__).resolve().parents[1]
    lock = osv.parse_uv_lock((root / "uv.lock").read_text(encoding="utf-8"), root / "uv.lock")
    assert len(lock.packages) > 50 and all(p.ecosystem == "PyPI" for p in lock.packages)
    assert "xlii" not in {p.name for p in lock.packages} and lock.held.get("editable") == ["xlii"]


def test_package_lock_v3_and_v1_send_only_npm_registry_packages(tmp_path):
    """source: spec proposals/antigravity-google-parity.md §4.4 (package-lock.json where present) + npm's package-lock.json v1–v3"""
    v3 = osv.parse_package_lock(json.dumps(PACKAGE_LOCK_V3), tmp_path / "package-lock.json")
    assert [(p.name, p.version) for p in v3.packages] == [("lodash", "4.17.20"), ("@babel/core", "7.24.0")]
    assert v3.held == {"link": ["mine"], "another registry": ["private-pkg"]}
    v1 = osv.parse_package_lock(json.dumps(PACKAGE_LOCK_V1), tmp_path / "package-lock.json")
    assert sorted((p.name, p.version) for p in v1.packages) == [("left-pad", "1.3.0"), ("minimist", "1.2.5")]
    assert v1.held == {"file, git or url": ["local-thing"]}


def test_a_workspace_member_or_local_folder_is_held_back_never_sent(tmp_path):
    """source: spec xlii/stock_plugins/osv.md (the project's own code, a path — never sent) + npm's package-lock.json v3 (workspaces: a link under node_modules/, the member by its folder)"""
    lock = {"name": "mono", "lockfileVersion": 3, "packages": {
        "": {"name": "mono", "workspaces": ["packages/*"]},
        "node_modules/my-private-lib": {"resolved": "packages/my-private-lib", "link": True},
        "packages/my-private-lib": {"name": "my-private-lib", "version": "1.0.0"},
        "packages/my-private-lib/node_modules/lodash": {
            "version": "4.17.20", "resolved": "https://registry.npmjs.org/lodash/-/lodash-4.17.20.tgz"},
        "../shared-dep": {"version": "0.1.0"},
        "node_modules/minimist": {"version": "1.2.5"},
    }}
    got = osv.parse_package_lock(json.dumps(lock), tmp_path / "package-lock.json")
    assert [(p.name, p.version) for p in got.packages] == [("lodash", "4.17.20"), ("minimist", "1.2.5")]
    assert got.held == {"link": ["my-private-lib"], "workspace or local folder": ["my-private-lib", "../shared-dep"]}


def test_an_npm_lock_over_the_package_cap_is_refused_whole_never_cut_short(tmp_path, monkeypatch):
    """source: invariant a scan either asks about every package it read or refuses — never a silent part"""
    from xlii.instrument_scripts import Refusal

    monkeypatch.setattr(osv, "PACKAGES_MAX", 3)
    packages = {"": {"name": "site"}, **{f"node_modules/p{i}": {"version": "1.0.0"} for i in range(4)}}
    (tmp_path / "package-lock.json").write_text(json.dumps({"lockfileVersion": 3, "packages": packages}))
    with pytest.raises(Refusal, match="over 3 packages locked"):
        osv.read_locks(str(tmp_path))
    v1 = {"lockfileVersion": 1, "dependencies": {f"p{i}": {"version": "1.0.0"} for i in range(4)}}
    (tmp_path / "package-lock.json").write_text(json.dumps(v1))
    with pytest.raises(Refusal, match="over 3 packages locked"):
        osv.read_locks(str(tmp_path))
    monkeypatch.setattr(osv, "PACKAGES_MAX", 4)
    assert len(osv.read_locks(str(tmp_path))[0].packages) == 4


def test_a_path_is_a_project_folder_or_one_lockfile(tmp_path):
    """source: spec xlii/stock_plugins/osv.md (path= a folder — its uv.lock and package-lock.json — or one lockfile)"""
    from xlii.instrument_scripts import Refusal

    with pytest.raises(Refusal, match="no uv.lock and no package-lock.json"):
        osv.read_locks(str(tmp_path))
    (tmp_path / "notes.txt").write_text("x")
    with pytest.raises(Refusal, match="a project folder or a lockfile"):
        osv.read_locks(str(tmp_path / "notes.txt"))
    (tmp_path / "uv.lock").write_text(UV_LOCK)
    (tmp_path / "package-lock.json").write_text(json.dumps(PACKAGE_LOCK_V3))
    assert [lk.ecosystem for lk in osv.read_locks(str(tmp_path))] == ["PyPI", "npm"]
    assert [lk.ecosystem for lk in osv.read_locks(str(tmp_path / "package-lock.json"))] == ["npm"]
    other = tmp_path / "other"
    other.mkdir()
    (other / "uv.lock").symlink_to(tmp_path / "uv.lock")
    with pytest.raises(Refusal, match="is a link"):
        osv.read_locks(str(other))
    (tmp_path / "uv.lock").write_text("this is [not toml")
    with pytest.raises(Refusal, match="not a uv lockfile"):
        osv.read_locks(str(tmp_path / "uv.lock"))


# --------------------------------------------------------------------------- #
#  the scan, the query
# --------------------------------------------------------------------------- #

def test_scan_asks_in_a_batch_reads_each_advisory_and_reports_severity_and_fix(fake_osv, project):
    """source: spec proposals/antigravity-google-parity.md (A4 gate: osv parses a uv.lock fixture; a readable report — package, version, vuln ids, severity, fixed-in)"""
    code, said, err = _run(["scan", "--path", str(project)])
    assert code == 0, err
    batches = [r for r in fake_osv.requests if r[1] == "/v1/querybatch"]
    assert len(batches) == 1 and batches[0][2]["queries"][0] == {
        "package": {"name": "requests", "ecosystem": "PyPI"}, "version": "2.31.0"}
    assert fake_osv.sent_names() == ["requests", "urllib3", "rich"]                   # never myproject, internal-tools, forked-lib
    assert sorted(p for m, p, _b in fake_osv.requests if m == "GET") == [
        "/v1/vulns/GHSA-34jh-p97f-mpxf", "/v1/vulns/GHSA-old0-0000-0000", "/v1/vulns/PYSEC-2024-99"]
    lines = said.splitlines()
    assert lines[0] == (f"{project / 'uv.lock'} (PyPI): 3 packages asked about · not sent — editable: myproject; "
                        "another index: internal-tools; git: forked-lib")
    assert lines[1] == "2 packages with known vulnerabilities (2 advisories):"
    assert ("- urllib3 2.2.1 — GHSA-34jh-p97f-mpxf (CVE-2024-37891) · MODERATE · CVSS 4.4 · fixed in 2.2.2 · "
            "\"urllib3's Proxy-Authorization request header isn't stripped during cross-origin redirects\"") in lines
    assert ('- requests 2.31.0 — PYSEC-2024-99 (CVE-2024-35195) · CVSS 5.6 MEDIUM · fixed in 2.32.0 · '
            '"Requests Session object does not verify requests after making first request with verify=False"') in lines
    assert "- rich 13.7.1 — GHSA-old0-0000-0000 (withdrawn)" in lines
    assert "no known vulnerability: 1 package" in lines                               # rich: its one advisory withdrawn
    assert lines[-1].startswith(f"source: OSV.dev ({fake_osv.base}),") and "strangers' words" in lines[-1]


def test_scan_reads_package_lock_too_and_follows_a_paginated_query(fake_osv, project):
    """source: spec https://google.github.io/osv.dev/post-v1-querybatch/ (next_page_token: ask that query again with page_token)"""
    (project / "package-lock.json").write_text(json.dumps(PACKAGE_LOCK_V3))
    fake_osv.page_once.add(("npm", "lodash", "4.17.20"))
    code, said, err = _run(["scan", "--path", str(project)])
    assert code == 0, err
    batches = [b for m, p, b in fake_osv.requests if p == "/v1/querybatch"]
    assert len(batches) == 2 and batches[1]["queries"] == [
        {"package": {"name": "lodash", "ecosystem": "npm"}, "version": "4.17.20", "page_token": "p2"}]
    lodash = next(line for line in said.splitlines() if line.startswith("- lodash 4.17.20"))
    assert "GHSA-page-0000-0001" in lodash and "GHSA-35jh-r3h4-6jhm (CVE-2021-23337) · HIGH · CVSS 7.2 · fixed in 4.17.21" in lodash
    assert "(npm): 2 packages asked about · not sent — link: mine; another registry: private-pkg" in said


def test_scan_runs_only_while_the_house_is_live(fake_osv, project, monkeypatch):
    """source: spec proposals/antigravity-google-parity.md (A4 gate: osv queries package versions under power.assert_live())"""
    seen: list[str] = []
    import xlii.power as power

    real = power.assert_live

    def watch(*, what: str = "model HTTP") -> None:
        seen.append(what)
        real(what=what)

    monkeypatch.setattr(power, "assert_live", watch)
    code, _s, err = _run(["scan", "--path", str(project)])
    assert code == 0 and seen == ["OSV vulnerability queries"], err
    monkeypatch.setattr("xlii.power.house_is_dark", lambda: True)
    fake_osv.requests.clear()
    for argv in (["scan", "--path", str(project)], ["query", "--package", "urllib3", "--version", "2.2.1"]):
        code, _s, err = _run(argv)
        assert code == 1 and "house is DARK" in err and "nothing was sent" in err
    assert fake_osv.requests == []


def test_query_asks_about_one_package(fake_osv):
    """source: spec https://google.github.io/osv.dev/post-v1-query/ (package name + ecosystem, version; full vulns back)"""
    code, said, err = _run(["query", "--package", "urllib3", "--version", "2.2.1"])
    assert code == 0, err
    assert fake_osv.requests == [("POST", "/v1/query", {"package": {"name": "urllib3", "ecosystem": "PyPI"},
                                                         "version": "2.2.1"})]
    assert said.startswith("urllib3 2.2.1 (PyPI): 1 advisory\n- urllib3 2.2.1 — GHSA-34jh-p97f-mpxf")
    code, said, _e = _run(["query", "--package", "rich", "--version", "99.0.0"])
    assert code == 0 and said.startswith("rich 99.0.0 (PyPI): no known vulnerability")
    code, said, err = _run(["query", "--package", "lodash", "--version", "4.17.20", "--ecosystem", "npm"])
    assert code == 0 and "fixed in 4.17.21" in said, err
    for argv, why in ((["query", "--package", "x y", "--version", "1"], "plain name and version"),
                      (["query", "--package", "x", "--version", "1", "--ecosystem", "Go"], "ecosystem is PyPI or npm")):
        code, _s, err = _run(argv)
        assert code == 1 and why in err
    assert osv.check_params("query", {"package": "a", "version": "1", "ecosystem": "cargo"}).startswith("ecosystem is")


def test_an_osv_error_is_one_line(fake_osv, monkeypatch, project):
    """source: shape"""
    monkeypatch.setattr(osv, "BATCH_PATH", "/v1/nowhere")
    code, _s, err = _run(["scan", "--path", str(project)])
    assert code == 1 and err == 'OSV answered HTTP 404: "Not Found"'


# --------------------------------------------------------------------------- #
#  reading an advisory
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("vector,score", [
    ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H", 9.8),
    ("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:N/A:N", 7.5),
    ("CVSS:3.1/AV:N/AC:H/PR:N/UI:N/S:C/C:H/I:N/A:N", 6.8),
    ("CVSS:3.1/AV:N/AC:L/PR:N/UI:R/S:C/C:L/I:L/A:N", 6.1),
    ("CVSS:3.0/AV:L/AC:L/PR:L/UI:N/S:U/C:N/I:N/A:N", 0.0),
    ("CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:N/VC:H/VI:H/VA:H/SC:N/SI:N/SA:N", None),
    ("CVSS:3.1/AV:N", None),
])
def test_cvss3_base_scores_follow_firsts_formula(vector, score):
    """source: spec FIRST CVSS v3.1 specification §7.1 (base score, Roundup) — scores as NVD's calculator gives them"""
    assert osv.cvss3_score(vector) == score


def test_the_fix_is_the_range_that_holds_the_locked_version():
    """source: spec https://ossf.github.io/osv-schema/ (affected[].ranges[].events: introduced / fixed)"""
    pkg = osv.Locked("PyPI", "urllib3", "1.26.5")
    assert osv.fixed_in(URLLIB3_ADV, pkg) == ["1.26.19"]
    assert osv.fixed_in(URLLIB3_ADV, osv.Locked("PyPI", "URLLib3", "2.0.7")) == ["2.2.2"]     # PyPI names fold
    assert osv.fixed_in(URLLIB3_ADV, osv.Locked("PyPI", "urllib3", "weird")) == ["1.26.19", "2.2.2"]
    assert osv.fixed_in(URLLIB3_ADV, osv.Locked("npm", "urllib3", "2.0.7")) == []
    assert osv.severity_of({"severity": "not a list"}) == "severity not given"
    assert osv.severity_of({"severity": [{"type": "CVSS_V4", "score": "CVSS:4.0/AV:N"}]}) == "CVSS 4 CVSS:4.0/AV:N"


def test_a_release_candidate_sorts_before_its_release_and_falls_in_the_range_it_fixes():
    """source: spec PEP 440 (pre-releases a, b, c/rc sort before the release; post-releases post, rev, r after)"""
    two = {"affected": [{"package": {"ecosystem": "PyPI", "name": "foo"}, "ranges": [
        {"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "1.0.0"}]},
        {"type": "ECOSYSTEM", "events": [{"introduced": "2.0.0"}, {"fixed": "2.0.1"}]}]}]}
    for pre in ("1.0.0rc1", "1.0.0-rc.1", "1.0.0c1", "1.0.0a1"):
        assert osv._vkey(pre) < osv._vkey("1.0.0") < osv._vkey("1.0.0.post1"), pre
        assert osv.fixed_in(two, osv.Locked("PyPI", "foo", pre)) == ["1.0.0"], pre
    assert osv._vkey("1.0.0r1") == osv._vkey("1.0.0.post1") == osv._vkey("1.0.0rev1")
