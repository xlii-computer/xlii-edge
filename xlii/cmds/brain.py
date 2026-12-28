"""``xlii brain`` — the brain posture, headless (proposals/one-provider.md F1).

``xlii brain`` says where the house stands; ``xlii brain multi|one|paranoid``
flips it (a state file beside the power file; config is not touched).
``xlii brain designate one|paranoid <provider> [--model <id>] [--lenient]``
names the provider a position forces everything through: refused for a
provider with no key, then the brain test runs once on it, by name.
"""

from __future__ import annotations

import argparse
import os

from xlii.ui import console


def _actor() -> str:
    return os.environ.get("USER") or os.environ.get("LOGNAME") or "cli"


def _say(rows) -> None:
    for row in rows:
        console.print(row, markup=False, highlight=False, soft_wrap=True)


def _test_once(cfg, provider: str) -> str:
    """One short ask to *provider*, by name, past the posture (decision 7)."""
    from xlii import brain_test as B

    return B.test_designation(cfg, provider)


def cmd_brain(args: argparse.Namespace) -> int:
    from xlii import brain_posture as bp
    from xlii.config import GlobalConfig

    cfg = GlobalConfig.load()
    words = list(getattr(args, "words", None) or [])
    if not words:
        _say(bp.status_lines(cfg))
        return 0
    if words[0] == "designate":
        if len(words) != 3:
            console.print(bp.USAGE, markup=False)
            return 1
        try:
            d = bp.designate(cfg, words[1], words[2], model=args.model or "", lenient=bool(args.lenient))
        except bp.PostureError as e:
            console.print(f"brain: {e}", markup=False)
            return 1
        cfg.save()
        from xlii.power import audit

        # while that position is in force it moves every brain at once: a line in the
        # house audit, as the flip leaves one (speak-easy #32, review 2026-12-14)
        audit(_actor(), f"brain posture designate {d.position} {d.provider}"
              + (f" model {d.model}" if d.model else "")
              + ("" if d.position == bp.PARANOID else (" strict" if d.strict else " lenient")))
        console.print(f"designated {d.position}: {d.provider}" + (f" · {d.model}" if d.model else "")
                      + ("" if d.position == bp.PARANOID else (" · strict" if d.strict else " · lenient")),
                      markup=False)
        console.print(_test_once(cfg, d.provider), markup=False)
        return 0
    if len(words) != 1 or words[0] not in bp.POSITIONS or args.model or args.lenient:
        console.print(bp.USAGE, markup=False)
        return 1
    try:
        now = bp.set_posture(words[0], cfg, actor=_actor())
    except bp.PostureError as e:
        console.print(f"brain: {e}", markup=False)
        return 1
    _say(bp.status_lines(cfg)[:1])
    if now != words[0]:
        console.print(f"held at {now} by $XLII_BRAIN_POSTURE (the stricter wins)", markup=False)
    return 0


def register(sub) -> None:
    p = sub.add_parser(
        "brain",
        help="The brain posture: say it, flip it (multi | one | paranoid), or designate a provider.",
        description=(
            "xlii brain: where the house stands and what each position is designated to. "
            "xlii brain multi|one|paranoid: flip it (a state file beside the power file; config.json is "
            "not touched; a position with nothing designated is refused). "
            "xlii brain designate one|paranoid <provider> [--model <id>] [--lenient]: name the provider a "
            "position forces every brain through; a provider with no key is refused, then the brain test "
            "runs once on it."
        ),
    )
    p.add_argument("words", nargs="*", help="multi | one | paranoid, or: designate one|paranoid <provider>")
    p.add_argument("--model", default="", help="With designate: pin one model for every rung.")
    p.add_argument("--lenient", action="store_true",
                   help="With designate one: what cannot move carries on elsewhere (default: refused).")
    p.set_defaults(func=cmd_brain)
