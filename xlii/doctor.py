"""Doctor engine — install + project health checks as a pure collector.

Kernel home of the engine that used to live in the CLI face ``cmds/diag.py``
(godzilla-mothra Stage 1, B3): the finding/report model, the safe-fix
whitelist, the fix executor, and ``collect_doctor_findings`` — every health
check with zero printing. The CLI face keeps the presenter; ``/howto fix``
and any future body consume the report directly. Offline-safe: network checks
only run with ``online=True``.
"""

from __future__ import annotations

import os
import re
import shlex
import stat
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Optional

from xlii import __version__
from xlii.client import Clients
from xlii.config import GLOBAL_CONFIG_FILE, GlobalConfig, ProjectConfig
from xlii.findings import Finding, severity_key


@dataclass(frozen=True)
class DoctorFinding:
    """One doctor check result.

    Two fix channels so we keep explanatory prose *and* an exact runnable
    command instead of flattening one into the other:

    * ``fix`` — the human-facing hint printed under the finding (prose, may name
      the command in context).
    * ``fix_cmd`` — the *exact* config/CLI command a whitelist entry auto-applies
      via :func:`apply_doctor_fix` (never codebase edits). Empty for advisory
      findings.

    ``runnable_fix`` is the command to match/execute: ``fix_cmd`` when set, else
    ``fix`` (back-compat for legacy findings whose ``fix`` *was* the bare command).
    """

    severity: str  # "ok" | "warn" | "bad"
    message: str
    fix: str = ""
    fix_cmd: str = ""

    @property
    def runnable_fix(self) -> str:
        """The exact command for is_runnable_fix / apply_doctor_fix."""
        return self.fix_cmd or self.fix


@dataclass
class DoctorReport:
    """Structured doctor output for CLI exit codes and ``/howto fix``."""

    findings: list[DoctorFinding] = field(default_factory=list)
    problems: int = 0
    warn_count: int = 0

    @property
    def exit_code(self) -> int:
        return 1 if self.problems else 0

    def runnable(self) -> list[DoctorFinding]:
        """Findings whose command (``runnable_fix``) is on the safe-apply whitelist."""
        return [
            f for f in self.findings
            if f.severity in ("warn", "bad") and is_runnable_fix(f.runnable_fix)
        ]


# Config/CLI repairs only — never ``sudo``, never free-form prose, never
# codebase edits. Doctor emits these exact strings when a fix is auto-applicable.
_RE_CHMOD_600 = re.compile(r"^chmod 600 (\S+)$")
# One *or more* space-separated paths (so a fix that repairs N inert hooks
# actually touches all N), tolerating a trailing "…" display marker.
_RE_CHMOD_X = re.compile(r"^chmod \+x (.+?)(?: …)?$")
_RE_XLII_CLI = re.compile(r"^xlii (keys migrate|sync(?: --dry-run)?|plugin --install-stock)$")
_GITIGNORE_FIX = "echo '.xlii/' >> .gitignore"
_RENAME_XLIIGNORE = "rename to .xliiignore"
_IN_PROCESS_SYNC_TIMEOUT_S = 120


def is_runnable_fix(fix: str) -> bool:
    """True when ``fix`` is a config/CLI repair we will execute (after confirm)."""
    if not fix or not fix.strip():
        return False
    f = fix.strip()
    if f in (_GITIGNORE_FIX, _RENAME_XLIIGNORE):
        return True
    if _RE_CHMOD_600.match(f) or _RE_CHMOD_X.match(f):
        return True
    return bool(_RE_XLII_CLI.match(f))


def apply_doctor_fix(fix: str, *, cwd: Optional[Path] = None) -> str:
    """Apply one whitelisted doctor fix. Returns a short success summary.

    Raises ``ValueError`` when the fix is not on the whitelist (codebase edits,
    sudo, free-form advice). Raises on OS/subprocess failure.
    """
    if not is_runnable_fix(fix):
        raise ValueError(f"fix is not auto-applicable: {fix!r}")
    f = fix.strip()
    root = (cwd or Path(".")).resolve()

    m600 = _RE_CHMOD_600.match(f)
    if m600:
        path = Path(m600.group(1)).expanduser().resolve()
        os.chmod(path, 0o600)
        return f"chmod 600 {path}"

    mx = _RE_CHMOD_X.match(f)
    if mx:
        done: list[str] = []
        for raw in shlex.split(mx.group(1)):
            path = Path(raw).expanduser().resolve()
            mode = os.stat(path).st_mode
            os.chmod(path, mode | 0o111)
            done.append(str(path))
        return "chmod +x " + " ".join(done)

    if f == _GITIGNORE_FIX:
        gi = root / ".gitignore"
        line = ".xlii/\n"
        existing = gi.read_text() if gi.exists() else ""
        if ".xlii" not in existing:
            with gi.open("a") as fh:
                if existing and not existing.endswith("\n"):
                    fh.write("\n")
                fh.write(line)
        return f"appended .xlii/ to {gi}"

    if f == _RENAME_XLIIGNORE:
        legacy = root / ".xliignore"
        dest = root / ".xliiignore"
        if not legacy.exists():
            raise FileNotFoundError(str(legacy))
        if dest.exists():
            raise FileExistsError(str(dest))
        legacy.rename(dest)
        return f"renamed {legacy.name} → {dest.name}"

    mcli = _RE_XLII_CLI.match(f)
    if mcli and mcli.group(1) == "plugin --install-stock":
        from xlii.plugin import install_stock_plugins

        installed, _skipped = install_stock_plugins()      # never over a card the owner has
        return f"installed {len(installed)} stock card(s): {', '.join(installed) or 'none new'}"
    if mcli:
        sub = mcli.group(1)
        if sub.startswith("sync"):
            project = ProjectConfig.load(root)
            if project is None:
                raise RuntimeError(f"not an xlii project: {root}")
            argv = ["xlii", *shlex.split(sub)]
            try:
                proc = subprocess.run(
                    argv,
                    cwd=str(root),
                    capture_output=True,
                    text=True,
                    timeout=_IN_PROCESS_SYNC_TIMEOUT_S,
                )
            except subprocess.TimeoutExpired:
                raise RuntimeError(f"xlii sync timed out after {_IN_PROCESS_SYNC_TIMEOUT_S}s") from None
            if proc.returncode != 0:
                err = (proc.stderr or proc.stdout or "").strip() or f"exit {proc.returncode}"
                raise RuntimeError(f"{' '.join(argv)} failed: {err}")
            return f"ran {' '.join(argv)}"
        # `xlii keys migrate` still goes through the CLI re-entry here, though
        # the verb is kernel-homed now (xlii.config.migrate_chat_keys).
        argv = ["xlii", *shlex.split(sub)]
        proc = subprocess.run(argv, cwd=str(root), capture_output=True, text=True, timeout=120)
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or "").strip() or f"exit {proc.returncode}"
            raise RuntimeError(f"{' '.join(argv)} failed: {err}")
        return f"ran {' '.join(argv)}"

    raise ValueError(f"fix is not auto-applicable: {fix!r}")


# Drifted files listed by doctor before it summarizes the rest.
_DRIFT_SHOWN = 20


def _native_caps_note(provider: object) -> str:
    """`` · native: <the model's caps>`` for a gemini_native row (its limits,
    thinking control and list price, google-ecosphere G4); an openai_compat
    row on Google's compat endpoint is told the native kind exists."""
    kind = getattr(provider, "kind", "")
    model = str(getattr(provider, "model", "") or "")
    if kind == "gemini_native":
        from xlii.gemini_caps import caps_line, model_caps

        line = f" · native: {caps_line(model)}"
        cache = getattr(provider, "context_cache", None)
        if cache is not None:
            # antigravity A1: the row's explicit context cache, as it runs
            caps = model_caps(model)
            need = max(int(cache.min_tokens), int(caps.explicit_cache_min if caps else 0))
            line += f" · context cache on (from {need:,} tokens, {cache.ttl_s}s)"
        return line
    base = str(getattr(provider, "base_url", "") or "")
    if kind == "openai_compat" and "generativelanguage.googleapis.com" in base:
        name = str(getattr(provider, "name", "") or "gemini")
        return (f" · compat endpoint (for the native kind — thinking knobs, signatures: "
                f"/gigwork rm {name}, then /gigwork add gemini"
                f"{'' if name == 'gemini' else ' --as ' + name})")
    return ""


def _caps_check_notes(provider: object) -> list[str]:
    """``--online`` hint for a native row: where its live model list
    disagrees with the caps table (``xlii models list --check``). Notes, not
    findings — a drifted table is a hint, never a problem. [] for any other
    kind."""
    from rich.markup import escape

    from xlii.provider_models import (
        MATCH,
        NATIVE_KINDS,
        PRICES_NOTE,
        ModelListError,
        caps_marks,
        list_models,
    )

    kind = getattr(provider, "kind", "")
    if kind not in NATIVE_KINDS:
        return []
    name = escape(str(getattr(provider, "name", "")))
    try:
        models = list_models(provider)
    except ModelListError as e:
        return [f"  [dim]caps check {name}: {escape(str(e))}[/dim]"]
    bad = [m for m in caps_marks(kind, models) if m.kind != MATCH]
    if not bad:
        return [f"  [dim]caps check {name}: ✓ the live list agrees with the caps table "
                f"({PRICES_NOTE})[/dim]"]
    out = [f"  [dim]caps check {name}: {len(bad)} disagreement(s) — "
           f"xlii models list --provider {name} --check ({PRICES_NOTE})[/dim]"]
    out += [f"    [dim]· {escape(m.model)}  {escape(m.text)}[/dim]" for m in bad]
    return out


def _gig_key_present(env: str) -> bool:
    """A key the gig brains and the embedder read is reachable: the vault's
    ``gig`` slot first, the environment second (presence only)."""
    try:
        from xlii.chat_backend import resolve_gig_key

        return bool(resolve_gig_key("", env))
    except Exception:  # noqa: BLE001 — an unreadable vault: the environment decides
        return bool(os.environ.get(env))


def _anthropic_findings(providers: dict, online: bool, ok: Callable[..., None],
                        warn: Callable[..., None], bad: Callable[..., None]) -> None:
    """The workspace an organization-level Anthropic key bills, and — online —
    one free model-list call per Anthropic key, with the headers a turn sends
    (2026-10-22: a revoked key, then an org-level key, each refused every turn
    with nothing in doctor). Nothing when no Anthropic row has a key."""
    from xlii.chat_backend import (
        ANTHROPIC_WORKSPACE_ENV,
        anthropic_workspace_fix,
        anthropic_workspace_id,
        resolve_gig_key,
    )

    rows = [p for p in providers.values() if p.is_anthropic and not p.key_optional and p.key_set]
    if not rows:
        return
    store = f"xlii auth set gig {ANTHROPIC_WORKSPACE_ENV}"
    ws = anthropic_workspace_id()
    if ws and not ws.startswith("wrkspc_"):
        warn(f"{ANTHROPIC_WORKSPACE_ENV} is {ws!r} — a workspace ID starts wrkspc_",
             f"store the workspace's ID: `{store}`")
    elif ws:
        ok(f"anthropic workspace {ws} (sent as anthropic-workspace-id)")
    if not online:
        return
    from xlii.power import house_is_dark

    if house_is_dark():
        return
    import anthropic

    from xlii.anthropic_native import AnthropicNativeBackend

    for env in sorted({p.api_key_env for p in rows}):
        p = next(r for r in rows if r.api_key_env == env)
        base = p.base_url if p.kind == "anthropic_native" else "https://api.anthropic.com"
        backend = AnthropicNativeBackend(label=p.name, model=p.model,
                                         api_key=resolve_gig_key(p.name, env),
                                         base_url=base, workspace_id=anthropic_workspace_id(p))
        try:
            backend.client.with_options(max_retries=0, timeout=15.0).models.list(limit=1)
        except anthropic.AuthenticationError:
            bad(f"anthropic key ${env} was refused (401) — revoked, deleted or mistyped",
                f"make a new key in the Anthropic Console, then `xlii auth set gig {env}` "
                "(and replace any export of it in your shell rc)")
        except anthropic.BadRequestError as e:
            detail = str(getattr(e, "message", "") or e)
            fix = anthropic_workspace_fix(detail)
            if fix:
                bad(f"anthropic key ${env}: every request is refused (400)", fix)
            else:
                warn(f"anthropic key ${env}: model list refused (400) — {detail[:200]}")
        except anthropic.APIError as e:
            warn(f"anthropic key ${env}: could not check — {type(e).__name__}: {str(e)[:200]}")
        else:
            row_ws = anthropic_workspace_id(p)
            ok(f"anthropic key ${env} accepted" + (f" · workspace {row_ws}" if row_ws else ""))


# A version published inside this window is a freshness note (supply-chain S0).
FRESH_UPLOAD = timedelta(hours=72)
DEPS_SOURCE = "deps review"

# Cut a requirement at the first of these, then PEP 503-normalize the name.
_DEP_REQ_CUT = set(" [;<>=!~(")


def _deps_norm_name(req: str) -> str:
    """Lowercase a requirement and collapse each run of ``-_.`` to one dash."""
    text = req.strip()
    for index, char in enumerate(text):
        if char in _DEP_REQ_CUT:
            text = text[:index]
            break
    text = text.strip().lower()
    return re.sub(r"[-_.]+", "-", text)


def _deps_collect_reqs(names: set[str], items: object) -> None:
    if not isinstance(items, list):
        return
    for item in items:
        if not isinstance(item, str):
            continue
        norm = _deps_norm_name(item)
        if norm:
            names.add(norm)


def _deps_pyproject_names(data: dict) -> set[str]:
    """Names declared in project deps, extras, and dependency groups."""
    names: set[str] = set()
    project = data.get("project")
    if isinstance(project, dict):
        _deps_collect_reqs(names, project.get("dependencies"))
        optional = project.get("optional-dependencies")
        if isinstance(optional, dict):
            for items in optional.values():
                _deps_collect_reqs(names, items)
    groups = data.get("dependency-groups")
    if isinstance(groups, dict):
        for items in groups.values():
            _deps_collect_reqs(names, items)
    return names


def _deps_grouped(lock: dict) -> dict[str, list[dict]]:
    """``[[package]]`` rows by name. One name may be several versions."""
    raw = lock.get("package") if isinstance(lock, dict) else None
    grouped: dict[str, list[dict]] = {}
    if not isinstance(raw, list):
        return grouped
    for pkg in raw:
        if not isinstance(pkg, dict):
            continue
        name = pkg.get("name")
        if not isinstance(name, str) or not name:
            continue
        grouped.setdefault(name, []).append(pkg)
    return grouped


def _deps_version(pkg: dict) -> str:
    version = pkg.get("version")
    return version if isinstance(version, str) else ""


def _deps_release_major(version: str) -> int | None:
    """Leading integer of the first release segment, after an ``N!`` epoch.

    A non-numeric first segment is ``None`` (no bump finding, no raise).
    """
    if not version:
        return None
    rest = version
    if "!" in version:
        epoch, _, after = version.partition("!")
        if epoch.isdigit():
            rest = after
    first = rest.split(".", 1)[0]
    match = re.match(r"(\d+)", first)
    if match is None:
        return None
    return int(match.group(1))


def _deps_source(pkg: dict) -> dict:
    source = pkg.get("source")
    return source if isinstance(source, dict) else {}


def _deps_source_label(source: dict) -> str:
    """Registry URL, ``editable <path>``, or the table's keys."""
    registry = source.get("registry")
    if isinstance(registry, str):
        return registry
    if "editable" in source:
        return f"editable {source['editable']}"
    if not source:
        return "(none)"
    return ", ".join(sorted(str(key) for key in source))


def _deps_hash_sig(pkg: dict) -> tuple:
    """Sdist presence + hash, and the set of wheel hashes. Order ignored."""
    sdist = pkg.get("sdist")
    if isinstance(sdist, dict):
        sdist_sig: object = ("sdist", sdist.get("hash"))
    elif sdist is None:
        sdist_sig = None
    else:
        sdist_sig = ("sdist", None)
    hashes: set[str] = set()
    wheels = pkg.get("wheels")
    if isinstance(wheels, list):
        for wheel in wheels:
            if isinstance(wheel, dict) and isinstance(wheel.get("hash"), str):
                hashes.add(wheel["hash"])
    return (sdist_sig, frozenset(hashes))


def _deps_parse_upload(stamp: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _deps_upload_fresh(pkg: dict, now: datetime) -> bool:
    """True when any head sdist or wheel uploaded strictly inside the window."""
    cutoff = now - FRESH_UPLOAD
    blobs: list[object] = []
    sdist = pkg.get("sdist")
    if isinstance(sdist, dict):
        blobs.append(sdist)
    wheels = pkg.get("wheels")
    if isinstance(wheels, list):
        blobs.extend(wheels)
    for blob in blobs:
        if not isinstance(blob, dict):
            continue
        stamp = blob.get("upload-time")
        if not isinstance(stamp, str):
            continue
        parsed = _deps_parse_upload(stamp)
        if parsed is not None and parsed > cutoff:
            return True
    return False


def _deps_dep_names(pkg: dict) -> set[str]:
    """Normalized names from ``dependencies`` and ``optional-dependencies``."""
    names: set[str] = set()
    for item in pkg.get("dependencies") or []:
        if isinstance(item, dict) and isinstance(item.get("name"), str):
            norm = _deps_norm_name(item["name"])
            if norm:
                names.add(norm)
    optional = pkg.get("optional-dependencies")
    if isinstance(optional, dict):
        for items in optional.values():
            if not isinstance(items, list):
                continue
            for item in items:
                if isinstance(item, dict) and isinstance(item.get("name"), str):
                    norm = _deps_norm_name(item["name"])
                    if norm:
                        names.add(norm)
    return names


def _deps_pullers(head_groups: dict[str, list[dict]], name: str) -> list[str]:
    want = _deps_norm_name(name)
    found = [puller for puller, pkgs in head_groups.items()
             if any(want in _deps_dep_names(pkg) for pkg in pkgs)]
    return sorted(found)


def _deps_pair(base_pkgs: list[dict], head_pkgs: list[dict]):
    """Pair by version string. One leftover on each side is a bump.

    A name only on head leaves every head row unpaired (a new package).
    A name only on base leaves nothing to report.
    """
    remaining = list(base_pkgs)
    same: list[tuple[dict, dict]] = []
    leftover_head: list[dict] = []
    for head in head_pkgs:
        version = _deps_version(head)
        match_at = next((i for i, base in enumerate(remaining) if _deps_version(base) == version), None)
        if match_at is None:
            leftover_head.append(head)
        else:
            same.append((remaining.pop(match_at), head))
    bump: tuple[dict, dict] | None = None
    if len(remaining) == 1 and len(leftover_head) == 1:
        bump = (remaining[0], leftover_head[0])
        leftover_head = []
    return same, bump, leftover_head


def _deps_add(findings: list[Finding], name: str, severity: str, message: str) -> None:
    findings.append(Finding(name, severity, message, DEPS_SOURCE))


def _deps_emit_source(findings: list[Finding], name: str, base_pkg: dict, head_pkg: dict) -> None:
    base_source = _deps_source(base_pkg)
    head_source = _deps_source(head_pkg)
    if base_source != head_source:
        left = _deps_source_label(base_source)
        right = _deps_source_label(head_source)
        _deps_add(findings, name, "warn", f"{name} source moved from {left} to {right}")


def _deps_emit_hash(findings: list[Finding], name: str, base_pkg: dict, head_pkg: dict) -> None:
    if _deps_hash_sig(base_pkg) != _deps_hash_sig(head_pkg):
        ver = _deps_version(head_pkg) or _deps_version(base_pkg)
        _deps_add(findings, name, "bad", f"{name} {ver} hash changed with no version change")


def _deps_emit_major(findings: list[Finding], name: str, base_pkg: dict, head_pkg: dict) -> None:
    old = _deps_version(base_pkg)
    new = _deps_version(head_pkg)
    old_n = _deps_release_major(old)
    new_n = _deps_release_major(new)
    if old_n is not None and new_n is not None and new_n > old_n:
        _deps_add(findings, name, "warn", f"{name} {old} → {new} is a major bump")


def _deps_emit_fresh(findings: list[Finding], name: str, pkg: dict, now: datetime) -> None:
    if _deps_upload_fresh(pkg, now):
        _deps_add(findings, name, "note", f"{name} {_deps_version(pkg)} uploaded within 72 hours")


def review_lock_texts(
    base_text: str,
    head_text: str,
    pyproject_text: str,
    *,
    now: datetime | None = None,
) -> list[Finding]:
    """Compare two ``uv.lock`` texts. Pure: no git, no clock unless ``now`` is omitted."""
    if now is None:
        now = datetime.now(timezone.utc)
    base_groups = _deps_grouped(tomllib.loads(base_text))
    head_groups = _deps_grouped(tomllib.loads(head_text))
    py_names = _deps_pyproject_names(tomllib.loads(pyproject_text))
    findings: list[Finding] = []
    for name in set(base_groups) | set(head_groups):
        base_pkgs = base_groups.get(name, [])
        head_pkgs = head_groups.get(name, [])
        same, bump, leftover_head = _deps_pair(base_pkgs, head_pkgs)
        for base_pkg, head_pkg in same:
            _deps_emit_source(findings, name, base_pkg, head_pkg)
            _deps_emit_hash(findings, name, base_pkg, head_pkg)
        if bump is not None:
            base_pkg, head_pkg = bump
            _deps_emit_major(findings, name, base_pkg, head_pkg)
            _deps_emit_source(findings, name, base_pkg, head_pkg)
            _deps_emit_fresh(findings, name, head_pkg, now)
        elif not base_pkgs:
            pullers = _deps_pullers(head_groups, name)
            norm = _deps_norm_name(name)
            for head_pkg in head_pkgs:
                if norm not in py_names:
                    message = f"{name} {_deps_version(head_pkg)} is new and in no pyproject.toml dependency list"
                    if pullers:
                        message = f"{message}; pulled by {', '.join(pullers)}"
                    _deps_add(findings, name, "warn", message)
                _deps_emit_fresh(findings, name, head_pkg, now)
        else:
            for head_pkg in leftover_head:
                _deps_emit_fresh(findings, name, head_pkg, now)
    findings.sort(key=lambda found: (severity_key(found.severity), found.subject, found.message))
    return findings


def _deps_one_line(text: str) -> str:
    line = ""
    for raw in text.splitlines():
        line = " ".join(raw.split())
        if line:
            break
    if not line:
        return "unknown error"
    if len(line) > 160:
        return line[:157] + "..."
    return line


def _deps_unread(base: str, why: str) -> Finding:
    return Finding("uv.lock", "note", f"could not read {base}:uv.lock ({why})", DEPS_SOURCE)


def _deps_findings(
    base: str = "origin/main",
    root: Path | None = None,
    *,
    now: datetime | None = None,
) -> list[Finding]:
    """Working-tree lock against ``git show <base>:uv.lock``. Never raises."""
    root = (root or Path(".")).resolve()
    try:
        head_text = (root / "uv.lock").read_text(encoding="utf-8")
        pyproject_text = (root / "pyproject.toml").read_text(encoding="utf-8")
        proc = subprocess.run(
            ["git", "show", f"{base}:uv.lock"],
            cwd=root,
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        if proc.returncode != 0:
            why = _deps_one_line(proc.stderr or proc.stdout or f"exit {proc.returncode}")
            return [_deps_unread(base, why)]
        return review_lock_texts(proc.stdout, head_text, pyproject_text, now=now)
    except Exception as exc:  # noqa: BLE001 — a review miss is a note, never a crash
        return [_deps_unread(base, _deps_one_line(str(exc)))]


def _management_key_findings(ok: Callable[..., None], warn: Callable[..., None]) -> None:
    """Where the management key resolves from. Found only in the environment →
    a hint (every child of the shell inherits an export; nothing inherits the
    vault). Advisory: the fix is prose, never auto-applied. No key at all is
    not a finding here — a foreign-home install needs none; the paths that do
    refuse with the fix."""
    from xlii.vault import MGMT_STORE_CMD, SOURCE_ENV, SOURCE_VAULT, management_key

    mk = management_key()
    if mk.source == SOURCE_VAULT:
        if mk.in_env:
            warn("management key is in the vault and also exported in your shell environment",
                 "remove the XAI_MANAGEMENT_API_KEY export from your shell rc — the vault "
                 "copy is the one read")
        else:
            ok("management key: vault (encrypted at rest)")
    elif mk.source == SOURCE_ENV:
        why = f" (vault unreadable: {mk.vault_error})" if mk.vault_error else ""
        warn(f"the management key is in your shell environment only{why}",
             f"store it in the vault (`{MGMT_STORE_CMD}`) and remove the export from "
             "your shell rc")


YTDLP_STALE_DAYS = 120


def _ytdlp_age_finding(ok: Callable[..., None], warn: Callable[..., None],
                       today: Optional[date] = None) -> None:
    """Name a yt-dlp on PATH older than :data:`YTDLP_STALE_DAYS` (its version is
    its release date); nothing when there is none."""
    import shutil

    exe = shutil.which("yt-dlp")
    if not exe:
        return
    from xlii.instrument_scripts.ytdlp import ytdlp_version

    ver = ytdlp_version(exe)
    if len(ver) != 3:
        warn(f"yt-dlp at {exe} does not say its version")
        return
    released = date(*ver)
    age = ((today or date.today()) - released).days
    shown = f"{ver[0]}.{ver[1]:02d}.{ver[2]:02d}"
    if age > YTDLP_STALE_DAYS:
        warn(f"yt-dlp {shown} at {exe} is {age} days old — YouTube breaks old releases (links will not play or fetch)",
             "uv tool install --upgrade yt-dlp  (a per-user copy, ahead of the system one on PATH)")
    else:
        ok(f"yt-dlp {shown} ({age} days old)")


def collect_doctor_findings(
    project_root: Optional[Path] = None,
    *,
    online: bool = False,
    migrate_legacy: bool = False,
    dry_run: bool = False,
    config_file: Optional[Path] = None,
    emit: Optional[Callable[[str, object], None]] = None,
    include_project: bool = True,
) -> DoctorReport:
    """Check install + project health; return structured findings. Prints nothing.

    The pure engine behind ``xlii doctor`` / ``/howto fix``. ``project_root``
    defaults to the CWD (CLI behavior — bodies pass their own root);
    ``config_file`` defaults to the standard global config path.

    ``include_project=False`` stops after the install, roster and dependencies
    sections — the doctor seat's scope (xlii's own health; projects are Mojo's job).

    ``emit`` (optional) receives render events for a face to present, in check
    order: ``("header", str)`` section titles, ``("note", str)`` preformatted
    lines, and ``("finding", DoctorFinding)`` as each check lands. With
    ``emit=None`` the collector is pure — the report carries everything.
    """
    report = DoctorReport()
    cfg_file = config_file or GLOBAL_CONFIG_FILE

    def _emit(kind: str, payload: object) -> None:
        if emit is not None:
            emit(kind, payload)

    def ok(msg: str) -> None:
        finding = DoctorFinding("ok", msg)
        report.findings.append(finding)
        _emit("finding", finding)

    def warn(msg: str, fix: str = "", fix_cmd: str = "") -> None:
        report.warn_count += 1
        finding = DoctorFinding("warn", msg, fix, fix_cmd)
        report.findings.append(finding)
        _emit("finding", finding)

    def bad(msg: str, fix: str = "", fix_cmd: str = "") -> None:
        report.problems += 1
        finding = DoctorFinding("bad", msg, fix, fix_cmd)
        report.findings.append(finding)
        _emit("finding", finding)

    if migrate_legacy:
        from xlii.legacy_migrate import migrate_all
        _emit("header", "legacy migration")
        lines = migrate_all(dry_run=dry_run)
        if not lines:
            _emit("note", "  [dim](nothing to migrate)[/dim]")
        else:
            for ln in lines:
                _emit("note", f"  [green]✓[/green] {ln}")
        if dry_run:
            _emit("note", "[dim]dry run — re-run without --dry-run to apply[/dim]")

    _emit("header", "install")
    if not cfg_file.exists():
        bad("no config.json", "run `xlii config` then add your key")
    else:
        mode = stat.S_IMODE(os.stat(cfg_file).st_mode)
        if mode != 0o600:
            bad(f"config.json perms are {oct(mode)}",
                f"tighten to owner-only read/write: chmod 600 {cfg_file}",
                f"chmod 600 {cfg_file}")
        else:
            ok("config.json present, perms 0600")
        if GlobalConfig.mgmt_key_in_file():
            bad("management key is persisted in plaintext in config.json",
                "remove it from the file; store it in the vault instead: xlii auth mgmt set")
        _management_key_findings(ok, warn)
        cfg = GlobalConfig.load(cfg_file)
        try:
            pairs = cfg.key_pairs()
        except RuntimeError as e:
            pairs = None
            bad(f"chat keys unreadable: {e}", "check the vault (`xlii auth list`) or restore keys[]")
        if pairs is None:
            pass
        elif not pairs:
            from xlii.chat_backend import home_is_xai, home_provider_name
            if home_is_xai(cfg, raw=True):
                bad("no API keys configured", "add keys[] to config.json or run `xlii setup`")
            else:
                ok(f"no xAI chat keys — home is {home_provider_name(cfg, raw=True)}")
        else:
            ok(f"{len(pairs)} API key(s) configured")
            plain = cfg.plaintext_key_count()
            if plain:
                warn(f"{plain} chat key(s) stored in plaintext in config.json",
                     "move them into the encrypted vault: xlii keys migrate",
                     "xlii keys migrate")
            else:
                ok("chat keys encrypted at rest (vault-backed)")

        # Home larynx (open-home P3): foreign home lines + ghost xai guard.
        try:
            from xlii.chat_backend import (
                GigError,
                home_is_xai,
                home_provider_name,
                gig_providers,
            )
            if not home_is_xai(cfg, raw=True):        # the house as configured, past the posture
                hname = home_provider_name(cfg, raw=True)
                providers = gig_providers(cfg)
                hp = providers.get(hname)
                if hp is None:
                    bad(
                        f"home.provider={hname!r} is not configured in gigwork.providers",
                        f"run `xlii setup --provider {hname}` or add the provider under gigwork",
                    )
                elif hp.key_optional:
                    where = "local endpoint" if hp.is_local else "no key needed"
                    ok(f"home[{hname}] {hp.model} · {where}")
                elif hp.key_set:
                    ok(f"home[{hname}] {hp.model} · ${hp.api_key_env} set")
                else:
                    bad(
                        f"home[{hname}] configured but ${hp.api_key_env} is unset",
                        f"export {hp.api_key_env}=… (key comes from the environment only)",
                    )
            ghost = (getattr(cfg, "gigwork", None) or {}).get("providers") or {}
            if "xai" in ghost:
                warn(
                    'gigwork.providers.xai is ignored — "xai" is the reserved home builtin',
                )
        except GigError as e:
            bad(f"home config invalid: {e}")
        except Exception as e:
            warn(f"home check failed: {e}")

    # Stale-shim check: the xlii on PATH may import a different tree.
    import shutil as _shutil
    shim = _shutil.which("xlii")
    if shim and Path(shim).resolve() != Path(sys.argv[0]).resolve():
        try:
            out = subprocess.run([shim, "--version"], capture_output=True, text=True, timeout=10)
            # `xlii --version` is "xlii 0.26263.6276 virgo · year of the horse" —
            # the zodiac tail made split()[-1] read "horse". Take the dotted
            # version token, not the last word.
            m = re.search(r"\b\d+\.\d+\.\d+\b", out.stdout or "")
            shim_ver = m.group(0) if m else (out.stdout or "").strip()
            if shim_ver != __version__:
                bad(f"`xlii` on PATH ({shim}) is version {shim_ver}, this install is {__version__}",
                    f"sudo ln -sf {Path(sys.argv[0]).resolve()} {shim}")
            else:
                ok(f"PATH xlii matches ({shim_ver})")
        except Exception:
            warn(f"could not check version of {shim}")

    # Divergence stamp (alt-version V1): the receipt shows the sign, doctor
    # shows the surgery notes. A label, never a problem — every state is ok.
    try:
        from xlii import version_mutation_sign
        from xlii.alt_version import ALT, DEV, STOCK, divergence

        div = divergence()
        sign = version_mutation_sign(div)
        if div.state == ALT:
            n = len(div.files)
            ok(f"install: {sign} — {n} file{'s' if n != 1 else ''} differ from "
               f"the shipped wheel (+alt.{div.short_hash})")
            for d in div.files[:_DRIFT_SHOWN]:
                ok(f"  {d.kind}: {d.path}")
            if n > _DRIFT_SHOWN:
                ok(f"  … and {n - _DRIFT_SHOWN} more")
        elif div.state == STOCK:
            ok("install: stock — matches the shipped wheel")
        elif div.state == DEV:
            ok(f"install: {sign} — editable or source tree, nothing to compare")
        else:
            ok(f"install: {sign} — no RECORD to compare against")
    except Exception as e:
        warn(f"divergence check failed: {e}")

    # Tool guidance (proposals/tool-guidance.md T0): each file against its
    # cap, and a project's file that waits on the owner's accept.
    try:
        from xlii.tool_guidance import doctor_notes

        g_oks, g_warns = doctor_notes(desk_root=project_root if include_project else None,
                                      config_dir=cfg_file.parent)
        for line in g_oks:
            ok(line)
        for line in g_warns:
            warn(line)
    except Exception as e:
        warn(f"tool guidance check failed: {e}")

    # Vault: resolvable without creating anything.
    try:
        from xlii.vault import (
            ENV_VAR,
            ENV_VAR_LEGACY,
            KEYRING_SERVICE,
            master_key_backend,
        )
        key, backend = master_key_backend()
        ok(f"vault master key via {backend}" if key else "no vault yet (created on first `xlii auth set`)")
        # Grades Phase 2: surface intentional legacy aliases so operators know
        # they are contracted, not bugs (see docs/LEGACY.md).
        ok(
            f"legacy aliases OK — vault env ${ENV_VAR} (alias ${ENV_VAR_LEGACY}); "
            f"keyring service {KEYRING_SERVICE!r}; "
            f"collection/key prefixes xli/* and xli- still accepted"
        )
    except Exception as e:
        warn(f"vault check failed: {e}")

    # Stock cards shipped since the last --install-stock (2026-10-11: mugshots and
    # slopcannon were on main and in no list until the owner ran it by hand).
    try:
        from xlii.plugin import stock_cards_not_installed

        new = stock_cards_not_installed()
        if new:
            warn(f"{len(new)} stock card(s) shipped but not installed: {', '.join(new)}",
                 "xlii plugin --install-stock", "xlii plugin --install-stock")
        else:
            ok("every stock card is installed")
    except Exception as e:
        warn(f"stock card check failed: {e}")

    # An old yt-dlp fails on YouTube with no word of why (2026-10-31: apt's
    # 2025.04.30 answered "The page needs to be reloaded", so dj's mpv could not
    # stream a link and porter's intake could not fetch one). YouTube changes
    # under it every few weeks; a release past YTDLP_STALE_DAYS is named.
    try:
        _ytdlp_age_finding(ok, warn)
    except Exception as e:
        warn(f"yt-dlp check failed: {e}")

    # Gigwork providers (proposals/gigwork.md): list what's configured and
    # whether each key env is set — the value, never the secret.
    if cfg_file.exists():
        try:
            from xlii.chat_backend import GigError, gig_allowlist, gig_providers
            gig_cfg = GlobalConfig.load(cfg_file)
            providers = gig_providers(gig_cfg)
            if providers:
                allow = set(gig_allowlist(gig_cfg))
                for p in sorted(providers.values(), key=lambda p: p.name):
                    hire = "agent-hireable" if p.name in allow else "slash-only"
                    if p.key_optional:
                        where = "local endpoint" if p.is_local else "no key needed"
                        ok(f"gigwork[{p.name}] {p.model} · {where} · {hire}")
                    elif p.key_set:
                        ok(f"gigwork[{p.name}] {p.model} · ${p.api_key_env} set · {hire}"
                           f"{_native_caps_note(p)}")
                        if online:
                            for line in _caps_check_notes(p):
                                _emit("note", line)
                    else:
                        warn(
                            f"gigwork[{p.name}] configured but ${p.api_key_env} is in neither "
                            "the vault nor the environment",
                            f"store {p.api_key_env} on the keys:// pane (vault), or export it in "
                            "the environment that starts xlii — a desktop launch does not see "
                            "a variable exported only in a terminal",
                        )
                _anthropic_findings(providers, online, ok, warn, bad)
        except GigError as e:
            bad(f"gigwork config invalid: {e}")
        except Exception as e:
            warn(f"gigwork check failed: {e}")

    # The keys the seats' cards need (2026-10-19): a card's key lives in its
    # own vault namespace or in a shared slot its card names (gemini-sandbox →
    # gig) — the gigwork lines above cover configured brains only, so a stored
    # GEMINI_API_KEY no gig provider uses was never named here.
    try:
        rows = card_key_rows()
    except Exception as e:  # noqa: BLE001
        rows = []
        warn(f"card key check failed: {e}")
    if rows:
        _emit("header", "cards' keys")
    for card, seats, env, where in rows:
        held = f" ({', '.join(seats)})" if seats else ""
        if where:
            ok(f"{card}{held}: {env} set ({where})")
        else:
            ns = _card_namespace(card)
            warn(f"{card}{held}: {env} is in neither the vault nor the environment",
                 f"store it: `xlii auth set {ns} {env}` (input hidden)")

    _emit("header", "house roster")
    try:
        from xlii.roster import RosterError, gig_brain_name, load_roster, roster_path
        from xlii.chat_backend import gig_allowlist, gig_providers
        from xlii.farm import job_muc_room
        from xlii.power import house_is_dark

        if house_is_dark():
            ok("house is DARK")
        roster = load_roster()
        if roster_path().exists() and roster.seats:
            ok(f"roster: {len(roster.seats)} seat(s) in {roster_path()}")
            cfg = GlobalConfig.load() if cfg_file.exists() else None
            allow = set(gig_allowlist(cfg)) if cfg is not None else set()
            providers = gig_providers(cfg) if cfg is not None else {}
            muc = job_muc_room(cfg) if cfg is not None else ""
            for seat in sorted(roster.seats.values(), key=lambda s: s.name):
                if seat.schedule is not None:
                    warn(
                        f"seat {seat.name}: schedule is set but ignored in v1 (v2 only)",
                    )
                gname = gig_brain_name(seat.brain)
                if gname:
                    if gname not in providers:
                        warn(
                            f"seat {seat.name}: brain gig:{gname} is not configured",
                            "add the provider under gigwork.providers",
                        )
                    elif gname not in allow:
                        warn(
                            f"seat {seat.name}: brain gig:{gname} is not in gigwork.defaults.allow",
                            f"/gigwork allow {gname}",
                        )
                # jam-brains J4: a seat whose brain cannot answer here refuses
                # every run — say so before the owner finds out from a job
                if cfg is not None:
                    from xlii.brains import brain_reach

                    why = brain_reach(cfg, seat.brain)
                    if why:
                        warn(
                            f"seat {seat.name}: brain {seat.brain} cannot answer here — {why}",
                            f"xlii seat edit {seat.name} --brain home  (or add the key it needs)",
                        )
                if seat.lend and not muc:
                    warn(
                        f"seat {seat.name}: lend is true but jobs.muc is unset",
                        "set jobs.muc before lending can work (v2-B)",
                    )
                ok(
                    f"seat {seat.name} island chat/{seat.persona} "
                    "(Collection only if you chat it)"
                )
            standard = str(getattr(cfg, "system_brain", "") or "").strip() if cfg is not None else ""
            if standard and standard != "pool":
                from xlii.brains import brain_reach

                why = brain_reach(cfg, standard)
                if why:
                    warn(
                        f"the standard brain {standard} cannot answer here — {why}; "
                        "every pool seat refuses",
                        "set system_brain to home (Config → System agents)",
                    )
            from xlii.seat_caps import lint_traffic_loadouts

            for seat_name, prob in lint_traffic_loadouts():
                bad(f"seat {seat_name}: {prob}", "take it out of that loadout; porter holds the traffic cards")
            if "porter" in roster.seats:
                # porter W2: the daemon's settings file, read only — the daemon is never asked
                from xlii.instrument_scripts.transmission import rpc_exposure

                exposed, unreadable = rpc_exposure()
                for where, level, prob in exposed:
                    if level == "warn":
                        warn(f"transmission {where}: {prob}",
                             "stop the daemon, edit its settings.json, start it (docs/HOWTO.md, Porter and Transmission)")
                    else:
                        _emit("note", f"[dim]transmission {where}: {prob}[/dim]")
                for where in unreadable:
                    _emit("note", f"[dim]transmission {where} is not readable here — a system daemon's file "
                                  "is its own user's; check rpc-bind-address there by hand[/dim]")
        elif roster_path().exists():
            ok("roster present but empty (no seats)")
        else:
            ok("no roster file (empty roster — today's path)")
    except RosterError as e:
        bad(f"roster invalid: {e}", f"fix {roster_path()}")
    except Exception as e:
        warn(f"roster check failed: {e}")

    # drive-memory D3: where the projects' memory lives, said before a store
    # that cannot answer here is found from a failed sync
    try:
        _emit("header", "memory")
        mcfg = GlobalConfig.load()
        from xlii import google_oauth as _go
        from xlii.brains import xai_reachable
        from xlii.registry import Registry

        on_coll = [e for e in Registry.load().entries if e.collection_id]
        if on_coll and xai_reachable(mcfg):            # a reason: no xAI key here
            for e in on_coll:
                node = (e.node or "").strip()
                where = (e.remote_path or e.path) if node else e.path
                cmd = f"xlii memory move {shlex.quote(where)} --to drive"
                warn(f"project {e.name}: its memory is in xAI Collections and this machine has no xAI key",
                     f"{cmd}  (on {node})" if node else cmd, "" if node else cmd)
        elif on_coll:
            ok(f"{len(on_coll)} project(s) keep their memory in xAI Collections")
        store = str((getattr(mcfg, "memory", None) or {}).get("store") or "")
        if store == "drive" and not _go.is_connected("drive_files"):
            bad("new projects remember on Google Drive, but Drive is not signed in here",
                "xlii auth google drive-files", "xlii auth google drive-files")
        elif store:
            ok(f"new projects remember in {store}")
    except Exception as e:  # noqa: BLE001 — the section is a report, never a crash
        warn(f"project memory check failed: {e}")

    try:
        _emit("header", "dependencies")
        dep_findings = _deps_findings(
            root=Path(project_root if project_root is not None else ".").resolve(),
        )
        if not dep_findings:
            ok("uv.lock matches origin/main (no dependency changes)")
        else:
            for found in dep_findings:
                if found.message.startswith(found.subject):
                    text = found.message
                else:
                    text = f"{found.subject}: {found.message}"
                if found.severity == "note" and found.subject == "uv.lock":
                    _emit("note", f"[dim]{text}[/dim]")
                elif found.severity == "note":
                    ok(text)
                else:
                    # "bad" and "warn" both. A hash alarm must not fail the doctor.
                    warn(text)
    except Exception as exc:  # noqa: BLE001 — the section is a report, never a crash
        _emit("note", f"[dim]uv.lock: dependencies check failed ({exc})[/dim]")

    if not include_project:
        return report
    root = Path(project_root if project_root is not None else ".").resolve()
    project = ProjectConfig.load(root)
    if project is None:
        _emit("note", "[dim](not inside an xlii project — project checks skipped)[/dim]")
    else:
        _emit("header", f"project: {project.name}")
        legacy = project.project_root / ".xliignore"
        if legacy.exists():
            warn("legacy .xliignore name",
                 "rename it to the current .xliiignore spelling",
                 "rename to .xliiignore")
        gi = project.project_root / ".gitignore"
        has_xlii_rule = False
        if gi.exists():
            lines = [line.strip() for line in gi.read_text().splitlines()]
            rules = [line for line in lines if line and not line.startswith("#")]
            has_xlii_rule = any(rule in {".xlii", ".xlii/", "/.xlii", "/.xlii/"} for rule in rules)
        if not gi.exists() or not has_xlii_rule:
            warn(".xlii/ not in .gitignore (private state could be committed)",
                 "add it so private state stays uncommitted: echo '.xlii/' >> .gitignore",
                 "echo '.xlii/' >> .gitignore")
        else:
            ok(".xlii/ ignored by git")
        from xlii.storage import LocalIndex
        if LocalIndex(project).exists():
            ok("local search index present (offline search works)")
        else:
            warn("no local search index yet",
                 "build it so offline search works: xlii sync",
                 "xlii sync")
        # Orphaned manifest entries: remembered remotely, gone locally.
        try:
            from xlii.manifest import Manifest
            manifest = Manifest.load(project.manifest_path)
            orphans = [rel for rel in manifest.entries if not (project.project_root / rel).exists()]
            if orphans:
                warn(f"{len(orphans)} manifest entr(ies) have no local file (will delete remotely on next sync)",
                     "preview the remote deletions first: xlii sync --dry-run",
                     "xlii sync --dry-run")
            else:
                ok("manifest matches the local tree")
        except Exception as e:
            warn(f"manifest unreadable: {e}", "delete .xlii/manifest.json and re-sync")
        # Hooks hygiene: files that look like hooks but aren't executable.
        from xlii.hooks import inert_hooks
        inert = inert_hooks(project.xli_dir)
        if inert:
            # Repair ALL inert hooks, not just the first — the count in the
            # warning promises every one is fixed. Quote each path so spaces
            # and shell-significant characters are preserved safely.
            listed = " ".join(shlex.quote(str(p)) for p in inert)
            warn(f"{len(inert)} hook file(s) not executable (silently skipped)",
                 f"make them executable: chmod +x {listed}",
                 f"chmod +x {listed}")

        from xlii.storage_backend import project_storage_kind

        kind = project_storage_kind(project)
        if kind == "pinecone":
            mem = getattr(GlobalConfig.load(), "memory", None) or {}
            pc = dict(mem.get("pinecone") or {})
            emb = dict(mem.get("embedding") or {})
            try:
                from xlii.embedder import resolve_embedding_block

                emb = resolve_embedding_block(emb)
            except Exception as e:  # an unknown preset: said below as no base_url
                bad(f"memory.embedding: {e}", "fix memory.embedding.preset in config.json")
            key_env = (pc.get("api_key_env") or "PINECONE_API_KEY").strip()
            if os.environ.get(key_env):
                ok(f"pinecone key ${key_env} set")
            else:
                bad(f"pinecone key ${key_env} unset",
                    f"export {key_env}=… for remote memory")
            emb_env = (emb.get("api_key_env") or "").strip()
            if not emb.get("base_url"):
                bad("memory.embedding.base_url missing",
                    "set memory.embedding in config.json for Pinecone projects")
            elif emb_env and not _gig_key_present(emb_env):
                bad(f"embedding key ${emb_env} unset",
                    f"store it: xlii auth set gig {emb_env} (or export it)")
            elif emb.get("base_url") and emb.get("model") and emb.get("dimension"):
                ok(f"embedding configured ({emb.get('model')}, dim {emb.get('dimension')})")
        elif kind == "drive":
            from xlii import google_oauth as _go
            from xlii.storage_drive import DriveBackend

            if not _go.is_connected("drive_files"):
                bad("this project keeps its memory on Google Drive, but Drive is not signed in here",
                    "xlii auth google drive-files", "xlii auth google drive-files")
            n, why = DriveBackend(project).waiting()
            if n:
                warn(f"{n} file{'s' if n != 1 else ''} waiting for Drive — {why}",
                     "xlii sync sends them once Drive answers", "xlii sync")
            else:
                ok(f"memory on Drive at {project.storage_ref}, nothing waiting")
        elif online and not project.local_only and kind == "collections":
            try:
                from xlii.sync import fetch_collection_state
                clients = Clients.from_config(GlobalConfig.load())
                state = fetch_collection_state(clients, project.collection_id)
                ok(f"collection reachable ({len(state)} docs)")
            except Exception as e:
                bad(f"collection unreachable: {type(e).__name__}: {e}",
                    "check key expiry (`xlii keys list`) / network; REPL still works degraded")
        elif not project.local_only and kind == "collections":
            _emit("note", "[dim](network checks skipped — pass --online to test the Collection)[/dim]")

        cfg = GlobalConfig.load()
        judges = cfg.effective_judges()
        if not any(
            isinstance(j, dict) and j.get("kind") == "cross_vendor" for j in judges.values()
        ):
            warn(
                "no cross_vendor judge profile configured",
                'add e.g. "judges": {"anthropic": {"kind": "cross_vendor", '
                '"provider": "anthropic", "model": "claude-sonnet-4-6", '
                '"api_key_env": "ANTHROPIC_API_KEY"}} for /loop fresh-eyes checks',
            )
        else:
            ok("cross_vendor judge profile configured")

    # The onion rung (proposals/onion-rung.md O5): silent unless xlii's tor is set up.
    try:
        from xlii.onion_setup import doctor_checks

        for sev, msg, fix in doctor_checks():
            if sev == "ok":
                ok(msg)
            elif sev == "bad":
                bad(msg, fix)
            else:
                warn(msg, fix)
    except Exception:  # noqa: BLE001 — a rung that cannot be read adds nothing
        pass

    return report


def _card_namespace(card: str) -> str:
    from xlii.plugin import Plugin
    from xlii.plugin_form import auth_namespace

    return auth_namespace(Plugin(id=card))


def card_key_rows() -> list[tuple[str, list[str], str, str]]:
    """``(card, seats holding it, key name, where it is)`` for every key a
    roster seat's installed loadout card declares — where is ``vault <ns>``,
    ``env`` or '' (missing). The vault is opened once; a value is never read
    into the report, only its presence."""
    import os

    from xlii.persona import Persona
    from xlii.plugin import Plugin
    from xlii.plugin_form import auth_namespace
    from xlii.roster import load_roster
    from xlii.seat_room import parse_loadout_plugins

    holders: dict[str, list[str]] = {}
    for name, seat in sorted(load_roster().seats.items()):
        try:
            persona = Persona(getattr(seat, "persona", "") or name)
            ids = parse_loadout_plugins(persona.loadout() if hasattr(persona, "loadout") else {})
        except Exception:  # noqa: BLE001 — an unreadable persona holds no cards
            continue
        for pid in ids:
            holders.setdefault(pid, []).append(name)
    vault = None
    try:
        from xlii.vault import Vault

        vault = Vault.unlock(create_if_missing=False)
    except Exception:  # noqa: BLE001 — sealed / absent: env only
        vault = None
    rows: list[tuple[str, list[str], str, str]] = []
    for pid in sorted(holders):
        card = Plugin(id=pid)
        try:
            if not card.exists():
                continue
            envs = [str(v).strip() for v in (card.auth_env_vars() or []) if str(v).strip()]
        except Exception:  # noqa: BLE001
            continue
        ns = auth_namespace(card)
        for env in envs:
            where = ""
            if vault is not None and str(vault.get(ns).get(env) or "").strip():
                where = f"vault {ns}"
            elif os.environ.get(env, "").strip():
                where = "env"
            rows.append((pid, holders[pid], env, where))
    return rows
