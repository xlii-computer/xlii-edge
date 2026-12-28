"""Charts from the store — a price series drawn as an image (E5).

proposals/watch-engine.md E5: "a price or volume series straight from the
store, drawn as an image". Pillow only (always installed with xlii); no
plotting library. ``xlii watch chart`` writes under ``<config>/watch/charts/``;
a brief trip writes its chart beside the trip (``trips/<trip id>.png``) and
names the file in the ask. Code draws it; nothing here reads a model's words.
"""

from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

W, H = 800, 400
PAD_L, PAD_R, PAD_T, PAD_B = 70, 24, 44, 40
MIN_POINTS = 2


class ChartError(Exception):
    """A chart could not be drawn for a reason other than too few quotes."""


def charts_dir(base: Optional[Path] = None) -> Path:
    from xlii.watch_engine import _root

    return _root(base) / "charts"


def series(subject: str, *, days: int = 30, now: Optional[float] = None,
           base: Optional[Path] = None) -> list[tuple[float, float]]:
    """``[(ts, price)]`` ascending for *subject* over the last *days*."""
    from xlii.watch_engine import read_observations

    t = time.time() if now is None else now
    out = []
    import math

    for r in read_observations(subject, since=t - days * 86400, kind="quote", base=base):
        try:
            ts, price = float(r.get("ts") or 0), float(r.get("price"))
        except (TypeError, ValueError):
            continue
        if math.isfinite(price) and math.isfinite(ts):
            out.append((ts, price))
    out.sort()
    return out


def draw_series(points: list[tuple[float, float]], *, title: str, currency: str = "") -> Any:
    """A Pillow image of the line. Raises ValueError below MIN_POINTS."""
    from PIL import Image, ImageDraw, ImageFont

    if len(points) < MIN_POINTS:
        raise ValueError(f"need at least {MIN_POINTS} quotes to draw a series")
    font = ImageFont.load_default()
    im = Image.new("RGB", (W, H), (250, 250, 247))
    d = ImageDraw.Draw(im)
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    if x1 == x0:
        x1 = x0 + 1
    if y1 == y0:
        y0, y1 = y0 - 1, y1 + 1
    span = y1 - y0
    y0, y1 = y0 - span * 0.08, y1 + span * 0.08
    left, right, top, bottom = PAD_L, W - PAD_R, PAD_T, H - PAD_B

    def X(ts: float) -> float:
        return left + (ts - x0) / (x1 - x0) * (right - left)

    def Y(p: float) -> float:
        return bottom - (p - y0) / (y1 - y0) * (bottom - top)

    # frame and four gridlines with their prices
    d.rectangle([left, top, right, bottom], outline=(200, 200, 196))
    for i in range(5):
        p = y0 + (y1 - y0) * i / 4
        y = Y(p)
        d.line([(left, y), (right, y)], fill=(232, 232, 228))
        d.text((8, y - 6), f"{p:,.2f}", fill=(90, 90, 90), font=font)
    # the line
    pts = [(X(ts), Y(p)) for ts, p in points]
    d.line(pts, fill=(28, 90, 180), width=2)
    for x, y in (pts[0], pts[-1]):
        d.ellipse([x - 3, y - 3, x + 3, y + 3], fill=(28, 90, 180))
    # dates at both ends and the last price
    d.text((left, bottom + 8), datetime.fromtimestamp(x0).strftime("%Y-%m-%d %H:%M"), fill=(90, 90, 90), font=font)
    end = datetime.fromtimestamp(x1).strftime("%Y-%m-%d %H:%M")
    d.text((right - 6 * len(end), bottom + 8), end, fill=(90, 90, 90), font=font)
    d.text((left, 12), title, fill=(30, 30, 30), font=font)
    last = f"last {ys[-1]:,.2f} {currency}".rstrip()
    d.text((right - 6 * len(last), 12), last, fill=(30, 30, 30), font=font)
    d.text((left, 26), f"{len(points)} quotes · low {min(ys):,.2f} · high {max(ys):,.2f}", fill=(110, 110, 110), font=font)
    return im


def chart_series(subject: str, *, days: int = 30, out: Optional[Path] = None,
                 now: Optional[float] = None, base: Optional[Path] = None) -> Optional[Path]:
    """Draw *subject*'s stored quotes of the last *days* to a PNG. The file
    lands under ``charts/`` as ``<SUBJECT>-<days>d.png`` unless *out* is
    given (a brief's chart goes to ``trips/<trip id>.png``). None when the
    store holds fewer than two quotes; ChartError, naming the cause, when
    drawing or writing fails (callers that treat a chart as a courtesy catch
    it)."""
    subj = subject.strip().upper()
    pts = series(subj, days=days, now=now, base=base)
    if len(pts) < MIN_POINTS:
        return None
    try:
        from xlii.watch_engine import read_observations

        rows = read_observations(subj, kind="quote", base=base)
        currency = str((rows[-1] if rows else {}).get("currency") or "")
        im = draw_series(pts, title=f"{subj} · last {days}d · from the watch store", currency=currency)
        path = Path(out).expanduser() if out else charts_dir(base) / f"{subj}-{days}d.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        im.save(path, format="PNG")
        return path
    except ImportError as e:
        raise ChartError(f"Pillow is not installed ({e})") from e
    except Exception as e:  # noqa: BLE001
        raise ChartError(f"{type(e).__name__}: {e}") from e
