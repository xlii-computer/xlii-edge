"""A closed bug becomes troubleshooting help (proposals/buglog.md B6).

``/buglog graduate <id>`` turns a closed bug and the outcome that fixed it
into a page under ``<config>/buglog/graduated/<id>.md``: the symptom, the fix,
the paired command when Doctor had one, and where it came from. ``/howto fix``
reads those pages before the shipped corpus, so the next time the same
symptom is typed the answer is already on this box. On a checkout of xlii,
``--docs`` also writes the row into ``docs/help/topics/troubleshooting.md``
under "From the buglog": a docs change the owner reviews and ships like any
other, which ``check_docs`` and the gate then hold to the real commands.

``/buglog graduate <id> --guidance [--project | --seat <name>]`` is the other
door (proposals/tool-guidance.md T1): a closed bug or gripe whose cause was a
model driving a tool wrong becomes one bullet of tool guidance — the outcome,
tagged with the row. The line and its file are shown and the owner's yes
writes it; the row keeps which layer it went to (``graduated_guidance``).

Every text field passes ``buglog.redact_secrets`` first; nothing here runs a
fix or leaves the box.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

_DOCS_TOPIC = Path("docs") / "help" / "topics" / "troubleshooting.md"
_DOCS_HEAD = "## From the buglog"
_FIELD = re.compile(r"^(symptom|fix|command|from):\s?(.*)$")


def graduated_dir(base: Optional[Path] = None) -> Path:
    from xlii import buglog

    return (Path(base) if base is not None else buglog.buglog_dir()) / "graduated"


def _one_line(text: str, limit: int = 300) -> str:
    return " ".join(str(text or "").split())[:limit]


def page_for(row: dict) -> str:
    """The page text for one closed row (redacted)."""
    from xlii.buglog import redact_secrets

    symptom = redact_secrets(_one_line(row.get("text"), 400))
    fix = redact_secrets(_one_line(row.get("outcome")))
    cmd = redact_secrets(_one_line(row.get("command")))
    where = " · ".join(x for x in (str(row.get("id") or ""), str(row.get("project") or "")) if x)
    lines = [f"# {symptom[:80]}", "", f"symptom: {symptom}", f"fix: {fix}"]
    if cmd:
        lines.append(f"command: {cmd}")
    lines.append(f"from: {where}")
    return "\n".join(lines) + "\n"


def read_page(path: Path) -> dict:
    out = {"id": path.stem}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return out
    for line in text.splitlines():
        m = _FIELD.match(line)
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


def find(symptom: str, *, base: Optional[Path] = None, limit: int = 3) -> list[dict]:
    """Graduated pages whose symptom names most of what was typed (the same
    word score Doctor pairs rows with), best first."""
    from xlii.buglog_doctor import PAIR_MIN, pair_score

    d = graduated_dir(base)
    if not (symptom or "").strip() or not d.is_dir():
        return []
    hits = []
    for p in sorted(d.glob("b*.md")):
        page = read_page(p)
        score = pair_score(page.get("symptom", ""), symptom)
        if score >= PAIR_MIN:
            hits.append((score, page))
    hits.sort(key=lambda h: -h[0])
    return [page for _s, page in hits[:limit]]


def _cell(text: str) -> str:
    return text.replace("|", "\\|")


def docs_row(row: dict) -> str:
    from xlii.buglog import redact_secrets

    symptom = redact_secrets(_one_line(row.get("text"), 160))
    fix = redact_secrets(_one_line(row.get("outcome")))
    cmd = redact_secrets(_one_line(row.get("command")))
    if cmd and cmd not in fix:
        fix = f"{fix} (`{cmd}`)" if fix else f"`{cmd}`"
    return f"| {_cell(symptom)} | {_cell(fix)} |"


def write_docs_row(row: dict, checkout: Path) -> Path:
    """Add the row under "From the buglog" in the checkout's troubleshooting
    topic (the section and its table are made on first use). A symptom
    already in the table is left as it is."""
    path = Path(checkout) / _DOCS_TOPIC
    text = path.read_text(encoding="utf-8")
    line = docs_row(row)
    symptom_cell = line.split(" | ")[0]
    if symptom_cell in text:
        return path
    if _DOCS_HEAD not in text:
        anchor = "## In-session help"
        block = f"{_DOCS_HEAD}\n\n| Symptom | Fix |\n| --- | --- |\n{line}\n\n"
        text = text.replace(anchor, block + anchor, 1) if anchor in text else text.rstrip() + "\n\n" + block
    else:
        head_at = text.index(_DOCS_HEAD)
        rest = text[head_at:]
        lines = rest.splitlines(keepends=True)
        last = max(i for i, ln in enumerate(lines) if ln.startswith("|"))
        lines.insert(last + 1, line + "\n")
        text = text[:head_at] + "".join(lines)
    path.write_text(text, encoding="utf-8")
    return path


def graduate(row_id: str, *, docs: bool = False, base: Optional[Path] = None,
             checkout: Optional[Path] = None) -> tuple[bool, str]:
    """Graduate one closed bug. Returns (ok, plain text)."""
    from xlii import buglog

    row = buglog.get(row_id, base=base)
    if row is None:
        return False, f"buglog: no row {row_id}"
    rid = str(row.get("id") or row_id)
    if row.get("kind") != "bug":
        return False, f"buglog: {rid} is a {row.get('kind')} — only a bug graduates"
    if row.get("status") != "closed":
        return False, (f"buglog: {rid} is {row.get('status')} — close it with what fixed it first: "
                       f"/buglog close {rid} <what fixed it>")
    if not str(row.get("outcome") or "").strip():
        return False, (f"buglog: {rid} was closed without an outcome — there is no fix to teach. "
                       f"File it again when it recurs and close it with what fixed it.")
    d = graduated_dir(base)
    d.mkdir(parents=True, exist_ok=True)
    page = d / f"{rid}.md"
    page.write_text(page_for(row), encoding="utf-8")
    buglog.set_fields(rid, {"graduated": str(page)}, base=base)
    msg = f"buglog: {rid} graduated — /howto fix finds it now ({page})"
    if docs:
        if checkout is None:
            return True, msg + "\n--docs: not on a checkout of xlii, so no docs change was written"
        topic = write_docs_row(row, checkout)
        msg += (f"\n--docs: the row is in {topic.relative_to(checkout)} under \"From the buglog\" — "
                "read the diff, run scripts/bundle_help.py, then the gate")
    return True, msg


def guidance_bullet(row: dict) -> str:
    """The one line a closed row teaches: what fixed it, tagged with the row
    (redacted; no leading dash)."""
    from xlii.buglog import redact_secrets

    habit = redact_secrets(_one_line(row.get("outcome"), 240)).rstrip(".")
    rid = str(row.get("id") or "").strip()
    return f"{habit} ({rid})" if rid else habit


def graduate_guidance(row_id: str, *, layer: str = "desk", seat: str = "",
                      desk_root: Optional[Path] = None, confirm=None,
                      base: Optional[Path] = None, config_dir: Optional[Path] = None) -> tuple[bool, str]:
    """Graduate one closed bug or gripe into a line of tool guidance, on the
    owner's yes. Returns (ok, plain text)."""
    from xlii import buglog
    from xlii import tool_guidance as G

    row = buglog.get(row_id, base=base)
    if row is None:
        return False, f"buglog: no row {row_id}"
    rid = str(row.get("id") or row_id)
    if row.get("kind") not in ("bug", "gripe"):
        return False, f"buglog: {rid} is a {row.get('kind')} — only a bug or a gripe becomes tool guidance"
    if row.get("status") != "closed":
        return False, (f"buglog: {rid} is {row.get('status')} — close it with the habit that fixes it first: "
                       f"/buglog close {rid} <what to do instead>")
    if not str(row.get("outcome") or "").strip():
        return False, (f"buglog: {rid} was closed without an outcome — there is no habit to teach. "
                       f"Close it again with what to do instead: /buglog close {rid} <what to do instead>")
    if row.get("graduated_guidance"):
        return False, f"buglog: {rid} is already tool guidance ({row['graduated_guidance']} layer)"
    try:
        path = G.layer_path(layer, desk_root=desk_root, seat=seat, config_dir=config_dir)
    except ValueError as e:
        return False, f"buglog: {e}"
    bullet = guidance_bullet(row)
    if confirm is None:
        from xlii import tools

        confirm = tools._confirm
    who = {"desk": "every tool-using turn on this machine", "project": "every turn bound to this project",
           "seat": f"{seat}'s own turns"}[layer]
    prompt = (f"{rid} as tool guidance, into {who}:\n\n  {path}\n  + - {bullet}\n\n"
              "add this line? [y/N] ")
    try:
        yes = confirm(prompt).strip().lower() in ("y", "yes")
    except Exception:  # noqa: BLE001 — no way to ask is a no
        yes = False
    if not yes:
        return False, f"buglog: {rid} not graduated — nothing was written"
    ok, said = G.add_line(bullet, layer, desk_root=desk_root, seat=seat, config_dir=config_dir)
    if not ok:
        return False, said
    buglog.set_fields(rid, {"graduated_guidance": layer}, base=base)
    return True, f"buglog: {rid} graduated to tool guidance ({layer} layer)\n{said}"
