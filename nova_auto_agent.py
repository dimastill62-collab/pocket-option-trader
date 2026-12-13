"""Demo-only Pocket Option auto-trading worker for NOVA.

The worker refuses to start unless the connected broker session reports demo mode.
It uses a user-selected stake, one open trade at a time, and hard session limits.
"""
import threading
import time
from datetime import datetime, timezone
from trade_stats import TradeStatsStore
from signal_accuracy import walk_forward_validate

ENTRY_DELAY_SECONDS = 10
MIN_CLOSED_CANDLES = 120
MIN_QUALITY_SCORE = 80  # indicator confluence score; not a probability or win rate
MIN_VALIDATED_WIN_RATE = 85.0
MIN_VALIDATED_TRADES = 30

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
        self._stats_store = TradeStatsStore.from_environment()

    def _fresh_state(self):
        return {
            "running": False, "mode": "DEMO_ONLY", "asset": None, "timeframe": None,
            "expiry_seconds": None, "max_trades": 10,
            "daily_loss_limit": 5.0, "max_consecutive_losses": 3,
            "trades_today": 0, "wins": 0, "losses": 0, "draws": 0,
            "daily_loss": 0.0, "net_profit": 0.0, "consecutive_losses": 0, "open_trade": None,
            "last_signal": None, "last_candle": None, "last_trade_at": None,
            "last_message": "Агент остановлен. Нужна авторизованная DEMO-сессия.",
            "history": [], "started_at": None, "first_entry_due_at": None, "first_entry_pending": False,
            "auto_select": False, "stake": 1.0, "scan_offset": 0, "scanned_markets": 0,
            "best_candidate": None, "accuracy_summary": {"pass": 0, "weak": 0, "insufficient": 0}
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
        data["performance"] = self._stats_store.summary(limit=30)
        data["performance_storage"] = self._stats_store.status
        return data

    def start(self, asset="AUTO", timeframe="AUTO", stake=1.0, auto_select=True):
        if auto_select:
            asset, timeframe = "AUTO", "AUTO"
        elif timeframe not in ("5s", "15s", "30s", "1m"):
            raise ValueError("Для агента доступны таймфреймы от 5 секунд до 1 минуты.")
        try:
            stake = round(float(stake), 2)
        except (TypeError, ValueError):
            raise ValueError("Укажи корректную сумму сделки в USD.")
        if not 1.0 <= stake <= 100.0:
            raise ValueError("Сумма одной DEMO-сделки должна быть от $1 до $100.")
        if not self._get_client or not self._get_markets:
            raise RuntimeError("Агент ещё не инициализирован.")
        client = self._get_client()
        if not client.is_connected():
            raise RuntimeError("Нет соединения с Pocket Option.")
        # Hard safety gate: never send orders unless broker confirms demo account.
        if client.is_demo() is not True:
            raise RuntimeError("Брокер не подтвердил DEMO-счёт. Автоматическая торговля заблокирована.")
        if not auto_select:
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
                "auto_select": bool(auto_select), "stake": stake,
                "daily_loss_limit": round(stake * 5.0, 2),
                "expiry_seconds": None if auto_select else TIMEFRAME_SECONDS[timeframe],
                "started_at": datetime.now(timezone.utc).isoformat(),
                "first_entry_due_at": time.time() + ENTRY_DELAY_SECONDS,
                "first_entry_pending": True,
                "last_message": "DEMO подтверждён. Через 10 секунд начнём сканировать OTC-рынки и выбирать лучший сигнал." if auto_select else "DEMO подтверждён. Первая проверка сигнала через 10 секунд после запуска."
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

    @staticmethod
    def _closed_candles(rows, timeframe):
        """Keep only candles whose full timeframe has elapsed (timestamps are candle opens)."""
        seconds = TIMEFRAME_SECONDS[timeframe]
        now = time.time()
        closed = []
        for row in rows or []:
            try:
                stamp = float(row.get("time"))
                if stamp + seconds <= now:
                    closed.append(row)
            except (TypeError, ValueError, AttributeError):
                continue
        return sorted(closed, key=lambda row: float(row["time"]))

    @staticmethod
    def _ema(values, period):
        alpha = 2.0 / (period + 1.0)
        result = []
        current = None
        for value in values:
            current = float(value) if current is None else alpha * float(value) + (1.0 - alpha) * current
            result.append(current)
        return result

    @classmethod
    def _quality_signal(cls, rows):
        """Strict OTC confluence filter. quality_score is a score, NOT a win probability."""
        if len(rows) < MIN_CLOSED_CANDLES:
            return {"signal": "WAIT", "quality_score": 0, "reason": "Нужно минимум 120 закрытых свечей."}

        closes = [float(x["close"]) for x in rows]
        highs = [float(x["high"]) for x in rows]
        lows = [float(x["low"]) for x in rows]
        opens = [float(x["open"]) for x in rows]
        e9 = cls._ema(closes, 9)
        e21 = cls._ema(closes, 21)
        e50 = cls._ema(closes, 50)
        e12 = cls._ema(closes, 12)
        e26 = cls._ema(closes, 26)
        macd = [a - b for a, b in zip(e12, e26)]
        macd_signal = cls._ema(macd, 9)
        hist = [a - b for a, b in zip(macd, macd_signal)]

        gains, losses = [], []
        for i in range(1, len(closes)):
            change = closes[i] - closes[i - 1]
            gains.append(max(change, 0.0))
            losses.append(max(-change, 0.0))
        avg_gain = sum(gains[-14:]) / 14.0
        avg_loss = sum(losses[-14:]) / 14.0
        rsi_value = 100.0 if avg_loss == 0 and avg_gain else (
            50.0 if avg_gain == avg_loss == 0 else
            100.0 - 100.0 / (1.0 + avg_gain / max(avg_loss, 1e-12))
        )

        true_ranges, plus_dm, minus_dm = [], [], []
        for i in range(1, len(rows)):
            up = highs[i] - highs[i - 1]
            down = lows[i - 1] - lows[i]
            true_ranges.append(max(highs[i] - lows[i], abs(highs[i] - closes[i - 1]), abs(lows[i] - closes[i - 1])))
            plus_dm.append(up if up > down and up > 0 else 0.0)
            minus_dm.append(down if down > up and down > 0 else 0.0)
        atr = sum(true_ranges[-14:]) / 14.0
        dx_values = []
        for end in range(14, len(true_ranges) + 1):
            tr_sum = sum(true_ranges[end - 14:end])
            if tr_sum <= 0:
                continue
            pdi = 100.0 * sum(plus_dm[end - 14:end]) / tr_sum
            mdi = 100.0 * sum(minus_dm[end - 14:end]) / tr_sum
            denom = pdi + mdi
            if denom > 0:
                dx_values.append(100.0 * abs(pdi - mdi) / denom)
        adx = sum(dx_values[-14:]) / max(1, len(dx_values[-14:]))

        i = len(rows) - 1
        body = closes[i] - opens[i]
        body_atr = abs(body) / max(atr, 1e-12)
        extension = abs(closes[i] - e9[i]) / max(atr, 1e-12)
        macd_up = hist[i] > 0 and hist[i] > hist[i - 1]
        macd_down = hist[i] < 0 and hist[i] < hist[i - 1]
        trend_up = e9[i] > e21[i] > e50[i] and closes[i] > e21[i]
        trend_down = e9[i] < e21[i] < e50[i] and closes[i] < e21[i]
        momentum_up = closes[i] > closes[i - 3]
        momentum_down = closes[i] < closes[i - 3]
        candle_up = body > 0 and body_atr >= 0.30
        candle_down = body < 0 and body_atr >= 0.30
        trend_strength_ok = adx >= 18.0
        extension_ok = extension <= 1.20

        buy_score = (
            (25 if trend_up else 0) +
            (15 if 52.0 <= rsi_value <= 68.0 else 0) +
            (20 if macd_up else 0) +
            (15 if candle_up else 0) +
            (15 if trend_strength_ok else 0) +
            (10 if momentum_up else 0)
        )
        sell_score = (
            (25 if trend_down else 0) +
            (15 if 32.0 <= rsi_value <= 48.0 else 0) +
            (20 if macd_down else 0) +
            (15 if candle_down else 0) +
            (15 if trend_strength_ok else 0) +
            (10 if momentum_down else 0)
        )

        buy_rsi_ok = 52.0 <= rsi_value <= 68.0
        sell_rsi_ok = 32.0 <= rsi_value <= 48.0
        if extension_ok and buy_rsi_ok and buy_score >= MIN_QUALITY_SCORE and trend_up and candle_up and macd_up and momentum_up and trend_strength_ok:
            side, score = "BUY", buy_score
        elif extension_ok and sell_rsi_ok and sell_score >= MIN_QUALITY_SCORE and trend_down and candle_down and macd_down and momentum_down and trend_strength_ok:
            side, score = "SELL", sell_score
        else:
            side, score = "WAIT", max(buy_score, sell_score)
        if side in ("BUY", "SELL"):
            rsi_center = 60.0 if side == "BUY" else 40.0
            rsi_quality = max(0.0, 1.0 - abs(rsi_value - rsi_center) / 8.0) * 5.0
            adx_quality = min(max(adx - 18.0, 0.0), 22.0) * 0.35
            body_quality = min(max(body_atr - 0.30, 0.0), 1.20) * 3.0
            extension_quality = max(0.0, 1.20 - extension) / 1.20 * 3.0
            score = min(100, 80 + int(rsi_quality + adx_quality + body_quality + extension_quality))
        return {
            "signal": side, "quality_score": int(score), "rsi": round(rsi_value, 2),
            "adx": round(adx, 2), "atr": atr, "body_atr": round(body_atr, 3),
            "extension_atr": round(extension, 3), "price": closes[i],
            "candleTime": rows[i]["time"],
            "reason": "Подтверждена строгая совокупность тренда, RSI, MACD, импульса и силы движения."
                if side in ("BUY", "SELL") else
                "Нет полного совпадения фильтров; вход пропущен."
        }

    def _scan_best_market(self):
        """Rotate through OTC assets and rank real broker signals across 5s–1m."""
        markets = [m for m in (self._get_markets() or [])
                   if str(m.get("symbol", "")).lower().endswith("_otc")]
        if not markets:
            return None, 0
        batch_size = min(12, len(markets))
        with self._lock:
            offset = int(self._state.get("scan_offset", 0)) % len(markets)
            self._state["scan_offset"] = (offset + batch_size) % len(markets)
        batch = [markets[(offset + i) % len(markets)] for i in range(batch_size)]
        best = None
        scanned = 0
        accuracy_counts = {"pass": 0, "weak": 0, "insufficient": 0}
        for market in batch:
            if self._stop.is_set():
                break
            symbol = market["symbol"]
            for timeframe in ("5s", "15s", "30s", "1m"):
                if self._stop.is_set():
                    break
                try:
                    raw = self._get_candles(symbol, timeframe, 240)
                    rows = self._closed_candles(raw, timeframe)
                    scanned += 1
                    if len(rows) < MIN_CLOSED_CANDLES:
                        continue
                    signal = self._quality_signal(rows)
                    if signal.get("signal") not in ("BUY", "SELL"):
                        continue
                    score = int(signal.get("quality_score") or 0)
                    if score < MIN_QUALITY_SCORE:
                        continue
                    validation = walk_forward_validate(rows, self._quality_signal, timeframe=timeframe)
                    validation_status = validation.get("status")
                    if validation_status == "PASS":
                        accuracy_counts["pass"] += 1
                    elif validation_status == "WEAK":
                        accuracy_counts["weak"] += 1
                        continue
                    else:
                        accuracy_counts["insufficient"] += 1
                        continue
                    live_row = next((x for x in self._stats_store.summary(limit=500)
                                     if x.get("asset") == symbol and x.get("timeframe") == timeframe), None)
                    live_resolved = int(live_row.get("wins", 0) + live_row.get("losses", 0)) if live_row else 0
                    if live_resolved >= MIN_VALIDATED_TRADES and float(live_row.get("win_rate") or 0) < MIN_VALIDATED_WIN_RATE:
                        accuracy_counts["weak"] += 1
                        continue
                    try:
                        payout = float(market.get("payout")) if market.get("payout") is not None else None
                    except (TypeError, ValueError):
                        payout = None
                    payout_bonus = min(max(payout or 0.0, 0.0), 100.0) / 20.0
                    candidate = {
                        "asset": symbol, "name": market.get("name", symbol),
                        "timeframe": timeframe, "signal": signal["signal"],
                        "quality_score": score, "payout": payout,
                        "validation": validation,
                        "live_win_rate": live_row.get("win_rate") if live_row else None,
                        "live_resolved_trades": live_resolved,
                        "price": signal.get("price"), "candleTime": signal.get("candleTime"),
                        "rank": round(score + payout_bonus + min(validation.get("win_rate") or 0, 100) / 100.0, 2)
                    }
                    if best is None or candidate["rank"] > best["rank"]:
                        best = candidate
                except Exception:
                    continue
        with self._lock:
            self._state["scanned_markets"] = scanned
            self._state["best_candidate"] = dict(best) if best else None
            self._state["accuracy_summary"] = dict(accuracy_counts)
        return best, scanned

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
                    self.stop("Достигнут лимит сделок за сессию.")
                    break
                if state["daily_loss"] >= state["daily_loss_limit"]:
                    self.stop("Достигнут лимит убытка за сессию.")
                    break
                if state["consecutive_losses"] >= state["max_consecutive_losses"]:
                    self.stop("Достигнут лимит последовательных убытков.")
                    break

                first_entry_check = bool(state.get("first_entry_pending"))
                if first_entry_check:
                    remaining = float(state.get("first_entry_due_at") or 0) - time.time()
                    if remaining > 0:
                        self._stop.wait(min(remaining, 1.0))
                        continue

                if state.get("auto_select"):
                    candidate, scanned = self._scan_best_market()
                    if self._stop.is_set():
                        break
                    if not candidate:
                        with self._lock:
                            self._state["first_entry_pending"] = False
                            self._state["last_message"] = ("Проверено " + str(scanned) +
                                " комбинаций OTC/таймфреймов: сильного сигнала пока нет. Продолжаем поиск.")
                        self._stop.wait(3)
                        continue
                    with self._lock:
                        self._state.update({
                            "asset": candidate["asset"], "timeframe": candidate["timeframe"],
                            "expiry_seconds": TIMEFRAME_SECONDS[candidate["timeframe"]],
                            "last_message": "Лучший рынок: " + candidate["asset"] + " · " +
                                candidate["timeframe"] + " · " + candidate["signal"] +
                                " · фильтр " + str(candidate["quality_score"]) + "/100 · " +
                                "OOS " + str(candidate["validation"].get("win_rate")) + "% (нужно ≥85%, минимум 30 сделок)." 
                        })
                    state = self.snapshot()
                    state["first_entry_pending"] = first_entry_check
                    raw_rows = self._get_candles(state["asset"], state["timeframe"], 240)
                    rows = self._closed_candles(raw_rows, state["timeframe"])
                else:
                    raw_rows = self._get_candles(state["asset"], state["timeframe"], 240)
                    rows = self._closed_candles(raw_rows, state["timeframe"])
                if len(rows) < MIN_CLOSED_CANDLES:
                    with self._lock:
                        self._state["last_message"] = (
                            "Ожидаем 120 закрытых свечей для строгого фильтра (получено " +
                            str(len(rows)) + "). Вход заблокирован."
                        )
                    self._stop.wait(5)
                    continue

                if first_entry_check:
                    with self._lock:
                        self._state["first_entry_pending"] = False
                        self._state["last_message"] = "10 секунд после запуска прошло. Выполняем первую проверку OTC-сигнала."
                    state = self.snapshot()

                signal = self._quality_signal(rows)
                candle_key = state["asset"] + "|" + state["timeframe"] + "|" + str(signal.get("candleTime") or rows[-1].get("time"))
                with self._lock:
                    self._state["last_signal"] = {
                        "signal": signal.get("signal"),
                        "quality_score": signal.get("quality_score"),
                        "rsi": signal.get("rsi"), "adx": signal.get("adx"),
                        "price": signal.get("price"), "candleTime": candle_key
                    }
                if candle_key == state.get("last_candle"):
                    self._stop.wait(2)
                    continue
                with self._lock:
                    self._state["last_candle"] = candle_key

                if signal.get("signal") not in ("BUY", "SELL") or int(signal.get("quality_score") or 0) < MIN_QUALITY_SCORE:
                    with self._lock:
                        self._state["last_message"] = (
                            "Новый закрытый бар проверен: " + signal.get("reason", "фильтры не пройдены")
                        )
                    self._stop.wait(2)
                    continue

                last_at = state.get("last_trade_at")
                if last_at and time.time() - last_at < 60:
                    with self._lock:
                        self._state["last_message"] = "Пауза безопасности 60 секунд после предыдущей сделки."
                    self._stop.wait(2)
                    continue
                if state.get("open_trade"):
                    self._stop.wait(2)
                    continue

                # The launch delay already elapsed for the first entry; later entries wait
                # 10 seconds after a signal before a fresh validation.
                if first_entry_check:
                    with self._lock:
                        self._state["last_message"] = (
                            "Первая проверка через 10 секунд: " + signal["signal"] +
                            " (" + str(signal["quality_score"]) + "/100). Проверяем котировки перед DEMO-входом."
                        )
                else:
                    with self._lock:
                        self._state["last_message"] = (
                            signal["signal"] + " подтверждён (" + str(signal["quality_score"]) +
                            "/100). Повторная проверка через 10 секунд."
                        )
                    if self._stop.wait(ENTRY_DELAY_SECONDS):
                        break
                    if self._stop.is_set():
                        break

                client = self._get_client()
                if not client.is_connected() or client.is_demo() is not True:
                    raise RuntimeError("Соединение или DEMO-подтверждение потеряно перед ордером.")
                confirm_raw = self._get_candles(state["asset"], state["timeframe"], 240)
                confirm_rows = self._closed_candles(confirm_raw, state["timeframe"])
                if len(confirm_rows) < MIN_CLOSED_CANDLES:
                    with self._lock:
                        self._state["last_message"] = "Повторная проверка: недостаточно закрытых свечей. Вход отменён."
                    self._stop.wait(2)
                    continue
                confirm = self._quality_signal(confirm_rows)
                confirm_validation = walk_forward_validate(confirm_rows, self._quality_signal, timeframe=state["timeframe"])
                confirm_key = str(confirm.get("candleTime") or confirm_rows[-1].get("time"))
                if (
                    confirm.get("signal") != signal.get("signal") or
                    int(confirm.get("quality_score") or 0) < MIN_QUALITY_SCORE or
                    confirm_validation.get("status") != "PASS"
                ):
                    with self._lock:
                        self._state["last_message"] = "После 10-секундной проверки сигнал изменился, ослаб или OOS-точность ниже 85%/выборка меньше 30. Вход отменён."
                    self._stop.wait(2)
                    continue

                # Verify there are no untracked open deals immediately before the order.
                if not hasattr(client, "opened_deals"):
                    raise RuntimeError("Брокер не позволяет проверить открытые сделки; вход заблокирован.")
                existing_deals = client.opened_deals()
                if existing_deals:
                    with self._lock:
                        self._state["last_message"] = "На DEMO-счёте уже есть открытая сделка. Ждём её закрытия."
                    self._stop.wait(3)
                    continue

                if self._stop.is_set() or client.is_demo() is not True:
                    raise RuntimeError("Вход отменён: агент остановлен или DEMO-проверка не пройдена.")
                direction = confirm["signal"]
                trade_id, opened = (
                    client.buy(state["asset"], state["stake"], state["expiry_seconds"], check_win=False)
                    if direction == "BUY" else
                    client.sell(state["asset"], state["stake"], state["expiry_seconds"], check_win=False)
                )
                opened_at = datetime.now(timezone.utc).isoformat()
                with self._lock:
                    self._state["trades_today"] += 1
                    self._state["last_trade_at"] = time.time()
                    self._state["open_trade"] = {
                        "id": str(trade_id), "asset": state["asset"], "direction": direction,
                        "stake": state["stake"], "expiry_seconds": state["expiry_seconds"],
                        "opened_at": opened_at, "price": confirm.get("price"),
                        "quality_score": confirm.get("quality_score")
                    }
                    self._state["last_message"] = "DEMO-сделка открыта после 10-секундной перепроверки. Ожидаем расчёт результата."
                self._append_history({
                    "time": opened_at, "asset": state["asset"], "direction": direction,
                    "stake": state["stake"], "status": "OPEN", "quality_score": confirm.get("quality_score"),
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
                if profit is None:
                    if outcome == "loss":
                        loss_amount, profit_for_accounting = state["stake"], -state["stake"]
                    else:
                        loss_amount, profit_for_accounting = 0.0, 0.0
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
                    self._state["last_message"] = (
                        "Результат: " + outcome.upper() +
                        (" · P/L $" + format(profit, ".2f") if profit is not None else
                         ". Брокер не вернул P/L; применён консервативный учёт.")
                    )
                    hit_loss_limit = self._state["daily_loss"] >= self._state["daily_loss_limit"]
                    hit_loss_streak = self._state["consecutive_losses"] >= self._state["max_consecutive_losses"]
                self._append_history({
                    "time": datetime.now(timezone.utc).isoformat(), "asset": state["asset"],
                    "direction": direction, "stake": state["stake"], "status": outcome.upper(),
                    "profit": profit, "trade_id": str(trade_id),
                    "quality_score": confirm.get("quality_score")
                })
                try:
                    self._stats_store.record_trade({
                        "trade_id": str(trade_id), "asset": state["asset"],
                        "timeframe": state["timeframe"], "direction": direction,
                        "stake": state["stake"], "outcome": outcome.upper(),
                        "profit": profit_for_accounting,
                        "quality_score": confirm.get("quality_score"),
                        "opened_at": opened_at,
                        "closed_at": datetime.now(timezone.utc).isoformat()
                    })
                except Exception as stats_exc:
                    with self._lock:
                        self._state["last_message"] += " · Не удалось обновить статистику сессии: " + str(stats_exc)[:100]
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
