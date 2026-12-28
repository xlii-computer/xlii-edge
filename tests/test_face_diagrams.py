"""Mermaid fences on the tape drawn as SVG by the vendored pele
(js/diagrams.js; owner 2026-11-09, "pele.run" — "yes")."""

from __future__ import annotations

import json
import shutil
import subprocess

import pytest

from xlii.serve_face import default_assets_dir

ASSETS = default_assets_dir()

# A DOM just big enough for diagrams.js: elements with children, parentElement,
# replaceWith/after/appendChild, querySelectorAll for `pre > code.language-mermaid`.
_HARNESS = r"""
class El {
  constructor(tag) { this.tagName = tag.toUpperCase(); this.children = []; this.parentElement = null;
                     this.className = ""; this._text = ""; this._html = ""; }
  get textContent() { return this._text; }
  set textContent(v) { this._text = String(v); }
  get innerHTML() { return this._html; }
  set innerHTML(v) { this._html = String(v); }
  appendChild(c) { if (c.parentElement) c.remove(); c.parentElement = this; this.children.push(c); return c; }
  remove() { const p = this.parentElement; if (!p) return; p.children.splice(p.children.indexOf(this), 1);
             this.parentElement = null; }
  replaceWith(n) { const p = this.parentElement, i = p.children.indexOf(this);
                   p.children[i] = n; n.parentElement = p; this.parentElement = null; }
  after(n) { const p = this.parentElement, i = p.children.indexOf(this);
             p.children.splice(i + 1, 0, n); n.parentElement = p; }
  querySelectorAll(sel) {
    const out = [];
    const walk = (e) => { for (const c of e.children) {
      if (c.tagName === "CODE" && c.className === "language-mermaid" && c.parentElement.tagName === "PRE") out.push(c);
      walk(c); } };
    walk(this); return out;
  }
}
globalThis.document = { createElement: (t) => new El(t) };
const { renderDiagrams } = await import(DIAGRAMS);
const pele = await import(PELE);

function tape(sources) {
  const root = new El("div");
  for (const [lang, text] of sources) {
    const pre = root.appendChild(new El("pre"));
    const code = pre.appendChild(new El("code"));
    code.className = lang ? `language-${lang}` : "";
    code.textContent = text;
  }
  return root;
}

const out = {};
const root = tape([["mermaid", "flowchart LR\n  A[ask] --> B[answer]"], ["python", "print(1)"],
                   ["mermaid", "flowchart LR\n  A -->"]]);
out.drawn = await renderDiagrams(root, () => Promise.resolve(pele));
out.kinds = root.children.map((c) => c.tagName + (c.className ? "." + c.className : ""));
out.svg = root.children[0].innerHTML.slice(0, 120);
out.sourceKept = root.children[1].children.map((c) => c.tagName);
out.error = root.children.find((c) => c.className === "md-diagram-error")?.textContent || "";
const failed = tape([["mermaid", "flowchart LR\n  A --> B"]]);
out.unloaded = await renderDiagrams(failed, () => Promise.reject(new Error("offline")));
out.unloadedKinds = failed.children.map((c) => c.tagName);
let loads = 0;
out.none = await renderDiagrams(tape([["python", "x = 1"]]), () => { loads += 1; return Promise.resolve(pele); });
out.loads = loads;
console.log(JSON.stringify(out));
"""


def _run(tmp_path) -> dict:
    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    script = tmp_path / "diagrams.mjs"
    script.write_text(
        f"const DIAGRAMS = {json.dumps((ASSETS / 'js/diagrams.js').resolve().as_uri())};\n"
        f"const PELE = {json.dumps((ASSETS / 'vendor/pele.js').resolve().as_uri())};\n" + _HARNESS,
        encoding="utf-8")
    r = subprocess.run([node, str(script)], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout.strip().splitlines()[-1])


def test_a_mermaid_fence_becomes_an_svg_with_its_source_kept_and_a_bad_one_says_why(tmp_path):
    """source: owner 2026-11-09 "it has to do with mermail fils and chart flow" — "pele.run" — "yes" """
    out = _run(tmp_path)
    assert out["drawn"] == 1
    assert out["kinds"] == ["DIV.md-diagram", "DETAILS.md-diagram-src", "PRE", "PRE",
                            "DIV.md-diagram-error"]
    assert out["svg"].startswith('<svg xmlns="http://www.w3.org/2000/svg" class="pele pele-flowchart"')
    assert out["sourceKept"] == ["SUMMARY", "PRE"]                        # the source, one click away
    assert out["error"].startswith("diagram not drawn: Parse error on line 2")


def test_the_bundle_loads_only_for_a_diagram_and_a_failed_load_leaves_the_code(tmp_path):
    """source: invariant the ~700 kB renderer never loads with the face, only for a tape that has a diagram; offline, the fence stays code"""
    out = _run(tmp_path)
    assert out["none"] == 0 and out["loads"] == 0
    assert out["unloaded"] == 0 and out["unloadedKinds"] == ["PRE"]


def test_the_markdown_renderer_hands_every_message_to_the_diagram_pass():
    """source: shape"""
    md = (ASSETS / "js/markdown.js").read_text()
    assert 'import { renderDiagrams } from "./diagrams.js";' in md and "renderDiagrams(div);" in md
    css = (ASSETS / "css/face.css").read_text()
    assert ".md-diagram {" in css and "--pele-fg: var(--fg);" in css
