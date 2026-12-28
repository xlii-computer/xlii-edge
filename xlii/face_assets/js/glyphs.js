// The glyph picker (xlii/glyphs.py). Owner 2026-11-08: "since it's tauri, no
// shortcode is needed. just a button to show em all and let a user insert em
// when needed like a normal modern interface". The same table the TUI's
// :shortcode: popup reads, drawn as a grid by group above the input bar. A click
// inserts at the cursor and keeps the picker open for the next one; Escape, a
// click outside, or the button again close it. The table is asked for once.

let _wire = null;
let _groups = null;     // [{name, items: [[code, glyph], …]}] once the server answered
let _tab = 0;
let _filter = "";

function $(id) { return document.getElementById(id); }
function picker() { return $("glyphs"); }

function _insert(glyph) {
  const ta = $("input");
  if (!ta) return;
  const start = ta.selectionStart ?? ta.value.length;
  const end = ta.selectionEnd ?? start;
  ta.value = ta.value.slice(0, start) + glyph + ta.value.slice(end);
  const at = start + glyph.length;
  ta.setSelectionRange(at, at);
  ta.dispatchEvent(new Event("input", { bubbles: true }));   // the bar's own sizing and drafts follow
  ta.focus();
}

function _cells() {
  const grid = $("glyphs-grid");
  if (!grid || !_groups) return;
  grid.replaceChildren();
  const q = _filter.trim().toLowerCase();
  const pools = q ? _groups : [_groups[_tab]];
  pools.forEach((g) => {
    (g.items || []).forEach(([code, glyph]) => {
      if (q && !code.toLowerCase().includes(q)) return;
      const b = document.createElement("button");
      b.type = "button";
      b.className = "glyph-cell";
      b.textContent = glyph;
      b.title = `:${code}:`;
      b.setAttribute("aria-label", code);
      b.addEventListener("click", (e) => { e.stopPropagation(); _insert(glyph); });
      grid.appendChild(b);
    });
  });
  if (!grid.childElementCount) {
    const none = document.createElement("div");
    none.className = "glyphs-none";
    none.textContent = "nothing matches";
    grid.appendChild(none);
  }
}

function _tabs() {
  const bar = $("glyphs-tabs");
  if (!bar || !_groups) return;
  bar.replaceChildren();
  _groups.forEach((g, i) => {
    const t = document.createElement("button");
    t.type = "button";
    t.className = "glyphs-tab" + (i === _tab ? " current" : "");
    t.textContent = g.name;
    t.addEventListener("click", (e) => {
      e.stopPropagation();
      _tab = i;
      _filter = "";
      const f = $("glyphs-filter");
      if (f) f.value = "";
      _tabs();
      _cells();
    });
    bar.appendChild(t);
  });
}

export function applyGlyphs(ev) {
  if (!ev || !Array.isArray(ev.groups) || !ev.groups.length) return;
  _groups = ev.groups;
  _tab = Math.min(_tab, _groups.length - 1);
  _tabs();
  _cells();
}

function _open() {
  const p = picker();
  const btn = $("glyph-btn");
  if (!p) return;
  p.hidden = false;
  if (btn) btn.setAttribute("aria-expanded", "true");
  if (!_groups && _wire) _wire.send({ type: "glyphs" });
  else { _tabs(); _cells(); }
}

export function closeGlyphs() {
  const p = picker();
  const btn = $("glyph-btn");
  if (!p || p.hidden) return;
  p.hidden = true;
  if (btn) btn.setAttribute("aria-expanded", "false");
}

export function installGlyphs(wire) {
  _wire = wire;
  const btn = $("glyph-btn");
  const p = picker();
  if (!btn || !p) return;
  btn.addEventListener("click", (e) => {
    e.stopPropagation();
    if (p.hidden) _open(); else closeGlyphs();
  });
  p.addEventListener("click", (e) => e.stopPropagation());
  const f = $("glyphs-filter");
  if (f) {
    f.addEventListener("input", () => { _filter = f.value || ""; _cells(); });
    f.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.preventDefault(); closeGlyphs(); $("input")?.focus(); } });
  }
  document.addEventListener("click", () => closeGlyphs());
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !p.hidden) closeGlyphs(); });
}

/** The glass rising closes the picker. */
export function glyphsOnGlass(mode) {
  if (mode) closeGlyphs();
}
