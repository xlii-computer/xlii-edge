/** Closed HTML slot body for taskmake / pluginmake.

The form is a sandboxed srcdoc (no open web). Seed still reviews the slash
in the parent input. Occupancy is the other visual slot (listing | form).
Srcdoc cannot inherit Face ``data-skin`` vars — ``themedSrcdoc`` copies them in.
*/

import { embedCssForSkin } from "./skins.js?v=pack1";

const TASK_SHAPES = ["linear", "params", "verdict", "rc", "split"];
const TASK_PARAMS = ["base", "path", "query", "ref", "topic"];
const TASK_BRANCHES = ["yes,no", "clean,dirty", "ok,fail", "ship,hold"];
const TASK_ARMS = ["a,b", "lint,types", "unit,integ"];
const TASK_POLICY = ["all", "any", "first_ok"];

const PLUGIN_EFFECT = ["read-only", "external-write", "local-system", "destructive"];
const PLUGIN_TRUST = ["subscription", "always-confirm"];
const PLUGIN_AUTH = ["none", "query", "header"];
const PLUGIN_OUTPUT = ["schema", "raw", "interpret"];

const _CSS = `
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
form { display: flex; flex-direction: column; gap: 12px; max-width: 36rem; }
label { display: flex; flex-direction: column; gap: 4px; font-size: 12px; opacity: .85; }
input, select {
  font: 14px/1.3 inherit; color: inherit;
  background: color-mix(in srgb, CanvasText 6%, transparent);
  border: 1px solid color-mix(in srgb, CanvasText 22%, transparent);
  border-radius: 6px; padding: 8px 10px;
}
input:focus, select:focus { outline: 1px solid color-mix(in srgb, CanvasText 45%, transparent); }
.check { flex-direction: row; align-items: center; gap: 8px; font-size: 14px; opacity: 1; }
.go { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 6px; }
button {
  font: 13px inherit; color: inherit; cursor: pointer;
  background: color-mix(in srgb, CanvasText 10%, transparent);
  border: 1px solid color-mix(in srgb, CanvasText 28%, transparent);
  border-radius: 6px; padding: 8px 12px;
}
button:hover { background: color-mix(in srgb, CanvasText 16%, transparent); }
.extras { display: flex; flex-direction: column; gap: 12px; }
`;

function _opts(list, cur) {
  return list.map((o) => `<option value="${o}"${o === cur ? " selected" : ""}>${o}</option>`).join("");
}

function _field(lab, control) {
  return `<label>${lab}${control}</label>`;
}

function _quoteJs() {
  return `function q(s){return '"'+String(s).replace(/\\\\/g,'\\\\\\\\').replace(/"/g,'\\\\"')+'"';}`;
}

function _taskSrc() {
  return `<!doctype html><html><head><meta charset="utf-8"><style>${_CSS}</style></head><body>
<h1>Task maker</h1>
<p class="lead">Name the pipe, pick a shape. Seed reviews the slash — send writes it.</p>
<form id="f">
${_field("name", `<input name="name" value="linear" placeholder="task name" autocomplete="off" spellcheck="false">`)}
${_field("start from (optional)", `<input name="clone" placeholder="stock name" autocomplete="off" spellcheck="false">`)}
${_field("shape", `<select name="shape">${_opts(TASK_SHAPES, "linear")}</select>`)}
<div class="extras" id="extras"></div>
<div class="go">
  <button type="button" id="scaf">Seed scaffold</button>
  <button type="button" id="draft">Draft with xlii</button>
</div>
</form>
<script>
${_quoteJs()}
const SHAPES = ${JSON.stringify(TASK_SHAPES)};
const PARAMS = ${JSON.stringify(TASK_PARAMS)};
const BRANCHES = ${JSON.stringify(TASK_BRANCHES)};
const ARMS = ${JSON.stringify(TASK_ARMS)};
const POLICY = ${JSON.stringify(TASK_POLICY)};
const f = document.getElementById("f");
const extras = document.getElementById("extras");
function seed(text){ parent.postMessage({type:"xlii-prefill", text:text}, "*"); }
function cmd(kind){
  const fd = new FormData(f);
  const name = (fd.get("name")||"").trim() || "linear";
  const clone = (fd.get("clone")||"").trim();
  if (clone) return "/tasks new "+name+" --clone "+clone;
  const shape = fd.get("shape") || "linear";
  let extra = "";
  if (shape === "params") extra = " --param "+(fd.get("param")||"base");
  else if (shape === "verdict") extra = " --branches "+(fd.get("branches")||"yes,no");
  else if (shape === "split") extra = " --arms "+(fd.get("arms")||"a,b")+" --policy "+(fd.get("policy")||"all");
  if (kind === "draft") {
    const intent = {
      params: "a pipeline that takes a "+(fd.get("param")||"base")+" parameter and uses it",
      verdict: "classify the situation as "+String(fd.get("branches")||"yes,no").replace(/,/g," / ")+" and branch on that verdict",
      rc: "run a check; on failure triage, otherwise note success",
      split: "run "+String(fd.get("arms")||"a,b").replace(/,/g," and ")+" in parallel ("+(fd.get("policy")||"all")+"), then summarize",
    }[shape] || "a short linear pipe: gather something, then ask the agent to summarize";
    return "/tasks new "+name+" --from "+q(intent);
  }
  return "/tasks new "+name+" --shape "+shape+extra;
}
function sel(name, opts, cur){
  return "<label>"+name+"<select name='"+name+"'>"+opts.map(o=>"<option"+(o===cur?" selected":"")+">"+o+"</option>").join("")+"</select></label>";
}
function sync(){
  const clone = (f.clone.value||"").trim();
  f.shape.disabled = !!clone;
  extras.innerHTML = "";
  if (clone) return;
  const s = f.shape.value;
  if (s === "params") extras.innerHTML = sel("param", PARAMS, "base");
  else if (s === "verdict") extras.innerHTML = sel("branches", BRANCHES, "yes,no");
  else if (s === "split") extras.innerHTML = sel("arms", ARMS, "a,b")+sel("policy", POLICY, "all");
}
f.shape.addEventListener("change", sync);
f.clone.addEventListener("input", sync);
document.getElementById("scaf").onclick = () => seed(cmd("scaffold"));
document.getElementById("draft").onclick = () => seed(cmd("draft"));
f.addEventListener("submit", (e) => { e.preventDefault(); seed(cmd("scaffold")); });
sync();
</script>
</body></html>`;
}

function _pluginSrc() {
  return `<!doctype html><html><head><meta charset="utf-8"><style>${_CSS}</style></head><body>
<h1>Plugin maker</h1>
<p class="lead">Id + badges. Seed reviews /plugin new — send writes the stub.</p>
<form id="f">
${_field("id", `<input name="id" value="my-api" placeholder="plugin id" autocomplete="off" spellcheck="false">`)}
${_field("effect", `<select name="effect">${_opts(PLUGIN_EFFECT, "read-only")}</select>`)}
${_field("trust", `<select name="trust">${_opts(PLUGIN_TRUST, "subscription")}</select>`)}
${_field("auth", `<select name="auth">${_opts(PLUGIN_AUTH, "none")}</select>`)}
${_field("output", `<select name="output">${_opts(PLUGIN_OUTPUT, "interpret")}</select>`)}
<label class="check"><input type="checkbox" name="subscribe" checked> subscribe here</label>
<div class="go"><button type="button" id="go">Seed /plugin new</button></div>
</form>
<script>
function seed(text){ parent.postMessage({type:"xlii-prefill", text:text}, "*"); }
function cmd(){
  const fd = new FormData(document.getElementById("f"));
  const id = (fd.get("id")||"").trim() || "my-api";
  let c = "/plugin new "+id
    +" --effect "+(fd.get("effect")||"read-only")
    +" --trust "+(fd.get("trust")||"subscription")
    +" --auth "+(fd.get("auth")||"none")
    +" --output "+(fd.get("output")||"interpret");
  if (fd.get("subscribe")) c += " --subscribe";
  return c;
}
document.getElementById("go").onclick = () => seed(cmd());
document.getElementById("f").addEventListener("submit", (e) => { e.preventDefault(); seed(cmd()); });
</script>
</body></html>`;
}

export function isMakerPane(id) {
  return id === "taskmake" || id === "pluginmake";
}

export function isHtmlSlotPane(id) {
  return id === "taskmake" || id === "pluginmake" || id === "pluginform"
    || id === "bindmake" || id === "gigmake" || id === "seatmake"
    || id === "remotemake" || id === "jidmake" || id === "install"
    || id === "daemonsetup" || id === "evalgrid" || id === "keyform"
    || id === "lint";
}

const _formDrafts = new Map();

function _formKey(plugin, action, name) {
  const extra = name ? `/${name}` : "";
  return `${plugin || ""}/${action || ""}${extra}`;
}

/** True only when `source` is one of this page's own sandboxed form frames.
 * e.origin is useless here — sandboxed srcdoc frames are "null", and so is
 * any attacker's sandboxed frame. e.source cannot be forged cross-origin,
 * so a page holding Face as window.opener cannot impersonate a form frame. */
function _isOwnSlotFrame(source) {
  if (!source) return false;
  const frames = document.querySelectorAll("iframe.slot-html-frame");
  for (const frame of frames) {
    if (frame.contentWindow === source) return true;
  }
  return false;
}

/** The deck slot a form frame was painted for (``paintPluginForm``'s paneId). */
function _slotOfFrame(source) {
  for (const frame of document.querySelectorAll("iframe.slot-html-frame")) {
    if (frame.contentWindow === source) return frame.dataset.slot || "";
  }
  return "";
}

const _PLUGIN_ID = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
const _CATALOG_VERB = /^[a-z][a-z0-9_-]{0,31}$/;
const _CATALOG_ADDR = /^[a-z][a-z0-9+.-]{0,20}:\/\/[^\s]{0,400}$/;
// The Plugins form's row verbs → the pane's own actions (xlii/panes/plugins.py).
const _PLUGIN_VERBS = { open: "open", edit: "edit", view: "view", new: "new" };
const _PLUGINS_KEY = "plugins/subscribe";

/** plugin_subscribe_applied: the server's one line after Apply. The open
 * form shows it now; a form repainted with the new state shows it on load. */
export function onPluginsApplied(ev) {
  const text = String((ev && ev.text) || "");
  const draft = { ...(_formDrafts.get(_PLUGINS_KEY) || {}), note: text };
  _formDrafts.set(_PLUGINS_KEY, draft);
  setTimeout(() => {
    const cur = _formDrafts.get(_PLUGINS_KEY);
    if (cur && cur.note === text) delete cur.note;
  }, 5000);
  const frame = document.querySelector("iframe.slot-html-frame[data-pane=plugins]");
  if (!frame || !frame.contentWindow) return;
  frame.contentWindow.postMessage({ type: "xlii-plugins-applied", text }, "*");
}

function _listenPluginCall() {
  if (window.__xliiPluginCallMsg) return;
  window.__xliiPluginCallMsg = true;
  window.addEventListener("message", (e) => {
    if (!_isOwnSlotFrame(e.source)) return;
    const d = e.data;
    if (!d) return;
    if (d.type === "xlii-plugin-draft" && d.plugin && d.action) {
      _formDrafts.set(_formKey(d.plugin, d.action), d.params && typeof d.params === "object" ? d.params : {});
      return;
    }
    if (d.type !== "xlii-plugin-call") return;
    if (typeof d.plugin !== "string" || typeof d.action !== "string") return;
    const w = window.__xliiWire;
    if (w && typeof w.send === "function") {
      w.send({
        type: "plugin_call",
        plugin: d.plugin,
        action: d.action,
        params: d.params && typeof d.params === "object" ? d.params : {},
      });
    }
  });
}

function _restoreDraft(frame, key) {
  const draft = _formDrafts.get(key);
  if (!draft || !frame || !frame.contentWindow) return;
  const send = () => {
    try {
      frame.contentWindow.postMessage({ type: "xlii-plugin-draft-restore", params: draft }, "*");
    } catch {
      /* sandboxed frame not ready */
    }
  };
  if (frame.contentDocument && frame.contentDocument.readyState === "complete") send();
  else frame.addEventListener("load", send, { once: true });
}

/** Forward a wire result into the open plugin form iframe. Success closes. */
export function applyPluginFormStatus(ev) {
  if (!ev) return;
  if (ev.ok) {
    _formDrafts.delete(_formKey(ev.plugin, ev.action));
  }
  if (ev.close && ev.ok) {
    return;
  }
  const frame = document.querySelector("iframe.slot-html-frame[data-pane=pluginform]");
  if (!frame || !frame.contentWindow) return;
  frame.contentWindow.postMessage({
    type: "xlii-plugin-result",
    ok: !!ev.ok,
    text: ev.text || "",
  }, "*");
}

/** Paint a plugin action form (server-generated srcdoc) into the slot.
 * ``paneId`` is the deck slot it sits in (the Plugins form's row verbs go
 * back to that slot as pane actions). */
export function paintPluginForm(rowsEl, form, paneId) {
  if (!rowsEl || !form) return false;
  _listenPrefill();
  _listenPluginCall();
  const key = _formKey(form.plugin, form.action, form.id || form.name);
  const rev = String(form.rev || (form.html && form.html.length) || "");
  const existing = rowsEl.querySelector("iframe.slot-html-frame");
  // Same form key = the live editor. Do not remount on a chrome/snapshot
  // tick (new rev after save, or hash jitter) — that is the blink.
  if (existing && existing.dataset.form === key) {
    if (rev && existing.dataset.rev !== rev) {
      existing.remove();
    } else {
      if (rev) existing.dataset.rev = rev;
      _restoreDraft(existing, key);
      // a card's moving words (the radio's track) ride outside its rev: the
      // frame stays — a playing player keeps playing — and repaints them
      if (form.live && existing.contentWindow) {
        try {
          existing.contentWindow.postMessage({ type: "xlii-form-live", live: form.live }, "*");
        } catch {
          /* sandboxed frame not ready */
        }
      }
      return true;
    }
  }
  if (!form.html) return false;
  rowsEl.textContent = "";
  rowsEl.classList.add("slot-html");
  const frame = document.createElement("iframe");
  frame.className = "slot-html-frame";
  frame.dataset.pane = form.plugin === "bind" ? "bindmake"
    : form.plugin === "task" ? "taskmake"
    : form.plugin === "pluginmake" ? "pluginmake"
    : form.plugin === "gig" ? "gigmake"
    : form.plugin === "seat" ? "seatmake"
    : form.plugin === "grid" ? "evalgrid"
    : form.plugin === "lint" ? "lint"
    : form.plugin === "key" ? "keyform"
    : form.plugin === "remote" ? "remotemake"
    : form.plugin === "jidmake" ? "jidmake"
    : form.plugin === "install" ? "install"
    : form.plugin === "daemonsetup" ? "daemonsetup"
    : form.plugin === "plugins" ? "plugins"
    : form.plugin === "catalog" ? String(form.pane || "catalog")
    : "pluginform";
  frame.dataset.slot = paneId ? String(paneId) : "";
  frame.dataset.form = key;
  frame.dataset.rev = rev;
  frame.setAttribute("sandbox", "allow-forms allow-scripts");
  frame.setAttribute("title", form.title || "plugin form");
  frame.srcdoc = themedSrcdoc(form.html);
  frame.addEventListener("load", () => _restoreDraft(frame, key), { once: true });
  rowsEl.appendChild(frame);
  return true;
}

/** Stamp the live Face skin into a closed srcdoc (iframes do not inherit). */
export function themedSrcdoc(html) {
  const pack = embedCssForSkin();
  const snippet = `<style id="xlii-skin">${pack.css}</style>
<style id="xlii-one-hat">h1{display:none!important}</style>
<meta name="color-scheme" content="${pack.scheme}">
<script>
(function(){
  document.documentElement.setAttribute("data-skin", ${JSON.stringify(pack.skin)});
  window.addEventListener("message", function(e){
    if (e.source !== window.parent) return;
    var d = e.data;
    if (!d || d.type !== "xlii-skin" || typeof d.css !== "string") return;
    var el = document.getElementById("xlii-skin");
    if (el) el.textContent = d.css;
    if (d.skin) document.documentElement.setAttribute("data-skin", d.skin);
  });
})();
</script>`;
  const raw = String(html || "");
  if (/<\/head>/i.test(raw)) return raw.replace(/<\/head>/i, `${snippet}</head>`);
  return `<!doctype html><html><head>${snippet}</head><body>${raw}</body></html>`;
}

export function makerSrcdoc(paneId) {
  if (paneId === "taskmake") return _taskSrc();
  if (paneId === "pluginmake") return _pluginSrc();
  return "";
}

function _listenPrefill() {
  if (window.__xliiMakerMsg) return;
  window.__xliiMakerMsg = true;
  window.addEventListener("message", (e) => {
    if (!_isOwnSlotFrame(e.source)) return;
    const d = e.data;
    if (!d) return;
    if (d.type === "xlii-task-write" && d.spec && typeof d.spec === "object") {
      const w = window.__xliiWire;
      if (w && typeof w.send === "function") {
        w.send({ type: "task_write", spec: d.spec, run: !!d.run });
      }
      return;
    }
    if (d.type === "xlii-plugin-write" && d.spec && typeof d.spec === "object") {
      const w = window.__xliiWire;
      if (w && typeof w.send === "function") {
        w.send({ type: "plugin_write", spec: d.spec });
      }
      return;
    }
    if (d.type === "xlii-daemon-action" && typeof d.verb === "string") {
      const w = window.__xliiWire;
      if (w && typeof w.send === "function") {
        w.send({
          type: "daemon_action",
          verb: d.verb,
          extra: d.extra && typeof d.extra === "object" ? d.extra : {},
        });
      }
      return;
    }
    if (d.type === "xlii-grid-copy" && typeof d.text === "string") {
      // Clipboard lives with the parent — sandboxed frames may not write it.
      try { navigator.clipboard.writeText(d.text); } catch { /* no clipboard */ }
      return;
    }
    if (d.type === "xlii-grid-save") {
      const w = window.__xliiWire;
      if (w && typeof w.send === "function") {
        w.send({
          type: "grid_save",
          columns: Array.isArray(d.columns) ? d.columns : [],
          rows: Array.isArray(d.rows) ? d.rows : [],
          note: typeof d.note === "string" ? d.note : "",
          inputs: d.inputs && typeof d.inputs === "object" ? d.inputs : {},
        });
      }
      return;
    }
    if (d.type === "xlii-key-store" && typeof d.env === "string") {
      const w = window.__xliiWire;
      if (w && typeof w.send === "function") {
        w.send({ type: "key_store", ns: d.ns || "", env: d.env,
                 value: typeof d.value === "string" ? d.value : "" });
      }
      return;
    }
    if (d.type === "xlii-stock-seat" && typeof d.name === "string") {
      const w = window.__xliiWire;
      if (w && typeof w.send === "function") {
        w.send({ type: "stock_seat", name: d.name });
      }
      return;
    }
    if (d.type === "xlii-lint-run") {
      const w = window.__xliiWire;
      if (w && typeof w.send === "function") {
        w.send({ type: "lint_run",
                 path: typeof d.path === "string" ? d.path : "",
                 comparison: typeof d.comparison === "string" ? d.comparison : "" });
      }
      return;
    }
    if (d.type === "xlii-grid-run") {
      // Evaluate grid: the frame's Run → one server-side evaluator call per
      // axis. Desk-only (grid_run is off the glass allowlists).
      const w = window.__xliiWire;
      if (w && typeof w.send === "function") {
        w.send({
          type: "grid_run",
          items: Array.isArray(d.items) ? d.items : [],
          axes: Array.isArray(d.axes) ? d.axes : [],
          levels: typeof d.levels === "string" ? d.levels : "",
        });
      }
      return;
    }
    if (d.type === "xlii-plugin-subscriptions") {
      // The Plugins form's Apply: every changed box in ONE message
      // (owner 2026-10-18) — the server answers plugin_subscribe_applied.
      const ids = (v) => (Array.isArray(v) ? v : []).filter((x) => typeof x === "string" && _PLUGIN_ID.test(x));
      const w = window.__xliiWire;
      if (w && typeof w.send === "function") {
        w.send({ type: "plugin_subscribe_apply",
                 subscribe: ids(d.subscribe), unsubscribe: ids(d.unsubscribe) });
      }
      return;
    }
    if (d.type === "xlii-catalog-verb" && typeof d.verb === "string") {
      // The shared catalog (2026-10-25): a row's link runs the pane's OWN
      // action on that row — select it, then the action; a bar button runs
      // the pane-level action with no select.
      const w = window.__xliiWire;
      const addr = typeof d.address === "string" ? d.address : "";
      if (!_CATALOG_VERB.test(d.verb) || (addr && !_CATALOG_ADDR.test(addr))) return;
      if (!w || typeof w.send !== "function") return;
      const pane = _slotOfFrame(e.source) || String(d.pane || "");
      if (!pane) return;
      if (addr) w.send({ type: "pane_action", pane, op: "select", address: addr });
      w.send({ type: "pane_action", pane, op: "action", name: d.verb });
      return;
    }
    if (d.type === "xlii-catalog-set" && typeof d.address === "string" && typeof d.value === "string") {
      // A pane's own setting (the coding router's pane, coding-router R3):
      // the control's address and value go to the pane's apply_value through
      // the deck's set op; the pane writes, the deck repaints.
      const w = window.__xliiWire;
      if (!_CATALOG_ADDR.test(d.address) || d.value.length > 400) return;
      if (!w || typeof w.send !== "function") return;
      const pane = _slotOfFrame(e.source) || String(d.pane || "");
      if (!pane) return;
      w.send({ type: "pane_action", pane, op: "set", address: d.address, value: d.value });
      return;
    }
    if (d.type === "xlii-tape-jump" && typeof d.text === "string") {
      // history's "jump to" (2026-10-25): the owner's own line on the tape —
      // the newest match, scrolled to and flashed; nothing when it is not here
      const want = d.text.trim();
      if (!want) return;
      const rows = Array.from(document.querySelectorAll("#transcript .turn-user"));
      const hit = rows.reverse().find((el) => (el.textContent || "").trim() === want);
      if (!hit) return;   // an older line, not on this tape
      hit.scrollIntoView({ block: "center", behavior: "smooth" });
      hit.classList.add("jump-flash");
      setTimeout(() => hit.classList.remove("jump-flash"), 1600);
      return;
    }
    if (d.type === "xlii-catalog-apply") {
      // the catalog's Apply: each changed box runs the pane's tick / clear action
      const w = window.__xliiWire;
      const pane = _slotOfFrame(e.source) || String(d.pane || "");
      if (!w || typeof w.send !== "function" || !pane) return;
      const addrs = (v) => (Array.isArray(v) ? v : []).filter((x) => typeof x === "string" && _CATALOG_ADDR.test(x));
      const verb = (v) => (typeof v === "string" && _CATALOG_VERB.test(v) ? v : "");
      w.send({ type: "catalog_apply", pane, on: addrs(d.on), off: addrs(d.off),
               on_verb: verb(d.on_verb), off_verb: verb(d.off_verb) });
      return;
    }
    if (d.type === "xlii-plugin-open" && typeof d.verb === "string") {
      // A row's Actions… / Edit in maker / View source, or New plugin…: the
      // pane's own action on that card — select it, then run the action.
      const name = _PLUGIN_VERBS[d.verb];
      const pid = typeof d.plugin === "string" ? d.plugin : "";
      const w = window.__xliiWire;
      if (!name || (pid && !_PLUGIN_ID.test(pid)) || (!pid && name !== "new")) return;
      if (!w || typeof w.send !== "function") return;
      const pane = _slotOfFrame(e.source) || "plugins";
      if (pid) w.send({ type: "pane_action", pane, op: "select", address: `plugins://${pid}` });
      w.send({ type: "pane_action", pane, op: "action", name });
      return;
    }
    if (d.type === "xlii-open-pane" && typeof d.pane === "string") {
      const w = window.__xliiWire;
      if (w && typeof w.send === "function") {
        w.send({ type: "open_pane", pane: d.pane });
      }
      return;
    }
    if (typeof d.text !== "string") return;
    const bar = window.__xliiBar;
    if (!bar || typeof bar.seed !== "function") return;
    if (d.type === "xlii-prefill") {
      bar.seed(d.text);
      return;
    }
    // xlii-submit: a maker form fires its composed slash through the normal
    // input pipeline — same single mutation path and transcript visibility as
    // a typed command, without the manual Enter. Additive verbs only (hire);
    // destructive verbs stay prefill (review-before-run holds for rm).
    if (d.type === "xlii-submit" && typeof bar.submit === "function") {
      bar.seed(d.text);
      bar.submit();
    }
  });
}

/** Forward a key_stored wire event into the keyform frame. */
export function onKeyStored(ev) {
  const frame = document.querySelector("iframe.slot-html-frame[data-pane=keyform]");
  if (!frame || !frame.contentWindow) return;
  frame.contentWindow.postMessage({
    type: "xlii-key-stored", error: ev.error || "",
  }, "*");
}

/** Forward a grid_saved wire event into the evalgrid frame. */
export function onGridSaved(ev) {
  const frame = document.querySelector("iframe.slot-html-frame[data-pane=evalgrid]");
  if (!frame || !frame.contentWindow) return;
  frame.contentWindow.postMessage({
    type: "xlii-grid-saved",
    error: ev.error || "",
    address: ev.address || "",
  }, "*");
}

/** Forward a lint_result wire event into the lint frame. */
export function onLintResult(ev) {
  const frame = document.querySelector("iframe.slot-html-frame[data-pane=lint]");
  if (!frame || !frame.contentWindow) return;
  frame.contentWindow.postMessage({
    type: "xlii-lint-result",
    error: ev.error || "",
    path: ev.path || "",
    comparison: ev.comparison || "",
    count: typeof ev.count === "number" ? ev.count : 0,
    findings: ev.findings || [],
  }, "*");
}

/** Forward a grid_result wire event into the evalgrid frame. */
export function onGridResult(ev) {
  const frame = document.querySelector("iframe.slot-html-frame[data-pane=evalgrid]");
  if (!frame || !frame.contentWindow) return;
  frame.contentWindow.postMessage({
    type: "xlii-grid-result",
    error: ev.error || "",
    note: ev.note || "",
    columns: ev.columns || [],
    rows: ev.rows || [],
  }, "*");
}

/** Paint a closed HTML document into the slot host (iframe srcdoc). */
export function paintMakerForm(rowsEl, paneId) {
  if (!rowsEl || !isMakerPane(paneId)) return false;
  _listenPrefill();
  const existing = rowsEl.querySelector("iframe.slot-html-frame");
  if (existing && existing.dataset.pane === paneId) return true;
  rowsEl.textContent = "";
  rowsEl.classList.add("slot-html");
  const frame = document.createElement("iframe");
  frame.className = "slot-html-frame";
  frame.dataset.pane = paneId;
  frame.setAttribute("sandbox", "allow-forms allow-scripts");
  frame.setAttribute("title", paneId === "taskmake" ? "task maker" : "plugin maker");
  frame.srcdoc = themedSrcdoc(makerSrcdoc(paneId));
  rowsEl.appendChild(frame);
  return true;
}

export const _test = { _taskCmd: null, _pluginCmd: null, TASK_SHAPES, PLUGIN_EFFECT, makerSrcdoc };
