"""The Plugins pane as a checkbox form on the face (owner, 2026-10-18).

"why cant we just use old fashioned html type checkboxes.. like on a form.
instead of this weird select. the pane refreshes everytime you select
something … itd possibly allow us to subscibe to multiple plugins at once
then. and similary unsubscibe the same way if the user chose so."

The ``plugins://`` root carries a closed HTML form (``Rendered.form``): one
checkbox per card, a filter, Apply. Apply sends ONE ``plugin_subscribe_apply``
and the server runs it through ``plugin.apply_subscriptions`` — the toggle's
own gates per id — and answers with one line."""

from __future__ import annotations

import json
import shutil
import subprocess
from html.parser import HTMLParser
from types import SimpleNamespace

import pytest

from tests.test_face_assets import ASSETS

_CARD = """---
id: {pid}
name: {pid}
description: {desc}
effect: {effect}
trust: {trust}
actions:
  - {{id: get, description: fetch, method: GET, url: https://example.com/x}}
---
"""


@pytest.fixture
def cards(tmp_path, monkeypatch):
    """Cards in an isolated PLUGINS_DIR; returns a writer."""
    import xlii.plugin as plugin_mod

    d = tmp_path / "plugins"
    d.mkdir()
    monkeypatch.setattr(plugin_mod, "PLUGINS_DIR", d)

    def _write(pid: str, *, effect: str = "read-only", trust: str = "subscription",
               desc: str = "a card") -> None:
        (d / f"{pid}.md").write_text(_CARD.format(pid=pid, effect=effect, trust=trust, desc=desc))

    return _write


@pytest.fixture
def desk(tmp_path):
    xli = tmp_path / "desk" / ".xlii"
    xli.mkdir(parents=True)
    return SimpleNamespace(xli_dir=xli, project_root=xli.parent, name="desk")


# --------------------------------------------------------------- the kernel batch

def test_apply_subscribes_and_unsubscribes_several_cards_in_one_call(cards, desk):
    """source: owner 2026-10-18 "itd possibly allow us to subscibe to multiple plugins at once then. and similary unsubscibe the same way if the user chose so." """
    from xlii.plugin import add_subscription, apply_subscriptions, load_subscriptions

    for pid in ("alpha", "beta", "gamma", "delta"):
        cards(pid)
    add_subscription(desk.xli_dir, "delta")
    state = SimpleNamespace(project=desk, elevated=False)
    batch = apply_subscriptions(state, ["alpha", "beta", "gamma"], ["delta"])
    assert batch.subscribed == ["alpha", "beta", "gamma"]
    assert batch.unsubscribed == ["delta"]
    assert batch.held == [] and batch.missing == []
    assert load_subscriptions(desk.xli_dir) == ["alpha", "beta", "gamma"]


def test_a_high_risk_card_is_held_and_named_never_subscribed(cards, desk):
    """source: invariant the batch apply passes every id through can_subscribe: a high-risk card without /admin unlock is named as held and stays unsubscribed"""
    from xlii.plugin import apply_subscriptions, load_subscriptions, subscription_batch_line

    cards("alpha")
    cards("danger", effect="destructive", trust="always-confirm")
    batch = apply_subscriptions(SimpleNamespace(project=desk, elevated=False), ["alpha", "danger"], [])
    assert batch.subscribed == ["alpha"]
    assert batch.held == [("danger", "high-risk")]
    assert "danger" not in load_subscriptions(desk.xli_dir)
    assert subscription_batch_line(batch) == (
        "subscribed 1: alpha · held 1 (high-risk — /admin unlock): danger")
    # /admin unlock: the same Apply subscribes it
    batch = apply_subscriptions(SimpleNamespace(project=desk, elevated=True), ["danger"], [])
    assert batch.subscribed == ["danger"] and batch.held == []


def test_unsubscribing_a_high_risk_card_is_never_held(cards, desk):
    """source: invariant removing access needs no privilege, in a batch as in the one-card toggle"""
    from xlii.plugin import add_subscription, apply_subscriptions, load_subscriptions

    cards("danger", effect="destructive", trust="always-confirm")
    add_subscription(desk.xli_dir, "danger")
    batch = apply_subscriptions(SimpleNamespace(project=desk, elevated=False), [], ["danger"])
    assert batch.unsubscribed == ["danger"] and batch.held == []
    assert load_subscriptions(desk.xli_dir) == []


def test_the_answer_line(cards, desk):
    """source: spec proposals/README.md (Now, 2026-10-18 the Plugins form) — one dry line, "subscribed 3: a, b, c · unsubscribed 1: d · held 1 (high-risk — /admin unlock): e" """
    from xlii.plugin import SubscriptionBatch, apply_subscriptions, subscription_batch_line

    line = subscription_batch_line(SubscriptionBatch(
        subscribed=["a", "b", "c"], unsubscribed=["d"], held=[("e", "high-risk")], missing=[]))
    assert line == "subscribed 3: a, b, c · unsubscribed 1: d · held 1 (high-risk — /admin unlock): e"
    state = SimpleNamespace(project=desk, elevated=False)
    cards("alpha")
    assert subscription_batch_line(apply_subscriptions(state, [], [])) == "no change"
    assert subscription_batch_line(apply_subscriptions(state, [], ["alpha"])) == "no change"
    assert subscription_batch_line(apply_subscriptions(state, ["ghost"], [])) == "not installed 1: ghost"
    # an id in both lists is left alone
    assert subscription_batch_line(apply_subscriptions(state, ["alpha"], ["alpha"])) == "no change"
    nowhere = SimpleNamespace(project=None, elevated=False)
    assert subscription_batch_line(apply_subscriptions(nowhere, ["alpha"], [])) == "no project to subscribe into"


# --------------------------------------------------------------- the face form

class _Form(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.boxes: dict[str, bool] = {}
        self.ids: set[str] = set()
        self.verbs: list[tuple[str, str]] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if a.get("id"):
            self.ids.add(a["id"])
        if tag == "input" and a.get("type") == "checkbox" and a.get("name") == "card":
            self.boxes[a["value"]] = "checked" in a
        if tag == "button" and a.get("data-verb"):
            self.verbs.append((a["data-id"], a["data-verb"]))


def _render(desk, *, elevated=False):
    from xlii import active_session
    from xlii.panes.plugins import PluginsPane

    prev = active_session.set_active_session(SimpleNamespace(project=desk, elevated=elevated))
    try:
        return PluginsPane("plugins://").render()
    finally:
        active_session.set_active_session(prev)


def test_the_face_form_has_a_checkbox_per_card_checked_for_subscribed_ones(cards, desk):
    """source: owner 2026-10-18 "why cant we just use old fashioned html type checkboxes.. like on a form. instead of this weird select." """
    from xlii.plugin import add_subscription

    for pid in ("alpha", "beta", "gamma"):
        cards(pid)
    add_subscription(desk.xli_dir, "beta")
    form = _render(desk).form
    assert form["plugin"] == "plugins" and form["action"] == "subscribe"
    parsed = _Form()
    parsed.feed(form["html"])
    assert parsed.boxes == {"alpha": False, "beta": True, "gamma": False}
    assert {"filter", "apply", "new"} <= parsed.ids
    # each row keeps the pane's verbs on its card
    for pid in ("alpha", "beta", "gamma"):
        for verb in ("open", "edit", "view"):
            assert (pid, verb) in parsed.verbs


def test_a_card_row_shows_effect_trust_and_description_and_names_the_unlock(cards, desk):
    """source: spec proposals/README.md (Now, 2026-10-18 the Plugins form) — each row shows the id and the effect · trust plus a short description"""
    cards("alpha", desc="Weather <now>")
    cards("danger", effect="destructive", trust="always-confirm")
    html = _render(desk).form["html"]
    assert "read-only · subscription" in html
    assert "Weather &lt;now&gt;" in html and "<now>" not in html
    assert "high-risk — /admin unlock" in html
    assert "high-risk — /admin unlock" not in _render(desk, elevated=True).form["html"]


def test_the_form_keeps_its_frame_until_the_desk_changes(cards, desk):
    """source: invariant the form's rev is a function of what it shows: a re-projection keeps the live frame, a subscription change repaints it"""
    from xlii.plugin import add_subscription

    cards("alpha")
    first = _render(desk).form["rev"]
    assert _render(desk).form["rev"] == first
    add_subscription(desk.xli_dir, "alpha")
    assert _render(desk).form["rev"] != first


def test_the_actions_drill_down_stays_rows(cards, desk):
    """source: spec proposals/README.md (Now, 2026-10-18 the Plugins form) — the actions drill-down stays as it is"""
    from xlii import active_session
    from xlii.panes.plugins import PluginsPane

    cards("alpha")
    prev = active_session.set_active_session(SimpleNamespace(project=desk, elevated=False))
    try:
        r = PluginsPane("plugins://alpha").render()
    finally:
        active_session.set_active_session(prev)
    assert r.form is None
    assert [row.text.split()[0] for row in r.rows] == ["get"]


# --------------------------------------------------------------- the wire

def test_one_apply_message_answers_one_line_and_repaints(cards, desk, tmp_path):
    """source: owner 2026-10-18 "the pane refreshes everytime you select something and it gets annoying" — Apply is one message, one answer"""
    from tests.test_serve_face import _fake_state
    from xlii.plugin import add_subscription, load_subscriptions
    from xlii.serve_face import FaceServer

    for pid in ("alpha", "beta"):
        cards(pid)
    cards("danger", effect="local-system", trust="always-confirm")
    state = _fake_state(tmp_path)
    state.project = desk
    add_subscription(desk.xli_dir, "beta")
    server = FaceServer(boot=SimpleNamespace(state=state))
    sent: list[dict] = []
    server.send = sent.append  # type: ignore[method-assign]
    server._dispatch_client_message(
        "plugin_subscribe_apply",
        {"type": "plugin_subscribe_apply", "subscribe": ["alpha", "danger"], "unsubscribe": ["beta"]},
        conn_glass=False, mode="full")
    line = "subscribed 1: alpha · unsubscribed 1: beta · held 1 (high-risk — /admin unlock): danger"
    applied = [e for e in sent if e.get("type") == "plugin_subscribe_applied"]
    assert len(applied) == 1 and applied[0]["text"] == line
    assert applied[0]["held"] == ["danger"]
    metas = [e for e in sent if e.get("type") == "meta_message"]
    assert [m["text"] for m in metas] == [line] and metas[0]["level"] == "warn"
    assert any(e.get("type") == "plugin_catalog" for e in sent)
    assert load_subscriptions(desk.xli_dir) == ["alpha"]
    sent.clear()
    server._dispatch_client_message(
        "plugin_subscribe_apply", {"type": "plugin_subscribe_apply", "subscribe": "alpha"},
        conn_glass=False, mode="full")
    assert sent and sent[0]["type"] == "error"


def test_the_apply_verb_stays_off_the_glass():
    """source: invariant subscription changes are a desk verb: the phone and preview grants refuse plugin_subscribe_apply"""
    from xlii.serve_face.glass import glass_verb_allowed

    assert glass_verb_allowed("plugin_subscribe_apply")[0] is False
    assert glass_verb_allowed("plugin_subscribe_apply", mode="preview")[0] is False


# --------------------------------------------------------------- the browser

_FRAME_HARNESS = r"""
const posted = [];
const listeners = {};
function el(extra) {
  return Object.assign({ _on: {}, addEventListener(t, f) { this._on[t] = f; },
                         classList: { set: new Set(), toggle(c, on) { on ? this.set.add(c) : this.set.delete(c); } } },
                       extra || {});
}
const lis = CARDS.map(([id, text, on]) => el({ id, hidden: false, getAttribute: (k) => (k === "data-text" ? text : id) }));
const boxes = CARDS.map(([id, _t, on], i) => el({ value: id, checked: on, defaultChecked: on, closest: () => lis[i] }));
const byId = {
  cards: el(), filter: el({ value: "" }), apply: el({ disabled: false, click() { this._on.click(); } }),
  status: el({ textContent: "" }), new: el(),
};
globalThis.document = {
  getElementById: (k) => byId[k],
  querySelectorAll: (q) => (q.startsWith("input") ? boxes : lis),
};
globalThis.window = { parent: { postMessage: (m) => posted.push(m) },
                      addEventListener: (t, f) => { listeners[t] = f; } };
eval(SCRIPT);
const out = {};
out.idle = byId.apply.disabled;
boxes[0].checked = true; boxes[0]._on.change();          // tick alpha
boxes[1].checked = false; boxes[1]._on.change();         // untick beta
out.whileTicking = posted.length;
byId.filter.value = "gam"; byId.filter._on.input();
out.hidden = lis.map((l) => l.hidden);
out.afterFilter = posted.filter((m) => m.type !== "xlii-plugin-draft").length;
byId.apply.click();
out.posted = posted.filter((m) => m.type !== "xlii-plugin-draft");
listeners.message({ source: window.parent, data: { type: "xlii-plugins-applied", text: "subscribed 1: alpha" } });
out.status = byId.status.textContent;
out.reset = boxes.map((b) => b.checked);
console.log(JSON.stringify(out));
"""


def test_the_frame_sends_nothing_while_ticking_and_one_message_on_apply(tmp_path):
    """source: owner 2026-10-18 "the pane refreshes everytime you select something and it gets annoying. and will get more annoying the longer the list of plugings grows." """
    from xlii.plugin_subscribe_form import _JS

    node = shutil.which("node")
    if not node:
        pytest.skip("node not available")
    cards = [["alpha", "alpha read-only", False], ["beta", "beta read-only", True],
             ["gamma", "gamma read-only", False]]
    script = tmp_path / "frame.cjs"
    script.write_text(f"const CARDS = {json.dumps(cards)};\nconst SCRIPT = {json.dumps(_JS)};\n"
                      + _FRAME_HARNESS, encoding="utf-8")
    r = subprocess.run([node, str(script)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["idle"] is True                     # nothing to apply yet
    assert out["whileTicking"] == 0                # ticking posts nothing
    assert out["hidden"] == [True, True, False]    # the filter is the frame's own
    assert out["afterFilter"] == 0
    assert out["posted"] == [{"type": "xlii-plugin-subscriptions",
                              "subscribe": ["alpha"], "unsubscribe": ["beta"]}]
    assert out["status"] == "subscribed 1: alpha"
    assert out["reset"] == [False, True, False]


def test_the_parent_forwards_apply_as_one_wire_verb():
    """source: shape"""
    makers = (ASSETS / "js/maker_forms.js").read_text()
    panes = (ASSETS / "js/panes.js").read_text()
    app = (ASSETS / "js/app.js").read_text()
    hop = makers.split('d.type === "xlii-plugin-subscriptions"', 1)[1].split("return;", 1)[0]
    assert 'type: "plugin_subscribe_apply"' in hop
    opener = makers.split('d.type === "xlii-plugin-open"', 1)[1].split("\n      return;\n", 1)[0]
    assert 'op: "select", address: `plugins://${pid}`' in opener
    assert 'op: "action", name' in opener
    assert 'form.plugin === "plugins" ? "plugins"' in makers
    assert panes.count("paintPluginForm(") == 2 and panes.count(", p.form, p.id)") == 2
    assert 'case "plugin_subscribe_applied":' in app and "onPluginsApplied(ev)" in app
    node = shutil.which("node")
    if node:
        chk = subprocess.run([node, "--input-type=module", "--check"],
                             input=makers, capture_output=True, text=True)
        assert chk.returncode == 0, chk.stderr
