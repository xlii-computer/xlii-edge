"""Closed HTML form for roster → + seat (same-slot navigation).

Seeds ``/seat add``. Does not write ``roster.json`` itself.
"""

from __future__ import annotations

import html
from typing import Any


def _esc(s: Any) -> str:
    return html.escape("" if s is None else str(s), quote=True)


def seed_add_command(
    name: str,
    *,
    role: str = "",
    hire: str = "read",
    brain: str = "pool",
    cap: str = "worker",
) -> str:
    """The ``/seat add`` line a fluent human would type. Defaults omitted."""
    name = (name or "").strip()
    if not name:
        return ""
    parts = ["/seat", "add", name]
    role = (role or "").replace('"', "").strip()
    if role:
        parts.extend(["--role", f'"{role}"'])
    hire = (hire or "read").strip() or "read"
    if hire != "read":
        parts.extend(["--hire", hire])
    brain = (brain or "pool").strip() or "pool"
    if brain != "pool":
        parts.extend(["--brain", brain])
    cap = (cap or "worker").strip() or "worker"
    if cap != "worker":
        parts.extend(["--cap", cap])
    return " ".join(parts)


def _known_gigs() -> list[str]:
    try:
        from xlii.chat_backend import GIG_PRESETS

        return sorted(GIG_PRESETS)
    except Exception:
        return []


def form_spec() -> dict[str, Any]:
    from xlii.stock_seats import STOCK_SEATS

    stock = [{"name": n, "tagline": sp.tagline}
             for n, sp in sorted(STOCK_SEATS.items())]
    gigs = _known_gigs()
    spec: dict[str, Any] = {
        "plugin": "seat",
        "action": "make",
        "title": "New seat",
        "lead": "Name the seat and its job — Add runs /seat add for you. It starts working when you chat with it or Mojo assigns it.",
        "gigs": gigs,
        "stock": stock,
        "error": "",
        "rev": "hire2",
    }
    spec["html"] = render_form_html(spec)
    return spec


_CSS = """
:root { color-scheme: dark light; }
* { box-sizing: border-box; }
html, body { margin: 0; height: 100%; }
body {
  font: 14px/1.45 system-ui, sans-serif;
  color: CanvasText;
  background: transparent;
  padding: 16px 18px 20px;
}
h1 { font-size: 15px; font-weight: 600; margin: 0 0 4px; }
.lead { margin: 0 0 14px; font-size: 12px; opacity: .7; }
form { display: flex; flex-direction: column; gap: 10px; max-width: 36rem; }
label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; opacity: .85; }
select, input {
  font: 14px/1.3 inherit; color: inherit;
  background: color-mix(in srgb, CanvasText 6%, transparent);
  border: 1px solid color-mix(in srgb, CanvasText 22%, transparent);
  border-radius: 6px; padding: 8px 10px;
}
.go { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 4px; }
button {
  font: 13px inherit; color: inherit; cursor: pointer;
  background: color-mix(in srgb, CanvasText 10%, transparent);
  border: 1px solid color-mix(in srgb, CanvasText 28%, transparent);
  border-radius: 6px; padding: 8px 12px;
}
button:hover { background: color-mix(in srgb, CanvasText 16%, transparent); }
.note { opacity: .7; font-size: 13px; }
#gig_wrap { display: none; }
"""


def render_form_html(spec: dict[str, Any]) -> str:
    gigs = spec.get("gigs") or []
    gig_opts = "".join(f'<option value="{_esc(g)}"></option>' for g in gigs)
    stock = spec.get("stock") or []
    stock_opts = "".join(
        f'<option value="{_esc(st["name"])}">{_esc(st["name"])} — {_esc(st["tagline"])}</option>'
        for st in stock
    )
    del stock
    return f"""<!doctype html><html><head><meta charset="utf-8"><style>{_CSS}</style></head><body>
<h1>{_esc(spec.get("title") or "New seat")}</h1>
<p class="lead">{_esc(spec.get("lead") or "")}</p>
<label>stock cast — a premade agent, keys plugged in later<select id="stock">
  <option value="" selected>— pick a stock agent —</option>
  {stock_opts}
</select></label>
<div class="go"><button type="button" id="stock_go">Install stock agent</button></div>
<p class="note">Install writes the persona + seat with its capabilities
(configurable afterwards — stock is a start, not a cage). Or build your own below.</p>
<hr style="opacity:.15;width:100%">
<form id="f">
<label>name — what you'll call this seat<input name="name" required placeholder="e.g. scout" autocomplete="off" spellcheck="false"></label>
<label>role — the job description; what Mojo delegates by<input name="role" required placeholder="what is this seat for?" autocomplete="off" spellcheck="false"></label>
<label>hire — read: investigates only · write: can change files<select name="hire">
  <option value="read" selected>read — investigates only</option>
  <option value="write">write — can change files</option>
</select></label>
<label>brain — who thinks for it: your key pool, the home brain, or a gig provider<select name="brain_kind" id="brain_kind">
  <option value="pool" selected>pool — your key pool</option>
  <option value="home">home — the home brain</option>
  <option value="gig">gig — a gig provider</option>
</select></label>
<label id="gig_wrap">gig name<input name="gig_name" list="gigs" placeholder="provider name" autocomplete="off" spellcheck="false"></label>
<datalist id="gigs">{gig_opts}</datalist>
<label>cap — worker: standard seat · operator: higher cap; config/kill/grant still refused<select name="cap">
  <option value="worker" selected>worker</option>
  <option value="operator">operator</option>
</select></label>
<div class="go">
  <button type="button" id="go">Add seat</button>
  <button type="button" id="cancel">Cancel</button>
</div>
</form>
<p class="note">Add runs the composed /seat add — it lands in the transcript
like a typed command. The form never writes the roster itself.</p>
<script>
function fire(text){{ parent.postMessage({{type:"xlii-submit", text:text}}, "*"); }}
document.getElementById("stock_go").addEventListener("click", function(){{
  var n = document.getElementById("stock").value;
  if (!n) return;
  parent.postMessage({{type:"xlii-stock-seat", name:n}}, "*");
}});
function back(){{ parent.postMessage({{type:"xlii-open-pane", pane:"roster"}}, "*"); }}
function syncGig(){{
  const wrap = document.getElementById("gig_wrap");
  wrap.style.display = document.getElementById("brain_kind").value === "gig" ? "flex" : "none";
}}
document.getElementById("brain_kind").onchange = syncGig;
syncGig();
document.getElementById("cancel").onclick = back;
document.getElementById("go").onclick = () => {{
  const fd = new FormData(document.getElementById("f"));
  const name = (fd.get("name")||"").trim();
  if (!name) return;
  const role = (fd.get("role")||"").replace(/"/g, "").trim();
  if (!role) return;
  const hire = (fd.get("hire")||"read").trim() || "read";
  const kind = (fd.get("brain_kind")||"pool").trim() || "pool";
  const gig = (fd.get("gig_name")||"").replace(/"/g, "").trim();
  let brain = kind;
  if (kind === "gig") {{
    if (!gig) return;
    brain = "gig:" + gig;
  }}
  const cap = (fd.get("cap")||"worker").trim() || "worker";
  let line = "/seat add " + name;
  line += " --role \\"" + role + "\\"";
  if (hire !== "read") line += " --hire " + hire;
  if (brain !== "pool") line += " --brain " + brain;
  if (cap !== "worker") line += " --cap " + cap;
  fire(line);
}};
</script>
</body></html>"""
