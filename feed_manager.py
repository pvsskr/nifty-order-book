"""Manages multi-instrument Live Upstox MarketDataStreamerV3 (FUT + CE + PE + Nifty 50 Spot) and Demo replay."""

from __future__ import annotations

import logging
import math
import queue
import random
import threading
import time
from typing import Optional

from instruments import (
    DEFAULT_DEMO_SPOT,
    NIFTY_SPOT_KEY,
    InstrumentCatalog,
    InstrumentContract,
    build_demo_catalog,
    compute_atm_strike,
    load_instrument_catalog,
)
from telegram_notifier import TelegramNotifier
from wall_detector import WallDetector

logger = logging.getLogger(__name__)

SLOTS = ("FUT", "CE", "PE")


class FeedManager:
    """
    Streams 3 live order books side-by-side:
      - FUT: Current-month NIFTY Futures
      - CE:  Nearest weekly ATM (or manual override) NIFTY Call
      - PE:  Nearest weekly ATM (or manual override) NIFTY Put
    Uses a single Upstox MarketDataStreamerV3 WebSocket connection subscribing to
    `NSE_INDEX|Nifty 50` in `ltpc` mode plus all 3 F&O keys in `full` or `full_d30`.
    """

    def __init__(
        self,
        access_token: Optional[str],
        notifier: TelegramNotifier,
        initial_demo: bool = True,
        depth_mode: str = "full_d30",
        fut_wall_threshold: float = 500,
        opt_wall_threshold: float = 1000,
        wall_cooldown_seconds: float = 0,
    ) -> None:
        self.access_token = (access_token or "").strip()
        self.notifier = notifier
        self.wall_cooldown_seconds = float(wall_cooldown_seconds)

        self.depth_mode = depth_mode if depth_mode in ("full", "full_d30") else "full_d30"
        self.feed_mode = "demo" if initial_demo else "live"
        self.connection_status = "initializing"
        self.status_message = "Initializing instruments..."

        self.catalog: InstrumentCatalog = build_demo_catalog()
        self.spot_price: float = 0.0
        self.atm_strike: float = compute_atm_strike(DEFAULT_DEMO_SPOT)
        self.manual_strike: dict[str, Optional[float]] = {"CE": None, "PE": None}
        self.contracts: dict[str, InstrumentContract] = {
            "FUT": self.catalog.future,
            "CE": self.catalog.resolve_option("CE", self.atm_strike),  # type: ignore[dict-item]
            "PE": self.catalog.resolve_option("PE", self.atm_strike),  # type: ignore[dict-item]
        }

        self.wall_detector = WallDetector(
            fut_threshold_lots=fut_wall_threshold,
            opt_threshold_lots=opt_wall_threshold,
            cooldown_seconds=self.wall_cooldown_seconds,
            on_alert=self._handle_wall_alert,
        )

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._worker_thread: Optional[threading.Thread] = None
        self._streamer = None
        self._ws_open = False
        self._subscribed_fo_keys: dict[str, str] = {}  # slot -> instrument_key

        self._subscribers: list[queue.Queue] = []
        self._sub_lock = threading.Lock()

        self._snapshots: dict[str, Optional[dict]] = {"FUT": None, "CE": None, "PE": None}
        self._prev_ltp: dict[str, float] = {"FUT": 0.0, "CE": 0.0, "PE": 0.0}
        self._tick_times: list[float] = []
        self._total_ticks: int = 0

    def start(self) -> None:
        self._restart_worker()

    def stop(self) -> None:
        self._stop_active_worker()

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=40)
        with self._sub_lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._sub_lock:
            if q in self._subscribers:
                self._subscribers.remove(q)

    def _broadcast(self, event_type: str, data: dict) -> None:
        msg = {"event": event_type, "data": data}
        with self._sub_lock:
            dead = []
            for q in self._subscribers:
                try:
                    if q.full():
                        try:
                            q.get_nowait()
                        except queue.Empty:
                            pass
                    q.put_nowait(msg)
                except Exception:
                    dead.append(q)
            for q in dead:
                self._subscribers.remove(q)

    def _handle_wall_alert(self, alert: dict, telegram_text: str) -> None:
        alert_id = alert["id"]

        # Only send Telegram notifications in LIVE mode — never spam the bot during DEMO replay.
        if alert.get("feed_mode") != "live":
            alert["telegram_status"] = "demo_muted"
            self.wall_detector.update_telegram_status(alert_id, "demo_muted")
            self._broadcast("alert", alert)
            return

        def _on_delivery(status: str) -> None:
            self.wall_detector.update_telegram_status(alert_id, status)
            self._broadcast("alert_status", {"id": alert_id, "telegram_status": status})

        self.notifier.send_async(telegram_text, callback=_on_delivery)
        self._broadcast("alert", alert)

    # ------------------------------------------------------------------
    # Dynamic Controls (Demo/Live, Depth Mode, Manual Strike, Thresholds)
    # ------------------------------------------------------------------
    def toggle_demo(self, target_demo: Optional[bool] = None) -> dict:
        if target_demo is None:
            new_mode = "live" if self.feed_mode == "demo" else "demo"
        else:
            new_mode = "demo" if target_demo else "live"
        if new_mode == self.feed_mode:
            return self.get_state()

        self.feed_mode = new_mode
        self.wall_detector.reset_all()
        with self._lock:
            self._snapshots = {"FUT": None, "CE": None, "PE": None}
            self._prev_ltp = {"FUT": 0.0, "CE": 0.0, "PE": 0.0}
        self._restart_worker()
        return self.get_state()

    def set_depth_mode(self, depth_mode: str) -> dict:
        if depth_mode not in ("full", "full_d30"):
            raise ValueError("depth_mode must be 'full' or 'full_d30'")
        if depth_mode == self.depth_mode:
            return self.get_state()

        self.depth_mode = depth_mode
        if self.feed_mode == "live" and self._streamer is not None and self._ws_open:
            keys = [self.contracts[s].instrument_key for s in SLOTS if self.contracts.get(s)]
            if keys:
                try:
                    self._streamer.change_mode(keys, depth_mode)
                    self.status_message = f"Switched FUT/CE/PE stream to {depth_mode}"
                except Exception as exc:
                    logger.warning("change_mode failed (%s); restarting stream", exc)
                    self._restart_worker()
        self._broadcast("meta", self.get_meta())
        return self.get_state()

    def set_thresholds(
        self,
        fut_threshold: Optional[float] = None,
        opt_threshold: Optional[float] = None,
    ) -> dict:
        updated = self.wall_detector.set_thresholds(fut_threshold, opt_threshold)
        # Re-flag is_wall on existing cached snapshots immediately for snappy UI feedback
        with self._lock:
            for slot in SLOTS:
                snap = self._snapshots.get(slot)
                if not snap:
                    continue
                thr = updated[slot]
                snap["wall_threshold"] = thr
                for r in snap.get("bids", []):
                    r["is_wall"] = r["lots"] > thr
                for r in snap.get("asks", []):
                    r["is_wall"] = r["lots"] > thr
        self._broadcast("meta", self.get_meta())
        self._broadcast_bundle(raw_source="threshold_update")
        return self.get_state()

    def set_strike(self, slot: str, strike: Optional[float] = None, auto: bool = False) -> dict:
        slot_u = slot.upper()
        if slot_u not in ("CE", "PE"):
            raise ValueError("slot must be 'CE' or 'PE'")

        if auto or strike is None:
            self.manual_strike[slot_u] = None
            target = self.atm_strike
        else:
            snapped = self.catalog.nearest_available_strike(float(strike))
            self.manual_strike[slot_u] = snapped
            target = snapped

        self._apply_option_strike(slot_u, target, reason="manual_override" if not auto else "auto_atm")
        self._broadcast("meta", self.get_meta())
        return self.get_state()

    def _apply_option_strike(self, slot: str, strike: float, reason: str) -> bool:
        new_contract = self.catalog.resolve_option(slot, strike)
        if not new_contract:
            return False

        old_contract = self.contracts.get(slot)
        if old_contract and old_contract.instrument_key == new_contract.instrument_key:
            return False

        self.contracts[slot] = new_contract
        self.wall_detector.reset_slot(slot)
        with self._lock:
            self._snapshots[slot] = None
            self._prev_ltp[slot] = 0.0

        logger.info("Updated %s [%s] -> %s (%s)", slot, reason, new_contract.trading_symbol, new_contract.instrument_key)

        # Dynamically swap subscription on active single WebSocket connection in live mode
        if self.feed_mode == "live" and self._streamer is not None and self._ws_open:
            try:
                old_key = self._subscribed_fo_keys.get(slot)
                if old_key and old_key != new_contract.instrument_key:
                    self._streamer.unsubscribe([old_key])
                self._streamer.subscribe([new_contract.instrument_key], self.depth_mode)
                self._subscribed_fo_keys[slot] = new_contract.instrument_key
            except Exception as exc:
                logger.warning("Dynamic strike resubscribe failed for %s: %s", slot, exc)

        return True

    def get_available_strikes(self) -> list[float]:
        anchor = self.spot_price if self.spot_price > 0 else self.atm_strike
        return self.catalog.get_strikes_around(anchor, span=1200)

    def get_meta(self) -> dict:
        with self._lock:
            spot = self.spot_price
            atm = self.atm_strike
            manual = dict(self.manual_strike)
        return {
            "feed_mode": self.feed_mode,
            "depth_mode": self.depth_mode,
            "depth_levels": 5 if self.depth_mode == "full" else 30,
            "connection_status": self.connection_status,
            "status_message": self.status_message,
            "spot_key": NIFTY_SPOT_KEY,
            "spot_price": round(spot, 2),
            "atm_strike": atm,
            "manual_strike": manual,
            "weekly_expiry_date": self.catalog.weekly_expiry_date,
            "available_strikes": self.get_available_strikes(),
            "contracts": {s: self.contracts[s].to_dict() for s in SLOTS if self.contracts.get(s)},
            "thresholds": {
                "FUT": self.wall_detector.get_threshold("FUT"),
                "CE": self.wall_detector.get_threshold("CE"),
                "PE": self.wall_detector.get_threshold("PE"),
            },
            "wall_cooldown_seconds": self.wall_cooldown_seconds,
            "upstox_token_present": bool(self.access_token),
            "telegram": self.notifier.status_dict(),
        }

    def get_state(self) -> dict:
        with self._lock:
            slots = {s: (dict(self._snapshots[s]) if self._snapshots[s] else None) for s in SLOTS}
        return {
            "meta": self.get_meta(),
            "slots": slots,
            "alerts": self.wall_detector.get_recent_alerts(limit=50),
            "cooldowns": self.wall_detector.get_cooldowns(),
            "telegram": self.notifier.status_dict(),
        }

    def _stop_active_worker(self) -> None:
        self._stop_event.set()
        self._ws_open = False
        streamer = self._streamer
        self._streamer = None
        if streamer is not None:
            try:
                streamer.disconnect()
            except Exception as exc:
                logger.debug("Ignoring streamer disconnect error: %s", exc)
        if self._worker_thread and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=2.0)
        self._worker_thread = None
        self._subscribed_fo_keys.clear()

    def _restart_worker(self) -> None:
        self._stop_active_worker()
        self._stop_event = threading.Event()
        with self._lock:
            self._tick_times.clear()

        if self.feed_mode == "demo":
            self.connection_status = "demo"
            self.status_message = "Demo replay active — 3 independent NIFTY ladders"
            self._worker_thread = threading.Thread(
                target=self._run_demo_loop,
                args=(self._stop_event,),
                daemon=True,
                name="demo-3ladder-worker",
            )
        else:
            self.connection_status = "connecting"
            self.status_message = "Connecting single Upstox V3 WebSocket for Spot + FUT + CE + PE..."
            self._worker_thread = threading.Thread(
                target=self._run_live_loop,
                args=(self._stop_event,),
                daemon=True,
                name="upstox-3ladder-worker",
            )

        self._broadcast("meta", self.get_meta())
        self._worker_thread.start()

    def _build_slot_snapshot(
        self,
        slot: str,
        ltp: float,
        bids: list[dict],
        asks: list[dict],
        ltt_ms: Optional[int] = None,
        ltq_lots: float = 0.0,
        close_price: float = 0.0,
        raw_source: str = "demo",
        now: Optional[float] = None,
    ) -> dict:
        ts = now if now is not None else time.time()
        limit = 5 if self.depth_mode == "full" else 30
        contract = self.contracts[slot]
        threshold = self.wall_detector.get_threshold(slot)

        asks_sorted = sorted(
            [a for a in asks if a["price"] > 0 and a["lots"] > 0],
            key=lambda x: x["price"],
        )[:limit]
        bids_sorted = sorted(
            [b for b in bids if b["price"] > 0 and b["lots"] > 0],
            key=lambda x: x["price"],
            reverse=True,
        )[:limit]

        for row in asks_sorted:
            row["is_wall"] = row["lots"] > threshold
        for row in bids_sorted:
            row["is_wall"] = row["lots"] > threshold

        total_bid_lots = round(sum(b["lots"] for b in bids_sorted), 1)
        total_ask_lots = round(sum(a["lots"] for a in asks_sorted), 1)
        max_lots = max(
            [r["lots"] for r in bids_sorted] + [r["lots"] for r in asks_sorted] + [1.0]
        )
        best_bid = bids_sorted[0]["price"] if bids_sorted else 0.0
        best_ask = asks_sorted[0]["price"] if asks_sorted else 0.0
        spread = round(best_ask - best_bid, 2) if (best_bid > 0 and best_ask > 0) else 0.0

        with self._lock:
            prev_ltp = self._prev_ltp.get(slot, 0.0) or ltp
            ltp_direction = "up" if ltp > prev_ltp else ("down" if ltp < prev_ltp else "flat")
            self._prev_ltp[slot] = ltp

        self.wall_detector.process_snapshot(
            slot=slot,
            bids=bids_sorted,
            asks=asks_sorted,
            ltp=ltp,
            symbol=contract.trading_symbol,
            feed_mode=self.feed_mode,
            now=ts,
        )

        day_change = round(ltp - close_price, 2) if close_price > 0 else 0.0
        day_change_pct = round((day_change / close_price) * 100.0, 2) if close_price > 0 else 0.0

        snap = {
            "slot": slot,
            "symbol": contract.trading_symbol,
            "instrument_key": contract.instrument_key,
            "strike_price": contract.strike_price,
            "expiry_date": contract.expiry_date,
            "lot_size": contract.lot_size,
            "wall_threshold": threshold,
            "ltp": round(ltp, 2),
            "ltp_direction": ltp_direction,
            "ltq_lots": round(ltq_lots, 1),
            "close_price": round(close_price, 2),
            "day_change": day_change,
            "day_change_pct": day_change_pct,
            "best_bid": round(best_bid, 2),
            "best_ask": round(best_ask, 2),
            "spread": spread,
            "bids": bids_sorted,
            "asks": asks_sorted,
            "total_bid_lots": total_bid_lots,
            "total_ask_lots": total_ask_lots,
            "max_lots": round(max_lots, 1),
            "active_walls": self.wall_detector.get_active_walls(slot=slot),
            "source": raw_source,
            "timestamp": time.strftime("%H:%M:%S", time.localtime(ts)),
            "ltt_ms": ltt_ms or int(ts * 1000),
        }

        with self._lock:
            self._snapshots[slot] = snap
        return snap

    def _broadcast_bundle(self, raw_source: str = "demo", now: Optional[float] = None) -> None:
        ts = now if now is not None else time.time()
        with self._lock:
            self._total_ticks += 1
            self._tick_times.append(ts)
            cutoff = ts - 5.0
            self._tick_times = [t for t in self._tick_times if t >= cutoff]
            tps = round(len(self._tick_times) / 5.0, 1)
            slots = {s: (dict(self._snapshots[s]) if self._snapshots[s] else None) for s in SLOTS}
            spot = self.spot_price
            atm = self.atm_strike
            manual = dict(self.manual_strike)

        payload = {
            "spot_price": round(spot, 2),
            "atm_strike": atm,
            "manual_strike": manual,
            "slots": slots,
            "cooldowns": self.wall_detector.get_cooldowns(now=ts),
            "ticks_per_sec": tps,
            "timestamp": time.strftime("%H:%M:%S", time.localtime(ts)),
            "source": raw_source,
            "telegram": self.notifier.status_dict(),
        }
        self._broadcast("depth", payload)

    def _load_and_init_catalog(self) -> None:
        self.catalog = load_instrument_catalog()
        self.contracts["FUT"] = self.catalog.future
        target_ce = self.manual_strike["CE"] or self.atm_strike
        target_pe = self.manual_strike["PE"] or self.atm_strike
        ce = self.catalog.resolve_option("CE", target_ce)
        pe = self.catalog.resolve_option("PE", target_pe)
        if ce:
            self.contracts["CE"] = ce
        if pe:
            self.contracts["PE"] = pe

    # ------------------------------------------------------------------
    # Live Upstox MarketDataStreamerV3 (Single Connection for Spot + FUT + CE + PE)
    # ------------------------------------------------------------------
    def _run_live_loop(self, stop_event: threading.Event) -> None:
        if not self.access_token:
            self.connection_status = "error"
            self.status_message = (
                "UPSTOX_ACCESS_TOKEN missing in .env. Switch to Demo mode or add a valid token."
            )
            self._broadcast("meta", self.get_meta())
            return

        self._load_and_init_catalog()
        self._broadcast("meta", self.get_meta())

        try:
            import upstox_client
        except ImportError as exc:
            self.connection_status = "error"
            self.status_message = f"upstox-python-sdk not installed: {exc}"
            self._broadcast("meta", self.get_meta())
            return

        configuration = upstox_client.Configuration()
        configuration.access_token = self.access_token
        api_client = upstox_client.ApiClient(configuration)

        fut_key = self.contracts["FUT"].instrument_key
        ce_key = self.contracts["CE"].instrument_key
        pe_key = self.contracts["PE"].instrument_key
        initial_fo_keys = [fut_key, ce_key, pe_key]

        try:
            streamer = upstox_client.MarketDataStreamerV3(
                api_client, initial_fo_keys, self.depth_mode
            )
            if hasattr(streamer, "auto_reconnect"):
                streamer.auto_reconnect(True, 5, 10)
        except Exception as exc:
            self.connection_status = "error"
            self.status_message = f"Failed to initialize MarketDataStreamerV3: {exc}"
            self._broadcast("meta", self.get_meta())
            return

        self._streamer = streamer

        def on_open():
            if stop_event.is_set():
                return
            self._ws_open = True
            self._subscribed_fo_keys = {
                "FUT": self.contracts["FUT"].instrument_key,
                "CE": self.contracts["CE"].instrument_key,
                "PE": self.contracts["PE"].instrument_key,
            }
            # Also subscribe to NIFTY 50 Spot index in ltpc mode on the SAME connection
            try:
                streamer.subscribe([NIFTY_SPOT_KEY], "ltpc")
            except Exception as exc:
                logger.warning("Failed to subscribe to %s (ltpc): %s", NIFTY_SPOT_KEY, exc)

            self.connection_status = "live"
            self.status_message = f"Live WS connected ({self.depth_mode}) — Spot + FUT + CE + PE"
            logger.info(self.status_message)
            self._broadcast("meta", self.get_meta())

        def on_message(message):
            if stop_event.is_set():
                return
            self._parse_upstox_message(message)

        def on_error(error):
            if stop_event.is_set():
                return
            logger.warning("Upstox WS error: %s", error)
            self.connection_status = "error"
            self.status_message = f"WebSocket error: {error}"
            self._broadcast("meta", self.get_meta())

        def on_close(*args):
            if stop_event.is_set():
                return
            self._ws_open = False
            logger.info("Upstox WS closed: %s", args)
            self.connection_status = "reconnecting"
            self.status_message = "WebSocket closed — attempting reconnect..."
            self._broadcast("meta", self.get_meta())

        streamer.on("open", on_open)
        streamer.on("message", on_message)
        streamer.on("error", on_error)
        streamer.on("close", on_close)

        try:
            streamer.connect()
        except Exception as exc:
            if not stop_event.is_set():
                self.connection_status = "error"
                self.status_message = f"WebSocket connect failed: {exc}"
                self._broadcast("meta", self.get_meta())

        while not stop_event.is_set():
            stop_event.wait(0.5)

    def _parse_upstox_message(self, message: dict) -> None:
        if not isinstance(message, dict):
            return
        feeds = message.get("feeds") or {}
        if not feeds:
            return

        updated_any = False
        now = time.time()

        # 1. Check NIFTY 50 Spot index (ltpc mode)
        spot_feed = feeds.get(NIFTY_SPOT_KEY)
        if isinstance(spot_feed, dict):
            ltpc = (
                spot_feed.get("ltpc")
                or (spot_feed.get("fullFeed") or {}).get("indexFF", {}).get("ltpc")
                or (spot_feed.get("ff") or {}).get("indexFF", {}).get("ltpc")
                or {}
            )
            spot_ltp = float(ltpc.get("ltp") or 0.0)
            if spot_ltp > 0:
                self._update_spot_and_atm(spot_ltp)
                updated_any = True

        # 2. Match F&O depth feeds back to active slots (FUT, CE, PE)
        key_to_slot = {
            self.contracts[s].instrument_key: s for s in SLOTS if self.contracts.get(s)
        }
        for inst_key, feed in feeds.items():
            slot = key_to_slot.get(inst_key)
            if not slot or not isinstance(feed, dict):
                continue

            full_feed = feed.get("fullFeed") or feed.get("ff") or {}
            market_ff = full_feed.get("marketFF") or full_feed.get("market_ff") or {}
            if not market_ff:
                continue

            ltpc = market_ff.get("ltpc") or {}
            ltp = float(ltpc.get("ltp") or 0.0)
            ltq_raw = float(ltpc.get("ltq") or 0.0)
            close_price = float(ltpc.get("cp") or 0.0)
            ltt_raw = ltpc.get("ltt")
            ltt_ms = int(ltt_raw) if ltt_raw is not None and str(ltt_raw).isdigit() else None

            market_level = market_ff.get("marketLevel") or market_ff.get("market_level") or {}
            quotes = (
                market_level.get("bidAskQuote")
                or market_level.get("bid_ask_quote")
                or []
            )

            lot_size = max(1, int(self.contracts[slot].lot_size))
            bids: list[dict] = []
            asks: list[dict] = []
            for q in quotes:
                if not isinstance(q, dict):
                    continue
                bid_p = float(q.get("bidP") or q.get("bid_p") or 0.0)
                bid_q = float(q.get("bidQ") or q.get("bid_q") or 0.0)
                ask_p = float(q.get("askP") or q.get("ask_p") or 0.0)
                ask_q = float(q.get("askQ") or q.get("ask_q") or 0.0)
                if bid_p > 0 and bid_q > 0:
                    bids.append(
                        {"price": round(bid_p, 2), "raw_qty": int(bid_q), "lots": round(bid_q / lot_size, 1)}
                    )
                if ask_p > 0 and ask_q > 0:
                    asks.append(
                        {"price": round(ask_p, 2), "raw_qty": int(ask_q), "lots": round(ask_q / lot_size, 1)}
                    )

            if ltp > 0 or bids or asks:
                self._build_slot_snapshot(
                    slot=slot,
                    ltp=ltp,
                    bids=bids,
                    asks=asks,
                    ltt_ms=ltt_ms,
                    ltq_lots=round(ltq_raw / lot_size, 1) if ltq_raw else 0.0,
                    close_price=close_price,
                    raw_source="upstox_v3",
                    now=now,
                )
                updated_any = True

        if updated_any:
            self._broadcast_bundle(raw_source="upstox_v3", now=now)

    def _update_spot_and_atm(self, spot_ltp: float) -> None:
        new_atm = self.catalog.nearest_available_strike(compute_atm_strike(spot_ltp))
        atm_changed = False
        with self._lock:
            self.spot_price = spot_ltp
            if abs(new_atm - self.atm_strike) >= 0.01:
                self.atm_strike = new_atm
                atm_changed = True

        if atm_changed:
            changed_meta = False
            for slot in ("CE", "PE"):
                if self.manual_strike.get(slot) is None:
                    if self._apply_option_strike(slot, new_atm, reason="auto_atm"):
                        changed_meta = True
            if changed_meta:
                self._broadcast("meta", self.get_meta())

    # ------------------------------------------------------------------
    # Realistic 3-Instrument Demo Replay (FUT + CE + PE independently)
    # ------------------------------------------------------------------
    def _run_demo_loop(self, stop_event: threading.Event) -> None:
        self._load_and_init_catalog()
        spot = DEFAULT_DEMO_SPOT
        self.spot_price = spot
        self.atm_strike = self.catalog.nearest_available_strike(compute_atm_strike(spot))
        for slot in ("CE", "PE"):
            target = self.manual_strike.get(slot) or self.atm_strike
            c = self.catalog.resolve_option(slot, target)
            if c:
                self.contracts[slot] = c

        self.connection_status = "demo"
        self.status_message = (
            f"Demo replay active — {self.contracts['FUT'].trading_symbol}, "
            f"{self.contracts['CE'].trading_symbol}, {self.contracts['PE'].trading_symbol}"
        )
        self._broadcast("meta", self.get_meta())

        rng = random.Random()
        fut_basis = 18.0
        fut_close = DEFAULT_DEMO_SPOT + fut_basis - 28.0

        # Independent simulated wall trackers per column so all 3 columns showcase glowing walls
        demo_walls: dict[str, list[dict]] = {
            "FUT": [
                {"side": "ASK", "offset": 4, "lots": 645, "ttl": 18, "resolution": "absorb"},
                {"side": "BID", "offset": 5, "lots": 615, "ttl": 28, "resolution": "pull"},
            ],
            "CE": [
                {"side": "ASK", "offset": 4, "lots": 1340, "ttl": 22, "resolution": "pull"},
            ],
            "PE": [
                {"side": "BID", "offset": 3, "lots": 1280, "ttl": 24, "resolution": "absorb"},
            ],
        }
        # Track actual prices for spawned demo walls per slot
        active_wall_objs: dict[str, list[dict]] = {"FUT": [], "CE": [], "PE": []}
        opt_noise: dict[str, float] = {"CE": 0.0, "PE": 0.0}

        tick_idx = 0
        while not stop_event.is_set():
            tick_idx += 1
            now = time.time()

            # Drift NIFTY 50 Spot smoothly in a tight demo range around 24,500–24,545
            spot = round((spot + rng.choice([-1.5, -1.0, -0.5, 0.0, 0.5, 1.0, 1.5])) * 2.0) / 2.0
            spot = max(24485.0, min(24560.0, spot))
            self._update_spot_and_atm(spot)

            # Calculate independent synthetic mid prices for all 3 instruments
            ce_strike = float(self.contracts["CE"].strike_price or self.atm_strike)
            pe_strike = float(self.contracts["PE"].strike_price or self.atm_strike)
            opt_noise["CE"] = max(-10.0, min(10.0, opt_noise["CE"] + rng.uniform(-0.8, 0.8)))
            opt_noise["PE"] = max(-10.0, min(10.0, opt_noise["PE"] + rng.uniform(-0.8, 0.8)))

            ce_intrinsic = max(0.0, spot - ce_strike)
            pe_intrinsic = max(0.0, pe_strike - spot)
            ce_time = max(18.0, 138.0 * math.exp(-abs(spot - ce_strike) / 420.0))
            pe_time = max(18.0, 132.0 * math.exp(-abs(spot - pe_strike) / 420.0))

            ce_mid = max(5.0, round((ce_intrinsic + ce_time + opt_noise["CE"]) * 2.0) / 2.0)
            pe_mid = max(5.0, round((pe_intrinsic + pe_time + opt_noise["PE"]) * 2.0) / 2.0)
            fut_mid = round((spot + fut_basis + rng.uniform(-1.0, 1.0)) * 2.0) / 2.0

            slot_cfg = {
                "FUT": {
                    "mid": fut_mid,
                    "close": fut_close,
                    "step": 1.0,
                    "base_lo": 40,
                    "base_hi": 235,
                    "wall_lo": 580,
                    "wall_hi": 820,
                },
                "CE": {
                    "mid": ce_mid,
                    "close": round(max(4.0, ce_time - 6.0), 2),
                    "step": 0.5,
                    "base_lo": 95,
                    "base_hi": 540,
                    "wall_lo": 1150,
                    "wall_hi": 1680,
                },
                "PE": {
                    "mid": pe_mid,
                    "close": round(max(4.0, pe_time + 4.0), 2),
                    "step": 0.5,
                    "base_lo": 95,
                    "base_hi": 520,
                    "wall_lo": 1120,
                    "wall_hi": 1640,
                },
            }

            for slot in SLOTS:
                cfg = slot_cfg[slot]
                step = cfg["step"]
                mid = cfg["mid"]
                lot_size = max(1, int(self.contracts[slot].lot_size))
                best_ask_base = math.ceil(mid / step) * step
                if best_ask_base <= mid:
                    best_ask_base = round(best_ask_base + step, 2)
                best_bid_base = round(best_ask_base - step, 2)

                # Seed initial walls once on tick 1
                if tick_idx == 1 and demo_walls[slot]:
                    for seed in demo_walls[slot]:
                        p = (
                            round(best_ask_base + seed["offset"] * step, 2)
                            if seed["side"] == "ASK"
                            else round(max(0.5, best_bid_base - seed["offset"] * step), 2)
                        )
                        active_wall_objs[slot].append(
                            {
                                "side": seed["side"],
                                "price": p,
                                "lots": seed["lots"],
                                "ttl": seed["ttl"],
                                "resolution": seed["resolution"],
                            }
                        )

                # Tick down walls & apply threshold-aware sizing so manual threshold changes stay meaningful
                alive = []
                for w in active_wall_objs[slot]:
                    w["ttl"] -= 1
                    w["lots"] = max(
                        cfg["wall_lo"] - 40,
                        min(cfg["wall_hi"] + 60, w["lots"] + rng.randint(-18, 22)),
                    )
                    if w["ttl"] > 0:
                        alive.append(w)
                    elif w["resolution"] == "absorb":
                        mid = w["price"]
                        best_ask_base = round(mid + step, 2)
                        best_bid_base = round(max(0.5, best_ask_base - step), 2)
                active_wall_objs[slot] = alive

                # Occasionally spawn a fresh wall on a staggered interval per slot
                spawn_mod = {"FUT": 16, "CE": 22, "PE": 26}[slot]
                if tick_idx % spawn_mod == 0 and len(active_wall_objs[slot]) < 2:
                    side = rng.choice(["ASK", "BID"])
                    off = rng.randint(2, 8)
                    p = (
                        round(best_ask_base + off * step, 2)
                        if side == "ASK"
                        else round(max(0.5, best_bid_base - off * step), 2)
                    )
                    if not any(abs(x["price"] - p) < 0.01 for x in active_wall_objs[slot]):
                        active_wall_objs[slot].append(
                            {
                                "side": side,
                                "price": p,
                                "lots": rng.randint(cfg["wall_lo"], cfg["wall_hi"]),
                                "ttl": rng.randint(15, 25),
                                "resolution": rng.choice(["pull", "absorb"]),
                            }
                        )

                wall_map = {(w["side"], round(w["price"], 2)): w["lots"] for w in active_wall_objs[slot]}

                asks: list[dict] = []
                bids: list[dict] = []
                for i in range(30):
                    ap = round(best_ask_base + i * step, 2)
                    ba = cfg["base_lo"] + int(
                        (cfg["base_hi"] - cfg["base_lo"])
                        * (0.3 + 0.65 * math.exp(-((i - 4) ** 2) / 55.0))
                    )
                    la = max(12, ba + rng.randint(-35, 45))
                    if ("ASK", ap) in wall_map:
                        la = wall_map[("ASK", ap)]
                    asks.append({"price": ap, "lots": float(la), "raw_qty": int(la * lot_size)})

                    bp = round(best_bid_base - i * step, 2)
                    if bp <= 0.05:
                        continue
                    bb = cfg["base_lo"] + int(
                        (cfg["base_hi"] - cfg["base_lo"])
                        * (0.3 + 0.65 * math.exp(-((i - 3) ** 2) / 55.0))
                    )
                    lb = max(12, bb + rng.randint(-35, 45))
                    if ("BID", bp) in wall_map:
                        lb = wall_map[("BID", bp)]
                    bids.append({"price": bp, "lots": float(lb), "raw_qty": int(lb * lot_size)})

                ltq_lots = float(rng.choice([1, 2, 3, 5, 10, 15, 25]) * (1 if slot == "FUT" else 2))
                self._build_slot_snapshot(
                    slot=slot,
                    ltp=mid,
                    bids=bids,
                    asks=asks,
                    ltq_lots=ltq_lots,
                    close_price=cfg["close"],
                    raw_source="demo_replay",
                    now=now,
                )

            self._broadcast_bundle(raw_source="demo_replay", now=now)
            stop_event.wait(0.85)
