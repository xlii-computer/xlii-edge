"""The stack cards' script (proposals/stack.md S1): ``read`` and ``change``
doors over :mod:`xlii.stack_cli`, for the CLI the card names (``--cli aws``).
No card opens the destroy door — that is ``xlii stack destroy``, at the
owner's own terminal."""

from __future__ import annotations

import argparse
import sys

from xlii.stack_cli import CHANGE, READ, StackRefused, provider, run


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="stack-card")
    ap.add_argument("door", choices=[READ, CHANGE])
    ap.add_argument("--cli", required=True)
    ap.add_argument("--command", required=True)
    ap.add_argument("--by", default="")
    ap.add_argument("--account", default="")
    args = ap.parse_args(argv)
    try:
        prov = provider(args.cli)
    except StackRefused as e:
        sys.stderr.write(f"{e}\n")
        return 1
    code, out, err = run(args.command, prov, door=args.door, by=args.by, account=args.account)
    if out:
        sys.stdout.write(out if out.endswith("\n") else out + "\n")
    if err:
        sys.stderr.write(err + "\n")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
