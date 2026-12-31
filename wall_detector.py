"""Multi-instrument order book wall detector with per-slot thresholds and continuous scanning."""

from __future__ import annotations

import html
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass
from typing import Callable, Optional

DEFAULT_FUT_THRESHOLD_LOTS = 500
DEFAULT_OPT_THRESHOLD_LOTS = 1000
DEFAULT_COOLDOWN_SECONDS = 0


@dataclass
class WallRecord:
    slot: str  # "FUT" | "CE" | "PE"
    symbol: str
    side: str  # "BID" | "ASK"
    price: float
    lots: float
    first_seen: float
    last_seen: float
    peak_lots: float


class WallDetector:
    """
    Tracks large resting order book walls across multiple instruments (FUT, CE, PE).
    Supports independent thresholds for Futures vs Options and enforces a 60-second
    cooldown per (slot, symbol, side, price, event_group).
    """

    def __init__(
        self,
        fut_threshold_lots: float = DEFAULT_FUT_THRESHOLD_LOTS,
        opt_threshold_lots: float = DEFAULT_OPT_THRESHOLD_LOTS,
        cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS,
        max_history: int = 100,
        on_alert: Optional[Callable[[dict, str], None]] = None,
    ) -> None:
        self.thresholds: dict[str, float] = {
            "FUT": float(fut_threshold_lots),
            "CE": float(opt_threshold_lots),
            "PE": float(opt_threshold_lots),
        }
        self.cooldown_seconds = float(cooldown_seconds)
        self.on_alert = on_alert

        self._lock = threading.Lock()
        # Active walls keyed by (slot, symbol, side, price)
        self._active_walls: dict[tuple[str, str, str, float], WallRecord] = {}
        # Cooldowns keyed by (slot, symbol, side, price, event_group)
        self._cooldowns: dict[tuple[str, str, str, float, str], float] = {}
        self._history: deque[dict] = deque(maxlen=max_history)
        self._last_ltp: dict[str, float] = {}

    def get_threshold(self, slot: str) -> float:
        with self._lock:
            return float(self.thresholds.get(slot, DEFAULT_FUT_THRESHOLD_LOTS))

    def set_thresholds(
        self,
        fut_threshold: Optional[float] = None,
        opt_threshold: Optional[float] = None,
    ) -> dict[str, float]:
        with self._lock:
            if fut_threshold is not None and fut_threshold > 0:
                self.thresholds["FUT"] = float(fut_threshold)
            if opt_threshold is not None and opt_threshold > 0:
                self.thresholds["CE"] = float(opt_threshold)
                self.thresholds["PE"] = float(opt_threshold)
            return dict(self.thresholds)

    def reset_slot(self, slot: str) -> None:
        """Clear active walls for a slot (e.g., when switching option strike)."""
        with self._lock:
            to_del = [k for k in self._active_walls if k[0] == slot]
            for k in to_del:
                del self._active_walls[k]
            self._last_ltp.pop(slot, None)

    def reset_all(self) -> None:
        with self._lock:
            self._active_walls.clear()
            self._cooldowns.clear()
            self._last_ltp.clear()

    def process_snapshot(
        self,
        slot: str,
        bids: list[dict],
        asks: list[dict],
        ltp: float,
        symbol: str,
        feed_mode: str,
        now: Optional[float] = None,
    ) -> list[dict]:
        ts = now if now is not None else time.time()
        emitted: list[dict] = []
        notifications: list[tuple[dict, str]] = []

        current_levels: dict[tuple[str, float], float] = {}
        for row in bids:
            p = round(float(row["price"]), 2)
            lots = float(row["lots"])
            if p > 0 and lots > 0:
                current_levels[("BID", p)] = lots
        for row in asks:
            p = round(float(row["price"]), 2)
            lots = float(row["lots"])
            if p > 0 and lots > 0:
                current_levels[("ASK", p)] = lots

        with self._lock:
            threshold = float(self.thresholds.get(slot, DEFAULT_FUT_THRESHOLD_LOTS))
            prev_ltp = self._last_ltp.get(slot, 0.0)
            if ltp > 0:
                self._last_ltp[slot] = ltp

            # 1. Detect newly appeared or persisting walls for this slot & symbol
            for (side, price), lots in current_levels.items():
                key = (slot, symbol, side, price)
                if lots > threshold:
                    if key in self._active_walls:
                        rec = self._active_walls[key]
                        rec.lots = lots
                        rec.last_seen = ts
                        rec.peak_lots = max(rec.peak_lots, lots)
                    else:
                        self._active_walls[key] = WallRecord(
                            slot=slot,
                            symbol=symbol,
                            side=side,
                            price=price,
                            lots=lots,
                            first_seen=ts,
                            last_seen=ts,
                            peak_lots=lots,
                        )
                        cd_key = (slot, symbol, side, price, "APPEARED")
                        if self.cooldown_seconds <= 0 or (ts - self._cooldowns.get(cd_key, 0.0) >= self.cooldown_seconds):
                            if self.cooldown_seconds > 0:
                                self._cooldowns[cd_key] = ts
                            alert = self._build_alert(
                                slot=slot,
                                event="APPEARED",
                                side=side,
                                price=price,
                                lots=lots,
                                prev_lots=0.0,
                                threshold=threshold,
                                ltp=ltp,
                                symbol=symbol,
                                feed_mode=feed_mode,
                                ts=ts,
                            )
                            self._history.appendleft(alert)
                            emitted.append(alert)
                            notifications.append((alert, self._format_telegram(alert)))

            # 2. Detect cleared walls (ABSORBED if LTP hit/crossed price, else PULLED)
            clear_threshold = threshold * 0.70
            slot_keys = [k for k in self._active_walls if k[0] == slot and k[1] == symbol]
            keys_to_remove: list[tuple[str, str, str, float]] = []
            for key in slot_keys:
                _, _, side, price = key
                rec = self._active_walls[key]
                curr_lots = current_levels.get((side, price), 0.0)
                if curr_lots < clear_threshold:
                    keys_to_remove.append(key)
                    tol = 0.5 if slot == "FUT" else 0.25
                    if side == "ASK" and (ltp >= price - tol or (prev_ltp and prev_ltp >= price - tol)):
                        event = "ABSORBED"
                    elif side == "BID" and (0 < ltp <= price + tol or (prev_ltp and 0 < prev_ltp <= price + tol)):
                        event = "ABSORBED"
                    else:
                        event = "PULLED"

                    cd_key = (slot, symbol, side, price, "CLEARED")
                    if self.cooldown_seconds <= 0 or (ts - self._cooldowns.get(cd_key, 0.0) >= self.cooldown_seconds):
                        if self.cooldown_seconds > 0:
                            self._cooldowns[cd_key] = ts
                        alert = self._build_alert(
                            slot=slot,
                            event=event,
                            side=side,
                            price=price,
                            lots=curr_lots,
                            prev_lots=rec.peak_lots,
                            threshold=threshold,
                            ltp=ltp,
                            symbol=symbol,
                            feed_mode=feed_mode,
                            ts=ts,
                        )
                        self._history.appendleft(alert)
                        emitted.append(alert)
                        notifications.append((alert, self._format_telegram(alert)))

            for key in keys_to_remove:
                del self._active_walls[key]

            expired = [k for k, t in self._cooldowns.items() if ts - t >= self.cooldown_seconds]
            for k in expired:
                del self._cooldowns[k]

        if self.on_alert:
            for alert, text in notifications:
                self.on_alert(alert, text)

        return emitted

    def get_recent_alerts(self, limit: int = 40) -> list[dict]:
        with self._lock:
            return list(self._history)[:limit]

    def update_telegram_status(self, alert_id: str, status: str) -> None:
        with self._lock:
            for item in self._history:
                if item["id"] == alert_id:
                    item["telegram_status"] = status
                    break

    def get_cooldowns(self, now: Optional[float] = None) -> list[dict]:
        ts = now if now is not None else time.time()
        items = []
        with self._lock:
            for (slot, symbol, side, price, kind), fired_at in self._cooldowns.items():
                remaining = max(0.0, self.cooldown_seconds - (ts - fired_at))
                if remaining > 0.1:
                    items.append(
                        {
                            "slot": slot,
                            "symbol": symbol,
                            "side": side,
                            "price": price,
                            "event_group": kind,
                            "remaining_sec": round(remaining, 1),
                        }
                    )
        items.sort(key=lambda x: x["remaining_sec"], reverse=True)
        return items

    def get_active_walls(self, slot: Optional[str] = None) -> list[dict]:
        with self._lock:
            out = [
                {
                    "slot": rec.slot,
                    "symbol": rec.symbol,
                    "side": rec.side,
                    "price": rec.price,
                    "lots": round(rec.lots, 1),
                    "peak_lots": round(rec.peak_lots, 1),
                }
                for rec in self._active_walls.values()
                if slot is None or rec.slot == slot
            ]
        out.sort(key=lambda x: (x["slot"], -x["price"]))
        return out

    def _build_alert(
        self,
        slot: str,
        event: str,
        side: str,
        price: float,
        lots: float,
        prev_lots: float,
        threshold: float,
        ltp: float,
        symbol: str,
        feed_mode: str,
        ts: float,
    ) -> dict:
        return {
            "id": uuid.uuid4().hex[:10],
            "slot": slot,
            "event": event,
            "side": side,
            "price": round(price, 2),
            "lots": round(lots, 1),
            "prev_lots": round(prev_lots, 1),
            "threshold_lots": int(round(threshold)),
            "ltp": round(ltp, 2),
            "symbol": symbol,
            "feed_mode": feed_mode,
            "timestamp": time.strftime("%H:%M:%S", time.localtime(ts)),
            "ts_epoch": ts,
            "cooldown_sec": int(self.cooldown_seconds),
            "telegram_status": "pending",
        }

    @staticmethod
    def _format_telegram(alert: dict) -> str:
        side_label = "BUY WALL (BID)" if alert["side"] == "BID" else "SELL WALL (ASK)"
        event = alert["event"]
        if event == "APPEARED":
            header = f"🧱 [{alert['slot']}] {side_label}"
            size_line = f"Size: <b>{alert['lots']:,.0f} lots</b> (Threshold &gt;{alert['threshold_lots']:,})"
        elif event == "ABSORBED":
            header = f"⚡ [{alert['slot']}] {side_label} ABSORBED"
            size_line = f"Peak: <b>{alert['prev_lots']:,.0f} lots</b> → Now: <b>{alert['lots']:,.0f} lots</b>"
        else:
            header = f"💨 [{alert['slot']}] {side_label} PULLED"
            size_line = f"Peak: <b>{alert['prev_lots']:,.0f} lots</b> → Now: <b>{alert['lots']:,.0f} lots</b>"

        mode_tag = "DEMO" if alert["feed_mode"] == "demo" else "LIVE"
        scan_note = (
            f"Cooldown: {alert['cooldown_sec']}s"
            if alert.get("cooldown_sec", 0) > 0
            else "Continuous scan"
        )
        return (
            f"<b>{header}</b> [{mode_tag}]\n"
            f"Contract: <code>{html.escape(alert['symbol'])}</code>\n"
            f"Price: <b>{alert['price']:,.2f}</b> | LTP: {alert['ltp']:,.2f}\n"
            f"{size_line}\n"
            f"Time: {alert['timestamp']} ({scan_note})"
        )
