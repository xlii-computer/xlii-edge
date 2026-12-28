"""Closed HTML form for the evaluate GRID — a spreadsheet whose formula
engine is calibrated judgment.

Rows = items (one per line), columns = axes; Run fires ``grid_run`` on the
wire (the maker-form bridge), the server batches ONE evaluator call per
axis (:mod:`xlii.evaluator` — one named score-question per item, the shape
probed live), and ``grid_result`` paints cells as score + confidence, with
the confidence driving the cell shading. Verdicts land in the table — no
writer model narrates them (the law).

Desk-only by construction: ``grid_run`` is not on the glass allowlists
(paid calls stay off the phone program until deliberately granted).
"""

from __future__ import annotations

import json
from typing import Any

REV = "grid1"
MAX_AXES = 6


def form_spec() -> dict[str, Any]:
    spec: dict[str, Any] = {
        "plugin": "grid",
        "action": "run",
        "title": "Evaluate grid",
        "lead": ("Rows are items, columns are axes. Run scores every cell "
                 "with the evaluator — calibrated numbers, not prose."),
        "error": "",
        "rev": REV,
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
form { display: flex; flex-direction: column; gap: 10px; max-width: 44rem; }
label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; opacity: .85; }
textarea, input {
  font: 13px/1.4 ui-monospace, monospace; color: inherit;
  background: color-mix(in srgb, CanvasText 6%, transparent);
  border: 1px solid color-mix(in srgb, CanvasText 22%, transparent);
  border-radius: 6px; padding: 8px 10px;
}
textarea { min-height: 84px; resize: vertical; }
.axes { display: flex; flex-direction: column; gap: 6px; }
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
table { border-collapse: collapse; margin-top: 12px; font-size: 13px; }
th, td {
  border: 1px solid color-mix(in srgb, CanvasText 18%, transparent);
  padding: 5px 10px; text-align: left;
}
th { font-weight: 600; font-size: 12px; opacity: .85; }
td.cell { font-variant-numeric: tabular-nums; }
td .conf { opacity: .55; font-size: 11px; margin-left: 6px; }
"""

_JS = """
(function () {
  var axisCount = 0;
  var MAX_AXES = %(max_axes)d;
  function addAxis(value) {
    if (axisCount >= MAX_AXES) return;
    axisCount += 1;
    var wrap = document.getElementById("axes");
    var inp = document.createElement("input");
    inp.className = "axis";
    inp.placeholder = "axis " + axisCount + " — e.g. usefulness in a machine shop";
    if (value) inp.value = value;
    wrap.appendChild(inp);
  }
  document.getElementById("addaxis").addEventListener("click", function (e) {
    e.preventDefault();
    addAxis("");
  });
  addAxis("");

  function payload() {
    var items = (document.getElementById("items").value || "")
      .split("\\n").map(function (s) { return s.trim(); })
      .filter(function (s) { return s; });
    var axes = Array.prototype.slice
      .call(document.querySelectorAll("input.axis"))
      .map(function (i) { return (i.value || "").trim(); })
      .filter(function (s) { return s; });
    var levels = (document.getElementById("levels").value || "").trim();
    return { items: items, axes: axes, levels: levels };
  }

  document.getElementById("go").addEventListener("click", function (e) {
    e.preventDefault();
    var p = payload();
    var status = document.getElementById("status");
    if (!p.items.length) { status.textContent = "no items — one per line"; return; }
    if (!p.axes.length) { status.textContent = "no axes — add at least one"; return; }
    status.textContent = "scoring " + p.items.length + " item(s) x "
      + p.axes.length + " axis(es)…";
    window.parent.postMessage({ type: "xlii-grid-run",
      items: p.items, axes: p.axes, levels: p.levels }, "*");
  });

  function fmt(n, digits) {
    return (typeof n === "number") ? n.toFixed(digits) : "—";
  }

  var lastResult = null;

  function toMarkdown() {
    if (!lastResult) return "";
    var d = lastResult;
    var lines = ["| item | " + (d.columns || []).join(" | ") + " |"];
    lines.push("|" + new Array((d.columns || []).length + 2).join("---|"));
    (d.rows || []).forEach(function (r) {
      var cells = (r.cells || []).map(function (c) {
        if (c && typeof c.score === "number") {
          return fmt(c.score, 2) + " (" + fmt(c.conf, 2) + ")";
        }
        return (c && c.error) ? "err" : "—";
      });
      lines.push("| " + r.item + " | " + cells.join(" | ") + " |");
    });
    if (d.note) lines.push("", "_" + d.note + "_");
    return lines.join("\\n");
  }

  window.addEventListener("message", function (e) {
    if (e.source !== window.parent) return;
    var d = e.data;
    if (!d) return;
    if (d.type !== "xlii-grid-result" && d.type !== "xlii-grid-saved") return;
    if (d.type === "xlii-grid-saved") {
      var st0 = document.getElementById("status");
      st0.textContent = d.error ? d.error
        : ("saved — " + (d.address || "artifact") + " (focus it from the tape card)");
      return;
    }
    var status = document.getElementById("status");
    if (d.error) { status.textContent = d.error; return; }
    status.textContent = d.note || "done";
    lastResult = { columns: d.columns || [], rows: d.rows || [],
                   note: d.note || "", inputs: payload() };
    var host = document.getElementById("result");
    host.textContent = "";
    var table = document.createElement("table");
    var head = table.insertRow();
    head.appendChild(document.createElement("th")).textContent = "item";
    (d.columns || []).forEach(function (c) {
      head.appendChild(document.createElement("th")).textContent = c;
    });
    (d.rows || []).forEach(function (r) {
      var tr = table.insertRow();
      var th = document.createElement("th");
      th.textContent = r.item;
      tr.appendChild(th);
      (r.cells || []).forEach(function (c) {
        var td = tr.insertCell();
        td.className = "cell";
        if (c && typeof c.score === "number") {
          var conf = (typeof c.conf === "number") ? c.conf : 0;
          td.innerHTML = "<b>" + fmt(c.score, 2) + "</b>"
            + "<span class=conf>" + fmt(conf, 2) + "</span>";
          td.style.background = "color-mix(in srgb, CanvasText "
            + Math.round(conf * 22) + "%%, transparent)";
        } else {
          td.textContent = (c && c.error) ? "✗" : "—";
          if (c && c.error) td.title = c.error;
        }
      });
    });
    host.appendChild(table);
    var row = document.createElement("div");
    row.className = "go";
    var copyBtn = document.createElement("button");
    copyBtn.type = "button";
    copyBtn.textContent = "Copy";
    copyBtn.addEventListener("click", function () {
      window.parent.postMessage({ type: "xlii-grid-copy", text: toMarkdown() }, "*");
      status.textContent = "copied as markdown";
    });
    var saveBtn = document.createElement("button");
    saveBtn.type = "button";
    saveBtn.textContent = "Save";
    saveBtn.addEventListener("click", function () {
      status.textContent = "saving…";
      window.parent.postMessage({ type: "xlii-grid-save",
        columns: lastResult.columns, rows: lastResult.rows,
        note: lastResult.note, inputs: lastResult.inputs }, "*");
    });
    row.appendChild(copyBtn);
    row.appendChild(saveBtn);
    host.appendChild(row);
  });
})();
"""


def render_form_html(spec: dict[str, Any]) -> str:
    title = str(spec.get("title") or "Evaluate grid")
    lead = str(spec.get("lead") or "")
    js = _JS % {"max_axes": MAX_AXES}
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><style>{_CSS}</style></head>
<body>
<h1>{title}</h1>
<p class="lead">{lead}</p>
<form>
  <label>items — one per line
    <textarea id="items" placeholder="an endmill&#10;a drill&#10;a banana"></textarea>
  </label>
  <div class="axes" id="axes"></div>
  <div class="go">
    <button id="addaxis" type="button">+ axis</button>
    <button id="go" type="button">Run</button>
    <span id="status"></span>
  </div>
  <label>levels — optional ordered JSON legend (blank = generic 1-10)
    <input id="levels" placeholder='["1 - scrap", "2 - rework", "3 - ship"]'>
  </label>
</form>
<div id="result"></div>
<p class="note">One evaluator call per axis; a verdict per cell — the shading
is the confidence. Verdicts are numbers for you to threshold, not prose.</p>
<script>{js}</script>
</body></html>"""


def grid_result_payload(
    items: list[str], axes: list[str], levels: str = "", *, cfg: Any = None,
) -> dict[str, Any]:
    """Run the grid server-side: ONE evaluator call per axis (each call =
    one named score-question per item). Per-axis failures land in the cells
    (✗ with the cause on hover), never as a dead grid."""
    from xlii.evaluator import (
        EvaluatorError,
        build_rank_questions,
        evaluate,
        parse_items,
        parse_levels,
    )

    parsed_items = parse_items(list(items))
    parsed_levels = parse_levels(levels or None)
    keys: list[str] = []
    rows: list[dict[str, Any]] = []
    per_axis: list[dict[str, Any]] = []
    total_in = total_out = 0
    for axis in axes:
        try:
            questions = build_rank_questions(parsed_items, axis, parsed_levels)
            if not keys:
                keys = list(questions)
            out = evaluate(parsed_items, questions, cfg=cfg)
            usage = out.get("usage") or {}
            total_in += int(usage.get("input_tokens") or 0)
            total_out += int(usage.get("output_tokens") or 0)
            per_axis.append({"answers": out.get("answers") or {}})
        except EvaluatorError as e:
            per_axis.append({"error": str(e)})
    if not keys:
        # every axis failed before building questions — surface the first
        first = per_axis[0].get("error", "no axes ran") if per_axis else "no axes ran"
        return {"error": first, "columns": list(axes), "rows": []}
    for i, key in enumerate(keys):
        label = parsed_items[i] if i < len(parsed_items) else key
        cells: list[dict[str, Any]] = []
        for col in per_axis:
            if "error" in col:
                cells.append({"error": col["error"]})
                continue
            a = col["answers"].get(key) or {}
            score = a.get("score")
            cells.append({
                "score": float(score) if isinstance(score, (int, float)) else None,
                "conf": float(a.get("confidence") or 0.0),
            })
        rows.append({
            "item": label if isinstance(label, str) else json.dumps(label)[:60],
            "cells": cells,
        })
    note = f"{len(rows)} item(s) x {len(axes)} axis(es) · {total_in}+{total_out} tokens"
    return {"columns": list(axes), "rows": rows, "note": note}


def grid_save_markdown(payload: dict[str, Any]) -> tuple[str, str]:
    """(filename, markdown) for a saved grid result — a research card.

    Frontmatter carries the machine-readable half (items/axes/levels/scores)
    so the sources:// intake can classify these without reformatting; the
    body is the human table. Verdicts only — nothing narrated."""
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc)
    stamp = now.strftime("%Y%m%d-%H%M%S")
    columns = [str(c) for c in (payload.get("columns") or [])]
    rows = payload.get("rows") or []
    inputs = payload.get("inputs") or {}
    note = str(payload.get("note") or "")

    card = {
        "kind": "research-card",
        "source": "evalgrid",
        "created": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "axes": columns,
        "levels": str(inputs.get("levels") or "") or "generic 1-10",
        "note": note,
        "cells": [
            {"item": str(r.get("item") or ""),
             "scores": [
                 {"score": c.get("score"), "conf": c.get("conf")}
                 if isinstance(c, dict) and c.get("score") is not None
                 else {"error": (c or {}).get("error", "")}
                 for c in (r.get("cells") or [])
             ]}
            for r in rows
        ],
    }
    lines = ["---", json.dumps(card, indent=1), "---", "",
             f"# Evaluate grid — {stamp}", "",
             "| item | " + " | ".join(columns) + " |",
             "|" + "---|" * (len(columns) + 1)]
    for r in rows:
        cells = []
        for c in (r.get("cells") or []):
            if isinstance(c, dict) and isinstance(c.get("score"), (int, float)):
                cells.append(f"{c['score']:.2f} ({float(c.get('conf') or 0):.2f})")
            else:
                cells.append("err" if (c or {}).get("error") else "—")
        lines.append(f"| {r.get('item', '')} | " + " | ".join(cells) + " |")
    if note:
        lines += ["", f"_{note}_"]
    lines.append("")
    return f"grid-{stamp}.md", "\n".join(lines)
