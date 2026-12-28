"""The sketchbook (proposals/instruments.md P5.1): the ``magick`` card's
``draw`` for Iris — an ImageMagick 7 recipe checked token by token before
anything runs, then run under ImageMagick's own security policy, one new
picture out. CI has no ImageMagick 7: the checker and the door's refusals run
everywhere; the real draws and the policy wall skip without ``magick``."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image

import xlii.plugin as plugin_mod
from xlii import instruments as ins
from xlii.instrument_scripts import Refusal
from xlii.instrument_scripts import magick_draw as md
from xlii.stock_seats import STOCK_SEATS

# The owner's recipe (2026-10-12), as pasted, without the leading magick and the output.
OWNER_RECIPE = r"""-size 320x90 canvas:none -stroke snow4 -size 1x90 -tile gradient:white-snow4 \
  -draw 'roundrectangle 16, 5, 304, 85 20,40' +tile -fill snow \
  -draw 'roundrectangle 264, 5, 304, 85  20,40' \
  -tile gradient:chartreuse-green -draw 'roundrectangle 16, 5, 180, 85 20,40' \
  -tile gradient:chartreuse1-chartreuse3 \
  -draw 'roundrectangle 140, 5, 180, 85 20,40' +tile -fill none \
  -draw 'roundrectangle 264, 5, 304, 85 20,40' -strokewidth 2 \
  -draw 'roundrectangle 16, 5, 304, 85 20,40' \( +clone -background snow4 \
  -shadow 80x3+3+3 \) +swap -background none -layers merge \
  \( +size -pointsize 90 -strokewidth 1 -fill red label:'50 %' \
  -trim +repage \( +clone -background firebrick3 -shadow 80x3+3+3 \) \
  +swap -background none -layers merge \) -insert 0 -gravity center \
  -append -background white -gravity center -extent 320x200"""


def _magick7() -> str:
    exe = shutil.which("magick")
    if not exe:
        return ""
    try:
        out = subprocess.run([exe, "-version"], capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return exe if "ImageMagick 7" in out else ""


MAGICK7 = _magick7()
needs_magick7 = pytest.mark.skipif(not MAGICK7, reason="ImageMagick 7's magick is not on PATH")


def _png(path: Path, size=(40, 30), color=(0, 0, 255)) -> bytes:
    Image.new("RGB", size, color).save(path, format="PNG")
    return path.read_bytes()


@pytest.fixture
def no_subprocess(monkeypatch):
    """Any program started is a failure: a refusal comes before ImageMagick runs."""
    started: list = []

    def _run(*a, **k):
        started.append(a)
        raise AssertionError(f"a program ran: {a}")

    monkeypatch.setattr(md.subprocess, "run", _run)
    monkeypatch.setattr(md.subprocess, "Popen", _run)
    return started


class _FakeMagick:
    """Stands in for ImageMagick 7 (``run_magick``): answers -version and
    -list policy (naming the policy file its env points at), refuses the
    must-fail probe by the security policy, and for a draw writes a 2x2 PNG
    to the last argument, recording the argv, the env and what the inputs held."""

    def __init__(self, version: str = "Version: ImageMagick 7.1.2-33 Q16-HDRI", lists_policy: bool = True,
                 policy_wins: bool = True):
        self.version, self.lists_policy, self.policy_wins = version, lists_policy, policy_wins
        self.draws: list[dict] = []
        self.probes: list[list[str]] = []

    def __call__(self, argv, *, env, cwd, timeout):
        if argv[1:] == ["-version"]:
            return subprocess.CompletedProcess(argv, 0, self.version + "\n", "")
        if argv[1:] == ["-list", "policy"]:
            said = f"Path: {env['MAGICK_CONFIGURE_PATH']}/policy.xml\n" if self.lists_policy else "Path: [built-in]\n"
            return subprocess.CompletedProcess(argv, 0, said, "")
        out = argv[-1].split(":", 1)[1]
        if any(str(t).endswith("/probe.png") for t in argv):
            self.probes.append(list(argv))
            if self.policy_wins:
                return subprocess.CompletedProcess(argv, 1, "", "magick: attempt to perform an operation not allowed "
                                                   "by the security policy `probe.png' @ error/blob.c/OpenBlob/3418.\n")
            Image.new("RGBA", (1, 1)).save(out, format="PNG")
            return subprocess.CompletedProcess(argv, 0, "", "")
        held = {}
        for tok in argv:
            m = re.match(r"^(PNG|JPEG|GIF|WEBP):(.*/in\d\.\w+)$", tok)
            if m:
                held[tok] = Path(m.group(2)).read_bytes()
        policy = Path(env["MAGICK_CONFIGURE_PATH"]) / "policy.xml"
        self.draws.append({"argv": list(argv), "env": dict(env), "cwd": cwd, "held": held,
                           "policy": policy.read_text()})
        Image.new("RGBA", (2, 2), (255, 0, 0, 255)).save(out, format=argv[-1].split(":", 1)[0])
        return subprocess.CompletedProcess(argv, 0, "", "")


@pytest.fixture
def fake_magick(monkeypatch):
    fake = _FakeMagick()
    monkeypatch.setattr(md, "find_magick", lambda: "/opt/im7/magick")
    monkeypatch.setattr(md, "run_magick", fake)
    return fake


# --- the checker --------------------------------------------------------------------------------


def test_the_owners_recipe_passes_the_checker_as_pasted():
    """source: spec proposals/instruments.md P5.1 (the owner's cylinder_shaded.png recipe, 2026-10-12)"""
    recipe = md.check_recipe(OWNER_RECIPE)
    assert recipe.tokens[:4] == ["-size", "320x90", "canvas:none", "-stroke"]
    assert recipe.tokens.count("(") == recipe.tokens.count(")") == 3       # \( … \) as a shell reads them
    assert "label:50 %" in recipe.tokens and recipe.tokens[-1] == "320x200"
    assert recipe.slots == {}
    assert md.check_recipe("magick " + OWNER_RECIPE).tokens == recipe.tokens    # a pasted leading magick is dropped


@pytest.mark.parametrize("recipe, why", [
    ("label:@/etc/passwd", "@name reads that file"),
    ("caption:@x", "@name reads that file"),
    ("text:/etc/passwd", "text: reads a file"),
    ("msl:x.msl", "msl: is ImageMagick's scripting language"),
    ("https://example.com/x.png", "a URL is never fetched"),
    ("url:http://example.com/x.png", "url: fetches from the network"),
    ("ephemeral:x.png", "ephemeral: reads a file"),
    ("|cmd", "runs a program"),
    ("-size 10x10 xc:red -write out2.png", "-write is refused — a second output"),
    ("-size 10x10 xc:red mpr:copy", "mpr: is a second, in-memory output"),
    ("x.png", "is a file name — the output goes in output="),
    ("/etc/passwd", "is a path"),
    ("~/.ssh/id_rsa", "is a path"),
    ("-size 9x9 xc:red -draw \"image over 0,0 0,0 /etc/passwd\"", "image reads a file"),
    ("-size 9x9 xc:red -draw 'text 0,0 \"@/etc/passwd\"'", "@name reads that file"),
    ("-size 9x9 label:'%[fx:u]'", "%[ is a percent escape"),
    ("-size 9x9 xc:red -annotate +1+1 '%[pixel:p]'", "%[ is a percent escape"),
    ("-size 9x9 label:'d=%d f=%f'", "%d is a percent escape"),
    ("-size 9x9 xc:red -draw \"text 5,20 'x %d'\"", "%d is a percent escape"),
    ("-size 9x9 xc:red -fx u", "-fx is refused — it is a language"),
    ("-script x.txt", "-script is refused"),
    ("-font /path/x.ttf label:hi", "never a path or a font file"),
    ("-size 9x9 xc:red -fill /tmp/a.png -draw 'point 1,1'", "takes a color"),
    ("xc:red -", "reads standard input"),
    ("-define png:x=1 xc:red", "-define is refused"),
    ("-size 9x9 xc:red -draw @shapes.mvg", "@name reads a file"),
    ("-size 9x9 xc:red -draw 'fill url(#p) circle 1,1 2,2'", "url(…)"),
    ("-size 9x9 xc:red -draw 'push clip-path a'", "graphic-context only"),
    ("-size 9x9 xc:red -layers composite", "not a layers method"),
    ("-size 9x9 xc:red -sparkle 3", "-sparkle is not an option the sketchbook takes"),
    ("svg:x.svg", "svg: reads an SVG file"),
    ("$1[0]", "not an option, a generator or $1..$3"),
    ("( xc:red", "opens 1 more ("),
])
def test_each_gate_refusal_comes_before_imagemagick_runs(recipe, why, tmp_path, capsys, no_subprocess):
    """source: spec proposals/instruments.md P5.1 gate (label:@/etc/passwd, text:, a URL, msl:, a second output refused before ImageMagick runs)"""
    dest = tmp_path / "out.png"
    assert md.main(["draw", str(dest), f"--recipe={recipe}"]) == 1
    err = capsys.readouterr().err
    assert why in err, err
    assert no_subprocess == [] and not dest.exists() and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("draw", [
    "point 1,1", "line 0,0 9,9", "rectangle 1,1 8,8", "roundrectangle 16, 5, 304, 85 20,40",
    "arc 0,0 9,9 0,90", "ellipse 5,5 4,3 0,360", "circle 5,5 5,9", "polyline 0,0 5,5 9,0",
    "polygon 0,0 5,5 9,0", "bezier 0,0 5,9 9,0", "path 'M 1,1 L 8,8 Z'", "color 1,1 floodfill",
    "alpha 1,1 reset", "text 2,8 '50 %'", "push graphic-context fill red circle 5,5 5,9 pop graphic-context",
    "fill rgb(10,20,30) stroke #ff0000 stroke-width 2 font-size 12 gravity center text 0,0 'ok'",
    "font DejaVu-Sans text 1,1 'a'", "affine 1,0,0,1,0,0 translate 2,2 rotate 15 scale 1,1 rectangle 0,0 2,2",
])
def test_the_draw_primitives_it_takes(draw):
    """source: spec proposals/instruments.md P5.1 (the -draw primitives Iris's sketchbook allows)"""
    assert md.check_draw(draw) == draw


def test_colors_generators_and_slots_are_placed_by_kind():
    """source: invariant every recipe token is an option argument a generator a parenthesis or exactly $1 $2 $3"""
    r = md.check_recipe("$1 ( $2 -flop ) +append -tile $3 -draw 'rectangle 0,0 4,4' "
                        "-size 9x9 xc:#ffcc00 gradient: radial-gradient:red-blue plasma:fractal pattern:checkerboard "
                        "caption:'hi there' -fill 'rgb(1,2,3)' -background none")
    assert r.slots == {0: "$1", 2: "$2", 7: "$3"} and r.used == {"$1", "$2", "$3"}
    assert md.check_recipe("-size 9x9 label:'$1'").slots == {}           # text that reads $1 is text, not a picture
    for bad, why in (("pattern:/etc/passwd", "named pattern"), ("gradient:red-blue-green", "one color or two"),
                     ("xc:red[10x10]", "takes a color"), ("-gravity up", "not a gravity")):
        with pytest.raises(Refusal, match=re.escape(why)):
            md.check_recipe(bad)


# --- the draw ------------------------------------------------------------------------------------


def test_the_named_pictures_are_the_only_files_the_recipe_reads(tmp_path, fake_magick, capsys):
    """source: spec proposals/instruments.md P5.1 (pictures come in only as input1..input3 named $1..$3)"""
    a, b = tmp_path / "a.png", tmp_path / "b.jpg"
    a_bytes = _png(a)
    Image.new("RGB", (8, 8)).save(b, format="JPEG")
    dest = tmp_path / "out.png"
    assert md.main(["draw", str(dest), "--recipe=$1 ( $2 -flop ) +append", "--input1", str(a), "--input2", str(b)]) == 0
    draw = fake_magick.draws[-1]
    work = Path(draw["cwd"])
    tokens = draw["argv"]
    assert f"PNG:{work}/in1.png" in tokens and f"JPEG:{work}/in2.jpg" in tokens      # a copy in the work folder, its format named
    assert "$1" not in tokens and "$2" not in tokens and str(a) not in tokens        # the owner's path never reaches the program
    assert draw["held"][f"PNG:{work}/in1.png"] == a_bytes
    assert tokens[-1] == f"PNG:{work}/out.png"                                        # the one output, appended by the script
    assert a.read_bytes() == a_bytes and not work.exists()                           # input untouched, work folder gone
    assert capsys.readouterr().out.strip() == (f"drew {dest} (2x2 px, {dest.stat().st_size} bytes); "
                                               f"not shown yet — send_file {dest} puts it in the chat")


def test_a_slot_with_no_picture_and_a_picture_that_is_not_one_are_refused(tmp_path, capsys, no_subprocess):
    """source: invariant a recipe slot reads only a named input that is a png jpeg gif or webp picture"""
    text = tmp_path / "notes.png"
    text.write_text("not a picture")
    assert md.main(["draw", str(tmp_path / "o.png"), "--recipe=$1 $2 +append", "--input1", str(text)]) == 1
    assert "the recipe names $2 but input2 is not given" in capsys.readouterr().err
    assert md.main(["draw", str(tmp_path / "o.png"), "--recipe=$1", "--input1", str(text)]) == 1
    assert "input1 is not a png, jpeg, gif or webp picture" in capsys.readouterr().err
    assert no_subprocess == []


def test_the_output_is_a_new_file_and_never_an_input(tmp_path, capsys, fake_magick):
    """source: owner 2026-10-11 "it never overwrites the orginal source file. its always a copy … ever. period." """
    a = tmp_path / "a.png"
    _png(a)
    taken = tmp_path / "taken.png"
    taken.write_bytes(b"mine")
    for dest, why in ((taken, "dest already exists, pick a new name"), (a, "never writes over the input"),
                      (tmp_path / "nope" / "o.png", "no such folder to write into"),
                      (tmp_path / "o.bmp", "output must end .png, .jpg, .webp or .gif")):
        assert md.main(["draw", str(dest), "--recipe=$1 -flop", "--input1", str(a)]) == 1
        assert why in capsys.readouterr().err
    assert taken.read_bytes() == b"mine" and fake_magick.draws == []
    assert md.main(["draw", str(tmp_path / "o.webp"), "--recipe=-size 2x2 xc:red"]) == 0
    assert (tmp_path / "o.webp").read_bytes()[8:12] == b"WEBP"


def test_imagemagick_runs_under_the_sketchbooks_policy_and_nothing_of_the_callers(tmp_path, monkeypatch, fake_magick):
    """source: spec proposals/instruments.md P5.1 (run under ImageMagick's own security policy, no delegate, one new output)"""
    monkeypatch.setenv("MAGICK_CONFIGURE_PATH", "/home/someone/open-policy")
    monkeypatch.setenv("MAGICK_MEMORY_LIMIT", "64GiB")
    monkeypatch.setenv("XAI_API_KEY", "xai-not-for-imagemagick")
    assert md.main(["draw", str(tmp_path / "o.png"), "--recipe=-size 2x2 xc:red"]) == 0
    draw = fake_magick.draws[-1]
    env, work = draw["env"], Path(draw["cwd"])
    assert env["MAGICK_CONFIGURE_PATH"] == str(work.parent / "policy") and "MAGICK_MEMORY_LIMIT" not in env
    assert "XAI_API_KEY" not in env and env["HOME"] == str(work.parent / "home")
    assert draw["argv"][1:3] == ["-limit", "memory"] and ["-limit", "time", "30"] == draw["argv"][
        draw["argv"].index("time") - 1:draw["argv"].index("time") + 2]
    policy = draw["policy"]
    assert f'pattern="{work}/*"' in policy and md.WORK_MARK not in policy.split("<policymap>", 1)[1]


@pytest.mark.parametrize("version, lists, why", [
    ("Version: ImageMagick 6.9.12-98 Q16", True, "is not ImageMagick 7"),
    ("GraphicsMagick 1.4 snapshot", True, "is not ImageMagick 7"),
    ("Version: ImageMagick 7.1.2-33", False, "did not load the sketchbook's security policy"),
])
def test_no_draw_without_imagemagick_7_and_its_policy_loaded(version, lists, why, tmp_path, monkeypatch, capsys):
    """source: spec proposals/instruments.md P5.1 (run under ImageMagick's own security policy)"""
    fake = _FakeMagick(version=version, lists_policy=lists)
    monkeypatch.setattr(md, "find_magick", lambda: "/opt/im/magick")
    monkeypatch.setattr(md, "run_magick", fake)
    assert md.main(["draw", str(tmp_path / "o.png"), "--recipe=-size 2x2 xc:red"]) == 1
    assert why in capsys.readouterr().err and fake.draws == [] and not (tmp_path / "o.png").exists()


def test_a_box_with_only_convert_is_refused_by_name(tmp_path, monkeypatch, capsys):
    """source: live 2026-10-12 this desk's /usr/bin/convert is GraphicsMagick's wrapper, which cannot run the recipe's stacks"""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    conv = bin_dir / "convert"
    conv.write_text("#!/bin/sh\nexit 0\n")
    conv.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir))
    assert md.main(["draw", str(tmp_path / "o.png"), "--recipe=-size 2x2 xc:red"]) == 1
    err = capsys.readouterr().err
    assert "ImageMagick 7's magick" in err and f"{conv} is ImageMagick 6 or GraphicsMagick" in err
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    assert md.main(["draw", str(tmp_path / "o.png"), "--recipe=-size 2x2 xc:red"]) == 1
    assert "install ImageMagick 7" in capsys.readouterr().err


def test_the_shipped_policy_denies_first_and_opens_only_the_work_folder(tmp_path):
    """source: spec proposals/instruments.md P5.1 (no delegate, no file read but the named pictures, no URL, no @file)"""
    import xml.etree.ElementTree as ET

    rows = [(p.get("domain"), p.get("rights"), p.get("pattern"), p.get("name"), p.get("value"))
            for p in ET.parse(md.POLICY_FILE).getroot()]
    assert ("delegate", "none", "*", None, None) in rows
    coders = [r for r in rows if r[0] == "coder"]
    assert coders[0][1:3] == ("none", "*") and all(r[1] != "none" for r in coders[1:])
    assert {"PNG", "JPEG", "WEBP", "GIF"} == set(coders[-1][2].strip("{}").split(","))
    assert "TEXT" not in "".join(r[2] for r in coders) and "MSL" not in "".join(r[2] for r in coders)
    paths = [r for r in rows if r[0] == "path"]
    assert paths == [("path", "none", "*", None, None), ("path", "read|write", "XLII_WORK/*", None, None),
                     ("path", "none", "@*", None, None)]                      # the last match decides: @file stays shut
    limits = {r[3]: r[4] for r in rows if r[0] == "resource"}
    assert limits["width"] == limits["height"] == "8192" and limits["time"] == "30" and limits["disk"] == "1GiB"
    work = tmp_path / "work"
    work.mkdir()
    written = md.write_policy(tmp_path, work).read_text()
    assert f'pattern="{work.resolve()}/*"' in written
    odd = tmp_path / "a*b"
    odd.mkdir()
    with pytest.raises(Refusal, match="characters the policy pattern cannot hold"):
        md.write_policy(tmp_path, odd)
    pyproject = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text()
    assert '"xlii.instrument_scripts" = ["*.xml"]' in pyproject                 # shipped in the wheel


# --- with ImageMagick 7 on the box -----------------------------------------------------------------


@needs_magick7
def test_gate_the_owners_recipe_draws_cylinder_shaded(tmp_path, capsys):
    """source: spec proposals/instruments.md P5.1 gate (the owner's cylinder_shaded.png recipe draws)"""
    dest = tmp_path / "cylinder_shaded.png"
    assert md.main(["draw", str(dest), f"--recipe={OWNER_RECIPE}"]) == 0, capsys.readouterr().err
    with Image.open(dest) as img:
        assert img.format == "PNG" and img.size == (320, 200)
    assert capsys.readouterr().out.startswith(f"drew {dest} (320x200 px, {dest.stat().st_size} bytes)")


@needs_magick7
def test_the_policy_wall_alone_refuses_what_the_checker_would(tmp_path):
    """source: live 2026-10-12 ImageMagick 7.1.2-33 AppImage honours MAGICK_CONFIGURE_PATH; the last matching policy decides"""
    work, config, home = tmp_path / "work", tmp_path / "policy", tmp_path / "home"
    for d in (work, config, home):
        d.mkdir()
    policy = md.write_policy(config, work)
    env = md.magick_env(config, work, home)
    md.policy_holds(MAGICK7, env, work, policy)                                # it lists our file as loaded
    md.policy_wins(MAGICK7, env, work, tmp_path / "probe.png")                 # and it decides: the probe is refused
    assert not (tmp_path / "probe.png").exists()
    outside = tmp_path / "outside.png"
    _png(outside)

    def run(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run([MAGICK7, *args], capture_output=True, text=True, timeout=60, env=env, cwd=str(work))

    for source in ("label:@/etc/passwd", "text:/etc/passwd", "msl:/etc/passwd", "https://example.com/x.png",
                   str(outside), f"label:@{outside}"):
        out = work / "o.png"
        cp = run("-size", "60x20", source, f"PNG:{out}")
        assert cp.returncode != 0 and not (out.exists() and out.stat().st_size), source
        assert "not allowed by the security policy" in cp.stderr or "no decode delegate" in cp.stderr, (source, cp.stderr)
    cp = run("-size", "9x9", "xc:red", f"PNG:{tmp_path / 'beside.png'}")         # a write outside the work folder
    assert cp.returncode != 0 and "security policy" in cp.stderr
    cp = run("-size", "9x9", "xc:red", "-draw", f"image over 0,0 0,0 '{outside}'", f"PNG:{work / 'd.png'}")
    assert cp.returncode != 0 and "security policy" in cp.stderr
    cp = run("-size", "60x20", "label:50 %", f"PNG:{work / 'ok.png'}")          # and inside it, a draw still draws
    assert cp.returncode == 0 and (work / "ok.png").stat().st_size > 0


@needs_magick7
def test_a_named_picture_is_read_and_the_output_is_its_own_new_file(tmp_path, capsys):
    """source: spec proposals/instruments.md P5.1 (pictures come in only as input1..input3 named $1..$3)"""
    a = tmp_path / "a.png"
    a_bytes = _png(a, size=(40, 30))
    dest = tmp_path / "pair.png"
    assert md.main(["draw", str(dest), "--recipe=$1 ( $1 -flop ) +append", "--input1", str(a)]) == 0, capsys.readouterr().err
    with Image.open(dest) as img:
        assert img.size == (80, 30)
    assert a.read_bytes() == a_bytes
    assert md.main(["draw", str(tmp_path / "big.png"), "--recipe=-size 9000x10 xc:red"]) == 1
    assert "exceeds limit" in capsys.readouterr().err and not (tmp_path / "big.png").exists()


# --- the card and the seat ------------------------------------------------------------------------


def test_the_card_passes_the_lint_and_plays_the_shipped_script():
    """source: spec proposals/instruments.md P5.1 (magick draw for Iris)"""
    findings = {f.plugin_id: f.problems for f in plugin_mod.lint_plugins() if f.origin == "stock"}
    assert findings["magick"] == []
    stock = {pid: (meta, man) for pid, meta, man, origin in ins.instrument_cards() if origin == "stock"}
    meta, man = stock["magick"]
    assert meta["probe"] == {"binary": "magick"}                     # ImageMagick 7 only: never binds convert
    assert man.is_instrument and man.transport["kind"] == "argv" and man.action_ids == ["draw"]
    a = man.get_action("draw")
    assert a.argv[:5] == ["${XLII_PYTHON}", "-m", "xlii.instrument_scripts.magick_draw", "draw", "${output}"]
    assert a.params["output"].kind == "dest" and a.params["recipe"].required
    assert all(a.params[f"input{n}"].kind == "file" and a.params[f"input{n}"].default == "" for n in (1, 2, 3))
    assert a.risk == "act" and a.timeout >= md.MAGICK_TIMEOUT


def test_the_door_refuses_a_label_file_read_on_any_box(tmp_path):
    """source: spec proposals/instruments.md P5.1 gate (label:@/etc/passwd refused before ImageMagick runs)"""
    from xlii.instrument_run import run_instrument_action

    stock = {pid: man for pid, _meta, man, origin in ins.instrument_cards() if origin == "stock"}
    man = stock["magick"]
    code, body, err = run_instrument_action(man, man.get_action("draw"),
                                            {"recipe": "-size 90x20 label:@/etc/passwd", "output": "o.png"},
                                            desk=str(tmp_path))
    assert code == 1 and "@name reads that file" in err and not (tmp_path / "o.png").exists()


def test_iris_holds_the_sketchbook_and_her_charter_names_it():
    """source: spec proposals/instruments.md P5.1 (Iris's row: magick draw, the sketchbook)"""
    iris = STOCK_SEATS["iris"]
    assert "plugins: [gimp, pillow, pypdf, mugshots, magick, grok-video, gemini-video, gemini-image, muse-image, mediainfo, exiftool]" in iris.persona_md
    for phrase in ("SKETCHBOOK.", "plugin_call magick draw", "without magick and without the output",
                   "input1..input3", "$1..$3", ".xlii/agents/iris/sketches/", "send_file",
                   "only once send_file delivered it"):
        assert phrase in iris.role, phrase


def test_the_scripts_own_env_never_carries_the_callers_magick_settings(monkeypatch):
    """source: invariant the sketchbook's ImageMagick env holds no MAGICK_ setting but its own policy folder and temp folder"""
    monkeypatch.setenv("MAGICK_THREAD_LIMIT", "64")
    env = md.magick_env(Path("/c"), Path("/w"), Path("/h"))
    assert {k for k in env if k.startswith("MAGICK_")} == {"MAGICK_CONFIGURE_PATH", "MAGICK_TEMPORARY_PATH"}


@pytest.mark.parametrize("text, escape", [
    ("d=%d f=%f", "%d"), ("%i", "%i"), ("out %o", "%o"), ("%[w]", "%["), ("%%%f", "%f"), ("50 %w", "%w"),
])
def test_a_percent_escape_in_any_text_is_refused(text, escape):
    """source: spec proposals/instruments.md P5.1 review 2026-10-12 (%f drew "white"; with an input %d/%f/%i/%o draw the work path)"""
    assert md.percent_escape(text) == escape
    quoted = text.replace("'", "")
    for recipe in (f"-size 90x20 label:'{quoted}'", f"-size 90x20 caption:'{quoted}'",
                   f"-size 9x9 xc:red -annotate +1+1 '{quoted}'", f"-size 9x9 xc:red -draw \"text 1,8 '{quoted}'\""):
        with pytest.raises(Refusal, match="is a percent escape"):
            md.check_recipe(recipe)


@pytest.mark.parametrize("text", ["50 %", "50%", "100%!", "%5 off", "%%", "a %% b", "% done", "x%"])
def test_a_plain_percent_still_passes(text):
    """source: spec proposals/instruments.md P5.1 review 2026-10-12 (a % before a space, a digit or the end, and %%, pass)"""
    assert md.percent_escape(text) == ""
    assert md.check_recipe(f"-size 90x20 label:'{text}' -annotate +1+1 '{text}' -draw \"text 1,8 '{text}'\"")
    assert md.check_recipe(OWNER_RECIPE).tokens.count("label:50 %") == 1


def test_a_policy_that_is_listed_but_does_not_decide_draws_nothing(tmp_path, monkeypatch, capsys):
    """source: spec proposals/instruments.md P5.1 review 2026-10-12 (prove the policy wins, not just that it was listed)"""
    fake = _FakeMagick(policy_wins=False)
    monkeypatch.setattr(md, "find_magick", lambda: "/opt/im7/magick")
    monkeypatch.setattr(md, "run_magick", fake)
    dest = tmp_path / "o.png"
    assert md.main(["draw", str(dest), "--recipe=-size 2x2 xc:red"]) == 1
    assert "the sketchbook's policy did not hold — nothing drawn" in capsys.readouterr().err
    assert fake.draws == [] and not dest.exists()
    probe = fake.probes[-1]
    src = next(t for t in probe if t.endswith("/probe.png")).split(":", 1)[1]
    work = Path(probe[-1].split(":", 1)[1]).parent
    assert Path(src).parent == work.parent                     # just outside the work folder, in the draw's own root
    good = _FakeMagick()
    monkeypatch.setattr(md, "run_magick", good)
    assert md.main(["draw", str(dest), "--recipe=-size 2x2 xc:red"]) == 0
    assert len(good.probes) == 1 and len(good.draws) == 1      # the probe runs before every draw


def test_a_magick_that_hangs_is_killed_with_its_whole_process_group(tmp_path):
    """source: spec proposals/instruments.md P5.1 review 2026-10-12 (start_new_session, killpg on timeout — the AppImage is two processes)"""
    import os
    import time

    pidfile = tmp_path / "child.pid"
    fake = tmp_path / "magick"
    fake.write_text(f"#!/bin/sh\nsleep 60 &\necho $! > {pidfile}\nwait\n")
    fake.chmod(0o755)
    started = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        md.run_magick([str(fake)], env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")}, cwd=tmp_path, timeout=1.0)
    assert time.monotonic() - started < 5
    child = int(pidfile.read_text())
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        pytest.fail(f"the grandchild {child} outlived the kill")


def test_a_draw_that_times_out_writes_nothing(tmp_path, monkeypatch, capsys):
    """source: spec proposals/instruments.md P5.1 review 2026-10-12 (on timeout: kill the group, wait, clean up)"""
    fake = _FakeMagick()

    def slow(argv, *, env, cwd, timeout):
        if argv[1:] in (["-version"], ["-list", "policy"]) or any(str(t).endswith("/probe.png") for t in argv):
            return fake(argv, env=env, cwd=cwd, timeout=timeout)
        seen.append(cwd)
        raise subprocess.TimeoutExpired(argv, timeout)

    seen: list = []
    monkeypatch.setattr(md, "find_magick", lambda: "/opt/im7/magick")
    monkeypatch.setattr(md, "run_magick", slow)
    dest = tmp_path / "o.png"
    assert md.main(["draw", str(dest), "--recipe=-size 2x2 xc:red"]) == 1
    assert "did not finish within" in capsys.readouterr().err
    assert not dest.exists() and seen and not Path(seen[0]).exists()       # the work folder is gone too
