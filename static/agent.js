const agentEl = id => document.getElementById(id);

async function agentRequest(path, method = "GET", body = null) {
  const headers = {"Content-Type": "application/json"};
  if (path === "/api/agent/start" || path === "/api/agent/stop") {
    headers["X-NOVA-Agent-Key"] = agentEl("agentKey").value.trim();
  }
  const response = await fetch(path, {
    method,
    headers,
    body: body ? JSON.stringify(body) : undefined,
    cache: "no-store"
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || "Ошибка NOVA Agent API");
  return data;
}

function renderAgentState(data) {
  const demo = data.demo_confirmed === true;
  const brokerStatus = data.broker_status || (demo ? "DEMO_CONFIRMED" : "BROKER_UNAVAILABLE");
  const modeText = {
    DEMO_CONFIRMED: "DEMO CONFIRMED",
    CONNECTED_NOT_DEMO: "REAL / BLOCKED",
    BROKER_UNAVAILABLE: "BROKER OFFLINE"
  };
  agentEl("agentMode").textContent = modeText[brokerStatus] || "DEMO CHECK…";
  agentEl("agentMode").classList.toggle("ok", demo);
  agentEl("agentState").textContent = data.running ? "РАБОТАЕТ" : "ОСТАНОВЛЕН";
  agentEl("agentTrades").textContent = (data.trades_today || 0) + " / " + (data.max_trades || 10);
  agentEl("agentResults").textContent = (data.wins || 0) + " / " + (data.losses || 0) + " / " + (data.draws || 0);
  agentEl("agentLoss").textContent = "$" + Number(data.daily_loss || 0).toFixed(2) + " / $" + Number(data.daily_loss_limit || 5).toFixed(2);
  const profitProgress = agentEl("agentProfitProgress");
  if (profitProgress) profitProgress.textContent = "$" + Number(data.net_profit || 0).toFixed(2) + " / $" + Number(data.profit_target || 5).toFixed(2);
  const details = [];
  details.push("КОТИРОВКИ: " + (data.market_data_connected ? "ПОДКЛЮЧЕНЫ" : "НЕТ СОЕДИНЕНИЯ"));
  details.push("БРОКЕР: " + (data.broker_connected ? "ПОДКЛЮЧЕН" : "НЕТ СОЕДИНЕНИЯ"));
  if (data.connection_error) details.push(data.connection_error);
  const lastSignal = data.last_signal;
  const scoreText = lastSignal && Number.isFinite(Number(lastSignal.quality_score))
    ? " · ФАКТОРЫ: " + (lastSignal.buy_votes || 0) + "/" + (lastSignal.indicator_count || 50) +
      " BUY / " + (lastSignal.sell_votes || 0) + " SELL · доступно " +
      (lastSignal.available_factors ?? "—") + "/50 · качество " +
      lastSignal.quality_score + "/100 (не вероятность WIN)"
    : "";
  const agentMessage = (data.last_message || "Агент остановлен.") + scoreText;
  agentEl("agentMessage").textContent = data.connection_error
    ? details.join(" · ")
    : agentMessage + " · " + details.join(" · ");
  agentEl("agentStart").disabled = !!data.running || !demo;
  agentEl("agentStop").disabled = !data.running;
  const best = data.best_candidate;
  const selected = (data.scan_timeframes || ["5s","10s","15s","30s","45s","1m"]).join(" / ");
  agentEl("agentSelection").textContent = best
    ? "AUTO · " + best.asset + " · " + best.timeframe + " · " + best.signal + " · " +
      (best.buy_votes || 0) + "/50 BUY / " + (best.sell_votes || 0) + " SELL · доступно " +
      (best.available_factors ?? "—") + "/50 · ИНДИКАТОРЫ"
    : "AUTO · Forex + OTC · таймфреймы: " + selected +
      (data.scan_cycle_market_count ? " · активы " + (data.scan_cycle_asset_offset || 0) + "/" + data.scan_cycle_market_count : "") +
      (data.scan_cycle_scanned ? " · проверок " + data.scan_cycle_scanned : "");
  const accuracyEl = agentEl("agentAccuracy");
  if (accuracyEl) {
    accuracyEl.textContent = "ТОЛЬКО ИНДИКАТОРЫ · 50 факторов · минимум 40 доступных · 30+ голосов за BUY или SELL · максимум 10 против · минимум 18 голосов индикаторов и 4 TA · сила сигнала ≥80/100. Исторический win-rate не блокирует вход.";
  }
  document.querySelectorAll('input[name="agentTimeframe"]').forEach(input => {
    input.disabled = !!data.running;
    if (data.running) input.checked = (data.scan_timeframes || []).includes(input.value);
  });

  const perfStorage = agentEl("performanceStorage");
  const storageConfigured = data.performance_storage === "JSON_CONFIGURED_PATH";
  if (perfStorage) perfStorage.textContent = storageConfigured ? "JSON / CUSTOM PATH" : "JSON / TEMPORARY";
  const perf = agentEl("agentPerformance");
  if (perf) {
    perf.innerHTML = "";
    const stats = data.performance || [];
    if (!stats.length) {
      perf.textContent = storageConfigured
        ? "Пока нет рассчитанных DEMO-сделок. Используется заданный NOVA_HISTORY_PATH; постоянство хранения зависит от того, указывает ли путь на подключённый persistent disk."
        : "Пока нет рассчитанных DEMO-сделок. JSON-файл на бесплатном диске Render временный и может очищаться при перезапуске или новом деплое.";
    } else {
      stats.forEach(item => {
        const row = document.createElement("div");
        row.className = "performance-row";
        const market = document.createElement("span");
        market.textContent = item.asset + " · " + item.timeframe;
        const rate = document.createElement("b");
        rate.textContent = item.win_rate.toFixed(1) + "% WIN";
        const details = document.createElement("small");
        details.textContent = item.wins + "W / " + item.losses + "L / " + item.draws + "D · " +
          item.trades + " сделок · P/L $" + item.net_profit.toFixed(2);
        row.append(market, rate, details);
        perf.appendChild(row);
      });
    }
  }

  const history = agentEl("agentHistory");
  history.innerHTML = "";
  const rows = (data.history || []).slice().reverse();
  if (!rows.length) {
    history.textContent = "История автоматических сделок появится здесь.";
    return;
  }
  rows.forEach(item => {
    const row = document.createElement("div");
    row.className = "agent-history-row";
    const left = document.createElement("span");
    left.textContent = (item.asset || "") + " · " + (item.direction || "");
    const result = document.createElement("b");
    result.textContent = item.status || "";
    result.className = String(item.status || "").toLowerCase();
    const right = document.createElement("span");
    right.textContent = item.time ? new Date(item.time).toLocaleTimeString() : "";
    const balance = document.createElement("small");
    const before = item.balance_before;
    const after = item.balance_after;
    const money = value => value == null ? "—" : "$" + Number(value).toFixed(2);
    balance.className = "agent-history-balance";
    const delta = before != null && after != null ? Number(after) - Number(before) : null;
    const deltaText = delta == null ? "" : " · " + (delta > 0 ? "+" : "") + "$" + delta.toFixed(2);
    balance.textContent = "Баланс: " + money(before) + (after == null ? " → ожидаем" : " → " + money(after) + deltaText);
    row.append(left, result, right, balance);
    history.appendChild(row);
  });
}

async function refreshAgentStatus() {
  try {
    const data = await agentRequest("/api/agent/status");
    renderAgentState(data);
  } catch (error) {
    agentEl("agentMessage").textContent = error.message;
    agentEl("agentMode").textContent = "STATUS ERROR";
    agentEl("agentStart").disabled = true;
  }
}

agentEl("agentStart").addEventListener("click", async () => {
  const button = agentEl("agentStart");
  button.disabled = true;
  button.textContent = "ПРОВЕРКА DEMO…";
  try {
    const stake = Number(agentEl("agentStake").value);
    const profitTarget = Number(agentEl("agentProfitTarget").value);
    const selectedTimeframes = Array.from(document.querySelectorAll('input[name="agentTimeframe"]:checked')).map(input => input.value);
    if (!selectedTimeframes.length) throw new Error("Отметь хотя бы один таймфрейм.");
    if (!Number.isFinite(stake) || stake < 1 || stake > 100) {
      throw new Error("Сумма сделки должна быть от $1 до $100.");
    }
    if (!Number.isFinite(profitTarget) || profitTarget < 1 || profitTarget > 1000) {
      throw new Error("Цель прибыли должна быть от $1 до $1000.");
    }
    await agentRequest("/api/agent/start", "POST", {
      asset: "AUTO",
      timeframe: "AUTO",
      stake,
      profit_target: profitTarget,
      max_trades: Number(agentEl("agentMaxTrades").value),
      selected_timeframes: selectedTimeframes,
      auto_select: true
    });
  } catch (error) {
    agentEl("agentMessage").textContent = error.message;
  } finally {
    button.textContent = "ЗАПУСТИТЬ АВТОПИЛОТ + АВТОТРЕЙДЕР";
    await refreshAgentStatus();
  }
});

agentEl("agentStop").addEventListener("click", async () => {
  agentEl("agentStop").disabled = true;
  try {
    await agentRequest("/api/agent/stop", "POST", {});
    await refreshAgentStatus();
  } catch (error) {
    agentEl("agentMessage").textContent = error.message;
  }
});

agentEl("interval").addEventListener("change", () => {
  agentEl("agentSelection").textContent = "AUTO · поиск лучшего Forex/OTC-сигнала · 5s / 10s / 15s / 30s / 45s / 1m";
});

setInterval(refreshAgentStatus, 10000);
refreshAgentStatus();


const exportHistoryButton = agentEl("exportAgentHistory");
if (exportHistoryButton) {
  exportHistoryButton.addEventListener("click", () => {
    window.location.href = "/api/agent/history.json";
  });
}
