"""Daemon pool plugin sources — generic card-driven fetches, weather first (speak-easy #53).

Any installed plugin whose manifest declares a ``pool_source:`` block (action,
kind, category, cadence, optional ``params_from_vault``) can feed rows into the
daemon's shared public pool without new daemon code. Weather via ``open-meteo``
is the first card to declare one; FDIC, GDELT, or other cards follow the same
shape.

Security & privacy boundaries:
- **Off by stock default:** a declaring card is NEVER fetched until the owner
  explicitly registers it (owner line or approved ``/play`` plan door, never a
  seat on its own).
- **Card door & fetch limits:** every outbound fetch runs through
  :func:`xlii.plugin_call.invoke_action` (SSRF/tailnet block, 5 MiB body cap,
  total wall-clock timeout) with ``seat=NO_SEAT``.
- **DARK fail-closed:** nothing is fetched while the house is DARK (an
  unreadable power meter counts as DARK).
- **Coarse town only, zero coordinates leaked:** vault-stored ``latitude`` /
  ``longitude`` are passed only to the upstream weather request and NEVER
  written into readings, summaries, wire replies, prompts, or logs.
- **Fahrenheit display:** weather readings normalize to Fahrenheit (°F) and
  miles per hour (mph) for both the Live DJ and the paperbot phone wire.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import hmac
import json
import math
import os
import tempfile
import time
from pathlib import Path
from typing import Any, Optional

SOURCES_FILE = "pool_sources.json"
READINGS_FILE = "pool_readings.json"
LOCK_FILE = ".pool_sources.lock"

READINGS_MAX_BYTES = 512 << 10  # 512 KiB hard ceiling on pool_readings.json
SUMMARY_MAX_CHARS = 1200
PLACE_MAX_CHARS = 80
WAITING_ON_WEATHER_REASON = "Waiting on the daemon's first weather reading."
NOT_CONFIGURED = "not configured yet"   # the daemon's row for a source whose vault keys are not set
PIN_CHANGED_PREFIX = "card changed since enrollment"
PIN_MISSING_PREFIX = "missing source pin"

# WMO weather interpretation codes (aligned with xlii/stock_plugins/open-meteo.md)
_WMO_SKY: dict[int, str] = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    56: "Light freezing drizzle",
    57: "Dense freezing drizzle",
    61: "Slight rain",
    63: "Moderate rain",
    65: "Heavy rain",
    66: "Light freezing rain",
    67: "Heavy freezing rain",
    71: "Slight snow",
    73: "Moderate snow",
    75: "Heavy snow",
    77: "Snow grains",
    80: "Slight rain showers",
    81: "Moderate rain showers",
    82: "Violent rain showers",
    85: "Slight snow showers",
    86: "Heavy snow showers",
    95: "Thunderstorm",
    96: "Thunderstorm with slight hail",
    99: "Thunderstorm with heavy hail",
}


def _pool_dir(base: Optional[Path] = None) -> Path:
    if base is not None:
        return Path(base)
    from xlii.radio import state_dir

    return state_dir()


def _sources_path(base: Optional[Path] = None) -> Path:
    return _pool_dir(base) / SOURCES_FILE


def _readings_path(base: Optional[Path] = None) -> Path:
    return _pool_dir(base) / READINGS_FILE


def _lock_path(base: Optional[Path] = None) -> Path:
    return _pool_dir(base) / LOCK_FILE


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(raw)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except Exception:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def _read_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return default
    return data if type(data) is type(default) else default


def _house_is_dark() -> bool:
    """Fail-closed DARK check: an unreadable meter counts as DARK."""
    try:
        from xlii.power import house_is_dark

        return bool(house_is_dark())
    except Exception:  # noqa: BLE001 — fail closed on unreadable meter
        return True


def _clean_text(raw: Any, cap: int) -> str:
    from xlii.text_hygiene import strip_text

    s = str(raw or "")
    cleaned, _ = strip_text(s)
    cleaned = "".join(" " if ord(ch) < 32 or ord(ch) == 127 else ch for ch in cleaned)
    return " ".join(cleaned.split())[:cap]


def _finite_float(raw: Any) -> Optional[float]:
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        val = float(raw)
    except (ValueError, TypeError):
        return None
    return val if math.isfinite(val) else None


# --------------------------------------------------------------------------- #
#  Card discovery & owner-controlled registration
# --------------------------------------------------------------------------- #

def discover_pool_source_cards() -> dict[str, Any]:
    """Return ``{plugin_id: PoolSourceSpec}`` for installed and stock cards declaring ``pool_source``."""
    from xlii.plugin import list_plugins, list_stock_plugins

    ids = {p.id for p in list_plugins()}
    ids.update(pid for pid, _ in list_stock_plugins())
    out: dict[str, Any] = {}
    for pid in sorted(ids):
        try:
            _raw_md, m = _read_card_fresh(pid)
        except Exception:  # noqa: BLE001 — skip unreadable card
            continue
        if m is not None and getattr(m, "pool_source", None) is not None:
            out[pid] = m.pool_source
    return out


def read_registered_sources(*, base: Optional[Path] = None) -> dict[str, dict[str, Any]]:
    """Return ``{plugin_id: {enabled: True, added_at: ts, ...}}`` for owner-enabled pool sources."""
    raw = _read_json(_sources_path(base), {})
    out: dict[str, dict[str, Any]] = {}
    for k, v in raw.items():
        pid = str(k or "").strip()
        if pid and isinstance(v, dict) and v.get("enabled", True) is True:
            out[pid] = dict(v)
    return out


def _read_card_fresh(plugin_id: str) -> tuple[str, Any]:
    """Read current card markdown and parsed manifest for *plugin_id*.

    For stock cards, re-reads the bundled ``.md`` resource directly instead of
    serving ``plugin._STOCK_TEXT`` so a long-running daemon and a new CLI
    process see the same stock card after an in-place xlii update (speak-easy #53).
    """
    from xlii.plugin import Plugin, is_reserved_id, stock_markdown
    from xlii.plugin_manifest import parse_manifest

    if is_reserved_id(plugin_id):
        return "", None
    stock = stock_markdown(plugin_id, fresh=True)
    if stock is not None:
        return stock, parse_manifest(stock)
    p = Plugin(id=plugin_id)
    if not p.path.exists():
        return "", None
    raw_md = p.read_raw()
    return raw_md, parse_manifest(raw_md)


def pool_source_digest(manifest: Any) -> str:
    """Canonical SHA-256 digest pinning what the owner enrolled on *manifest*.

    Covers the card's ``style`` and ``transport``, the ``pool_source`` block,
    and the referenced action's full execution definition (URL, method,
    headers, params, transforms, renderer, store map, declared ``keys``,
    compose/argv, and an instrument's send/save/detach) so any edit to what is
    fetched or how vault params are sent trips the pin (speak-easy #53).
    Returns ``""`` when the manifest lacks a valid ``pool_source`` or action.
    """
    spec = getattr(manifest, "pool_source", None) if manifest is not None else None
    if spec is None:
        return ""
    action = manifest.get_action(spec.action) if hasattr(manifest, "get_action") else None
    if action is None:
        return ""

    params_payload: dict[str, Any] = {}
    for pname, pspec in sorted((getattr(action, "params", None) or {}).items()):
        params_payload[str(pname)] = {
            "required": bool(getattr(pspec, "required", False)),
            "default": getattr(pspec, "default", None),
            "const": getattr(pspec, "const", None),
            "enum": list(getattr(pspec, "enum", ()) or ()),
            "secret": bool(getattr(pspec, "secret", False)),
            "store": getattr(pspec, "store", None),
            "visible": bool(getattr(pspec, "visible", False)),
        }

    payload = {
        "style": str(getattr(manifest, "style", "") or ""),
        "transport": getattr(manifest, "transport", None),
        "pool_source": {
            "action": str(spec.action),
            "kind": str(spec.kind),
            "category": str(spec.category),
            "cadence_s": int(spec.cadence_s),
            "ttl_s": int(spec.ttl_s),
            "params_from_vault": dict(sorted((spec.params_from_vault or {}).items())),
            "static_params": dict(sorted((spec.static_params or {}).items())),
            "place_vault_key": str(spec.place_vault_key or ""),
        },
        "action": {
            "id": str(getattr(action, "id", "") or ""),
            "method": str(getattr(action, "method", "") or ""),
            "url": str(getattr(action, "url", "") or ""),
            "command": str(getattr(action, "command", "") or ""),
            "argv": list(getattr(action, "argv", ()) or ()),
            "headers": dict(sorted((getattr(action, "headers", None) or {}).items())),
            "body_format": str(getattr(action, "body_format", "") or ""),
            "compose": getattr(action, "compose", None) or {},
            "input_builder": str(getattr(action, "input_builder", "") or ""),
            "output": str(getattr(action, "output", "") or ""),
            "output_renderer": str(getattr(action, "output_renderer", "") or ""),
            "output_renderer_args": getattr(action, "output_renderer_args", None) or {},
            "output_transforms": list(getattr(action, "output_transforms", ()) or ()),
            "store_plugin": str(getattr(action, "store_plugin", "") or ""),
            "store_map": dict(sorted((getattr(action, "store_map", None) or {}).items())),
            "keys": list(getattr(action, "keys", ()) or ()),
            "stdin": str(getattr(action, "stdin", "") or ""),
            # an instrument action's own run: what it sends down the transport,
            # what it writes, and whether it opens a program
            "send": getattr(action, "send", None),
            "save": getattr(action, "save", None) or {},
            "detach": bool(getattr(action, "detach", False)),
            "timeout": float(getattr(action, "timeout", 0.0) or 0.0),
            "params": params_payload,
        },
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                     default=_digest_value).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _digest_value(value: Any) -> Any:
    """A card value JSON has no form for: YAML reads an unquoted date or time in a
    renderer's args or a transform as a date object, and ``!!set`` as a set. Kept
    as text (a set sorted), so the pin is the same in every process and an edit to
    the value still moves it; a raise here stopped every source's pass."""
    if isinstance(value, (set, frozenset)):
        return sorted(str(v) for v in value)
    return str(value)


def _is_pin_error(err: Any) -> bool:
    s = str(err or "")
    return s.startswith(PIN_CHANGED_PREFIX) or s.startswith(PIN_MISSING_PREFIX)


def _pin_mismatch_reason(plugin_id: str, entry: dict[str, Any], manifest: Any) -> str:
    """Return a non-empty reason if *manifest* does not match the owner's pin."""
    pinned = str(entry.get("source_sha256") or "").strip().lower()
    if not pinned:
        return f"{PIN_MISSING_PREFIX} — run /plugin pool on {plugin_id} to enroll"
    current = pool_source_digest(manifest)
    if not current or not hmac.compare_digest(pinned, current):
        cur_bit = current[:12] if current else "unreadable"
        return (
            f"{PIN_CHANGED_PREFIX} ({cur_bit} != pinned {pinned[:12]}) "
            f"— run /plugin pool on {plugin_id} to re-approve"
        )
    return ""


def register_pool_source(plugin_id: str, *, base: Optional[Path] = None) -> dict[str, Any]:
    """Enable a declaring plugin card as a daemon pool source (owner act only)
    and pin the digest of its ``pool_source`` + target action definition."""
    from xlii.plugin import Plugin

    pid = str(plugin_id or "").strip()
    if not pid:
        raise ValueError("plugin id is required")
    raw_md, m = _read_card_fresh(pid)
    if not raw_md and not Plugin(id=pid).path.exists():
        raise ValueError(f"plugin {pid!r} is not installed (run xlii plugin --install-stock)")
    spec = getattr(m, "pool_source", None) if m is not None else None
    if spec is None:
        raise ValueError(f"plugin {pid!r} does not declare a pool_source in its manifest")
    if m.get_action(spec.action) is None:
        raise ValueError(f"plugin {pid!r} pool_source action {spec.action!r} not found")
    digest = pool_source_digest(m)
    if not digest:
        raise ValueError(f"plugin {pid!r} pool_source could not be pinned")

    reg = read_registered_sources(base=base)
    entry = reg.get(pid) or {"enabled": True, "added_at": time.time()}
    entry["enabled"] = True
    entry["kind"] = spec.kind
    entry["category"] = spec.category
    entry["action"] = spec.action
    entry["cadence_s"] = spec.cadence_s
    entry["source_sha256"] = digest
    reg[pid] = entry
    _atomic_write_json(_sources_path(base), reg)

    # Clear any prior pin-mismatch pause so re-enrolling resumes fetching immediately
    readings = _read_readings_doc(base=base)
    row = readings.get("sources", {}).get(pid)
    if isinstance(row, dict) and _is_pin_error(row.get("error")):
        row["error"] = ""
        row.pop("tried_at", None)
        _atomic_write_json(_readings_path(base), readings)
    return entry


def unregister_pool_source(plugin_id: str, *, base: Optional[Path] = None) -> bool:
    """Disable a registered daemon pool source and clear its cached reading."""
    pid = str(plugin_id or "").strip()
    reg = read_registered_sources(base=base)
    removed = reg.pop(pid, None) is not None
    if removed:
        _atomic_write_json(_sources_path(base), reg)
    readings = _read_readings_doc(base=base)
    if pid in readings.get("sources", {}):
        readings["sources"].pop(pid, None)
        _atomic_write_json(_readings_path(base), readings)
    return removed


def _read_readings_doc(*, base: Optional[Path] = None) -> dict[str, Any]:
    doc = _read_json(_readings_path(base), {"sources": {}})
    sources = doc.get("sources")
    if not isinstance(sources, dict):
        return {"sources": {}}
    return {"sources": dict(sources)}


# --------------------------------------------------------------------------- #
#  Vault resolution & weather/generic normalization
# --------------------------------------------------------------------------- #

def _read_vault_values(plugin_id: str, keys: list[str]) -> dict[str, str]:
    """Read requested keys from the card's own vault namespace without creating a vault."""
    if not keys:
        return {}
    try:
        from xlii.vault import Vault

        vault = Vault.unlock(create_if_missing=False)
        ns = vault.get(plugin_id)
    except Exception:  # noqa: BLE001 — missing/locked vault yields empty
        return {}
    if not isinstance(ns, dict):
        return {}
    out: dict[str, str] = {}
    for k in keys:
        val = ns.get(k)
        if val is not None and str(val).strip():
            out[k] = str(val).strip()
    return out


def _coarse_place(plugin_id: str, spec: Any) -> str:
    """Coarse town label from vault (never coordinates, never street addresses)."""
    place_key = str(getattr(spec, "place_vault_key", "") or "").strip()
    if not place_key:
        return ""
    keys = [place_key]
    if plugin_id == "open-meteo":
        keys.append("OPEN_METEO_COUNTRY")
    vals = _read_vault_values(plugin_id, keys)
    town = _clean_text(vals.get(place_key, ""), 48)
    if not town:
        return ""
    country = _clean_text(vals.get("OPEN_METEO_COUNTRY", ""), 30) if plugin_id == "open-meteo" else ""
    label = f"{town}, {country}" if (country and country.casefold() != town.casefold()) else town
    return label[:PLACE_MAX_CHARS]


_COMPASS_8 = ("N", "NE", "E", "SE", "S", "SW", "W", "NW")
FORECAST_HOURS_MAX = 12
FORECAST_DAYS_MAX = 5


def _compass_dir(deg: Optional[float]) -> str:
    """Convert wind direction in degrees [0, 360) to an 8-point compass word."""
    if deg is None:
        return ""
    idx = int(((deg % 360.0) + 22.5) // 45.0) % 8
    return _COMPASS_8[idx]


def _wmo_sky(code_raw: Any) -> str:
    if code_raw is None or isinstance(code_raw, bool):
        return ""
    try:
        code_int = int(code_raw)
    except (ValueError, TypeError):
        return ""
    return _WMO_SKY.get(code_int, "")


def _pct(raw: Any) -> Optional[int]:
    val = _finite_float(raw)
    if val is None:
        return None
    return max(0, min(100, int(round(val))))


def _c_to_f(raw: Any) -> Optional[int]:
    val = _finite_float(raw)
    if val is None:
        return None
    return int(round(val * 9.0 / 5.0 + 32.0))


def _format_local_clock(iso: Any, *, include_minutes: bool) -> str:
    """Format an Open-Meteo local ISO timestamp (``YYYY-MM-DDTHH:MM``) as
    ``7:21 AM`` (when *include_minutes*) or ``11 PM`` (hourly label)."""
    s = str(iso or "").strip()
    if "T" not in s:
        return ""
    time_part = s.split("T", 1)[1]
    bits = time_part.split(":")
    if len(bits) < 2:
        return ""
    try:
        hour = int(bits[0])
        minute = int(bits[1][:2])
    except ValueError:
        return ""
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return ""
    ampm = "AM" if hour < 12 else "PM"
    h12 = hour % 12 or 12
    return f"{h12}:{minute:02d} {ampm}" if include_minutes else f"{h12} {ampm}"


def _format_weekday(iso_date: Any) -> str:
    """Format ``YYYY-MM-DD`` as a short weekday name (``Sun``, ``Mon``, …)."""
    import datetime as _dt

    s = str(iso_date or "").strip()[:10]
    if not s:
        return ""
    try:
        return _dt.date.fromisoformat(s).strftime("%a")
    except ValueError:
        return _clean_text(s, 12)


def _list_at(seq: Any, idx: int) -> Any:
    return seq[idx] if isinstance(seq, list) and 0 <= idx < len(seq) else None


def _normalize_weather_body(body: str, *, place: str) -> tuple[Optional[dict[str, Any]], str]:
    """Parse Open-Meteo JSON into Fahrenheit + mph reading (now, today, hours, days).
    Never stores lat/lon."""
    try:
        parsed = json.loads(body)
    except (ValueError, TypeError):
        return None, "invalid weather JSON"
    if not isinstance(parsed, dict):
        return None, "unexpected weather payload"
    cw = parsed.get("current_weather")
    cur = parsed.get("current") if isinstance(parsed.get("current"), dict) else {}
    if not isinstance(cw, dict) and not cur:
        return None, "missing current_weather in response"
    cw = cw if isinstance(cw, dict) else {}

    temp_c = _finite_float(cur.get("temperature_2m"))
    if temp_c is None:
        temp_c = _finite_float(cw.get("temperature"))
    if temp_c is None:
        return None, "missing temperature in response"

    wind_kmh = _finite_float(cur.get("wind_speed_10m"))
    if wind_kmh is None:
        wind_kmh = _finite_float(cw.get("windspeed"))

    wind_deg = _finite_float(cur.get("wind_direction_10m"))
    if wind_deg is None:
        wind_deg = _finite_float(cw.get("winddirection"))

    temp_f = int(round(temp_c * 9.0 / 5.0 + 32.0))
    feels_f = _c_to_f(cur.get("apparent_temperature"))
    humidity = _pct(cur.get("relative_humidity_2m"))
    wind_mph = int(round(wind_kmh * 0.621371)) if wind_kmh is not None else None
    wind_dir = _compass_dir(wind_deg)
    sky = _wmo_sky(cur.get("weather_code")) or _wmo_sky(cw.get("weathercode"))
    observed_at = _clean_text(cur.get("time") or cw.get("time") or "", 40)

    now_block: dict[str, Any] = {"temp": temp_f}
    if feels_f is not None:
        now_block["feels"] = feels_f
    if sky:
        now_block["sky"] = sky
    if wind_mph is not None:
        now_block["wind"] = wind_mph
    if humidity is not None:
        now_block["humidity"] = humidity
    if wind_dir:
        now_block["wind_dir"] = wind_dir

    # Daily forecast: daily[0] -> today, daily[1:6] -> next 5 days
    today_block: Optional[dict[str, Any]] = None
    days_list: list[dict[str, Any]] = []
    daily = parsed.get("daily")
    if isinstance(daily, dict) and isinstance(daily.get("time"), list) and daily["time"]:
        d_times = daily["time"]
        d_max = daily.get("temperature_2m_max")
        d_min = daily.get("temperature_2m_min")
        d_rain = daily.get("precipitation_probability_max")
        d_code = daily.get("weather_code") or daily.get("weathercode")
        d_sunrise = daily.get("sunrise")
        d_sunset = daily.get("sunset")

        t_hi = _c_to_f(_list_at(d_max, 0))
        t_lo = _c_to_f(_list_at(d_min, 0))
        t_rain = _pct(_list_at(d_rain, 0))
        t_sky = _wmo_sky(_list_at(d_code, 0))
        t_rise = _format_local_clock(_list_at(d_sunrise, 0), include_minutes=True)
        t_set = _format_local_clock(_list_at(d_sunset, 0), include_minutes=True)
        tb: dict[str, Any] = {}
        if t_hi is not None:
            tb["high"] = t_hi
        if t_lo is not None:
            tb["low"] = t_lo
        if t_rain is not None:
            tb["rain"] = t_rain
        if t_sky:
            tb["sky"] = t_sky
        if t_rise:
            tb["sunrise"] = t_rise
        if t_set:
            tb["sunset"] = t_set
        if tb:
            today_block = tb

        for idx in range(1, min(len(d_times), 1 + FORECAST_DAYS_MAX)):
            day_label = _format_weekday(d_times[idx])
            hi = _c_to_f(_list_at(d_max, idx))
            lo = _c_to_f(_list_at(d_min, idx))
            if not day_label or hi is None or lo is None:
                continue
            row: dict[str, Any] = {"day": day_label, "high": hi, "low": lo}
            rain_v = _pct(_list_at(d_rain, idx))
            if rain_v is not None:
                row["rain"] = rain_v
            sky_v = _wmo_sky(_list_at(d_code, idx))
            if sky_v:
                row["sky"] = sky_v
            days_list.append(row)

    # Hourly forecast: next 12 hours starting at or after observed_at
    hours_list: list[dict[str, Any]] = []
    hourly = parsed.get("hourly")
    if isinstance(hourly, dict) and isinstance(hourly.get("time"), list) and hourly["time"]:
        h_times = hourly["time"]
        h_temp = hourly.get("temperature_2m")
        h_rain = hourly.get("precipitation_probability")
        h_code = hourly.get("weather_code") or hourly.get("weathercode")
        cutoff = observed_at[:13] if len(observed_at) >= 13 and "T" in observed_at else ""
        start = 0
        if cutoff:
            for i, ts in enumerate(h_times):
                if isinstance(ts, str) and ts[:13] >= cutoff:
                    start = i
                    break
            else:
                start = len(h_times)
        for idx in range(start, len(h_times)):
            if len(hours_list) >= FORECAST_HOURS_MAX:
                break
            h_label = _format_local_clock(h_times[idx], include_minutes=False)
            t_val = _c_to_f(_list_at(h_temp, idx))
            if not h_label or t_val is None:
                continue
            hrow: dict[str, Any] = {"h": h_label, "temp": t_val}
            r_val = _pct(_list_at(h_rain, idx))
            if r_val is not None:
                hrow["rain"] = r_val
            s_val = _wmo_sky(_list_at(h_code, idx))
            if s_val:
                hrow["sky"] = s_val
            hours_list.append(hrow)

    parts = [f"{temp_f}°F"]
    if sky:
        parts.append(sky)
    if wind_mph is not None:
        parts.append(f"wind {wind_mph} mph")
    prefix = f"{place}: " if place else ""
    summary = _clean_text(prefix + ", ".join(parts), 200)

    out: dict[str, Any] = {
        "place": place,
        "units": "F",
        "now": now_block,
        "observed_at": observed_at,
        "summary": summary,
    }
    if today_block:
        out["today"] = today_block
    if hours_list:
        out["hours"] = hours_list
    if days_list:
        out["days"] = days_list
    return out, ""


# --------------------------------------------------------------------------- #
#  Daemon refresh loop
# --------------------------------------------------------------------------- #

def refresh_registered_sources(
    cfg: Any = None,
    *,
    stop: Any = None,
    now: Optional[float] = None,
    force: bool = False,
    base: Optional[Path] = None,
) -> dict[str, Any]:
    """Fetch every due registered pool source through the card door.

    Returns ``{fetched, skipped, errors, dark}``. Never fetches while DARK;
    never fetches an unregistered card; never leaks vault coordinates.
    """
    del cfg  # reserved for future per-source overrides
    t = time.time() if now is None else float(now)
    stats: dict[str, Any] = {"fetched": 0, "skipped": 0, "errors": 0, "dark": False}

    if _house_is_dark():
        stats["dark"] = True
        return stats

    reg = read_registered_sources(base=base)
    if not reg:
        return stats

    lock_file = _lock_path(base)
    lock_file.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_file), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return stats

        from xlii.instrument_run import NO_SEAT
        from xlii.plugin import Plugin
        from xlii.plugin_call import invoke_action

        doc = _read_readings_doc(base=base)
        sources_map: dict[str, Any] = doc["sources"]
        dirty = False

        for pid in sorted(reg):
            if stop is not None and getattr(stop, "is_set", None) and stop.is_set():
                break
            if _house_is_dark():
                stats["dark"] = True
                break

            raw_md, m = _read_card_fresh(pid)
            if not raw_md and not Plugin(id=pid).path.exists():
                sources_map[pid] = {
                    **(sources_map.get(pid) or {}),
                    "plugin_id": pid,
                    "error": "plugin not installed",
                    "checked_at": t,
                }
                stats["errors"] += 1
                dirty = True
                continue
            spec = getattr(m, "pool_source", None) if m is not None else None
            if spec is None or m.get_action(spec.action) is None:
                sources_map[pid] = {
                    **(sources_map.get(pid) or {}),
                    "plugin_id": pid,
                    "error": "manifest missing pool_source or action",
                    "checked_at": t,
                }
                stats["errors"] += 1
                dirty = True
                continue

            # Fail-closed pin check: never read the vault or fetch if the card's
            # enrolled source block or target action changed since `pool on`.
            pin_err = _pin_mismatch_reason(pid, reg[pid], m)
            if pin_err:
                sources_map[pid] = {
                    **(sources_map.get(pid) or {}),
                    "plugin_id": pid,
                    "action": spec.action,
                    "kind": spec.kind,
                    "category": spec.category,
                    "error": pin_err,
                    "checked_at": t,
                }
                stats["errors"] += 1
                dirty = True
                continue

            prev = sources_map.get(pid) if isinstance(sources_map.get(pid), dict) else {}
            if _is_pin_error(prev.get("error")):
                # The card matches its pin again (an edit undone, or this daemon
                # restarted on the code that pinned it): the pause is over. Kept,
                # the row read as an older daemon's pause ("restart the daemon")
                # and hid the reading until the next due fetch.
                prev = {**prev, "error": ""}
                sources_map[pid] = prev
                dirty = True
            # A failed ask waits out the cadence too (``tried_at``), as a failed feed
            # does in refresh_pool; one never sent (no town yet) does not count.
            last_ask = max(_finite_float(prev.get("fetched_at")) or 0.0, _finite_float(prev.get("tried_at")) or 0.0)
            if not force and last_ask > 0 and (t - last_ask) < float(spec.cadence_s):
                stats["skipped"] += 1
                continue

            # Resolve vault-backed params (e.g. OPEN_METEO_LAT/LON) — never logged
            params: dict[str, Any] = dict(spec.static_params or {})
            vault_keys = list((spec.params_from_vault or {}).values())
            vault_vals = _read_vault_values(pid, vault_keys)
            missing = [k for k in vault_keys if k not in vault_vals]
            if missing:
                sources_map[pid] = {
                    "plugin_id": pid,
                    "action": spec.action,
                    "kind": spec.kind,
                    "category": spec.category,
                    "error": f"{NOT_CONFIGURED} (run /plugin call {pid}.set)",
                    "checked_at": t,
                }
                stats["skipped"] += 1
                dirty = True
                continue
            for param_name, vkey in (spec.params_from_vault or {}).items():
                params[param_name] = vault_vals[vkey]

            place = _coarse_place(pid, spec)

            try:
                res = invoke_action(pid, raw_md, spec.action, params, timeout=15, seat=NO_SEAT)
            except Exception as e:  # noqa: BLE001
                err_note = f"{type(e).__name__}"
                sources_map[pid] = {
                    **prev,
                    "plugin_id": pid,
                    "action": spec.action,
                    "kind": spec.kind,
                    "category": spec.category,
                    "error": f"fetch failed ({err_note})",
                    "checked_at": t,
                    "tried_at": t,
                }
                stats["errors"] += 1
                dirty = True
                continue

            if not res.ok:
                # Scrub any vault value out of error text just in case
                err_msg = _clean_text(res.error or f"HTTP {res.code}", 160)
                for v in vault_vals.values():
                    if v and len(v) >= 3:
                        err_msg = err_msg.replace(v, "[redacted]")
                sources_map[pid] = {
                    **prev,
                    "plugin_id": pid,
                    "action": spec.action,
                    "kind": spec.kind,
                    "category": spec.category,
                    "error": err_msg,
                    "checked_at": t,
                    "tried_at": t,
                }
                stats["errors"] += 1
                dirty = True
                continue

            if spec.kind == "weather":
                norm, norm_err = _normalize_weather_body(str(res.body or ""), place=place)
                if norm is None:
                    sources_map[pid] = {
                        **prev,
                        "plugin_id": pid,
                        "action": spec.action,
                        "kind": spec.kind,
                        "category": spec.category,
                        "error": norm_err,
                        "checked_at": t,
                        "tried_at": t,
                    }
                    stats["errors"] += 1
                    dirty = True
                    continue
                row_doc: dict[str, Any] = {
                    "plugin_id": pid,
                    "action": spec.action,
                    "kind": spec.kind,
                    "category": spec.category,
                    "place": norm["place"],
                    "units": norm["units"],
                    "now": norm["now"],
                    "observed_at": norm["observed_at"],
                    "summary": norm["summary"],
                    "fetched_at": t,
                    "ttl_s": int(spec.ttl_s),
                    "error": "",
                }
                for forecast_key in ("today", "hours", "days"):
                    if forecast_key in norm:
                        row_doc[forecast_key] = norm[forecast_key]
                sources_map[pid] = row_doc
            else:
                text = _clean_text(res.user_text or res.body or "", SUMMARY_MAX_CHARS)
                sources_map[pid] = {
                    "plugin_id": pid,
                    "action": spec.action,
                    "kind": spec.kind,
                    "category": spec.category,
                    "place": place,
                    "summary": text,
                    "fetched_at": t,
                    "ttl_s": int(spec.ttl_s),
                    "error": "",
                }
            stats["fetched"] += 1
            dirty = True

        # Drop any reading for unregistered plugins so stale rows don't linger
        for stale_pid in list(sources_map):
            if stale_pid not in reg:
                sources_map.pop(stale_pid, None)
                dirty = True

        if dirty:
            encoded = json.dumps(doc, ensure_ascii=False).encode("utf-8")
            if len(encoded) > READINGS_MAX_BYTES:
                # Trim oldest non-weather summaries if ever over ceiling
                for k, v in list(sources_map.items()):
                    if isinstance(v, dict) and v.get("kind") != "weather":
                        v["summary"] = str(v.get("summary") or "")[:300]
            _atomic_write_json(_readings_path(base), doc)
        return stats
    finally:
        with contextlib.suppress(OSError):
            fcntl.flock(fd, fcntl.LOCK_UN)
        with contextlib.suppress(OSError):
            os.close(fd)


# --------------------------------------------------------------------------- #
#  Readers — DJ, station wire, paperbot wire, owner status
# --------------------------------------------------------------------------- #

def fresh_readings(
    *,
    kind: str = "",
    category: str = "",
    now: Optional[float] = None,
    base: Optional[Path] = None,
) -> list[dict[str, Any]]:
    """Return fresh, registered pool-source readings filtered by optional *kind* and *category*."""
    t = time.time() if now is None else float(now)
    reg = read_registered_sources(base=base)
    if not reg:
        return []
    sources_map = _read_readings_doc(base=base).get("sources") or {}
    want_kind = str(kind or "").strip().lower()
    want_cat = str(category or "").strip().lower()
    out: list[dict[str, Any]] = []
    for pid in reg:
        row = sources_map.get(pid)
        if not isinstance(row, dict):
            continue
        if _is_pin_error(row.get("error")):
            continue
        fetched_at = _finite_float(row.get("fetched_at")) or 0.0
        ttl_s = _finite_float(row.get("ttl_s")) or 7200.0
        if fetched_at <= 0 or (t - fetched_at) > ttl_s:
            continue
        if want_kind and str(row.get("kind") or "").lower() != want_kind:
            continue
        if want_cat and str(row.get("category") or "").lower() != want_cat:
            continue
        out.append(dict(row))
    out.sort(key=lambda r: float(r.get("fetched_at") or 0.0), reverse=True)
    return out


def fresh_weather(*, now: Optional[float] = None, base: Optional[Path] = None) -> Optional[dict[str, Any]]:
    """Return the newest fresh weather reading from a registered weather source, or None."""
    rows = fresh_readings(kind="weather", now=now, base=base)
    return rows[0] if rows else None


def format_dj_weather_line(reading: Optional[dict[str, Any]]) -> str:
    """Format a fresh weather reading in Fahrenheit + mph for Live DJ's prompt."""
    if not isinstance(reading, dict):
        return ""
    summary = _clean_text(reading.get("summary", ""), 200)
    if summary:
        return summary
    now_block = reading.get("now") if isinstance(reading.get("now"), dict) else {}
    temp = _finite_float(now_block.get("temp"))
    if temp is None:
        return ""
    place = _clean_text(reading.get("place", ""), PLACE_MAX_CHARS)
    sky = _clean_text(now_block.get("sky", ""), 60)
    wind = _finite_float(now_block.get("wind"))
    bits = [f"{int(round(temp))}°F"]
    if sky:
        bits.append(sky)
    if wind is not None:
        bits.append(f"wind {int(round(wind))} mph")
    prefix = f"{place}: " if place else ""
    return _clean_text(prefix + ", ".join(bits), 200)


def weather_not_yet_reason(*, now: Optional[float] = None, base: Optional[Path] = None) -> str:
    """Empty string once a fresh weather reading is in the pool; honest reason otherwise."""
    from xlii.radio import STATION_NOT_YET_WEATHER

    if fresh_weather(now=now, base=base) is not None:
        return ""
    reg = read_registered_sources(base=base)
    weather_pids = [pid for pid, entry in reg.items() if str(entry.get("kind") or "").lower() == "weather"]
    if not weather_pids:
        return STATION_NOT_YET_WEATHER
    # Whether a town is set is read from the row the daemon last wrote, never
    # from the vault: this runs in the station's status, the dj remote and a
    # seat's radio.status, and a locked keyring answers a vault read with an
    # unlock dialog on the owner's desktop (opening_shop._key_state, 2026-09-27).
    rows = _read_readings_doc(base=base).get("sources") or {}
    for pid in weather_pids:
        _raw_md, m = _read_card_fresh(pid)
        spec = getattr(m, "pool_source", None) if m is not None else None
        if spec is None:
            continue
        pin_err = _pin_mismatch_reason(pid, reg[pid], m)
        row = rows.get(pid) if isinstance(rows.get(pid), dict) else {}
        if pin_err:
            return f"Weather card changed since enrollment; re-approve with /plugin pool on {pid}."
        if _is_pin_error(row.get("error")):
            return "Weather source paused by running daemon; restart the daemon to apply the update."
        if not str(row.get("error") or "").startswith(NOT_CONFIGURED):
            return WAITING_ON_WEATHER_REASON
    return STATION_NOT_YET_WEATHER


def pool_sources_summary(*, now: Optional[float] = None, base: Optional[Path] = None) -> str:
    """Human-readable summary of declaring cards and registered daemon pool sources."""
    t = time.time() if now is None else float(now)
    avail = discover_pool_source_cards()
    reg = read_registered_sources(base=base)
    readings = _read_readings_doc(base=base).get("sources") or {}

    all_ids = sorted(set(avail) | set(reg))
    if not all_ids:
        return "No installed plugins declare a pool_source."
    lines = ["Daemon pool plugin sources (off until registered):"]
    for pid in all_ids:
        spec = avail.get(pid)
        on = pid in reg
        kind = spec.kind if spec else str(reg.get(pid, {}).get("kind") or "?")
        cat = spec.category if spec else str(reg.get(pid, {}).get("category") or "?")
        cad = f"{spec.cadence_s // 60}m" if spec else "?"
        state = "ON" if on else "off"
        detail = ""
        row = readings.get(pid) if isinstance(readings.get(pid), dict) else {}
        if on:
            _raw_md, m = _read_card_fresh(pid)
            pin_err = _pin_mismatch_reason(pid, reg[pid], m) if (m is not None and getattr(m, "pool_source", None) is not None) else ""
            if pin_err:
                state = "PAUSED"
                detail = f" · {pin_err}"
            elif _is_pin_error(row.get("error")):
                # Current process matches the enrolled pin, but the running
                # daemon wrote a pin mismatch (e.g. digest code updated before
                # daemon restart): surface the pause honestly instead of fresh.
                state = "PAUSED"
                detail = " · daemon pin mismatch (restart the daemon so it loads the updated code)"
            else:
                fetched_at = _finite_float(row.get("fetched_at")) or 0.0
                ttl_s = _finite_float(row.get("ttl_s")) or 7200.0
                if fetched_at > 0 and (t - fetched_at) <= ttl_s:
                    age_m = max(0, int((t - fetched_at) // 60))
                    summary = _clean_text(row.get("summary", ""), 90)
                    detail = f" · fresh ({age_m}m ago): {summary}" if summary else f" · fresh ({age_m}m ago)"
                elif row.get("error"):
                    detail = f" · {row['error']}"
                else:
                    detail = " · waiting on first fetch"
        lines.append(f"  - {pid} [{state}] ({kind}/{cat}, every {cad}){detail}")
    return "\n".join(lines)
