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
            "expiry_seconds": None, "max_trades": 5,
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

    def start(self, asset="AUTO", timeframe="AUTO", stake=1.0, auto_select=True, max_trades=5):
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
        try:
            max_trades = int(max_trades)
        except (TypeError, ValueError):
            raise ValueError("Выбери лимит сделок: 1, 3, 5, 10, 15 или 20.")
        if max_trades not in (1, 3, 5, 10, 15, 20):
            raise ValueError("Лимит сделок должен быть 1, 3, 5, 10, 15 или 20.")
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
                raise ValueError("Выбранный актив отсутствует в Forex-каталоге TradingView / Pocket Option.")
        with self._lock:
            if self._state["running"]:
                raise RuntimeError("Агент уже работает.")
            if self._thread and self._thread.is_alive():
                raise RuntimeError("Предыдущий торговый цикл ещё завершается.")
            self._stop.clear()
            self._state = self._fresh_state()
            self._state.update({
                "running": True, "asset": asset, "timeframe": timeframe,
                "auto_select": bool(auto_select), "stake": stake, "max_trades": max_trades,
                "daily_loss_limit": round(stake * 5.0, 2),
                "expiry_seconds": None if auto_select else TIMEFRAME_SECONDS[timeframe],
                "started_at": datetime.now(timezone.utc).isoformat(),
                "first_entry_due_at": time.time() + ENTRY_DELAY_SECONDS,
                "first_entry_pending": True,
                "last_message": "DEMO подтверждён. Через 10 секунд начнём сканировать Forex-рынки TradingView и выбирать лучший сигнал." if auto_select else "DEMO подтверждён. Первая проверка сигнала через 10 секунд после запуска."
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
        """Vote across 20 technical indicators. Scores are votes, never win probabilities."""
        if len(rows) < MIN_CLOSED_CANDLES:
            return {"signal": "WAIT", "quality_score": 0, "indicator_count": 20,
                    "buy_votes": 0, "sell_votes": 0, "reason": "Нужно минимум 120 закрытых свечей."}

        closes = [float(x["close"]) for x in rows]
        highs = [float(x["high"]) for x in rows]
        lows = [float(x["low"]) for x in rows]
        opens = [float(x["open"]) for x in rows]
        volumes = [max(0.0, float(x.get("volume") or x.get("vol") or 0.0)) for x in rows]
        n = len(rows)
        i = n - 1

        def sma(values, period):
            return sum(values[-period:]) / period

        def rsi(period=14):
            changes = [closes[j] - closes[j - 1] for j in range(1, n)]
            gains = [max(v, 0.0) for v in changes[-period:]]
            losses = [max(-v, 0.0) for v in changes[-period:]]
            avg_gain, avg_loss = sum(gains) / period, sum(losses) / period
            if avg_loss == 0:
                return 100.0 if avg_gain else 50.0
            return 100.0 - 100.0 / (1.0 + avg_gain / avg_loss)

        def rolling_high(values, period, exclude_last=False):
            part = values[-period-1:-1] if exclude_last else values[-period:]
            return max(part)

        def rolling_low(values, period, exclude_last=False):
            part = values[-period-1:-1] if exclude_last else values[-period:]
            return min(part)

        e9 = cls._ema(closes, 9)
        e12 = cls._ema(closes, 12)
        e20 = cls._ema(closes, 20)
        e21 = cls._ema(closes, 21)
        e26 = cls._ema(closes, 26)
        e50 = cls._ema(closes, 50)
        macd_line = [a - b for a, b in zip(e12, e26)]
        macd_sig = cls._ema(macd_line, 9)
        macd_hist = [a - b for a, b in zip(macd_line, macd_sig)]

        true_ranges, plus_dm, minus_dm = [], [], []
        for j in range(1, n):
            up = highs[j] - highs[j - 1]
            down = lows[j - 1] - lows[j]
            true_ranges.append(max(highs[j] - lows[j], abs(highs[j] - closes[j - 1]),
                                   abs(lows[j] - closes[j - 1])))
            plus_dm.append(up if up > down and up > 0 else 0.0)
            minus_dm.append(down if down > up and down > 0 else 0.0)
        atr = sum(true_ranges[-14:]) / max(1, len(true_ranges[-14:]))
        tr14 = sum(true_ranges[-14:])
        pdi = 100.0 * sum(plus_dm[-14:]) / max(tr14, 1e-12)
        mdi = 100.0 * sum(minus_dm[-14:]) / max(tr14, 1e-12)
        dx = 100.0 * abs(pdi - mdi) / max(pdi + mdi, 1e-12)
        adx = dx

        # Indicator 6: Stochastic oscillator.
        lo14, hi14 = rolling_low(lows, 14), rolling_high(highs, 14)
        stoch_k = 100.0 * (closes[i] - lo14) / max(hi14 - lo14, 1e-12)
        prev_lo14, prev_hi14 = rolling_low(lows[:-1], 14), rolling_high(highs[:-1], 14)
        prev_k = 100.0 * (closes[i-1] - prev_lo14) / max(prev_hi14 - prev_lo14, 1e-12)

        # Indicator 7: CCI(20).
        typical = [(highs[j] + lows[j] + closes[j]) / 3.0 for j in range(n)]
        tp_mean = sma(typical, 20)
        mean_dev = sum(abs(v - tp_mean) for v in typical[-20:]) / 20.0
        cci = (typical[-1] - tp_mean) / max(0.015 * mean_dev, 1e-12)

        # Indicator 8: Williams %R(14).
        williams_r = -100.0 * (hi14 - closes[-1]) / max(hi14 - lo14, 1e-12)

        # Indicators 9-10: ROC and momentum.
        roc = (closes[-1] / max(closes[-11], 1e-12) - 1.0) * 100.0
        momentum = closes[-1] - closes[-11]

        # Indicator 11: ADX + directional index.
        trend_strength = adx >= 18.0

        # Indicator 12: Bollinger position.
        bb_mid = sma(closes, 20)
        bb_sd = (sum((v - bb_mid) ** 2 for v in closes[-20:]) / 20.0) ** 0.5
        bb_upper, bb_lower = bb_mid + 2.0 * bb_sd, bb_mid - 2.0 * bb_sd
        bb_percent_b = (closes[-1] - bb_lower) / max(bb_upper - bb_lower, 1e-12)

        # Indicator 13: Donchian breakout.
        donchian_up = closes[-1] > rolling_high(highs, 20, exclude_last=True)
        donchian_down = closes[-1] < rolling_low(lows, 20, exclude_last=True)

        # Indicator 14: ATR-normalized candle impulse.
        body_atr = (closes[-1] - opens[-1]) / max(atr, 1e-12)

        # Indicator 15: OBV slope, using real broker volume when present.
        obv = [0.0]
        for j in range(1, n):
            vol = volumes[j] if volumes[j] > 0 else 1.0
            obv.append(obv[-1] + (vol if closes[j] > closes[j-1] else
                                  -vol if closes[j] < closes[j-1] else 0.0))
        obv_up = obv[-1] > obv[-6]
        obv_down = obv[-1] < obv[-6]

        # Indicator 16: Money Flow Index; neutral if broker omits volume.
        pos_flow, neg_flow = 0.0, 0.0
        for j in range(n - 14, n):
            flow = typical[j] * (volumes[j] if volumes[j] > 0 else 1.0)
            if typical[j] > typical[j-1]:
                pos_flow += flow
            elif typical[j] < typical[j-1]:
                neg_flow += flow
        mfi = 100.0 if neg_flow == 0 else 100.0 - 100.0 / (1.0 + pos_flow / neg_flow)

        # Indicator 17: rolling VWAP (neutral if volume is unavailable).
        vol_sum = sum(volumes[-20:])
        vwap = (sum(typical[j] * volumes[j] for j in range(n-20, n)) / vol_sum
                if vol_sum > 0 else bb_mid)

        # Indicator 18: Ichimoku conversion/base relationship.
        tenkan = (rolling_high(highs, 9) + rolling_low(lows, 9)) / 2.0
        kijun = (rolling_high(highs, 26) + rolling_low(lows, 26)) / 2.0

        # Indicator 19: Keltner channel.
        keltner_mid = e20[-1]
        keltner_up, keltner_down = keltner_mid + 1.5 * atr, keltner_mid - 1.5 * atr

        # Indicator 20: short-term range expansion / volatility direction.
        range_now = highs[-1] - lows[-1]
        range_prev = sum((highs[j] - lows[j]) for j in range(n-6, n-1)) / 5.0

        # Exactly 20 directional votes. Every item contributes at most one vote.
        votes = [
            1 if e9[-1] > e21[-1] else -1,
            1 if e21[-1] > e50[-1] else -1,
            1 if sma(closes, 20) > sma(closes, 50) else -1,
            1 if macd_hist[-1] > 0 and macd_hist[-1] >= macd_hist[-2] else
                -1 if macd_hist[-1] < 0 and macd_hist[-1] <= macd_hist[-2] else 0,
            1 if 50.0 < rsi() < 70.0 else -1 if 30.0 < rsi() < 50.0 else 0,
            1 if stoch_k > prev_k and stoch_k < 80.0 else
                -1 if stoch_k < prev_k and stoch_k > 20.0 else 0,
            1 if cci > 100.0 else -1 if cci < -100.0 else 0,
            1 if williams_r > -50.0 else -1 if williams_r < -50.0 else 0,
            1 if roc > 0 else -1 if roc < 0 else 0,
            1 if momentum > 0 else -1 if momentum < 0 else 0,
            1 if trend_strength and pdi > mdi else -1 if trend_strength and mdi > pdi else 0,
            1 if closes[-1] > bb_mid else -1 if closes[-1] < bb_mid else 0,
            1 if donchian_up else -1 if donchian_down else 0,
            1 if body_atr >= 0.30 else -1 if body_atr <= -0.30 else 0,
            1 if obv_up else -1 if obv_down else 0,
            1 if mfi > 55.0 else -1 if mfi < 45.0 else 0,
            1 if closes[-1] > vwap else -1 if closes[-1] < vwap else 0,
            1 if tenkan > kijun else -1 if tenkan < kijun else 0,
            1 if closes[-1] > keltner_up else -1 if closes[-1] < keltner_down else 0,
            1 if range_now > range_prev and closes[-1] > opens[-1] else
                -1 if range_now > range_prev and closes[-1] < opens[-1] else 0,
        ]
        buy_votes = votes.count(1)
        sell_votes = votes.count(-1)
        neutral_votes = votes.count(0)
        dominant_votes = max(buy_votes, sell_votes)
        quality_score = int(round(dominant_votes * 100.0 / 20.0))
        extension = abs(closes[-1] - e9[-1]) / max(atr, 1e-12)

        if buy_votes >= 16 and buy_votes > sell_votes and extension <= 1.20:
            side = "BUY"
        elif sell_votes >= 16 and sell_votes > buy_votes and extension <= 1.20:
            side = "SELL"
        else:
            side = "WAIT"

        return {
            "signal": side, "quality_score": quality_score,
            "indicator_count": 20, "buy_votes": buy_votes, "sell_votes": sell_votes,
            "neutral_votes": neutral_votes, "rsi": round(rsi(), 2),
            "adx": round(adx, 2), "atr": atr, "body_atr": round(body_atr, 3),
            "extension_atr": round(extension, 3), "price": closes[-1],
            "candleTime": rows[-1]["time"],
            "reason": ("Совпали " + str(dominant_votes) + "/20 индикаторов в сторону " + side + ".")
                if side in ("BUY", "SELL") else
                ("Недостаточно согласия: BUY " + str(buy_votes) + "/20, SELL " +
                 str(sell_votes) + "/20; требуется минимум 16/20.")
        }

    def _scan_best_market(self):
        """Rotate only through TradingView Forex pairs tradable at Pocket Option across 5s–1m."""
        markets = [m for m in (self._get_markets() or [])
                   if m.get("assetType") == "FOREX" and not str(m.get("symbol", "")).lower().endswith("_otc")]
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
                    raw = self._get_candles(symbol, timeframe, 1500)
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
                        "asset_type": market.get("assetType", "FOREX"),
                        "timeframe": timeframe, "signal": signal["signal"],
                        "quality_score": score, "buy_votes": signal.get("buy_votes"),
                        "sell_votes": signal.get("sell_votes"), "indicator_count": signal.get("indicator_count"),
                        "payout": payout,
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
                                " комбинаций Forex и таймфреймов: сильного сигнала пока нет. Продолжаем поиск.")
                        self._stop.wait(3)
                        continue
                    with self._lock:
                        self._state.update({
                            "asset": candidate["asset"], "timeframe": candidate["timeframe"],
                            "expiry_seconds": TIMEFRAME_SECONDS[candidate["timeframe"]],
                            "last_message": "Лучший рынок: " + candidate["asset"] + " · " +
                                candidate["timeframe"] + " · " + candidate["signal"] +
                                " · " + str(candidate.get("buy_votes")) + "/20 BUY · " +
                                str(candidate.get("sell_votes")) + "/20 SELL · " +
                                "OOS " + str(candidate["validation"].get("win_rate")) + "% (нужно ≥85%, минимум 30 сделок)." 
                        })
                    state = self.snapshot()
                    state["first_entry_pending"] = first_entry_check
                    raw_rows = self._get_candles(state["asset"], state["timeframe"], 1500)
                    rows = self._closed_candles(raw_rows, state["timeframe"])
                else:
                    raw_rows = self._get_candles(state["asset"], state["timeframe"], 1500)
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
                        self._state["last_message"] = "10 секунд после запуска прошло. Выполняем первую проверку Forex-сигнала."
                    state = self.snapshot()

                signal = self._quality_signal(rows)
                candle_key = state["asset"] + "|" + state["timeframe"] + "|" + str(signal.get("candleTime") or rows[-1].get("time"))
                with self._lock:
                    self._state["last_signal"] = {
                        "signal": signal.get("signal"),
                        "quality_score": signal.get("quality_score"),
                        "buy_votes": signal.get("buy_votes"), "sell_votes": signal.get("sell_votes"),
                        "indicator_count": signal.get("indicator_count"),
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
                confirm_raw = self._get_candles(state["asset"], state["timeframe"], 1500)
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
