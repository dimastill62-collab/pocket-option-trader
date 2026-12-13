"""Demo-only Pocket Option auto-trading worker for NOVA.

The worker refuses to start unless the connected broker session reports demo mode.
It uses one fixed stake, one open trade at a time, and hard session limits.
"""
import threading
import time
from datetime import datetime, timezone

TIMEFRAME_SECONDS = {
    "5s": 5, "15s": 15, "30s": 30, "1m": 60, "2m": 120,
    "3m": 180, "5m": 300, "10m": 600, "15m": 900,
    "30m": 1800, "1h": 3600,
}

class DemoAutoAgent:
    def __init__(self):
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread = None
        self._get_client = None
        self._get_markets = None
        self._get_candles = None
        self._analyze = None
        self._state = self._fresh_state()

    def _fresh_state(self):
        return {
            "running": False, "mode": "DEMO_ONLY", "asset": None, "timeframe": None,
            "stake": 1.0, "expiry_seconds": None, "max_trades": 10,
            "daily_loss_limit": 5.0, "max_consecutive_losses": 3,
            "trades_today": 0, "wins": 0, "losses": 0, "draws": 0,
            "daily_loss": 0.0, "net_profit": 0.0, "consecutive_losses": 0, "open_trade": None,
            "last_signal": None, "last_candle": None, "last_trade_at": None,
            "last_message": "Агент остановлен. Нужна авторизованная DEMO-сессия.",
            "history": [], "started_at": None
        }

    def configure(self, get_client, get_markets, get_candles, analyze):
        self._get_client = get_client
        self._get_markets = get_markets
        self._get_candles = get_candles
        self._analyze = analyze

    def snapshot(self):
        with self._lock:
            data = dict(self._state)
            data["history"] = list(self._state["history"][-30:])
            return data

    def start(self, asset, timeframe):
        if timeframe not in TIMEFRAME_SECONDS:
            raise ValueError("Неподдерживаемый таймфрейм.")
        if not self._get_client or not self._get_markets:
            raise RuntimeError("Агент ещё не инициализирован.")
        client = self._get_client()
        if not client.is_connected():
            raise RuntimeError("Нет соединения с Pocket Option.")
        # Hard safety gate: never send orders unless broker confirms demo account.
        if client.is_demo() is not True:
            raise RuntimeError("Брокер не подтвердил DEMO-счёт. Автоматическая торговля заблокирована.")
        symbols = {x["symbol"] for x in self._get_markets()}
        if asset not in symbols:
            raise ValueError("Выбранный актив отсутствует в OTC-каталоге Pocket Option.")
        with self._lock:
            if self._state["running"]:
                raise RuntimeError("Агент уже работает.")
            if self._thread and self._thread.is_alive():
                raise RuntimeError("Предыдущий торговый цикл ещё завершается.")
            self._stop.clear()
            self._state = self._fresh_state()
            self._state.update({
                "running": True, "asset": asset, "timeframe": timeframe,
                "expiry_seconds": TIMEFRAME_SECONDS[timeframe],
                "started_at": datetime.now(timezone.utc).isoformat(),
                "last_message": "DEMO подтверждён. Ожидаем новую закрытую свечу."
            })
            self._thread = threading.Thread(target=self._run, daemon=True, name="nova-demo-agent")
            self._thread.start()
        return self.snapshot()

    def stop(self, reason="Остановлено пользователем."):
        self._stop.set()
        with self._lock:
            self._state["running"] = False
            self._state["last_message"] = reason
        return self.snapshot()

    def _append_history(self, item):
        with self._lock:
            self._state["history"].append(item)
            self._state["history"] = self._state["history"][-100:]

    def _run(self):
        while not self._stop.is_set():
            try:
                state = self.snapshot()
                if not state["running"]:
                    break
                client = self._get_client()
                if not client.is_connected() or client.is_demo() is not True:
                    raise RuntimeError("DEMO-сессия потеряна или брокер больше не подтверждает DEMO.")
                if state["trades_today"] >= state["max_trades"]:
                    self.stop("Достигнут дневной лимит сделок.")
                    break
                if state["daily_loss"] >= state["daily_loss_limit"]:
                    self.stop("Достигнут лимит дневного убытка.")
                    break
                if state["consecutive_losses"] >= state["max_consecutive_losses"]:
                    self.stop("Достигнут лимит последовательных убытков.")
                    break

                rows = self._get_candles(state["asset"], state["timeframe"], 180)
                if len(rows) < 60:
                    with self._lock:
                        self._state["last_message"] = "Недостаточно закрытых свечей. Сделка не открыта."
                    self._stop.wait(5)
                    continue
                signal = self._analyze(rows)
                candle_key = str(signal.get("candleTime") or rows[-1].get("time"))
                with self._lock:
                    self._state["last_signal"] = {
                        "signal": signal.get("signal"), "confidence": signal.get("confidence"),
                        "score": signal.get("score"), "price": signal.get("price"),
                        "candleTime": candle_key
                    }
                if candle_key == state.get("last_candle"):
                    self._stop.wait(2)
                    continue
                with self._lock:
                    self._state["last_candle"] = candle_key

                if signal.get("signal") not in ("BUY", "SELL") or int(signal.get("confidence") or 0) < 74:
                    with self._lock:
                        self._state["last_message"] = "Новый бар проверен: подтверждений недостаточно, пропуск."
                    self._stop.wait(2)
                    continue

                # Avoid repeated entries on adjacent candles and enforce a cooldown.
                last_at = state.get("last_trade_at")
                if last_at and time.time() - last_at < 60:
                    with self._lock:
                        self._state["last_message"] = "Пауза безопасности 60 секунд после предыдущей сделки."
                    self._stop.wait(2)
                    continue
                if state.get("open_trade"):
                    self._stop.wait(2)
                    continue

                # Verify there are no untracked open deals before submitting another order.
                if not hasattr(client, "opened_deals"):
                    raise RuntimeError("Брокер не позволяет проверить открытые сделки; вход заблокирован.")
                existing_deals = client.opened_deals()
                if existing_deals:
                    with self._lock:
                        self._state["last_message"] = "На DEMO-счёте уже есть открытая сделка. Ждём её закрытия."
                    self._stop.wait(3)
                    continue

                # Re-check demo immediately before the broker order.
                if client.is_demo() is not True:
                    raise RuntimeError("DEMO-проверка перед ордером не пройдена.")
                direction = signal["signal"]
                trade_id, opened = (
                    client.buy(state["asset"], 1.0, state["expiry_seconds"], check_win=False)
                    if direction == "BUY" else
                    client.sell(state["asset"], 1.0, state["expiry_seconds"], check_win=False)
                )
                opened_at = datetime.now(timezone.utc).isoformat()
                with self._lock:
                    self._state["trades_today"] += 1
                    self._state["last_trade_at"] = time.time()
                    self._state["open_trade"] = {
                        "id": str(trade_id), "asset": state["asset"], "direction": direction,
                        "stake": 1.0, "expiry_seconds": state["expiry_seconds"],
                        "opened_at": opened_at, "price": signal.get("price")
                    }
                    self._state["last_message"] = "DEMO-сделка открыта. Ожидаем расчёт результата."
                self._append_history({
                    "time": opened_at, "asset": state["asset"], "direction": direction,
                    "stake": 1.0, "status": "OPEN", "confidence": signal.get("confidence"),
                    "trade_id": str(trade_id)
                })

                settled = client.check_win(str(trade_id), timeout_seconds=state["expiry_seconds"] + 45)
                outcome = str(getattr(settled, "result", "") or "").lower()
                profit = getattr(settled, "profit", None)
                try:
                    profit = float(profit) if profit is not None else None
                except (TypeError, ValueError):
                    profit = None
                if outcome not in ("win", "loss", "draw"):
                    raise RuntimeError("Не удалось однозначно подтвердить результат сделки; агент остановлен.")
                # Use the broker's settled P/L, not a hard-coded $1 loss.
                # If the broker omits P/L on a LOSS, conservatively count the full stake.
                if profit is None:
                    if outcome == "loss":
                        loss_amount = 1.0
                        profit_for_accounting = -1.0
                    else:
                        loss_amount = 0.0
                        profit_for_accounting = 0.0
                else:
                    profit_for_accounting = profit
                    loss_amount = max(0.0, -profit)

                with self._lock:
                    self._state["open_trade"] = None
                    self._state["net_profit"] += profit_for_accounting
                    self._state["daily_loss"] += loss_amount
                    if outcome == "win":
                        self._state["wins"] += 1
                        self._state["consecutive_losses"] = 0
                    elif outcome == "loss":
                        self._state["losses"] += 1
                        self._state["consecutive_losses"] += 1
                    else:
                        self._state["draws"] += 1
                    if profit is None:
                        self._state["last_message"] = (
                            "Результат: " + outcome.upper() +
                            ". Брокер не вернул P/L; применён консервативный учёт."
                        )
                    else:
                        self._state["last_message"] = (
                            "Результат: " + outcome.upper() +
                            " · P/L $" + format(profit, ".2f")
                        )
                    hit_loss_limit = self._state["daily_loss"] >= self._state["daily_loss_limit"]
                    hit_loss_streak = self._state["consecutive_losses"] >= self._state["max_consecutive_losses"]
                self._append_history({
                    "time": datetime.now(timezone.utc).isoformat(), "asset": state["asset"],
                    "direction": direction, "stake": 1.0, "status": outcome.upper(),
                    "profit": profit, "trade_id": str(trade_id)
                })
                if hit_loss_limit:
                    self.stop("Достигнут лимит убытка за сессию ($" + format(self.snapshot()["daily_loss"], ".2f") + ").")
                    break
                if hit_loss_streak:
                    self.stop("Достигнут лимит последовательных убытков.")
                    break
                self._stop.wait(3)
            except Exception as exc:
                self.stop("Аварийная остановка: " + str(exc)[:220])
                break
        with self._lock:
            self._state["running"] = False

agent = DemoAutoAgent()
