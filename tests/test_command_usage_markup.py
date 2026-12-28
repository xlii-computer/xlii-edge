"""Regression tests for Rich markup in REPL command usage/help and crash-free dispatch (speak-easy #64)."""

from __future__ import annotations

import ast
import builtins
import io
import pathlib
import socket
import urllib.request

from rich.console import Console
from rich.markup import render as render_markup

from tests.helpers import make_agent
from xlii import config as C
from xlii.commands import dispatch_repl_command, escape_markup, iter_repl_commands
from xlii.repl_cmds import register_all

_XLII_ROOT = pathlib.Path(__file__).resolve().parent.parent / "xlii"


def _fstring_sample(node: ast.JoinedStr) -> str:
    """Replace interpolated expressions with a valid Rich style name ('dim') so
    dynamic tags like ``f"[{color}]…[/{color}]"`` validate cleanly while literal
    unescaped closing tags like ``[/cached]`` still fail."""
    parts: list[str] = []
    for v in node.values:
        if isinstance(v, ast.Constant) and isinstance(v.value, str):
            parts.append(v.value)
        else:
            parts.append("dim")
    return "".join(parts)


def test_all_usage_help_constants_and_repl_prints_render_valid_rich_markup():
    """source: live 2026-12-16 speak-easy #64 (every USAGE/HELP string constant in xlii/, every REPLCommand description/usage, and every inline console.print string in xlii/repl_cmds/ must parse cleanly as Rich markup)"""
    errors: list[str] = []

    for path in sorted(_XLII_ROOT.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        rel = path.relative_to(_XLII_ROOT)
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                names = [t.id for t in node.targets if isinstance(t, ast.Name)]
                if any(("USAGE" in n.upper() or "HELP" in n.upper()) for n in names):
                    if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                        try:
                            render_markup(node.value.value)
                        except Exception as e:
                            errors.append(f"{rel}:{node.lineno} ({','.join(names)}): {e}")

    for path in sorted((_XLII_ROOT / "repl_cmds").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        rel = path.relative_to(_XLII_ROOT)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                fn = node.func
                if isinstance(fn, ast.Attribute) and fn.attr == "print" and node.args:
                    arg0 = node.args[0]
                    if isinstance(arg0, ast.Constant) and isinstance(arg0.value, str):
                        try:
                            render_markup(arg0.value)
                        except Exception as e:
                            errors.append(f"{rel}:{node.lineno} (print literal): {e}")
                    elif isinstance(arg0, ast.JoinedStr):
                        try:
                            render_markup(_fstring_sample(arg0))
                        except Exception as e:
                            errors.append(f"{rel}:{node.lineno} (print f-string): {e}")

    register_all()
    for cmd in iter_repl_commands():
        for field_name in ("description", "usage"):
            val = getattr(cmd, field_name, "")
            if isinstance(val, str) and val:
                try:
                    render_markup(val)
                except Exception as e:
                    errors.append(f"REPLCommand /{cmd.name}.{field_name}: {e}")

    assert errors == [], "Rich markup errors found:\n" + "\n".join(errors)


def test_bare_gigwork_and_provider_without_task_print_usage_without_crash(tmp_path, monkeypatch):
    """source: live 2026-12-16 speak-easy #64 (bare /gigwork and /gigwork <provider> with no task print usage cleanly including literal [/cached])"""
    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("XLII_HOUSE_METER", "dark")
    monkeypatch.setattr(C, "GLOBAL_CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", cfg_dir / "config.json")
    cfg = C.GlobalConfig()
    cfg.save()
    agent = make_agent(tmp_path / "proj", cfg=cfg)
    register_all()

    for line in ("/gigwork", "/gigwork gemini"):
        con = Console(file=io.StringIO(), force_terminal=False, width=120, record=True)
        ctx = {
            "console": con,
            "agent": agent,
            "cfg": cfg,
            "project": agent.project,
            "session": agent.session,
            "pool": agent.pool,
            "clients": agent.clients,
            "command_scope": "code",
        }
        assert dispatch_repl_command(line, ctx) is True
        out = con.export_text()
        assert "crashed:" not in out, f"{line!r} crashed:\n{out}"
        assert "usage: /gigwork" in out
        assert "input/output[/cached]" in out


def test_every_repl_command_survives_no_args_and_bad_arg_without_crash(tmp_path, monkeypatch):
    """source: live 2026-12-16 speak-easy #64 (dispatch 01:50 CST: drive every registered slash command with no arguments and with one wrong argument through dispatch_repl_command on a scratch config and fail on any 'crashed:')"""
    import os

    from xlii import registry as _reg
    from xlii import xlii_debug

    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime_dir))
    monkeypatch.delenv("XLII_OCCUPANCY_PATH", raising=False)
    monkeypatch.setenv("XLII_HOUSE_METER", "dark")
    monkeypatch.setattr(C, "GLOBAL_CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", cfg_dir / "config.json")
    monkeypatch.setattr(_reg, "REGISTRY_FILE", cfg_dir / "projects.json")
    monkeypatch.setattr(
        socket,
        "create_connection",
        lambda *_a, **_k: (_ for _ in ()).throw(OSError("network blocked in test")),
    )
    monkeypatch.setattr(
        urllib.request,
        "urlopen",
        lambda *_a, **_k: (_ for _ in ()).throw(OSError("network blocked in test")),
    )
    monkeypatch.setattr(builtins, "input", lambda *_a, **_k: (_ for _ in ()).throw(EOFError))

    cfg = C.GlobalConfig()
    cfg.save()
    proj_dir = tmp_path / "proj"
    proj_dir.mkdir(exist_ok=True)
    monkeypatch.chdir(proj_dir)
    agent = make_agent(proj_dir, cfg=cfg)
    agent.project.local_only = True

    class _FakePool:
        def primary(self):
            return agent.clients

        def __len__(self) -> int:
            return 0

        def acquire(self):
            raise RuntimeError("no keys in scratch pool")

    register_all()

    # Destructive, interactive-exit, or shell-spawn commands are excluded from blind invocation
    # (their static strings and prints are still checked by the markup test above).
    skip = {
        "quit", "exit", "bye", "q",
        "clear", "cls", "reset", "restart",
        "shell", "sh", "bash",
    }

    prev_debug = xlii_debug.on()
    prev_env = dict(os.environ)
    crashes: list[str] = []
    tested = 0
    try:
        for cmd in iter_repl_commands():
            if cmd.name in skip or cmd.human_only or cmd.capability:
                continue
            tested += 1
            scope = "code" if "code" in cmd.repls else cmd.repls[0]
            for variant in (f"/{cmd.name}", f"/{cmd.name} __not_a_real_arg__", f"/{cmd.name} [/x]"):
                con = Console(file=io.StringIO(), force_terminal=False, width=120, record=True)
                ctx = {
                    "console": con,
                    "agent": agent,
                    "cfg": cfg,
                    "project": agent.project,
                    "session": agent.session,
                    "pool": _FakePool(),
                    "clients": agent.clients,
                    "command_scope": scope,
                }
                dispatch_repl_command(variant, ctx)
                out = con.export_text()
                if f"command /{cmd.name} crashed:" in out:
                    lines = out.splitlines()
                    first = next((ln for ln in lines if "crashed:" in ln), out[:200])
                    frames = [ln.strip() for ln in lines if 'File "' in ln and "xlii/" in ln]
                    where = frames[-1] if frames else ""
                    crashes.append(f"{variant} -> {first}  @ {where}")
    finally:
        xlii_debug.set_on(prev_debug)
        for k in list(os.environ):
            if k not in prev_env:
                os.environ.pop(k, None)
        os.environ.update(prev_env)

    assert tested > 100
    assert crashes == [], "REPL command crashes:\n" + "\n".join(crashes)


def test_escape_markup_preserves_literal_brackets_and_blocks_tag_injection(tmp_path, monkeypatch):
    """source: live 2026-12-16 speak-easy #64 follow-up (typed brackets like [/x] and balanced tags like [bold]sample[/bold] echo literally instead of crashing or injecting Rich styles)"""
    assert escape_markup(None) == ""
    for raw in ("[/x]", "[bold]sample[/bold]", "bad [/x]", r"\[/x]"):
        rendered = render_markup(f"[red]{escape_markup(raw)}[/red]")
        assert rendered.plain == raw
    assert render_markup(f"[red]{escape_markup(ValueError('bad [/x]'))}[/red]").plain == "bad [/x]"

    from xlii import registry as _reg

    cfg_dir = tmp_path / "cfg"
    cfg_dir.mkdir()
    runtime_dir = tmp_path / "runtime"
    runtime_dir.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XLII_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(runtime_dir))
    monkeypatch.delenv("XLII_OCCUPANCY_PATH", raising=False)
    monkeypatch.setenv("XLII_HOUSE_METER", "dark")
    monkeypatch.setattr(C, "GLOBAL_CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(C, "GLOBAL_CONFIG_FILE", cfg_dir / "config.json")
    monkeypatch.setattr(_reg, "REGISTRY_FILE", cfg_dir / "projects.json")

    cfg = C.GlobalConfig()
    cfg.save()
    proj_dir = tmp_path / "proj"
    proj_dir.mkdir(exist_ok=True)
    monkeypatch.chdir(proj_dir)
    agent = make_agent(proj_dir, cfg=cfg)
    agent.project.local_only = True
    reg = _reg.Registry(
        entries=[
            _reg.RegistryEntry(
                path=str(proj_dir),
                collection_id="sample_col",
                name="sample_proj",
                created_at="2026-01-01T00:00:00Z",
            )
        ]
    )
    reg.save()
    register_all()

    samples = (
        ("/temp [/x]", "[/x]"),
        ("/project [/x]", "[/x]"),
        ("/admin [/x]", "[/x]"),
        ("/seat [/x]", "[/x]"),
        ("/btw [/x]", "[/x]"),
        ("/btw [bold]sample[/bold]", "[bold]sample[/bold]"),
        ("/admin [red]sample[/red]", "[red]sample[/red]"),
        ("/hygiene [/x]", "[/x]"),
    )
    for line, expected in samples:
        con = Console(file=io.StringIO(), force_terminal=False, width=120, record=True)
        ctx = {
            "console": con,
            "agent": agent,
            "cfg": cfg,
            "project": agent.project,
            "session": agent.session,
            "pool": agent.pool,
            "clients": agent.clients,
            "command_scope": "code",
        }
        assert dispatch_repl_command(line, ctx) is True
        out = con.export_text()
        assert "crashed:" not in out, f"{line!r} crashed:\n{out}"
        assert expected in out, f"{line!r} did not echo {expected!r} literally:\n{out}"
