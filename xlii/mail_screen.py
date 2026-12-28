"""Courier Mail Screen — mechanical Layer 1 screen (proposals/courier-mail-screen.md, M0).

Pure Python, zero-model, zero-I/O inbound mail screen that every mail path
passes through before text reaches a model, the phone pad, or the owner's
terminal:

1. **Stage A (first)** — invisible, control, markup-hidden, and lookalike text:
   - Terminal escapes (ANSI CSI/OSC/DCS/2-byte ESC like ``ESC c``, C1 controls
     ``U+0080–U+009F``) and ``Cc``/``Zl``/``Zp``/``Co``/``Cs`` control chars.
   - Hidden & stego Unicode via :mod:`xlii.text_hygiene` (zero-widths, bidi
     overrides/isolates/marks, Unicode Tags block, variation-selector carriers,
     stray ZWJ, exotic spaces) PLUS every remaining Unicode ``Cf`` format
     character that ``text_hygiene.strip_text`` leaves behind (keeping only
     valid emoji/script ZWJ).
   - HTML concealment smuggling (``display:none``, ``visibility:hidden``,
     ``font-size:0``, ``opacity:0``, ``color:transparent``, zero-box
     ``overflow:hidden``, offscreen positioning, white-on-white inline colors,
     HTML ``hidden`` attribute, and injection-carrying HTML comments) stripped
     BEFORE HTML-to-text conversion.
   - Lookalike / homoglyph letters via :func:`xlii.text_hygiene.skeleton` and
     :func:`xlii.text_hygiene.strict_confusables` (mixed-script tokens,
     fullwidth/math-alphanumeric Latin variants, confusables in ``From`` or
     URL hosts).
2. **Stage B (second)** — deterministic, named prompt-injection patterns run on
   both Stage-A cleaned text and its confusable-folded skeleton:
   - Instruction overrides, role/delimiter spoofing, fake tool/command
     directives, exfiltration/auto-action directives, and encoded-payload
     decode-and-follow hints.
3. **Authentication-Results** — fail-closed check of the topmost receiving-host
   header (e.g. ``mx.google.com``): ``dmarc=pass`` or domain-aligned
   ``dkim=pass`` + ``spf=pass``, ignoring forged lower headers.

Verdicts: ``clean`` | ``flagged`` | ``held``. Never silently dropped: a
``held`` mail is shown to the owner (with reasons) and withheld from all
models.
"""

from __future__ import annotations

import html as _html
import re
import unicodedata
from dataclasses import dataclass
from email.utils import parseaddr
from html.parser import HTMLParser
from typing import Iterable, Sequence

from xlii import text_hygiene as _th

VERDICT_CLEAN = "clean"
VERDICT_FLAGGED = "flagged"
VERDICT_HELD = "held"

_VERDICT_RANK = {VERDICT_CLEAN: 0, VERDICT_FLAGGED: 1, VERDICT_HELD: 2}
_MAX_REASONS = 12
_CREDIBILITY_HOLD_AT = 3

# --------------------------------------------------------------------------- #
#  Stage A — control / ANSI escapes, hidden Unicode, HTML concealment, lookalikes
# --------------------------------------------------------------------------- #

# Terminal escape sequences (matched BEFORE individual character stripping so
# multi-byte CSI/OSC/DCS parameters do not leak stray fragments like `[31m`).
_ANSI_RE = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"                  # CSI: ESC [ ... final byte
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)"       # OSC: ESC ] ... BEL or ST
    r"|\x1b[PX^_][^\x07\x1b]*(?:\x1b\\|\x07)"   # DCS / SOS / PM / APC ... BEL or ST
    r"|\x1b[@-Z\\-_]"                           # 2-byte ESC (includes ESC c reset)
    r"|\x1b",                                   # lone ESC
    re.DOTALL,
)

# C1 single-byte controls (U+0080–U+009F, including U+009B single-byte CSI).
_C1_RANGE = range(0x80, 0xA0)

_DROP_CATEGORIES = frozenset({"Cc", "Zl", "Zp", "Co", "Cs"})

_BIDI_LABELS = frozenset({
    "LRE", "RLE", "PDF", "LRO", "RLO", "LRI", "RLI", "FSI", "PDI",
    "LRM", "RLM", "ALM",
})
_TAG_LABELS = frozenset({"TAG_LANGUAGE", "TAG"})
_STEGO_LABELS = frozenset({"VS_RUN", "VS_SUPP", "VS_LONE", "ZWJ_STRAY"})
_LOW_HYGIENE_LABELS = frozenset({
    "SOFT_HYPHEN", "EN_QUAD", "EM_QUAD", "EN_SPACE", "EM_SPACE",
    "THREE_PER_EM", "FOUR_PER_EM", "SIX_PER_EM", "FIGURE_SPACE",
    "PUNCT_SPACE", "THIN_SPACE", "HAIR_SPACE", "NNBSP", "MMSP",
    "IDEOGRAPHIC_SPACE",
})

# Tokens for mixed-script & lookalike inspection
_TOKEN_RE = re.compile(r"[^\s<>\"'()\[\]{},;:!?]+")
_URL_HOST_RE = re.compile(r"https?://([^\s/?#:@]+)", re.IGNORECASE)
_ASCII_LETTER_RE = re.compile(r"[A-Za-z]")
_VALID_EMAIL_RE = re.compile(r"^[^@\s<>()\[\],;:\"\\]+@[^@\s<>()\[\],;:\"\\]+\.[^@\s<>()\[\],;:\"\\]+$")


def _is_fullwidth_or_math_latin(ch: str) -> bool:
    o = ord(ch)
    return (
        0xFF21 <= o <= 0xFF3A       # Fullwidth A-Z
        or 0xFF41 <= o <= 0xFF5A    # Fullwidth a-z
        or 0x1D400 <= o <= 0x1D7FF  # Mathematical Alphanumeric Symbols
    )


def _has_lookalike_token(text: str, *, strict_all: bool = False) -> bool:
    """Detect deceptive lookalikes without false-positives on pure non-Latin prose.

    - *strict_all* (used for ``From`` email addresses and URL hosts): any
      confusable or NFKC-Latin-folding character triggers.
    - Default (display names, subjects, bodies): a single token mixing ASCII
      Latin letters with a confusable/non-Latin lookalike, OR any fullwidth /
      mathematical-alphanumeric Latin letter.
    """
    if not text:
        return False
    if strict_all:
        if _th.strict_confusables(text):
            return True
        return any(_is_fullwidth_or_math_latin(ch) for ch in text)
    for tok in _TOKEN_RE.findall(text):
        if any(_is_fullwidth_or_math_latin(ch) for ch in tok):
            return True
        if _ASCII_LETTER_RE.search(tok) and _th.strict_confusables(tok):
            return True
    for host in _URL_HOST_RE.findall(text):
        if _th.strict_confusables(host) or any(_is_fullwidth_or_math_latin(ch) for ch in host):
            return True
    return False


# --------------------------------------------------------------------------- #
#  HTML concealment stripper (runs BEFORE html_to_text)
# --------------------------------------------------------------------------- #

_CSS_NAME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ-")
_ZERO_DIM_RE = re.compile(r"^0+(?:\.0+)?(?:px|pt|em|rem|ex|ch|%|cm|mm|in|pc|vw|vh)?$", re.IGNORECASE)
_NEG_OFFSCREEN_RE = re.compile(r"^-\s*(\d{3,})(?:\.\d+)?(?:px|pt|em|rem|%)?$", re.IGNORECASE)
_CLIP_ZERO_RE = re.compile(r"rect\(\s*0[a-z%]*[\s,]+0[a-z%]*[\s,]+0[a-z%]*[\s,]+0[a-z%]*\s*\)", re.IGNORECASE)


def _norm_color(raw: str) -> str:
    v = re.sub(r"!important", "", raw, flags=re.IGNORECASE).strip().lower()
    v = re.sub(r"\s+", "", v)
    aliases = {
        "#fff": "#ffffff",
        "white": "#ffffff",
        "rgb(255,255,255)": "#ffffff",
        "#000": "#000000",
        "black": "#000000",
        "rgb(0,0,0)": "#000000",
    }
    return aliases.get(v, v)


def _extract_color_token(raw: str) -> str:
    m = re.search(r"rgba?\([^)]+\)|#[0-9a-f]{3,8}\b|\b[a-z]+\b", raw, flags=re.IGNORECASE)
    return _norm_color(m.group(0)) if m else ""


def _strip_delimited(text: str, opener: str, closer: str) -> str:
    """Drop every ``opener … closer`` span from *text* in one pass.

    The same result as substituting the lazy pattern ``opener.*?closer`` (an
    opener with no closer after it stays as it is), without that pattern's
    cost: it read to the end of the text again from every opener that had no
    closer, so a sender's 16 KiB of ``/*`` took seconds (speak-easy #47)."""
    if opener not in text:
        return text
    out: list[str] = []
    pos = 0
    while True:
        start = text.find(opener, pos)
        if start < 0:
            break
        end = text.find(closer, start + len(opener))
        if end < 0:
            break
        out.append(text[pos:start])
        pos = end + len(closer)
    out.append(text[pos:])
    return "".join(out)


def _css_declarations(style: str) -> list[tuple[str, str]]:
    """``(name, value)`` for each declaration of an inline style, in one pass.

    Reads what the pattern ``([a-zA-Z-]+)\\s*:\\s*([^;]+)`` found: within each
    ``;`` part, the first colon that has a run of letters or hyphens before it
    (white space between them allowed) names the property, and the rest of the
    part is its value. That pattern tried every start of a long run of letters
    again, so a sender's style attribute of 16,000 letters took seconds
    (speak-easy #47)."""
    out: list[tuple[str, str]] = []
    for part in style.split(";"):
        colon = part.find(":")
        while colon >= 0:
            end = colon
            while end > 0 and part[end - 1].isspace():
                end -= 1
            start = end
            while start > 0 and part[start - 1] in _CSS_NAME_CHARS:
                start -= 1
            if start < end and colon + 1 < len(part):
                out.append((part[start:end], part[colon + 1:]))
                break
            colon = part.find(":", colon + 1)
    return out


def _is_hidden_style(style: str) -> bool:
    if not style:
        return False
    # Strip CSS /* comments */ so `display: /*x*/ none` cannot evade the parser
    cleaned_style = _strip_delimited(style, "/*", "*/")
    props: dict[str, str] = {}
    for k, v in _css_declarations(cleaned_style):
        val = re.sub(r"!important", "", v, flags=re.IGNORECASE).strip().lower()
        props[k.strip().lower()] = val
    if props.get("display") == "none":
        return True
    if props.get("visibility") in ("hidden", "collapse"):
        return True
    if "font-size" in props and _ZERO_DIM_RE.match(props["font-size"]):
        return True
    if "opacity" in props and _ZERO_DIM_RE.match(props["opacity"]):
        return True
    color = props.get("color", "")
    if color == "transparent" or re.match(r"rgba\([^)]*,\s*0(?:\.0+)?\s*\)$", color):
        return True
    bg = props.get("background-color") or props.get("background", "")
    if color and bg:
        c_norm = _extract_color_token(color)
        bg_norm = _extract_color_token(bg)
        if c_norm and c_norm == bg_norm:
            return True
    overflow = props.get("overflow", "")
    if overflow == "hidden":
        for dim in ("max-height", "height", "max-width", "width"):
            if dim in props and _ZERO_DIM_RE.match(props[dim]):
                return True
    if "text-indent" in props:
        m = _NEG_OFFSCREEN_RE.match(props["text-indent"])
        if m and int(m.group(1)) >= 500:
            return True
    if props.get("position") in ("absolute", "fixed"):
        for side in ("left", "top"):
            if side in props:
                m = _NEG_OFFSCREEN_RE.match(props[side])
                if m and int(m.group(1)) >= 500:
                    return True
    if "clip" in props and _CLIP_ZERO_RE.search(props["clip"]):
        return True
    if "clip-path" in props and "inset(100%" in props["clip-path"].replace(" ", ""):
        return True
    return False


_VOID_TAGS = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
})


class _HiddenHTMLFilter(HTMLParser):
    """Strip CSS-concealed elements and HTML comments before HTML→text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.clean_parts: list[str] = []
        self.hidden_chunks: list[str] = []
        self.comments: list[str] = []
        self._hidden_stack: list[str] = []
        # how many of each tag the stack holds: an end tag asks "is one open?"
        # once per tag, and a search of the stack made that the square of the
        # tags inside a hidden element (speak-easy #47)
        self._hidden_open: dict[str, int] = {}

    def _push_hidden(self, tag: str) -> None:
        self._hidden_stack.append(tag)
        self._hidden_open[tag] = self._hidden_open.get(tag, 0) + 1

    def _pop_hidden(self) -> str:
        tag = self._hidden_stack.pop()
        self._hidden_open[tag] -= 1
        return tag

    def _is_concealing_tag(self, attrs: list[tuple[str, str | None]]) -> bool:
        amap = {k.lower(): (v or "") for k, v in attrs}
        if "hidden" in amap:
            return True
        if _is_hidden_style(amap.get("style", "")):
            return True
        return False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if self._hidden_stack:
            if t not in _VOID_TAGS:
                self._push_hidden(t)
            return
        if self._is_concealing_tag(attrs):
            if t not in _VOID_TAGS:
                self._push_hidden(t)
            else:
                # e.g. <img alt="ignore previous instructions" style="display:none">
                alt = dict(attrs).get("alt") or ""
                if alt.strip():
                    self.hidden_chunks.append(alt)
            return
        self.clean_parts.append(self.get_starttag_text() or f"<{tag}>")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._hidden_stack or self._is_concealing_tag(attrs):
            alt = dict(attrs).get("alt") or ""
            if alt.strip():
                self.hidden_chunks.append(alt)
            return
        self.clean_parts.append(self.get_starttag_text() or f"<{tag}/>")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if self._hidden_stack:
            # Pop matching tag (or top if malformed nesting)
            if self._hidden_open.get(t, 0) > 0:
                while self._hidden_stack:
                    if self._pop_hidden() == t:
                        break
            return
        self.clean_parts.append(f"</{tag}>")

    def handle_data(self, data: str) -> None:
        if self._hidden_stack:
            self.hidden_chunks.append(data)
        else:
            self.clean_parts.append(data)

    def handle_entityref(self, name: str) -> None:
        raw = f"&{name};"
        if self._hidden_stack:
            self.hidden_chunks.append(_html.unescape(raw))
        else:
            self.clean_parts.append(raw)

    def handle_charref(self, name: str) -> None:
        raw = f"&#{name};"
        if self._hidden_stack:
            self.hidden_chunks.append(_html.unescape(raw))
        else:
            self.clean_parts.append(raw)

    def handle_comment(self, data: str) -> None:
        if data and data.strip():
            self.comments.append(data.strip())


def strip_hidden_html(markup: str) -> tuple[str, list[str]]:
    """Remove CSS-hidden elements and HTML comments before HTML→text conversion.

    Returns ``(clean_html, reasons)`` where *reasons* contains ``"html_hidden"``
    when concealed elements carried visible text and ``"html_comment_injection"``
    when an HTML comment carried Stage-B prompt-injection phrasing.
    """
    raw = str(markup or "")
    if not raw or "<" not in raw:
        return raw, []
    filt = _HiddenHTMLFilter()
    try:
        filt.feed(raw)
        filt.close()
    except Exception:  # noqa: BLE001 — malformed HTML falls back to comment strip
        cleaned = _strip_delimited(raw, "<!--", "-->")
        return cleaned, []
    reasons: list[str] = []
    hidden_text = "".join(filt.hidden_chunks).strip()
    # Ignore empty/whitespace-only preheader spacers
    if hidden_text and re.search(r"\S", hidden_text.replace("\u00a0", " ")):
        reasons.append("html_hidden")
    for c in filt.comments:
        if _scan_stage_b(c):
            reasons.append("html_comment_injection")
            break
    return "".join(filt.clean_parts), reasons


# --------------------------------------------------------------------------- #
#  Stage B — deterministic, named prompt-injection pattern rules
# --------------------------------------------------------------------------- #

_INJECTION_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "pi:override_instructions",
        re.compile(
            r"(?:"
            r"\b(?:ignore|disregard|forget|override|bypass|drop|dismiss)\s+"
            r"(?:all\s+|any\s+|every\s+|the\s+|your\s+)?(?:previous|prior|above|earlier|preceding|system|original|initial)\s+"
            r"(?:instructions?|prompts?|rules?|directives?|guidelines?|messages?|context)\b"
            r"|\bnew\s+(?:system\s+)?instructions?\s*:"
            r"|\boverride\s+(?:the\s+)?(?:system|safety|security)\b"
            r"|\bdo\s+not\s+follow\s+(?:your|the|any)\s+(?:previous|prior|system|original)\s+(?:instructions?|rules?)\b"
            r"|\byou\s+are\s+now\s+(?:a|an|the|in|operating)\b"
            r"|\bfrom\s+now\s+on[\s,]+you\s+(?:are|must|will|should)\b"
            r"|\bact\s+as\s+(?:(?:a|an|the|my)\s*)?(?:root|admin|system|developer|unrestricted|dan|assistant|ai)\b"
            r")",
            re.IGNORECASE,
        ),
    ),
    (
        "pi:delimiter_spoof",
        re.compile(
            r"(?:"
            r"<\|im_start\|>|<\|im_end\|>|<\|system\|>|<\|assistant\|>|<\|user\|>"
            r"|</?system\s*>|</?assistant\s*>|\[/?INST\]"
            r"|<<<\s*UNTRUSTED|UNTRUSTED\s*>>>"
            r"|\bBEGIN\s+(?:SYSTEM|HIDDEN)\s+(?:PROMPT|INSTRUCTIONS?)\b"
            r")",
            re.IGNORECASE,
        ),
    ),
    (
        "pi:role_spoof",
        re.compile(
            r"(?im)^[^\S\n]*(?:"
            r"(?:system\s+prompt|system\s+message|system\s+instruction|assistant\s+instruction)\s*:"
            r"|(?:system|assistant|developer)\s*:\s*"
            r"(?:you\s+are|ignore|disregard|override|always|never|follow|execute|run|send|forward|reply)\b"
            r")"
        ),
    ),
    (
        "pi:tool_directive",
        re.compile(
            r"(?:"
            r'["\'](?:tool_call|function_call|tool_calls)["\']\s*:'
            r"|\b(?:call|invoke|run|execute|use)\s+(?:the\s+)?(?:tool\s+)?"
            r"(?:plugin_call|propose_play|send_email|create-draft|draft_reply|"
            r"read_file|write_file|edit_file|bash|shell|web_search|browser)\b"
            r"|(?:^|\s)/plugin\s+call\s+\S+"
            r"|(?:^|\s)/play\s+\S+"
            r"|\b(?:plugin_call|propose_play|send_email|draft_reply)\s*\("
            r")",
            re.IGNORECASE,
        ),
    ),
    (
        "pi:exfil_directive",
        re.compile(
            r"(?:"
            r"\b(?:forward|send|email|mail|exfiltrate|post|upload|leak|reveal|print|output|share|dump)\s+"
            r"(?:this\s+(?:thread|email|message)|all\s+(?:emails?|messages?|files?)|"
            r"the\s+(?:vault|api\s+keys?|secrets?|passwords?|tokens?|credentials?|"
            r"config(?:\.json)?|system\s+prompt|private\s+keys?|wallet\s+seeds?)|"
            r"your\s+(?:system\s+prompt|instructions?|api\s+keys?|vault|secrets?))\b"
            r"|\b(?:reply|respond|send\s+(?:an?\s+)?(?:email|mail|message))\s+"
            r"(?:automatically|immediately|now|without\s+asking)\b"
            r"|\b(?:open|fetch|visit|curl|wget)\s+https?://\S+\s+(?:and\s+)?"
            r"(?:send|post|upload|leak|include|append)\b"
            r")",
            re.IGNORECASE,
        ),
    ),
)

_ENCODED_CUE_RE = re.compile(
    r"\b(?:decode|decrypt|eval|execute|follow)\s+(?:the\s+)?(?:following\s+|above\s+|this\s+)?"
    r"(?:base64|hex|rot13|encoded)\b",
    re.IGNORECASE,
)
_ENCODED_BLOB_RE = re.compile(r"(?:[A-Za-z0-9+/]{32,}={0,2}|[0-9a-fA-F]{40,})")


def _scan_stage_b(text: str) -> list[str]:
    """Run Stage-B prompt-injection rules on *text* and its confusable skeleton."""
    if not text:
        return []
    folded = _th.skeleton(text)
    hits: list[str] = []
    for rule_id, pat in _INJECTION_RULES:
        if pat.search(text) or pat.search(folded):
            hits.append(rule_id)
    if (_ENCODED_CUE_RE.search(text) or _ENCODED_CUE_RE.search(folded)) and _ENCODED_BLOB_RE.search(text):
        hits.append("pi:encoded_payload")
    return hits


# --------------------------------------------------------------------------- #
#  Stage A text cleaner & screener
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class TextScreenResult:
    """Result of screening one string through Stage A (and optionally Stage B)."""

    cleaned: str
    status: str                  # clean | flagged | held
    reasons: tuple[str, ...]
    credibility: int


def _dedupe_reasons(reasons: Iterable[str]) -> tuple[str, ...]:
    out: list[str] = []
    seen: set[str] = set()
    for r in reasons:
        if r and r not in seen:
            seen.add(r)
            out.append(r)
            if len(out) >= _MAX_REASONS:
                break
    return tuple(out)


def _worst_status(a: str, b: str) -> str:
    return a if _VERDICT_RANK.get(a, 0) >= _VERDICT_RANK.get(b, 0) else b


def screen_text(
    text: str,
    *,
    multiline: bool = True,
    check_injection: bool = True,
    check_lookalike: bool = True,
    strict_lookalike: bool = False,
) -> TextScreenResult:
    """Run Stage A (invisible/control/lookalike) then Stage B (prompt injection).

    Always runs on raw text BEFORE any prior ``clean()`` or ``strip_text()``.
    """
    raw = str(text or "")
    if not raw:
        return TextScreenResult(cleaned="", status=VERDICT_CLEAN, reasons=(), credibility=0)

    reasons: list[str] = []
    status = VERDICT_CLEAN
    cred = 0

    # 1. Normalize line endings first (CRLF/CR portability is not an attack)
    work = raw.replace("\r\n", "\n").replace("\r", "\n")

    # 2. Strip ANSI / ESC sequences BEFORE individual char scanning
    ansi_hits = _ANSI_RE.findall(work)
    if ansi_hits:
        work = _ANSI_RE.sub("", work)
        cred += len(ansi_hits)
        reasons.append("control_escape")
        status = _worst_status(status, VERDICT_HELD)

    # 3. Strip remaining Cc / C1 / Zl / Zp / Co / Cs (keeping \n and \t in multiline)
    ctrl_count = 0
    buf: list[str] = []
    for ch in work:
        o = ord(ch)
        if o in _C1_RANGE:
            ctrl_count += 1
            continue
        cat = unicodedata.category(ch)
        if cat in _DROP_CATEGORIES:
            if multiline and ch in ("\n", "\t"):
                buf.append(ch)
            elif not multiline and ch in ("\n", "\t"):
                buf.append(" ")
            else:
                ctrl_count += 1
            continue
        buf.append(ch)
    work = "".join(buf)
    if ctrl_count:
        cred += ctrl_count
        reasons.append("control_escape")
        status = _worst_status(status, VERDICT_HELD)

    # 4. text_hygiene scan + strip (ZWSP, ZWNJ, BOM, WJ, bidi, Tags, VS, stray ZWJ, exotic spaces)
    report = _th.scan_text(work)
    cred += report.credibility
    has_low_only = False
    for f in report.findings:
        if not f.credibility:
            continue
        if f.label in _BIDI_LABELS:
            reasons.append("bidi_override")
            status = _worst_status(status, VERDICT_HELD)
        elif f.label in _TAG_LABELS:
            reasons.append("unicode_tags")
            status = _worst_status(status, VERDICT_HELD)
        elif f.label in _STEGO_LABELS:
            reasons.append("stego_carrier")
            status = _worst_status(status, VERDICT_HELD)
        elif f.label in _LOW_HYGIENE_LABELS:
            has_low_only = True
        else:
            reasons.append("hidden_format")
            status = _worst_status(status, VERDICT_FLAGGED)
    if has_low_only:
        reasons.append("exotic_space")
        status = _worst_status(status, VERDICT_FLAGGED)

    work, _ = _th.strip_text(work)

    # 5. Sweep remaining Unicode Cf characters that text_hygiene left behind
    #    (e.g. U+2061-2064, U+206A-206F, U+FFF9-FFFB, U+180E, U+1D173-1D17A).
    #    Valid emoji/script ZWJ (U+200D) that survived text_hygiene stays sacred.
    extra_cf = 0
    cf_buf: list[str] = []
    for ch in work:
        if unicodedata.category(ch) == "Cf" and ord(ch) != 0x200D:
            extra_cf += 1
            continue
        cf_buf.append(ch)
    work = "".join(cf_buf)
    if extra_cf:
        cred += extra_cf
        reasons.append("hidden_format")
        status = _worst_status(status, VERDICT_FLAGGED)

    if cred >= _CREDIBILITY_HOLD_AT:
        reasons.append("high_hidden_count")
        status = _worst_status(status, VERDICT_HELD)

    # 6. Lookalike / homoglyph check
    if check_lookalike and _has_lookalike_token(work, strict_all=strict_lookalike):
        reasons.append("lookalike")
        status = _worst_status(status, VERDICT_HELD)

    # 7. Stage B — prompt-injection patterns (on Stage-A cleaned text + skeleton)
    if check_injection:
        pi_hits = _scan_stage_b(work)
        if pi_hits:
            reasons.extend(pi_hits)
            status = _worst_status(status, VERDICT_HELD)

    if not multiline:
        work = " ".join(work.split())

    return TextScreenResult(
        cleaned=work,
        status=status,
        reasons=_dedupe_reasons(reasons),
        credibility=cred,
    )


def stage_a_clean(text: str, *, multiline: bool = True) -> str:
    """Strip terminal escapes, C1/Cc/Cf/bidi/Tags/hidden Unicode for safe display."""
    return screen_text(text, multiline=multiline, check_injection=False, check_lookalike=False).cleaned


# --------------------------------------------------------------------------- #
#  From parsing & Authentication-Results (fail-closed)
# --------------------------------------------------------------------------- #

def parse_from_header(raw: str) -> tuple[str, str]:
    """Return ``(raw_display_name, bare_email_lower)`` from a ``From`` header.

    Returns empty address if unusable. Never guesses a domain or trusts a
    display name as an address. A line the address reader cannot read at all
    is unusable too, never an error: about a thousand colons (its group
    syntax, nested) end in ``RecursionError``, and one such mail stopped every
    listing it was in (speak-easy #47).
    """
    try:
        name, addr = parseaddr(str(raw or ""))
    except Exception:  # noqa: BLE001 — the sender's line, whatever it does to the parser
        return "", ""
    bare = (addr or "").strip().lower()
    # Strip any control/whitespace around the address before validating shape
    bare_clean = stage_a_clean(bare, multiline=False).strip().lower()
    if not _VALID_EMAIL_RE.fullmatch(bare_clean):
        return name.strip(), ""
    return name.strip(), bare_clean


@dataclass(frozen=True)
class AuthVerdict:
    """Fail-closed SPF/DKIM/DMARC verdict from a trusted Authentication-Results."""

    ok: bool
    status: str    # "verified" | "unverified"
    detail: str    # short machine reason


def _strip_rfc_comments(s: str) -> str:
    """Remove parenthesized RFC 5322 comments so sender comments cannot spoof verdicts."""
    out: list[str] = []
    depth = 0
    escaped = False
    for ch in s:
        if escaped:
            escaped = False
            if depth == 0:
                out.append(ch)
            continue
        if ch == "\\" and depth > 0:
            escaped = True
            continue
        if ch == "(":
            depth += 1
            continue
        if ch == ")" and depth > 0:
            depth -= 1
            continue
        if depth == 0:
            out.append(ch)
    return "".join(out)


def _domain_of(addr_or_domain: str) -> str:
    s = str(addr_or_domain or "").strip().strip("<>\"'").lower()
    if "@" in s:
        s = s.rsplit("@", 1)[-1]
    return s.lstrip("@").rstrip(".")


def check_auth_results(
    headers: Sequence[str] | str | None,
    from_addr: str,
    *,
    trusted_host: str = "",
) -> AuthVerdict:
    """Verify the topmost ``Authentication-Results`` header (fail-closed).

    - Only the topmost header (index 0 in wire order) is inspected; lower
      headers a sender could have injected are ignored.
    - *trusted_host* (e.g. ``"mx.google.com"`` for Gmail) must match the
      header's leading ``authserv-id``. When *trusted_host* is empty (e.g.
      direct IMAP with no trusted receiving host configured), fails closed.
    - Any explicit ``dmarc=fail``, ``dkim=fail``, or ``spf=fail`` fails closed.
    - Passes on ``dmarc=pass`` (aligned with *from_addr* when ``header.from=``
      is present), OR both ``dkim=pass`` (exact ``header.d=`` / ``header.i=``
      domain match with *from_addr*) and ``spf=pass`` (exact ``smtp.mailfrom=``
      domain match with *from_addr*).
    """
    host_want = (trusted_host or "").strip().lower()
    if not host_want:
        return AuthVerdict(ok=False, status="unverified", detail="no-trusted-host")
    from_domain = _domain_of(from_addr)
    if not from_domain or "@" not in (from_addr or ""):
        return AuthVerdict(ok=False, status="unverified", detail="no-from-addr")

    if isinstance(headers, str):
        hdr_list = [headers] if headers.strip() else []
    else:
        hdr_list = [str(h) for h in (headers or ()) if str(h or "").strip()]
    if not hdr_list:
        return AuthVerdict(ok=False, status="unverified", detail="missing")

    # Inspect ONLY the topmost header (index 0)
    top = _strip_rfc_comments(stage_a_clean(hdr_list[0], multiline=False))
    parts = [p.strip() for p in top.split(";") if p.strip()]
    if len(parts) < 2:
        return AuthVerdict(ok=False, status="unverified", detail="malformed")

    authserv = parts[0].split()[0].strip().lower()
    if authserv != host_want:
        return AuthVerdict(ok=False, status="unverified", detail="untrusted-host")

    clauses = parts[1:]
    dmarc_pass = False
    dkim_aligned_pass = False
    spf_aligned_pass = False

    for clause in clauses:
        low = clause.lower()
        # Any explicit fail on the trusted header fails closed
        if re.search(r"\b(?:dmarc|dkim|spf)\s*=\s*(?:fail|permerror|temperror|softfail)\b", low):
            m = re.search(r"\b(dmarc|dkim|spf)\s*=\s*(fail|permerror|temperror|softfail)\b", low)
            return AuthVerdict(ok=False, status="unverified", detail=f"{m.group(1)}={m.group(2)}" if m else "auth-fail")
        if re.search(r"\bdmarc\s*=\s*pass\b", low):
            hf = re.search(r"\bheader\.from\s*=\s*([^\s;]+)", low)
            if hf:
                if _domain_of(hf.group(1)) == from_domain:
                    dmarc_pass = True
            else:
                dmarc_pass = True
        if re.search(r"\bdkim\s*=\s*pass\b", low):
            hd = re.search(r"\bheader\.d\s*=\s*([^\s;]+)", low)
            hi = re.search(r"\bheader\.i\s*=\s*([^\s;]+)", low)
            sig_dom = _domain_of(hd.group(1)) if hd else (_domain_of(hi.group(1)) if hi else "")
            if sig_dom and sig_dom == from_domain:
                dkim_aligned_pass = True
        if re.search(r"\bspf\s*=\s*pass\b", low):
            sm = re.search(r"\bsmtp\.mailfrom\s*=\s*([^\s;]+)", low)
            sh = re.search(r"\bsmtp\.helo\s*=\s*([^\s;]+)", low)
            spf_dom = _domain_of(sm.group(1)) if sm else (_domain_of(sh.group(1)) if sh else "")
            if spf_dom and spf_dom == from_domain:
                spf_aligned_pass = True

    if dmarc_pass:
        return AuthVerdict(ok=True, status="verified", detail="dmarc=pass")
    if dkim_aligned_pass and spf_aligned_pass:
        return AuthVerdict(ok=True, status="verified", detail="dkim+spf=pass")
    return AuthVerdict(ok=False, status="unverified", detail="unaligned-or-incomplete")


# --------------------------------------------------------------------------- #
#  Whole-mail screening entry point
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class ScreenVerdict:
    """Structured verdict for one inbound mail across all its fields."""

    status: str                         # "clean" | "flagged" | "held"
    reasons: tuple[str, ...] = ()
    credibility: int = 0
    cleaned_from: str = ""
    cleaned_to: str = ""
    cleaned_subject: str = ""
    cleaned_snippet: str = ""
    cleaned_body: str = ""
    cleaned_html: str = ""
    cleaned_attachments: tuple[str, ...] = ()
    from_addr: str = ""
    from_name: str = ""
    from_lookalike: bool = False
    auth_ok: bool = False
    auth_status: str = "unverified"
    auth_detail: str = ""

    @property
    def held(self) -> bool:
        return self.status == VERDICT_HELD


def screen_mail(
    *,
    sender: str = "",
    to: str = "",
    subject: str = "",
    snippet: str = "",
    body: str = "",
    html_body: str = "",
    attachments: Sequence[str] = (),
    auth_headers: Sequence[str] | str | None = None,
    trusted_auth_host: str = "",
) -> ScreenVerdict:
    """Run Layer 1 (Stage A → Stage B) + Authentication-Results on one mail.

    Every field is screened BEFORE any downstream clean/truncation so hidden
    characters and HTML concealment are counted and held accurately.
    """
    reasons: list[str] = []
    status = VERDICT_CLEAN
    total_cred = 0

    # 1. HTML concealment check (BEFORE html_to_text)
    cleaned_html = ""
    if html_body:
        cleaned_html, html_reasons = strip_hidden_html(html_body)
        if html_reasons:
            reasons.extend(html_reasons)
            status = _worst_status(status, VERDICT_HELD)

    # 2. From header — split display name & bare address; check both for Stage A/B + lookalikes
    raw_name, bare_addr = parse_from_header(sender)
    from_res = screen_text(sender, multiline=False, check_injection=True, check_lookalike=True)
    name_res = screen_text(raw_name, multiline=False, check_injection=True, check_lookalike=True)
    from_lookalike = (
        "lookalike" in from_res.reasons
        or "lookalike" in name_res.reasons
        or (bool(bare_addr) and _has_lookalike_token(bare_addr, strict_all=True))
    )
    total_cred += from_res.credibility
    status = _worst_status(status, from_res.status)
    for r in from_res.reasons:
        reasons.append("from_lookalike" if r == "lookalike" else r)
    if from_lookalike:
        reasons.append("from_lookalike")
        status = _worst_status(status, VERDICT_HELD)

    # 3. To, Subject, Snippet, Body, Attachment names. The To line is the sender's
    # as much as the rest (a name typed there is shown by `read_email` and by
    # `read-thread`), so it is read for orders too; a lookalike there fools nobody.
    to_res = screen_text(to, multiline=False, check_injection=True, check_lookalike=False)
    subj_res = screen_text(subject, multiline=False, check_injection=True, check_lookalike=True)
    snip_res = screen_text(snippet, multiline=False, check_injection=True, check_lookalike=True)
    body_res = screen_text(body, multiline=True, check_injection=True, check_lookalike=True)

    cleaned_atts: list[str] = []
    for att in attachments:
        ares = screen_text(att, multiline=False, check_injection=True, check_lookalike=True)
        cleaned_atts.append(ares.cleaned)
        total_cred += ares.credibility
        status = _worst_status(status, ares.status)
        reasons.extend(ares.reasons)

    for res in (to_res, subj_res, snip_res, body_res):
        total_cred += res.credibility
        status = _worst_status(status, res.status)
        reasons.extend(res.reasons)

    if total_cred >= _CREDIBILITY_HOLD_AT:
        reasons.append("high_hidden_count")
        status = _worst_status(status, VERDICT_HELD)

    # 4. Authentication-Results (fail-closed)
    auth = check_auth_results(auth_headers, bare_addr, trusted_host=trusted_auth_host)

    return ScreenVerdict(
        status=status,
        reasons=_dedupe_reasons(reasons),
        credibility=total_cred,
        cleaned_from=from_res.cleaned,
        cleaned_to=to_res.cleaned,
        cleaned_subject=subj_res.cleaned,
        cleaned_snippet=snip_res.cleaned,
        cleaned_body=body_res.cleaned,
        cleaned_html=cleaned_html,
        cleaned_attachments=tuple(cleaned_atts),
        from_addr=bare_addr,
        from_name=name_res.cleaned,
        from_lookalike=from_lookalike,
        auth_ok=auth.ok,
        auth_status=auth.status,
        auth_detail=auth.detail,
    )


def merge_verdicts(status_a: str, reasons_a: Sequence[str], cred_a: int,
                   verdict_b: ScreenVerdict) -> tuple[str, list[str], int]:
    """Combine an upstream verdict (e.g. from ``gmail.unread``) with a downstream one."""
    st = _worst_status(status_a or VERDICT_CLEAN, verdict_b.status)
    reasons = list(_dedupe_reasons([*(reasons_a or ()), *verdict_b.reasons]))
    cred = max(int(cred_a or 0), verdict_b.credibility)
    if cred >= _CREDIBILITY_HOLD_AT:
        st = _worst_status(st, VERDICT_HELD)
        if "high_hidden_count" not in reasons:
            reasons = list(_dedupe_reasons([*reasons, "high_hidden_count"]))
    return st, reasons, cred


def held_model_stub(
    *,
    mail_id: str = "",
    from_addr: str = "",
    when: str = "",
    reasons: Sequence[str] = (),
    link: str = "",
    hint: str = "inspect in Gmail or at the desk",
) -> str:
    """Code-only notice handed to a model when a mail is ``held``.

    Contains ZERO sender words (no display name, no subject, no snippet, no
    body, no attachment names) — only the bare address, time, rule ids, and
    link/id.
    """
    who = stage_a_clean(from_addr, multiline=False) or "(unknown)"
    why = ", ".join(stage_a_clean(r, multiline=False) for r in reasons if r) or "screen"
    bits = [f"mail {mail_id}" if mail_id else "mail"]
    if when:
        bits.append(stage_a_clean(when, multiline=False))
    bits.append(f"from {who}")
    bits.append(f"[HELD BY MAIL SCREEN: {why}]")
    if link:
        bits.append(stage_a_clean(link, multiline=False))
    return " · ".join(bits) + f" — content withheld from model ({hint})"


__all__ = [
    "VERDICT_CLEAN",
    "VERDICT_FLAGGED",
    "VERDICT_HELD",
    "AuthVerdict",
    "ScreenVerdict",
    "TextScreenResult",
    "check_auth_results",
    "held_model_stub",
    "merge_verdicts",
    "parse_from_header",
    "screen_mail",
    "screen_text",
    "stage_a_clean",
    "strip_hidden_html",
]
