"""Resolve NIFTY Futures and nearest weekly ATM/manual CE & PE contracts from Upstox NSE master JSON."""

from __future__ import annotations

import gzip
import json
import logging
import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import requests

logger = logging.getLogger(__name__)

UPSTOX_NSE_INSTRUMENTS_URL = (
    "https://assets.upstox.com/market-quote/instruments/exchange/NSE.json.gz"
)
NIFTY_SPOT_KEY = "NSE_INDEX|Nifty 50"

CACHE_DIR = Path(__file__).parent / ".cache"
CACHE_FILE = CACHE_DIR / "NSE.json.gz"
CACHE_MAX_AGE_SECONDS = 12 * 3600

DEFAULT_LOT_SIZE = int(os.getenv("DEFAULT_NIFTY_LOT_SIZE", "65"))
DEFAULT_DEMO_SPOT = 24520.0


@dataclass
class InstrumentContract:
    slot: str  # "FUT" | "CE" | "PE"
    instrument_key: str
    trading_symbol: str
    expiry_ms: int
    expiry_date: str
    lot_size: int
    tick_size: float
    instrument_type: str  # "FUT" | "CE" | "PE"
    strike_price: Optional[float] = None
    source: str = "upstox"

    def to_dict(self) -> dict:
        return {
            "slot": self.slot,
            "instrument_key": self.instrument_key,
            "trading_symbol": self.trading_symbol,
            "expiry_ms": self.expiry_ms,
            "expiry_date": self.expiry_date,
            "lot_size": self.lot_size,
            "tick_size": self.tick_size,
            "instrument_type": self.instrument_type,
            "strike_price": self.strike_price,
            "source": self.source,
        }


def compute_atm_strike(spot_price: float, step: int = 50) -> float:
    """Round NIFTY spot price to the nearest option strike (default 50-pt step)."""
    if spot_price <= 0:
        return round(DEFAULT_DEMO_SPOT / step) * step
    return float(round(spot_price / step) * step)


def _normalize_tick_size(raw_tick) -> float:
    try:
        val = float(raw_tick or 0.05)
    except (TypeError, ValueError):
        return 0.05
    # Upstox instruments JSON sometimes stores tick_size in paise (e.g. 5.0 -> 0.05)
    return round(val / 100.0, 2) if val >= 1.0 else val


def _load_nse_instruments(force_refresh: bool = False) -> list[dict]:
    """Download (and locally cache) the Upstox NSE instrument master JSON."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    use_cache = (
        not force_refresh
        and CACHE_FILE.exists()
        and (time.time() - CACHE_FILE.stat().st_mtime) < CACHE_MAX_AGE_SECONDS
    )

    if use_cache:
        raw_gz = CACHE_FILE.read_bytes()
        logger.info("Loaded NSE instruments from cache: %s", CACHE_FILE)
    else:
        logger.info("Downloading NSE instruments from %s", UPSTOX_NSE_INSTRUMENTS_URL)
        resp = requests.get(UPSTOX_NSE_INSTRUMENTS_URL, timeout=30)
        resp.raise_for_status()
        raw_gz = resp.content
        CACHE_FILE.write_bytes(raw_gz)
        logger.info("Cached NSE instruments (%d bytes)", len(raw_gz))

    payload = gzip.decompress(raw_gz).decode("utf-8")
    data = json.loads(payload)
    if not isinstance(data, list):
        raise ValueError("Unexpected NSE instruments JSON payload format")
    return data


def _is_strict_nifty_fo(item: dict) -> bool:
    """True strictly for NIFTY 50 F&O instruments (excludes BANKNIFTY, FINNIFTY, NIFTYNXT50, etc.)."""
    if item.get("segment") != "NSE_FO":
        return False
    underlying = (item.get("underlying_symbol") or "").upper()
    name = (item.get("name") or "").upper()
    trading_symbol = (item.get("trading_symbol") or "").upper()
    if underlying == "NIFTY" or name == "NIFTY":
        return (
            not trading_symbol.startswith("NIFTYNXT")
            and not trading_symbol.startswith("NIFTYIT")
            and not trading_symbol.startswith("NIFTYMID")
        )
    return False


def _format_expiry_date(expiry_ms: int) -> str:
    return datetime.fromtimestamp(expiry_ms / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")


class InstrumentCatalog:
    """In-memory index of active NIFTY Futures and nearest weekly CE/PE option chain."""

    def __init__(
        self,
        future: InstrumentContract,
        weekly_expiry_ms: int,
        weekly_expiry_date: str,
        options_by_strike: dict[float, dict[str, InstrumentContract]],
        source: str = "upstox",
    ) -> None:
        self.future = future
        self.weekly_expiry_ms = weekly_expiry_ms
        self.weekly_expiry_date = weekly_expiry_date
        self.options_by_strike = options_by_strike
        self.available_strikes = sorted(options_by_strike.keys())
        self.source = source

    def nearest_available_strike(self, target_strike: float) -> float:
        if not self.available_strikes:
            return target_strike
        return min(self.available_strikes, key=lambda s: abs(s - target_strike))

    def get_strikes_around(self, spot_or_atm: float, span: int = 1200) -> list[float]:
        """Return sorted available strikes within ±span points of spot/ATM for clean dropdowns."""
        if not self.available_strikes:
            return []
        center = spot_or_atm if spot_or_atm > 0 else DEFAULT_DEMO_SPOT
        nearby = [s for s in self.available_strikes if abs(s - center) <= span]
        return nearby if nearby else self.available_strikes[:40]

    def resolve_option(self, side: str, strike: float) -> Optional[InstrumentContract]:
        side_u = side.upper()
        if side_u not in ("CE", "PE"):
            return None
        snapped = self.nearest_available_strike(strike)
        pair = self.options_by_strike.get(snapped)
        if not pair:
            return None
        return pair.get(side_u)


def build_demo_catalog() -> InstrumentCatalog:
    """Fallback catalog for offline demo usage."""
    now = datetime.now(timezone.utc)
    exp_ms = int(time.time() * 1000) + 5 * 86400 * 1000
    exp_date = _format_expiry_date(exp_ms)
    exp_label = datetime.fromtimestamp(exp_ms / 1000.0, tz=timezone.utc).strftime("%d %b %y").upper()
    month_label = now.strftime("%b %y").upper()

    fut = InstrumentContract(
        slot="FUT",
        instrument_key="NSE_FO|DEMO_NIFTY_FUT",
        trading_symbol=f"NIFTY FUT {month_label}",
        expiry_ms=exp_ms + 20 * 86400 * 1000,
        expiry_date=_format_expiry_date(exp_ms + 20 * 86400 * 1000),
        lot_size=DEFAULT_LOT_SIZE,
        tick_size=0.05,
        instrument_type="FUT",
        strike_price=None,
        source="demo",
    )

    options_by_strike: dict[float, dict[str, InstrumentContract]] = {}
    for strike in range(23000, 26550, 50):
        st = float(strike)
        options_by_strike[st] = {
            "CE": InstrumentContract(
                slot="CE",
                instrument_key=f"NSE_FO|DEMO_CE_{strike}",
                trading_symbol=f"NIFTY {strike} CE {exp_label}",
                expiry_ms=exp_ms,
                expiry_date=exp_date,
                lot_size=DEFAULT_LOT_SIZE,
                tick_size=0.05,
                instrument_type="CE",
                strike_price=st,
                source="demo",
            ),
            "PE": InstrumentContract(
                slot="PE",
                instrument_key=f"NSE_FO|DEMO_PE_{strike}",
                trading_symbol=f"NIFTY {strike} PE {exp_label}",
                expiry_ms=exp_ms,
                expiry_date=exp_date,
                lot_size=DEFAULT_LOT_SIZE,
                tick_size=0.05,
                instrument_type="PE",
                strike_price=st,
                source="demo",
            ),
        }

    return InstrumentCatalog(
        future=fut,
        weekly_expiry_ms=exp_ms,
        weekly_expiry_date=exp_date,
        options_by_strike=options_by_strike,
        source="demo",
    )


def load_instrument_catalog(force_refresh: bool = False) -> InstrumentCatalog:
    """
    Build the InstrumentCatalog from Upstox NSE master JSON, falling back cleanly
    to a realistic demo catalog if download or parsing fails.
    """
    try:
        instruments = _load_nse_instruments(force_refresh=force_refresh)
    except Exception as exc:
        logger.warning("Failed to load Upstox NSE instruments (%s); using demo catalog.", exc)
        return build_demo_catalog()

    now_utc = datetime.now(timezone.utc)
    today_start_ms = int(
        datetime(now_utc.year, now_utc.month, now_utc.day, tzinfo=timezone.utc).timestamp() * 1000
    )

    fut_candidates: list[dict] = []
    opt_candidates: list[dict] = []
    for item in instruments:
        if not _is_strict_nifty_fo(item):
            continue
        expiry = item.get("expiry")
        if not isinstance(expiry, (int, float)) or int(expiry) < today_start_ms:
            continue
        itype = item.get("instrument_type")
        if itype == "FUT":
            fut_candidates.append(item)
        elif itype in ("CE", "PE"):
            opt_candidates.append(item)

    if not fut_candidates or not opt_candidates:
        logger.warning("Incomplete NIFTY F&O records in master JSON; using demo catalog.")
        return build_demo_catalog()

    fut_candidates.sort(key=lambda x: int(x["expiry"]))
    front = fut_candidates[0]
    fut_exp_ms = int(front["expiry"])
    future = InstrumentContract(
        slot="FUT",
        instrument_key=str(front["instrument_key"]),
        trading_symbol=str(front.get("trading_symbol") or "NIFTY FUT"),
        expiry_ms=fut_exp_ms,
        expiry_date=_format_expiry_date(fut_exp_ms),
        lot_size=int(front.get("lot_size") or DEFAULT_LOT_SIZE),
        tick_size=_normalize_tick_size(front.get("tick_size")),
        instrument_type="FUT",
        strike_price=None,
        source="upstox",
    )

    weekly_exp_ms = min(int(x["expiry"]) for x in opt_candidates)
    weekly_exp_date = _format_expiry_date(weekly_exp_ms)
    options_by_strike: dict[float, dict[str, InstrumentContract]] = {}

    for item in opt_candidates:
        if int(item["expiry"]) != weekly_exp_ms:
            continue
        strike_raw = item.get("strike_price")
        if strike_raw is None:
            continue
        strike = round(float(strike_raw), 2)
        side = str(item["instrument_type"]).upper()
        contract = InstrumentContract(
            slot=side,
            instrument_key=str(item["instrument_key"]),
            trading_symbol=str(item.get("trading_symbol") or f"NIFTY {int(strike)} {side}"),
            expiry_ms=weekly_exp_ms,
            expiry_date=weekly_exp_date,
            lot_size=int(item.get("lot_size") or DEFAULT_LOT_SIZE),
            tick_size=_normalize_tick_size(item.get("tick_size")),
            instrument_type=side,
            strike_price=strike,
            source="upstox",
        )
        options_by_strike.setdefault(strike, {})[side] = contract

    logger.info(
        "Catalog loaded: FUT=%s (%s, lot=%d) | Weekly Options Exp=%s (%d strikes)",
        future.trading_symbol,
        future.instrument_key,
        future.lot_size,
        weekly_exp_date,
        len(options_by_strike),
    )
    return InstrumentCatalog(
        future=future,
        weekly_expiry_ms=weekly_exp_ms,
        weekly_expiry_date=weekly_exp_date,
        options_by_strike=options_by_strike,
        source="upstox",
    )
