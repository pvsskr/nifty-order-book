# NIFTY 3-Ladder DOM & Telegram Alert Dashboard

Real-time dark-mode Depth of Market (DOM) dashboard displaying **3 live order book ladders side-by-side**:
- **Column 1: NIFTY Futures** (current-month contract)
- **Column 2: NIFTY Weekly ATM Call (CE)** (auto-tracks `round(Spot / 50) * 50`, or override manually)
- **Column 3: NIFTY Weekly ATM Put (PE)** (auto-tracks `round(Spot / 50) * 50`, or override manually)

Built with Python, Flask, Server-Sent Events (SSE), and `upstox-python-sdk` (`MarketDataStreamerV3`).

---

## Requirements

- **OS:** Windows 10 / 11
- **Python:** Python **3.10 or newer** (from https://www.python.org/downloads/)
  - During installation, **make sure to check "Add python.exe to PATH"**.
- **Internet connection** (to download packages, Upstox instrument list, live WebSocket feed, and send Telegram alerts)
- **Upstox API v3 Access Token** (required for **Live** mode; not needed for **Demo** mode)
- **Telegram Bot Token + Chat ID(s)** (optional; required only if you want Telegram alerts)

Python dependencies (installed automatically by `setup.bat`):
- `flask`
- `upstox-python-sdk`
- `python-dotenv`
- `requests`

---

## Quick Setup (Step-by-Step)

### 1. Extract the folder
Unzip this folder anywhere on your PC (for example, `C:\trading\nifty-orderbook-ladder`).

### 2. Run first-time setup
Double-click **`setup.bat`**.
This automatically:
1. Creates a fresh `venv\` virtual environment on your PC.
2. Installs all required packages from `requirements.txt`.
3. Creates a blank `.env` file from `.env.example`.

*(Manual alternative if you prefer PowerShell:)*
```powershell
python -m venv venv
venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env
```

### 3. Add your credentials in `.env`
Right-click **`.env`** → **Open with Notepad**, and fill in your own keys:

```env
# Upstox API v3 Access Token
UPSTOX_ACCESS_TOKEN=your_upstox_access_token

# Telegram Bot Alert Settings
TELEGRAM_BOT_TOKEN=your_bot_token_from_botfather
# Single chat ID or multiple comma-separated IDs:
TELEGRAM_CHAT_ID=123456789,987654321

# Optional Thresholds & Scan Settings
WALL_THRESHOLD_FUT=500
WALL_THRESHOLD_OPT=1000
WALL_COOLDOWN_SECONDS=0
DEFAULT_NIFTY_LOT_SIZE=65
```

> **Important for Telegram:** Open your bot in Telegram and tap **Start** at least once on every chat ID you add to `TELEGRAM_CHAT_ID`. Otherwise Telegram blocks the bot from sending the first message.

> **Important for Upstox:** Upstox standard access tokens expire daily and must be refreshed before market open (unless you use an extended token).

### 4. Start the Dashboard
- Double-click **`start.bat`** to choose:
  - `[1]` **Live Market Mode** (30-level `full_d30`, default)
  - `[2]` **Live Market Mode** (5-level `full`)
  - `[3]` **Demo Replay Mode** (simulated ticks & walls; **Telegram alerts muted**)
- Or double-click **`start_demo.bat`** to jump straight into Demo mode.
- The dashboard opens automatically at **http://127.0.0.1:5000**.

---

## Features & Controls

- **Auto-Resolution:** Downloads and caches Upstox's NSE master JSON (`.cache\NSE.json.gz`), subscribes to `NSE_INDEX|Nifty 50` in `ltpc` mode for live Spot, and auto-resolves current-month Futures + nearest weekly ATM CE/PE contracts (quantities divided by contract lot size, e.g. `65`).
- **Manual Strike Override:** Use the **Strike** dropdown above the `CE` or `PE` column anytime to monitor another strike without restarting. Click **`ATM`** to snap back to live ATM.
- **Separate Wall Thresholds:** Adjust **`FUT >`** (default `500` lots) and **`OPT >`** (default `1000` lots, with `500` / `1k` / `1.5k` quick presets) directly in the top bar.
- **Buy vs. Sell Wall Clarity:** Resting big walls show a glowing yellow border labeled **`BUY WALL`** (green) or **`SELL WALL`** (red) in the ladder, header pills, bottom **Active Walls Now** panel, and **Telegram Wall Alerts** feed.
- **Live-Only Continuous Telegram Alerts:** Demo mode never sends alerts to Telegram. In Live mode, walls are scanned continuously (`WALL_COOLDOWN_SECONDS=0`) and alerts are sent to all comma-separated `TELEGRAM_CHAT_ID`s whenever a wall appears, gets absorbed, or gets pulled.
- **Mode Switches:** Use the top-bar **`LIVE | DEMO`** and **`5L full | 30L d30`** buttons anytime. Click **`Test TG`** to verify Telegram delivery.
- **Settings (`⚙ Settings`):** Switch between **Dark Theme** and **Light Theme** (saved automatically, including chart colors), and update your **Upstox Access Token**, **Telegram Bot Token**, **Telegram Chat ID(s)**, alert cooldown, and default lot size right inside the browser — saved straight to `.env` and applied live without restarting!
- **Big NIFTY 50 Spot & Chart:** Prominent live Spot readout in the top bar plus a TradingView Lightweight Charts candlestick panel (`1m | 5m | 15m` real Upstox V3 candles in Live mode, demo candles in Demo mode) with a **Hide/Show Chart** toggle and `↗ TradingView` link.

---

## Troubleshooting

- **Dashboard doesn't open or `setup.bat` says Python not found:** Reinstall Python 3.10+ and check **"Add python.exe to PATH"**.
- **Live mode shows error / unauthorized:** Verify your `UPSTOX_ACCESS_TOKEN` is fresh and valid in `.env`, then restart `start.bat`.
- **Telegram alert fails for one account:** Confirm that account has tapped **Start** on your bot in Telegram, and double-check the numeric chat ID.
- **Two people running at once:** Each laptop should use its own Upstox access token to avoid hitting Upstox's concurrent WebSocket connection limit.
- **Keep `.env` private:** Never share your filled `.env` file publicly.
