"""The film's render engines — which video card renders a film's scenes, and
what each takes (proposals/google-ecosphere.md §4.1, G1).

The film task (``xlii/stock_tasks/film.toml``) names its engine in
``engine=`` — a video card whose actions have the same names and shapes:
``start`` (paid, the owner's line), ``status`` (observe, polled by the wait
step), ``last-frame``. Each engine's script declares what a film needs to know
about one of its models, :class:`FilmLimits`, through ``film_limits(model)``:

* the render lengths it takes (whole seconds) — grok-imagine 6 to 15 s
  (10 on the base model), Veo per model (8 s only on Veo 3, 5–8 s on Veo 2,
  4/6/8 s on Veo 3.1);
* the cut list's range — the shortest and the longest scene a cut list makes
  for it. The longest is the longest render. The shortest is the shortest
  render, or half the longest when that is less: the cutlist card's audio
  rule needs ``max >= 2 × min`` (a beat or a pause can leave any remainder,
  and only that rule guarantees every remainder can still be cut legally). A
  scene shorter than the model's shortest render is rendered at that length
  and the stitch cuts the take to its scene — the cut list's estimate counts
  the render, so the owner sees what it costs. Veo: 4 to 8 s on every model;
* how many reference pictures a scene may name beside the picture that leads
  it in (the last frame of the scene before): grok-imagine takes that frame as
  one more reference (its limit less one), Veo as the first frame (its
  reference images are separate: 3 on Veo 3.1, none on Veo 2 and 3);
* the list price per second, when one is known.

Nothing here reads a file or reaches the network.
"""

from __future__ import annotations

import importlib
import math
from dataclasses import dataclass
from typing import Any, Optional

from xlii.instrument_scripts import Refusal

ENGINES = {
    "grok-video": "xlii.instrument_scripts.grok_video",
    "gemini-video": "xlii.instrument_scripts.gemini_video",
}
DEFAULT_ENGINE = "grok-video"
# Engines announced with no public API (productions P7): listed, so the slot
# is visible, and refused by this reason wherever one is named — never a
# card, never in the film task's engine enum, no model id invented. Where it
# was checked, so the next reader looks there first.
PREVIEW = {
    "muse-video": ("Meta Muse Video, preview; no public API — Meta's Model API lists no video model "
                   "(https://dev.meta.ai/docs/overview, checked 2026-10-25)"),
}


@dataclass(frozen=True)
class FilmLimits:
    engine: str
    model: str
    durations: tuple[int, ...]          # the render lengths the model takes, whole seconds, ascending
    cut_min: float                      # the shortest scene a cut list makes for it, seconds
    cut_max: float                      # the longest (= the longest render)
    scene_refs: int                     # refs a scene may name beside the picture that leads it in
    usd_per_second: Optional[float]     # the list price, None when unknown

    def render_seconds(self, start: float, end: float) -> int:
        """The render that covers a segment: the shortest length the model
        takes that is at least the segment (counted in whole milliseconds,
        rounded up to whole seconds), the longest when none is. The stitch cuts
        the take to the segment, or holds its last frame."""
        ms = round((float(end) - float(start)) * 1000)
        need = math.ceil(ms / 1000)
        fits = [d for d in self.durations if d >= need]
        return fits[0] if fits else self.durations[-1]

    def usd(self, seconds: int) -> Optional[float]:
        if self.usd_per_second is None:
            return None
        return round(self.usd_per_second * int(seconds), 4)


def cut_range(durations: tuple[int, ...]) -> tuple[float, float]:
    """``(cut_min, cut_max)`` for a model's render lengths: the longest, and
    the shortest or half the longest, whichever is less (module doc)."""
    top = max(durations)
    return float(min(min(durations), top / 2)), float(top)


def engine_module(engine: Any) -> Any:
    name = str(engine or DEFAULT_ENGINE).strip()
    if name in PREVIEW:
        raise Refusal(f"{name}: {PREVIEW[name]} — nothing renders on it; nothing was spent or written")
    module = ENGINES.get(name)
    if module is None:
        raise Refusal(f"engine is one of {', '.join(ENGINES)}, got {str(engine)[:40]!r}")
    return importlib.import_module(module)


def limits(engine: Any, model: Any = "") -> FilmLimits:
    """What a film needs to know of *engine*'s *model* (its default when
    empty); a Refusal names an unknown engine or a model it does not have."""
    mod = engine_module(engine)
    chosen = str(model or "").strip() or mod.DEFAULT_MODEL
    return mod.film_limits(chosen)


def default_model(engine: Any) -> str:
    return str(engine_module(engine).DEFAULT_MODEL)


def listing() -> list[str]:
    """Every engine a film can name, one line each: the ones that render with
    their default model and lengths, then the previews as unavailable."""
    out = []
    for name in ENGINES:
        lim = limits(name)
        price = f"${lim.usd_per_second:.2f}/s" if lim.usd_per_second is not None else "price unknown"
        span = (f"{lim.durations[0]} s" if lim.durations[0] == lim.durations[-1]
                else f"{lim.durations[0]}–{lim.durations[-1]} s")
        out.append(f"{name} — renders · default {lim.model} · {span} a scene · {price}")
    out.extend(f"{name} — unavailable · {why}" for name, why in PREVIEW.items())
    return out


__all__ = ["DEFAULT_ENGINE", "ENGINES", "PREVIEW", "FilmLimits", "cut_range", "default_model", "engine_module",
           "limits", "listing"]
