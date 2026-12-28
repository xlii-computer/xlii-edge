"""The glyph table: symbols and emoji, by group.

One table for every face. The TUI's ``:shortcode:`` popup (xlii/tui/shortcodes.py)
reads it through its terminal width filter; the Tauri/browser face shows it as a
picker by the input bar (face_assets/js/glyphs.js), where every glyph is safe to draw.
Codes follow the Slack/GitHub convention (hyphen-joined); entries are ``code: glyph``.
"""
from __future__ import annotations

GROUPS: tuple[tuple[str, dict[str, str]], ...] = (
    ("Emoji", {
        "thumbsup": "👍", "+1": "👍", "thumbsdown": "👎", "-1": "👎",
        "ok-hand": "👌", "wave": "👋", "clap": "👏", "raised-hands": "🙌",
        "pray": "🙏", "muscle": "💪", "handshake": "🤝", "point-up": "👆",
        "point-down": "👇", "point-left": "👈", "point-right": "👉",
        "fist": "✊", "punch": "👊", "eyes": "👀", "wave-hand": "👋",
        "smile": "😄", "grin": "😁", "joy": "😂", "rofl": "🤣", "wink": "😉",
        "blush": "😊", "thinking": "🤔", "neutral": "😐", "sweat-smile": "😅",
        "sob": "😭", "cry": "😢", "rage": "😡", "angry": "😠", "scream": "😱",
        "flushed": "😳", "cool": "😎", "nerd": "🤓", "party": "🥳",
        "exploding-head": "🤯", "shrug": "🤷", "facepalm": "🤦", "yawn": "🥱",
        "sleepy": "😴", "zany": "🤪", "smirk": "😏", "unamused": "😒",
        "skull": "💀", "ghost": "👻", "alien": "👽", "robot": "🤖", "poop": "💩",
        "clown": "🤡", "see-no-evil": "🙈", "unicorn": "🦄", "snake": "🐍",
        "heart": "❤️", "orange-heart": "🧡", "yellow-heart": "💛",
        "green-heart": "💚", "blue-heart": "💙", "purple-heart": "💜",
        "black-heart": "🖤", "white-heart": "🤍", "broken-heart": "💔",
        "sparkling-heart": "💖", "two-hearts": "💕", "100": "💯",
        "white-check-mark": "✅", "check": "✅", "heavy-check": "✔️",
        "x-mark": "❌", "cross-mark": "❌", "warning": "⚠️", "warn": "⚠️",
        "no-entry": "⛔", "question": "❓", "grey-question": "❔",
        "exclamation": "❗", "bangbang": "‼️", "recycle": "♻️",
        "sos": "🆘", "new": "🆕", "ok-button": "🆗", "up-button": "🆙",
        "prohibited": "🚫", "radioactive": "☢️", "biohazard": "☣️",
        "fire": "🔥", "rocket": "🚀", "tada": "🎉", "sparkles": "✨",
        "star": "⭐", "star2": "🌟", "boom": "💥", "zap": "⚡", "bulb": "💡",
        "bug": "🐛", "ant": "🐜", "wrench": "🔧", "hammer": "🔨",
        "hammer-and-wrench": "🛠️", "gear": "⚙️", "nut-and-bolt": "🔩",
        "package": "📦", "memo": "📝", "pencil": "✏️", "pushpin": "📌",
        "paperclip": "📎", "lock": "🔒", "unlock": "🔓", "key": "🔑",
        "mag": "🔍", "book": "📖", "books": "📚", "clipboard": "📋",
        "calendar": "📅", "chart-up": "📈", "chart-down": "📉", "bar-chart": "📊",
        "moneybag": "💰", "gem": "💎", "gift": "🎁", "bell": "🔔",
        "hourglass": "⌛", "watch": "⌚", "alarm": "⏰", "stopwatch": "⏱️",
        "computer": "💻", "phone": "📱", "envelope": "✉️", "inbox": "📥",
        "outbox": "📤", "floppy": "💾", "camera": "📷", "battery": "🔋",
        "electric-plug": "🔌", "flashlight": "🔦", "bomb": "💣", "pill": "💊",
        "test-tube": "🧪", "telescope": "🔭", "microscope": "🔬", "magnet": "🧲",
        "link": "🔗", "scissors": "✂️", "art": "🎨", "wave-box": "📨",
        "sunny": "☀️", "cloud": "☁️", "snowflake": "❄️",
        "umbrella": "☔", "rainbow": "🌈", "ocean": "🌊", "droplet": "💧",
        "snowman": "⛄", "coffee": "☕", "pizza": "🍕", "beer": "🍺",
        "cake": "🎂", "apple": "🍎", "seedling": "🌱", "leaves": "🍃",
        "cactus": "🌵", "sun": "🌞", "moon": "🌙", "earth": "🌍",
        "checkered-flag": "🏁", "triangular-flag": "🚩", "round-pushpin": "📍",
        "trophy": "🏆", "medal": "🏅", "crown": "👑", "dart": "🎯",
        "hourglass-flowing": "⏳", "wastebasket": "🗑️",
    }),
    ("Arrows", {
        "->": "→", "<-": "←", "<->": "↔", "=>": "⇒", "<=": "⇐", "<=>": "⇔",
        "^|": "↑", "v|": "↓",
        "arrow-r": "→", "arrow-l": "←", "arrow-u": "↑", "arrow-d": "↓",
        "arrow-lr": "↔", "arrow-ud": "↕",
        "arrow-ne": "↗", "arrow-nw": "↖", "arrow-se": "↘", "arrow-sw": "↙",
        "return": "↵",
    }),
    ("Boxes", {
        "box-tl": "╭", "box-tr": "╮", "box-bl": "╰", "box-br": "╯",
        "corner-tl": "┌", "corner-tr": "┐", "corner-bl": "└", "corner-br": "┘",
        "hline": "─", "vline": "│", "cross": "┼",
        "tee-l": "├", "tee-r": "┤", "tee-up": "┴", "tee-down": "┬",
        "heavy-h": "━", "heavy-v": "┃",
        "dbl-h": "═", "dbl-v": "║", "dbl-tl": "╔", "dbl-tr": "╗", "dbl-bl": "╚", "dbl-br": "╝",
        "block": "█", "block-l": "▌", "block-r": "▐", "block-u": "▀", "block-d": "▄",
        "shade-light": "░", "shade-med": "▒", "shade-dark": "▓",
    }),
    ("Math", {
        "times": "×", "div": "÷", "pm": "±", "mp": "∓",
        "neq": "≠", "leq": "≤", "geq": "≥", "approx": "≈", "equiv": "≡",
        "inf": "∞", "deg": "°", "sqrt": "√", "sum": "∑", "prod": "∏",
        "int": "∫", "partial": "∂", "nabla": "∇", "prop": "∝",
        "in": "∈", "notin": "∉", "subset": "⊂", "superset": "⊃",
        "union": "∪", "inter": "∩", "empty": "∅",
        "forall": "∀", "exists": "∃", "and": "∧", "or": "∨", "not": "¬", "xor": "⊕",
    }),
    ("Greek", {
        "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "Delta": "Δ",
        "theta": "θ", "lambda": "λ", "mu": "µ", "pi": "π", "sigma": "σ", "Sigma": "Σ",
        "phi": "φ", "omega": "ω", "Omega": "Ω",
    }),
    ("Marks", {
        "ellipsis": "…", "mdash": "—", "ndash": "–", "bullet": "•", "middot": "·",
        "dagger": "†", "ddagger": "‡", "section": "§", "para": "¶",
        "lsquo": "‘", "rsquo": "’", "ldquo": "“", "rdquo": "”", "prime": "′", "dprime": "″",
        "euro": "€", "pound": "£", "yen": "¥", "cent": "¢",
        "copy": "©", "reg": "®", "tm": "™",
    }),
)

EMOJI: dict[str, str] = {k: v for name, table in GROUPS if name == "Emoji" for k, v in table.items()}
SYMBOLS: dict[str, str] = {k: v for name, table in GROUPS if name != "Emoji" for k, v in table.items()}


def picker_groups() -> list[dict]:
    """The groups as the face draws them: one cell per glyph (the first code wins
    when aliases share a glyph, e.g. ``thumbsup`` / ``+1``)."""
    out = []
    for name, table in GROUPS:
        seen: set[str] = set()
        items = []
        for code, glyph in table.items():
            if glyph not in seen:
                seen.add(glyph)
                items.append([code, glyph])
        out.append({"name": name, "items": items})
    return out


__all__ = ["EMOJI", "GROUPS", "SYMBOLS", "picker_groups"]
