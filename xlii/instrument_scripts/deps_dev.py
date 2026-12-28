"""Open-source package intelligence from Google's Open Source Insights
(https://deps.dev) — the ``deps-dev`` stock card (xlii/stock_plugins/deps-dev.md).

Keyless and free: queries ``https://api.deps.dev/v3alpha`` for package versions,
licenses, advisories, direct/transitive dependency counts and OpenSSF Scorecard
health scores. Respects ``power.assert_live``; follows no redirects; honors
``XLII_DEPS_DEV_BASE`` only on loopback for offline tests.
"""

from __future__ import annotations

import json
import os
import re
import sys
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Optional

from xlii.instrument_scripts import Parser, Refusal, play

HOST = "api.deps.dev"
BASE = f"https://{HOST}"
BASE_OVERRIDE_VAR = "XLII_DEPS_DEV_BASE"
_LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")

ECOSYSTEM_MAP = {
    "PyPI": "PYPI",
    "pypi": "PYPI",
    "PYPI": "PYPI",
    "npm": "NPM",
    "NPM": "NPM",
    "Cargo": "CARGO",
    "cargo": "CARGO",
    "CARGO": "CARGO",
    "Go": "GO",
    "go": "GO",
    "GO": "GO",
    "Maven": "MAVEN",
    "maven": "MAVEN",
    "MAVEN": "MAVEN",
}
ECOSYSTEMS = ("PyPI", "npm", "Cargo", "Go", "Maven")
NAME_RE = re.compile(r"[A-Za-z0-9@][A-Za-z0-9@._/+-]{0,213}")
VERSION_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+!-]{0,127}")
ANSWER_READ_MAX = 8 << 20
REQUEST_TIMEOUT = 30
DATA_PARAMS: dict[str, tuple[str, ...]] = {}


def clean(text: Any, limit: int) -> str:
    s = text.decode("utf-8", "replace") if isinstance(text, (bytes, bytearray)) else str(text or "")
    s = "".join(c for c in s if unicodedata.category(c) not in ("Cc", "Cf", "Zl", "Zp", "Co") or c in " \t")
    s = " ".join(s.split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise Refusal(f"deps.dev redirected ({code}) — refused")


def _api_base() -> str:
    override = os.environ.get(BASE_OVERRIDE_VAR, "").strip().rstrip("/")
    if override.endswith("/v3alpha"):
        override = override[: -len("/v3alpha")]
    if override:
        u = urllib.parse.urlsplit(override)
        if u.scheme in ("http", "https") and (u.hostname or "") in _LOOPBACK_HOSTS:
            return override
    return BASE


def _get_json(path: str, *, allow_404: bool = False) -> Optional[dict[str, Any]]:
    from xlii.power import HouseDark, assert_live

    try:
        assert_live()
    except HouseDark as e:
        raise Refusal(str(e)) from None
    url = f"{_api_base()}{path}"
    req = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=REQUEST_TIMEOUT) as resp:
            raw = resp.read(ANSWER_READ_MAX + 1)
    except urllib.error.HTTPError as e:
        if allow_404 and e.code == 404:
            return None
        raise Refusal(f"deps.dev HTTP {e.code} on {clean(path, 120)}") from None
    except urllib.error.URLError as e:
        raise Refusal(f"cannot reach deps.dev: {clean(e.reason, 120)}") from None
    if len(raw) > ANSWER_READ_MAX:
        raise Refusal("deps.dev answer exceeded size cap")
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        raise Refusal("deps.dev returned invalid JSON") from None
    return data if isinstance(data, dict) else None


def _check_pkg(raw: str) -> str:
    pkg = str(raw or "").strip()
    if ".." in pkg or not NAME_RE.fullmatch(pkg):
        raise Refusal(f"package is a registry package name (no '..' or spaces), got {clean(raw, 80)!r}")
    return pkg


def _check_ver(raw: str) -> str:
    ver = str(raw or "").strip()
    if ".." in ver or not VERSION_RE.fullmatch(ver):
        raise Refusal(f"version is a package version string (no control characters or spaces), got {clean(raw, 80)!r}")
    return ver


def _check_sys(raw: str) -> tuple[str, str]:
    key = str(raw or "PyPI").strip()
    sys_code = ECOSYSTEM_MAP.get(key)
    if not sys_code:
        raise Refusal(f"ecosystem must be one of {', '.join(ECOSYSTEMS)}, got {clean(raw, 40)!r}")
    return key, sys_code


def _extract_project_id(ver_data: dict[str, Any]) -> str:
    for rp in ver_data.get("relatedProjects") or []:
        if isinstance(rp, dict):
            pk = rp.get("projectKey")
            if isinstance(pk, dict) and pk.get("id"):
                return str(pk["id"]).strip()
    for lnk in ver_data.get("links") or []:
        if not isinstance(lnk, dict):
            continue
        url = str(lnk.get("url") or "")
        for host in ("github.com/", "gitlab.com/"):
            if host in url:
                tail = url.split(host, 1)[1].strip("/")
                parts = [p for p in tail.split("/") if p]
                if len(parts) >= 2:
                    repo = parts[1][:-4] if parts[1].endswith(".git") else parts[1]
                    return f"{host.rstrip('/')}/{parts[0]}/{repo}"
    return ""


def _append_scorecard_lines(lines: list[str], ver_data: dict[str, Any]) -> None:
    proj_id = _extract_project_id(ver_data)
    if not proj_id:
        return
    lines.append(f"source repo: {proj_id}")
    enc_proj = urllib.parse.quote(proj_id, safe="")
    proj = _get_json(f"/v3alpha/projects/{enc_proj}", allow_404=True)
    scorecard = (proj or {}).get("scorecard")
    if isinstance(scorecard, dict) and scorecard.get("overallScore") is not None:
        score = scorecard.get("overallScore")
        date = clean(scorecard.get("date") or "", 40)
        date_sfx = f" ({date})" if date else ""
        lines.append(f"OpenSSF Scorecard: {score}/10{date_sfx}")
        checks = scorecard.get("checks") if isinstance(scorecard.get("checks"), list) else []
        low = [
            f"{clean(c.get('name'), 40)}={c.get('score')}"
            for c in checks
            if isinstance(c, dict) and isinstance(c.get("score"), (int, float)) and 0 <= c["score"] < 5
        ]
        if low:
            lines.append(f"low/failing checks: {', '.join(low)}")


def v_package(a: Any) -> str:
    eco_label, sys_code = _check_sys(a.ecosystem)
    pkg = _check_pkg(a.package)
    enc_pkg = urllib.parse.quote(pkg, safe="")
    data = _get_json(f"/v3alpha/systems/{sys_code}/packages/{enc_pkg}", allow_404=True)
    if data is None:
        return f"deps.dev: {pkg} ({eco_label}) — not found"
    versions = data.get("versions") if isinstance(data.get("versions"), list) else []
    default_ver = ""
    ver_names: list[str] = []
    for v in versions:
        if not isinstance(v, dict):
            continue
        vk = v.get("versionKey") if isinstance(v.get("versionKey"), dict) else {}
        ver_str = clean(vk.get("version") or "", 80)
        if ver_str:
            ver_names.append(ver_str)
            if v.get("isDefault"):
                default_ver = ver_str
    recent = ", ".join(ver_names[-8:]) if ver_names else "(none listed)"
    lines = [
        f"deps.dev: {eco_label}/{pkg}",
        f"package: {pkg} ({eco_label})",
        f"default version: {default_ver or '(none marked)'}",
        f"total versions: {len(ver_names)}",
        f"recent versions: {recent}",
    ]
    target_ver = default_ver or (ver_names[-1] if ver_names else "")
    if target_ver:
        enc_ver = urllib.parse.quote(target_ver, safe="")
        ver_data = _get_json(
            f"/v3alpha/systems/{sys_code}/packages/{enc_pkg}/versions/{enc_ver}", allow_404=True
        )
        if isinstance(ver_data, dict):
            _append_scorecard_lines(lines, ver_data)
    return "\n".join(lines)


def v_version(a: Any) -> str:
    eco_label, sys_code = _check_sys(a.ecosystem)
    pkg = _check_pkg(a.package)
    ver = _check_ver(a.version)
    enc_pkg = urllib.parse.quote(pkg, safe="")
    enc_ver = urllib.parse.quote(ver, safe="")
    base_path = f"/v3alpha/systems/{sys_code}/packages/{enc_pkg}/versions/{enc_ver}"
    data = _get_json(base_path, allow_404=True)
    if data is None:
        return f"deps.dev: {pkg}@{ver} ({eco_label}) — version not found"

    licenses = [clean(lic, 80) for lic in (data.get("licenses") or []) if str(lic).strip()]
    advisories = [
        clean((adv.get("id") if isinstance(adv, dict) else adv) or "", 80)
        for adv in (data.get("advisoryKeys") or [])
    ]
    advisories = [a_id for a_id in advisories if a_id]
    links = data.get("links") if isinstance(data.get("links"), list) else []
    link_lines = []
    for lnk in links[:5]:
        if isinstance(lnk, dict) and lnk.get("url"):
            label = clean(lnk.get("label") or "link", 40)
            url = clean(lnk.get("url") or "", 200)
            link_lines.append(f"{label}: {url}")

    adv_str = f"advisories ({len(advisories)}): {', '.join(advisories)}" if advisories else "advisories: none"
    lines = [
        f"deps.dev: {eco_label}/{pkg}@{ver}",
        f"package version: {pkg}@{ver} ({eco_label})",
        f"licenses: {', '.join(licenses) if licenses else 'none listed'}",
        adv_str,
    ]
    if link_lines:
        lines.append("links: " + " · ".join(link_lines))

    deps = _get_json(f"{base_path}:dependencies", allow_404=True)
    if isinstance(deps, dict) and isinstance(deps.get("nodes"), list):
        nodes = [n for n in deps["nodes"] if isinstance(n, dict)]
        direct = [n for n in nodes if n.get("relation") == "DIRECT"]
        indirect = [n for n in nodes if n.get("relation") == "INDIRECT"]
        total_deps = max(0, len(nodes) - 1)
        lines.append(f"dependency graph: {len(direct)} direct, {len(indirect)} indirect ({total_deps} total)")
        direct_names = []
        for n in direct[:15]:
            vk = n.get("versionKey") if isinstance(n.get("versionKey"), dict) else {}
            if vk.get("name"):
                direct_names.append(f"{vk['name']}@{vk.get('version', '')}".rstrip("@"))
        if direct_names:
            lines.append("direct dependencies: " + ", ".join(direct_names))

    _append_scorecard_lines(lines, data)

    return "\n".join(lines)


def build_parser() -> Parser:
    p = Parser(
        prog="python -m xlii.instrument_scripts.deps_dev",
        description="Google Open Source Insights (deps.dev) package intelligence.",
    )
    sub = p.add_subparsers(dest="verb", metavar="verb", required=True)
    sp = sub.add_parser("package", help="versions and default release for a package")
    sp.add_argument("--package", required=True)
    sp.add_argument("--ecosystem", default="PyPI")
    sp.set_defaults(verb_fn=v_package)

    sv = sub.add_parser("version", help="licenses, advisories, dependency count and OpenSSF Scorecard for one version")
    sv.add_argument("--package", required=True)
    sv.add_argument("--version", required=True)
    sv.add_argument("--ecosystem", default="PyPI")
    sv.set_defaults(verb_fn=v_version)
    return p


def main(argv: Optional[list[str]] = None) -> int:
    return play(build_parser(), argv)


if __name__ == "__main__":
    sys.exit(main())
