"""``help_topic`` — read one of xlii's own guides (a /howto topic or a stock
skill) by name; no name lists them.

Live-fire 2026-09-24: asked how to build a plugin, /howto mode web-searched
four times for xlii's own plugin format ("the public summaries disagree")
while docs/help/topics/plugins.md and the author-plugin skill sat on disk —
nothing in the howto palette could open them. This is that door. Local
first: project override → bundled → dev tree → cache. Only an extended
guide missing locally is fetched, from xlii's own help repo (never the
open web); offline, it says to run /howto latest.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from xlii.tool_context import ToolContext, ToolResult

from ._common import _cap_output


def _skills_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "stock_skills"


def _skill_names() -> list[str]:
    try:
        return sorted(p.name for p in _skills_dir().iterdir()
                      if (p / "SKILL.md").is_file())
    except OSError:
        return []


def t_help_topic(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    from xlii.help_corpus import load_manifest, load_topic_body

    name = str(args.get("topic") or "").strip().lower()
    xli_dir = getattr(getattr(ctx, "project", None), "xli_dir", None)
    try:
        manifest = load_manifest()
    except Exception as e:  # noqa: BLE001 — a broken corpus still lists skills
        manifest = None
        corpus_err = f"{type(e).__name__}: {e}"
    else:
        corpus_err = ""

    if not name:
        topics = [t for t in (manifest.topic_ids() if manifest else []) if t != "index"]
        lines = ["guides (help_topic topic=<name>):",
                 "  topics: " + (", ".join(topics) or f"(unavailable: {corpus_err})"),
                 "  skills: " + (", ".join(_skill_names()) or "(none)")]
        return ToolResult("\n".join(lines))

    if manifest is not None:
        tid = manifest.resolve(name)
        if tid:
            # Local first (project → bundled → dev tree → cache). An EXTENDED
            # guide isn't in the wheel, so a cold install falls back to xlii's
            # own help repo — the official docs source (etag-cached), not the
            # open web.
            for remote in (False, True):
                try:
                    body, source = load_topic_body(manifest, tid, xli_dir=xli_dir,
                                                   allow_remote=remote)
                    return ToolResult(_cap_output(ctx, f"[topic {tid} · {source}]\n\n{body}"))
                except KeyError:
                    break
                except Exception:  # noqa: BLE001 — offline / not cached: try next, then say so
                    continue
            return ToolResult(
                f"help_topic: guide {tid!r} isn't on this machine and couldn't be "
                "fetched (offline?). The owner can run /howto latest once to "
                "download every guide for offline use.",
                is_error=True,
            )

    skill = _skills_dir() / name / "SKILL.md"
    if skill.is_file():
        try:
            text = skill.read_text(encoding="utf-8")
        except OSError as e:
            return ToolResult(f"help_topic: can't read skill {name!r}: {e}", is_error=True)
        return ToolResult(_cap_output(ctx, f"[skill {name}]\n\n{text}"))

    topics = [t for t in (manifest.topic_ids() if manifest else []) if t != "index"]
    return ToolResult(
        f"help_topic: no guide named {name!r}. topics: {', '.join(topics)}; "
        f"skills: {', '.join(_skill_names())}",
        is_error=True,
    )
