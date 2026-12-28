"""``xlii buglog`` — the book from the shell (proposals/buglog.md B0, decision 4).

``xlii buglog export <id>`` prints one row as an issue body the owner may
paste, or hand to ``gh issue create --body-file -``. The secret redactor runs
over every text layer first. Nothing is sent anywhere: the book never leaves
the box on its own. Filing, keeping and closing are ``/buglog`` in a session.
"""
from __future__ import annotations

import argparse
import sys


def _changes(args: argparse.Namespace) -> tuple[list, bool]:
    """``--with <path>…``: the change riding the report; (changes, ok)."""
    paths = getattr(args, "with_paths", None) or []
    if not paths:
        return [], True
    from xlii.buglog_change import changes_for

    changes, err = changes_for(paths)
    if err:
        print(err, file=sys.stderr)
        return [], False
    return changes, True


def cmd_buglog_export(args: argparse.Namespace) -> int:
    from xlii.buglog import export_counted, lost_ids, normalize_id

    rid = normalize_id(args.id)
    got = export_counted(rid) if rid else None
    if got is None:
        why = "was lost (its write did not finish)" if rid and rid in lost_ids() else "is not in the buglog"
        print(f"xlii buglog: {args.id} {why}", file=sys.stderr)
        return 1
    changes, ok = _changes(args)
    if not ok:
        return 1
    body, spans = got
    if changes:
        from xlii.buglog_change import section

        body = body.rstrip() + "\n\n" + section(changes)
        spans += sum(ch.spans for ch in changes)
    sys.stdout.write(body)
    # after the body, so the owner knows to look before pasting it anywhere
    sys.stdout.write(f"\nredacted: {spans} spans\n")
    return 0


def cmd_buglog_file(args: argparse.Namespace) -> int:
    """``xlii buglog file <id> [--with <path>…] [--open]``: the report and the
    link that files it on xlii-reports, with a change riding it when paths are
    named; ``--open`` opens the link in this box's browser. The owner presses
    Submit — xlii sends nothing."""
    from xlii.buglog import normalize_id, report_for

    changes, ok = _changes(args)
    if not ok:
        return 1
    rid = normalize_id(args.id)
    rep = report_for(rid, changes=changes) if rid else None
    if rep is None:
        print(f"buglog: no row {args.id}", file=sys.stderr)
        return 1
    print(rep["report"].rstrip())
    print(f"\nredacted: {rep['spans']} spans" + (" · cut to fit the link" if rep["cut"] else ""))
    print(f"\nfile it on {rep['repo']} (you press Submit; xlii sends nothing), "
          f"then `xlii buglog link {rid} <the issue's URL>`:\n{rep['url']}")
    if getattr(args, "open", False):
        import webbrowser

        webbrowser.open(rep["url"])
    return 0


def cmd_buglog_squad(args: argparse.Namespace) -> int:
    """``xlii buglog cut|card|cite|pair|rule-source …`` — the squad's code jobs
    (proposals/buglog.md B4). Read-only; never applies a fix."""
    from xlii.buglog_squad import run_job

    code, text = run_job([args.buglog_cmd, *args.items])
    (sys.stdout if code == 0 else sys.stderr).write(text.rstrip() + "\n")
    return code


def cmd_buglog_link(args: argparse.Namespace) -> int:
    """``xlii buglog link <id> <url>`` — the writer of a queued row writes its
    pull request's link back to the row (proposals/buglog.md B5)."""
    from xlii.buglog_road import link

    ok, text = link(args.id, args.url)
    (sys.stdout if ok else sys.stderr).write(text + "\n")
    return 0 if ok else 1


def register(sub) -> None:
    p = sub.add_parser(
        "buglog",
        help="The buglog: one row as an issue body, secrets redacted (filing is /buglog).",
    )
    s = p.add_subparsers(dest="buglog_cmd", required=True)
    p_exp = s.add_parser("export", help="Print one row as an issue body; secrets redacted, nothing sent.")
    p_exp.add_argument("id", help="The row id (b12, or 12).")
    p_exp.add_argument("--with", dest="with_paths", nargs="+", metavar="PATH",
                       help="Add your change to these files, a diff each, redacted.")
    p_exp.set_defaults(func=cmd_buglog_export)
    p_file = s.add_parser("file", help="The report and a link that files it on xlii-reports; nothing sent.")
    p_file.add_argument("id")
    p_file.add_argument("--with", dest="with_paths", nargs="+", metavar="PATH",
                        help="Your change to these files rides the issue, a diff each, redacted.")
    p_file.add_argument("--open", action="store_true", help="Open the link in this box's browser.")
    p_file.set_defaults(func=cmd_buglog_file)
    p_link = s.add_parser("link", help="Write a pull request's or a filed issue's link back to an open row.")
    p_link.add_argument("id", help="The row id (b12, or 12).")
    p_link.add_argument("url", help="The pull request's or the issue's URL.")
    p_link.set_defaults(func=cmd_buglog_link)
    for job, help_text, meta in (
        ("cut", "Sort failing tests into the three buckets against the drift.", "NODE"),
        ("card", "File, line, sentence, source line and the failing assertion.", "NODE"),
        ("cite", "Where a name is defined, and every test that mentions it.", "NAME"),
        ("pair", "A doctor finding that explains a symptom, or the miss.", "WORD"),
        ("rule-source", "A test's source line and the document text it cites.", "NODE"),
    ):
        sp = s.add_parser(job, help=help_text)
        sp.add_argument("items", nargs="+", metavar=meta)
        sp.set_defaults(func=cmd_buglog_squad)
