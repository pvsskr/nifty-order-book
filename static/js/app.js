(() => {
  "use strict";

  const SLOTS = ["FUT", "CE", "PE"];

  const topEl = {
    statusPill: document.getElementById("status-pill"),
    statusLabel: document.getElementById("status-label"),
    statusBanner: document.getElementById("status-banner"),
    statusBannerText: document.getElementById("status-banner-text"),
    spotHero: document.getElementById("spot-hero"),
    spotPrice: document.getElementById("spot-price"),
    spotArrow: document.getElementById("spot-arrow"),
    atmStrike: document.getElementById("atm-strike"),
    weeklyExpiry: document.getElementById("weekly-expiry"),
    kpiTps: document.getElementById("kpi-tps"),

    chartPanel: document.getElementById("chart-panel"),
    chartContainer: document.getElementById("nifty-chart"),
    chartLivePrice: document.getElementById("chart-live-price"),
    chartSourcePill: document.getElementById("chart-source-pill"),
    btnChartToggle: document.getElementById("btn-chart-toggle"),
    tfBtns: Array.from(document.querySelectorAll(".tf-btn")),

    inputThrFut: document.getElementById("input-thr-fut"),
    inputThrOpt: document.getElementById("input-thr-opt"),
    presetBtns: Array.from(document.querySelectorAll(".preset-btn")),

    btnModeFull: document.getElementById("btn-mode-full"),
    btnModeD30: document.getElementById("btn-mode-d30"),
    btnFeedLive: document.getElementById("btn-feed-live"),
    btnFeedDemo: document.getElementById("btn-feed-demo"),
    btnCenterAll: document.getElementById("btn-center-all"),
    btnTelegramTest: document.getElementById("btn-telegram-test"),
    btnSettings: document.getElementById("btn-settings"),
    tgDot: document.getElementById("tg-dot"),
    tgStatusText: document.getElementById("tg-status-text"),

    settingsBackdrop: document.getElementById("settings-backdrop"),
    btnSettingsClose: document.getElementById("btn-settings-close"),
    btnSettingsCancel: document.getElementById("btn-settings-cancel"),
    btnSettingsSave: document.getElementById("btn-settings-save"),
    btnThemeDark: document.getElementById("btn-theme-dark"),
    btnThemeLight: document.getElementById("btn-theme-light"),
    setUpstoxToken: document.getElementById("set-upstox-token"),
    hintUpstoxToken: document.getElementById("hint-upstox-token"),
    setTgToken: document.getElementById("set-tg-token"),
    hintTgToken: document.getElementById("hint-tg-token"),
    setTgChatId: document.getElementById("set-tg-chat-id"),
    setCooldown: document.getElementById("set-cooldown"),
    setLotSize: document.getElementById("set-lot-size"),

    alertsBadge: document.getElementById("alerts-badge"),
    alertsFeed: document.getElementById("alerts-feed"),
    cooldownsBadge: document.getElementById("cooldowns-badge"),
    cooldownsList: document.getElementById("cooldowns-list"),
    toast: document.getElementById("toast"),
  };

  const slotEl = {};
  for (const s of SLOTS) {
    slotEl[s] = {
      sym: document.getElementById(`sym-${s}`),
      key: document.getElementById(`key-${s}`),
      lot: document.getElementById(`lot-${s}`),
      thrLabel: document.getElementById(`thr-label-${s}`),
      wallsPill: document.getElementById(`walls-pill-${s}`),
      bidTot: document.getElementById(`bid-tot-${s}`),
      askTot: document.getElementById(`ask-tot-${s}`),
      sprd: document.getElementById(`sprd-${s}`),
      imbBid: document.getElementById(`imb-bid-${s}`),
      imbAsk: document.getElementById(`imb-ask-${s}`),
      scroll: document.getElementById(`scroll-${s}`),
      asks: document.getElementById(`asks-${s}`),
      bids: document.getElementById(`bids-${s}`),
      ltpBox: document.getElementById(`ltp-box-${s}`),
      ltpPrice: document.getElementById(`ltp-price-${s}`),
      ltpArrow: document.getElementById(`ltp-arrow-${s}`),
      ltpChg: document.getElementById(`ltp-chg-${s}`),
      ltpTs: document.getElementById(`ltp-ts-${s}`),
      strikeSelect: document.getElementById(`strike-select-${s}`),
      strikeAuto: document.getElementById(`strike-auto-${s}`),
    };
  }

  let state = {
    meta: null,
    alerts: [],
    centered: { FUT: false, CE: false, PE: false },
    lastStrikeListSig: "",
    prevSpot: 0,
    chartInterval: "5m",
    chartCollapsed: false,
    lastFeedMode: null,
    currentCandle: null,
  };
  let toastTimer = null;

  // TradingView Lightweight Charts (NIFTY 50 1m/5m/15m)
  let tvChart = null;
  let candleSeries = null;
  const IST_OFFSET_SEC = 5 * 3600 + 30 * 60;
  const TF_SECONDS = { "1m": 60, "5m": 300, "15m": 900 };

  function getChartThemeOptions(theme) {
    if (theme === "light") {
      return {
        layout: {
          background: { type: "solid", color: "#f8fafc" },
          textColor: "#334155",
        },
        grid: {
          vertLines: { color: "rgba(148, 163, 184, 0.35)" },
          horzLines: { color: "rgba(148, 163, 184, 0.35)" },
        },
        rightPriceScale: { borderColor: "#cbd5e1" },
        timeScale: { borderColor: "#cbd5e1" },
      };
    }
    return {
      layout: {
        background: { type: "solid", color: "#0a101b" },
        textColor: "#93a4be",
      },
      grid: {
        vertLines: { color: "rgba(31, 43, 66, 0.55)" },
        horzLines: { color: "rgba(31, 43, 66, 0.55)" },
      },
      rightPriceScale: { borderColor: "#1f2b42" },
      timeScale: { borderColor: "#1f2b42" },
    };
  }

  function applyTheme(theme) {
    const t = theme === "light" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", t);
    try {
      localStorage.setItem("nifty_dom_theme", t);
    } catch (_e) {}
    if (topEl.btnThemeDark) topEl.btnThemeDark.classList.toggle("active", t === "dark");
    if (topEl.btnThemeLight) topEl.btnThemeLight.classList.toggle("active", t === "light");
    if (tvChart) {
      tvChart.applyOptions(getChartThemeOptions(t));
    }
  }

  function initChart() {
    if (!topEl.chartContainer || !window.LightweightCharts) return;
    const savedTheme = (localStorage.getItem("nifty_dom_theme") === "light") ? "light" : "dark";
    const themeOpts = getChartThemeOptions(savedTheme);
    tvChart = window.LightweightCharts.createChart(topEl.chartContainer, {
      layout: {
        ...themeOpts.layout,
        fontFamily: "JetBrains Mono, monospace",
        fontSize: 11,
      },
      grid: themeOpts.grid,
      crosshair: {
        mode: window.LightweightCharts.CrosshairMode.Normal,
      },
      rightPriceScale: {
        ...themeOpts.rightPriceScale,
        scaleMargins: { top: 0.12, bottom: 0.1 },
      },
      timeScale: {
        ...themeOpts.timeScale,
        timeVisible: true,
        secondsVisible: false,
      },
      width: topEl.chartContainer.clientWidth || 1200,
      height: 215,
    });

    candleSeries = tvChart.addCandlestickSeries({
      upColor: "#00d97e",
      downColor: "#ff4d5e",
      borderUpColor: "#00d97e",
      borderDownColor: "#ff4d5e",
      wickUpColor: "#38ec9d",
      wickDownColor: "#ff7a87",
    });

    const resizeObs = new ResizeObserver(() => {
      if (tvChart && topEl.chartContainer && !state.chartCollapsed) {
        tvChart.applyOptions({ width: topEl.chartContainer.clientWidth });
      }
    });
    resizeObs.observe(topEl.chartContainer);
  }

  async function loadCandles(interval = state.chartInterval) {
    state.chartInterval = interval;
    for (const btn of topEl.tfBtns) {
      btn.classList.toggle("active", btn.dataset.tf === interval);
    }
    if (!candleSeries) return;
    try {
      const resp = await fetch(`/api/candles?interval=${encodeURIComponent(interval)}`);
      const data = await resp.json();
      const candles = data.candles || [];
      if (candles.length) {
        candleSeries.setData(candles);
        state.currentCandle = { ...candles[candles.length - 1] };
        tvChart.timeScale().fitContent();
      }
      const isUpstox = data.source === "upstox";
      topEl.chartSourcePill.textContent = isUpstox ? "UPSTOX LIVE" : "DEMO";
      topEl.chartSourcePill.classList.toggle("upstox", isUpstox);
    } catch (err) {
      console.warn("Candle load failed:", err);
    }
  }

  function updateSpotDisplay(spot) {
    if (!(spot > 0)) return;
    topEl.spotPrice.textContent = fmtPrice(spot);
    if (topEl.chartLivePrice) topEl.chartLivePrice.textContent = fmtPrice(spot);

    if (state.prevSpot > 0) {
      if (spot > state.prevSpot) {
        topEl.spotArrow.textContent = "▲";
        topEl.spotArrow.className = "spot-hero-arrow up";
        topEl.spotHero.classList.add("dir-up");
        topEl.spotHero.classList.remove("dir-down");
      } else if (spot < state.prevSpot) {
        topEl.spotArrow.textContent = "▼";
        topEl.spotArrow.className = "spot-hero-arrow down";
        topEl.spotHero.classList.add("dir-down");
        topEl.spotHero.classList.remove("dir-up");
      }
    }
    state.prevSpot = spot;

    // Update live forming candle on chart
    if (candleSeries && state.currentCandle) {
      const step = TF_SECONDS[state.chartInterval] || 300;
      const nowIst = Math.floor(Date.now() / 1000) + IST_OFFSET_SEC;
      const barTime = Math.floor(nowIst / step) * step;

      if (barTime > state.currentCandle.time) {
        state.currentCandle = {
          time: barTime,
          open: spot,
          high: spot,
          low: spot,
          close: spot,
        };
      } else {
        state.currentCandle.close = spot;
        state.currentCandle.high = Math.max(state.currentCandle.high, spot);
        state.currentCandle.low = Math.min(state.currentCandle.low, spot);
      }
      try {
        candleSeries.update(state.currentCandle);
      } catch (_e) {
        // Ignore out-of-order bar timestamps when historical close precedes clock
      }
    }
  }

  function fmtPrice(num) {
    return Number(num || 0).toLocaleString("en-IN", {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    });
  }

  function fmtLots(num) {
    const val = Number(num || 0);
    return Number.isInteger(val) ? val.toLocaleString("en-IN") : val.toFixed(1);
  }

  function fmtStrike(num) {
    return Math.round(Number(num || 0)).toString();
  }

  function showToast(msg, kind = "ok") {
    topEl.toast.textContent = msg;
    topEl.toast.className = `toast ${kind}`;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => topEl.toast.classList.add("hidden"), 3000);
  }

  function updateTelegramUI(tg) {
    if (!tg) return;
    if (!tg.configured) {
      topEl.tgDot.className = "tg-dot off";
      topEl.tgStatusText.textContent = "Log-only (add keys to .env)";
    } else if (tg.status === "error") {
      topEl.tgDot.className = "tg-dot err";
      topEl.tgStatusText.textContent = `Error (${tg.failed_count} failed)`;
    } else {
      topEl.tgDot.className = "tg-dot on";
      topEl.tgStatusText.textContent = `Connected (${tg.sent_count} sent)`;
    }
  }

  function populateStrikeDropdowns(meta) {
    const strikes = meta.available_strikes || [];
    const atm = meta.atm_strike;
    const manual = meta.manual_strike || {};
    const contracts = meta.contracts || {};
    const sig = `${strikes.join(",")}|${atm}|${manual.CE}|${manual.PE}`;
    if (sig === state.lastStrikeListSig) return;
    state.lastStrikeListSig = sig;

    for (const s of ["CE", "PE"]) {
      const sel = slotEl[s].strikeSelect;
      const autoBtn = slotEl[s].strikeAuto;
      if (!sel) continue;

      const activeStrike = Number((contracts[s] && contracts[s].strike_price) || atm || 0);
      const isAuto = manual[s] === null || manual[s] === undefined;
      autoBtn.classList.toggle("active", isAuto);

      const frag = document.createDocumentFragment();
      for (const st of strikes) {
        const opt = document.createElement("option");
        opt.value = String(st);
        const isAtm = Math.abs(st - atm) < 0.01;
        opt.textContent = isAtm ? `${fmtStrike(st)} (ATM)` : fmtStrike(st);
        if (Math.abs(st - activeStrike) < 0.01) opt.selected = true;
        frag.appendChild(opt);
      }
      sel.replaceChildren(frag);
    }
  }

  function renderMeta(meta) {
    if (!meta) return;
    state.meta = meta;

    const status = meta.connection_status || "connecting";
    topEl.statusPill.className = `status-pill status-${status}`;
    const labelMap = {
      demo: "DEMO REPLAY",
      live: "LIVE WS",
      connecting: "CONNECTING",
      reconnecting: "RECONNECTING",
      error: "ERROR",
    };
    topEl.statusLabel.textContent = labelMap[status] || status.toUpperCase();

    if (status === "error" && meta.status_message) {
      topEl.statusBannerText.textContent = meta.status_message;
      topEl.statusBanner.classList.remove("hidden");
    } else {
      topEl.statusBanner.classList.add("hidden");
    }

    if (meta.spot_price > 0) updateSpotDisplay(meta.spot_price);
    if (meta.atm_strike > 0) topEl.atmStrike.textContent = fmtStrike(meta.atm_strike);
    if (meta.weekly_expiry_date) topEl.weeklyExpiry.textContent = meta.weekly_expiry_date;

    if (state.lastFeedMode !== null && state.lastFeedMode !== meta.feed_mode) {
      loadCandles(state.chartInterval);
    }
    state.lastFeedMode = meta.feed_mode;

    const isDemo = meta.feed_mode === "demo";
    topEl.btnFeedLive.classList.toggle("active", !isDemo);
    topEl.btnFeedDemo.classList.toggle("active", isDemo);
    topEl.btnModeFull.classList.toggle("active", meta.depth_mode === "full");
    topEl.btnModeD30.classList.toggle("active", meta.depth_mode === "full_d30");

    // Threshold inputs & presets
    const thr = meta.thresholds || {};
    if (document.activeElement !== topEl.inputThrFut && thr.FUT) {
      topEl.inputThrFut.value = Math.round(thr.FUT);
    }
    if (document.activeElement !== topEl.inputThrOpt && thr.CE) {
      topEl.inputThrOpt.value = Math.round(thr.CE);
    }
    for (const btn of topEl.presetBtns) {
      btn.classList.toggle("active", Number(btn.dataset.opt) === Number(thr.CE));
    }

    // Per-column metadata
    const contracts = meta.contracts || {};
    for (const s of SLOTS) {
      const c = contracts[s];
      if (!c) continue;
      slotEl[s].sym.textContent = c.trading_symbol;
      if (slotEl[s].key) slotEl[s].key.textContent = c.instrument_key;
      slotEl[s].lot.textContent = c.lot_size || 65;
      slotEl[s].thrLabel.textContent = Math.round(thr[s] || (s === "FUT" ? 500 : 1000));
    }

    populateStrikeDropdowns(meta);
    updateTelegramUI(meta.telegram);
  }

  function buildDomRow(row, side, maxLots) {
    const isAsk = side === "ask";
    const pct = Math.max(2, Math.min(100, (Number(row.lots || 0) / Math.max(1, maxLots)) * 100));
    const isWall = Boolean(row.is_wall);

    const div = document.createElement("div");
    div.className = `dom-row ${isAsk ? "ask-row" : "bid-row"}${isWall ? " wall-row" : ""}`;
    div.title = `Raw Qty: ${Math.round(row.raw_qty || 0).toLocaleString("en-IN")}`;

    const priceCell = document.createElement("div");
    priceCell.className = "dom-cell col-price mono";
    priceCell.textContent = fmtPrice(row.price);
    div.appendChild(priceCell);

    const lotsCell = document.createElement("div");
    lotsCell.className = "dom-cell col-lots mono";
    const wallBadge = isWall
      ? `<span class="wall-pill ${isAsk ? "sell-wall" : "buy-wall"}">${isAsk ? "SELL WALL" : "BUY WALL"}</span>`
      : "";
    lotsCell.innerHTML = `<span>${fmtLots(row.lots)}</span>${wallBadge}`;
    div.appendChild(lotsCell);

    const barCell = document.createElement("div");
    barCell.className = "dom-cell col-bar";
    const track = document.createElement("div");
    track.className = "dom-bar-track";
    const fill = document.createElement("div");
    fill.className = "dom-bar-fill";
    fill.style.width = `${pct.toFixed(1)}%`;
    track.appendChild(fill);
    barCell.appendChild(track);
    div.appendChild(barCell);

    return div;
  }

  function centerSlot(slot, smooth = false) {
    const container = slotEl[slot].scroll;
    const box = slotEl[slot].ltpBox;
    if (!container || !box) return;
    const cRect = container.getBoundingClientRect();
    const bRect = box.getBoundingClientRect();
    const targetTop =
      container.scrollTop + (bRect.top - cRect.top) - container.clientHeight / 2 + bRect.height / 2;
    container.scrollTo({ top: Math.max(0, targetTop), behavior: smooth ? "smooth" : "auto" });
  }

  function centerAll(smooth = false) {
    for (const s of SLOTS) centerSlot(s, smooth);
  }

  function renderSlotSnapshot(slot, snap) {
    const ui = slotEl[slot];
    if (!snap || !ui) return;

    ui.sym.textContent = snap.symbol;
    ui.lot.textContent = snap.lot_size || 65;
    ui.thrLabel.textContent = Math.round(snap.wall_threshold || (slot === "FUT" ? 500 : 1000));
    ui.sprd.textContent = Number(snap.spread || 0).toFixed(2);

    const bidTot = Number(snap.total_bid_lots || 0);
    const askTot = Number(snap.total_ask_lots || 0);
    ui.bidTot.textContent = fmtLots(bidTot);
    ui.askTot.textContent = fmtLots(askTot);
    const sum = bidTot + askTot;
    const bidPct = sum > 0 ? (bidTot / sum) * 100 : 50;
    ui.imbBid.style.width = `${bidPct.toFixed(1)}%`;
    ui.imbAsk.style.width = `${(100 - bidPct).toFixed(1)}%`;

    const activeWalls = snap.active_walls || [];
    const buyWalls = activeWalls.filter((w) => w.side === "BID").length;
    const sellWalls = activeWalls.filter((w) => w.side === "ASK").length;
    if (activeWalls.length > 0) {
      if (buyWalls > 0 && sellWalls === 0) {
        ui.wallsPill.textContent = `${buyWalls} BUY WALL${buyWalls > 1 ? "S" : ""}`;
        ui.wallsPill.className = "wall-count-pill buy";
      } else if (sellWalls > 0 && buyWalls === 0) {
        ui.wallsPill.textContent = `${sellWalls} SELL WALL${sellWalls > 1 ? "S" : ""}`;
        ui.wallsPill.className = "wall-count-pill sell";
      } else {
        ui.wallsPill.textContent = `${buyWalls}B · ${sellWalls}S WALLS`;
        ui.wallsPill.className = "wall-count-pill mixed";
      }
    } else {
      ui.wallsPill.className = "wall-count-pill hidden";
    }

    ui.ltpPrice.textContent = fmtPrice(snap.ltp);
    const chg = Number(snap.day_change || 0);
    const sign = chg > 0 ? "+" : "";
    ui.ltpChg.textContent = snap.close_price > 0 ? `${sign}${chg.toFixed(2)}` : "—";
    ui.ltpTs.textContent = snap.timestamp || "—";
    if (snap.ltp_direction === "up") {
      ui.ltpArrow.textContent = "▲";
      ui.ltpArrow.className = "ltp-arrow up";
    } else if (snap.ltp_direction === "down") {
      ui.ltpArrow.textContent = "▼";
      ui.ltpArrow.className = "ltp-arrow down";
    } else {
      ui.ltpArrow.textContent = "•";
      ui.ltpArrow.className = "ltp-arrow";
    }

    const maxLots = Number(snap.max_lots || 1);
    const asksDesc = [...(snap.asks || [])].sort((a, b) => b.price - a.price);
    const asksFrag = document.createDocumentFragment();
    for (const row of asksDesc) asksFrag.appendChild(buildDomRow(row, "ask", maxLots));
    ui.asks.replaceChildren(asksFrag);

    const bidsDesc = [...(snap.bids || [])].sort((a, b) => b.price - a.price);
    const bidsFrag = document.createDocumentFragment();
    for (const row of bidsDesc) bidsFrag.appendChild(buildDomRow(row, "bid", maxLots));
    ui.bids.replaceChildren(bidsFrag);

    if (!state.centered[slot] && (asksDesc.length || bidsDesc.length)) {
      state.centered[slot] = true;
      requestAnimationFrame(() => centerSlot(slot, false));
    }
  }

  function renderBundle(payload) {
    if (!payload) return;
    if (payload.spot_price > 0) updateSpotDisplay(payload.spot_price);
    if (payload.atm_strike > 0) topEl.atmStrike.textContent = fmtStrike(payload.atm_strike);
    if (typeof payload.ticks_per_sec === "number") {
      topEl.kpiTps.textContent = payload.ticks_per_sec.toFixed(1);
    }

    const slots = payload.slots || {};
    const allActiveWalls = [];
    for (const s of SLOTS) {
      if (slots[s]) {
        renderSlotSnapshot(s, slots[s]);
        for (const w of slots[s].active_walls || []) allActiveWalls.push(w);
      }
    }
    renderActiveWallsNow(allActiveWalls);
    if (payload.telegram) updateTelegramUI(payload.telegram);
  }

  function renderActiveWallsNow(walls) {
    topEl.cooldownsBadge.textContent = String(walls.length);
    if (!walls.length) {
      topEl.cooldownsList.innerHTML = '<div class="empty-state">No active walls above threshold</div>';
      return;
    }
    const frag = document.createDocumentFragment();
    for (const w of walls.slice(0, 18)) {
      const chip = document.createElement("div");
      chip.className = "cooldown-chip mono";
      const isBid = w.side === "BID";
      const sideCls = isBid ? "txt-green" : "txt-red";
      const sideWord = isBid ? "BUY WALL" : "SELL WALL";
      const slotCls = `slot-badge slot-${(w.slot || "fut").toLowerCase()}`;
      chip.innerHTML = `
        <span><span class="${slotCls}">${w.slot}</span> <span class="${sideCls}"><strong>${sideWord}</strong></span> @ ${fmtPrice(w.price)}</span>
        <span class="txt-yellow"><strong>${fmtLots(w.lots)}L</strong></span>
      `;
      frag.appendChild(chip);
    }
    topEl.cooldownsList.replaceChildren(frag);
  }

  function renderAlerts() {
    topEl.alertsBadge.textContent = String(state.alerts.length);
    if (!state.alerts.length) {
      topEl.alertsFeed.innerHTML = '<div class="empty-state">Waiting for wall events across FUT, CE &amp; PE...</div>';
      return;
    }
    const frag = document.createDocumentFragment();
    for (const a of state.alerts.slice(0, 24)) {
      const item = document.createElement("div");
      const isBid = a.side === "BID";
      const evClass = `event-${(a.event || "appeared").toLowerCase()} ${isBid ? "side-bid" : "side-ask"}`;
      item.className = `alert-item ${evClass}`;
      const sideCls = isBid ? "txt-green" : "txt-red";
      const sidePillCls = isBid ? "buy" : "sell";
      const sideText = isBid ? "BUY WALL (BID)" : "SELL WALL (ASK)";
      const slotKey = (a.slot || "FUT").toLowerCase();
      const evSuffix = a.event === "APPEARED" ? "" : ` · ${a.event}`;
      const sizeText =
        a.event === "APPEARED"
          ? `<strong>${fmtLots(a.lots)} lots</strong> resting`
          : `Peak <strong>${fmtLots(a.prev_lots)}</strong> → <strong>${fmtLots(a.lots)} lots</strong>`;
      const tgStatus = a.telegram_status || "pending";
      const tgLabel =
        tgStatus === "log_only"
          ? "LOG"
          : tgStatus === "demo_muted"
          ? "DEMO ONLY"
          : tgStatus.toUpperCase();

      item.innerHTML = `
        <div class="alert-top">
          <span class="alert-title ${sideCls}"><span class="slot-badge slot-${slotKey}">${a.slot}</span> <span class="side-pill ${sidePillCls}">${sideText}</span>${evSuffix}</span>
          <span class="alert-time mono">${a.timestamp}</span>
        </div>
        <div class="alert-body mono"><strong>${a.symbol}</strong> · ${fmtPrice(a.price)} · ${sizeText}</div>
        <div class="alert-footer mono">
          <span>LTP ${fmtPrice(a.ltp)} · &gt;${a.threshold_lots || 500}L</span>
          <span class="tg-pill ${tgStatus}">${tgLabel}</span>
        </div>
      `;
      frag.appendChild(item);
    }
    topEl.alertsFeed.replaceChildren(frag);
  }

  async function postJson(url, body) {
    const resp = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
    return resp.json();
  }

  // Event Handlers
  for (const s of ["CE", "PE"]) {
    slotEl[s].strikeSelect.addEventListener("change", async (e) => {
      const strike = Number(e.target.value);
      try {
        const next = await postJson("/api/strike", { slot: s, strike });
        state.centered[s] = false;
        state.lastStrikeListSig = "";
        if (next.meta) renderMeta(next.meta);
        showToast(`${s} overridden to strike ${fmtStrike(strike)}`, "ok");
      } catch (err) {
        showToast(`Strike change failed: ${err.message}`, "err");
      }
    });

    slotEl[s].strikeAuto.addEventListener("click", async () => {
      try {
        const next = await postJson("/api/strike", { slot: s, auto: true });
        state.centered[s] = false;
        state.lastStrikeListSig = "";
        if (next.meta) renderMeta(next.meta);
        showToast(`${s} switched back to Auto ATM`, "ok");
      } catch (err) {
        showToast(`Auto ATM failed: ${err.message}`, "err");
      }
    });
  }

  async function applyThresholds(futVal, optVal) {
    try {
      const payload = {};
      if (futVal !== undefined) payload.fut = Number(futVal);
      if (optVal !== undefined) payload.opt = Number(optVal);
      const next = await postJson("/api/thresholds", payload);
      if (next.meta) renderMeta(next.meta);
      renderBundle({ slots: next.slots, cooldowns: next.cooldowns });
      showToast(`Thresholds updated (FUT >${next.meta.thresholds.FUT}L, OPT >${next.meta.thresholds.CE}L)`, "ok");
    } catch (err) {
      showToast(`Threshold error: ${err.message}`, "err");
    }
  }

  topEl.inputThrFut.addEventListener("change", () => applyThresholds(topEl.inputThrFut.value, undefined));
  topEl.inputThrOpt.addEventListener("change", () => applyThresholds(undefined, topEl.inputThrOpt.value));
  for (const btn of topEl.presetBtns) {
    btn.addEventListener("click", () => {
      const val = Number(btn.dataset.opt);
      topEl.inputThrOpt.value = val;
      applyThresholds(undefined, val);
    });
  }

  async function switchFeedMode(wantDemo) {
    try {
      const next = await postJson("/api/demo/toggle", { demo: wantDemo });
      state.centered = { FUT: false, CE: false, PE: false };
      state.lastStrikeListSig = "";
      if (next.meta) renderMeta(next.meta);
      renderBundle({ slots: next.slots, cooldowns: next.cooldowns });
      state.alerts = next.alerts || state.alerts;
      renderAlerts();
      showToast(
        next.meta.feed_mode === "demo"
          ? "Switched to DEMO replay (Telegram muted)"
          : "Switched to LIVE Upstox WS (Telegram active)",
        "ok"
      );
    } catch (err) {
      showToast(`Switch failed: ${err.message}`, "err");
    }
  }

  topEl.btnFeedLive.addEventListener("click", () => switchFeedMode(false));
  topEl.btnFeedDemo.addEventListener("click", () => switchFeedMode(true));

  async function switchDepth(mode) {
    try {
      const next = await postJson("/api/depth-mode", { mode });
      state.centered = { FUT: false, CE: false, PE: false };
      if (next.meta) renderMeta(next.meta);
      renderBundle({ slots: next.slots, cooldowns: next.cooldowns });
      showToast(`Depth set to ${mode === "full" ? "5-level (full)" : "30-level (full_d30)"}`, "ok");
    } catch (err) {
      showToast(`Depth switch failed: ${err.message}`, "err");
    }
  }

  topEl.btnModeFull.addEventListener("click", () => switchDepth("full"));
  topEl.btnModeD30.addEventListener("click", () => switchDepth("full_d30"));
  topEl.btnCenterAll.addEventListener("click", () => centerAll(true));

  topEl.btnTelegramTest.addEventListener("click", async () => {
    topEl.btnTelegramTest.disabled = true;
    try {
      const res = await postJson("/api/telegram/test");
      showToast(res.message || (res.ok ? "Test sent!" : "Send failed"), res.ok ? "ok" : "warn");
    } catch (err) {
      showToast(`Request failed: ${err.message}`, "err");
    } finally {
      topEl.btnTelegramTest.disabled = false;
    }
  });

  // SSE Stream
  function connectStream() {
    const es = new EventSource("/stream");

    es.addEventListener("init", (evt) => {
      const payload = JSON.parse(evt.data);
      if (payload.meta) renderMeta(payload.meta);
      state.alerts = payload.alerts || [];
      renderAlerts();
      renderBundle({
        slots: payload.slots,
        cooldowns: payload.cooldowns,
        spot_price: payload.meta && payload.meta.spot_price,
        atm_strike: payload.meta && payload.meta.atm_strike,
        telegram: payload.telegram,
      });
    });

    es.addEventListener("meta", (evt) => renderMeta(JSON.parse(evt.data)));
    es.addEventListener("depth", (evt) => renderBundle(JSON.parse(evt.data)));

    es.addEventListener("alert", (evt) => {
      state.alerts.unshift(JSON.parse(evt.data));
      if (state.alerts.length > 60) state.alerts.pop();
      renderAlerts();
    });

    es.addEventListener("alert_status", (evt) => {
      const upd = JSON.parse(evt.data);
      const target = state.alerts.find((a) => a.id === upd.id);
      if (target) {
        target.telegram_status = upd.telegram_status;
        renderAlerts();
      }
    });

    es.onerror = () => {
      topEl.statusPill.className = "status-pill status-reconnecting";
      topEl.statusLabel.textContent = "SSE RETRYING";
    };
  }

  for (const btn of topEl.tfBtns) {
    btn.addEventListener("click", () => loadCandles(btn.dataset.tf));
  }

  topEl.btnChartToggle.addEventListener("click", () => {
    state.chartCollapsed = !state.chartCollapsed;
    topEl.chartPanel.classList.toggle("collapsed", state.chartCollapsed);
    topEl.btnChartToggle.textContent = state.chartCollapsed ? "Show Chart" : "Hide Chart";
    if (!state.chartCollapsed && tvChart && topEl.chartContainer) {
      requestAnimationFrame(() => tvChart.applyOptions({ width: topEl.chartContainer.clientWidth }));
    }
  });

  // Settings Modal handlers
  function updateSettingsHints(cfg) {
    if (!cfg) return;
    if (cfg.has_upstox_token) {
      topEl.hintUpstoxToken.textContent = `Saved (${cfg.upstox_token_hint})`;
      topEl.hintUpstoxToken.className = "setting-hint mono ok";
    } else {
      topEl.hintUpstoxToken.textContent = "Not set";
      topEl.hintUpstoxToken.className = "setting-hint mono";
    }
    if (cfg.has_telegram_token) {
      topEl.hintTgToken.textContent = `Saved (${cfg.telegram_token_hint})`;
      topEl.hintTgToken.className = "setting-hint mono ok";
    } else {
      topEl.hintTgToken.textContent = "Not set";
      topEl.hintTgToken.className = "setting-hint mono";
    }
    topEl.setTgChatId.value = cfg.telegram_chat_id || "";
    topEl.setCooldown.value = cfg.wall_cooldown_seconds ?? 0;
    topEl.setLotSize.value = cfg.default_lot_size ?? 65;
  }

  async function openSettings() {
    topEl.setUpstoxToken.value = "";
    topEl.setTgToken.value = "";
    topEl.settingsBackdrop.classList.remove("hidden");
    try {
      const resp = await fetch("/api/settings");
      const cfg = await resp.json();
      updateSettingsHints(cfg);
    } catch (err) {
      showToast(`Failed to load settings: ${err.message}`, "err");
    }
  }

  function closeSettings() {
    topEl.settingsBackdrop.classList.add("hidden");
  }

  topEl.btnSettings.addEventListener("click", openSettings);
  topEl.btnSettingsClose.addEventListener("click", closeSettings);
  topEl.btnSettingsCancel.addEventListener("click", closeSettings);
  topEl.settingsBackdrop.addEventListener("click", (e) => {
    if (e.target === topEl.settingsBackdrop) closeSettings();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !topEl.settingsBackdrop.classList.contains("hidden")) {
      closeSettings();
    }
  });

  topEl.btnThemeDark.addEventListener("click", () => applyTheme("dark"));
  topEl.btnThemeLight.addEventListener("click", () => applyTheme("light"));

  for (const visBtn of document.querySelectorAll(".toggle-vis-btn")) {
    visBtn.addEventListener("click", () => {
      const input = document.getElementById(visBtn.dataset.target);
      if (!input) return;
      input.type = input.type === "password" ? "text" : "password";
    });
  }

  topEl.btnSettingsSave.addEventListener("click", async () => {
    topEl.btnSettingsSave.disabled = true;
    try {
      const payload = {
        telegram_chat_id: topEl.setTgChatId.value.trim(),
        wall_cooldown_seconds: Number(topEl.setCooldown.value || 0),
        default_lot_size: Number(topEl.setLotSize.value || 65),
      };
      if (topEl.setUpstoxToken.value.trim()) {
        payload.upstox_access_token = topEl.setUpstoxToken.value.trim();
      }
      if (topEl.setTgToken.value.trim()) {
        payload.telegram_bot_token = topEl.setTgToken.value.trim();
      }
      const res = await postJson("/api/settings", payload);
      if (res.ok) {
        updateSettingsHints(res.settings);
        if (res.meta) renderMeta(res.meta);
        topEl.setUpstoxToken.value = "";
        topEl.setTgToken.value = "";
        showToast(res.message || "Settings saved!", "ok");
        if (payload.upstox_access_token) {
          loadCandles(state.chartInterval);
        }
        closeSettings();
      } else {
        showToast(res.error || "Failed to save settings", "err");
      }
    } catch (err) {
      showToast(`Save error: ${err.message}`, "err");
    } finally {
      topEl.btnSettingsSave.disabled = false;
    }
  });

  // Initialize theme immediately from localStorage
  try {
    applyTheme(localStorage.getItem("nifty_dom_theme") || "dark");
  } catch (_e) {
    applyTheme("dark");
  }

  initChart();
  loadCandles("5m");
  connectStream();
})();
