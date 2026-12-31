"""Non-blocking Telegram Bot API alert sender."""

from __future__ import annotations

import logging
import threading
import time
from typing import Optional

import requests

logger = logging.getLogger(__name__)


class TelegramNotifier:
    """Sends order book wall alerts via Telegram Bot API without blocking the stream."""

    def __init__(self, bot_token: Optional[str], chat_id: Optional[str]) -> None:
        self.bot_token = (bot_token or "").strip()
        self.chat_id = (chat_id or "").strip()
        self.chat_ids: list[str] = [
            cid.strip() for cid in self.chat_id.split(",") if cid.strip()
        ]
        self.last_status: str = "configured" if self.is_configured else "not_configured"
        self.last_error: Optional[str] = None
        self.sent_count: int = 0
        self.failed_count: int = 0
        self._lock = threading.Lock()

    @property
    def is_configured(self) -> bool:
        return bool(self.bot_token and self.chat_ids)

    def status_dict(self) -> dict:
        with self._lock:
            return {
                "configured": self.is_configured,
                "chat_count": len(self.chat_ids),
                "status": self.last_status,
                "last_error": self.last_error,
                "sent_count": self.sent_count,
                "failed_count": self.failed_count,
            }

    def send_async(self, text: str, callback=None) -> None:
        """Dispatch a Telegram message in a daemon thread."""
        if not self.is_configured:
            logger.info("[TELEGRAM LOG-ONLY] %s", text.replace("\n", " | "))
            if callback:
                callback("log_only")
            return

        thread = threading.Thread(
            target=self._send_sync,
            args=(text, callback),
            daemon=True,
        )
        thread.start()

    def _send_sync(self, text: str, callback=None) -> tuple[int, int]:
        url = f"https://api.telegram.org/bot{self.bot_token}/sendMessage"
        ok_count = 0
        errors: list[str] = []

        for cid in self.chat_ids:
            payload = {
                "chat_id": cid,
                "text": text,
                "parse_mode": "HTML",
                "disable_web_page_preview": True,
            }
            try:
                resp = requests.post(url, json=payload, timeout=8)
                if resp.ok:
                    ok_count += 1
                else:
                    err = f"chat {cid}: HTTP {resp.status_code}: {resp.text[:120]}"
                    logger.warning("Telegram send failed (%s)", err)
                    errors.append(err)
            except Exception as exc:
                err = f"chat {cid}: {exc}"
                logger.warning("Telegram send exception (%s)", err)
                errors.append(err)

        total = len(self.chat_ids)
        with self._lock:
            self.sent_count += ok_count
            self.failed_count += len(errors)
            if ok_count == total and total > 0:
                self.last_status = "ok"
                self.last_error = None
            elif ok_count > 0:
                self.last_status = "partial"
                self.last_error = "; ".join(errors)
            else:
                self.last_status = "error"
                self.last_error = "; ".join(errors) or "Send failed"

        if callback:
            if ok_count > 0:
                callback("sent")
            else:
                callback("failed")
        return ok_count, total

    def send_test_alert(self, symbol: str, mode: str) -> dict:
        """Send a synchronous test alert so the UI can report immediate feedback."""
        ts = time.strftime("%H:%M:%S")
        msg = (
            f"<b>NIFTY DOM Monitor — Test Alert</b>\n"
            f"Symbol: <code>{symbol}</code>\n"
            f"Mode: <b>{mode.upper()}</b>\n"
            f"Time: {ts}\n"
            f"Telegram notifications are connected."
        )
        if not self.is_configured:
            return {
                "ok": False,
                "status": "not_configured",
                "message": "TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not set in .env",
            }
        ok_count, total = self._send_sync(msg)
        with self._lock:
            return {
                "ok": ok_count > 0,
                "status": self.last_status,
                "message": (
                    f"Test alert sent to {ok_count}/{total} Telegram chats!"
                    if ok_count > 0
                    else (self.last_error or "Send failed")
                ),
            }
