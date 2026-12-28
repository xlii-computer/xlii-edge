"""House-team P3 — Dark vs Stop chrome, house[LIVE]/seat badges, doctor."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.test_seat_run import _roster
from xlii.power import house_meter, set_meter
from xlii.serve_face.glass import GLASS_FULL_VERBS, GLASS_PREVIEW_VERBS, glass_verb_allowed
from xlii.serve_face.input_mixin import FaceInputMixin
from xlii.status import house_meter_segment, profile_bar_segments, seat_badge_segments


@pytest.fixture
def chrome_env(tmp_path, monkeypatch):
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XLII_HOUSE_METER", raising=False)
    return cfg_dir


def test_no_roster_live_omits_house_live(chrome_env):
    """source: spec proposals/house-team.md P3 (Dark versus Stop chrome, the badges)"""
    _roster({})
    assert house_meter_segment() == ""
    assert house_meter() == "live"


def test_roster_live_shows_house_live(chrome_env):
    """source: spec proposals/house-team.md P3 (Dark versus Stop chrome, the badges)"""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    assert house_meter_segment() == "house[LIVE]"


def test_house_dark_always_when_dark(chrome_env):
    """source: invariant house dark always when dark"""
    _roster({})
    set_meter("dark", actor="test")
    assert house_meter_segment() == "house[DARK]"
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    assert house_meter_segment() == "house[DARK]"


def test_seat_badges_idle_and_running(chrome_env):
    """source: shape"""
    _roster({
        "writer": {"cap": "worker", "hire": "read", "brain": "pool"},
        "reviewer": {"cap": "worker", "hire": "read", "brain": "pool"},
    })
    assert seat_badge_segments(None) == ["seat/reviewer idle", "seat/writer idle"]
    job = SimpleNamespace(kind="house", name="writer", detail="job_7b1c", job_id="h1")
    st = SimpleNamespace(job_registry=SimpleNamespace(jobs=lambda **kw: [job]))
    badges = seat_badge_segments(st)
    assert "seat/writer ⠹ job_7b1c" in badges
    assert "seat/reviewer idle" in badges


def test_profile_bar_includes_house_and_badges(chrome_env):
    """source: shape"""
    _roster({"writer": {"cap": "worker", "hire": "read", "brain": "pool"}})
    st = SimpleNamespace()
    texts = [s["text"] for s in profile_bar_segments(st)]
    assert "house[LIVE]" in texts
    assert "seat/writer idle" in texts
    set_meter("dark", actor="test")
    texts = [s["text"] for s in profile_bar_segments(st)]
    assert "house[DARK]" in texts


def test_face_live_writes_power_idle(chrome_env):
    """source: shape"""
    sent = []

    class Stub(FaceInputMixin):
        def send(self, msg):
            sent.append(msg)

        def chrome_state(self):
            return {"type": "chrome_state", "house_meter": "live"}

    Stub().live()
    assert house_meter() == "live"
    assert (chrome_env / "power").read_text(encoding="utf-8") == "live\n"
    assert any("house live" in str(m) for m in sent)


def test_face_dark_writes_power_idle(chrome_env):
    """source: invariant face dark writes power idle"""
    sent = []

    class Stub(FaceInputMixin):
        def send(self, msg):
            sent.append(msg)

    Stub().dark()
    assert house_meter() == "dark"
    assert (chrome_env / "power").read_text(encoding="utf-8") == "dark\n"
    assert any("house dark" in str(m) for m in sent)


def test_face_cancel_does_not_write_power(chrome_env):
    """source: invariant face cancel does not write power"""
    from threading import Event

    class Stub(FaceInputMixin):
        def __init__(self):
            self._turn_cancelled = Event()
            self._talk_in_flight = None
            self._pending_door_land = None
            self.confirm = SimpleNamespace(deny_all=lambda: None)
            self.prompt = SimpleNamespace(cancel_all=lambda: None)
            self.state = SimpleNamespace(agent=SimpleNamespace(
                request_cancel=lambda: None,
            ))
            self._oneshot_agent = None
            self.sent = []

        def send(self, msg):
            self.sent.append(msg)

    stub = Stub()
    stub.cancel()
    assert not (chrome_env / "power").exists()
    assert house_meter() == "live"


def test_glass_refuses_dark_verb():
    """source: shape"""
    assert "dark" not in GLASS_FULL_VERBS
    assert "dark" not in GLASS_PREVIEW_VERBS
    ok, reason = glass_verb_allowed("dark")
    assert ok is False
    assert "dark" in reason
    preview_ok, _ = glass_verb_allowed("dark", mode="preview")
    assert preview_ok is False


def test_doctor_dark_is_ok_not_a_problem(chrome_env, tmp_path, monkeypatch):
    """source: invariant doctor dark is ok not a problem"""
    from xlii.doctor import collect_doctor_findings

    set_meter("dark", actor="test")
    monkeypatch.setattr(
        "xlii.doctor.ProjectConfig",
        type("P", (), {"load": staticmethod(lambda root: None)}),
    )
    monkeypatch.setattr("xlii.vault._resolve_key", lambda: (None, None))
    report = collect_doctor_findings(tmp_path, config_file=tmp_path / "nope.json")
    darks = [f for f in report.findings if f.message == "house is DARK"]
    assert darks
    assert all(f.severity == "ok" for f in darks)


def test_new_chrome_has_no_halt_label():
    """source: shape"""
    root = Path(__file__).resolve().parents[1]
    files = [
        root / "xlii/face_assets/index.html",
        root / "xlii/face_assets/js/input.js",
        root / "xlii/face_assets/js/app.js",
        root / "xlii/face_assets/css/face.css",
        root / "xlii/tui/app_css.py",
        root / "xlii/tui/app.py",
        root / "xlii/tui/app_turn_mixin.py",
    ]
    for path in files:
        text = path.read_text(encoding="utf-8")
        if path.name == "app_turn_mixin.py":
            dark_fn = text.split("def action_house_dark", 1)[-1].split("def ", 1)[0]
            assert "Halt" not in dark_fn
            continue
        assert "Halt" not in text, path
    html = (root / "xlii/face_assets/index.html").read_text(encoding="utf-8")
    assert 'id="dark"' not in html
    menubar = (root / "xlii/face_assets/js/menubar.js").read_text(encoding="utf-8")
    assert "house-switch" in menubar
    assert "wire.send({ type: want" in menubar
    css = (root / "xlii/face_assets/css/face.css").read_text(encoding="utf-8")
    assert ".house-switch" in css
    assert 'html[data-view="phone"] .house-meter' in css or 'html[data-view="phone"] .house-switch' in css


def test_tui_dark_idle_writes_power(chrome_env, tmp_path):
    """source: shape"""
    pytest.importorskip("textual")
    from tests.test_tui_textual import _run, _state
    from xlii.tui_textual import XliiApp

    async def body():
        st = _state(tmp_path)
        called = {"n": 0}
        st.agent.request_cancel = lambda: called.__setitem__("n", called["n"] + 1)
        app = XliiApp(
            project_name="proj",
            agent=st.agent,
            run_turn=lambda q: ("", set(), None),
            state=st,
        )
        async with app.run_test(size=(100, 30)) as pilot:
            await pilot.pause()
            btn = app.query_one("#input-dark")
            assert "dark" in str(btn.label).lower()
            assert "halt" not in str(btn.label).lower()
            ev = SimpleNamespace(button=SimpleNamespace(id="input-dark"), stop=lambda: None)
            app.on_button_pressed(ev)
            await pilot.pause()
        assert called["n"] == 0
        assert (chrome_env / "power").read_text(encoding="utf-8") == "dark\n"

    _run(body)


def test_tui_stop_does_not_write_power(chrome_env, tmp_path):
    """source: invariant tui stop does not write power"""
    pytest.importorskip("textual")
    from tests.test_tui_textual import _press_action_button, _run, _state
    from xlii.tui_textual import XliiApp

    async def body():
        st = _state(tmp_path)
        called = {"n": 0}
        st.agent.request_cancel = lambda: called.__setitem__("n", called["n"] + 1)
        app = XliiApp(
            project_name="proj",
            agent=st.agent,
            run_turn=lambda q: ("", set(), None),
            state=st,
        )
        async with app.run_test() as pilot:
            await pilot.pause()
            app._busy = True
            _press_action_button(app)
            await pilot.pause()
            assert called["n"] == 1
        assert not (chrome_env / "power").exists()

    _run(body)
