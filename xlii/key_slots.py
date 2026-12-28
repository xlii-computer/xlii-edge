"""Key slots — every place a credential can plug in, enumerated.

The jev.set face form was the gem (owner call): a key enters through a
closed form, lands in the vault, and never rides chat, tape, or agent.
This module generalizes it. A SLOT is a known credential socket — a
plugin's ``auth_env_vars`` entry, a gig provider's ``api_key_env`` — with
a set/unset state and a DOOR (the form that stores it). The keys:// pane
lists the slots; onboarding walks them ("you have these sockets — plug
in what you own").

Storage map (one vault, honest namespaces):
* plugin keys    → ns ``<plugin_id>`` (the plugin's own set form, unchanged)
* gig keys       → ns ``gig``, keyed by api_key_env (two providers sharing
                   ANTHROPIC_API_KEY correctly share one slot)
* chat/xmpp keys → their existing namespaces (listed as info, managed by
                   their own doors)
* management key → ns ``xlii:xai`` (reserved; one info row — vault or env —
                   its door is `xlii auth mgmt set` in a terminal)
"""

from __future__ import annotations

from typing import Any

# The generic key_store wire verb may write ONLY these namespaces — plugin
# secrets keep their own forms/stripping, chat/xmpp keep their own doors.
STORE_NS_ALLOW = frozenset({"gig"})

# The shared slots a card's ``auth_vault:`` may name (``Plugin.auth_vault``):
# a card whose key is another door's — gemini-sandbox reads the gigwork gemini
# preset's GEMINI_API_KEY — has its presence checked there, so one key fills
# both. Presence only: a card's played env still comes from its own namespace.
SHARED_KEY_NS = STORE_NS_ALLOW


def _vault_view() -> dict[str, dict[str, str]]:
    """{ns: {key: value}} or {} when the vault is sealed/absent."""
    try:
        from xlii.vault import Vault

        v = Vault.unlock(create_if_missing=False)
        return {ns: v.get(ns) for ns in v.list_plugins()}
    except Exception:  # noqa: BLE001 — sealed vault = nothing set
        return {}


def key_slots(cfg: Any = None) -> list[dict[str, Any]]:
    """Every known slot, ready for the pane: kind, id, env, set, door."""
    if cfg is None:
        try:
            from xlii.config import GlobalConfig

            cfg = GlobalConfig.load()
        except Exception:  # noqa: BLE001 — no config yet: plugin slots only
            cfg = None
    vault = _vault_view()
    slots: list[dict[str, Any]] = []

    # Plugin slots — each declared auth var; the door is the plugin's own
    # store form (secrets stripped from agents there, as always).
    try:
        from xlii.plugin import list_plugins
        from xlii.plugin_form import first_store_action

        for p in list_plugins():
            try:
                envs = [e for e in (p.auth_env_vars() or []) if e]
                if not envs:
                    continue
                manifest = p.manifest()
                store = first_store_action(manifest) if manifest else None
                door = (f"pluginform://{p.id}/{store.id}" if store is not None
                        else f"plugins://{p.id}")
                ns = p.auth_vault()
                have = vault.get(ns, {})
                from xlii.plugin_form import env_held

                for env in envs:
                    in_vault = bool(str(have.get(env) or "").strip())
                    row = {"kind": "plugin", "id": p.id, "env": env,
                           "set": in_vault or env_held(ns, env), "door": door}
                    if ns != p.id:
                        # a shared gig key: the gig row's own rule — env second, said so
                        row["env_only"] = env_held(ns, env) and not in_vault
                    slots.append(row)
            except Exception:  # noqa: BLE001 — one bad manifest skips itself
                continue
    except Exception:  # noqa: BLE001 — no plugins dir yet
        pass

    # Gig slots — vault ns "gig" first, env second (resolve_gig_key order).
    try:
        import os

        from xlii.chat_backend import GIG_VAULT_NS, gig_providers

        have = vault.get(GIG_VAULT_NS, {})
        seen_env: set[str] = set()
        for name, prov in sorted(gig_providers(cfg).items()):
            env = getattr(prov, "api_key_env", "") or ""
            if not env or getattr(prov, "key_optional", False):
                continue
            if env in seen_env:
                continue
            seen_env.add(env)
            in_vault = bool(str(have.get(env) or "").strip())
            in_env = bool(os.environ.get(env, "").strip())
            slots.append({
                "kind": "gig", "id": name, "env": env,
                "set": in_vault or in_env,
                "env_only": in_env and not in_vault,
                "door": f"keyform://gig/{env}",
            })
    except Exception:  # noqa: BLE001 — no gig config
        pass

    return slots


def info_counts() -> list[tuple[str, int]]:
    """Read-only rows: key families managed by their own doors."""
    vault = _vault_view()
    out: list[tuple[str, int]] = []
    chat = vault.get("xlii:chat-keys", {})
    if chat:
        out.append(("chat keys (pool)", len(chat)))
    xmpp = vault.get("xlii:xmpp", {})
    if xmpp:
        out.append(("xmpp credentials", len(xmpp)))
    el = vault.get("elevenlabs", {})
    if el and str(el.get("ELEVENLABS_API_KEY") or "").strip():
        out.append(("elevenlabs voice key", 1))
    return out


def management_row() -> str:
    """The xAI management key's line: where it resolves from, never its value.
    No face form on purpose — its door is the terminal (`xlii auth mgmt set`),
    and :data:`STORE_NS_ALLOW` keeps the generic wire verb out of its slot."""
    from xlii.vault import MGMT_ENV, MGMT_STORE_CMD, management_key

    mk = management_key()
    if mk.value:
        return f"● {MGMT_ENV} · management key — {mk.label()}"
    return f"○ {MGMT_ENV} · management key — unset; store it in a terminal: {MGMT_STORE_CMD}"


def store_key(ns: str, env: str, value: str) -> str:
    """Write one key into the vault. Returns the receipt text; raises
    ValueError on a namespace outside :data:`STORE_NS_ALLOW` or empty
    input — errors name their cause (the vault-honesty rule)."""
    ns = (ns or "").strip().lower()
    env = (env or "").strip()
    if ns not in STORE_NS_ALLOW:
        allowed = ", ".join(sorted(STORE_NS_ALLOW))
        raise ValueError(f"key_store: namespace {ns!r} not allowed ({allowed})")
    if not env or not (value or "").strip():
        raise ValueError("key_store: need a key name and a non-empty value")
    from xlii.vault import Vault

    Vault.unlock(create_if_missing=True).set(ns, env, value.strip())
    from xlii.chat_backend import forget_gig_vault_cache

    forget_gig_vault_cache()        # a just-stored gig key counts on the next turn
    return f"stored {ns}.{env}"


# --------------------------------------------------------------------------- #
#  a pasted provider key is asked of its provider before it is stored
# --------------------------------------------------------------------------- #
#
# The management key got this on 2026-12-01 (bootstrap.store_management_key_checked,
# after an id pasted into a hidden prompt replaced the key that worked). A
# provider key takes the same road through `xlii auth set gig <ENV>`.

KEY_ACCEPTED, KEY_REFUSED, KEY_UNREACHABLE, KEY_UNCHECKED = "accepted", "refused", "unreachable", "unchecked"


def check_gig_key(env: str, value: str, cfg: Any = None, *, http_client: Any = None) -> tuple[str, str, str]:
    """Ask the provider that reads ``env`` whether it accepts ``value``: one
    model-list request sent with the value itself, nothing stored or cached.
    Returns ``(state, provider name, why)``. ``unchecked`` when no configured
    provider reads ``env`` (a workspace id, a key for a provider not added
    yet), or the provider could not be asked for a reason other than the
    network (no list endpoint, the house is dark). The text never holds the
    value. Never raises."""
    env = (env or "").strip()
    try:
        if cfg is None:
            from xlii.config import GlobalConfig

            cfg = GlobalConfig.load()
        from xlii.chat_backend import gig_providers

        readers = [p for _name, p in sorted(gig_providers(cfg).items())
                   if (getattr(p, "api_key_env", "") or "") == env and not getattr(p, "key_optional", False)]
    except Exception:  # noqa: BLE001 — no config, or a bad providers block: nothing to ask
        readers = []
    if not readers:
        return KEY_UNCHECKED, "", "no provider configured here reads it"
    from xlii import provider_models as pm

    provider = readers[0]
    reason, text = pm.check_key(provider, value, http_client=http_client)
    if not reason:
        return KEY_ACCEPTED, provider.name, ""
    if reason == pm.KEY:
        return KEY_REFUSED, provider.name, text
    if reason == pm.NETWORK:
        return KEY_UNREACHABLE, provider.name, text
    return KEY_UNCHECKED, provider.name, text


def store_gig_key_checked(env: str, value: str, cfg: Any = None, *,
                          http_client: Any = None) -> tuple[bool, list[str]]:
    """``xlii auth set gig <ENV>``: ask the provider about ``value`` BEFORE it
    goes in the vault. Returns ``(stored, lines)``; the lines say what arrived
    and what happened, and never hold the value.

    Refused → nothing stored, the key already there is kept. Unreachable → kept
    too when there is a key to keep; stored unchecked (and said so) when the
    slot is empty. Unchecked for any other reason → stored, with the reason.
    Accepted → stored."""
    from xlii.bootstrap import value_shape
    from xlii.chat_backend import GIG_VAULT_NS, forget_gig_vault_cache
    from xlii.vault import Vault

    env = (env or "").strip()
    v = (value or "").strip()
    if not env or not v:
        raise ValueError("need a key name and a non-empty value")
    state, who, why = check_gig_key(env, v, cfg, http_client=http_client)
    # a value no provider reads may be anything (a workspace id); only a key's tail is shown
    shape = value_shape(v, tail=bool(who))
    vault = Vault.unlock(create_if_missing=True)
    held = bool(str(vault.get(GIG_VAULT_NS).get(env) or "").strip())
    kept = [f"The {env} already in the vault was left as it is."] if held else []
    if state == KEY_REFUSED:
        return False, [f"{who} refused it: nothing stored. What arrived: {shape}.", why, *kept]
    if state == KEY_UNREACHABLE and held:
        return False, [f"could not reach {who} to check it: nothing stored. What arrived: {shape}.", why, *kept]
    vault.set(GIG_VAULT_NS, env, v)
    forget_gig_vault_cache()
    if state == KEY_ACCEPTED:
        return True, [f"{who} accepted it; stored {GIG_VAULT_NS}.{env}: {shape}"]
    if state == KEY_UNREACHABLE:
        return True, [f"stored {GIG_VAULT_NS}.{env} UNCHECKED: could not reach {who}. What arrived: {shape}.", why]
    if who:
        return True, [f"stored {GIG_VAULT_NS}.{env}, not checked: {shape}", why]
    return True, [f"stored {GIG_VAULT_NS}.{env}, not checked ({why}): {shape}"]


# --------------------------------------------------------------------------- #
#  the closed key form (keyform://<ns>/<env>)
# --------------------------------------------------------------------------- #

_FORM_CSS = """
:root { color-scheme: dark light; }
* { box-sizing: border-box; }
body { font: 14px/1.45 system-ui, sans-serif; color: CanvasText;
       background: transparent; padding: 16px 18px; margin: 0; }
h1 { font-size: 15px; font-weight: 600; margin: 0 0 4px; }
.lead { margin: 0 0 14px; font-size: 12px; opacity: .7; }
form { display: flex; flex-direction: column; gap: 10px; max-width: 34rem; }
input { font: 13px/1.4 ui-monospace, monospace; color: inherit;
  background: color-mix(in srgb, CanvasText 6%, transparent);
  border: 1px solid color-mix(in srgb, CanvasText 22%, transparent);
  border-radius: 6px; padding: 8px 10px; }
.go { display: flex; gap: 8px; }
button { font: 13px inherit; color: inherit; cursor: pointer;
  background: color-mix(in srgb, CanvasText 10%, transparent);
  border: 1px solid color-mix(in srgb, CanvasText 28%, transparent);
  border-radius: 6px; padding: 8px 12px; }
#status { font-size: 12px; opacity: .8; min-height: 1.2em; }
.note { opacity: .7; font-size: 12px; }
"""


def key_form_spec(ns: str, env: str) -> dict[str, Any]:
    """The closed store form for one slot — plugin='key' routes the client
    frame mapping; the secret rides the local wire exactly like plugin
    store forms, never the input bar or the tape."""
    ns = (ns or "").strip()
    env = (env or "").strip()
    title = f"Store {env}" if env else "Store key"
    html = f"""<!doctype html><html><head><meta charset="utf-8">
<style>{_FORM_CSS}</style></head><body>
<h1>{title}</h1>
<p class="lead">Vault slot: {ns}.{env}. The value is encrypted at rest and
never shown to agents or the chat.</p>
<form>
<input id="val" type="password" placeholder="paste the key" autocomplete="off">
<div class="go">
  <button type="button" id="go">Store</button>
  <span id="status"></span>
</div>
</form>
<p class="note">Stored keys win over environment variables; remove with the
same form by storing a new value.</p>
<script>
document.getElementById("go").addEventListener("click", function () {{
  var v = document.getElementById("val").value;
  var st = document.getElementById("status");
  if (!v.trim()) {{ st.textContent = "empty"; return; }}
  st.textContent = "storing…";
  parent.postMessage({{ type: "xlii-key-store",
    ns: {ns!r}, env: {env!r}, value: v }}, "*");
}});
window.addEventListener("message", function (e) {{
  if (e.source !== window.parent) return;
  var d = e.data;
  if (!d || d.type !== "xlii-key-stored") return;
  var st = document.getElementById("status");
  st.textContent = d.error ? d.error : "stored — the dot goes green";
  if (!d.error) document.getElementById("val").value = "";
}});
</script></body></html>"""
    return {"plugin": "key", "action": "store", "title": title,
            "ns": ns, "env": env, "rev": f"key-{ns}-{env}", "html": html}
