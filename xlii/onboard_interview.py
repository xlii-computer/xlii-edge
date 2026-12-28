"""The onboarding interview (proposals/onboard-lifecycle.md P2, owner
2026-10-25): xlii's first ten minutes as a conversation about this machine.

"it basically needs to be a series of questions. with doctors info … i dont
mean fake feel. i mean real feel. but its faux, cause we have no api key yet."
And: "AI is needed for an AI assisted substrate.. so we cant let em answer
later or no for everything."

* **It looks first** (:func:`look`): keys in the environment and the vault,
  agent CLIs, the programs the stock cards drive, a music folder, Tailscale,
  the seats already installed. Every "I see…" is one of those facts; a
  question with nothing behind it is not asked.
* **Steps** are ``say → ask → write``. Each answer is written before the next
  question. Every step but the brain takes ``later``; the run does not end
  without a home brain that is ready (a key set, or a local model running).
* **One script, any surface**: a :class:`Runner` says lines and asks
  :class:`Question` s; the CLI's is :class:`ConsoleRunner`, the face and the
  TUI bring their own.

Nothing is installed, read or sent without a yes on that line: a key goes in
through the vault's own door, a seat through ``install_stock_seat``, an
install command (Tailscale) is shown, never run.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

LATER = "later"

# The owner's opening (2026-10-25): "welcome to... [the block letters] ..".
BANNER = (
    "██╗  ██╗██╗     ██╗██╗",
    "╚██╗██╔╝██║     ██║██║",
    " ╚███╔╝ ██║     ██║██║",
    " ██╔██╗ ██║     ██║██║",
    "██╔╝ ██╗███████╗██║██║",
    "╚═╝  ╚═╝╚══════╝╚═╝╚═╝",
)

HELLO = (   # short lines, one card (owner 2026-11-08: "welcoming. simple. clear.")
    "A substrate that molds to you. Open source.",
    "Tasks, tools and agents you shape, on your own machines.",
    "Built local first: your files stay where you can read them,",
    "and agents ask before they act.",
    " ",
    "I'll look around and ask a few questions. Most can wait.",
    "The brain can't: xlii needs one, local or remote.",
)

# The subscriptions people hold, and what each one plugs into here.
SUBSCRIPTIONS: tuple[tuple[str, str, str], ...] = (
    ("supergrok", "SuperGrok / an xAI account", "the xAI home, Grok's own models"),
    ("claude", "Claude Pro or Max", "the `claude` CLI as a harness; an Anthropic key for the home"),
    ("chatgpt", "ChatGPT Plus or Pro", "the `codex` CLI as a harness; an OpenAI key for the home"),
    ("gemini", "Google AI / Gemini / Antigravity",
     "a Gemini key: the home, pictures, video; the `gemini` CLI and Antigravity's `agy` CLI as harnesses"),
    ("bedrock", "AWS Bedrock / Kiro",
     "a Bedrock API key (`AWS_BEARER_TOKEN_BEDROCK`): Ergo-1.0, Nova, Claude on Bedrock, Nova Canvas; `kiro-cli` as a harness"),
    ("cursor", "Cursor", "the `cursor-agent` CLI as a harness"),
)

# The brains the interview offers: (home name, preset, label). ``xai`` is the
# reserved home; the rest are gigwork presets; ``ollama`` is local.
BRAINS: tuple[tuple[str, str, str], ...] = (
    ("xai", "", "xAI (Grok)"),
    ("anthropic", "anthropic", "Anthropic (Claude)"),
    ("openai", "openai", "OpenAI"),
    ("gemini", "gemini", "Google (Gemini)"),
    ("ollama", "ollama", "local — Ollama on this machine"),
)


@dataclass
class Question:
    id: str
    text: str
    options: tuple[tuple[str, str], ...] = ()        # (value, label); () = free text
    multi: bool = False                              # several values, comma-separated
    later: bool = True                               # "later" is an answer
    secret: bool = False                             # typed without echo (a key)


@dataclass
class Look:
    """What Doctor's look found — facts, never guesses."""
    harnesses: list[str] = field(default_factory=list)          # agent CLIs on PATH
    gig_keys: dict[str, bool] = field(default_factory=dict)      # preset → its key is set
    xai_keys: bool = False
    ollama: list[str] = field(default_factory=list)              # local models, when Ollama runs
    ollama_up: bool = False
    programs: dict[str, list[str]] = field(default_factory=dict)  # card → its programs found
    music: str = ""                                              # a music folder with audio in it
    tailscale: str = "missing"                                   # up · installed · missing
    seats: set = field(default_factory=set)                      # installed roster seats
    home: str = ""
    evaluators: dict[str, bool] = field(default_factory=dict)    # backend → its key is set
    mgmt_key: bool = False                                       # the xAI management key is here
    nodes: list[str] = field(default_factory=list)               # fabric nodes this box knows
    ssh_keys: list[str] = field(default_factory=list)            # private keys in ~/.ssh, by name
    extras: dict[str, bool] = field(default_factory=dict)        # xlii's pip extras → installed
    keys: set = field(default_factory=set)                       # keys held, as ``ns.ENV`` names
    desktop: bool = False                                        # the desktop face (xlii-desktop) is installed
    taskbar: bool = False                                        # a Linux desktop session: the Mojo box can sit in its tray


_EMBED_MARKERS = (
    "embed", "bge-", "e5-", "rerank", "minilm", "gte-", "nomic-embed",
    "mxbai-embed", "snowflake-arctic-embed", "all-minilm",
)


def is_chat_model_name(name: str) -> bool:
    """True when *name* looks like a chat/instruct model rather than an
    embedding or reranker model."""
    m = (name or "").strip().lower()
    if not m:
        return False
    return not any(tok in m for tok in _EMBED_MARKERS)


def filter_chat_models(models: list[str]) -> list[str]:
    """Filter out obvious embedding/reranker tags; keep all if none remain."""
    chat = [m for m in models if is_chat_model_name(m)]
    return chat


def _ollama_models(timeout: float = 1.5) -> tuple[bool, list[str]]:
    import json
    import urllib.request

    try:
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=timeout) as r:  # noqa: S310
            doc = json.loads(r.read(1 << 20).decode("utf-8", "replace"))
        names = sorted(str(m.get("name")) for m in doc.get("models") or [] if m.get("name"))
        return True, filter_chat_models(names)
    except Exception:  # noqa: BLE001 — not running is an answer
        return False, []


def card_programs() -> dict[str, list[str]]:
    """Each stock instrument card's programs (its ``probe: binary:`` line)."""
    import re

    out: dict[str, list[str]] = {}
    cards = Path(__file__).parent / "stock_plugins"
    for card in sorted(cards.glob("*.md")):
        text = card.read_text(encoding="utf-8", errors="replace")
        head = text.split("\n---", 2)[0] if text.startswith("---") else ""
        if not re.search(r"^style:\s*instrument\s*$", head, re.M):
            continue
        names: list[str] = []
        for m in re.finditer(r"^\s+binary:\s*(.+?)\s*$", head, re.M):
            names += [n.strip(" '\"") for n in m.group(1).strip().strip("[]").split(",") if n.strip(" '\"")]
        if names:
            out[card.stem] = names
    return out


def _music_folder() -> str:
    from xlii import radio

    try:
        from xlii.user_places import place_path

        music = place_path("Music") or ""
    except Exception:  # noqa: BLE001
        music = ""
    if not music:
        return ""
    seen = 0
    for _root, _dirs, files in os.walk(music):
        for f in files:
            if Path(f).suffix.lower() in radio.AUDIO_SUFFIXES:
                return music
            seen += 1
            if seen > 2000:
                return ""
    return ""


def look(cfg: Any = None, *, which: Callable[[str], Optional[str]] = shutil.which) -> Look:
    """Doctor's look at this machine, as facts. Never raises: a part that
    cannot be read is simply not seen."""
    out = Look()
    try:
        from xlii.onboard_discover import _HARNESS_BINARIES

        out.harnesses = [name for name, binary in _HARNESS_BINARIES.items() if which(binary)]
    except Exception:  # noqa: BLE001
        pass
    try:
        from xlii.chat_backend import GIG_PRESETS, resolve_gig_key

        for name in ("anthropic", "openai", "gemini", "kimi", "deepseek", "openrouter", "meta-muse"):
            env = str((GIG_PRESETS.get(name) or {}).get("api_key_env") or "")
            out.gig_keys[name] = bool(env and resolve_gig_key(name, env))
    except Exception:  # noqa: BLE001
        pass
    try:
        out.xai_keys = bool(cfg is not None and cfg.key_pairs())
    except Exception:  # noqa: BLE001
        out.xai_keys = False
    out.ollama_up, out.ollama = _ollama_models()
    for card, names in card_programs().items():
        found = [n for n in names if which(n)]
        if found:
            out.programs[card] = found
    out.music = _music_folder()
    if which("tailscale"):
        out.tailscale = "installed"
        try:
            from xlii import tailnet

            st = tailnet.self_status()
            if st is not None and st.up:
                out.tailscale = "up"
        except Exception:  # noqa: BLE001
            pass
    try:
        from xlii.roster import load_roster

        out.seats = set(load_roster().seats)
    except Exception:  # noqa: BLE001
        out.seats = set()
    try:
        from xlii.home_brain import brain_label

        out.home = brain_label(cfg) if cfg is not None else ""
    except Exception:  # noqa: BLE001
        out.home = ""
    out.evaluators = _evaluator_keys()
    try:
        from xlii.vault import management_key

        out.mgmt_key = bool(management_key().value)
    except Exception:  # noqa: BLE001
        out.mgmt_key = False
    out.nodes = sorted((getattr(cfg, "fabric_nodes", None) or {}).keys()) if cfg is not None else []
    out.ssh_keys = _ssh_keys()
    out.keys = _key_names()
    try:
        from xlii.instruments import extras_scan

        out.extras = {r.name: r.present for r in extras_scan()}
    except Exception:  # noqa: BLE001
        out.extras = {}
    try:
        from xlii.cmds.sessions.code import _resolve_desktop_exe

        out.desktop = bool(_resolve_desktop_exe())
    except Exception:  # noqa: BLE001 — no desktop face found is an answer
        out.desktop = False
    try:
        import sys

        from xlii.approve_card import has_display

        out.taskbar = sys.platform.startswith("linux") and has_display()
    except Exception:  # noqa: BLE001 — no desktop session found is an answer
        out.taskbar = False
    return out


# --------------------------------------------------------------------------- #
#  the runner and the run
# --------------------------------------------------------------------------- #

class Runner:
    """A surface: says lines, asks questions. ``ask`` answers a value, a list
    (``multi``), free text, or :data:`LATER`."""

    def say(self, lines: list[str]) -> None:  # pragma: no cover — surfaces implement it
        raise NotImplementedError

    def ask(self, q: Question) -> Any:  # pragma: no cover
        raise NotImplementedError


@dataclass
class Context:
    runner: Runner
    look: Look
    cfg_load: Callable[[], Any]
    answers: dict[str, Any] = field(default_factory=dict)
    done: list[str] = field(default_factory=list)       # one dry line per thing written
    extras: dict[str, str] = field(default_factory=dict)  # extra → why the answers need it
    stopped: bool = False                                  # the owner left mid-question

    def say(self, *lines: str) -> None:
        self.runner.say([ln for ln in lines if ln])

    def ask(self, q: Question) -> Any:
        got = self.runner.ask(q)
        if q.multi and isinstance(got, str) and got != LATER:
            # any surface may answer "a, b" as text: the engine reads it the same
            got = [w.strip().lower() for w in got.split(",") if w.strip()]
        self.answers[q.id] = "(typed)" if q.secret and got != LATER else got   # a key is never kept here
        return got


@dataclass
class Step:
    id: str
    run: Callable[[Context], None]


def _save_meta(ctx: Context, patch: dict[str, Any]) -> None:
    from xlii.onboard import _merge_onboard_meta

    cfg = ctx.cfg_load()
    cfg.onboard = _merge_onboard_meta(cfg, patch)
    cfg.save()


# The first-run hint (owner, 2026-10-26: a hint, "the safer of the two" — not a
# modal): the TUI and the face offer /onboard while no interview is on record.
HINT_TEXT = "New here? /onboard — xlii looks at this machine and asks about what it finds."


def hint_due(cfg: Any) -> bool:
    """Whether a session offers the interview: none on record, the hint not hidden."""
    meta = getattr(cfg, "onboard", None) or {}
    return "interview" not in meta and not meta.get("hint_hidden")


def hide_hint(cfg: Any) -> None:
    """``/onboard hide``: the hint is not offered again; ``/onboard`` still runs."""
    from xlii.onboard import _merge_onboard_meta

    cfg.onboard = _merge_onboard_meta(cfg, {"hint_hidden": True})
    cfg.save()


def version_lines() -> tuple[str, str]:
    """Under the block letters (owner 2026-10-25): ``v<version>`` (with its
    ``+alt.<hash>`` / ``+dev`` segment), then the signs: a changed install's
    mutation sign and the stamp's season."""
    import xlii

    signs: list[str] = []
    try:
        from xlii.alt_version import alt_version_str, divergence

        div = divergence()
        version = alt_version_str(div)
        sign = xlii.version_mutation_sign(div)
        if sign:
            signs.append(sign)
    except Exception:  # noqa: BLE001 — the plain version is still the version
        version = xlii.__version__
    season = xlii.version_season_line()
    if season:
        signs.append(season)
    return f"v{version}", " · ".join(signs)


def hello_lines() -> list[str]:
    """Welcome to, then indented under it: the block letters with ``v…`` on
    their last row, the signs, the hello (owner 2026-10-25)."""
    version, signs = version_lines()
    body = [*BANNER[:-1], f"{BANNER[-1]} {version}", *([signs] if signs else []), " ", *HELLO]
    # a blank row is " ": Context.say drops "" (an optional line left out), a space stays a gap
    return ["Welcome to", *(f"  {line}" if line.strip() else " " for line in body)]


def step_hello(ctx: Context) -> None:
    ctx.say(*hello_lines())


def _brain_ready(ctx: Context, home: str) -> bool:
    lk = ctx.look
    if home == "xai":
        return lk.xai_keys
    if home == "ollama":
        return lk.ollama_up and bool(lk.ollama)
    return bool(lk.gig_keys.get(home))


def step_brain(ctx: Context) -> None:
    """Subscriptions, then the home brain — this step does not end without one."""
    lk = ctx.look
    seen = []
    if lk.harnesses:
        seen.append("the " + ", ".join(f"`{h}`" for h in lk.harnesses) + " CLI" + ("s" if len(lk.harnesses) > 1 else ""))
    keyed = [n for n, ok in lk.gig_keys.items() if ok] + (["xai"] if lk.xai_keys else [])
    if keyed:
        seen.append("keys for " + ", ".join(sorted(keyed)))
    if lk.ollama_up:
        seen.append("Ollama running" + (f" with {len(lk.ollama)} model" + ("s" if len(lk.ollama) != 1 else "")
                                       if lk.ollama else ", no model pulled"))
    if seen:
        ctx.say("What I found on this machine:", *(f"  ✓  {s}" for s in seen))
    else:
        ctx.say("I don't see any AI keys or agent CLIs on this machine yet.")
    subs = ctx.ask(Question("subscriptions", "Which of these do you have? (any, comma-separated, or none)",
                            tuple((k, label) for k, label, _ in SUBSCRIPTIONS) + (("none", "none of them"),),
                            multi=True))
    picked = [s for s in (subs if isinstance(subs, list) else []) if s != "none"]
    if subs != LATER:
        _save_meta(ctx, {"subscriptions": picked})
        notes = [f"  ✓  {label}: {use}" for k, label, use in SUBSCRIPTIONS if k in picked]
        if notes:
            ctx.say("What they plug into:", *notes)
    if lk.harnesses:
        _want_extra(ctx, "mcp", "so " + ", ".join(f"`{h}`" for h in lk.harnesses) + " can read xlii's contexts and workspaces over MCP")
    while True:
        ready = [(h, label) for h, _p, label in BRAINS if _brain_ready(ctx, h)]
        options = tuple((h, label + (" — ready" if (h, label) in ready else "")) for h, _p, label in BRAINS)
        home = ctx.ask(Question("home", "Which brain should be xlii's home? (the one Mojo and the house speak with)",
                                options, later=False))
        if home in [h for h, _p, _l in BRAINS]:
            if _make_ready(ctx, home):
                _set_home(ctx, home)
                break
        ctx.say("xlii needs one working brain before it can help. Pick one, or pick local (Ollama).")
    same = ctx.ask(Question("house_brain", "Should Doctor, Howie and the other agents use the same brain for now? "
                                           "(each can have its own later, in Config)",
                            (("yes", "yes, one brain for the house"), ("no", "no, keep their standard brain"))))
    if same == "yes":
        cfg = ctx.cfg_load()
        cfg.system_brain = "home"
        cfg.save()
        ctx.done.append("the house agents use the home brain")


# How xlii opens (owner 2026-11-08: "how does the user want to run xlii? as a
# terminal only … in tui... or in a tauri face. which is the preferred modern
# one of course"): (launch face, name, what it is). The answer is the same
# ``onboard.launch.face`` the install wizard and ``--launch-face`` write; bare
# ``xlii`` opens it (xlii.launch).
FACES: tuple[tuple[str, str, str], ...] = (
    ("tauri", "The face", "a desktop app · recommended"),
    ("tui", "Full screen", "in the terminal"),
    ("repl", "Plain terminal", "the command line only"),
    ("serve", "In a browser", "the face, in your browser"),
)


def _face_status(lk: Look, face: str) -> str:
    if face == "tauri":
        return "ready" if lk.desktop else "not installed yet"
    if face == "tui":
        return "ready" if lk.extras.get("tui", True) else "installs at the end"
    return "ready"


def step_face(ctx: Context) -> None:
    """How bare ``xlii`` opens: the face, full screen, the plain terminal or
    the browser. The face without its desktop app here is saved as the
    browser face for now (a launch that fails is worse than a plainer one),
    and the run says how to switch once the app is installed."""
    lk = ctx.look
    pick = ctx.ask(Question("launch_face", "How do you want to use xlii?",
                            tuple((f, f"{name} — {what} · {_face_status(lk, f)}") for f, name, what in FACES)))
    names = {f: name for f, name, _w in FACES}
    if pick not in names:
        return
    face = pick
    if face == "tauri" and not lk.desktop:
        face = "serve"
        ctx.say("The desktop app isn't on this machine yet, so xlii opens the face in your browser for now.",
                "Once xlii-desktop is installed: xlii onboard --switch, and pick the face.")
    if face == "tui" and not lk.extras.get("tui", True):
        _want_extra(ctx, "tui", "the full-screen terminal face")
    _save_meta(ctx, {"launch": {"face": face}})
    ctx.done.append(f"xlii opens: {names[face].lower()}")
    if face == "tauri":
        _offer_taskbar(ctx)


def _install_taskbar() -> tuple[bool, list[str]]:
    """Put the Mojo box on this desktop: the launcher, the hotkey and the tray
    icon at login (``xlii mojo-box --install --autostart``), and the tray
    icon now. ``(False, [why])`` when this machine has no GTK for Python —
    nothing is written then."""
    from xlii import mojo_box as mb

    try:
        mb.gtk_python()
    except mb.BoxError as e:
        return False, [str(e)]
    lines = mb.install(autostart=True)
    try:
        mb.start_tray_detached()
    except OSError as e:
        lines.append(f"the tray icon did not start now ({e}) — it starts at your next login")
    return True, lines


def _offer_taskbar(ctx: Context) -> None:
    """After the face is picked on a Linux desktop: Mojo one key away (owner
    2026-12-06: "is any of this mojo-box tray stuff included in the onboarding
    if they choose the tauri?" … "yes build that"). One question; a yes runs
    the box's own install. Mojo's hand is not offered here: a shell for Mojo
    is a bigger yes than a tray icon, and stays the owner's switch in Config."""
    if not ctx.look.taskbar:
        return
    from xlii import mojo_box as mb

    if mb.installed():
        return                                   # already there: a rerun does not ask again
    pick = ctx.ask(Question("taskbar", "Put Mojo on your taskbar, one key away?",
                            (("yes", f"yes — a tray icon at login, and {mb.hotkey_words()} asks her a line"),
                             ("no", "no"))))
    if pick not in ("yes", "no"):
        return
    if pick == "no":
        _save_meta(ctx, {"taskbar": False})
        ctx.say("Later: xlii mojo-box --install --autostart")
        return
    ok, lines = _install_taskbar()
    if not ok:
        ctx.say(*lines, "Once that is installed: xlii mojo-box --install --autostart")
        return
    _save_meta(ctx, {"taskbar": True})
    unset = [ln for ln in lines if ln.startswith(("hotkey: set", "hotkey not set", "the tray icon did not start"))]
    ctx.say(f"Mojo is on your taskbar. {mb.hotkey_words()} opens her box from anywhere: green when xlii is "
            "open, blue for a one-off answer.", *unset,
            "To take her off: xlii mojo-box --uninstall")
    ctx.done.append("Mojo on the taskbar: tray icon at login" + ("" if unset else f", {mb.hotkey_words()}"))


def _make_ready(ctx: Context, home: str) -> bool:
    """Make *home* answer: a key typed into the vault (checked with a free
    model-list call), Ollama with a model, or the xAI setup. False when it is
    still not ready (the step asks again)."""
    lk = ctx.look
    if _brain_ready(ctx, home):
        return True
    if home == "ollama":
        if not lk.ollama_up:
            ctx.say("Ollama isn't running here. Install it (https://ollama.com), then `ollama serve` and "
                    "`ollama pull qwen2.5-coder:14b` (or any chat model) in a terminal, and pick local again. "
                    "You can also use vLLM, llama.cpp, or LM Studio via `/gigwork add vllm|llama-cpp|lmstudio`.")
        else:
            ctx.say("Ollama is running but has no chat model pulled. In a terminal: "
                    "`ollama pull qwen2.5-coder:14b` (or any chat model), then pick local again.")
        lk.ollama_up, lk.ollama = _ollama_models()
        return _brain_ready(ctx, home)
    if home == "xai":
        ctx.say("The xAI home is set up from your xAI management key (it makes the team keys): "
                "run `xlii auth mgmt set` then `xlii onboard --intent xai` in a terminal, "
                "or pick another brain now and switch later with /home.")
        try:
            lk.xai_keys = bool(ctx.cfg_load().key_pairs())
        except Exception:  # noqa: BLE001
            lk.xai_keys = False
        return lk.xai_keys
    from xlii.chat_backend import GIG_PRESETS

    env = str((GIG_PRESETS.get(home) or {}).get("api_key_env") or "")
    key = ctx.ask(Question(f"key_{home}", f"Paste your {home} API key ({env}). It goes into the vault, "
                                          "never into chat or a file.", later=False, secret=True))
    key = str(key or "").strip()
    if not key or key == LATER:
        return False
    from xlii.key_slots import store_key

    store_key("gig", env, key)
    ok, why = check_key(ctx, home)
    if ok:
        lk.gig_keys[home] = True
        ctx.done.append(f"stored {env} in the vault")
        return True
    ctx.say(f"That key didn't answer: {why}. It is stored; you can paste it again.")
    return False


def check_key(ctx: Context, home: str) -> tuple[bool, str]:
    """One free call: the provider's model list, with the stored key."""
    try:
        from xlii.chat_backend import add_provider_to_config, gig_providers
        from xlii.provider_models import list_models

        cfg = ctx.cfg_load()
        if home not in gig_providers(cfg):
            add_provider_to_config(cfg, home, preset=home)
            cfg.save()
        provider = gig_providers(cfg)[home]
        models = list_models(provider, fresh=True)
        return bool(models), "" if models else "no models listed"
    except Exception as e:  # noqa: BLE001 — the reason is said
        return False, str(e)[:200]


def _set_home(ctx: Context, home: str) -> None:
    from xlii.chat_backend import add_provider_to_config, gig_providers
    from xlii.home_brain import set_home

    cfg = ctx.cfg_load()
    if home != "xai" and home not in gig_providers(cfg):
        add_provider_to_config(cfg, home, preset=home)
    # a local home speaks with a chat model this machine has pulled, never an
    # embedding model or the preset's guess; if several are pulled, ask which.
    model = None
    if home == "ollama" and ctx.look.ollama:
        candidates = filter_chat_models(list(ctx.look.ollama)) or list(ctx.look.ollama)
        if len(candidates) == 1:
            model = candidates[0]
        else:
            picked = ctx.ask(Question(
                "ollama_model",
                "Which local Ollama model should xlii use?",
                tuple((m, m) for m in candidates),
                later=False,
            ))
            model = picked if picked in candidates else candidates[0]
    diff = set_home(cfg, home, model=model, require_key=False)
    cfg.save()
    ctx.look.home = diff.after
    ctx.done.append(f"home brain: {diff.after}")
    ctx.say(f"Home brain set: {diff.after}.")


# --------------------------------------------------------------------------- #
#  I2: the agents · the cards and tasks
# --------------------------------------------------------------------------- #

# Which stock seat fits what the look found: (seat, what it does, the found thing).
def _seat_fits(lk: Look) -> list[tuple[str, str, str]]:
    fits: list[tuple[str, str, str]] = []
    if lk.music or "mpv" in lk.programs:
        fits.append(("dj", "plays your music and runs a radio for your own devices",
                     f"your music in {lk.music}" if lk.music else "mpv"))
    art = sorted({p for c in ("gimp", "inkscape", "magick", "imagemagick") for p in lk.programs.get(c, [])})
    if art:
        fits.append(("iris", "pictures and design", ", ".join(art)))
    torrent = sorted({p for c, ps in lk.programs.items() if c.startswith("transmission") for p in ps})
    if torrent:
        fits.append(("porter", "your torrent client, every add on your word", ", ".join(torrent)))
    if shutil.which("git"):
        code = "git" + (" and the " + ", ".join(f"`{h}`" for h in lk.harnesses) + " CLI" if lk.harnesses else "")
        fits.append(("gauge", "a verify-first debugger for your code", code))
        fits.append(("sarah", "plans work into steps before anything is written", code))
        fits.append(("mason", "writes lint packs for your code's own rules", code))
    if "alpha-vantage.ALPHA_VANTAGE_KEY" in lk.keys:
        fits.append(("biff", "quotes, filings and the news radar; never trades", "an Alpha Vantage key"))
        fits.append(("paperbot", "face of the public pool (news, weather, sports) and the watchers' digest",
                     "an Alpha Vantage key, for biff's watches"))
    if lk.evaluators.get("typesafe"):
        fits.append(("newton", "typed verdicts and rankings with Jev", "a TypeSafe key"))
    pdf = lk.programs.get("poppler", [])
    if pdf:
        fits.append(("scribe", "the house writer: notes, drafts, studies; reads PDFs", ", ".join(pdf)))
    return fits


def _seat_brain_ready(ctx: Context, brain: str) -> bool:
    """Whether a seat's shipped brain answers here: ``pool`` is the standard
    brain (the home when the house shares it, else xAI's), ``gig:<p>`` needs
    that provider's key."""
    lk = ctx.look
    brain = str(brain or "pool")
    if brain == "pool":
        try:
            if str(getattr(ctx.cfg_load(), "system_brain", "") or "") == "home":
                return True
        except Exception:  # noqa: BLE001
            pass
        return lk.xai_keys
    if brain.startswith("gig:"):
        return bool(lk.gig_keys.get(brain[4:]))
    return True


def _put_on_home(seat: str) -> None:
    from xlii.roster import load_roster, save_roster

    roster = load_roster()
    if seat in roster.seats:
        roster.seats[seat].brain = "home"
        save_roster(roster)


def _key_names() -> set[str]:
    """The keys this box holds, as ``ns.ENV`` names (vault, and the env for a
    stock seat's needs). Names only: no value is read out."""
    out: set[str] = set()
    try:
        from xlii.vault import Vault

        v = Vault.unlock(create_if_missing=False)
        out = {f"{ns}.{env}" for ns in v.list_plugins() for env in v.list_keys(ns)}
    except Exception:  # noqa: BLE001 — no vault is no keys
        out = set()
    try:
        from xlii.stock_seats import STOCK_SEATS

        for spec in STOCK_SEATS.values():
            for need in spec.needs:
                if "." in need and " " not in need and os.environ.get(need.split(".", 1)[1]):
                    out.add(need)
    except Exception:  # noqa: BLE001
        pass
    return out


def _still_needs(lk: Look, needs: tuple[str, ...]) -> list[str]:
    """A seat's ``card.ENV`` needs this box has no key for, by key name."""
    return [n.split(".", 1)[1] for n in needs if "." in n and " " not in n and n not in lk.keys]


def step_agents(ctx: Context) -> None:
    """Step 6: the stock seats whose hands fit what was found, each naming the
    found thing; a yes installs the seat with its loadout, on the home brain
    when its own brain would not answer here. The rest: one "also" line."""
    from xlii.stock_seats import STOCK_SEATS, install_stock_seat

    lk = ctx.look
    fits = [(s, does, found) for s, does, found in _seat_fits(lk) if s in STOCK_SEATS and s not in lk.seats]
    others = sorted(set(STOCK_SEATS) - {s for s, _d, _f in fits} - lk.seats)
    if fits:
        ctx.say("xlii comes with a roster of agents, each with its own hands. From what's on this machine, "
                "these fit:", *[f"  {s} — {does} (found: {found})" for s, does, found in fits])
    if others:
        ctx.say("Also on the roster, ready in Config when you want them: " + ", ".join(others) + ".")
    if not fits:
        return
    want = ctx.ask(Question("agents", "Which should I set up now? (comma-separated, all, or none)",
                            tuple((s, s) for s, _d, _f in fits) + (("all", "all of them"), ("none", "none")), multi=True))
    if want == LATER or not isinstance(want, list):
        return
    names = [s for s, _d, _f in fits] if "all" in want else [s for s in want if s in {f[0] for f in fits}]
    for s in names:
        ok, msg = install_stock_seat(s)
        if not ok:
            ctx.say(f"{s}: {msg}")
            continue
        lk.seats.add(s)
        spec = STOCK_SEATS[s]
        on_home = not _seat_brain_ready(ctx, spec.brain)
        if on_home:
            _put_on_home(s)
        ctx.done.append(f"seat {s} installed" + (" on the home brain" if on_home else ""))
        line = f"{s}: {msg}" + (" · on the home brain" if on_home else "")
        if s == "biff" and not spec.live:
            line += " · live is off (/seat edit biff --live on to let it watch)"
        missing = _still_needs(lk, spec.needs)
        if missing:
            line += " · still needs " + ", ".join(missing) + " (Config → Keys)"
        ctx.say(line)


# Stock tasks the interview names, by what they need: (task, needs a seat, needs git).
_TASK_FITS: tuple[tuple[str, str, bool], ...] = (
    ("dj-morning", "dj", False),
    ("tree-brief", "", True),
    ("pre-pr", "", True),
    ("commit-msg", "", True),
    ("yt-study", "scribe", False),
    ("jev-rank", "newton", False),
)


def _task_description(name: str) -> str:
    import tomllib

    try:
        raw = (Path(__file__).parent / "stock_tasks" / f"{name}.toml").read_text(encoding="utf-8")
        return str(tomllib.loads(raw).get("description") or "")
    except (OSError, ValueError):
        return ""


def _task_fits(lk: Look) -> list[str]:
    git = bool(shutil.which("git"))
    return [t for t, seat, needs_git in _TASK_FITS if (not seat or seat in lk.seats) and (not needs_git or git)]


def step_cards(ctx: Context) -> None:
    """Step 7: the cards whose programs are here, and up to three stock tasks
    that fit, each with the line that runs it. Nothing runs here: the first
    win (I4) runs one."""
    lk = ctx.look
    if lk.programs:
        ctx.say("These cards are ready on this machine, their programs found: " + ", ".join(sorted(lk.programs)) + ".")
    tasks = _task_fits(lk)[:3]
    if not tasks:
        return
    desc = {t: _task_description(t) for t in tasks}
    ctx.say("Tasks that fit, each a saved run you can start any time:",
            *[f"  /tasks run {t}" + (f" — {desc[t]}" if desc.get(t) else "") for t in tasks])


# --------------------------------------------------------------------------- #
#  I1: keys and the evaluator · this box · reach
# --------------------------------------------------------------------------- #

# The keys the keys step offers beyond the home brain's: the gigwork presets.
EXTRA_KEYS: tuple[str, ...] = ("anthropic", "openai", "gemini", "kimi", "deepseek", "openrouter", "meta-muse")

# The evaluators: (watch.evaluator value, label, [(vault ns, env, what it is)]).
EVALUATORS: tuple[tuple[str, str, tuple[tuple[str, str, str], ...]], ...] = (
    ("typesafe", "Jev by TypeSafe", (("jev", "TYPESAFE_API_KEY", "TypeSafe API key"),)),
    ("clef", "Clef on Cloudflare", (("cloudflare", "CLOUDFLARE_API_TOKEN", "Cloudflare API token"),
                                    ("cloudflare", "CLOUDFLARE_ACCOUNT_ID", "Cloudflare account id"))),
    ("gemini", "Gemini Flash-Lite on your Gemini key", (("gig", "GEMINI_API_KEY", "Gemini API key"),)),
    ("keyword", "keywords only: no key, nothing spent", ()),
)

TAILSCALE_INSTALL = "curl -fsSL https://tailscale.com/install.sh | sh"


def _gig_presets_for(env: str) -> list[str]:
    """The gig presets whose key is *env* (the gemini judge reads the same
    ``GEMINI_API_KEY`` slot the gemini preset does)."""
    try:
        from xlii.chat_backend import GIG_PRESETS
    except Exception:  # noqa: BLE001
        return []
    return [p for p, spec in GIG_PRESETS.items() if str((spec or {}).get("api_key_env") or "") == env]


def _evaluator_ready(lk: Look, value: str) -> bool:
    """Whether *value*'s keys are here: seen by the look, or every one of them a
    gig key this run already holds (a key stored by the brain or keys step)."""
    if lk.evaluators.get(value):
        return True
    keys = next((k for v, _l, k in EVALUATORS if v == value), ())
    return bool(keys) and all(ns == "gig" and any(lk.gig_keys.get(p) for p in _gig_presets_for(env))
                              for ns, env, _w in keys)


def _evaluator_keys() -> dict[str, bool]:
    """Which evaluator backends have their keys (vault first, env second).
    The vendor's own backend is asked, whatever the brain posture: under
    one-brain or paranoid ``get_backend`` hands back the posture's judge, which
    has no key of its own, and every key read as missing. Nothing is sent."""
    out: dict[str, bool] = {}
    try:
        from xlii.evaluator import _vendor_backend

        for name in ("typesafe", "clef", "gemini"):
            try:
                b = _vendor_backend(name)
                b._resolve_key()
                if name == "clef":
                    b._account_id()
                out[name] = True
            except Exception:  # noqa: BLE001 — an unset key is an answer
                out[name] = False
    except Exception:  # noqa: BLE001
        pass
    return out


def _ssh_keys() -> list[str]:
    """Private keys in ~/.ssh by file name (those with a ``.pub`` beside them).
    Names only: nothing is read."""
    try:
        from xlii.project_paths import user_home

        ssh = user_home() / ".ssh"
        return sorted(p.stem for p in ssh.glob("*.pub") if (ssh / p.stem).is_file())
    except OSError:
        return []


def _store(ns: str, env: str, value: str) -> None:
    if ns == "gig":
        from xlii.key_slots import store_key

        store_key(ns, env, value)
        return
    from xlii.vault import Vault

    Vault.unlock(create_if_missing=True).set(ns, env, value.strip())


def step_keys(ctx: Context) -> None:
    """Step 3: any more keys, each through the vault, then the evaluator."""
    from xlii.chat_backend import GIG_PRESETS

    lk = ctx.look
    try:
        home = str((ctx.cfg_load().home or {}).get("provider") or "")
    except Exception:  # noqa: BLE001
        home = ""
    missing = [p for p in EXTRA_KEYS if p in GIG_PRESETS and not lk.gig_keys.get(p) and p != home]
    if missing:
        want = ctx.ask(Question("more_keys", "Any other keys to add now? Each goes into the vault, never into "
                                             "chat or a file. (comma-separated, or none)",
                                tuple((p, str((GIG_PRESETS[p] or {}).get("api_key_env") or p)) for p in missing)
                                + (("none", "none"),), multi=True))
        for p in [w for w in (want if isinstance(want, list) else []) if w in missing]:
            env = str((GIG_PRESETS[p] or {}).get("api_key_env") or "")
            key = str(ctx.ask(Question(f"key_{p}", f"Paste your {p} key ({env}).", secret=True)) or "").strip()
            if not key or key == LATER:
                continue
            _store("gig", env, key)
            ctx.done.append(f"stored {env} in the vault")
            ok = True
            if p in {h for h, _p, _l in BRAINS}:
                ok, why = check_key(ctx, p)
                ctx.say(f"{p}: the key answers." if ok else f"{p}: that key didn't answer: {why}. It is stored.")
            # held = stored and, where it can be checked, answering: a judge on
            # the same key then asks for it again rather than counting it ready
            lk.gig_keys[p] = ok
    have = [v for v, _l, _k in EVALUATORS if _evaluator_ready(lk, v)]
    ctx.say("xlii has an evaluator: a judge that answers yes/no and rank questions with a number "
            "(it scores news for the watch, ranks candidates). Without one, xlii scores by keywords."
            + (" I see a key for " + ", ".join(have) + "." if have else ""))
    pick = ctx.ask(Question("evaluator", "Which evaluator should xlii use?",
                            tuple((v, label + (" — ready" if _evaluator_ready(lk, v) else ""))
                                  for v, label, _k in EVALUATORS)))
    entry = next((e for e in EVALUATORS if e[0] == pick), None)
    if entry is None:
        return
    value, _label, keys = entry
    if keys and not _evaluator_ready(lk, value):
        for ns, env, what in keys:
            got = str(ctx.ask(Question(f"key_{env.lower()}", f"Paste your {what} ({env}).", secret=True)) or "").strip()
            if not got or got == LATER:
                ctx.say(f"{value} needs its {what}; the evaluator stays on keywords for now.")
                return
            _store(ns, env, got)
            ctx.done.append(f"stored {env} in the vault")
            if ns == "gig":
                for p in _gig_presets_for(env):
                    lk.gig_keys[p] = True
    if keys:
        lk.evaluators[value] = True
    cfg = ctx.cfg_load()
    before = str((cfg.watch or {}).get("evaluator") or "")
    judge = str(cfg.evaluator_backend or "")
    cfg.watch = {**(cfg.watch or {}), "evaluator": value}
    # The grid, lint rubrics and the claim check ask evaluator_backend. The
    # interview writes it only when it is unset or still the judge an earlier
    # interview set (the watch's); one set by hand stays.
    if not judge or judge == before:
        cfg.evaluator_backend = "" if value == "keyword" else value
    cfg.save()
    ctx.done.append(f"evaluator: {value}")
    after = str(cfg.evaluator_backend or "")
    if after != judge:
        ctx.done.append(f"evaluator_backend: {after or 'unset, the default typesafe'}")
    elif judge and judge != value:
        ctx.say(f"evaluator_backend stays {judge} (set by hand): the grid, lint rubrics and the claim check keep it.")


# Where xlii remembers (jam-brains J4; owner 2026-11-20 on per-project: "i
# honestly never thought of per project. that is a great idea"): the house
# default for a NEW project (memory.store, sync.init_project); a project may
# choose its own, and an existing one keeps the store it has.
STORES: tuple[tuple[str, str], ...] = (
    ("local", "this machine — nothing leaves it"),
    ("drive", "your Google Drive — searched here, copies kept on Drive"),
    ("collections", "xAI Collections, on your xAI team"),
    ("gemini", "Gemini file search, on your Google key"),
    ("pinecone", "Pinecone, on your index"),
)


def _store_ready(ctx: Context, store: str) -> bool:
    lk = ctx.look
    if store == "local":
        return True
    if store == "drive":
        from xlii import google_oauth as go

        return go.is_connected("drive_files")          # the marker only: no vault, no keyring prompt
    if store == "collections":
        return lk.mgmt_key
    if store == "gemini":
        return bool(lk.gig_keys.get("gemini"))
    if store == "pinecone":
        mem = getattr(ctx.cfg_load(), "memory", None) or {}
        held = any(k.endswith(".PINECONE_API_KEY") for k in lk.keys) or bool(os.environ.get("PINECONE_API_KEY"))
        return held and bool((mem.get("embedding") or {}).get("model"))
    return False


def house_plan_lines(cfg: Any) -> list[str]:
    """The house plan, one checked line each (jam-brains J4): ✓ when the brain
    or store can answer here, ✗ and why when it cannot."""
    from xlii.brains import brain_reach
    from xlii.chat_backend import GigError, home_is_xai, home_model, home_provider_name, home_workers_mode

    def mark(why: str) -> str:
        return "✓" if not why else f"✗ {why}"

    home = home_provider_name(cfg)
    lines = ["The house plan:",
             f"  home brain     {home} · {home_model(cfg) or '?'}   {mark(brain_reach(cfg, 'home'))}"]
    try:
        from xlii.jam import brains_line
        from xlii.ladders import home_ladder, ladder_line

        lines.append(f"  ladder         {ladder_line(home_ladder(cfg))}")
        lines.append(f"  heavy          {brains_line(cfg, 'heavy')}   (a jam — /jam to make others)")
    except GigError as e:
        lines.append(f"  ladder         ✗ {e}")
    standard = str(getattr(cfg, "system_brain", "") or "pool")
    who = "the home brain" if standard == "home" else standard
    lines.append(f"  house agents   {who} (system_brain = {standard})   {mark(brain_reach(cfg, standard))}")
    workers = home_workers_mode(cfg)
    if workers == "home":
        lines.append(f"  workers        the home brain, one key (home.workers = home)   {mark(brain_reach(cfg, 'home'))}")
    else:
        from xlii.brains import xai_reachable

        lines.append(f"  workers        the xAI pool (home.workers = pool)   {mark(xai_reachable(cfg))}")
    store = str(((getattr(cfg, "memory", None) or {}).get("store")) or "local")
    label = dict(STORES).get(store, store)
    lines.append(f"  memory         {label} ({store}) · a project may choose its own")
    try:
        from xlii.chat_backend import gig_providers

        others = [n for n, p in gig_providers(cfg).items() if p.key_set
                  and (home_is_xai(cfg) or n != home)]
    except GigError:
        others = []
    if others:
        lines.append(f"  jams           second-opinion = home + {sorted(others)[0]}   (>>second-opinion)")
    return lines


def step_house(ctx: Context) -> None:
    """jam-brains J4: the house agents, the workers and memory, then one plan,
    each line checked, before it is written. A question only where there is a
    real choice — a Claude-only machine is asked nothing and never left on an
    xAI standard brain it cannot reach."""
    from xlii.brains import brain_reach
    from xlii.chat_backend import home_is_xai

    lk = ctx.look
    cfg = ctx.cfg_load()
    foreign = not home_is_xai(cfg)
    notes: list[str] = []
    standard = str(getattr(cfg, "system_brain", "") or "pool")
    if foreign and brain_reach(cfg, standard):
        cfg.system_brain = "home"
        notes.append("the house agents use the home brain (the standard brain needs an xAI key)")
    block = dict(getattr(cfg, "home", None) or {})
    if foreign:
        workers = "home"
        if lk.xai_keys:
            got = ctx.ask(Question("workers", "Helpers a task fans out to — on the home brain, or on your xAI keys?",
                                   (("home", "the home brain, one key"), ("pool", "the xAI pool, a key each"))))
            workers = got if got in ("home", "pool") else "home"
        if block.get("workers") != workers:
            block["workers"] = workers
            cfg.home = block
            notes.append(f"workers on {'the home brain' if workers == 'home' else 'the xAI pool'}")
    ready = [(k, label) for k, label in STORES if _store_ready(ctx, k)]
    store = "local"
    if len(ready) > 1:
        got = ctx.ask(Question("memory", "Where should xlii remember things by default? (a project may choose its own)",
                               tuple(ready)))
        store = got if got in dict(ready) else "local"
    memory = dict(getattr(cfg, "memory", None) or {})
    if memory.get("store") != store:
        memory["store"] = store
        cfg.memory = memory
        notes.append(f"new projects remember in {store}")
    ctx.say(*house_plan_lines(cfg))
    cfg.save()
    ctx.done.extend(notes)


def step_box(ctx: Context) -> None:
    """Step 4: throne or node, and whether xlii will run elsewhere."""
    lk = ctx.look
    seen = []
    if lk.mgmt_key:
        seen.append("the xAI management key is on this box")
    if lk.nodes:
        seen.append("it already knows these nodes: " + ", ".join(lk.nodes))
    ctx.say("xlii can run on several machines as one house: the throne is the main one, where the house "
            "lives; a node is another machine that works for it." + (" I see " + "; ".join(seen) + "." if seen else ""))
    role = ctx.ask(Question("box", "Is this machine the throne, or a node of an xlii on another machine?",
                            (("throne", "the throne: my main xlii"), ("node", "a node of another xlii"))))
    if role not in ("throne", "node"):
        return
    _save_meta(ctx, {"role": role})
    ctx.done.append(f"this box: {role}")
    if role == "node":
        _want_extra(ctx, "daemon", "a node talks with its throne over XMPP")
        ctx.say("On the throne, run `xlii node setup` to name this machine as a node; "
                "it prints the line to run here.")
        return
    if lk.nodes:
        return
    more = ctx.ask(Question("nodes", "Will xlii run on another machine too (a laptop, a server, Grokbot's box)?",
                            (("yes", "yes"), ("no", "no, just this one"))))
    if more not in ("yes", "no"):
        return
    _save_meta(ctx, {"nodes_planned": more == "yes"})
    if more == "yes":
        _want_extra(ctx, "daemon", "your machines talk over XMPP")
        ctx.say("When that machine has xlii, run `xlii node setup` here to name it a node. "
                "Each node keeps its own keys for now.")


def step_reach(ctx: Context) -> None:
    """Step 5: Tailscale (shown, never installed), and the SSH keys for shares
    (by name only) when xlii will reach another machine."""
    lk = ctx.look
    if lk.tailscale == "up":
        ctx.say("Tailscale is up: your phone and your other machines reach this one over your tailnet.")
    elif lk.tailscale == "installed":
        ctx.say("Tailscale is installed but not up. To bring it up, run `sudo tailscale up` in a terminal.")
    else:
        ctx.say("No Tailscale on this machine. It lets your phone and other machines reach this one privately "
                f"(the radio and the phone page use it). To install it (needs sudo): `{TAILSCALE_INSTALL}`. "
                "xlii does not install it.")
    meta = {}
    try:
        meta = dict(getattr(ctx.cfg_load(), "onboard", None) or {})
    except Exception:  # noqa: BLE001
        meta = {}
    elsewhere = meta.get("role") == "node" or bool(meta.get("nodes_planned")) or bool(lk.nodes)
    if not (lk.ssh_keys and elsewhere):
        return
    ctx.say("I see these SSH keys (names only; xlii doesn't read them): " + ", ".join(lk.ssh_keys) + ".")
    pick = ctx.ask(Question("ssh_keys", "Which should xlii use to reach your other machines? (comma-separated, or none)",
                            tuple((k, k) for k in lk.ssh_keys) + (("none", "none"),), multi=True))
    if not isinstance(pick, list):
        return
    names = [k for k in pick if k in lk.ssh_keys]
    _save_meta(ctx, {"ssh_keys": names})
    if names:
        ctx.done.append("ssh keys for shares: " + ", ".join(names))
        _want_extra(ctx, "remote", "shares over SSH use sftp")


def _want_extra(ctx: Context, name: str, because: str) -> None:
    """Note an extra this run's answers need, when this install lacks it.
    Nothing is installed here: :func:`step_extras` asks once for them all."""
    if ctx.look.extras.get(name, True) or name in ctx.extras:
        return
    ctx.extras[name] = because


def _run_install(argv: list[str]) -> tuple[bool, str]:
    """Run one install line into xlii's own interpreter; (ok, last words)."""
    import subprocess

    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=900, check=False)
    except (OSError, subprocess.SubprocessError) as e:
        return False, str(e)[:200]
    tail = (p.stderr or p.stdout or "").strip().splitlines()
    return p.returncode == 0, (tail[-1] if tail else "")[:200]


def step_extras(ctx: Context) -> None:
    """The extras the answers so far need (daemon for other machines, remote
    for SSH shares, mcp for an agent CLI), in one line into xlii's own Python,
    run on a yes."""
    if not ctx.extras:
        return
    from xlii.instruments import EXTRAS, install_argv

    what = {name: w for name, _m, _s, w in EXTRAS}
    ctx.say("A few parts of xlii are a separate install, and your answers use these:",
            *[f"  {n} — {what.get(n, n)} ({because})" for n, because in ctx.extras.items()])
    want = ctx.ask(Question("extras", "Install them now, into xlii's own Python? (all, some comma-separated, or none)",
                            tuple((n, what.get(n, n)) for n in ctx.extras) + (("all", "all of them"), ("none", "none")),
                            multi=True))
    if not isinstance(want, list):
        return
    names = list(ctx.extras) if "all" in want else [n for n in want if n in ctx.extras]
    if not names:
        return
    argv, why = install_argv(*names)
    if not argv:
        ctx.say(f"I can't install them from here: {why}.")
        return
    import shlex

    ctx.say("Installing: " + " ".join(shlex.quote(a) for a in argv))
    ok, last = _run_install(argv)
    if not ok:
        ctx.say(f"The install didn't finish: {last or 'no output'}. The line above can be run in a terminal.")
        return
    import importlib

    importlib.invalidate_caches()
    for n in names:
        ctx.look.extras[n] = True
        ctx.extras.pop(n, None)
    ctx.done.append("installed " + ", ".join(names))


# --------------------------------------------------------------------------- #
#  I4: the first win · the brain's own hello
# --------------------------------------------------------------------------- #

def _radio_on(music: str) -> tuple[bool, str]:
    """Put the station on with the owner's music: the stock radio card's
    ``start``, as ``/play radio start folder=… shuffle=yes`` plays it."""
    try:
        from xlii.plugin_call import call_plugin_action

        md = (Path(__file__).parent / "stock_plugins" / "radio.md").read_text(encoding="utf-8")
        out = call_plugin_action("radio", md, "start", {"folder": music, "shuffle": "yes"},
                                 timeout=60, seat="owner")
        return True, str(out or "").strip()
    except Exception as e:  # noqa: BLE001 — the reason is said
        return False, f"{type(e).__name__}: {e}"


def _brain_complete(cfg: Any, messages: list[dict]) -> str:
    """One call to the home brain (the journal's split: a foreign home's own
    backend, else the xAI pool's primary client)."""
    from xlii.chat_backend import home_is_xai, home_model, resolve_home_backend

    if not home_is_xai(cfg):
        backend = resolve_home_backend(cfg)
        resp = backend.create(model=getattr(backend, "model", "") or home_model(cfg), messages=messages,
                              temperature=0.7)
    else:
        from xlii.pool import ClientPool
        from xlii.power import assert_live

        assert_live(what="the interview's hello")
        clients = ClientPool.from_config(cfg, require_management=False).primary()
        resp = clients.chat.chat.completions.create(model=home_model(cfg), messages=messages, temperature=0.7)
    return (resp.choices[0].message.content or "").strip()


def hello_facts(lk: Look) -> str:
    """What the brain is told about this machine: the look's facts, names only."""
    rows = [f"agent CLIs: {', '.join(lk.harnesses)}" if lk.harnesses else "",
            f"agents set up: {', '.join(sorted(lk.seats))}" if lk.seats else "",
            f"programs xlii's cards drive here: {', '.join(sorted(lk.programs))}" if lk.programs else "",
            "a music folder" if lk.music else "",
            f"Tailscale: {lk.tailscale}"]
    return "\n".join(r for r in rows if r)


HELLO_SYSTEM = ("You are the home brain of xlii, a substrate its owner molds, speaking to its owner for "
                "the first time, right after setup. In two or three plain sentences: say hello, and name "
                "one or two things you could do together with what this machine has. No lists, no "
                "flattery, no exclamation marks.")


def brain_hello(ctx: Context) -> str:
    return _brain_complete(ctx.cfg_load(), [{"role": "system", "content": HELLO_SYSTEM},
                                            {"role": "user", "content": hello_facts(ctx.look)}])


def _first_wins(ctx: Context) -> list[tuple[str, str]]:
    """The free things first, then the one paid line: (value, label)."""
    lk = ctx.look
    cfg = ctx.cfg_load()
    meta = getattr(cfg, "onboard", None) or {}
    wins: list[tuple[str, str]] = []
    if lk.music and "radio" in lk.programs:
        wins.append(("radio", f"put your music on the radio now (from {lk.music}; free, on this machine)"))
    if meta.get("role") == "node" or meta.get("nodes_planned"):
        wins.append(("node", "show the lines that make the other machine part of this house (free)"))
    try:
        from xlii.home_brain import brain_label

        label = brain_label(cfg)
    except Exception:  # noqa: BLE001
        label = "the home brain"
    wins.append(("hello", f"hear {label} say hello about this machine (one short paid call)"))
    return wins


def step_first_win(ctx: Context) -> None:
    """Step 8: not "setup complete" — one thing happens, on the owner's line.
    The free wins come first; the brain's own hello is the one paid call and
    runs only on its own yes."""
    wins = _first_wins(ctx)
    pick = ctx.ask(Question("first", "One thing to do now?", tuple(wins) + (("none", "nothing now"),)))
    if pick == "radio":
        ok, said = _radio_on(ctx.look.music)
        if ok:
            ctx.done.append("the radio is on")
            ctx.say(said or "The radio is on.")
        else:
            ctx.say(f"The radio didn't start: {said}. `/play radio start folder={ctx.look.music}` tries again.")
    elif pick == "node":
        if (getattr(ctx.cfg_load(), "onboard", None) or {}).get("role") == "node":
            ctx.say("On the throne:", "  xlii node setup   (names this machine, and prints the line to run here)")
        else:
            ctx.say("On the other machine:", "  pip install xlii", "  xlii onboard --interview   (answer: a node)",
                    "Then here, on the throne:", "  xlii node setup   (names it, and prints the line it needs)")
        ctx.done.append("the node lines shown")
    elif pick == "hello":
        try:
            text = brain_hello(ctx)
        except Exception as e:  # noqa: BLE001 — the reason is said; nothing else ran
            ctx.say(f"The home brain didn't answer: {type(e).__name__}: {e}")
            return
        if text:
            ctx.say(text)
            ctx.done.append("the home brain said hello")


STEPS: tuple[Step, ...] = (
    Step("hello", step_hello),
    Step("brain", step_brain),
    Step("face", step_face),
    Step("keys", step_keys),
    Step("house", step_house),
    Step("box", step_box),
    Step("reach", step_reach),
    Step("extras", step_extras),
    Step("agents", step_agents),
    Step("cards", step_cards),
    Step("first", step_first_win),
)


def run(runner: Runner, *, cfg_load: Callable[[], Any], steps: tuple[Step, ...] = STEPS,
        seen: Optional[Look] = None) -> Context:
    """Run the interview on *runner*. The look is taken once, at the start."""
    ctx = Context(runner=runner, look=seen if seen is not None else look(cfg_load()), cfg_load=cfg_load)
    ran: list[str] = []
    begin = getattr(runner, "begin_step", None)      # a card runner numbers its cards
    try:
        for i, step in enumerate(steps, 1):
            if begin is not None:
                begin(i, len(steps), step.id)
            step.run(ctx)
            ran.append(step.id)
    except Stopped:
        ctx.stopped = True
        ctx.say("Stopped. What you answered is written; run the interview again to go on.")
    patch: dict[str, Any] = {"interview": ran}
    if "brain" in ran:
        # a home brain is set: the install is onboarded, so bare `xlii` opens the
        # chosen face instead of "not onboarded yet" (xlii.launch.onboard_completed)
        from xlii.onboard import _now_iso

        try:
            patch["completed_at"] = (getattr(ctx.cfg_load(), "onboard", None) or {}).get("completed_at") or _now_iso()
        except Exception:  # noqa: BLE001
            patch["completed_at"] = _now_iso()
    try:
        _save_meta(ctx, patch)
    except Exception:  # noqa: BLE001 — the record of the run is a courtesy
        pass
    if ctx.done or not ctx.stopped:
        ctx.say(*closing_lines(ctx))
    finish = getattr(runner, "finish", None)
    if finish is not None:
        finish()
    return ctx


# The last card (owner 2026-11-08: "easier to point to eventual later commands
# a user uses to change brains or workspaces"): what was set, then where each
# thing changes later — commands that exist, checked against the registry.
CHANGE_LATER: tuple[tuple[str, str], ...] = (
    ("xlii onboard --switch", "how xlii opens: face, full screen, terminal"),
    ("/home <provider>", "switch the home brain"),
    ("/model", "see or change the models"),
    ("/config", "keys, brains, budget and the rest"),
    ("/seat", "your agents: add, change, retire"),
    ("/onboard", "this interview again"),
)


def closing_lines(ctx: Context) -> list[str]:
    lines = ["Done:", *(f"  ✓  {d}" for d in ctx.done)] if ctx.done else ["Nothing changed this time."]
    width = max(len(c) for c, _w in CHANGE_LATER)
    return [*lines, " ", "Change any of it later:", *(f"  {c.ljust(width)}   {w}" for c, w in CHANGE_LATER)]


class Stopped(Exception):
    """The owner left the interview mid-question (Esc, a closed prompt). Every
    answer given so far is already written; a later run asks again."""


# Typed at any question, these end the run with what was answered kept (owner,
# 2026-10-27: "the slash command one has no way to exit once you start").
STOP_WORDS = frozenset({"stop", "cancel", "quit", "exit", "/cancel"})


def read_answer(q: Question, raw: str) -> tuple[bool, Any]:
    """One typed line as *q*'s answer: ``(True, value)``, or ``(False, None)``
    when it is not one of the options. Every runner reads answers this way, so
    the same typing gives the same config on every surface. A stop word (a key
    question excepted: a key could be any word) raises :class:`Stopped`."""
    raw = raw.strip()
    if not q.secret and raw.lower() in STOP_WORDS:
        raise Stopped(q.id)
    if q.later and (not raw or raw.lower() == LATER):
        return True, LATER
    if not q.options:
        return (True, raw) if raw else (False, None)
    values = [v for v, _ in q.options]

    def by_number(word: str) -> str:
        # "2" answers the second option (the cards number them, owner
        # 2026-11-08) — unless an option's own value is that word
        if word.isdigit() and word not in values and 1 <= int(word) <= len(values):
            return values[int(word) - 1]
        return word

    if q.multi:
        got = [by_number(w.strip().lower()) for w in raw.split(",") if w.strip()]
        if got and all(w in values for w in got):
            return True, got
    elif by_number(raw.lower()) in values:
        return True, by_number(raw.lower())
    return False, None


def _tail(q: Question) -> str:
    return " [later · stop]" if q.later else " [stop]"


def _choices_hint(q: Question) -> str:
    return "  (one of: " + ", ".join(v for v, _ in q.options) + (", later" if q.later else "") + ")"


class ConsoleRunner(Runner):
    """The CLI's runner: plain lines, ``input()`` (``getpass`` for a key)."""

    def __init__(self, *, out: Callable[[str], None] = print, read: Callable[[str], str] = input,
                 secret: Optional[Callable[[str], str]] = None) -> None:
        import getpass

        self.out, self.read, self.secret_read = out, read, secret or getpass.getpass

    def say(self, lines: list[str]) -> None:
        for line in lines:
            self.out(line)
        self.out("")

    def ask(self, q: Question) -> Any:
        for v, label in q.options:
            self.out(f"  {v:12} {label}")
        tail = _tail(q)
        while True:
            try:
                raw = (self.secret_read if q.secret else self.read)(f"{q.text}{tail} › ")
            except (EOFError, KeyboardInterrupt):
                raise Stopped(q.id) from None
            ok, got = read_answer(q, raw)
            if ok:
                return got
            if q.options:
                self.out(_choices_hint(q))


class SurfaceRunner(Runner):
    """The TUI's and the face's runner (I3): lines go to the session's tape,
    each question to the surface's own prompt (the TUI's modal, the face's
    sheet over the tape) through :func:`xlii.console_prompt.request_line`. A
    key is asked masked. A cancelled prompt stops the run (:class:`Stopped`)."""

    def __init__(self, console: Any) -> None:
        self.console = console

    def say(self, lines: list[str]) -> None:
        for line in lines:
            self.console.print(line, markup=False, highlight=False)
        self.console.print("")

    def ask(self, q: Question) -> Any:
        from xlii.console_prompt import request_line

        for v, label in q.options:
            self.console.print(f"  {v:12} {label}", markup=False, highlight=False)
        tail = _tail(q)
        while True:
            raw = request_line(self.console, f"{q.text}{tail}", secret=q.secret)
            if raw is None:
                raise Stopped(q.id)
            ok, got = read_answer(q, raw)
            if ok:
                return got
            if q.options:
                self.console.print(_choices_hint(q), markup=False, highlight=False)


__all__ = ["BANNER", "BRAINS", "ConsoleRunner", "EVALUATORS", "EXTRA_KEYS", "HELLO", "HINT_TEXT", "hello_lines", "hide_hint", "hint_due", "version_lines", "LATER", "Look",
           "Question", "Runner", "STEPS", "Step", "Stopped", "SurfaceRunner", "read_answer", "SUBSCRIPTIONS", "TAILSCALE_INSTALL", "card_programs", "look", "run",
           "step_box", "step_extras", "step_keys", "step_reach"]
