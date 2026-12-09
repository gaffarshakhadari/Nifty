let LAST_DATA = null;

async function doLogin() {
  const pwd = document.getElementById("loginPwd").value;
  const res = await fetch("/api/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ password: pwd }),
  });
  if (res.ok) {
    document.getElementById("loginModal").style.display = "none";
    document.getElementById("loginErr").innerText = "";
    refreshDashboard();
  } else {
    const err = await res.json().catch(() => ({ detail: "Login failed." }));
    document.getElementById("loginErr").innerText = err.detail || "Incorrect password.";
  }
}

function switchTab(name, btn) {
  document.querySelectorAll(".section").forEach(el => el.classList.remove("active"));
  document.querySelectorAll(".tab-btn").forEach(el => el.classList.remove("active"));
  document.getElementById("tab-" + name).classList.add("active");
  btn.classList.add("active");
}

async function refreshDashboard() {
  const sym = document.getElementById("symbolSelect").value;
  const tf = document.getElementById("tfSelect").value;
  const res = await fetch(`/api/dashboard?symbol=${encodeURIComponent(sym)}&timeframe=${encodeURIComponent(tf)}`);
  if (res.status === 401) {
    document.getElementById("loginModal").style.display = "flex";
    return;
  }
  document.getElementById("loginModal").style.display = "none";
  const data = await res.json();
  LAST_DATA = data;
  renderAll(data);
}

function renderAll(d) {
  const badge = document.getElementById("connBadge");
  if (d.kite_status.connected) {
    badge.className = "badge badge-live";
    badge.innerText = "ZERODHA LIVE";
  } else {
    badge.className = "badge badge-demo";
    badge.innerText = d.kite_status.mode;
  }
  document.getElementById("freshnessText").innerText = `${d.overview.source} • ${d.overview.timestamp}`;

  const banner = document.getElementById("unavailableBanner");
  if (!d.data_available) {
    banner.style.display = "block";
    document.getElementById("unavailableMsg").innerText =
      d.unavailable_reason + " Tap 'Kite Login' at the top right to authenticate your daily Zerodha session.";
    document.getElementById("indicesGrid").innerHTML = "";
    document.getElementById("aiSignalBox").innerText = "Waiting for live Zerodha market feed...";
    document.getElementById("techGrid").innerHTML = "";
    return;
  } else {
    banner.style.display = "none";
  }

  // Indices
  const idxGrid = document.getElementById("indicesGrid");
  idxGrid.innerHTML = Object.values(d.overview.indices).map(idx => {
    const cls = idx.change >= 0 ? "up" : "down";
    const sign = idx.change >= 0 ? "+" : "";
    return `<div class="metric-box">
      <div class="metric-label">${idx.symbol}</div>
      <div class="metric-val">${idx.ltp}</div>
      <div class="${cls}" style="font-size:12px;">${sign}${idx.change} (${sign}${idx.change_pct}%)</div>
    </div>`;
  }).join("");

  // AI Signal
  const sig = d.ai_signal;
  const dirCls = sig.direction === "BULLISH" ? "up" : (sig.direction === "BEARISH" ? "down" : "warn");
  document.getElementById("aiSignalBox").innerHTML = `
    <div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:8px;">
      <span class="${dirCls}" style="font-size:20px; font-weight:800;">${sig.direction}</span>
      <span style="font-size:12px; color:var(--muted);">${sig.strength} • R:R 1:${sig.risk_reward}</span>
    </div>
    <div class="grid-2" style="margin-bottom:8px;">
      <div class="metric-box"><div class="metric-label">Conditional Entry</div><div class="metric-val">${sig.entry_price}</div></div>
      <div class="metric-box"><div class="metric-label">Stop-Loss</div><div class="metric-val down">${sig.stop_loss}</div></div>
      <div class="metric-box"><div class="metric-label">Target 1 / Target 2</div><div class="metric-val up">${sig.target_1} / ${sig.target_2}</div></div>
      <div class="metric-box"><div class="metric-label">Target 3</div><div class="metric-val up">${sig.target_3}</div></div>
    </div>
    <ul style="padding-left:18px; font-size:12px; color:var(--text); line-height:1.5;">
      ${sig.reasons.map(r => `<li>${r}</li>`).join("")}
    </ul>
    <p style="font-size:11px; color:var(--amber); margin-top:6px;">${sig.invalidation}</p>
    <p style="font-size:10px; color:var(--muted); margin-top:4px;">${sig.disclaimer}</p>
  `;

  drawCandles(d.technical.candles);

  // Technicals
  const ind = d.technical.indicators;
  const lv = d.technical.levels;
  document.getElementById("techGrid").innerHTML = `
    <div class="metric-box"><div class="metric-label">RSI (14) / MACD</div><div class="metric-val">${ind.rsi_14} / ${ind.macd_hist}</div></div>
    <div class="metric-box"><div class="metric-label">VWAP / Supertrend</div><div class="metric-val">${ind.vwap} (${ind.supertrend_signal})</div></div>
    <div class="metric-box"><div class="metric-label">EMA 20 / 50 / 200</div><div class="metric-val" style="font-size:13px;">${ind.ema_20} / ${ind.ema_50} / ${ind.ema_200}</div></div>
    <div class="metric-box"><div class="metric-label">Support 1 / Res 1</div><div class="metric-val" style="font-size:14px;">${lv.support_1} / ${lv.resistance_1}</div></div>
  `;

  // Options Chain
  const oc = d.options;
  document.getElementById("optionsSummary").innerHTML = `
    <div class="metric-box"><div class="metric-label">PCR / Bias</div><div class="metric-val">${oc.pcr}</div><div style="font-size:11px; color:var(--muted);">${oc.options_bias}</div></div>
    <div class="metric-box"><div class="metric-label">Max Pain / ATM IV</div><div class="metric-val">${oc.max_pain} / ${oc.atm_iv}%</div><div style="font-size:11px; color:var(--muted);">Exp: ${oc.expiry} (${oc.source})</div></div>
    <div class="metric-box"><div class="metric-label">OI Support (PE)</div><div class="metric-val up">${oc.oi_support}</div></div>
    <div class="metric-box"><div class="metric-label">OI Resistance (CE)</div><div class="metric-val down">${oc.oi_resistance}</div></div>
  `;
  document.getElementById("ocTableBody").innerHTML = oc.rows.map(r => `
    <tr class="${r.is_atm ? 'atm-row' : ''}">
      <td>${(r.CE.oi / 1000).toFixed(0)}k</td>
      <td>${r.CE.iv}% / ${r.CE.delta}</td>
      <td class="up">${r.CE.ltp}</td>
      <td><strong>${r.strike}</strong></td>
      <td class="down">${r.PE.ltp}</td>
      <td>${r.PE.iv}% / ${r.PE.delta}</td>
      <td>${(r.PE.oi / 1000).toFixed(0)}k</td>
    </tr>
  `).join("");

  // News
  document.getElementById("newsBox").innerHTML = d.news.headlines.map(h => `
    <div style="border-bottom:1px solid var(--border); padding:8px 0;">
      <div style="font-size:11px; color:var(--cyan);">${h.source} • ${h.sentiment}</div>
      <div style="font-size:13px;">${h.title}</div>
    </div>
  `).join("");

  // Paper Trading
  const pp = d.paper_portfolio;
  const sz = d.position_sizing;
  document.getElementById("paperStats").innerHTML = `
    <div class="metric-box"><div class="metric-label">Virtual Capital</div><div class="metric-val">₹${pp.current_capital}</div></div>
    <div class="metric-box"><div class="metric-label">Realized / Unrealized</div><div class="metric-val ${pp.realized_pnl >= 0 ? 'up' : 'down'}">₹${pp.realized_pnl} / ₹${pp.unrealized_pnl}</div></div>
    <div class="metric-box"><div class="metric-label">Win Rate / Max DD</div><div class="metric-val">${pp.win_rate_pct}% / ${pp.max_drawdown_pct}%</div></div>
    <div class="metric-box"><div class="metric-label">Suggested Qty (1% Risk)</div><div class="metric-val">${sz.recommended_qty} (${sz.recommended_lots} Lot)</div></div>
  `;

  document.getElementById("quickTradeBtns").innerHTML = `
    <button class="buy" style="flex:1;" onclick="placePaperOrder('BUY')">Simulate BUY (${sz.recommended_qty})</button>
    <button class="sell" style="flex:1;" onclick="placePaperOrder('SELL')">Simulate SELL (${sz.recommended_qty})</button>
  `;

  document.getElementById("openPositionsBox").innerHTML = pp.open_positions.length
    ? pp.open_positions.map(p => `
      <div class="metric-box" style="margin-bottom:6px; display:flex; justify-content:space-between; align-items:center;">
        <div><strong>${p.symbol}</strong> (${p.side} ${p.qty}) @ ${p.entry}<br><span style="font-size:11px;">LTP: ${p.ltp} | P&L: ₹${p.unrealized_pnl}</span></div>
        <button onclick="closePaper(${p.id}, ${p.ltp})">Exit</button>
      </div>`).join("")
    : "No open paper positions.";

  document.getElementById("backtestBox").innerText =
    `${d.backtest.strategy}: ${d.backtest.trades} trades | Win Rate: ${d.backtest.win_rate_pct}% | Net Return: ${d.backtest.net_return_pct}% (${d.backtest.safeguards})`;

  // History
  document.getElementById("historyBox").innerHTML = d.signal_history.map(s => `
    <div style="padding:6px 0; border-bottom:1px solid var(--border);">
      <strong>${s.symbol}</strong> (${s.time}) — <span class="${s.direction === 'BULLISH' ? 'up' : 'down'}">${s.direction}</span> @ ${s.price} | T1: ${s.t1} | SL: ${s.sl}
    </div>
  `).join("");
}

function drawCandles(candles) {
  const canvas = document.getElementById("priceChart");
  if (!canvas || !candles || !candles.length) return;
  const ctx = canvas.getContext("2d");
  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);

  const highs = candles.map(c => c.high);
  const lows = candles.map(c => c.low);
  const maxP = Math.max(...highs);
  const minP = Math.min(...lows);
  const range = Math.max(maxP - minP, 1);

  const toY = p => h - 18 - ((p - minP) / range) * (h - 36);
  const stepX = (w - 20) / candles.length;

  candles.forEach((c, i) => {
    const x = 10 + i * stepX + stepX / 2;
    const isUp = c.close >= c.open;
    ctx.strokeStyle = isUp ? "#00e676" : "#ff5252";
    ctx.fillStyle = ctx.strokeStyle;

    ctx.beginPath();
    ctx.moveTo(x, toY(c.high));
    ctx.lineTo(x, toY(c.low));
    ctx.stroke();

    const yOpen = toY(c.open);
    const yClose = toY(c.close);
    ctx.fillRect(x - stepX * 0.3, Math.min(yOpen, yClose), stepX * 0.6, Math.max(Math.abs(yClose - yOpen), 2));
  });

  ctx.strokeStyle = "#00e5ff";
  ctx.lineWidth = 1.5;
  ctx.beginPath();
  candles.forEach((c, i) => {
    const x = 10 + i * stepX + stepX / 2;
    if (i === 0) ctx.moveTo(x, toY(c.ema20));
    else ctx.lineTo(x, toY(c.ema20));
  });
  ctx.stroke();
}

async function sendChat() {
  const inp = document.getElementById("chatInput");
  const q = inp.value.trim();
  if (!q) return;
  const lang = document.getElementById("chatLang").value;
  const box = document.getElementById("chatBox");
  box.innerHTML += `<div class="msg-user"><strong>You:</strong> ${q}</div>`;
  inp.value = "";

  const res = await fetch("/api/assistant/ask", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question: q, language: lang }),
  });
  const data = await res.json();
  box.innerHTML += `<div class="msg-ai"><strong>JARVIS:</strong> ${data.reply}</div>`;
  box.scrollTop = box.scrollHeight;

  if ("speechSynthesis" in window) {
    const utter = new SpeechSynthesisUtterance(data.reply);
    utter.lang = lang === "TA" ? "ta-IN" : "en-IN";
    window.speechSynthesis.speak(utter);
  }
}

function startVoiceInput() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR) {
    alert("Voice recognition is not supported in this iOS browser view. Type your question directly.");
    return;
  }
  const rec = new SR();
  rec.lang = document.getElementById("chatLang").value === "TA" ? "ta-IN" : "en-IN";
  rec.onresult = e => {
    document.getElementById("chatInput").value = e.results[0][0].transcript;
    sendChat();
  };
  rec.start();
}

async function placePaperOrder(side) {
  if (!LAST_DATA || !LAST_DATA.data_available) return;
  const sig = LAST_DATA.ai_signal;
  const qty = LAST_DATA.position_sizing.recommended_qty;
  await fetch("/api/paper/order", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      symbol: sig.symbol,
      side,
      quantity: qty,
      entry_price: sig.current_price,
      stop_loss: side === "BUY" ? sig.stop_loss : sig.target_1,
      target_price: side === "BUY" ? sig.target_1 : sig.stop_loss,
      notes: "Manual iPhone Paper Execution",
    }),
  });
  refreshDashboard();
}

async function closePaper(id, ltp) {
  await fetch(`/api/paper/close/${id}?exit_price=${ltp}`, { method: "POST" });
  refreshDashboard();
}

async function savePrefs() {
  await fetch("/api/preferences", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      language: document.getElementById("prefLang").value,
      telegram_enabled: document.getElementById("prefTg").checked,
      email_enabled: document.getElementById("prefEmail").checked,
      intraday_5m: document.getElementById("pref5m").checked,
      breakout_alerts: true,
      reversal_alerts: true,
      eod_summary: true,
    }),
  });
  alert("Preferences saved!");
}

async function testAlerts() {
  const res = await fetch("/api/notifications/test", { method: "POST" });
  const d = await res.json();
  alert(`Telegram Sent: ${d.telegram_sent} | Email Sent: ${d.email_sent}`);
}

window.addEventListener("load", refreshDashboard);
setInterval(refreshDashboard, 60000);
