"""Text hygiene — portable text + credibility signals for untrusted ingress.

Product law (operator design 2026-08-12):

- **scan** — always safe; report portability + one **credibility** counter
  (injection-class Unicode only — not CRLF/BOM).
- **strip** — opt-in default pack: LF · drop UTF-8 BOM · strip invisible /
  stego / bidi control junk. Flags only for exceptions.
- Not a lab-watermark eraser. Not a language formatter (compose with ``/xtool``).
- Intended for paste · harness returns · attach · inbox — "take note" / Danger
  Will Robinson, not a full firewall.
- Stego carriers (muc-wire-hygiene H0, 2026-10-05): the Tags block
  (U+E0001, U+E0020–E007F — "invisible text") always counts and strips; a
  variation selector counts and strips only as a *carrier* — a run of two
  or more (VS1–16, U+E0100–E01EF) on any base, or a lone supplementary
  selector on anything but a CJK ideograph. A single VS15/VS16 on an emoji,
  an IVS on a kanji, and ZWJ sequences (a family emoji) stay sacred.
  Since the security audit (2026-11 rank 13): LRM/RLM/ALM strip like the
  other bidi controls, a lone VS on a base that takes none strips, and a ZWJ
  outside an emoji sequence or a complex script's letters strips.

Pure functions, no I/O side effects except the path helpers that read/write
bytes explicitly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

# ---------------------------------------------------------------------------
# Codepoint classes
# ---------------------------------------------------------------------------

# Injection-class / stego-ish: feed the credibility counter; stripped by default.
# ZWJ (U+200D) is *not* here — intentional emoji graphemes use it.
_CREDIBILITY_CODEPOINTS: dict[int, str] = {
    0x200B: "ZWSP",           # ZERO WIDTH SPACE
    0x200C: "ZWNJ",           # ZERO WIDTH NON-JOINER
    0xFEFF: "BOM",            # ZWNBSP / BOM mid-stream
    0x2060: "WJ",             # WORD JOINER
    0x00AD: "SOFT_HYPHEN",
    0x2000: "EN_QUAD",
    0x2001: "EM_QUAD",
    0x2002: "EN_SPACE",
    0x2003: "EM_SPACE",
    0x2004: "THREE_PER_EM",
    0x2005: "FOUR_PER_EM",
    0x2006: "SIX_PER_EM",
    0x2007: "FIGURE_SPACE",
    0x2008: "PUNCT_SPACE",
    0x2009: "THIN_SPACE",
    0x200A: "HAIR_SPACE",
    0x202F: "NNBSP",
    0x205F: "MMSP",
    0x3000: "IDEOGRAPHIC_SPACE",
    # Bidi / isolate controls (Trojan Source class)
    0x202A: "LRE",
    0x202B: "RLE",
    0x202C: "PDF",
    0x202D: "LRO",
    0x202E: "RLO",
    0x2066: "LRI",
    0x2067: "RLI",
    0x2068: "FSI",
    0x2069: "PDI",
    # Bidi marks (security audit 2026-11 rank 13: they survived the strip)
    0x200E: "LRM",
    0x200F: "RLM",
    0x061C: "ALM",
}
# Tags block — the "invisible text" carrier: every tag character counts.
_CREDIBILITY_CODEPOINTS[0xE0001] = "TAG_LANGUAGE"
for _o in range(0xE0020, 0xE0080):
    _CREDIBILITY_CODEPOINTS[_o] = "TAG"

# Variation selectors: a carrier only in context (see _vs_hits), never by table.
_VS_BASIC = range(0xFE00, 0xFE10)          # VS1–VS16 (VS15 U+FE0E, VS16 U+FE0F)
_VS_SUPP = range(0xE0100, 0xE01F0)         # VS17–VS256 (ideographic variation sequences)
_CJK = ((0x2E80, 0x2FDF), (0x3000, 0x303F), (0x3400, 0x4DBF), (0x4E00, 0x9FFF),
        (0xF900, 0xFAFF), (0x20000, 0x2FFFF))


def _is_vs(o: int) -> bool:
    return o in _VS_BASIC or o in _VS_SUPP


def _is_cjk(o: int) -> bool:
    return any(lo <= o <= hi for lo, hi in _CJK)


_ZWJ = 0x200D
_KEYCAP = 0x20E3
_KEYCAP_BASES = frozenset(map(ord, "0123456789#*"))
_SKIN_TONES = range(0x1F3FB, 0x1F400)
# Codepoints an emoji sequence is made of: pictographs, the text symbols that
# take an emoji presentation (©, ™, ↔, ⌚, ☀ …) and the regional indicators.
_EMOJI_RANGES = ((0x1F000, 0x1FAFF), (0x2600, 0x27BF), (0x2300, 0x23FF), (0x2B00, 0x2BFF),
                 (0x2190, 0x21FF), (0x2100, 0x214F), (0x25A0, 0x25FF), (0x2900, 0x297F),
                 (0x3030, 0x3030), (0x303D, 0x303D), (0x3297, 0x3297), (0x3299, 0x3299),
                 (0x00A9, 0x00A9), (0x00AE, 0x00AE), (0x203C, 0x203C), (0x2049, 0x2049),
                 (0x24C2, 0x24C2))


def _is_emoji_part(o: int) -> bool:
    return any(lo <= o <= hi for lo, hi in _EMOJI_RANGES)


def _is_script_letter(o: int) -> bool:
    """A letter or mark outside ASCII: a complex script's ZWJ (Devanagari half
    forms, Malayalam chillu) joins two of these."""
    import unicodedata

    return o > 0x7F and unicodedata.category(chr(o))[:1] in ("L", "M")


def _zwj_hits(text: str, hits: dict[int, str]) -> None:
    """A zero-width joiner is kept only inside an emoji sequence or between two
    letters of a complex script; a run, or one touching ASCII, a space,
    punctuation or an end, is a carrier (``ad\u200dmin``) — security audit
    2026-11 rank 13."""
    n = len(text)
    i = 0
    while i < n:
        if ord(text[i]) != _ZWJ:
            i += 1
            continue
        j = i
        while j < n and ord(text[j]) == _ZWJ:
            j += 1
        k = i - 1                       # the base before it, past selectors and skin tones
        while k >= 0 and (_is_vs(ord(text[k])) or ord(text[k]) in _SKIN_TONES):
            k -= 1
        before = ord(text[k]) if k >= 0 else 0
        after = ord(text[j]) if j < n else 0
        kept = j - i == 1 and ((_is_emoji_part(before) and _is_emoji_part(after))
                               or (_is_script_letter(before) and _is_script_letter(after)))
        if not kept:
            for m in range(i, j):
                hits[m] = "ZWJ_STRAY"
        i = j


def _vs_hits(text: str) -> dict[int, str]:
    """Indices of variation selectors (and zero-width joiners) that read as a
    *carrier*: a run of two or more selectors; a lone supplementary selector
    whose base is not a CJK ideograph; a lone VS1–VS16 on a base that takes no
    variation — not an emoji part, not a CJK ideograph, not a keycap's digit
    (security audit 2026-11 rank 13); and a stray ZWJ (:func:`_zwj_hits`). A
    single VS15/VS16 on an emoji is not a hit."""
    hits: dict[int, str] = {}
    i, n = 0, len(text)
    while i < n:
        o = ord(text[i])
        if not _is_vs(o):
            i += 1
            continue
        j = i
        while j < n and _is_vs(ord(text[j])):
            j += 1
        run = j - i
        base = ord(text[i - 1]) if i > 0 else 0
        if run >= 2:
            for k in range(i, j):
                hits[k] = "VS_RUN"
        elif o in _VS_SUPP and not _is_cjk(base):
            hits[i] = "VS_SUPP"
        elif o in _VS_BASIC and not (_is_emoji_part(base) or _is_cjk(base) or (
                base in _KEYCAP_BASES and j < n and ord(text[j]) == _KEYCAP)):
            hits[i] = "VS_LONE"
        i = j
    _zwj_hits(text, hits)
    return hits

# Exotic spaces → ASCII space on strip (still credibility hits when present).
_SPACE_TO_ASCII = frozenset({
    0x2000, 0x2001, 0x2002, 0x2003, 0x2004, 0x2005, 0x2006,
    0x2007, 0x2008, 0x2009, 0x200A, 0x202F, 0x205F, 0x3000,
})

# Pure strip (remove, no substitute).
_STRIP_AWAY = frozenset({
    0x200B, 0x200C, 0xFEFF, 0x2060, 0x00AD,
    0x202A, 0x202B, 0x202C, 0x202D, 0x202E,
    0x2066, 0x2067, 0x2068, 0x2069,
    0x200E, 0x200F, 0x061C,
    0xE0001, *range(0xE0020, 0xE0080),
})

UTF8_BOM = b"\xef\xbb\xbf"

_NEWLINE_LABELS = {
    "lf": "LF",
    "crlf": "CRLF",
    "cr": "CR",
    "mixed": "mixed",
    "none": "none",
}


@dataclass(frozen=True)
class Finding:
    """One hygiene finding (portability or credibility class)."""

    kind: str          # e.g. "bom", "newlines", "encoding", "unicode"
    label: str         # short machine label (ZWSP, CRLF, …)
    count: int = 1
    detail: str = ""
    credibility: bool = False  # True → counts toward credibility score


@dataclass
class HygieneReport:
    """Result of scanning text or a file."""

    path: Optional[str] = None
    encoding: str = "utf-8"
    encoding_note: str = ""
    has_bom: bool = False
    newlines: str = "none"  # lf | crlf | cr | mixed | none
    findings: list[Finding] = field(default_factory=list)
    credibility: int = 0
    text: str = ""  # decoded body (BOM not included in text if stripped at decode)
    raw_size: int = 0
    binary_suspect: bool = False
    error: str = ""

    @property
    def ok(self) -> bool:
        return not self.error and not self.binary_suspect

    def summary_lines(self) -> list[str]:
        """Human report lines (no color)."""
        who = self.path or "(text)"
        if self.error:
            return [f"hygiene · {who}", f"  error: {self.error}"]
        if self.binary_suspect:
            return [
                f"hygiene · {who}",
                "  binary-suspect: null bytes — skipped (not text hygiene)",
            ]
        lines = [f"hygiene · {who}"]
        nl = _NEWLINE_LABELS.get(self.newlines, self.newlines)
        lines.append(f"  newlines: {nl}")
        lines.append(f"  bom: {'UTF-8 BOM' if self.has_bom else 'none'}")
        enc = self.encoding
        if self.encoding_note:
            enc = f"{enc} ({self.encoding_note})"
        lines.append(f"  encoding: {enc}")
        lines.append(f"  credibility: {self.credibility}")
        for f in self.findings:
            if not f.credibility:
                continue
            bit = f"    · {f.label}"
            if f.count > 1:
                bit += f" ×{f.count}"
            if f.detail:
                bit += f"  ({f.detail})"
            lines.append(bit)
        if self.credibility == 0 and not any(f.credibility for f in self.findings):
            lines.append("    · (no injection-class Unicode)")
        # portability extras already in newlines/bom; other non-cred findings
        for f in self.findings:
            if f.credibility or f.kind in ("bom", "newlines", "encoding"):
                continue
            bit = f"  note: {f.label}"
            if f.count > 1:
                bit += f" ×{f.count}"
            if f.detail:
                bit += f" — {f.detail}"
            lines.append(bit)
        return lines


@dataclass(frozen=True)
class StripOptions:
    """Default pack + rare exceptions."""

    newlines: str = "lf"       # lf | crlf | keep
    strip_bom: bool = True
    strip_unicode_junk: bool = True
    # Future: encoding conversion stays explicit elsewhere.


@dataclass(frozen=True)
class StripResult:
    text: str
    changed: bool
    report_before: HygieneReport
    applied: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Core scan / strip on str
# ---------------------------------------------------------------------------


def classify_newlines(text: str) -> str:
    """Return lf | crlf | cr | mixed | none."""
    has_crlf = "\r\n" in text
    # lone CR / LF after removing CRLF pairs
    tmp = text.replace("\r\n", "\0")
    has_lf = "\n" in tmp
    has_cr = "\r" in tmp
    kinds = sum([has_crlf, has_lf, has_cr])
    if kinds == 0:
        return "none"
    if kinds > 1:
        return "mixed"
    if has_crlf:
        return "crlf"
    if has_cr:
        return "cr"
    return "lf"


def scan_text(text: str, *, path: Optional[str] = None) -> HygieneReport:
    """Scan already-decoded text (no BOM byte — pass has_bom separately if known)."""
    return _scan_decoded(text, path=path, has_bom=False, encoding="utf-8", encoding_note="")


def _scan_decoded(
    text: str,
    *,
    path: Optional[str],
    has_bom: bool,
    encoding: str,
    encoding_note: str,
    raw_size: int = 0,
) -> HygieneReport:
    findings: list[Finding] = []
    nl = classify_newlines(text)
    if nl not in ("lf", "none"):
        findings.append(Finding(
            kind="newlines",
            label=_NEWLINE_LABELS.get(nl, nl),
            detail="portability — strip defaults to LF",
            credibility=False,
        ))
    if has_bom:
        findings.append(Finding(
            kind="bom",
            label="UTF-8 BOM",
            detail="portability — strip drops BOM by default",
            credibility=False,
        ))

    # Count credibility codepoints
    counts: dict[int, int] = {}
    for ch in text:
        o = ord(ch)
        if o in _CREDIBILITY_CODEPOINTS:
            counts[o] = counts.get(o, 0) + 1

    credibility = 0
    for o, n in sorted(counts.items()):
        label = _CREDIBILITY_CODEPOINTS[o]
        findings.append(Finding(
            kind="unicode",
            label=label,
            count=n,
            detail=f"U+{o:04X}",
            credibility=True,
        ))
        credibility += n
    # Variation selectors count only as carriers (a run, or a lone
    # supplementary one off a CJK base) — a single VS16 on an emoji is clean.
    vs = _vs_hits(text)
    for label, detail in (("VS_RUN", "variation-selector carrier"), ("VS_SUPP", "variation-selector carrier"),
                          ("VS_LONE", "variation selector on a base that takes none"),
                          ("ZWJ_STRAY", "zero-width joiner outside an emoji or a script's letters")):
        n = sum(1 for v in vs.values() if v == label)
        if n:
            findings.append(Finding(kind="unicode", label=label, count=n, detail=detail, credibility=True))
            credibility += n

    return HygieneReport(
        path=path,
        encoding=encoding,
        encoding_note=encoding_note,
        has_bom=has_bom,
        newlines=nl,
        findings=findings,
        credibility=credibility,
        text=text,
        raw_size=raw_size or len(text.encode("utf-8", errors="replace")),
    )


def strip_text(text: str, opts: Optional[StripOptions] = None) -> tuple[str, list[str]]:
    """Apply the default strip pack to *text*. Returns (new_text, applied_labels)."""
    opts = opts or StripOptions()
    applied: list[str] = []
    out = text

    if opts.strip_unicode_junk:
        buf: list[str] = []
        stripped_n = 0
        spaced_n = 0
        vs = _vs_hits(out)
        for idx, ch in enumerate(out):
            o = ord(ch)
            if o in _STRIP_AWAY or idx in vs:
                stripped_n += 1
                continue
            if o in _SPACE_TO_ASCII:
                buf.append(" ")
                spaced_n += 1
                continue
            buf.append(ch)
        out = "".join(buf)
        if stripped_n:
            applied.append(f"unicode-strip×{stripped_n}")
        if spaced_n:
            applied.append(f"exotic-space→ASCII×{spaced_n}")

    if opts.newlines == "lf":
        before = out
        out = out.replace("\r\n", "\n").replace("\r", "\n")
        if out != before:
            applied.append("newlines→LF")
    elif opts.newlines == "crlf":
        before = out
        mid = out.replace("\r\n", "\n").replace("\r", "\n")
        out = mid.replace("\n", "\r\n")
        if out != before:
            applied.append("newlines→CRLF")
    # keep: no change

    return out, applied


def normalize_text(
    text: str,
    opts: Optional[StripOptions] = None,
    *,
    path: Optional[str] = None,
) -> StripResult:
    """Scan then strip; return before-report + result."""
    before = scan_text(text, path=path)
    new, applied = strip_text(text, opts)
    return StripResult(
        text=new,
        changed=new != text,
        report_before=before,
        applied=applied,
    )


# ---------------------------------------------------------------------------
# Path helpers (bytes in / out)
# ---------------------------------------------------------------------------


def _looks_binary(data: bytes) -> bool:
    if not data:
        return False
    # NUL in first 8KiB → binary
    return b"\x00" in data[:8192]


def decode_bytes(data: bytes) -> tuple[str, bool, str, str]:
    """Decode *data* → (text, has_bom, encoding, encoding_note).

    Prefers UTF-8. Falls back to cp1252 with a note (common Windows paste).
    Does not silently invent encodings beyond that pair for MVP.
    """
    has_bom = data.startswith(UTF8_BOM)
    body = data[len(UTF8_BOM):] if has_bom else data
    try:
        return body.decode("utf-8"), has_bom, "utf-8", ("with BOM" if has_bom else "")
    except UnicodeDecodeError:
        # Not UTF-8 -- fall through to the cp1252 attempt below, then to lossy replace.
        pass
    # Windows-ish fallback — report clearly
    try:
        return body.decode("cp1252"), has_bom, "cp1252", "fallback from non-UTF-8"
    except UnicodeDecodeError:
        text = body.decode("utf-8", errors="replace")
        return text, has_bom, "utf-8", "lossy replace"


def scan_bytes(data: bytes, *, path: Optional[str] = None) -> HygieneReport:
    if _looks_binary(data):
        return HygieneReport(
            path=path,
            binary_suspect=True,
            raw_size=len(data),
            error="",
        )
    text, has_bom, enc, note = decode_bytes(data)
    return _scan_decoded(
        text,
        path=path,
        has_bom=has_bom,
        encoding=enc,
        encoding_note=note,
        raw_size=len(data),
    )


def scan_path(path: Path) -> HygieneReport:
    try:
        data = Path(path).read_bytes()
    except OSError as e:
        return HygieneReport(path=str(path), error=f"{type(e).__name__}: {e}")
    if _looks_binary(data):
        # A binary file gets the structure checks (muc-wire-hygiene H4):
        # magic vs. name, trailing data, polyglot, metadata strings.
        from xlii.attachment_hygiene import scan_attachment

        return scan_attachment(data, name=str(path))
    return scan_bytes(data, path=str(path))


def strip_path(
    path: Path,
    opts: Optional[StripOptions] = None,
    *,
    write: bool = True,
) -> tuple[HygieneReport, StripResult, Optional[str]]:
    """Scan + strip a file. If *write*, rewrite as UTF-8 (no BOM) with chosen newlines.

    Returns (before_report, strip_result, error_or_none).
    """
    opts = opts or StripOptions()
    path = Path(path)
    try:
        data = path.read_bytes()
    except OSError as e:
        err = f"{type(e).__name__}: {e}"
        return HygieneReport(path=str(path), error=err), StripResult(
            text="", changed=False, report_before=HygieneReport(path=str(path), error=err),
        ), err

    before = scan_bytes(data, path=str(path))
    if before.binary_suspect:
        return before, StripResult(
            text="", changed=False, report_before=before,
        ), "binary-suspect"
    if before.error:
        return before, StripResult(
            text="", changed=False, report_before=before,
        ), before.error

    new_text, applied = strip_text(before.text, opts)
    applied = list(applied)
    # BOM on disk: drop by default; --keep-bom preserves a leading UTF-8 BOM.
    want_bom = before.has_bom and not opts.strip_bom
    drop_bom = before.has_bom and opts.strip_bom
    if drop_bom:
        applied.append("bom-drop")
    changed = new_text != before.text or drop_bom

    result = StripResult(
        text=new_text,
        changed=changed,
        report_before=before,
        applied=applied,
    )
    if not write or not changed:
        return before, result, None

    try:
        from xlii.atomicio import write_text_atomic

        if want_bom:
            # Atomic writer is text-mode no-BOM; write bytes to keep BOM.
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(UTF8_BOM + new_text.encode("utf-8"))
        else:
            write_text_atomic(path, new_text, encoding="utf-8")
    except OSError as e:
        return before, result, f"{type(e).__name__}: {e}"
    return before, result, None


def format_report(report: HygieneReport) -> str:
    return "\n".join(report.summary_lines())


def credibility_of(text: str) -> int:
    """Convenience: injection-class count only."""
    return scan_text(text).credibility


def note_ingress(text: str, *, source: str = "") -> str:
    """One-line **take note** for untrusted ingress, or ``""`` if credibility is 0.

    Used at harness capture, inbox drain, and similar seams — operator-visible
    "Danger Will Robinson" / take-note, never auto-strip.
    """
    n = credibility_of(text or "")
    if n <= 0:
        return ""
    src = f" · {source}" if source else ""
    return (
        f"take note · credibility {n}{src} "
        f"— injection-class Unicode · /hygiene scan"
    )


def enrich_meta(meta: Optional[dict], text: str, *, source: str = "") -> dict:
    """Copy *meta* and attach ``credibility`` / ``hygiene_note`` when dirty."""
    out = dict(meta or {})
    n = credibility_of(text or "")
    if n > 0:
        out["credibility"] = n
        out["hygiene_note"] = note_ingress(text, source=source)
    return out


# ---------------------------------------------------------------------------
# Confusables — the --strict slot (muc-wire-hygiene H3)
# ---------------------------------------------------------------------------

# Lookalikes of Latin letters and digits from other scripts: Cyrillic, Greek,
# Armenian, Cherokee, a few symbols. Data, not a dependency; ~100 entries. The
# skeleton of a name maps each of these to the Latin it looks like, after NFKC
# (fullwidth, ligatures and the like fold there). Two names with one skeleton
# and different bytes are a near-match — a warning, never a block: on the
# farm, fingerprints stay the only identity that counts.
_CONFUSABLES: dict[str, str] = {
    # Cyrillic lowercase
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p", "\u0441": "c", "\u0443": "y",
    "\u0445": "x", "\u0456": "i", "\u0458": "j", "\u0455": "s", "\u04bb": "h", "\u0501": "d",
    "\u051b": "q", "\u051d": "w", "\u0261": "g", "\u043a": "k", "\u043c": "m", "\u0442": "t",
    "\u0432": "b", "\u043d": "h", "\u0433": "r", "\u044c": "b", "\u0ab5": "v",
    # Cyrillic uppercase
    "\u0410": "A", "\u0412": "B", "\u0415": "E", "\u041a": "K", "\u041c": "M", "\u041d": "H",
    "\u041e": "O", "\u0420": "P", "\u0421": "C", "\u0422": "T", "\u0425": "X", "\u0423": "Y",
    "\u0405": "S", "\u0406": "I", "\u0408": "J", "\u0417": "3", "\u04ae": "Y", "\u0472": "O",
    # Greek
    "\u03b1": "a", "\u03bf": "o", "\u03bd": "v", "\u03c1": "p", "\u03c4": "t", "\u03c5": "u",
    "\u03ba": "k", "\u03b5": "e", "\u03b9": "i", "\u03c7": "x", "\u03b3": "y", "\u03c9": "w",
    "\u0391": "A", "\u0392": "B", "\u0395": "E", "\u0396": "Z", "\u0397": "H", "\u0399": "I",
    "\u039a": "K", "\u039c": "M", "\u039d": "N", "\u039f": "O", "\u03a1": "P", "\u03a4": "T",
    "\u03a5": "Y", "\u03a7": "X", "\u03bc": "u",
    # Armenian
    "\u0570": "h", "\u0578": "n", "\u0585": "o", "\u057d": "u", "\u0581": "g", "\u0563": "q",
    "\u054f": "S", "\u0555": "O", "\u053f": "K",
    # Cherokee
    "\u13aa": "A", "\u13a0": "D", "\u13ac": "E", "\u13a1": "R", "\u13a2": "T", "\u13c0": "G",
    "\u13bb": "M", "\u13c2": "h", "\u13c3": "G", "\u13ab": "J", "\u13ad": "I", "\u13de": "L",
    "\u13df": "C", "\u13d2": "R", "\u13e3": "W", "\u13e6": "S", "\u13a9": "y",
    # Latin-script lookalikes and symbols
    "\u0131": "i", "\u0237": "j", "\u0251": "a", "\u1d0f": "o", "\u01c0": "l", "\u2113": "l",
    "\u00d7": "x", "\u0e50": "o", "\u2080": "0", "\u2081": "1", "\u01c3": "!",
    # digits
    "\u0660": "0", "\u06f0": "0", "\u0661": "1", "\u0662": "2", "\u0663": "3",
}
_LATIN_SAFE = re.compile(r"^[\x00-\x7f]*$")


def skeleton(text: str) -> str:
    """The name as it reads: NFKC-folded, every confusable mapped to the Latin
    it looks like, lower-cased. Equal skeletons with different bytes are a
    near-match."""
    import unicodedata

    folded = unicodedata.normalize("NFKC", str(text or ""))
    return "".join(_CONFUSABLES.get(ch, ch) for ch in folded).lower()


def strict_confusables(text: str) -> list[Finding]:
    """One finding per confusable character in *text* — which script it came
    from and what it reads as. Empty for plain ASCII. Not a credibility hit:
    a Greek letter in a proper noun is not an injection; the finding is for a
    *name* that should have been Latin and is not."""
    import unicodedata

    text = str(text or "")
    if _LATIN_SAFE.match(text):
        return []
    out: list[Finding] = []
    seen: dict[str, int] = {}
    for ch in text:
        hit = _CONFUSABLES.get(ch)
        if hit is None:
            folded = unicodedata.normalize("NFKC", ch)
            if not (folded != ch and _LATIN_SAFE.match(folded)):
                continue
        seen[ch] = seen.get(ch, 0) + 1
    for ch, n in seen.items():
        try:
            name = unicodedata.name(ch)
        except ValueError:
            name = f"U+{ord(ch):04X}"
        reads = _CONFUSABLES.get(ch) or unicodedata.normalize("NFKC", ch)
        out.append(Finding(kind="confusable", label=name, count=n,
                           detail=f"U+{ord(ch):04X} reads as {reads!r}", credibility=False))
    return out


def near_match(name: str, known: "list[str] | set[str] | tuple[str, ...]") -> Optional[str]:
    """The known name *name* looks like but is not (same skeleton, different
    bytes), or None. Case-insensitive on the known side; identical bytes are
    never a match."""
    import unicodedata

    name = str(name or "")
    sk = skeleton(name)
    if not sk:
        return None
    if _LATIN_SAFE.match(name) and unicodedata.normalize("NFKC", name) == name:
        return None                # a plain name is never the suspect; the lookalike is
    for other in known:
        if other == name:
            continue
        if skeleton(other) == sk:
            return other
    return None


# Exported name list for docs/tests that assert the public surface.
__all__ = [
    "Finding",
    "HygieneReport",
    "StripOptions",
    "StripResult",
    "classify_newlines",
    "scan_text",
    "scan_bytes",
    "scan_path",
    "strip_text",
    "normalize_text",
    "strip_path",
    "format_report",
    "credibility_of",
    "note_ingress",
    "enrich_meta",
    "decode_bytes",
    "UTF8_BOM",
    "skeleton",
    "strict_confusables",
    "near_match",
]
