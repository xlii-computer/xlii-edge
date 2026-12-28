"""The geo card's verbs (proposals/maps-seat.md A3): atlas's hands on the map
this box holds — :mod:`xlii.atlas_hands`, said in names and never in
numbers.

``find``, ``route``, ``nearest``, ``order``, ``within``, ``along``: each
takes places as words (``here``, one of the owner's names, a handle a verb
gave, or any place's name) and prints words. Nothing here asks anyone off
the box: the place index is a file, the routing engine is on loopback.

The hands are the maps seat's and the owner's: they read where the owner
last was and his named places, so another seat's call is refused by name.
"""

from __future__ import annotations

import argparse
from typing import Any, Optional

from xlii.instrument_scripts import Parser, Refusal, play


def _caller(seat: str) -> None:
    from xlii import maps_remote
    from xlii.project_paths import seat_slug

    name = seat_slug(str(seat or ""))
    if name not in maps_remote.MAPS_SEATS and name not in ("owner", "house"):
        raise Refusal("these are the maps seat's hands: ask atlas")


def _verb(fn_name: str, *keys: str) -> Any:
    def run(a: argparse.Namespace) -> str:
        from xlii import atlas_hands

        _caller(a.seat)
        text = getattr(atlas_hands, fn_name)(**{k: getattr(a, k) for k in keys})
        if not atlas_hands.no_numbers(text):            # belt and braces: a coordinate never leaves this process
            raise Refusal("the answer held a coordinate and was not given")
        return text
    return run


def build_parser() -> Parser:
    p = Parser(prog="python -m xlii.instrument_scripts.geo",
               description="atlas's hands on this box's map: find, route, nearest, order, within, along.")
    sub = p.add_subparsers(dest="verb", metavar="verb", required=True)

    def verb(name: str, keys: tuple[str, ...], help_: str, **defaults: str) -> None:
        s = sub.add_parser(name, help=help_)
        s.add_argument("--seat", required=True)            # the door's ${XLII_SEAT}: never assumed
        s.add_argument("--desk", default="")
        for k in keys:
            s.add_argument(f"--{k}", dest=k, default=defaults.get(k, ""))
        s.set_defaults(verb_fn=_verb(name, *keys))

    verb("find", ("words", "near", "kind"), "a place by name, or a kind of place near somewhere", near="here")
    verb("route", ("frm", "to", "by"), "the way from one place to another", frm="here", by="auto")
    verb("nearest", ("frm", "places", "by"), "which of several places is closest by road", frm="here", by="auto")
    verb("order", ("frm", "stops", "end", "by"), "the best order for several stops", frm="here", by="auto")
    verb("within", ("frm", "minutes", "kind", "by"), "a kind of place inside so many minutes", frm="here",
         minutes="15", by="auto")
    verb("along", ("frm", "to", "kind", "by"), "a kind of place on the way", frm="here", by="auto")
    return p


def main(argv: Optional[list[str]] = None) -> int:
    return play(build_parser(), argv)


if __name__ == "__main__":
    import sys

    sys.exit(main())
