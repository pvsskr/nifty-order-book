"""Flask + SSE server for the 3-column real-time NIFTY Order Book Ladder (FUT + CE + PE)."""

from __future__ import annotations

import argparse
import atexit
import json
import logging
import os
import queue
import signal
import sys
from pathlib import Path

from dotenv import load_dotenv, set_key
from flask import Flask, Response, jsonify, render_template, request, stream_with_context

from candles import clear_candle_cache, fetch_upstox_nifty_candles, generate_demo_candles
from feed_manager import FeedManager
from telegram_notifier import TelegramNotifier

BASE_DIR = Path(__file__).parent
load_dotenv(BASE_DIR / ".env")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("nifty-dom")

app = Flask(__name__)

notifier: TelegramNotifier | None = None
feed_manager: FeedManager | None = None


def init_services(demo: bool = False, depth_mode: str = "full_d30") -> None:
    global notifier, feed_manager
    upstox_token = os.getenv("UPSTOX_ACCESS_TOKEN", "")
    tg_token = os.getenv("TELEGRAM_BOT_TOKEN", "")
    tg_chat_id = os.getenv("TELEGRAM_CHAT_ID", "")
    fut_threshold = float(os.getenv("WALL_THRESHOLD_FUT", os.getenv("WALL_THRESHOLD_LOTS", "500")))
    opt_threshold = float(os.getenv("WALL_THRESHOLD_OPT", "1000"))
    wall_cooldown = float(os.getenv("WALL_COOLDOWN_SECONDS", "0"))

    notifier = TelegramNotifier(bot_token=tg_token, chat_id=tg_chat_id)
    feed_manager = FeedManager(
        access_token=upstox_token,
        notifier=notifier,
        initial_demo=demo,
        depth_mode=depth_mode,
        fut_wall_threshold=fut_threshold,
        opt_wall_threshold=opt_threshold,
        wall_cooldown_seconds=wall_cooldown,
    )
    feed_manager.start()


def _sse_pack(event: str, payload: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(payload)}\n\n"


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/health")
def api_health():
    return jsonify({"status": "ok"})


@app.route("/api/state")
def api_state():
    assert feed_manager is not None
    return jsonify(feed_manager.get_state())


@app.route("/api/strikes")
def api_strikes():
    assert feed_manager is not None
    return jsonify(
        {
            "spot_price": round(feed_manager.spot_price, 2),
            "atm_strike": feed_manager.atm_strike,
            "weekly_expiry_date": feed_manager.catalog.weekly_expiry_date,
            "strikes": feed_manager.get_available_strikes(),
            "manual_strike": feed_manager.manual_strike,
        }
    )


@app.route("/api/candles")
def api_candles():
    assert feed_manager is not None
    interval = str(request.args.get("interval", "5m")).strip().lower()
    if interval not in ("1m", "5m", "15m"):
        interval = "5m"

    source = "demo"
    candles = None
    # Use real Upstox V3 NIFTY 50 candles in Live mode (or if explicitly requested)
    if feed_manager.feed_mode == "live" or request.args.get("force_live") == "1":
        candles = fetch_upstox_nifty_candles(feed_manager.access_token, interval=interval)
        if candles:
            source = "upstox"

    if not candles:
        candles = generate_demo_candles(feed_manager.spot_price, interval=interval)
        source = "demo"

    return jsonify(
        {
            "symbol": "NSE_INDEX|Nifty 50",
            "interval": interval,
            "source": source,
            "candles": candles,
        }
    )


@app.route("/api/strike", methods=["POST"])
def api_set_strike():
    assert feed_manager is not None
    body = request.get_json(silent=True) or {}
    slot = str(body.get("slot", "")).upper()
    both = bool(body.get("both", False))
    auto = bool(body.get("auto", False))
    raw_strike = body.get("strike")

    strike_val = None
    if not auto and raw_strike is not None and raw_strike != "":
        try:
            strike_val = float(raw_strike)
        except (TypeError, ValueError):
            return jsonify({"error": "Invalid numeric strike"}), 400

    targets = ("CE", "PE") if both else (slot,)
    for t in targets:
        if t not in ("CE", "PE"):
            return jsonify({"error": "slot must be 'CE' or 'PE'"}), 400
        feed_manager.set_strike(t, strike=strike_val, auto=auto)
    return jsonify(feed_manager.get_state())


@app.route("/api/thresholds", methods=["POST"])
def api_set_thresholds():
    assert feed_manager is not None
    body = request.get_json(silent=True) or {}
    fut_val = body.get("fut")
    opt_val = body.get("opt")
    try:
        fut_num = float(fut_val) if fut_val is not None else None
        opt_num = float(opt_val) if opt_val is not None else None
    except (TypeError, ValueError):
        return jsonify({"error": "Thresholds must be numeric"}), 400

    if (fut_num is not None and fut_num <= 0) or (opt_num is not None and opt_num <= 0):
        return jsonify({"error": "Thresholds must be positive"}), 400

    return jsonify(feed_manager.set_thresholds(fut_threshold=fut_num, opt_threshold=opt_num))


@app.route("/api/demo/toggle", methods=["POST"])
def api_toggle_demo():
    assert feed_manager is not None
    body = request.get_json(silent=True) or {}
    target = body.get("demo")
    if target is not None and not isinstance(target, bool):
        return jsonify({"error": "'demo' must be boolean"}), 400
    return jsonify(feed_manager.toggle_demo(target_demo=target))


@app.route("/api/depth-mode", methods=["POST"])
def api_depth_mode():
    assert feed_manager is not None
    body = request.get_json(silent=True) or {}
    mode = str(body.get("mode", "")).strip()
    if mode not in ("full", "full_d30"):
        return jsonify({"error": "mode must be 'full' or 'full_d30'"}), 400
    return jsonify(feed_manager.set_depth_mode(mode))


def _mask_secret(value: str) -> str:
    v = (value or "").strip()
    if not v:
        return ""
    if len(v) <= 6:
        return "•" * len(v)
    return f"••••{v[-4:]}"


@app.route("/api/settings", methods=["GET"])
def api_get_settings():
    assert feed_manager is not None and notifier is not None
    up_tok = feed_manager.access_token or ""
    tg_tok = notifier.bot_token or ""
    return jsonify(
        {
            "has_upstox_token": bool(up_tok),
            "upstox_token_hint": _mask_secret(up_tok),
            "has_telegram_token": bool(tg_tok),
            "telegram_token_hint": _mask_secret(tg_tok),
            "telegram_chat_id": notifier.chat_id or "",
            "wall_cooldown_seconds": int(feed_manager.wall_cooldown_seconds),
            "default_lot_size": int(os.getenv("DEFAULT_NIFTY_LOT_SIZE", "65")),
        }
    )


@app.route("/api/settings", methods=["POST"])
def api_update_settings():
    global notifier
    assert feed_manager is not None and notifier is not None
    body = request.get_json(silent=True) or {}
    env_path = BASE_DIR / ".env"
    if not env_path.exists():
        env_path.write_text("", encoding="utf-8")

    updated_fields: list[str] = []
    upstox_changed = False

    # Update Upstox token only when user pastes a non-empty value (blank keeps existing)
    if "upstox_access_token" in body:
        new_up = str(body.get("upstox_access_token") or "").strip()
        if new_up:
            set_key(str(env_path), "UPSTOX_ACCESS_TOKEN", new_up, quote_mode="never")
            os.environ["UPSTOX_ACCESS_TOKEN"] = new_up
            feed_manager.access_token = new_up
            clear_candle_cache()
            updated_fields.append("Upstox token")
            upstox_changed = True

    # Update Telegram bot token (blank keeps existing)
    new_tg_tok = notifier.bot_token
    tg_changed = False
    if "telegram_bot_token" in body:
        candidate = str(body.get("telegram_bot_token") or "").strip()
        if candidate:
            set_key(str(env_path), "TELEGRAM_BOT_TOKEN", candidate, quote_mode="never")
            os.environ["TELEGRAM_BOT_TOKEN"] = candidate
            new_tg_tok = candidate
            updated_fields.append("Telegram bot token")
            tg_changed = True

    # Update Telegram chat IDs (supports single or comma-separated; allow clearing if user types empty explicitly)
    new_tg_chat = notifier.chat_id
    if "telegram_chat_id" in body:
        candidate_chat = str(body.get("telegram_chat_id") or "").strip()
        set_key(str(env_path), "TELEGRAM_CHAT_ID", candidate_chat, quote_mode="never")
        os.environ["TELEGRAM_CHAT_ID"] = candidate_chat
        new_tg_chat = candidate_chat
        updated_fields.append("Telegram chat ID")
        tg_changed = True

    if tg_changed:
        notifier = TelegramNotifier(bot_token=new_tg_tok, chat_id=new_tg_chat)
        feed_manager.notifier = notifier

    # Optional cooldown override (0 = continuous scan)
    if "wall_cooldown_seconds" in body and body.get("wall_cooldown_seconds") != "":
        try:
            cd_val = max(0, int(float(body["wall_cooldown_seconds"])))
            set_key(str(env_path), "WALL_COOLDOWN_SECONDS", str(cd_val), quote_mode="never")
            os.environ["WALL_COOLDOWN_SECONDS"] = str(cd_val)
            feed_manager.wall_cooldown_seconds = float(cd_val)
            feed_manager.wall_detector.cooldown_seconds = float(cd_val)
            updated_fields.append("Cooldown")
        except (TypeError, ValueError):
            return jsonify({"error": "Cooldown must be a number"}), 400

    # Optional default lot size override
    if "default_lot_size" in body and body.get("default_lot_size") != "":
        try:
            lot_val = max(1, int(float(body["default_lot_size"])))
            set_key(str(env_path), "DEFAULT_NIFTY_LOT_SIZE", str(lot_val), quote_mode="never")
            os.environ["DEFAULT_NIFTY_LOT_SIZE"] = str(lot_val)
            updated_fields.append("Default lot size")
        except (TypeError, ValueError):
            return jsonify({"error": "Lot size must be a positive integer"}), 400

    # Hot-reconnect live WebSocket if Upstox token changed while currently in Live mode
    if upstox_changed and feed_manager.feed_mode == "live":
        feed_manager._restart_worker()

    feed_manager._broadcast("meta", feed_manager.get_meta())

    return jsonify(
        {
            "ok": True,
            "updated": updated_fields,
            "message": (
                f"Saved to .env & applied ({', '.join(updated_fields)})"
                if updated_fields
                else "No changes to save"
            ),
            "meta": feed_manager.get_meta(),
            "settings": {
                "has_upstox_token": bool(feed_manager.access_token),
                "upstox_token_hint": _mask_secret(feed_manager.access_token),
                "has_telegram_token": bool(notifier.bot_token),
                "telegram_token_hint": _mask_secret(notifier.bot_token),
                "telegram_chat_id": notifier.chat_id,
                "wall_cooldown_seconds": int(feed_manager.wall_cooldown_seconds),
                "default_lot_size": int(os.getenv("DEFAULT_NIFTY_LOT_SIZE", "65")),
            },
        }
    )


@app.route("/api/telegram/test", methods=["POST"])
def api_telegram_test():
    assert notifier is not None and feed_manager is not None
    symbols = ", ".join(feed_manager.contracts[s].trading_symbol for s in ("FUT", "CE", "PE"))
    res = notifier.send_test_alert(symbol=symbols, mode=feed_manager.feed_mode)
    return jsonify(res), 200


@app.route("/stream")
def sse_stream():
    assert feed_manager is not None
    client_q = feed_manager.subscribe()

    @stream_with_context
    def event_generator():
        try:
            init_state = feed_manager.get_state()
            yield _sse_pack("init", init_state)
            while True:
                try:
                    msg = client_q.get(timeout=15.0)
                    yield _sse_pack(msg["event"], msg["data"])
                except queue.Empty:
                    yield ": keepalive\n\n"
        except GeneratorExit:
            pass
        finally:
            feed_manager.unsubscribe(client_q)

    return Response(
        event_generator(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="3-Column Real-Time NIFTY Order Book Ladder (FUT + CE + PE)"
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Replay realistic simulated FUT, CE, and PE order books and walls",
    )
    parser.add_argument(
        "--mode",
        choices=["full", "full_d30"],
        default="full_d30",
        help="Market depth mode: 'full' (5-level) or 'full_d30' (30-level, default)",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=5000, help="Bind port (default: 5000)")
    return parser.parse_args(argv)


def _shutdown(*_args):
    if feed_manager is not None:
        feed_manager.stop()


def main() -> None:
    args = parse_args(sys.argv[1:])
    init_services(demo=bool(args.demo), depth_mode=args.mode)
    atexit.register(_shutdown)

    def _sig_handler(_sig, _frame):
        _shutdown()
        sys.exit(0)

    signal.signal(signal.SIGINT, _sig_handler)

    logger.info(
        "Starting 3-Column NIFTY Order Book Ladder on http://%s:%d (demo=%s, mode=%s)",
        args.host,
        args.port,
        args.demo,
        args.mode,
    )
    app.run(host=args.host, port=args.port, debug=False, threaded=True, use_reloader=False)


if __name__ == "__main__":
    main()
