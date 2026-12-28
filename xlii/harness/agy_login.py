"""The Google login the ``agy`` CLI would run on — and xlii's refusal of a personal one.

speak-easy #18 (2026-11-25): §6 of Google's Antigravity Additional Terms makes
"using third party software, tools, or services to access the Service" a
breach, and Google suspends the account's Antigravity / Gemini CLI access for
it. A consumer plan (a personal Google account on Free, AI Pro or Ultra) driven
by xlii is the case the terms address. Every xlii door that runs the ``agy``
binary — the ACP bridge (:mod:`xlii.agy_acp`) and ``agy -p``
(:mod:`xlii.harness.agy`) — runs on agy's own saved login, because xlii hands it
no key. So xlii refuses the agy CLI unless that login is known to be something
other than a consumer one.

The route that stays open is the in-process SDK driver (``agy_driver: sdk``,
:mod:`xlii.harness.agy_sdk`). It talks to the Gemini API on an API key and never
reads agy's login.

The login is read from the CLI's own token file,
``~/.gemini/antigravity-cli/antigravity-oauth-token``: its ``auth_method``
field, ``consumer`` on a personal sign-in (read on the desk, agy 1.5.14,
2026-11-25). A missing file, or one xlii cannot read, is refused too. In that
case xlii cannot tell which login agy would use, and it does not find out by
running agy.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Optional

TOKEN_NAME = "antigravity-oauth-token"
CONSUMER = "consumer"

TERMS = ("Google's Antigravity terms (§6) bar driving a personal Google login "
         "from another tool, and Google suspends the account for it")
ROUTE = ('run agy on a Gemini API key instead: "agy_driver": "sdk" in config.json, '
         "the key stored with xlii auth set gig GEMINI_API_KEY")
# The setup line wherever agy is named (detect.py's spec, agy.available()).
AUTH_HINT = ('"agy_driver": "sdk" + a Gemini API key (xlii auth set gig GEMINI_API_KEY); '
             "agy on a personal Google login is refused")
# A router lane's or an onboarding line's short form of cli_refusal.
LANE_LINE = ('refused on a personal Google login (Antigravity terms §6); needs "agy_driver": "sdk" '
             "+ a Gemini API key (xlii auth set gig GEMINI_API_KEY)")


def token_path() -> Path:
    """Where the agy CLI keeps its sign-in."""
    from xlii.project_paths import antigravity_cli_dir

    return antigravity_cli_dir() / TOKEN_NAME


def login_method(path: Optional[Path] = None) -> str:
    """The token file's ``auth_method``, lower-cased. '' when there is no file
    or it cannot be read."""
    p = token_path() if path is None else path
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    value = data.get("auth_method") if isinstance(data, dict) else None
    return str(value).strip().lower() if isinstance(value, str) else ""


def cli_refusal(path: Optional[Path] = None) -> str:
    """Why xlii will not run the agy CLI here. '' when agy's saved login is
    known and is not a consumer one."""
    method = login_method(path)
    if method and method != CONSUMER:
        return ""
    if method == CONSUMER:
        why = "agy's saved login is a personal Google account (auth_method consumer)"
    else:
        why = "xlii cannot tell which Google login agy would use (no readable agy sign-in file)"
    return f"agy CLI refused: {why}. {TERMS}. To use agy, {ROUTE}."


def sdk_ready() -> str:
    """Why the SDK driver would not run a session ('' when it would): the knob,
    the SDK installed, a key stored. A DARK house is left out: that is a
    pause, not a reason to drop the lane."""
    from xlii.harness import agy_sdk

    if agy_sdk.driver_setting() != agy_sdk.DRIVER_SDK:
        return 'agy_driver is not "sdk"'
    try:
        found = importlib.util.find_spec(agy_sdk.SDK_MODULE) is not None
    except (ImportError, ValueError):
        found = False
    if not found:
        return f"{agy_sdk.SDK_DIST} is not installed"
    if not agy_sdk.gemini_key():
        return f"no Gemini API key ({agy_sdk.KEY_HINT})"
    return ""


def lane_refusal(path: Optional[Path] = None) -> str:
    """Why agy cannot be a lane or an offered harness here. '' when the SDK
    driver would run it, or when the CLI's login is a non-consumer one."""
    if not sdk_ready():
        return ""
    return cli_refusal(path)
