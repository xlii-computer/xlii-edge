"""Closed HTML form for lint — two pointers and Run (proposals/lint.md L3).

The lint form is the feature in one gesture: point at an artifact, optionally
name the comparison (empty = inferred), Run. Findings render as a table; the
report NAMES the comparison + pack used so the routing is honest — packs are
not axes you invent at run time.

    artifact:  [ pointer → the .sh / the .py / the turn dump / the pack ]
    check:     [ comparison — empty = inferred ]     [ Run ]

Desk-only by construction: ``lint_run`` is not on the glass allowlists — a
lint may hit the evaluator (L2 rubric ring), and paid calls stay off the
phone program, same as the grid.
"""

from __future__ import annotations

from typing import Any

REV = "lint2"


def form_spec() -> dict[str, Any]:
    spec: dict[str, Any] = {
        "plugin": "lint",
        "action": "run",
        "title": "Lint",
        "lead": ("Point at a file, name the check (or leave it to infer), Run. "
                 "Closed rules first; the evaluator only judges the residue."),
        "error": "",
        "rev": REV,
    }
    try:
        from xlii.lint import stock_samples

        spec["samples"] = stock_samples()
    except Exception:
        spec["samples"] = []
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
form { display: flex; flex-direction: column; gap: 10px; max-width: 44rem; }
label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; opacity: .85; }
input {
  font: 13px/1.4 ui-monospace, monospace; color: inherit;
  background: color-mix(in srgb, CanvasText 6%, transparent);
  border: 1px solid color-mix(in srgb, CanvasText 22%, transparent);
  border-radius: 6px; padding: 8px 10px;
}
.go { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 4px; align-items: center; }
button {
  font: 13px inherit; color: inherit; cursor: pointer;
  background: color-mix(in srgb, CanvasText 10%, transparent);
  border: 1px solid color-mix(in srgb, CanvasText 28%, transparent);
  border-radius: 6px; padding: 8px 12px;
}
button:hover { background: color-mix(in srgb, CanvasText 16%, transparent); }
.note { opacity: .7; font-size: 12px; }
#status { font-size: 12px; opacity: .8; min-height: 1.2em; }
#used { font-size: 12px; opacity: .7; margin: 8px 0 0; }
table { border-collapse: collapse; margin-top: 10px; font-size: 13px; }
th, td {
  border: 1px solid color-mix(in srgb, CanvasText 18%, transparent);
  padding: 5px 10px; text-align: left; vertical-align: top;
}
th { font-weight: 600; font-size: 12px; opacity: .85; }
td.kind { font-variant-numeric: tabular-nums; white-space: nowrap; }
.clean { margin-top: 12px; opacity: .8; }
.samples { display: flex; flex-wrap: wrap; gap: 6px; align-items: center;
           margin-top: 12px; max-width: 44rem; }
.samples .sl { font-size: 12px; opacity: .7; margin-right: 2px; }
.chip { font: 12px ui-monospace, monospace; padding: 3px 8px; }
"""

_JS = """
(function () {
  document.getElementById("packs").addEventListener("click", function () {
    window.parent.postMessage({ type: "xlii-open-pane", pane: "packs" }, "*");
  });
  Array.prototype.forEach.call(document.querySelectorAll(".chip"), function (b) {
    b.addEventListener("click", function () {
      document.getElementById("path").value = "sample:" + b.getAttribute("data-sample");
      document.getElementById("comparison").value = "";
      document.getElementById("go").click();
    });
  });
  document.getElementById("go").addEventListener("click", function (e) {
    e.preventDefault();
    var path = (document.getElementById("path").value || "").trim();
    var comparison = (document.getElementById("comparison").value || "").trim();
    var status = document.getElementById("status");
    if (!path) { status.textContent = "point at a file first"; return; }
    status.textContent = "linting " + path + "…";
    window.parent.postMessage({ type: "xlii-lint-run",
      path: path, comparison: comparison }, "*");
  });

  window.addEventListener("message", function (e) {
    if (e.source !== window.parent) return;
    var d = e.data;
    if (!d || d.type !== "xlii-lint-result") return;
    var status = document.getElementById("status");
    var used = document.getElementById("used");
    var host = document.getElementById("result");
    host.textContent = "";
    if (d.error) { status.textContent = d.error; used.textContent = ""; return; }
    status.textContent = d.count + " finding" + (d.count === 1 ? "" : "s");
    used.textContent = "checked " + (d.path || "") + " via "
      + (d.comparison || "(inferred)");
    var rows = d.findings || [];
    if (!rows.length) {
      var ok = document.createElement("div");
      ok.className = "clean";
      ok.textContent = "clean — no findings.";
      host.appendChild(ok);
      return;
    }
    var table = document.createElement("table");
    var head = table.insertRow();
    ["kind", "where", "rule", "evidence"].forEach(function (h) {
      head.appendChild(document.createElement("th")).textContent = h;
    });
    rows.forEach(function (f) {
      var tr = table.insertRow();
      var k = tr.insertCell(); k.className = "kind"; k.textContent = f.kind || "";
      tr.insertCell().textContent = f.locator || "";
      tr.insertCell().textContent = f.rule_id || "";
      tr.insertCell().textContent = f.evidence || "";
    });
    host.appendChild(table);
  });
})();
"""


def _samples_html(names: list[str]) -> str:
    """Clickable demo chips: fill the artifact with sample:<name> and run."""
    import html as _h

    if not names:
        return ""
    chips = "".join(
        f'<button type="button" class="chip" data-sample="{_h.escape(n, quote=True)}">'
        f'{_h.escape(n)}</button>' for n in names)
    return (f'<div class="samples"><span class="sl">try a sample:</span>{chips}</div>')


def render_form_html(spec: dict[str, Any]) -> str:
    title = str(spec.get("title") or "Lint")
    lead = str(spec.get("lead") or "")
    samples = _samples_html(list(spec.get("samples") or []))
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><style>{_CSS}</style></head>
<body>
<h1>{title}</h1>
<p class="lead">{lead}</p>
<form>
  <label>artifact — the file to check
    <input id="path" placeholder="path/to/deploy.sh" autocomplete="off" spellcheck="false">
  </label>
  <label>check — the comparison (blank = inferred from the file)
    <input id="comparison" placeholder="e.g. shell-safety · leave blank to infer"
           autocomplete="off" spellcheck="false">
  </label>
  <div class="go">
    <button id="go" type="button">Run</button>
    <button id="packs" type="button" title="every pack: stock, this desk, drafts">packs ▸</button>
    <span id="status"></span>
  </div>
</form>
{samples}
<p id="used"></p>
<div id="result"></div>
<p class="note">Closed rules always run; the evaluator judges only the residue
a pack named (and only with a key). The packs used show above — packs are not
axes you invent here.</p>
<script>{_JS}</script>
</body></html>"""


def lint_result_payload(path: str, comparison: str = "", *,
                        cfg: Any = None) -> dict[str, Any]:
    """Run lint server-side and shape the wire result. Findings as IR rows;
    the inferred comparison is named so routing is honest."""
    from xlii.lint import Finding, infer_comparison, lint, resolve_sample

    p = (path or "").strip()
    if not p:
        return {"error": "no artifact — point at a file"}
    comp = (comparison or "").strip()
    findings = lint(p, comparison=comp, cfg=cfg)
    resolved = comp or (infer_comparison(resolve_sample(p)) or "(none)")
    rows = [
        {"kind": f.kind, "locator": f.locator, "rule_id": f.rule_id,
         "evidence": f.evidence, "pack_id": f.pack_id}
        for f in findings if isinstance(f, Finding)
    ]
    return {"path": p, "comparison": resolved, "count": len(rows),
            "findings": rows}
