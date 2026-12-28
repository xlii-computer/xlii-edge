"""A pack skin survives a relaunch (bug 2026-10-03).

The launch curtain (boot_dress) has the server write the saved skin onto
``<html data-skin>`` before any script runs. skins.js's boot then saw the
attribute already matching and returned before inserting the pack's
stylesheet, so pop / phosphor relaunched as the stock look under a ✓ in the
picker. Verified live in a sandboxed face with headless Chromium; CI has no
browser, so these pin the two pieces that broke.
"""

from __future__ import annotations

import re

from tests.test_face_assets import ASSETS


def test_the_no_op_path_still_loads_the_pack_stylesheet():
    """source: shape"""
    js = (ASSETS / "js/skins.js").read_text()
    start = js.index("export function applySkin(")
    body = js[start:js.index("\n}\n", start)]
    noop = body[body.index('persist === false && document.documentElement.getAttribute("data-skin") === skin'):]
    noop = noop[:noop.index("return skin;")]
    assert "_setPackStylesheet(skin);" in noop


def test_skins_module_is_imported_under_one_url():
    # Two query strings = two module instances: two boots, two sets of globals.
    """source: shape"""
    urls = set()
    for f in (ASSETS / "js").glob("*.js"):
        urls |= set(re.findall(r'["\'](\./skins\.js[^"\']*)["\']', f.read_text()))
    assert len(urls) == 1, urls
