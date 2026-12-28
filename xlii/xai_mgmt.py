"""Read-only xAI Management + Billing API client — the account-hub data layer.

Thin GETs (one POST for usage) over ``management-api.x.ai`` for account status,
API-key inventory, and billing (prepaid balance / postpaid spend + limits).

READ-ONLY by design. Nothing here mutates the account: key CRUD lives in
``bootstrap.py``, and anything that *spends money* (prepaid top-up) or changes
limits/payment is deliberately absent — those must go through an explicit,
human-confirmed path and must never be reachable by the agent. See
``proposals/xai-account.md`` and the verified endpoint map.
"""

from __future__ import annotations

import re
from typing import Any, Optional

import httpx

MANAGEMENT_HOST = "https://management-api.x.ai"


class AccountError(RuntimeError):
    """A management/billing request failed (network or HTTP >= 400)."""


def _request(method: str, path: str, mgmt_key: str, *, json_body: Optional[dict] = None) -> Any:
    if method.upper() not in ("GET", "HEAD"):
        from xlii.power import assert_live

        assert_live(what=f"management API {method}")
    try:
        resp = httpx.request(
            method,
            f"{MANAGEMENT_HOST}{path}",
            headers={"Authorization": f"Bearer {mgmt_key}", "Accept": "application/json"},
            json=json_body,
            timeout=30.0,
        )
    except httpx.HTTPError as e:
        raise AccountError(f"request failed: {e}") from e
    if resp.status_code >= 400:
        raise AccountError(f"{method} {path} → {resp.status_code}: {resp.text[:200]}")
    if not resp.content:
        return None
    try:
        return resp.json()
    except ValueError:
        return resp.text


def _get(path: str, mgmt_key: str) -> Any:
    return _request("GET", path, mgmt_key)


def money_usd(val: Any) -> Optional[float]:
    """Parse a money value to dollars. The API returns USD *cents* as a string,
    bare or wrapped: ``{"val": "500000"}`` → 5000.0. Returns None if unparseable."""
    if isinstance(val, dict):
        if "val" in val:
            val = val.get("val")
        elif "amount" in val:
            return money_usd(val.get("amount"))
        elif "total" in val:
            return money_usd(val.get("total"))
        else:
            return None
    try:
        return int(val) / 100.0
    except (TypeError, ValueError):
        return None


def pick_usd(data: Any, *keys: str) -> Optional[float]:
    """First parseable money field among *keys* (nested dicts ok)."""
    if not isinstance(data, dict):
        return None
    for key in keys:
        got = money_usd(data.get(key))
        if got is not None:
            return got
    return None


def prepaid_total_usd(mgmt_key: str, team_id: str) -> Optional[float]:
    """Prepaid credits on the team. Live probe: body field is ``total`` (cents)."""
    data = prepaid_balance(mgmt_key, team_id)
    return pick_usd(data, "total", "balance", "amount", "available", "remaining")


def invoice_preview_usd(mgmt_key: str, team_id: str) -> Optional[float]:
    """Current postpaid cycle total from invoice preview."""
    data = invoice_preview(mgmt_key, team_id)
    got = pick_usd(data, "total", "amountDue", "amount", "totalUsd", "usd")
    if got is not None:
        return got
    totals = data.get("totals") if isinstance(data, dict) else None
    return pick_usd(totals or {}, "total", "amountDue", "amount", "usd")


# --- account / keys (management-api.x.ai/auth) ----------------------------- #

def list_teams(mgmt_key: str) -> list[dict]:
    data = _get("/auth/teams", mgmt_key)
    return data.get("teams", []) if isinstance(data, dict) else []


def resolve_active_team(mgmt_key: str, preferred: Optional[str] = None) -> Optional[str]:
    """The team this management key actually controls.

    ``preferred`` (cfg.team_id) wins if set — WITHOUT calling ``/auth/teams``:
    team-scoped management keys are forbidden that endpoint (403
    ``management-api-key-auth-forbidden``), so listing first broke the
    account pane for exactly the keys xAI now issues. Next: the key's own
    scope from the validation endpoint (no ACL needed). Last: the teams list
    — the single team, or the one whose api-keys endpoint accepts this key
    (keys are team-bound, so the others 403); the first team as a last resort.
    """
    if preferred:
        return preferred
    try:
        from xlii.bootstrap import (
            BootstrapError,
            team_id_from_validation,
            validate_management_key_meta,
        )

        tid = team_id_from_validation(validate_management_key_meta(mgmt_key))
        if tid:
            return tid
    except (BootstrapError, ImportError):
        pass  # older key shape — fall through to the teams list
    teams = list_teams(mgmt_key)
    if not teams:
        return None
    if len(teams) == 1:
        return teams[0].get("teamId")
    for t in teams:
        tid = t.get("teamId")
        try:
            list_keys(mgmt_key, tid)
            return tid
        except AccountError:
            continue
    return teams[0].get("teamId")


def team_status(mgmt_key: str, team_id: str) -> dict:
    """The team object (tier, ACLs, rate-limit overrides, MFA, ZDR, blocked…).

    ``{}`` when the key may not list teams (team-scoped management keys get a
    403 on ``/auth/teams``) — the object is display-only, so its absence
    must not sink the snapshot that billing/keys calls can still fill."""
    try:
        teams = list_teams(mgmt_key)
    except AccountError:
        return {}
    for t in teams:
        if t.get("teamId") == team_id:
            return t
    return {}


def list_keys(mgmt_key: str, team_id: str) -> list[dict]:
    """API-key inventory for the team (name, qps/qpm, aclStrings, disabled, expiry).

    Note: the management key is bound to one team; calling this with a different
    team_id returns 403 (raised as AccountError)."""
    data = _get(f"/auth/teams/{team_id}/api-keys", mgmt_key)
    if isinstance(data, dict):
        return data.get("apiKeys") or data.get("keys") or []
    return data if isinstance(data, list) else []


# --- billing (management-api.x.ai/v1/billing) ------------------------------ #

def spending_limits(mgmt_key: str, team_id: str) -> dict:
    data = _get(f"/v1/billing/teams/{team_id}/postpaid/spending-limits", mgmt_key)
    return (data.get("spendingLimits") if isinstance(data, dict) else None) or {}


def invoice_preview(mgmt_key: str, team_id: str) -> dict:
    """Current-cycle charges (line items by model, totals)."""
    data = _get(f"/v1/billing/teams/{team_id}/postpaid/invoice/preview", mgmt_key)
    return data if isinstance(data, dict) else {}


def list_invoices(mgmt_key: str, team_id: str) -> list[dict]:
    """Past invoices: invoice_number, createTime, invoiceStatus, total."""
    data = _get(f"/v1/billing/teams/{team_id}/invoices", mgmt_key)
    return (data.get("invoices") if isinstance(data, dict) else None) or []


def transactions(mgmt_key: str, team_id: str) -> list[dict]:
    """Prepaid balance changes: top-ups / spends / refunds
    (changeOrigin, amount, topupStatus, createTime)."""
    return prepaid_balance(mgmt_key, team_id).get("changes") or []


def prepaid_balance(mgmt_key: str, team_id: str) -> dict:
    data = _get(f"/v1/billing/teams/{team_id}/prepaid/balance", mgmt_key)
    return data if isinstance(data, dict) else {}


def usage_by_description(
    mgmt_key: str,
    team_id: str,
    *,
    start: str,
    end: str,
    time_unit: str = "TIME_UNIT_MONTH",
) -> list[tuple[str, float]]:
    """USD spend grouped by line-item description (model / feature) over [start, end].

    Returns ``[(label, usd), …]`` sorted by spend descending. ``start``/``end`` are
    ``"YYYY-MM-DD HH:MM:SS"`` strings. NOTE: the usage endpoint reports values
    already in **dollars** (unlike limits/balance, which are cents)."""
    body = {
        "analyticsRequest": {
            "timeRange": {"startTime": start, "endTime": end, "timezone": "Etc/GMT"},
            "timeUnit": time_unit,
            "values": [{"name": "usd", "aggregation": "AGGREGATION_SUM"}],
            "groupBy": ["description"],
            "filters": [],
        }
    }
    data = _request("POST", f"/v1/billing/teams/{team_id}/usage", mgmt_key, json_body=body)
    out: list[tuple[str, float]] = []
    for series in (data.get("timeSeries", []) if isinstance(data, dict) else []):
        label = (series.get("groupLabels") or series.get("group") or ["—"])[0]
        total = 0.0
        for dp in series.get("dataPoints", []):
            vals = dp.get("values") or []
            if vals:
                try:
                    total += float(vals[0])
                except (TypeError, ValueError):
                    # A non-numeric datapoint contributes nothing to the total.
                    pass
        out.append((str(label), total))
    out.sort(key=lambda x: x[1], reverse=True)
    return out


# --- the account in words (proposals/mojo-knows-its-house.md K3) ------------ #
# An always-on box was refused with 402 while the account held prepaid credit
# (e.g. $250.00). `xlii account status` printed the two numbers that explain it
# as `prepaid $-250.00` and `hard limit $0.00`: a credit shown as a debt, and a
# limit of zero with no word on what it does.

LIMIT_SOURCE_PREFIX = "SPENDING_LIMIT_SOURCE_"


def limit_source_words(raw: Any) -> str:
    """xAI's ``limitSource`` enum in plain words (e.g. ``prepaid balance``)."""
    word = str(raw or "").strip()
    if word.startswith(LIMIT_SOURCE_PREFIX):
        word = word[len(LIMIT_SOURCE_PREFIX):]
    word = re.sub(r"[^A-Za-z0-9_ -]", "", word)[:60]
    return word.replace("_", " ").strip().lower()


def account_facts(mgmt_key: str, team_id: str, *, start: str, end: str) -> dict:
    """The numbers that decide whether a request is paid for. Each is read on
    its own, so one refused endpoint leaves the others standing (its name is
    in ``unread``). Keys, all optional: ``credit_usd`` (prepaid credit; xAI
    reports a credit as a NEGATIVE total, so the sign is turned here, once),
    ``credit_used_usd`` (of it, this billing cycle), ``limit_usd`` (the
    effective hard spending limit), ``limit_source``, ``used_usd`` (usage in
    [start, end]), ``blocked`` (the team's blocked reasons)."""
    facts: dict = {"unread": []}

    def read(name: str, fn):
        try:
            return fn()
        except AccountError:
            facts["unread"].append(name)
            return None

    total = read("prepaid balance", lambda: prepaid_total_usd(mgmt_key, team_id))
    if total is not None:
        facts["credit_usd"] = -total if total else 0.0
    preview = read("invoice preview", lambda: invoice_preview(mgmt_key, team_id))
    if isinstance(preview, dict):
        core = preview.get("coreInvoice") if isinstance(preview.get("coreInvoice"), dict) else preview
        used = pick_usd(core, "prepaidCreditsUsed")
        if used is not None:
            facts["credit_used_usd"] = abs(used)
    limits = read("spending limits", lambda: spending_limits(mgmt_key, team_id))
    if isinstance(limits, dict) and limits:
        hard = money_usd(limits.get("effectiveHardSl"))
        if hard is not None:
            facts["limit_usd"] = hard
        source = limit_source_words(limits.get("limitSource"))
        if source:
            facts["limit_source"] = source
    usage = read("usage", lambda: usage_by_description(mgmt_key, team_id, start=start, end=end))
    if usage is not None:
        facts["used_usd"] = sum(v for _label, v in usage)
    team = read("team", lambda: team_status(mgmt_key, team_id))
    if isinstance(team, dict) and team.get("blockedReasons"):
        facts["blocked"] = [re.sub(r"[^A-Za-z0-9_ -]", "", str(b))[:60] for b in team["blockedReasons"]][:5]
    return facts


def _usd(amount: float) -> str:
    return f"${amount:,.2f}"


# Accounts with prepaid credit read a limit of $0.00 set by the prepaid balance
# while calls are answered when additional usage is on, and are refused with
# 402 while it is off; the reading is the same before and after. So the limit
# itself is not what refuses.
ZERO_LIMIT_WORDS = ("A limit of $0.00 set by the prepaid balance does not stop calls. xAI pays API calls from "
                    "the prepaid credit while additional usage is on, and refuses them with 402 while it is "
                    'off: grok.com/dashboard/billing, "Additional usage credits".')


def zero_limit_words(limit: Any, source: str) -> str:
    """The sentence under a spending limit of $0.00, or "" — said only for the
    one source it was seen under (the prepaid balance); a zero limit from any
    other source gets no sentence, since nothing is known about it."""
    if limit is None or limit != 0 or "prepaid balance" not in (source or ""):
        return ""
    return ZERO_LIMIT_WORDS


def account_words(facts: dict, *, period: str = "this month") -> list[str]:
    """:func:`account_facts` as sentences, one fact a line. Deterministic."""
    lines: list[str] = []
    credit = facts.get("credit_usd")
    if credit is not None:
        if credit >= 0:
            line = f"prepaid credit: {_usd(credit)}"
        else:
            line = f"prepaid balance: {_usd(-credit)} owed"
        if facts.get("credit_used_usd") is not None:
            line += f" · {_usd(facts['credit_used_usd'])} of credit used this billing cycle"
        lines.append(line)
    limit = facts.get("limit_usd")
    if limit is not None:
        line = f"spending limit: {_usd(limit)}"
        if facts.get("limit_source"):
            line += f', set by "{facts["limit_source"]}"'
        lines.append(line)
    if facts.get("used_usd") is not None:
        lines.append(f"used {period}: {_usd(facts['used_usd'])}")
    if facts.get("blocked"):
        lines.append("blocked: " + ", ".join(facts["blocked"]))
    zero = zero_limit_words(limit, facts.get("limit_source") or "")
    if zero:
        lines.append(zero)
    if facts.get("unread"):
        lines.append("not read (xAI refused the read): " + ", ".join(facts["unread"]))
    return lines

