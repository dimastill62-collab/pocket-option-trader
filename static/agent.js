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
  const details = [];
  details.push("КОТИРОВКИ: " + (data.market_data_connected ? "ПОДКЛЮЧЕНЫ" : "НЕТ СОЕДИНЕНИЯ"));
  details.push("БРОКЕР: " + (data.broker_connected ? "ПОДКЛЮЧЕН" : "НЕТ СОЕДИНЕНИЯ"));
  if (data.connection_error) details.push(data.connection_error);
  const lastSignal = data.last_signal;
  const scoreText = lastSignal && Number.isFinite(Number(lastSignal.quality_score))
    ? " · КАЧЕСТВО ФИЛЬТРА: " + lastSignal.quality_score + "/100 (не вероятность WIN)"
    : "";
  const agentMessage = (data.last_message || "Агент остановлен.") + scoreText;
  agentEl("agentMessage").textContent = data.connection_error
    ? details.join(" · ")
    : agentMessage + " · " + details.join(" · ");
  agentEl("agentStart").disabled = !!data.running || !demo;
  agentEl("agentStop").disabled = !data.running;
  const best = data.best_candidate;
  agentEl("agentSelection").textContent = best
    ? "AUTO · " + best.asset + " · " + best.timeframe + " · " + best.signal + " · " + best.quality_score + "/100"
    : "AUTO · сканирование OTC · 5s–1m" + (data.scanned_markets ? " · проверено " + data.scanned_markets : "");
  if (data.stake) agentEl("agentStake").value = Number(data.stake).toFixed(2).replace(/\\.00$/, "");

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
    row.append(left, result, right);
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
    if (!Number.isFinite(stake) || stake < 1 || stake > 100) {
      throw new Error("Сумма сделки должна быть от $1 до $100.");
    }
    await agentRequest("/api/agent/start", "POST", {
      asset: "AUTO",
      timeframe: "AUTO",
      stake,
      auto_select: true
    });
  } catch (error) {
    agentEl("agentMessage").textContent = error.message;
  } finally {
    button.textContent = "ЗАПУСТИТЬ DEMO-АГЕНТА";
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
  agentEl("agentSelection").textContent = (selectedSymbol || "Актив не выбран") + " · " + agentEl("interval").value;
});

setInterval(refreshAgentStatus, 10000);
refreshAgentStatus();
