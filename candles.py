"""Fetch and cache NIFTY 50 intraday/historical OHLC candles (1m, 5m, 15m) from Upstox API v3."""

from __future__ import annotations

import logging
import math
import random
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from typing import Optional

import requests

from instruments import NIFTY_SPOT_KEY

logger = logging.getLogger(__name__)

IST_OFFSET_SECONDS = 5 * 3600 + 30 * 60  # +05:30 so Lightweight Charts X-axis reads IST clock time
INTERVAL_MAP = {
    "1m": (1, 2),   # (minutes, lookback_days)
    "5m": (5, 4),
    "15m": (15, 7),
}
CACHE_TTL_SECONDS = 15.0

_cache_lock = threading.Lock()
_cache: dict[tuple[str, str], tuple[float, list[dict]]] = {}


def clear_candle_cache() -> None:
    """Clear cached candles (e.g. when broker API token changes)."""
    with _cache_lock:
        _cache.clear()


def _iso_to_ist_chart_time(iso_str: str) -> int:
    """Convert ISO-8601 timestamp to Unix seconds shifted by +05:30 for IST axis display."""
    dt = datetime.fromisoformat(iso_str)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone(timedelta(hours=5, minutes=30)))
    return int(dt.timestamp()) + IST_OFFSET_SECONDS


def _parse_upstox_candles(raw_candles: list) -> list[dict]:
    parsed: dict[int, dict] = {}
    for row in raw_candles:
        if not isinstance(row, (list, tuple)) or len(row) < 5:
            continue
        try:
            t = _iso_to_ist_chart_time(str(row[0]))
            parsed[t] = {
                "time": t,
                "open": round(float(row[1]), 2),
                "high": round(float(row[2]), 2),
                "low": round(float(row[3]), 2),
                "close": round(float(row[4]), 2),
            }
        except (TypeError, ValueError):
            continue
    return [parsed[k] for k in sorted(parsed.keys())]


def fetch_upstox_nifty_candles(
    access_token: str,
    interval: str = "5m",
) -> Optional[list[dict]]:
    """Fetch combined historical + intraday NIFTY 50 candles from Upstox V3."""
    tok = (access_token or "").strip()
    if not tok:
        return None
    if interval not in INTERVAL_MAP:
        interval = "5m"

    cache_key = ("upstox", interval)
    now = time.time()
    with _cache_lock:
        entry = _cache.get(cache_key)
        if entry and (now - entry[0]) < CACHE_TTL_SECONDS:
            return entry[1]

    minutes, lookback_days = INTERVAL_MAP[interval]
    encoded_key = urllib.parse.quote(NIFTY_SPOT_KEY, safe="")
    headers = {
        "Accept": "application/json",
        "Authorization": f"Bearer {tok}",
    }

    today_ist = datetime.now(timezone(timedelta(hours=5, minutes=30))).date()
    from_date = (today_ist - timedelta(days=lookback_days)).isoformat()
    to_date = today_ist.isoformat()

    merged: dict[int, dict] = {}
    hist_url = (
        f"https://api.upstox.com/v3/historical-candle/"
        f"{encoded_key}/minutes/{minutes}/{to_date}/{from_date}"
    )
    intraday_url = (
        f"https://api.upstox.com/v3/historical-candle/intraday/"
        f"{encoded_key}/minutes/{minutes}"
    )

    for url in (hist_url, intraday_url):
        try:
            resp = requests.get(url, headers=headers, timeout=10)
            if resp.ok:
                raw = resp.json().get("data", {}).get("candles", [])
                for c in _parse_upstox_candles(raw):
                    merged[c["time"]] = c
            else:
                logger.warning("Upstox candle API %s returned %d: %s", url, resp.status_code, resp.text[:140])
        except Exception as exc:
            logger.warning("Upstox candle API error (%s): %s", url, exc)

    if not merged:
        return None

    candles = [merged[k] for k in sorted(merged.keys())]
    # Keep chart snappy with last ~260 candles
    if len(candles) > 260:
        candles = candles[-260:]

    with _cache_lock:
        _cache[cache_key] = (now, candles)
    return candles


def generate_demo_candles(
    spot_price: float,
    interval: str = "5m",
    count: int = 120,
) -> list[dict]:
    """Generate realistic OHLC candlesticks ending cleanly at `spot_price` for demo mode."""
    if interval not in INTERVAL_MAP:
        interval = "5m"
    minutes, _ = INTERVAL_MAP[interval]
    step_sec = minutes * 60

    now_ist_epoch = int(time.time()) + IST_OFFSET_SECONDS
    latest_bar_time = (now_ist_epoch // step_sec) * step_sec

    rng = random.Random(42 + minutes)
    anchor = float(spot_price) if spot_price > 0 else 24520.0
    vol = 6.5 * math.sqrt(minutes)

    # Walk backwards from anchor so final close equals current simulated spot
    closes = [anchor]
    for _ in range(count - 1):
        prev = closes[-1] - rng.gauss(0.0, vol)
        closes.append(round(prev, 2))
    closes.reverse()

    candles: list[dict] = []
    start_time = latest_bar_time - (count - 1) * step_sec
    for i in range(count):
        c = closes[i]
        o = closes[i - 1] if i > 0 else round(c + rng.uniform(-vol * 0.5, vol * 0.5), 2)
        wick_up = abs(rng.gauss(0.0, vol * 0.45))
        wick_dn = abs(rng.gauss(0.0, vol * 0.45))
        h = round(max(o, c) + wick_up, 2)
        l = round(min(o, c) - wick_dn, 2)
        candles.append(
            {
                "time": start_time + i * step_sec,
                "open": round(o, 2),
                "high": h,
                "low": l,
                "close": round(c, 2),
            }
        )
    return candles
