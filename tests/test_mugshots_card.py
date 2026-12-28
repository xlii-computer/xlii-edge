"""The mugshots card (proposals/instruments.md P4.4): the owner's mugshots.bot
as a stock instrument card for Iris — the lineup a name rolls, one portrait
as a new PNG for a seat's look, the numbered sheet; every request pinned to
the host and ``v=1``, the SVG checked as a picture before it is drawn."""

from __future__ import annotations

import email.message
import io
import json
import stat
import tempfile
import urllib.error
import urllib.parse
from pathlib import Path

import pytest

import xlii
import xlii.plugin as plugin_mod
from xlii import instruments as ins
from xlii.instrument_scripts import Refusal
from xlii.instrument_scripts import mugshots as mg
from xlii.stock_seats import STOCK_SEATS

FIXTURE = Path(__file__).parent / "fixtures" / "mugshots" / "sarah-7-256.svg"
PNG_1x1 = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082"
)


class _Resp:
    def __init__(self, body: bytes, headers: dict[str, str]):
        self._body = io.BytesIO(body)
        self.headers = email.message.Message()
        for k, v in headers.items():
            self.headers[k] = v

    def read(self, n: int = -1) -> bytes:
        return self._body.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _serve(monkeypatch, body: bytes, headers: dict[str, str] | None = None, seen: list | None = None):
    """Stand in for the network: every request is recorded, every answer is *body*."""
    hdrs = {"X-Mugshot-Version": "1", **(headers or {})}

    class _Opener:
        def open(self, req, timeout=None):
            if seen is not None:
                seen.append(req)
            return _Resp(body, hdrs)

    monkeypatch.setattr(mg.urllib.request, "build_opener", lambda *handlers: _Opener())


def _query_of(req) -> dict[str, str]:
    parts = urllib.parse.urlsplit(req.full_url)
    return dict(urllib.parse.parse_qsl(parts.query)) | {"_host": parts.hostname, "_path": parts.path}


# --- the card -------------------------------------------------------------------------------


def test_the_card_passes_the_lint_and_rides_the_stock_ledger():
    """source: owner 2026-10-11 "i was wondering if itd be ok to plug it in somehow with a plugin. and have iris use it" """
    findings = {f.plugin_id: f.problems for f in plugin_mod.lint_plugins() if f.origin == "stock"}
    assert findings["mugshots"] == []
    stock = {pid: (meta, man) for pid, meta, man, origin in ins.instrument_cards() if origin == "stock"}
    meta, man = stock["mugshots"]
    assert man.is_instrument and man.transport["kind"] == "argv" and man.plan is False
    assert meta["effect"] == "local-system" and meta["trust"] == "subscription"
    assert set(man.action_ids) == {"lineup", "portrait", "sheet"}
    for a in man.actions:
        assert a.argv[:4] == ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.mugshots", a.id]
        assert a.output == "interpret"
    assert man.get_action("lineup").risk == "observe"
    assert {man.get_action(a).risk for a in ("portrait", "sheet")} == {"act"}
    assert man.get_action("portrait").params["output"].kind == "dest"
    assert man.get_action("portrait").params["index"].kind == "number"
    assert man.get_action("portrait").params["index"].default == "-1"        # booking names the face instead
    assert man.get_action("portrait").params["booking"].default == "none"
    assert man.get_action("sheet").params["bookings"].default == "1-5"         # a lineup of five, big enough to see
    assert man.get_action("sheet").params["cols"].default == "5"
    assert man.get_action("portrait").params["pack"].default == "bots"
    assert ins.probe(meta)[0] is True                                   # the stdlib fetches: found on every install


def test_iris_holds_the_card_and_her_charter_names_the_road():
    """source: owner 2026-10-11 "i was wondering if itd be ok to plug it in somehow with a plugin. and have iris use it" """
    iris = STOCK_SEATS["iris"]
    assert "plugins: [gimp, pillow, pypdf, mugshots, magick, grok-video, gemini-video, gemini-image, muse-image, mediainfo, exiftool]" in iris.persona_md
    for phrase in ("plugin_call mugshots lineup", "mugshots sheet", "mugshots portrait", "propose_look(seat, icon, path)",
                   "the recipe"):
        assert phrase in iris.role, phrase


# --- the request ----------------------------------------------------------------------------


def test_every_request_is_pinned_to_the_host_v1_and_our_client_id(monkeypatch):
    """source: live 2026-10-11 owner relay "Plugins should pin v=1 and send their own X-Client-Id" """
    seen: list = []
    _serve(monkeypatch, b"{}", seen=seen)
    mg.fetch("/lineup", mg._query("SARAH", "bots"))
    req = seen[0]
    q = _query_of(req)
    assert (q["_host"], q["_path"], q["v"], q["name"]) == ("mugshots.bot", "/api/lineup", "1", "SARAH")
    assert req.get_header("X-client-id") == f"xlii/{xlii.__version__}"
    assert req.full_url.startswith("https://")


def test_bots_omit_the_pack_so_existing_faces_keep_their_url_and_animals_name_it():
    """source: spec https://mugshots.bot/api/openapi.yaml pack "Omit or bots for frozen bot v1 output" """
    assert "pack" not in mg._query("SARAH", "bots")
    assert mg._query("SARAH", "animals")["pack"] == "animals"


def test_the_build_header_is_not_the_version_served(monkeypatch):
    """source: live https://mugshots.bot/api/API.md 2026-10-25 ("X-Mugshot-Version: 3 (generator build; not the same as query v)"; v=1 still served frozen — Iris refused every roll because the card read the header as the version)"""
    _serve(monkeypatch, b"<svg/>", headers={"X-Mugshot-Version": "3"})
    body, _h = mg.fetch("/portrait", mg._query("SARAH", "bots"))
    assert body == b"<svg/>"
    assert mg._query("SARAH", "bots")["v"] == "1"                 # what was drawn is pinned by the query


def test_a_lineup_drawn_with_another_generator_is_refused(monkeypatch):
    """source: spec https://mugshots.bot/api/openapi.yaml "Generator contract version v1 is frozen" — the lineup's JSON says which generator drew it"""
    lineup = {"v": 1, "generatorVersion": 3, "bots": [{"i": 0, "booking": "SARAH-0001-0001"}]}
    _serve(monkeypatch, json.dumps(lineup).encode(), headers={"X-Mugshot-Version": "3"})
    with pytest.raises(Refusal, match="generator version 3, this card draws v1 only"):
        mg._subjects("SARAH", "bots")


def test_rate_limits_errors_and_redirects_off_the_host_are_one_line(monkeypatch):
    """source: invariant a fetch failure is one line and never leaves the host"""
    def raising(code, body=b"", headers=None):
        class _Opener:
            def open(self, req, timeout=None):
                h = email.message.Message()
                for k, v in (headers or {}).items():
                    h[k] = v
                raise urllib.error.HTTPError(req.full_url, code, "x", h, io.BytesIO(body))
        monkeypatch.setattr(mg.urllib.request, "build_opener", lambda *a: _Opener())

    raising(429, headers={"Retry-After": "30"})
    with pytest.raises(Refusal, match="rate limiting this desk; try again in 30 s"):
        mg.fetch("/portrait", {})
    raising(429, headers={"Retry-After": "Wed, 21 Oct 2026 07:28:00 GMT"})
    with pytest.raises(Refusal, match="try again in a minute$"):
        mg.fetch("/portrait", {})
    raising(400, body=json.dumps({"error": "unsupported_version"}).encode())
    with pytest.raises(Refusal, match="answered 400: unsupported_version"):
        mg.fetch("/portrait", {})
    for elsewhere in ("https://elsewhere.example/x.svg", "http://mugshots.bot/api/portrait",
                      "https://mugshots.bot:8080/api/portrait"):
        with pytest.raises(Refusal, match="redirected off https://mugshots.bot"):
            mg._SameHost().redirect_request(None, None, 302, "Found", {}, elsewhere)


def test_a_slow_answer_is_cut_inside_the_doors_time(monkeypatch):
    """source: invariant the fetch and the drawing finish inside the doors 30 s so no renderer is orphaned"""
    assert mg.FETCH_BUDGET + mg.RENDER_TIMEOUT < 30
    clock = iter([0.0, 1.0, mg.FETCH_BUDGET + 1, mg.FETCH_BUDGET + 2])
    monkeypatch.setattr(mg.time, "monotonic", lambda: next(clock))
    _serve(monkeypatch, b"x" * (200 * 1024))                            # several reads: the budget is checked between them
    with pytest.raises(Refusal, match="took over 10 s"):
        mg.fetch("/lineup.svg", {})


def test_the_roll_name_follows_the_apis_rule():
    """source: spec https://mugshots.bot/api/openapi.yaml name "Normalized to uppercase A–Z and 0–9, max 12 chars" """
    assert mg.roll_name("sarah") == "SARAH"
    assert mg.roll_name("Mr. Howie-2!") == "MRHOWIE2"
    assert mg.roll_name("abcdefghijklmnop") == "ABCDEFGHIJKL"
    with pytest.raises(Refusal, match="needs a letter or digit"):
        mg.roll_name("???")


# --- the picture check ----------------------------------------------------------------------


def test_the_served_portrait_passes_and_is_written_as_xliis_own_serialization():
    """source: live 2026-10-11 GET /api/portrait?v=1&name=SARAH&i=7&size=256, sha256 dfd26a0d…801f32, twice the same"""
    raw = FIXTURE.read_bytes()
    clean = mg.clean_svg(raw)
    assert clean == mg.clean_svg(raw)                                   # the same served bytes, the same file
    assert clean.startswith(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 200"') and b"ns0" not in clean
    assert b"url(#" in clean and mg.clean_svg(clean) == clean           # its clip paths stay; the result checks clean


def test_an_identical_repeated_attribute_is_folded_and_a_conflicting_one_refused():
    """source: live 2026-10-11 GET /api/portrait?v=1&name=MOJO&i=3&pack=animals&bg=ink wrote fill="none" fill="none" """
    ok = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M0 0" stroke-width="5" fill="none" fill="none"/></svg>'
    assert mg.clean_svg(ok).count(b'fill="none"') == 1
    with pytest.raises(Refusal, match="does not parse"):
        mg.clean_svg(ok.replace(b'fill="none"/>', b'fill="red"/>'))


@pytest.mark.parametrize("svg, why", [
    # review 2026-10-11, demonstrated: pyexpat read a str and ignored the UTF-7 declaration, libxml2 did not
    ('<?xml version="1.0" encoding="UTF-7"?><svg xmlns="http://www.w3.org/2000/svg">'
     '+ADw-image xlink:href+AD0AIg-/etc/x+ACI-/+AD4-</svg>', "declaration, DOCTYPE"),
    ('<?xml-stylesheet href="https://evil.example/s.css"?><svg xmlns="http://www.w3.org/2000/svg"/>', "processing instruction"),
    ('<!DOCTYPE svg [<!ENTITY x SYSTEM "file:///etc/passwd">]><svg>&x;</svg>', "DOCTYPE"),
    ('<svg xmlns="http://www.w3.org/2000/svg"><!-- x --></svg>', "comment"),
    ('<svg xmlns="http://www.w3.org/2000/svg"><style><g/>@import url(https://evil.example/x);</style></svg>', "<style>"),
    ('<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>', "<script>"),
    ('<svg xmlns="http://www.w3.org/2000/svg"><foreignObject/></svg>', "<foreignObject>"),
    ('<svg xmlns="http://www.w3.org/2000/svg"><image href="file:///etc/passwd"/></svg>', "<image>"),
    ('<svg xmlns="http://www.w3.org/2000/svg"><use href="#a"/></svg>', "<use>"),
    ('<svg xmlns="http://www.w3.org/2000/svg"><set to="x"/></svg>', "<set>"),
    ('<svg xmlns="http://www.w3.org/2000/svg" onload="x()"/>', "attribute onload"),
    ('<svg xmlns="http://www.w3.org/2000/svg"><rect style="fill:red"/></svg>', "attribute style"),
    ('<svg xmlns="http://www.w3.org/2000/svg"><rect fill="url(https://evil.example/p)"/></svg>', "references outside itself"),
    ('<svg xmlns="http://www.w3.org/2000/svg"><rect fill="url(&quot;https://e.example/x?a=\'#p&quot;)"/></svg>', "references outside"),
    ('<svg xmlns="http://www.w3.org/2000/svg"><rect fill="\\75 rl(https://e.example)"/></svg>', "references outside"),
    ('<svg xmlns="http://www.w3.org/2000/svg"><rect fill="image-set(\'https://e.example/a.png\')"/></svg>', "references outside"),
    ('<svg xmlns="http://www.w3.org/2000/svg"><g transform="translate(1,2) url(x)"/></svg>', "transform"),
    ('<svg xmlns="http://www.w3.org/2000/svg"><x:g xmlns:x="urn:other"/></svg>', "a mugshot is not drawn with"),
    ('<html><body/></html>', "not an SVG document"),
    ('\xff\xfe<svg/>', "not UTF-8"),
])
def test_an_svg_that_is_more_than_a_picture_is_refused(svg, why):
    """source: invariant a fetched SVG reaches a renderer only as an allow-listed tree xlii serialized"""
    data = svg.encode("latin-1") if svg.startswith("\xff") else svg.encode()
    with pytest.raises(Refusal, match=why):
        mg.clean_svg(data)


def test_a_picture_over_the_pixel_cap_is_refused_before_a_renderer_starts(monkeypatch, tmp_path):
    """source: invariant a picture drawn here is at most MAX_PIXELS"""
    tall = mg.clean_svg(b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1000"><rect width="1" height="1"/></svg>')
    _fake_renderer(tmp_path, "rsvg-convert")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    with pytest.raises(Refusal, match="over the 25 MP cap"):
        mg.render_png(tall, 4096, square=False)
    assert not (tmp_path / "rsvg-convert.argv").exists()


# --- the verbs ------------------------------------------------------------------------------


def test_portrait_as_svg_writes_the_checked_tree_and_says_the_recipe(monkeypatch, tmp_path, capsys):
    """source: owner 2026-10-11 "i was wondering if itd be ok to plug it in somehow with a plugin. and have iris use it" """
    seen: list = []
    _serve(monkeypatch, FIXTURE.read_bytes(), seen=seen)
    dest = tmp_path / "sarah.svg"
    assert mg.main(["portrait", "sarah", "7", str(dest), "--size", "256"]) == 0
    clean = mg.clean_svg(FIXTURE.read_bytes())
    assert dest.read_bytes() == clean
    out = capsys.readouterr().out.strip()
    assert out.startswith(f"wrote {dest} ({len(clean)} bytes SVG)")
    assert ("mugshots.bot v1 name=SARAH i=7 size=256 pack=bots ink=chalk fill=sticker pal=candy bg=none; "
            "not shown yet") in out
    q = _query_of(seen[0])
    assert (q["_path"], q["i"], q["size"], q["ink"], q["bg"]) == ("/api/portrait", "7", "256", "chalk", "none")
    assert "pack" not in q
    # a NEW file only: the same dest again is refused and the file is untouched
    assert mg.main(["portrait", "sarah", "7", str(dest)]) == 1
    assert "dest already exists" in capsys.readouterr().err
    assert dest.read_bytes() == clean


def _fake_renderer(tmp_path: Path, name: str) -> Path:
    """A stand-in renderer on PATH: logs its argv, its HOME and the SVG it was
    handed, and writes a 1x1 PNG where -o / --export-filename / png: says."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    png = tmp_path / "one.png"
    png.write_bytes(PNG_1x1)
    log = tmp_path / f"{name}.argv"
    script = bindir / name
    script.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$@" > "{log}"\n'
        f'printf "%s" "$HOME" > "{log}.home"\n'
        'out=""; prev=""\n'
        'for a in "$@"; do\n'
        '  case "$a" in --export-filename=*) out="${a#--export-filename=}";; png:*) out="${a#png:}";; esac\n'
        f'  case "$a" in *in.svg) /bin/cp "$a" "{log}.svg";; esac\n'
        '  [ "$prev" = "-o" ] && out="$a"; prev="$a"\n'
        "done\n"
        f'/bin/cp "{png}" "$out"\n'
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return log


@pytest.mark.parametrize("renderer, size_args", [
    ("rsvg-convert", ["-w", "256", "-h", "256"]),
    ("inkscape", ["--export-width=256", "--export-height=256"]),
    ("convert", ["-resize", "256x256"]),
])
def test_portrait_as_png_is_drawn_by_the_first_renderer_on_the_box(monkeypatch, tmp_path, capsys, renderer, size_args):
    """source: invariant a seat's look takes raster images so a png portrait is drawn on this box"""
    _serve(monkeypatch, FIXTURE.read_bytes())
    log = _fake_renderer(tmp_path, renderer)
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    dest = tmp_path / "sarah.png"
    assert mg.main(["portrait", "SARAH", "7", str(dest), "--size", "256"]) == 0
    assert dest.read_bytes() == PNG_1x1
    assert capsys.readouterr().out.startswith(f"wrote {dest} (1x1 PNG via {renderer})")
    argv = log.read_text().split("\n")
    assert " ".join(size_args) in " ".join(argv)                        # the portrait's side, square
    # what the renderer drew is the checked tree, never the served bytes
    assert Path(f"{log}.svg").read_bytes() == mg.clean_svg(FIXTURE.read_bytes())
    # and it ran under a throwaway HOME (inkscape writes preferences there)
    home = Path(f"{log}.home").read_text()
    assert home.startswith(tempfile.gettempdir()) and "xlii-mugshot-" in home
    assert not Path(home).exists()                                      # and the temp folder is gone


def test_no_renderer_is_a_line_that_names_the_way_out(monkeypatch, tmp_path, capsys):
    """source: invariant a png portrait with no SVG renderer on the box is refused by name"""
    _serve(monkeypatch, FIXTURE.read_bytes())
    monkeypatch.setenv("PATH", str(tmp_path))
    dest = tmp_path / "sarah.png"
    assert mg.main(["portrait", "SARAH", "7", str(dest)]) == 1
    err = capsys.readouterr().err
    assert "no SVG renderer on this box" in err and "write the .svg" in err
    assert not dest.exists() and not [p for p in tmp_path.iterdir() if p.name.startswith(".sarah")]


def test_the_door_refuses_before_any_request(monkeypatch, tmp_path, capsys):
    """source: spec https://mugshots.bot/api/openapi.yaml i 0–99, size 64–2048"""
    seen: list = []
    _serve(monkeypatch, FIXTURE.read_bytes(), seen=seen)
    for argv, why in (
        (["portrait", "SARAH", "100", str(tmp_path / "a.png")], "index is 0 to 99"),
        (["portrait", "SARAH", "1", str(tmp_path / "a.png"), "--size", "4000"], "size is 64 to 2048"),
        (["portrait", "SARAH", "1", str(tmp_path / "nope" / "a.png")], "no such folder to write into"),
        (["portrait", "SARAH", "1", str(tmp_path / "a.png"), "--pack", "dinosaurs"], "invalid choice"),
        (["portrait", "SARAH", "-1", str(tmp_path / "a.png")], "give booking"),
        (["portrait", "SARAH", "-1", str(tmp_path / "a.png"), "--booking", "eight"], "booking reads like"),
    ):
        assert mg.main(argv) == 1, argv
        assert why in capsys.readouterr().err, argv
    assert seen == []
    assert mg.main(["portrait", "SARAH", "1", str(tmp_path / "a.jpg")]) == 1      # a raster the look takes, or the svg
    assert "dest must end .png" in capsys.readouterr().err


def test_lineup_lists_the_hundred_by_booking_for_bots_and_animals(monkeypatch, capsys):
    """source: live 2026-10-11 GET /api/lineup?v=1&name=SARAH (bots) and &pack=animals (animals, ANI- bookings)"""
    bots = {"v": 1, "name": "SARAH", "count": 2, "bots": [
        {"i": 0, "booking": "SAR-0001-3714", "nickname": "Knuckles", "role": "Lookout",
         "traits": {"kind": "guy", "head": "crt", "hair": "slick", "hat": "none", "outfit": "hoodie", "extra": "cigar"}},
        {"i": 7, "booking": "SAR-0008-3152", "nickname": "Dial Tone", "role": "Boss",
         "traits": {"kind": "girl", "head": "minifig", "hair": "bob", "outfit": "pinstripe", "extra": "headphones"}},
    ]}
    _serve(monkeypatch, json.dumps(bots).encode())
    assert mg.main(["lineup", "sarah"]) == 0
    lines = capsys.readouterr().out.strip().split("\n")
    assert lines[0] == ("SARAH lineup (bots, mugshots.bot v1): 2 — pick one by its booking, "
                        "the number under its face on the sheet")
    assert lines[1] == 'SAR-0001-3714 "Knuckles" Lookout — guy, crt, slick, hoodie, cigar [index 0]'
    assert lines[2] == 'SAR-0008-3152 "Dial Tone" Boss — girl, minifig, bob, pinstripe, headphones [index 7]'
    animals = {"v": 1, "pack": "animals", "name": "SARAH", "count": 1, "animals": [
        {"i": 7, "booking": "ANI-0008-8255", "nickname": "Knuckles", "role": "Boss",
         "traits": {"breed": "tuxedo", "kind": "guy", "hair": "tuft", "hat": "party", "outfit": "pinstripe", "extra": "none"}},
    ]}
    seen: list = []
    _serve(monkeypatch, json.dumps(animals).encode(), seen=seen)
    assert mg.main(["lineup", "sarah", "--pack", "animals"]) == 0
    assert capsys.readouterr().out.strip().split("\n")[1] == 'ANI-0008-8255 "Knuckles" Boss — tuxedo, guy, tuft, party, pinstripe [index 7]'
    assert _query_of(seen[0])["pack"] == "animals"


def test_sheet_keeps_its_aspect_and_a_portrait_is_square(tmp_path):
    """source: invariant a portrait is drawn square and a sheet keeps its aspect"""
    src, out = tmp_path / "in.svg", tmp_path / "out.png"
    assert mg._render_argv("rsvg-convert", "r", src, out, 512, True)[1:5] == ["-w", "512", "-h", "512"]
    assert "-h" not in mg._render_argv("rsvg-convert", "r", src, out, 1600, False)
    assert "--export-height=512" in mg._render_argv("inkscape", "i", src, out, 512, True)
    assert not any(a.startswith("--export-height") for a in mg._render_argv("inkscape", "i", src, out, 1600, False))
    assert "1600x" in mg._render_argv("convert", "c", src, out, 1600, False)


# --- the booking --------------------------------------------------------------------------

_SARAH = [
    {"i": 0, "booking": "SAR-0001-3714", "nickname": "Knuckles"},
    {"i": 7, "booking": "SAR-0008-3152", "nickname": "Dial Tone"},
    {"i": 99, "booking": "SAR-0100-5211", "nickname": "Alley"},
]


@pytest.mark.parametrize("said", ["8", "#8", "no. 8", "No.8", "0008", "SAR-0008", "sar-0008", "SAR-0008-3152", " 8 "])
def test_a_booking_read_off_the_sheet_finds_that_face(said):
    """source: owner 2026-10-11 "add the booking number to this pr" (bookings count from 1, the index from 0)"""
    assert mg.find_booking(_SARAH, said, "bots")["i"] == 7


def test_a_booking_that_is_not_in_the_lineup_is_refused_by_name():
    """source: owner 2026-10-11 "add the booking number to this pr" (bookings count from 1, the index from 0)"""
    for said, why in (("SAR-0008-9999", "no booking SAR-0008-9999"), ("SAM-0008", "no booking SAM-0008"),
                      ("101", "bookings run SAR-0001 to SAR-0003"), ("ANI-0008", "ANI- bookings are pack=animals"),
                      ("eight", "booking reads like")):
        with pytest.raises(Refusal, match=why):
            mg.find_booking(_SARAH, said, "bots")
    assert mg.find_booking(_SARAH, "100", "bots")["nickname"] == "Alley"


def _serve_paths(monkeypatch, bodies: dict[str, bytes], seen: list):
    """Stand in for the network, one answer per API path."""
    class _Opener:
        def open(self, req, timeout=None):
            seen.append(req)
            return _Resp(bodies[urllib.parse.urlsplit(req.full_url).path], {"X-Mugshot-Version": "1"})

    monkeypatch.setattr(mg.urllib.request, "build_opener", lambda *handlers: _Opener())


def test_portrait_by_booking_draws_that_face_and_names_it(monkeypatch, tmp_path, capsys):
    """source: owner 2026-10-11 "add the booking number to this pr" (bookings count from 1, the index from 0)"""
    seen: list = []
    _serve_paths(monkeypatch, {"/api/lineup": json.dumps({"bots": _SARAH}).encode(),
                               "/api/portrait": FIXTURE.read_bytes()}, seen)
    dest = tmp_path / "dial-tone.svg"
    assert mg.main(["portrait", "sarah", "-1", str(dest), "--booking", "8", "--size", "256"]) == 0
    out = capsys.readouterr().out.strip()
    assert '— "Dial Tone" SAR-0008-3152 — mugshots.bot v1 name=SARAH i=7 size=256' in out
    assert [_query_of(r)["_path"] for r in seen] == ["/api/lineup", "/api/portrait"]
    assert _query_of(seen[1])["i"] == "7"
    # an index that names another face is refused, nothing drawn
    seen.clear()
    assert mg.main(["portrait", "sarah", "5", str(tmp_path / "x.svg"), "--booking", "8"]) == 1
    assert "index 5 and booking SAR-0008-3152 (index 7) are two faces" in capsys.readouterr().err
    assert [_query_of(r)["_path"] for r in seen] == ["/api/lineup"] and not (tmp_path / "x.svg").exists()
    # the index alone still works, with no lineup fetch
    seen.clear()
    assert mg.main(["portrait", "sarah", "7", str(tmp_path / "y.svg")]) == 0
    assert [_query_of(r)["_path"] for r in seen] == ["/api/portrait"]


def test_the_door_passes_a_booking_and_the_index_left_unset(monkeypatch, tmp_path):
    """source: invariant the card's portrait argv carries the booking and the unset index through the door"""
    from xlii import instrument_run as ir
    from xlii.plugin import Plugin
    from xlii.plugin_manifest import parse_manifest

    m = parse_manifest(Plugin(id="mugshots").read_raw())
    seen: dict = {}

    def spy(argv, **kw):
        seen["argv"] = argv
        raise OSError("spy")

    monkeypatch.setattr(ir.subprocess, "run", spy)
    code, _b, err = ir.run_instrument_action(m, m.get_action("portrait"),
                                             {"name": "sarah", "booking": "SAR-0008-3152", "output": str(tmp_path / "f.png")})
    assert code == 1 and err.endswith("spy")
    argv = seen["argv"]
    assert argv[argv.index("portrait") + 1: argv.index("portrait") + 3] == ["sarah", "-1"]
    assert argv[argv.index("--booking") + 1] == "SAR-0008-3152"


# --- a lineup of five ---------------------------------------------------------------------


def _sheet_svg(prefix: str = "SAR", faces: int = 100) -> bytes:
    """A contact sheet shaped like the live one: a header, then one translated
    cell per face in booking order (a 200 x 200 face and its caption)."""
    cells = "".join(
        f'<g transform="translate({(i % 10) * 200},{112 + (i // 10) * 240})">'
        f'<svg viewBox="0 0 200 200" width="200" height="200"><rect width="200" height="200" fill="#{i:06x}"/></svg>'
        f'<text x="8" y="219" font-size="14">{prefix}-{i + 1:04d}-{1000 + i}  FACE{i + 1}</text></g>'
        for i in range(faces))
    return mg.clean_svg((
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 2000 2512" width="2000" height="2512">'
        '<rect width="2000" height="2512" fill="#111113"/>'
        '<text x="24" y="86" font-size="78">BOT MUGSHOTS</text>'
        '<text x="1976" y="84" text-anchor="end" font-size="22">ROLL SARAH · 100 HEADSHOTS</text>'
        '<line x1="0" y1="104" x2="2000" y2="104"/>' + cells + "</svg>").encode())


def test_bookings_read_as_a_lineup_a_range_or_the_whole_roll():
    """source: owner 2026-10-11 "we could "lineups".. 5 at a time. recommend them" """
    assert [n for n, _ in mg.parse_bookings("8,14,27,41,63")] == [8, 14, 27, 41, 63]
    assert [n for n, _ in mg.parse_bookings("1-5")] == [1, 2, 3, 4, 5]
    assert [n for n, _ in mg.parse_bookings("SAR-0008-3152, #14, no. 3")] == [8, 14, 3]
    assert [n for n, _ in mg.parse_bookings("8, 8, 7-9")] == [8, 7, 9]           # each face once, in the order said
    assert len(mg.parse_bookings("1-100")) == 100
    for bad, why in (("0", "1 to 100"), ("101", "1 to 100"), ("10-5", "low to high"), ("", "at least one"),
                     ("eight", "read like")):
        with pytest.raises(Refusal, match=why):
            mg.parse_bookings(bad)
    assert mg._ranges([8, 14, 15, 16, 41]) == "8,14-16,41" and mg._ranges(list(range(1, 101))) == "1-100"


def test_a_lineup_cuts_the_picked_faces_into_their_own_grid():
    """source: owner 2026-10-11 "we could "lineups".. 5 at a time. recommend them" """
    import xml.etree.ElementTree as ET

    ns = f"{{{mg.SVG_NS}}}"
    cut = ET.fromstring(mg.lineup_sheet(_sheet_svg(), mg.parse_bookings("8,14,27,41,63"), 5))
    assert cut.get("viewBox") == "0 0 1000 352" and cut.get("width") == "1000"      # one row of five
    cells = [k for k in cut if k.tag == f"{ns}g"]
    captions = ["".join(t.text for t in c.iter(f"{ns}text")) for c in cells]
    assert [c.split("  ")[0] for c in captions] == ["SAR-0008-1007", "SAR-0014-1013", "SAR-0027-1026",
                                                    "SAR-0041-1040", "SAR-0063-1062"]
    assert [c.get("transform") for c in cells] == [f"translate({x},112)" for x in (0, 200, 400, 600, 800)]
    texts = {t.text: t for t in cut if t.tag == f"{ns}text"}
    assert texts["ROLL SARAH · 5 OF 100"].get("x") == "976"                     # the roll line, fitted and counted
    assert texts["BOT MUGSHOTS"].get("font-size") == "50"                       # the title, sized to the row
    assert next(r for r in cut if r.tag == f"{ns}rect").get("width") == "1000"
    # ten in two rows of five; the whole roll keeps its ten across
    ten = ET.fromstring(mg.lineup_sheet(_sheet_svg(), mg.parse_bookings("1-10"), 5))
    assert ten.get("viewBox") == "0 0 1000 592"
    whole = ET.fromstring(mg.lineup_sheet(_sheet_svg(), mg.parse_bookings("1-100"), 10))
    assert whole.get("viewBox") == "0 0 2000 2512"


def test_a_lineup_refuses_a_booking_that_is_not_on_the_sheet():
    """source: invariant a lineup draws only faces whose booking is on the served sheet"""
    with pytest.raises(Refusal, match="no booking SAR-0008-9999 on this sheet .face 8 is SAR-0008-1007"):
        mg.lineup_sheet(_sheet_svg(), mg.parse_bookings("SAR-0008-9999"), 5)
    with pytest.raises(Refusal, match="its faces are SAR-"):
        mg.lineup_sheet(_sheet_svg(), mg.parse_bookings("ANI-0008"), 5)
    with pytest.raises(Refusal, match="has 99 faces, not 100"):
        mg.lineup_sheet(_sheet_svg(faces=99), mg.parse_bookings("8"), 5)


def test_sheet_draws_the_recommended_five_and_says_them_back(monkeypatch, tmp_path, capsys):
    """source: owner 2026-10-11 "we could "lineups".. 5 at a time. recommend them" """
    seen: list = []
    _serve(monkeypatch, _sheet_svg(), seen=seen)
    dest = tmp_path / "five.svg"
    assert mg.main(["sheet", "sarah", str(dest), "--bookings", "8,14,15,16,41"]) == 0
    out = capsys.readouterr().out.strip()
    assert "bookings=8,14-16,41 (5 of 100;" in out and "portrait booking=<it>" in out
    assert _query_of(seen[0])["_path"] == "/api/lineup.svg"
    assert dest.read_bytes().count(b"<svg ") == 1 + 5
    assert mg.main(["sheet", "sarah", str(tmp_path / "x.svg"), "--cols", "11"]) == 1
    assert "cols is 1 to 10" in capsys.readouterr().err


def test_a_drawn_picture_says_it_is_not_shown_until_sent(monkeypatch, tmp_path, capsys):
    """source: owner 2026-10-11 "the second row or 'lineup' of agents didnt show up" (Iris said it was in the chat after two sheet calls and no send_file)"""
    _serve(monkeypatch, _sheet_svg())
    dest = tmp_path / "sarah-five-2.svg"
    assert mg.main(["sheet", "sarah", str(dest), "--bookings", "9,12,56,85,97"]) == 0
    assert capsys.readouterr().out.strip().endswith(f"; not shown yet — send_file {dest} puts it in the chat")
    _serve(monkeypatch, FIXTURE.read_bytes())
    face = tmp_path / "sarah.svg"
    assert mg.main(["portrait", "sarah", "7", str(face)]) == 0
    assert f"; not shown yet — send_file {face} puts it in the chat" in capsys.readouterr().out


def test_iris_sends_every_picture_before_she_says_it_is_shown():
    """source: owner 2026-10-11 "the second row or 'lineup' of agents didnt show up" (Iris said it was in the chat after two sheet calls and no send_file)"""
    role = STOCK_SEATS["iris"].role
    for phrase in ("A picture is in the chat only once send_file has delivered it",
                   "never say it is in the chat before that returned", "each new sheet gets a new name"):
        assert phrase in role, phrase


_DJ = [{"i": 35, "booking": "DJ-0036-8435", "nickname": "Dial Tone"},
       {"i": 31, "booking": "DJ-0032-5649", "nickname": "Pliers"}]


@pytest.mark.parametrize("said", ["36", "#36", "DJ-0036", "dj-0036", "DJ-0036-8435"])
def test_a_short_names_bookings_are_found(said):
    """source: owner 2026-10-11 "36 dial tone it is" (DJ's bookings read DJ-0036-8435 and booking 36 matched nothing)"""
    assert mg.find_booking(_DJ, said, "bots")["nickname"] == "Dial Tone"


def test_a_short_names_lineup_cuts_by_its_own_prefix():
    """source: owner 2026-10-11 "36 dial tone it is" (DJ's bookings read DJ-0036-8435 and booking 36 matched nothing)"""
    import xml.etree.ElementTree as ET

    cut = ET.fromstring(mg.lineup_sheet(_sheet_svg(prefix="DJ"), mg.parse_bookings("DJ-0036-1035, 32"), 5))
    assert len([k for k in cut if k.tag.endswith("}g")]) == 2
    with pytest.raises(Refusal, match="its faces are DJ-"):
        mg.lineup_sheet(_sheet_svg(prefix="DJ"), mg.parse_bookings("SAR-0036"), 5)
    with pytest.raises(Refusal, match="no booking SAR-0036"):
        mg.find_booking(_DJ, "SAR-0036", "bots")


def test_a_portrait_line_names_the_propose_look_step(monkeypatch, tmp_path, capsys):
    """source: owner 2026-10-11 screenshot — Iris said "The icon line is on the tape" and no look line was proposed"""
    _serve(monkeypatch, FIXTURE.read_bytes())
    face = tmp_path / "dj-dial-tone.svg"
    assert mg.main(["portrait", "dj", "35", str(face)]) == 0
    out = capsys.readouterr().out.strip()
    assert out.endswith(f"; propose_look(seat, role, path={face}) puts its look line on the tape")
    role = STOCK_SEATS["iris"].role
    for phrase in ("The look line is on the tape only once propose_look answered", "never write a /seat look line yourself",
                   "give it whole — path and all"):
        assert phrase in role, phrase
