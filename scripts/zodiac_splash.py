#!/usr/bin/env python3
"""Draw the edge build's zodiac splash (owner, 2026-11-08).

"use the xlii one.. then the two zodiac references.. and have cloudflare do
that" — then "one image, two text references of the two zodiacs". The XLII
mark (``xlii/face_assets/img/brand/xlii-mark.png``) is the one reference
picture; the build's Western sign and Chinese animal (``xlii.version_sign`` /
``version_animal`` of its stamp) go into ``scripts/zodiac_splash_prompt.txt``;
FLUX.2 [klein] 4B on Cloudflare Workers AI (Apache 2.0, free tier) draws it
through xlii's own ``hosted-image`` script. The picture lands in the shipped
splash folder as ``zodiac-<sign>-<animal>.webp`` — the face's rotation takes it
from there (``xlii/serve_face/splash.py``).

* Idempotent: a sign and animal already drawn is not drawn again.
* One shipped: an older ``zodiac-*`` picture in the folder is removed.
* Fail-soft: no Cloudflare token, the vendor down, a refusal — it says why and
  exits 0, so a release never waits on art (``--strict`` exits 1 instead).

The edge workflow (scripts/edge_workflow.yml) runs it after the mint, with the
token and account id as repository secrets (CLOUDFLARE_API_TOKEN,
CLOUDFLARE_ACCOUNT_ID — a token with Workers AI only).

    python scripts/zodiac_splash.py [--version V] [--dry-run] [--strict]
"""

from __future__ import annotations

import argparse
import io
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "xlii" / "face_assets" / "img" / "brand" / "xlii-mark.png"
PROMPT = ROOT / "scripts" / "zodiac_splash_prompt.txt"
OUT_DIR = ROOT / "xlii" / "face_assets" / "img" / "splash"
WIDTH, HEIGHT = 768, 1152          # the curtain's 2:3 portrait, as the stock pictures were
STEPS = 4                          # FLUX.2 klein is distilled: a few steps


def zodiac(version: str) -> tuple[str, str] | None:
    sys.path.insert(0, str(ROOT))
    import xlii

    sign, animal = xlii.version_sign(version), xlii.version_animal(version)
    return (sign, animal) if sign and animal else None


def splash_name(sign: str, animal: str) -> str:
    return f"zodiac-{sign}-{animal}.webp"


def build_prompt(sign: str, animal: str, template: Path = PROMPT) -> str:
    text = " ".join(template.read_text(encoding="utf-8").split())
    return text.format(sign=sign.capitalize(), animal=animal.capitalize())


def current_version() -> str:
    sys.path.insert(0, str(ROOT))
    import xlii

    return xlii.__version__


def draw(prompt: str, dest: Path, *, reference: Path = REFERENCE) -> tuple[bool, str]:
    """Run the hosted-image script into a temp PNG, write *dest* as WebP.
    ``(ok, what happened)``."""
    from xlii.instrument_scripts import hosted_ai

    with tempfile.TemporaryDirectory(prefix="xlii-zodiac-") as tmp:
        png = Path(tmp) / "splash.png"
        out, err = io.StringIO(), io.StringIO()
        from contextlib import redirect_stderr, redirect_stdout

        with redirect_stdout(out), redirect_stderr(err):
            code = hosted_ai.main(["image", "--provider", "cloudflare", f"--reference={reference}",
                                   f"--prompt={prompt}", "--output", str(png),
                                   "--width", str(WIDTH), "--height", str(HEIGHT), "--steps", str(STEPS)])
        said = " ".join((out.getvalue() + " " + err.getvalue()).split())[:400]
        if code != 0 or not png.is_file():
            return False, said or f"the image script exited {code}"
        from PIL import Image

        dest.parent.mkdir(parents=True, exist_ok=True)
        Image.open(png).convert("RGB").save(dest, format="WEBP", quality=85, method=6)
    return True, said


def run(version: str, *, out_dir: Path = OUT_DIR, dry_run: bool = False,
        drawer=draw) -> tuple[int, str, Path | None]:
    """``(exit code, one line, the picture or None)`` — 0 for drawn, already
    there, or skipped; 1 only for a failure (the caller decides strictness)."""
    pair = zodiac(version)
    if pair is None:
        return 0, f"zodiac splash: {version!r} carries no YYDDD stamp — nothing drawn", None
    sign, animal = pair
    dest = out_dir / splash_name(sign, animal)
    prompt = build_prompt(sign, animal)
    if dry_run:
        return 0, f"zodiac splash (dry run): {dest.name}\n{prompt}", None
    if dest.is_file():
        return 0, f"zodiac splash: {dest.name} is already drawn", dest
    ok, said = drawer(prompt, dest)
    if not ok:
        return 1, f"zodiac splash: not drawn — {said}", None
    for old in out_dir.glob("zodiac-*"):
        if old != dest:
            old.unlink()                       # one shipped: the build's own sign
    return 0, f"zodiac splash: drew {dest.name} ({sign} · year of the {animal})", dest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--version", default="", help="the build's version (default: xlii.__version__)")
    ap.add_argument("--dry-run", action="store_true", help="print the name and the prompt; draw nothing")
    ap.add_argument("--strict", action="store_true", help="exit 1 when the picture is not drawn")
    args = ap.parse_args(argv)
    code, line, picture = run(args.version or current_version(), dry_run=args.dry_run)
    print(line)
    gh = os.environ.get("GITHUB_OUTPUT")
    if gh and picture is not None:
        with open(gh, "a", encoding="utf-8") as fh:
            fh.write(f"splash={picture.relative_to(ROOT)}\n")
    return code if args.strict else 0


if __name__ == "__main__":
    raise SystemExit(main())
