"""xAI's own rates into the owner's pricing table (2026-10-25).

The footer said ``≥$0.329 (+unknown)`` while nearly every call of the night
was unpriced: the table held one model (``grok-build-0.1``) and the seats ran
on ``grok-4.7``. xlii never ships a rate (``xlii/cost.py``); xAI publishes its
own on ``GET /v1/language-models`` — ``prompt_text_token_price``,
``cached_prompt_text_token_price``, ``completion_text_token_price`` in units of
1/10000 USD per million tokens (``grok-build-0.1``'s 10000 / 20000 is the
owner's own $1.00 / $2.00, read 2026-10-25). ``/model --prices`` reads them
for the models this box uses and writes them into ``cfg.pricing`` — the
owner's word, shown row by row. Other providers publish no rate list; their
rates stay the owner's to set.
"""

from __future__ import annotations

from typing import Any, Optional

UNIT = 10000.0                      # the list's price per million tokens ÷ this = USD
FIELDS = (("input_per_million", "prompt_text_token_price"),
          ("cached_input_per_million", "cached_prompt_text_token_price"),
          ("output_per_million", "completion_text_token_price"))


def rates_from_entry(entry: dict) -> Optional[dict]:
    """One language-models entry as a pricing row, or None when it carries no
    prompt and completion price."""
    out: dict[str, float] = {}
    for ours, theirs in FIELDS:
        v = entry.get(theirs)
        if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
            out[ours] = round(float(v) / UNIT, 6)
    if "input_per_million" not in out or "output_per_million" not in out:
        return None
    return out


def catalog(cfg: Any, http_get: Any = None) -> tuple[dict[str, dict], str]:
    """``{model id or alias: rates}`` from xAI's list, and '' or why not. Tries
    each configured key until one answers (a pool often holds a dead one)."""
    import httpx

    get = http_get or httpx.get
    keys = [kp.api_key for kp in cfg.key_pairs() if getattr(kp, "api_key", "")]
    if not keys:
        return {}, "no xAI key on this box"
    url = f"{cfg.api_base_url()}/language-models"
    why = ""
    for k in keys:
        try:
            r = get(url, headers={"Authorization": f"Bearer {k}"}, timeout=15)
        except Exception as e:  # noqa: BLE001 — the next key, then the reason
            why = type(e).__name__
            continue
        if r.status_code >= 400:
            why = f"HTTP {r.status_code}"
            continue
        data = r.json()
        items = data.get("models") or data.get("data") or [] if isinstance(data, dict) else []
        out: dict[str, dict] = {}
        for m in items:
            if not isinstance(m, dict):
                continue
            rates = rates_from_entry(m)
            if rates is None:
                continue
            for name in [m.get("id"), *(m.get("aliases") or [])]:
                if isinstance(name, str) and name:
                    out[name] = rates
        return out, ""
    return {}, why or "no key answered"


def models_in_use(cfg: Any, ledger_lines: Optional[list[dict]] = None) -> list[str]:
    """The xAI ids this box runs: the role slots, the system brain, and every
    model the ledger recorded."""
    from xlii.brains import brain_model, system_brain

    names = [cfg.get_model_for_role(r) for r in ("orchestrator", "worker", "chat", "help")]
    names.append(brain_model(system_brain(cfg)) or "")
    for r in ledger_lines or []:
        names.append(str(r.get("model") or ""))
    seen: list[str] = []
    for n in names:
        n = (n or "").strip()
        if n and n not in seen:
            seen.append(n)
    return seen


def pull(cfg: Any, ledger_lines: Optional[list[dict]] = None, http_get: Any = None) -> tuple[list[str], str]:
    """Write xAI's rates for every model in use into ``cfg.pricing`` (the
    caller saves). Returns the lines to show, and '' or why nothing came."""
    table, why = catalog(cfg, http_get)
    if not table:
        return [], why
    pricing = dict(getattr(cfg, "pricing", None) or {})
    lines: list[str] = []
    for model in models_in_use(cfg, ledger_lines):
        rates = table.get(model)
        if rates is None:
            continue
        old = pricing.get(model)
        pricing[model] = {**(old or {}), **rates}
        change = "set" if not old else ("unchanged" if old == pricing[model] else "updated")
        lines.append(f"{model}: in ${rates['input_per_million']:g} · cached "
                     f"${rates.get('cached_input_per_million', 0):g} · out ${rates['output_per_million']:g} "
                     f"per million — {change}")
    cfg.pricing = pricing
    return lines, ""
