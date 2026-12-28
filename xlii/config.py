"""Global + per-project configuration."""

from __future__ import annotations

import contextlib
import copy
import fcntl
import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterator, Optional

from xlii.atomicio import write_text_atomic


def global_config_dir() -> Path:
    """Config dir, honoring the XLII_CONFIG_DIR env override (test seam —
    set it before importing xlii and nothing touches ~/.config/xlii)."""
    override = os.environ.get("XLII_CONFIG_DIR")
    if override:
        return Path(override)
    return Path.home() / ".config" / "xlii"


GLOBAL_CONFIG_DIR = global_config_dir()
GLOBAL_CONFIG_FILE = GLOBAL_CONFIG_DIR / "config.json"


def config_file_stamp(path: Optional[Path] = None) -> tuple[str, Optional[tuple[int, int, int]]]:
    """``(path_str, (st_mtime_ns, st_size, st_ino))`` for *path*, or
    ``(path_str, None)`` when absent/unstat-able. Used by ``brain_posture``
    so a running process detects a changed designation on disk with one stat."""
    p = path or GLOBAL_CONFIG_FILE
    try:
        st = p.stat()
        return (str(p), (st.st_mtime_ns, st.st_size, st.st_ino))
    except OSError:
        return (str(p), None)


def _posture_view(disk_dict: dict) -> tuple[Any, Any]:
    """What ``brain_posture.current`` brings in from ``config.json``: the
    posture block and the provider rows."""
    gig = disk_dict.get("gigwork")
    return disk_dict.get("brain_posture"), gig.get("providers") if isinstance(gig, dict) else None


PROJECT_DIR_NAME = ".xlii"
PROJECT_CONFIG_FILE = "project.json"
MANIFEST_FILE = "manifest.json"

# Project Shadow (the journal, Theme B) keeps its raw entries in a dedicated xAI
# Collection named with THIS prefix — distinct from the main project Collection
# ("xlii/<name>", see sync.init_project) so the two never collide and removal
# (A3 `xlii project rm`) can recognize + sweep orphan journal Collections.
# JRN-1 creates them and records the id on project.json (journal_collection_id).
JOURNAL_COLLECTION_PREFIX = "xlii-journal/"

# Reserved key label (in cfg.keys[]) for a key used EXCLUSIVELY by the journal —
# provisioned via `xlii journal key`. The pool keeps it out of the orchestrator +
# worker rotation (pool.primary/acquire) and hands it only to the journal, so the
# journal's LLM spend (rolling summaries + /askjo) is isolated for cost auditing.
JOURNAL_KEY_LABEL = "journal"

# brains B1 (owner, 2026-10-03): defaults are aliases so they never go stale.
# ``latest`` → the newest flagship in the live model list; ``latest-build`` →
# the newest grok-build (cheaper, tuned for code) for the workers and the
# `help` role (/howto self-guide turns), which should stay cheap. The getters
# below resolve them (xlii.brains); a concrete id passes through untouched.
DEFAULT_MODEL = "latest"
DEFAULT_WORKER_MODEL = "latest-build"
DEFAULT_HELP_MODEL = "latest-build"

GLOBAL_API_HOST = "api.x.ai"


def normalize_api_region(region: Optional[str]) -> Optional[str]:
    """Return a safe xAI region label, or raise for values that cannot be a host label."""
    r = (region or "").strip().strip(".").lower()
    if not r or r in {"global", "off", "none"}:
        return None
    if (
        len(r) > 63
        or r.startswith("-")
        or r.endswith("-")
        or not all(ch.isascii() and (ch.isalnum() or ch == "-") for ch in r)
    ):
        raise ValueError(
            "region must be a single ASCII DNS label "
            "(letters, digits, dashes; no leading/trailing dash)"
        )
    return r


def xai_api_host(region: Optional[str] = None) -> str:
    """The bare xAI API host for *region* — ``us-west-2`` → ``us-west-2.api.x.ai``;
    ``None``/empty → the global edge. Unknown-but-DNS-shaped regions are xAI's
    to judge (DNS/TLS fails loudly on a typo); host-invalid values fall back to
    the global edge so config/env mistakes cannot brick process startup."""
    try:
        r = normalize_api_region(region)
    except ValueError:
        r = None
    return f"{r}.{GLOBAL_API_HOST}" if r else GLOBAL_API_HOST
# Conversational / persona chat: the newest flagship. Separate from `help` so
# /howto does not borrow the chat slot by default.
DEFAULT_CHAT_MODEL = "latest"
DEFAULT_RETRIEVAL_MODE = "hybrid"

# Temperature defaults — orchestrator runs warmer (creative planning + tool
# strategy), workers run colder (precise, repeatable execution).
DEFAULT_ORCH_TEMP = 0.7
DEFAULT_WORKER_TEMP = 0.3
DEFAULT_CHAT_TEMP = 0.7


def _resolve_model(model: str) -> str:
    """``latest`` / ``latest-build`` → a concrete id; anything else as-is."""
    from xlii.brains import resolve_model

    return resolve_model(model)


@dataclass
class KeyPair:
    api_key: str
    management_api_key: Optional[str] = None
    label: Optional[str] = None


# Namespace under which chat-key secrets live in the encrypted vault. The vault's
# layout is {namespace: {ref: secret}}; `keys[]` entries reference a secret here
# via `vault_ref`. Keep this stable — changing it strands migrated keys.
VAULT_CHATKEYS_NS = "xlii:chat-keys"


# Single template emitted when the user has no config yet.
# IMPORTANT: management_api_key is intentionally NOT in this file. It lives in
# the encrypted vault (ns ``xlii:xai``, stored with `xlii auth mgmt set`); an
# exported XAI_MANAGEMENT_API_KEY is still read when the vault has none. Never
# plaintext on disk, so it cannot leak through git, backups, or screen-shares.
# All chat keys in `keys[]` are bootstrappable from the management key and are
# easily revocable via `xlii bootstrap --revoke`.
CONFIG_TEMPLATE = {
    "_comment": (
        "REQUIRED for an xAI pool: store the management key once with "
        "`xlii auth mgmt set` (input hidden, encrypted in the vault). It is the "
        "only privileged credential and never lives in this file; an exported "
        "XAI_MANAGEMENT_API_KEY is still read when the vault has none. "
        "Run `xlii setup` to provision chat keys; they will be saved here. "
        "`pricing` is optional — fill in per-model rates from your xAI dashboard."
    ),
    "orchestrator_model": DEFAULT_MODEL,
    "worker_model": DEFAULT_WORKER_MODEL,
    "chat_model": DEFAULT_CHAT_MODEL,
    "help_model": DEFAULT_HELP_MODEL,
    "model": DEFAULT_MODEL,
    "orchestrator_temperature": DEFAULT_ORCH_TEMP,
    "worker_temperature": DEFAULT_WORKER_TEMP,
    "chat_temperature": DEFAULT_CHAT_TEMP,
    "retrieval_mode": DEFAULT_RETRIEVAL_MODE,
    "claim_gates": "warn",
    "team_id": "",
    "region": None,
    "keys": [],
    "max_tool_iterations": 20,
    "max_chat_tool_iterations": 8,
    "max_worker_iterations": 10,
    "editor": "",
    "image_editor": "",
    "browser": "",
    "tui_terminal": "",
    "tui_terminal_cwd": "project",
    "tui_terminal_cwd_path": "",
    "fallback_persona": "",
    "max_parallel_workers": 8,
    "model_profiles": {},
    "worker_models": {},
    "loop_defaults": {
        "merge_judge": "merge",
        # No "gap" key: the gap review is off until the owner names a text
        # judge (proposals/gap-review.md, "Off by default"). xai-verify uses
        # tools, so a "gap": "xai-verify" is read as the merge text judge.
    },
    # Judge profiles: cross-vendor verdicts for /consult and loop judges. The
    # simple shape is a BINDING to the gigwork registry — {"kind":
    # "cross_vendor", "gig": "<provider>"} resolves endpoint/key/model from
    # gigwork.providers at call time (written by /consult --set-to <name>).
    # Inline provider/model/api_key_env profiles (below) remain for
    # hand-rolled setups.
    "judges": {
        "merge": {
            "kind": "cross_vendor",
            "gig": "auto",
            "tier": "cross_org",
            "description": "cross-vendor vetting (auto-selects a configured gig provider, or bind with /consult --set-to <provider>)",
        }
    },
    # Reference only — ignored by xlii (the leading "_" keeps it out of `judges`).
    # /consult and /loop are NOT locked to any vendor: bind a gigwork provider
    # with `/consult --set-to <name>`, or copy one of these into `judges` above
    # and point `consult.default_judge` at its name.
    "_judge_examples": {
        "openai": {"kind": "cross_vendor", "provider": "openai",
                   "model": "gpt-5", "api_key_env": "OPENAI_API_KEY"},
        "anthropic": {"kind": "cross_vendor", "provider": "anthropic",
                      "model": "claude-sonnet-5", "api_key_env": "ANTHROPIC_API_KEY"},
        "gemini": {"kind": "cross_vendor", "gig": "gemini"},
        "xai": {"kind": "cross_vendor", "provider": "xai",
                "model": "grok-4", "api_key_env": "XAI_CONSULT_KEY"},
        "kimi": {"kind": "cross_vendor", "gig": "kimi"},
        "meta-muse": {"kind": "cross_vendor", "gig": "meta-muse"},
        "ollama": {"kind": "cross_vendor", "gig": "ollama"},
    },
    "max_file_bytes": 1_000_000,
    "pricing": {
        # Fill in per-model rates from your xAI dashboard (USD per million tokens).
        # "grok-build-0.1": {"input_per_million": 1.0, "output_per_million": 2.0},
    },
    # Public browser gate (serve-public). base_url is REQUIRED for --public.
    "serve": {
        "public": {
            "base_url": "",
            "code_ttl_s": 300,
            "session_ttl_s": 28800,
            "idle_timeout_s": 1800,
            "away_timeout_s": 60,
            "max_sessions": 3,
            "closed_door": False,
            "redirect_off_url": "",
            "face_default": True,
        },
    },
    # Gigwork: named non-xAI worker brains (proposals/gigwork.md). Easiest via
    # `/gigwork add <preset>` (kimi · deepseek · anthropic · gemini ·
    # huggingface · openrouter · groq · together · mistral · fireworks ·
    # openai · ollama) — or by hand as below. Keys come ONLY from the
    # environment via api_key_env — inline api_key is refused. "defaults.allow"
    # is what the ORCHESTRATOR may hire; /gigwork (the human) can hire any
    # configured provider.
    "gigwork": {
        "providers": {
            # "kimi": {"kind": "openai_compat",
            #          "base_url": "https://api.moonshot.cn/v1",
            #          "api_key_env": "KIMI_API_KEY",
            #          "model": "moonshot-v1-128k"},
            # Optional per-provider keys: "temperature" pins a sampling value
            # (omitted = the endpoint's default), and "cache" (true|false|"auto")
            # controls anthropic-style cache_control marks — "auto" sends them
            # for api.anthropic.com only (server-side cachers need nothing).
            # "pricing": {"input_per_million": …, "output_per_million": …,
            # "cached_input_per_million": …} bills this provider's turns at its
            # own USD rates (else cfg.pricing[model]); /gigwork add --price IN/OUT.
            # Optional "cache_write_input_per_million" (5m) and
            # "cache_write_1h_input_per_million" price prompt-cache writes
            # (anthropic_native; 1h alone-absent = the 5m rate × 1.6; both
            # absent = input × 1.25 at 5m, × 2 at 1h).
            # "cache_ttl": "5m" (default) | "1h" — anthropic_native only: the
            # TTL of the cached tools + system rail (home.cache_ttl overrides
            # it for the sitting's own larynx only, never workers or jobs).
            # "mid_system": true | false — anthropic_native only: send the
            # per-turn tail as a mid-conversation system message (omitted =
            # the model decides: Opus 5/5.5/4.8, Fable 5/5.1, Mythos 5/5.1 —
            # on api.anthropic.com only; any other base_url defaults off).
        },
        # What the ORCHESTRATOR may hire via dispatch — toggled by
        # /gigwork allow|deny <name>; empty = the agent hires nothing.
        # Optional G4 pin for heavy investigate hops: a provider name
        # (`investigate_gig`) or a jam name (`investigate_jam`) —
        # not both. Call-site gig=/jam= on request_deep_search still
        # wins. Omitted = home worker.
        # "investigate_gig": "kimi",
        # "investigate_jam": "second-opinion",
        "defaults": {"allow": []},
        # Named multi-brain presets (/jam, nested /gigwork jam). Stock
        # second-opinion/debate/scout ship in code; entries here add or
        # override by name (easiest via /jam add <name>
        # <backend[:kit][@model]>…). write is locked false. A member
        # "model" overrides the provider's model for that member only.
        # "jams": {"my-crew": {"members": [{"backend": "xai", "kit": "explore"},
        #                                     {"backend": "kimi", "kit": "explore",
        #                                      "model": "kimi-k2-turbo"}],
        #             "merge": "synth_conflicts", "max_parallel": 2,
        #             "write": false}},
    },
}


# Defaults for [serve.public] — mirrored in CONFIG_TEMPLATE above.
DEFAULT_SERVE_PUBLIC_CODE_TTL_S = 300
DEFAULT_SERVE_PUBLIC_SESSION_TTL_S = 28800
DEFAULT_SERVE_PUBLIC_IDLE_TIMEOUT_S = 1800
DEFAULT_SERVE_PUBLIC_AWAY_TIMEOUT_S = 60
DEFAULT_SERVE_PUBLIC_MAX_SESSIONS = 3
DEFAULT_SERVE_PUBLIC_FACE_DEFAULT = True

MISSING_SERVE_PUBLIC_BASE_URL = (
    "serve --public requires serve.public.base_url in config.json "
    '(e.g. "https://your.domain"). Set it under the serve.public block — '
    "the entry page is operator-served content on your own domain."
)

MISSING_SERVE_PUBLIC_REDIRECT_OFF_URL = (
    "serve.public.closed_door requires serve.public.redirect_off_url in "
    'config.json (e.g. "https://example.org") — the 302 target for a GET / '
    "carrying neither a live grant nor a live ?code=."
)


def _serve_public_int(pub: dict[str, Any], key: str, default: int) -> int:
    """Coerce a serve.public numeric key; non-positive / missing → default."""
    raw = pub.get(key, default)
    if isinstance(raw, bool):   # bool is an int subclass; true → 1 is a silent trap
        return default
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return default
    return val if val > 0 else default


def _serve_public_int_nonneg(
    pub: dict[str, Any], key: str, default: int,
) -> int:
    """Like ``_serve_public_int`` but ``0`` is valid (e.g. face_linger_s off)."""
    if key not in pub:
        return default
    raw = pub.get(key)
    if isinstance(raw, bool):
        return default
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return default
    return val if val >= 0 else default


_MISSING = object()


def _merge3(base: dict, mine: dict, theirs: dict) -> dict:
    """Three-way merge for save(): a key mine changed from base takes mine (all three dicts → recurse); a key mine left equal to base keeps theirs (incl. keys only theirs has); a key base had and mine deleted is deleted; lists/scalars are whole values."""
    result = copy.deepcopy(theirs)
    for key in list(base) + [k for k in mine if k not in base]:
        b = base.get(key, _MISSING)
        m = mine.get(key, _MISSING)
        if m is not _MISSING and b is not _MISSING and m == b:
            continue
        if m is _MISSING:
            result.pop(key, None)
            continue
        t = theirs.get(key, _MISSING)
        if (b is _MISSING or isinstance(b, dict)) and isinstance(m, dict) and isinstance(t, dict):
            result[key] = _merge3(b if isinstance(b, dict) else {}, m, t)
        else:
            result[key] = copy.deepcopy(m)
    return result


@contextlib.contextmanager
def _global_config_lock() -> Iterator[None]:
    """Blocking flock around one read-modify-write of config.json."""
    lock_path = GLOBAL_CONFIG_FILE.with_name("config.json.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _read_global_config_on_disk() -> Optional[dict]:
    """Read GLOBAL_CONFIG_FILE as a dict; None when it is missing, unreadable
    or not an object — save() then writes the whole object, never a merge onto
    nothing (which would keep only this session's changes and drop the rest)."""
    if not GLOBAL_CONFIG_FILE.exists():
        return None
    try:
        data = json.loads(GLOBAL_CONFIG_FILE.read_text())
    except Exception:
        return None
    return data if isinstance(data, dict) else None


# config keys renamed: old name → new name (a saved file keeps loading)
_RENAMED_KEYS = {"xai_docs": "provider_docs"}


@dataclass
class GlobalConfig:
    """All credentials and tunables live here. One file, one source of truth.

    Keys are listed in `keys[]`; the first entry is the primary (used for
    sync + the main agent). Workers round-robin through the rest. A top-level
    `management_api_key` is resolved by ``xlii.vault.management_key``: the
    encrypted vault (ns ``xlii:xai``) first, the XAI_MANAGEMENT_API_KEY
    environment variable second. It is intentionally NOT loaded from
    config.json — that one credential is privileged (creates other keys,
    manages collections) and never lives in plaintext. Chat keys in `keys[]` can be auto-provisioned via
    `xlii setup` and are revocable via `xlii bootstrap --revoke`.
    """
    keys: list = field(default_factory=list)            # list[dict] | list[str]
    management_api_key: Optional[str] = None             # default for all entries
    team_id: Optional[str] = None                        # for bootstrap key creation
    model: str = DEFAULT_MODEL                           # legacy fallback
    orchestrator_model: Optional[str] = None             # main agent model
    worker_model: Optional[str] = None                   # subagent model
    chat_model: Optional[str] = None                     # persona / conversational chat model
    help_model: Optional[str] = None                     # /howto (and help-surface) model
    # The system agents' standard brain (brains B1): one choice at onboarding,
    # every seat whose brain is ``pool`` runs on it. A brain spec —
    # model:<id> · gig:<provider> · home. Unset = model:latest.
    system_brain: str = ""
    # Soft caps (brains B5): {"agent:iris": {"day": 3}, "brain:gig:x":
    # {"month": 20}} in USD. Crossing one raises a hint; nothing is stopped.
    brain_budgets: dict = field(default_factory=dict)
    # The tier table (brains B2): {"muse": {"brain": "gig:meta-muse"}} — name
    # → brain (model:<id> · gig:<provider> · home), strategy (single |
    # deep-search, xAI models only), label. Rows add to or replace the
    # built-in fast / expert / heavy; `/tier muse` and `>>muse …` use them.
    brain_tiers: dict = field(default_factory=dict)
    # porter's caps (proposals/porter.md guard 9) — the owner's, in this file,
    # which no seat may write (seat_caps.refuse_path): adds a day (counted
    # from porter's ledger), GB an add (a .torrent before the RPC, a magnet at
    # resume once its size is known), and the seed ratio set on every add.
    porter_adds_per_day: int = 10
    porter_gb_per_add: float = 20.0
    porter_seed_ratio: float = 1.0
    # W2: a search result Prowlarr serves as a link is fetched (a "grab": Prowlarr
    # asks the indexer with the owner's passkey and counts it) only by an
    # approved add — at most this many a day, counted from porter's ledger.
    porter_grabs_per_day: int = 20
    # The hf-intake card (2026-10-29): the shelf a Hugging Face repo lands on
    # (<root>/<org>/<repo>/, datasets under <root>/datasets/) — empty means
    # ~/.xlii/models — and an optional GB cap a repo; 0 = no cap, the shelf's
    # free space decides (the owner keeps big models on a NAS).
    hf_models_dir: str = ""
    porter_hf_gb_per_add: float = 0.0
    # The Transmission RPC porter's card speaks to: loopback only (127.0.0.1,
    # ::1 or localhost — anything else is refused by name, even from here).
    transmission_rpc_host: str = "127.0.0.1"
    transmission_rpc_port: int = 9091
    # The Prowlarr porter's search card speaks to (proposals/porter.md W2):
    # loopback only, like the RPC above; the API key is in the vault (ns
    # prowlarr). url_base is Prowlarr's own "URL Base" setting ('' or /prowlarr).
    prowlarr_host: str = "127.0.0.1"
    prowlarr_port: int = 9696
    prowlarr_url_base: str = ""
    # porter W3: the port sockseek listens on for Soulseek peers during a run
    # (its own default, 49998 — not Nicotine+'s 2234, so both can run); 0 runs
    # it with no listener (no-listen: only peers that accept a connection from
    # this box can send). A run shares nothing either way.
    soulseek_listen_port: int = 49998
    # porter W4 (review M1): the folders the owner lets porter PUSH from beyond a
    # seat's own downloads/ and desk/ — absolute paths (~ allowed), set here only
    # (no seat writes this file); empty by default: porter's proposals push from
    # the asking seat's own area, or from one of these.
    porter_push_from: list = field(default_factory=list)
    # G2 review L7: the yt-dlp card's looks (info, transcript) a seat may make a
    # day, all seats together, counted under the config dir (no seat writes
    # it); the owner's own /play line and a job the owner posted do not count.
    ytdlp_looks_per_day: int = 50
    # How /agy and delegate_harness drive Google Antigravity
    # (proposals/antigravity-google-parity.md §1.5.3): "cli" (the default) is
    # the agy CLI over xlii's ACP bridge; "sdk" runs the turn in-process on the
    # google-antigravity SDK (xlii/harness/agy_sdk.py) when it imports, a
    # Gemini model is asked for and a Gemini API key is stored — otherwise the
    # CLI runs, with one line saying why.
    agy_driver: str = "cli"
    # Mojo's operator hand (proposals/mojo-operator-hand.md O1): at the local
    # desk (the face's own window, the box, the REPL) Mojo's own turn holds
    # bash, read_file, glob and grep. Off by default. Every tier
    # above read-only still asks, and the secrets read wall still stands.
    mojo_operator_hand: bool = False
    orchestrator_temperature: float = DEFAULT_ORCH_TEMP
    worker_temperature: float = DEFAULT_WORKER_TEMP
    chat_temperature: float = DEFAULT_CHAT_TEMP
    retrieval_mode: str = DEFAULT_RETRIEVAL_MODE
    # Turn-receipts / claim gates (turn-receipts-claim-gates P2):
    #   warn (default) — P0 edit-claim warning + receipt line on verify/publish
    #   strict         — receipt line on ANY unsubstantiated gate (edit too)
    #   off            — no claim warnings; receipts still record quietly
    claim_gates: str = "warn"
    # When on (and TYPESAFE_API_KEY present), the claim-check regex becomes a
    # CANDIDATE trigger: a calibrated evaluator noul confirms the reply
    # actually claims the action before warning — killing the "file-disjoint
    # vectors" false-positive class. Off = the regex verdict stands
    # (byte-identical to before). Opt-in: it spends one cheap evaluator call
    # per triggered candidate. See agent_stats._claim_survives_confirm.
    claim_check_confirm: bool = False
    # The evaluator backend /panel grid, lint rubrics and the claim check ask
    # (xlii/evaluator.py get_backend): typesafe | clef | gemini | a registered
    # name. Empty = typesafe, as before. The watch's scoring reads its own
    # watch.evaluator.
    evaluator_backend: str = ""
    # The routing check beside each of Mojo's turns (proposals/house-map.md
    # M2): "" / off · local (code, free) · an evaluator backend (typesafe =
    # Jev, clef, gemini, a registered name). It only ever leaves a hint.
    routing_evaluator: str = ""
    # Paranoid mode P1: more strings a redacted brain never sees (names, a
    # client, a project codename) — beside the home path, user, host and the
    # house's addresses, which xlii/redact.py finds itself.
    redact_also: list = field(default_factory=list)
    max_file_bytes: int = 1_000_000
    # Tool output larger than this spills to .xlii/scratch/tool-output/ (full text
    # preserved on disk; the tool returns a head+tail preview + path). The agent
    # reads slices with read_file offset/limit — "dynamic context" (cursor-workflows
    # A2). Set 0 to disable spill (fall back to lossy inline truncation).
    tool_output_spill_threshold: int = 8192
    max_tool_iterations: int = 20
    # Tighter tool-loop cap for conversational turns (persona chat, the /mojo &
    # phone mouth): a chat reply should answer fast, not spiral through the full
    # coding budget of tool round-trips. Coding turns keep max_tool_iterations.
    max_chat_tool_iterations: int = 8
    max_worker_iterations: int = 10
    max_parallel_workers: int = 8
    pricing: dict = field(default_factory=dict)          # model -> {input_per_million, output_per_million}
    models_detected_at: Optional[str] = None             # ISO ts; set by `xlii setup` auto-detection
    # xAI API region — pins the chat/media/collections plane to a regional edge
    # ("us-west-2" → us-west-2.api.x.ai). None/"" = the global edge (api.x.ai).
    # Regional edges are independent ingress points, so pinning one rides out a
    # flapping global edge (2026-07-16 outage) and keeps traffic in-region. The
    # XAI_REGION env var overrides per-shell; the management API host is a
    # separate plane and never regionalized here.
    region: Optional[str] = None
    # Optional cross-vendor "second opinion" provider for /consult. Deliberately
    # NOT the primary (xAI) vendor — the whole point is an independent model.
    # Shape: {"provider": "anthropic"|"openai"|"xai", "model": str, "api_key_env": str}.
    secondary_ai: dict = field(default_factory=dict)
    # Autonomous loop (L0+): defaults and named judge profiles.
    loop_defaults: dict = field(default_factory=dict)
    judges: dict = field(default_factory=dict)
    # The browser's work posture rules (agent-browser-drive P2):
    # {"sites": {host: "auto"|"ask"}, "deny_paths": {host: ["/billing", …]}}.
    # Empty = no site may be worked; reading is unaffected.
    browser_work: dict = field(default_factory=dict)
    # /consult default judge profile name (falls back to legacy secondary_ai).
    consult: dict = field(default_factory=dict)
    # Auto-discover skills installed by other Agent-Skills tools (grok-build's
    # ~/.grok/skills, Claude Code's ~/.claude/skills + plugin skills). Imported
    # skills sit below xlii's own in precedence. Set false to disable.
    import_foreign_skills: bool = True
    # TUI doorway hotkey modifier (commander mode). Alt-<letter> opens/toggles a content type in
    # Pane 2 (S skills · D docs · M marks · I images · F files); some terminals grab Alt for their
    # own menus, so the modifier is configurable — e.g. "alt", "ctrl+alt", "ctrl+shift+alt". A future
    # Options-menu panel flips this live (App.set_hotkey_modifier persists it here).
    tui_hotkey_modifier: str = "alt"
    # TUI app theme — the Textual color palette (e.g. "textual-dark", "nord", "gruvbox"). Empty means
    # leave Textual's default. Options → Theme… (the Themes panel) sets this live; App._apply_theme
    # validates against the running app's available themes and persists it here.
    tui_theme: str = ""
    # Face web skin (dark | light | slate | mojo | pack:<name>). Empty = client
    # default. Options → skins on the face persists here — localStorage does
    # not survive a Tauri relaunch. Pack ids are namespaced so they never
    # shadow the four compiled skins.
    face_skin: str = ""
    # Options → F-keys strip (Face + TUI). True = visible. Survives relaunch.
    face_fkeys: bool = True
    face_menubar: bool = True   # panel-hub H3: the top menu is optional chrome; the hub is not
    # panel-hub H4: mode → resident agent. {"howto": "howie"} is the stock default
    # (applied when the key is absent); "code" names the seat whose voice rides the
    # code rail as an overlay (xlii/code_overlay.py). Empty = nameless code.
    mode_seats: dict = field(default_factory=dict)
    # Face Options → Bold type. False = browser weight; True = terminal-bold.
    face_bold: bool = False
    # Face Options → Autosnap / Show background. Kept HERE, not only in the
    # webview's localStorage: the desktop face loads from a fresh ephemeral
    # port each launch, so its origin (and its storage) is new every time and
    # a browser-only pref resets on restart (punch-list item 3, 2026-09-28).
    face_autosnap: bool = False
    face_background: bool = True
    # The tape background (2026-10-03, xlii/serve_face/backdrops.py): "skin"
    # = the theme's own stamps and texture; a pairing name = the owner's
    # talk / lab images over any skin. face_background=false is "off".
    face_backdrop: str = "skin"
    # The watch engine (proposals/watch-engine.md): {"kinds": ["market"],
    # "sources": {"news": {"every_s": 1800, "daily_cap": 200, "enabled": true}}}.
    # Empty = the engine's defaults (market kind on; news + quote sources).
    watch: dict = field(default_factory=dict)
    # The buglog's report mark (proposals/buglog.md B1), machine-wide:
    # {"report": true, "screenshot": false, "box": false, "box_argv": false,
    #  "keys": false, "keys_seconds": 30}. Empty = those defaults
    # (xlii/buglog_report.py DEFAULTS). A switch that is off means a report
    # never takes that layer.
    buglog: dict = field(default_factory=dict)
    # The radio (proposals/radio.md R0): {"port": 8740, "idle_minutes": 30,
    # "allow": ["a peer or user shared in from another tailnet"], "deny": [...],
    # "only_mine": false}. Empty = those defaults (xlii/radio.py settings):
    # any device in the owner's tailnet may listen, nothing outside it.
    radio: dict = field(default_factory=dict)
    # Speech-to-text (proposals/antigravity-google-parity.md §3.1, xlii/stt.py):
    # {"engine": "auto"|"xai"|"gemini"|"device", "model": "", "whisper_model":
    # "<a ggml model file for whisper.cpp>"}. Empty = auto: the xAI key, else
    # the Gemini key, else a local Whisper.
    stt: dict = field(default_factory=dict)
    # Pairings: {"a": {"talk": "~/Pictures/x.png", "lab": "y.jpg",
    # "fit": "stamp|cover|tile", "opacity": 0.12, "texture": "keep|drop"}};
    # a relative path is under <config>/backdrops/.
    face_backdrops: dict = field(default_factory=dict)
    # The desk hub's open state and width (px; 0 = the stock 220), for the
    # same reason: the webview's storage is new every launch.
    face_hub_open: bool = False
    face_hub_width: int = 0
    # The hub's icon strip (2026-09-30): closed, the hub folds to a thin
    # column of icons instead of vanishing (False = hide it entirely), and a
    # picked row can fold it back to the strip (off by default: it stays open).
    face_hub_strip: bool = True
    face_hub_close_on_select: bool = False
    # Hired seats on the edge opposite the hub (2026-10-03). Off removes the
    # rail; @seat and the roster stay. Default on, same as the hub strip.
    face_agent_strip: bool = True
    # The face's mode after a command (owner, 2026-09-30): "" = follow what
    # the command does (a code project lands in lab), "chat" = always snap back
    # to talk, "code" = always snap back to lab. Only the explicit mode verbs
    # (/code, /chat) and the user's own flip (Ctrl+M, the chip) move off it.
    face_snap_mode: str = ""
    # The two-pane split you last dragged: the left column's % of the
    # workspace (0 = none yet; the panel-width knob or the default applies).
    face_split_pct: int = 0
    # Face Config → on exit (owner, 2026-09-29: convenience for the final
    # debugging passes, keep things clean). Both OFF by default.
    #   forget mojo — the same wipe as /forget, for the desk's Mojo (its saved
    #                 turns); DELETES that talk history.
    #   clear tape  — the same as /cls / Clear stream: the tape starts empty on
    #                 the next launch; the talk files on disk stay.
    face_forget_mojo_on_exit: bool = False
    face_clear_tape_on_exit: bool = False
    # CC'ing a seat in a message to Mojo ("can you have @sarah find out…"):
    # minutes before Mojo nudges about a job that hasn't landed (xlii/cc_watch.py).
    # 0 = never nudge (it still reports when the job lands). Owner, 2026-09-29.
    cc_followup_minutes: int = 15
    # Desk admin's idle auto-lock (owner 2026-10-28, xlii/admin_lock.py):
    # `/admin unlock` lapses after this many minutes with no owner input.
    # 0 = never auto-lock (`/admin lock` still ends it).
    admin_idle_minutes: int = 15
    # muc-wire-hygiene H2 — OPERATOR DECIDES: a borrower's text whose strip
    # removed this many injection-class codepoints (an absolute count, before
    # the strip) is quarantined instead of reaching a lent seat
    hygiene_quarantine_credibility: int = 3
    # Sticky chat reasoning tier across sessions (auto|fast|expert|heavy|off).
    # Copied onto SessionState at boot; ``/tier`` and the config pane write it back.
    chat_tier: str = "auto"
    # Preferred external editor for /edit, wiki, docs, browse (command line, e.g. "code -w").
    # Empty → use $EDITOR, then $VISUAL, then vi (see xlii/editor.py).
    editor: str = ""
    # Preferred image editor (gimp, krita, …). Empty → OS opener (xdg-open).
    image_editor: str = ""
    # Preferred desktop browser for OS-fallback URL opens (your Firefox, etc.).
    # Empty → webbrowser / xdg-open. This is NOT the research browser — a
    # controllable AI window is always Chromium we launch (CDP). See
    # xlii/agent_browser.py.
    browser: str = ""
    # Name of the mobile journal (mojo). Empty = mojo. Set by setup or ``/name``.
    # This is a spelling of the one default persona — not a picker of others.
    fallback_persona: str = ""
    # Transcript paper polarity (Track C): ``dark`` or ``light``. Independent of ``tui_theme``
    # (trim/chrome). Options → Config… canvas row cycles this live; Screen + ``#log`` paper CSS
    # follows. Themes list is filtered to matching polarity for contrast.
    tui_canvas: str = "dark"
    # Preferred terminal emulator for Tools → New terminal. A command string;
    # an optional "{cwd}" token is substituted with the dest path (e.g. "kitty",
    # "kitty -d {cwd}", "wezterm start --cwd {cwd}"). Empty → auto-detect
    # (x-terminal-emulator, gnome-terminal, …), which can pick the wrong one
    # on some systems (e.g. zutty via the Debian alternative).
    tui_terminal: str = ""
    # Where New terminal lands: project (live desk) | home (~) | root (/) | custom.
    tui_terminal_cwd: str = "project"
    # Folder used when tui_terminal_cwd is custom. Empty custom falls back to project.
    tui_terminal_cwd_path: str = ""
    # Preferred side for the docked panel beside the transcript (left|right).
    # Options → Config… and ``/panel --set`` persist here; restored on TUI/face.
    tui_panel_side: str = "right"
    hub_side: str = "left"   # panel-hub H6: the face's hub sidebar — left (default) or right
    # Default side-dock width as a percent of the workspace (face). 0 = auto
    # (~280px). Cycle 25/33/50/60/70 so "50%" is actually half the window.
    panel_width_pct: int = 0
    # Home hub: open a row in this panel (back works) or the other panel
    # (hub stays, tape may move). ``this`` | ``other``.
    hub_open: str = "this"
    # DNA read: the four providers' official docs MCP servers (xAI,
    # Anthropic, OpenAI, Google) as a first-class agent tool. Default on —
    # this is how the house brain looks up how the brains it drives
    # actually run. Set false to hide ``provider_docs`` (offline, or when
    # the docs servers are unreachable). Not a marketplace of MCP servers.
    # Was ``xai_docs`` (xAI only) until 2026-11-09; that key still loads.
    provider_docs: bool = True
    # Remote-filesystem connections for the ftp:// / sftp:// provider (see
    # xlii/remotefs.py). Non-secret fields only — name -> {host, port, user,
    # protocol (ftp|ftps|sftp), vault_ref?, key_path?, insecure?}; the password /
    # SSH passphrase lives encrypted in the vault under the xlii:ftp namespace,
    # keyed by vault_ref (the exact split chat keys use).
    ftp_connections: dict = field(default_factory=dict)
    # Fabric node roster (the mojo's node→center pull, xlii/fabric.py + `xlii
    # fabric`). name -> {remote (an ftp_connections name that reaches the node),
    # chat_state? (remote path to the node's ~/.xlii/chat, default '.xlii/chat'),
    # persona? (default persona to pull, default 'mojo')}. The node name is the
    # provenance tag on pulled turns and should match the node daemon's
    # [daemon] node_name. No secrets here — the sftp secret lives in the vault
    # under the referenced ftp_connections entry.
    fabric_nodes: dict = field(default_factory=dict)
    # The throne's children on nodes (xlii/node_keys.py, `xlii node setup
    # --mint-xai`): node name -> {name (on xAI), api_key_id, expire_time, minted,
    # qps, qpm}. Ids and names only — the secret was shown once and lives in the
    # node's own vault; `xlii keys prune` protects what is listed here.
    node_children: dict = field(default_factory=dict)
    # The ids of keys a node holds that the throne did not mint (xlii/
    # house_switch.py, `xlii node setup <node> --anthropic-key-id`): node name
    # -> {"anthropic": "apikey_…"}. Ids only; `/dark <node> --cut` sets exactly
    # these inactive (mojo-everywhere H1).
    node_key_ids: dict = field(default_factory=dict)
    # Seconds between throne auto-pulls (chat open / mojo turn). 0 = off.
    # Manual ``xlii fabric pull`` always runs and refreshes the stamp.
    fabric_pull_interval_s: int = 900
    # Email accounts (IMAP/SMTP descriptors). Secrets live in the vault under
    # vault_ns (e.g. email:personal); config holds host/port/user only.
    email_accounts: dict = field(default_factory=dict)
    # Named model profiles (build / reason / economy / vision + user extensions).
    # Built-ins always exist; entries here override or add profiles.
    model_profiles: dict = field(default_factory=dict)
    # Per subagent role model overrides (explore / bash / general / verify / …).
    worker_models: dict = field(default_factory=dict)
    # Public serve gate (serve-public P0): nested serve.public block.
    # Shape: {"public": {"base_url": str, "code_ttl_s": int, "session_ttl_s": int,
    #                   "idle_timeout_s": int, "away_timeout_s": int,
    #                   "max_sessions": int,
    #                   "closed_door": bool, "redirect_off_url": str,
    #                   "face_default": bool}}.
    # ``base_url`` is REQUIRED when ``xlii serve --public`` is used;
    # ``redirect_off_url`` is REQUIRED when ``closed_door`` is on.
    # ``face_default`` (default on) lands a granted GET / on /face/.
    serve: dict = field(default_factory=dict)

    # Gigwork provider registry: {"providers": {name: {kind, base_url,
    # api_key_env, model}}, "defaults": {"allow": [name, ...]}}. Parsed and
    # validated by xlii.chat_backend (gig_providers / gig_allowlist) — this
    # field only makes the block a known key so load/save round-trips it.
    gigwork: dict = field(default_factory=dict)
    # Orchestrator larynx (open-home P2): ``provider`` is the reserved builtin
    # ``xai`` or a ``gigwork.providers`` name; ``workers`` is ``pool`` | ``home``.
    home: dict = field(default_factory=dict)
    # Brain posture designations (proposals/one-provider.md F1): {"one":
    # {"provider", "model"?, "strict"?}, "paranoid": {"provider", "model"?}}.
    # Set once in calm weather (`xlii brain designate`); read and validated by
    # xlii.brain_posture. The position itself is a state file, never here.
    brain_posture: dict = field(default_factory=dict)
    # Global memory plane config (open-home P1d). Never named ``storage`` — that
    # word is the per-project field and ``xlii.storage`` LocalIndex.
    memory: dict = field(default_factory=dict)
    # Install wizard preferences (``xlii onboard``). Shape:
    # {"version": 1, "completed_at": ISO, "intent": "xai"|"foreign"|"local",
    #  "default_project_storage": "collections"|"local"|"pinecone"}.
    onboard: dict = field(default_factory=dict)
    # Farm jobs (named advisory ads a node may pick up). Shape:
    # {"offers": ["explore"], "gig": "kimi", "node": "kimi-laptop",
    #  "projects": {"my-project": "/path"}, "board": "/optional/jobs/dir",
    #  "muc": "jobs@conference.home.example"}.
    # Empty offers = this box never claims (still observes the MUC if set).
    # Overlay (Tailscale) is optional. MUC is not OMEMO — members-only room.
    jobs: dict = field(default_factory=dict)
    # House XMPP (Prosody). Shape:
    # {"domain": "home.xlii-remote.com", "admin_remote": "cloudbox",
    #  "accounts": {"me": {"jid": "me@…", "role": "me"}}}.
    # Passwords live in the vault (xlii:xmpp), never here. The rider mints
    # JIDs with `xlii jid add`; in-band registration stays off.
    xmpp: dict = field(default_factory=dict)
    # The coding router (proposals/coding-router.md): a conductor seat's steps
    # across the owner's lanes. Shape: {"seats": ["sarah"], "mode":
    # "availability"|"auto"|"fine-tune", "lanes": ["cursor", "codex",
    # "api:anthropic"], "prefer": {"tests": ["codex"]}, "limits":
    # {"api_usd_per_day": 3.0, "ask_before_api": false}}. Parsed and written
    # by xlii.coding_router; empty (no seats) = off.
    coding_router: dict = field(default_factory=dict)

    def effective_judges(self) -> dict[str, Any]:
        """Named judge profiles, with legacy secondary_ai migrated to consult."""
        out: dict[str, Any] = dict(self.judges or {})
        sec = self.secondary_ai or {}
        consult_name = (self.consult or {}).get("default_judge", "consult")
        if sec.get("provider") and consult_name not in out:
            out[consult_name] = {
                "kind": "cross_vendor",
                "mode": "verify",
                "provider": sec.get("provider"),
                "model": sec.get("model", ""),
                "api_key_env": sec.get("api_key_env", ""),
                "tier": "cross_org",
                "description": "legacy secondary_ai (/consult)",
            }
        return out

    def consult_profile(self) -> dict[str, Any]:
        """Resolve the judge profile used by /consult."""
        judges = self.effective_judges()
        name = (self.consult or {}).get("default_judge", "consult")
        if name in judges:
            return judges[name]
        raise RuntimeError(
            'secondary AI not configured. Add a judges profile or secondary_ai block to '
            '~/.config/xlii/config.json'
        )

    def onboard_completed(self) -> bool:
        return bool((self.onboard or {}).get("completed_at"))

    def launch_preferences(self) -> dict:
        from xlii.launch import launch_spec

        return launch_spec(self)

    def default_project_storage(self) -> str:
        """Default ``project.storage`` for ``xlii init`` / ``xlii new`` when unset.

        Reads ``onboard.default_project_storage`` when present; otherwise xAI home
        defaults to ``collections`` and foreign home to ``local``.
        """
        block = self.onboard or {}
        val = str(block.get("default_project_storage") or "").strip().lower()
        if val in ("collections", "local", "pinecone", "gemini", "drive"):
            return val
        from xlii.chat_backend import home_is_xai

        return "collections" if home_is_xai(self) else "local"

    def orchestrator(self) -> str:
        """Model used by the main agent. Falls back to `model`."""
        return _resolve_model(self.orchestrator_model or self.model)

    def worker(self) -> str:
        """Model used by dispatched workers. Falls back to orchestrator/model."""
        return _resolve_model(self.worker_model or self.orchestrator_model or self.model)

    def chat(self) -> str:
        """Model for persona / conversational chat. Defaults to a general
        chat-class model (not the code build-model). /howto uses :meth:`help`
        instead so help stays on the cheap slot."""
        return _resolve_model(self.chat_model or DEFAULT_CHAT_MODEL)

    def help(self) -> str:
        """Model for help surfaces (/howto). Defaults to the cheap build model
        so self-guide turns do not burn the flagship. Falls back to
        DEFAULT_HELP_MODEL when unset (older configs)."""
        return _resolve_model(self.help_model or DEFAULT_HELP_MODEL)

    def orchestrator_temp(self) -> float:
        """Orchestrator sampling temperature. Use `is not None` so a deliberate
        0.0 (deterministic mode) is preserved instead of being coerced."""
        return (
            self.orchestrator_temperature
            if self.orchestrator_temperature is not None
            else DEFAULT_ORCH_TEMP
        )

    def worker_temp(self) -> float:
        return (
            self.worker_temperature
            if self.worker_temperature is not None
            else DEFAULT_WORKER_TEMP
        )

    def chat_temp(self) -> float:
        return (
            self.chat_temperature
            if self.chat_temperature is not None
            else DEFAULT_CHAT_TEMP
        )

    def get_model_for_role(self, role: str = "orchestrator") -> str:
        """Single dispatcher used by Agent and WorkerAgent so the call sites
        are uniform and any future role (e.g. 'planner') only needs one
        new branch here."""
        pinned = self._posture_xai_pin()
        if pinned:
            return pinned
        if role == "worker":
            return self.worker()
        if role == "orchestrator":
            return self.orchestrator()
        if role == "chat":
            return self.chat()
        if role == "help":
            return self.help()
        raise ValueError(f"unknown model role: {role!r}")

    def _posture_xai_pin(self) -> str:
        """Under one-brain or paranoid designated to xAI with a pinned model:
        the pin, for every role (brain posture decision 3: the pin holds every
        rung). The xAI plane takes its model from the roles and no resolver
        sees it, so the pin is said here. '' otherwise."""
        from xlii.brain_posture import MULTI, brain_posture, current

        position = brain_posture()
        if position == MULTI:
            return ""
        d = current(self, position)
        return d.model if d is not None and d.provider == "xai" and d.model else ""

    def get_model_for_worker_role(self, worker_role: str = "general") -> str:
        """Model for a dispatched subagent. ``worker_models`` map wins, else worker."""
        pinned = self._posture_xai_pin()
        if pinned:
            return pinned
        wm = self.worker_models or {}
        if isinstance(wm, dict):
            mapped = wm.get(worker_role) or wm.get(str(worker_role))
            if isinstance(mapped, str) and mapped.strip():
                return _resolve_model(mapped.strip())
        return self.worker()

    def _serve_public(self) -> dict[str, Any]:
        """The nested ``serve.public`` table (empty dict when absent/malformed)."""
        serve = self.serve if isinstance(self.serve, dict) else {}
        pub = serve.get("public")
        return pub if isinstance(pub, dict) else {}

    @property
    def serve_public_base_url(self) -> Optional[str]:
        """Operator domain for the public entry page, or None if unset."""
        raw = self._serve_public().get("base_url")
        if not isinstance(raw, str):
            return None
        url = raw.strip()
        return url or None

    @property
    def serve_public_code_ttl_s(self) -> int:
        return _serve_public_int(
            self._serve_public(), "code_ttl_s", DEFAULT_SERVE_PUBLIC_CODE_TTL_S,
        )

    @property
    def serve_public_session_ttl_s(self) -> int:
        return _serve_public_int(
            self._serve_public(), "session_ttl_s", DEFAULT_SERVE_PUBLIC_SESSION_TTL_S,
        )

    @property
    def serve_public_idle_timeout_s(self) -> int:
        return _serve_public_int(
            self._serve_public(), "idle_timeout_s", DEFAULT_SERVE_PUBLIC_IDLE_TIMEOUT_S,
        )

    @property
    def serve_public_away_timeout_s(self) -> int:
        """Seconds a grant lives with no page open (the browser closed).

        ``0`` turns the rule off: only exit, idle, the hard cap and a revoke
        end a grant.
        """
        return _serve_public_int_nonneg(
            self._serve_public(), "away_timeout_s", DEFAULT_SERVE_PUBLIC_AWAY_TIMEOUT_S,
        )

    @property
    def serve_public_max_sessions(self) -> int:
        return _serve_public_int(
            self._serve_public(), "max_sessions", DEFAULT_SERVE_PUBLIC_MAX_SESSIONS,
        )

    @property
    def serve_public_closed_door(self) -> bool:
        """Closed-door: GET / without a grant or live ``?code=`` 302s away.

        Strict bool — only JSON ``true`` counts (the inverse of the is-int
        trap ``_serve_public_int`` guards); ints/strings read as off.
        """
        raw = self._serve_public().get("closed_door")
        return isinstance(raw, bool) and raw

    @property
    def serve_public_face_default(self) -> bool:
        """Granted GET / lands on /face/ (the chat-first face).

        Default on. Set ``false`` to keep the xterm.js TUI as the landing.
        When the key is present, only a real JSON bool counts (``"yes"`` /
        ``1`` read as off) — same strict-bool doctrine as ``closed_door``.
        """
        pub = self._serve_public()
        if "face_default" not in pub:
            return DEFAULT_SERVE_PUBLIC_FACE_DEFAULT
        raw = pub.get("face_default")
        return isinstance(raw, bool) and raw

    @property
    def serve_public_redirect_off_url(self) -> Optional[str]:
        """Where closed-door sends strangers, or None if unset."""
        raw = self._serve_public().get("redirect_off_url")
        if not isinstance(raw, str):
            return None
        url = raw.strip()
        return url or None

    @property
    def serve_public_face_linger_s(self) -> int:
        """Seconds a face backend lingers at zero views before reap.

        Default matches ``idle_timeout_s``. ``0`` = reap immediately (legacy).
        """
        pub = self._serve_public()
        if "face_linger_s" not in pub:
            return self.serve_public_idle_timeout_s
        return _serve_public_int_nonneg(pub, "face_linger_s", self.serve_public_idle_timeout_s)

    @property
    def serve_public_face_attach_existing(self) -> bool:
        """Attach a new grant to a live desk face instead of 502 on lock clash."""
        raw = self._serve_public().get("face_attach_existing")
        return isinstance(raw, bool) and raw

    def require_serve_public_base_url(self) -> str:
        """Return ``base_url`` or raise ``ValueError`` with the friendly hint.

        Callers of ``--public`` (V2 serve wiring, V3 admin mint) use this so the
        missing-config failure stays one message, not a stack trace.
        """
        url = self.serve_public_base_url
        if not url:
            raise ValueError(MISSING_SERVE_PUBLIC_BASE_URL)
        return url

    def __post_init__(self) -> None:
        self._posture_config_stamp = config_file_stamp(GLOBAL_CONFIG_FILE)

    @classmethod
    def load(cls, config_file: Optional[Path] = None) -> "GlobalConfig":
        cfg = cls()
        cfg_file = config_file or GLOBAL_CONFIG_FILE
        # The stamp is of the file as it was BEFORE this read: a change that lands while the load is
        # still under way (the vault is read below) then has a stamp this copy does not hold, and
        # brain_posture.current reads it. Taken after the read, it was counted as seen.
        seen = config_file_stamp(cfg_file)
        had_file = cfg_file.exists()
        if had_file:
            data = json.loads(cfg_file.read_text())
            for old, new in _RENAMED_KEYS.items():   # a key's old name loads as its new one
                if old in data:
                    data.setdefault(new, data.pop(old))
            for k, v in data.items():
                if hasattr(cfg, k) and v is not None:
                    setattr(cfg, k, v)
            # Surface unknown top-level keys instead of silently dropping them: a
            # typo (e.g. 'secondary_api' for 'secondary_ai') or a misplaced value
            # otherwise vanishes with no feedback. '_'-prefixed keys are a comment
            # convention (e.g. '_comment') and are intentionally allowed.
            unknown = [k for k in data if not k.startswith("_") and not hasattr(cfg, k)]
            if unknown:
                import warnings
                hint = " (did you mean 'secondary_ai'?)" if "secondary_api" in unknown else ""
                warnings.warn(
                    f"{cfg_file.name}: ignoring unrecognized key(s): {', '.join(sorted(unknown))}{hint}. "
                    "Check for typos — run `xlii doctor`.",
                    stacklevel=2,
                )
        # Management key: the vault's reserved slot first, the env second — never
        # config.json (a legacy file copy is ignored; `mgmt_key_in_file()` finds
        # it). A sealed vault falls through to the env.
        from xlii.vault import management_key

        cfg.management_api_key = management_key().value or None
        if cfg.secondary_ai and not cfg.judges:
            import warnings
            warnings.warn(
                "config.json: 'secondary_ai' is deprecated — add a 'judges' profile "
                "and optional consult.default_judge (see /describe consult). "
                "Run `xlii doctor --migrate-legacy` for path cleanup.",
                DeprecationWarning,
                stacklevel=2,
            )
        if had_file:
            cfg._loaded_snapshot = copy.deepcopy(cfg._to_disk_dict())
        cfg._posture_config_stamp = seen
        return cfg

    def api_region(self) -> Optional[str]:
        """The active xAI region: ``XAI_REGION`` env (per-shell override) beats
        the persisted ``region`` field. ``None`` = the global edge."""
        raw_env = os.environ.get("XAI_REGION")
        env_override = bool(raw_env and raw_env.strip())
        raw = raw_env if env_override else self.region
        try:
            return normalize_api_region(raw)
        except ValueError as exc:
            import warnings

            source = "XAI_REGION" if env_override else "config region"
            warnings.warn(
                f"ignoring invalid {source}: {exc}",
                RuntimeWarning,
                stacklevel=2,
            )
            return None

    def api_host(self) -> str:
        """Bare API host for the chat/media/collections plane (region-aware)."""
        return xai_api_host(self.api_region())

    def api_base_url(self) -> str:
        """OpenAI-compatible base URL for the active region."""
        return f"https://{self.api_host()}/v1"

    @staticmethod
    def mgmt_key_in_file() -> bool:
        """True if the on-disk config still contains a non-empty management_api_key.
        Used to surface a legacy/security warning."""
        if not GLOBAL_CONFIG_FILE.exists():
            return False
        try:
            data = json.loads(GLOBAL_CONFIG_FILE.read_text())
        except Exception:
            return False
        v = data.get("management_api_key")
        return bool(v and isinstance(v, str) and v.strip())

    def _to_disk_dict(self) -> dict:
        d = asdict(self)
        # The management key lives in the vault or the env, never config.json
        # — enforce that invariant: never persist it, even if set in memory.
        d.pop("management_api_key", None)
        return d

    def adopt_from(self, other: Any, keys: Any) -> None:
        """Bring top-level *keys* from *other* into this copy AND into a fresh
        copy of its merge base (``_loaded_snapshot``), so the next :meth:`save`
        treats them as the file's rather than local edits of this copy
        (speak-easy #32, posture section B). Replaces ``_loaded_snapshot``
        rather than mutating in place so shallow copies (``as_home``) stay
        independent."""
        if other is self:
            return
        base = getattr(self, "_loaded_snapshot", None)
        if isinstance(base, dict):
            base = self._loaded_snapshot = copy.deepcopy(base)
        else:
            base = None
        for key in keys:
            val = copy.deepcopy(getattr(other, key))
            setattr(self, key, val)
            if base is not None:
                base[key] = copy.deepcopy(val)

    def _took_from_file(self, providers: Any = ()) -> None:
        """This copy's posture block, and its rows for *providers*, were just
        brought in from ``config.json`` (``brain_posture.current``): they are
        the file's, not changes of this copy's. Note them in the base the
        next :meth:`save` merges from. Left out, that save took what was
        brought in for a change of its own and wrote it back over a newer
        designation made elsewhere since; a row removed there came back the
        same way."""
        base = getattr(self, "_loaded_snapshot", None)
        if not isinstance(base, dict):
            return                       # never loaded: save writes the whole object, nothing is merged
        # a base of its own: a copy.copy of a config (home_brain.as_home) shares the snapshot, and the
        # config it was copied from has not brought anything in
        base = self._loaded_snapshot = copy.deepcopy(base)
        base["brain_posture"] = copy.deepcopy(self.brain_posture)
        mine = self.gigwork.get("providers") if isinstance(self.gigwork, dict) else None
        mine = mine if isinstance(mine, dict) else {}
        gig = base.get("gigwork")
        if not isinstance(gig, dict):
            gig = base["gigwork"] = {}
        rows = gig.get("providers")
        if not isinstance(rows, dict):
            rows = gig["providers"] = {}
        for name in providers:
            if name in mine:
                rows[name] = copy.deepcopy(mine[name])
            else:
                rows.pop(name, None)

    def save(self) -> None:
        # The management key lives in the vault or the env, never config.json
        # — enforce that invariant: never persist it, even if set in memory.
        mine = self._to_disk_dict()
        base = getattr(self, "_loaded_snapshot", None)
        with _global_config_lock():
            theirs = _read_global_config_on_disk() if base is not None else None
            out = mine if theirs is None else _merge3(base, mine, theirs)
            write_text_atomic(GLOBAL_CONFIG_FILE, json.dumps(out, indent=2), mode=0o600)
            written = config_file_stamp(GLOBAL_CONFIG_FILE)
        # Refresh snapshot to mine (not out) so a stale instance's untouched keys stay equal to its base on a second save.
        self._loaded_snapshot = copy.deepcopy(mine)
        # The stamp says this copy holds what the file says about the posture. A merge keeps another
        # process's change to a key this copy left alone: a designation made there, or its row removed,
        # is then in the file and not in this copy, and with the stamp moved to the file just written
        # brain_posture.current would never read it. So the stamp moves only when the file agrees with
        # the copy; otherwise it stays, and the next forced pick reads the file once.
        if _posture_view(out) == _posture_view(mine):
            self._posture_config_stamp = written

    @classmethod
    def write_template(cls) -> Path:
        if not GLOBAL_CONFIG_FILE.exists():
            write_text_atomic(GLOBAL_CONFIG_FILE, json.dumps(CONFIG_TEMPLATE, indent=2), mode=0o600)
        else:
            GLOBAL_CONFIG_FILE.chmod(0o600)  # idempotent perms-fix for an existing file
        return GLOBAL_CONFIG_FILE

    def key_pairs(self) -> list[KeyPair]:
        """Resolve `keys[]` into KeyPair list, primary first.

        An entry carries the secret one of two ways:
          - plaintext: a bare string, or a dict with `api_key` (legacy);
          - vault-backed: a dict with `vault_ref`, whose secret lives in the
            encrypted vault under the `VAULT_CHATKEYS_NS` namespace.
        Refs are resolved lazily — the vault is unlocked at most once per call,
        and only if some entry actually needs it.
        """
        out: list[KeyPair] = []
        _ns_cache: dict[str, str] | None = None

        def _vault_secret(ref: str) -> str:
            nonlocal _ns_cache
            if _ns_cache is None:
                from xlii.vault import Vault, VaultError
                try:
                    _ns_cache = Vault.unlock(create_if_missing=False).get(VAULT_CHATKEYS_NS)
                except VaultError as e:
                    raise RuntimeError(
                        "a chat key is vault-backed but the vault could not be opened: "
                        f"{str(e).rstrip('.')}."
                    ) from e
            secret = _ns_cache.get(ref, "")
            if not secret:
                raise RuntimeError(
                    f"vault_ref {ref!r} not found in vault namespace "
                    f"{VAULT_CHATKEYS_NS!r} — restore the key or re-run `xlii keys migrate`."
                )
            return secret

        for i, entry in enumerate(self.keys):
            label = None
            if isinstance(entry, str):
                api_key, mgmt = entry, None
            elif isinstance(entry, dict):
                mgmt = entry.get("management_api_key")
                label = entry.get("label")
                ref = entry.get("vault_ref")
                api_key = _vault_secret(str(ref)) if ref else (entry.get("api_key") or "")
            else:
                continue
            if not api_key:
                continue
            out.append(
                KeyPair(
                    api_key=api_key,
                    management_api_key=mgmt or self.management_api_key,
                    label=label or ("primary" if i == 0 else f"k{i}"),
                )
            )
        return out

    def plaintext_key_count(self) -> int:
        """How many `keys[]` entries still hold a literal secret on disk (i.e.
        are not vault-backed). Used by `xlii doctor` to nudge toward migration."""
        return sum(1 for entry in self.keys if is_plaintext_key_entry(entry))


def is_plaintext_key_entry(entry) -> bool:
    """True when a keys[] entry carries a literal secret on disk: a bare string,
    or a dict with `api_key` and no `vault_ref`. Single predicate shared by
    GlobalConfig.plaintext_key_count and migrate_chat_keys."""
    if isinstance(entry, str):
        return bool(entry)
    return isinstance(entry, dict) and bool(entry.get("api_key")) and not entry.get("vault_ref")


@dataclass
class PendingKeyMigration:
    """One plaintext keys[] entry awaiting vault migration."""
    index: int
    label: str
    bare: bool  # bare-string entry vs dict with api_key


@dataclass
class KeyMigrationReport:
    """Outcome of migrate_chat_keys — pure data for the face to render."""
    config_missing: bool = False
    pending: list[PendingKeyMigration] = field(default_factory=list)
    migrated: int = 0
    backup_path: Optional[Path] = None
    vault_backend: Optional[str] = None


def migrate_chat_keys(*, dry_run: bool = False, backup: bool = True) -> KeyMigrationReport:
    """Move plaintext chat-key secrets out of config.json into the encrypted
    vault, replacing each with a `vault_ref` (was cmds/provision/migrate.py —
    kernel-homed so any body can run the migration headless).

    Local-only — needs neither the management key nor the network. Idempotent:
    entries already vault-backed are left alone. Detection/ref-uniquing/backup/
    atomic rewrite all live here; VaultError propagates for the face to render
    (config.json is untouched in that case — the vault is opened first).
    """
    import shutil
    from datetime import datetime

    if not GLOBAL_CONFIG_FILE.exists():
        return KeyMigrationReport(config_missing=True)

    raw = json.loads(GLOBAL_CONFIG_FILE.read_text())
    keys = raw.get("keys") or []
    dict_pending = [(i, e) for i, e in enumerate(keys)
                    if isinstance(e, dict) and is_plaintext_key_entry(e)]
    str_pending = [(i, e) for i, e in enumerate(keys)
                   if isinstance(e, str) and is_plaintext_key_entry(e)]
    pending = (
        [PendingKeyMigration(i, e.get("label", f"key{i}"), False) for i, e in dict_pending]
        + [PendingKeyMigration(i, f"key{i}", True) for i, _ in str_pending]
    )
    if not pending:
        return KeyMigrationReport()
    if dry_run:
        return KeyMigrationReport(pending=pending)

    from xlii.vault import Vault  # local: vault imports this module (cycle)

    # Open the vault first; if this fails we have not touched config.json.
    vault = Vault.unlock()  # provisions a master key on first use

    backup_path = None
    if backup:
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_path = GLOBAL_CONFIG_FILE.with_name(GLOBAL_CONFIG_FILE.name + f".bak-{ts}")
        shutil.copy2(GLOBAL_CONFIG_FILE, backup_path)

    used: set[str] = set()

    def _ref_for(label: str) -> str:
        base = label or "key"
        ref, n = base, 1
        while ref in used or vault.has(VAULT_CHATKEYS_NS, ref):
            n += 1
            ref = f"{base}#{n}"
        used.add(ref)
        return ref

    new_keys = list(keys)
    migrated = 0
    for i, e in dict_pending:
        ref = _ref_for(e.get("label") or f"key{i}")
        vault.set(VAULT_CHATKEYS_NS, ref, e["api_key"])
        new_keys[i] = {**{k: v for k, v in e.items() if k != "api_key"}, "vault_ref": ref}
        migrated += 1
    for i, e in str_pending:
        ref = _ref_for(f"key{i}")
        vault.set(VAULT_CHATKEYS_NS, ref, e)
        new_keys[i] = {"label": f"key{i}", "vault_ref": ref}
        migrated += 1

    raw["keys"] = new_keys
    write_text_atomic(GLOBAL_CONFIG_FILE, json.dumps(raw, indent=2), mode=0o600)

    return KeyMigrationReport(
        pending=pending,
        migrated=migrated,
        backup_path=backup_path,
        vault_backend=vault.backend,
    )


PROJECT_KIND_CODE = "code"
PROJECT_KIND_COLLECTION = "collection"
PROJECT_KINDS = (PROJECT_KIND_CODE, PROJECT_KIND_COLLECTION)


def normalize_project_kind(raw: Optional[str]) -> Optional[str]:
    """``code`` | ``collection``, or None when unstamped."""
    if raw is None:
        return None
    k = str(raw).strip().lower()
    if k in ("collection", "collect", "research", "notes", "pile"):
        return PROJECT_KIND_COLLECTION
    if k in ("code", "lab", "repo"):
        return PROJECT_KIND_CODE
    return None


def project_kind(project: Any) -> str:
    """Effective folder kind. Unstamped named scratch (not home) = collection.

    Missing kind on a normal tree is ``code`` — migration, not inference of a pile.
    Home (``scratch/home``) is not a kind; callers treat it as the unbound desk.
    """
    stored = normalize_project_kind(getattr(project, "kind", None))
    if stored is not None:
        return stored
    name = (getattr(project, "name", "") or "").strip()
    if name.startswith("scratch/") and name != "scratch/home":
        return PROJECT_KIND_COLLECTION
    return PROJECT_KIND_CODE


def _optional_str(raw: Any) -> Optional[str]:
    text = (raw or "").strip() if isinstance(raw, str) else ""
    return text or None


def project_landing_posture(project: Any) -> str:
    """Talk vs lab when you open this folder. Home is not decided here."""
    if project_kind(project) == PROJECT_KIND_COLLECTION:
        return "chat"
    name = (getattr(project, "name", "") or "").strip()
    # Persona islands live at chat/<name> — talk, not a lab.
    if name.startswith("chat/"):
        return "chat"
    return "code"


def project_landing_pack(project: Any) -> str:
    return "chat" if project_landing_posture(project) == "chat" else "code"


@dataclass
class ProjectConfig:
    project_root: Path
    name: str
    collection_id: str
    created_at: str
    extra_ignores: list[str] = field(default_factory=list)
    conversation_id: Optional[str] = None  # stable per-project UUID; used for xAI prompt-cache key
    # Local-only mode: no remote Collection is provisioned and sync is a no-op.
    # Tools available are everything except search_project (no RAG index to query).
    # Use for ad-hoc / file-management workflows in directories you don't want to
    # upload (private docs, mixed-content folders, ephemeral scratch).
    local_only: bool = False
    # RP4: persona this project is bound to. When set, a `code` session inherits
    # the persona's conversational memory (turns_dir) + loadout, while code RAG
    # (search_project) still follows this project's own Collection. None = unbound
    # (project-local memory). Set via `xlii init --id <persona>`.
    bound_persona: Optional[str] = None
    # Default role equipped at code-session boot (roles.md). When set, the named
    # role's loadout + identity are equipped automatically on start, exactly as
    # `/role <name>` would (and `/role off` still drops it for the session). None
    # = no default (the out-of-box posture — a body opts in per project). Set via
    # `/role default <name>`. Parity knob: every body has it; only ones that opt
    # in start with a role.
    default_role: Optional[str] = None
    # Project Shadow (Theme B / JRN-1): the id of this project's dedicated journal
    # Collection (named JOURNAL_COLLECTION_PREFIX + <name>). Recorded here so
    # removal (`xlii project rm`, A3) tears it down alongside the main Collection.
    # None until the journal first archives raw entries. Set by the journal.
    journal_collection_id: Optional[str] = None
    # Folder kind: ``code`` (repo / lab) or ``collection`` (real-folder pile:
    # links, notes, raw materials). None = unstamped; :func:`project_kind`
    # supplies the effective value. Home (scratch/home) is not a kind.
    kind: Optional[str] = None
    # Optional VFS address Files mounts instead of project_root (sftp://…).
    # project_root stays a local Path — journal/turns/.xlii never leave this box.
    # Empty/None = Files is the local tree. See xlii.desk_files.
    files_root: Optional[str] = None
    # Optional git remote for later throne sync. A node updates a throne copy
    # through this repo, not by writing the throne tree over VFS.
    repo: Optional[str] = None
    # Memory backend selection (open-home P1a). Persisted; inferred on load when
    # absent. ``collection_id`` stays xAI Collections-only — never overloaded.
    storage: Optional[str] = None
    storage_ref: Optional[str] = None
    storage_meta: Optional[dict] = None
    # Runtime-only: redirect every .xlii/ read/write to another directory without
    # touching `project_root`. Set by `xlii code` preview mode so an ephemeral
    # session writes its history/turns/session.json to a throwaway temp dir
    # instead of creating a .xlii/ in the target folder. NOT persisted by
    # save()/load() — purely in-memory and never written to disk.
    state_dir_override: Optional[Path] = None

    @property
    def xli_dir(self) -> Path:
        """The project state dir (``.xlii/``). A pre-rename ``.xli/`` dir is moved
        to ``.xlii/`` on load (see ProjectConfig.load), so there is no fallback."""
        if self.state_dir_override is not None:
            return self.state_dir_override
        return self.project_root / PROJECT_DIR_NAME

    @property
    def config_path(self) -> Path:
        return self.xli_dir / PROJECT_CONFIG_FILE

    @property
    def manifest_path(self) -> Path:
        return self.xli_dir / MANIFEST_FILE

    @classmethod
    def load(cls, project_root: Path) -> Optional["ProjectConfig"]:
        import uuid

        # One-time auto-migration: silently move a pre-rename ``.xli/`` state dir
        # (and ``.xliignore``) to the canonical ``.xlii/`` so every reader below
        # can assume the modern layout — no legacy fallbacks anywhere else.
        try:
            from xlii.legacy_migrate import migrate_ignore_file, migrate_project_state

            migrate_project_state(project_root)
            migrate_ignore_file(project_root)
        except (ImportError, OSError, ValueError):
            # A project that can't be migrated reads as if it had no legacy state, which is the safe
            # interpretation.
            pass

        path = project_root / PROJECT_DIR_NAME / PROJECT_CONFIG_FILE
        if not path.is_file():
            return None
        try:
            data = json.loads(path.read_text())
        except (json.JSONDecodeError, OSError):
            return None
        if not isinstance(data, dict) or "name" not in data or "collection_id" not in data:
            return None
        recorded_root = data.get("root")
        actual_root = str(project_root.resolve())
        if recorded_root and recorded_root != actual_root:
            import sys
            print(
                f"xlii: project state was created at {recorded_root!r} but is now at "
                f"{actual_root!r}.\nRefusing to bind this checkout to the recorded "
                f"Collection (it may belong to another clone).\nIf you moved the "
                f"project, delete the \"root\" line in {path} to re-bind; for a fresh "
                f"clone, remove the state dir and run 'xlii init'.",
                file=sys.stderr,
            )
            return None
        cfg = cls(
            project_root=project_root,
            name=data["name"],
            collection_id=data["collection_id"],
            created_at=data["created_at"],
            extra_ignores=data.get("extra_ignores", []),
            conversation_id=data.get("conversation_id"),
            local_only=data.get("local_only", False),
            bound_persona=data.get("bound_persona"),
            default_role=data.get("default_role"),
            journal_collection_id=data.get("journal_collection_id"),
            kind=normalize_project_kind(data.get("kind")),
            files_root=_optional_str(data.get("files_root")),
            repo=_optional_str(data.get("repo")),
            storage=_optional_str(data.get("storage")),
            storage_ref=_optional_str(data.get("storage_ref")),
            storage_meta=data.get("storage_meta") if isinstance(data.get("storage_meta"), dict) else None,
        )
        if not cfg.storage:
            if cfg.local_only:
                cfg.storage = "local"
            elif (cfg.collection_id or "").strip():
                cfg.storage = "collections"
            else:
                cfg.storage = "local"
        # Backfill: legacy projects (created before these fields existed) get a
        # stable UUID / root path persisted on first load. From then on they stay.
        if not cfg.conversation_id or not recorded_root:
            if not cfg.conversation_id:
                cfg.conversation_id = uuid.uuid4().hex
            cfg.save()
        return cfg

    def save(self) -> None:
        write_text_atomic(
            self.config_path,
            json.dumps(
                {
                    "name": self.name,
                    "root": str(self.project_root.resolve()),
                    "collection_id": self.collection_id,
                    "created_at": self.created_at,
                    "extra_ignores": self.extra_ignores,
                    "conversation_id": self.conversation_id,
                    "local_only": self.local_only,
                    "bound_persona": self.bound_persona,
                    "default_role": self.default_role,
                    "journal_collection_id": self.journal_collection_id,
                    "kind": project_kind(self),
                    "files_root": self.files_root or "",
                    "repo": self.repo or "",
                    "storage": self.storage or "",
                    "storage_ref": self.storage_ref or "",
                    "storage_meta": self.storage_meta or {},
                },
                indent=2,
            ),
            mode=0o644,
        )
