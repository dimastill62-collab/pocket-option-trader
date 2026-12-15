"""Demo-only Pocket Option auto-trading worker for NOVA.

The worker refuses to start unless the connected broker session reports demo mode.
It uses a user-selected stake, one open trade at a time, and hard session limits.
"""
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

logger = logging.getLogger("nova.auto_agent")
from datetime import datetime, timezone
from trade_stats import TradeStatsStore
from signal_accuracy import walk_forward_validate

ENTRY_DELAY_SECONDS = 10
MIN_CLOSED_CANDLES = 120
MIN_QUALITY_SCORE = 80  # indicator confluence score; not a probability or win rate
MIN_VALIDATED_WIN_RATE = 85.0
MIN_VALIDATED_TRADES = 30

TIMEFRAME_SECONDS = {
    "5s": 5, "10s": 10, "15s": 15, "30s": 30, "45s": 45, "1m": 60,
    "2m": 120, "3m": 180, "5m": 300, "10m": 600, "15m": 900,
    "30m": 1800, "1h": 3600,
}
AUTO_SCAN_TIMEFRAMES = ("5s", "10s", "15s", "30s", "45s", "1m")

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
            "daily_loss_limit": 5.0, "profit_target": 5.0, "max_consecutive_losses": 3,
            "trades_today": 0, "wins": 0, "losses": 0, "draws": 0,
            "daily_loss": 0.0, "net_profit": 0.0, "consecutive_losses": 0, "open_trade": None,
            "last_signal": None, "last_candle": None, "last_trade_at": None,
            "last_message": "Агент остановлен. Нужна авторизованная DEMO-сессия.",
            "history": [], "started_at": None, "first_entry_due_at": None, "first_entry_pending": False,
            "auto_select": False, "stake": 1.0, "scan_offset": 0, "scanned_markets": 0,
            "scan_cycle_signature": None, "scan_cycle_scanned": 0,
            "scan_cycle_asset_offset": 0, "scan_cycle_market_count": 0,
            "scan_cycle_candidates": [], "scan_cycle_accuracy": {"pass": 0, "weak": 0, "insufficient": 0},
            "scan_cycle_complete": False, "last_full_scan_combinations": 0,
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
        persisted_history = self._stats_store.history(limit=30)
        if persisted_history:
            data["history"] = persisted_history
        data["performance"] = self._stats_store.summary(limit=30)
        data["performance_storage"] = self._stats_store.status
        return data

    def start(self, asset="AUTO", timeframe="AUTO", stake=1.0, auto_select=True, max_trades=5, profit_target=5.0):
        if auto_select:
            asset, timeframe = "AUTO", "AUTO"
        elif timeframe not in AUTO_SCAN_TIMEFRAMES:
            raise ValueError("Для агента доступны таймфреймы от 5 секунд до 1 минуты.")
        try:
            stake = round(float(stake), 2)
        except (TypeError, ValueError):
            raise ValueError("Укажи корректную сумму сделки в USD.")
        if not 1.0 <= stake <= 100.0:
            raise ValueError("Сумма одной DEMO-сделки должна быть от $1 до $100.")
        try:
            profit_target = round(float(profit_target), 2)
        except (TypeError, ValueError):
            raise ValueError("Укажи корректную цель прибыли в USD.")
        if not 1.0 <= profit_target <= 1000.0:
            raise ValueError("Цель прибыли должна быть от $1 до $1000.")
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
                "daily_loss_limit": round(stake * 5.0, 2), "profit_target": profit_target,
                "expiry_seconds": None if auto_select else TIMEFRAME_SECONDS[timeframe],
                "started_at": datetime.now(timezone.utc).isoformat(),
                "first_entry_due_at": time.time(),
                "first_entry_pending": True,
                "last_message": "DEMO подтверждён. Сканирование Forex и OTC начинается сразу; сделка откроется после прохождения фильтров и повторной проверки." if auto_select else "DEMO подтверждён. Первая проверка сигнала начинается сразу."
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

    @staticmethod
    def _read_balance(client):
        """Read only the broker-reported balance; missing values are treated as unavailable."""
        try:
            value = float(client.balance())
            return round(value, 2) if value >= 0 else None
        except Exception:
            return None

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
        """Evaluate 50 directional factors. Votes are confluence counts, never win probabilities."""
        factor_total = 50
        if len(rows) < MIN_CLOSED_CANDLES:
            return {
                "signal": "WAIT", "quality_score": 0, "indicator_count": factor_total,
                "available_factors": 0, "buy_votes": 0, "sell_votes": 0,
                "neutral_votes": 0, "unavailable_factors": factor_total, "factors": [],
                "reason": "Нужно минимум 120 закрытых свечей."
            }

        closes = [float(x["close"]) for x in rows]
        highs = [float(x["high"]) for x in rows]
        lows = [float(x["low"]) for x in rows]
        opens = [float(x["open"]) for x in rows]
        volumes = [max(0.0, float(x.get("volume") or x.get("vol") or 0.0)) for x in rows]
        typical = [(highs[j] + lows[j] + closes[j]) / 3.0 for j in range(len(rows))]
        n = len(rows)

        def mean(values, period):
            part = values[-period:]
            return sum(part) / len(part) if part else 0.0

        def stddev(values, period):
            part = values[-period:]
            if not part:
                return 0.0
            avg = mean(part, len(part))
            return (sum((x - avg) ** 2 for x in part) / len(part)) ** 0.5

        def wma(values, period):
            part = values[-period:]
            if not part:
                return 0.0
            weights = range(1, len(part) + 1)
            return sum(v * w for v, w in zip(part, weights)) / sum(weights)

        def ema_series(values, period):
            alpha = 2.0 / (period + 1.0)
            out, current = [], None
            for value in values:
                current = float(value) if current is None else alpha * float(value) + (1.0 - alpha) * current
                out.append(current)
            return out

        def rolling_high(values, period, exclude_last=False):
            part = values[-period-1:-1] if exclude_last else values[-period:]
            return max(part) if part else values[-1]

        def rolling_low(values, period, exclude_last=False):
            part = values[-period-1:-1] if exclude_last else values[-period:]
            return min(part) if part else values[-1]

        def direction(a, b, tolerance=1e-12):
            if a > b + tolerance:
                return 1
            if a < b - tolerance:
                return -1
            return 0

        def safe_div(a, b):
            return a / b if abs(b) > 1e-12 else 0.0

        e9 = ema_series(closes, 9)
        e12 = ema_series(closes, 12)
        e20 = ema_series(closes, 20)
        e21 = ema_series(closes, 21)
        e26 = ema_series(closes, 26)
        e50 = ema_series(closes, 50)
        e20_2 = ema_series(e20, 20)
        e20_3 = ema_series(e20_2, 20)
        dema20 = 2.0 * e20[-1] - e20_2[-1]
        tema20 = 3.0 * e20[-1] - 3.0 * e20_2[-1] + e20_3[-1]

        macd_line = [a - b for a, b in zip(e12, e26)]
        macd_signal = ema_series(macd_line, 9)
        macd_hist = [a - b for a, b in zip(macd_line, macd_signal)]

        true_ranges, plus_dm, minus_dm = [], [], []
        for j in range(1, n):
            up = highs[j] - highs[j - 1]
            down = lows[j - 1] - lows[j]
            true_ranges.append(max(highs[j] - lows[j], abs(highs[j] - closes[j - 1]),
                                   abs(lows[j] - closes[j - 1])))
            plus_dm.append(up if up > down and up > 0 else 0.0)
            minus_dm.append(down if down > up and down > 0 else 0.0)

        def wilder(values, period):
            if len(values) < period:
                return 0.0
            value = sum(values[:period]) / period
            for item in values[period:]:
                value = (value * (period - 1) + item) / period
            return value

        def wilder_series(values, period):
            """Wilder-smoothed series seeded by the first period's arithmetic mean."""
            values = list(values)
            out = [None] * len(values)
            if len(values) < period:
                return out
            current = sum(values[:period]) / period
            out[period - 1] = current
            for idx in range(period, len(values)):
                current = (current * (period - 1) + values[idx]) / period
                out[idx] = current
            return out

        atr_series = wilder_series(true_ranges, 14)
        plus_series = wilder_series(plus_dm, 14)
        minus_series = wilder_series(minus_dm, 14)
        atr14 = atr_series[-1] or 0.0
        plus14 = plus_series[-1] or 0.0
        minus14 = minus_series[-1] or 0.0
        pdi = 100.0 * safe_div(plus14, atr14)
        mdi = 100.0 * safe_div(minus14, atr14)
        dx_series = []
        for trv, pv, mv in zip(atr_series, plus_series, minus_series):
            if trv is None or pv is None or mv is None:
                continue
            p = 100.0 * safe_div(pv, trv)
            m = 100.0 * safe_div(mv, trv)
            dx_series.append(100.0 * safe_div(abs(p-m), p+m))
        adx_values = wilder_series(dx_series, 14)
        adx = (adx_values[-1] or 0.0) if adx_values else 0.0

        def rsi_series(values, period):
            changes = [values[idx] - values[idx - 1] for idx in range(1, len(values))]
            gains = [max(change, 0.0) for change in changes]
            losses = [max(-change, 0.0) for change in changes]
            avg_g = wilder_series(gains, period)
            avg_l = wilder_series(losses, period)
            result = [None] * len(values)
            for idx in range(len(changes)):
                gain, loss = avg_g[idx], avg_l[idx]
                if gain is None or loss is None:
                    continue
                result[idx + 1] = (100.0 if loss == 0 and gain else
                                   50.0 if loss == gain == 0 else
                                   100.0 - 100.0 / (1.0 + gain / loss))
            return result

        rsi7_series = rsi_series(closes, 7)
        rsi14_series = rsi_series(closes, 14)
        rsi21_series = rsi_series(closes, 21)
        rsi7, rsi14, rsi21 = rsi7_series[-1], rsi14_series[-1], rsi21_series[-1]
        rsi14 = rsi14 if rsi14 is not None else 50.0

        lo14, hi14 = rolling_low(lows, 14), rolling_high(highs, 14)
        stoch_k = 100.0 * safe_div(closes[-1] - lo14, hi14 - lo14)
        stoch_d = mean([
            100.0 * safe_div(closes[j] - rolling_low(lows[:j+1], 14),
                             rolling_high(highs[:j+1], 14) - rolling_low(lows[:j+1], 14))
            for j in range(max(13, n-3), n)
        ], 3)
        rsi_hist = [value for value in rsi14_series[-14:] if value is not None]
        if len(rsi_hist) >= 2:
            srsi_min, srsi_max = min(rsi_hist), max(rsi_hist)
            stoch_rsi = 100.0 * safe_div(rsi_hist[-1] - srsi_min, srsi_max - srsi_min)
            prev_stoch_rsi = 100.0 * safe_div(rsi_hist[-2] - srsi_min, srsi_max - srsi_min)
        else:
            stoch_rsi = prev_stoch_rsi = 50.0

        tp_mean = mean(typical, 20)
        mean_dev = mean([abs(x - tp_mean) for x in typical[-20:]], 20)
        cci = safe_div(typical[-1] - tp_mean, 0.015 * mean_dev)
        williams_r = -100.0 * safe_div(hi14 - closes[-1], hi14 - lo14)
        roc10 = 100.0 * safe_div(closes[-1] - closes[-11], closes[-11])
        momentum10 = closes[-1] - closes[-11]

        # Ultimate Oscillator: buying pressure / true range at 7, 14 and 28 bars.
        bp, tr = [], []
        for j in range(1, n):
            floor = min(lows[j], closes[j-1])
            ceiling = max(highs[j], closes[j-1])
            bp.append(closes[j] - floor)
            tr.append(ceiling - floor)
        def avg_ratio(period):
            return safe_div(sum(bp[-period:]), sum(tr[-period:]))
        ultimate = 100.0 * (4.0 * avg_ratio(7) + 2.0 * avg_ratio(14) + avg_ratio(28)) / 7.0

        trix1 = ema_series(closes, 15)
        trix2 = ema_series(trix1, 15)
        trix3 = ema_series(trix2, 15)
        trix = 100.0 * safe_div(trix3[-1] - trix3[-2], trix3[-2])
        ppo = 100.0 * safe_div(e12[-1] - e26[-1], e26[-1])
        ao = mean(typical, 5) - mean(typical, 34)

        bb_mid = mean(closes, 20)
        bb_sd = stddev(closes, 20)
        bb_upper, bb_lower = bb_mid + 2.0 * bb_sd, bb_mid - 2.0 * bb_sd
        bb_percent = safe_div(closes[-1] - bb_lower, bb_upper - bb_lower)
        bb_width = safe_div(bb_upper - bb_lower, bb_mid)
        prev_bb_mid = mean(closes[:-1], 20)
        prev_bb_sd = stddev(closes[:-1], 20)
        prev_bb_width = safe_div(4.0 * prev_bb_sd, prev_bb_mid)

        keltner_mid = e20[-1]
        keltner_upper, keltner_lower = keltner_mid + 1.5 * atr14, keltner_mid - 1.5 * atr14
        donchian_hi = rolling_high(highs, 20, exclude_last=True)
        donchian_lo = rolling_low(lows, 20, exclude_last=True)
        atr_prev = wilder(true_ranges[:-1], 14)
        std_now, std_prev = stddev(closes, 20), stddev(closes[:-1], 20)
        range_series = [highs[j] - lows[j] for j in range(n)]
        range_ema = ema_series(range_series, 10)
        chaikin_vol = 100.0 * safe_div(range_ema[-1] - range_ema[-11], range_ema[-11]) if len(range_ema) > 11 else 0.0
        log_returns = [((closes[j] / closes[j-1]) - 1.0) for j in range(1, n)]
        hist_vol = stddev(log_returns, 10)
        hist_vol_prev = stddev(log_returns[:-1], 10)

        # Volume-derived factors are unavailable unless the broker supplies real,
        # positive volume for the recent window. Never fabricate tick volume.
        volume_available = len(volumes) >= 30 and all(v > 0 for v in volumes[-30:])
        volume_votes = []
        if volume_available:
            obv = [0.0]
            ad_line = [0.0]
            for j in range(1, n):
                obv.append(obv[-1] + (volumes[j] if closes[j] > closes[j-1] else
                                      -volumes[j] if closes[j] < closes[j-1] else 0.0))
                multiplier = safe_div((closes[j] - lows[j]) - (highs[j] - closes[j]),
                                      highs[j] - lows[j])
                ad_line.append(ad_line[-1] + multiplier * volumes[j])
            pos_flow = neg_flow = 0.0
            for j in range(n-14, n):
                flow = typical[j] * volumes[j]
                if typical[j] > typical[j-1]:
                    pos_flow += flow
                elif typical[j] < typical[j-1]:
                    neg_flow += flow
            mfi = 50.0 if pos_flow == 0 and neg_flow == 0 else 100.0 if neg_flow == 0 else 100.0 - 100.0 / (1.0 + pos_flow / neg_flow)
            vol_sum = sum(volumes[-20:])
            vwap = safe_div(sum(typical[j] * volumes[j] for j in range(n-20, n)), vol_sum)
            cmf_num = sum(safe_div((closes[j] - lows[j]) - (highs[j] - closes[j]),
                                   highs[j] - lows[j]) * volumes[j] for j in range(n-20, n))
            cmf = safe_div(cmf_num, vol_sum)
            force = [(closes[j] - closes[j-1]) * volumes[j] for j in range(1, n)]
            force_ema = ema_series(force, 13)[-1]
            emv = []
            for j in range(1, n):
                midpoint_move = ((highs[j] + lows[j]) / 2.0) - ((highs[j-1] + lows[j-1]) / 2.0)
                box_ratio = safe_div(volumes[j] / 1_000_000.0, max(highs[j] - lows[j], 1e-12))
                emv.append(safe_div(midpoint_move, box_ratio))
            vol_osc = 100.0 * safe_div(mean(volumes, 5) - mean(volumes, 20), mean(volumes, 20))
            vol_roc = 100.0 * safe_div(volumes[-1] - volumes[-11], volumes[-11])
            volume_votes = [
                direction(obv[-1], obv[-6]),                 # 33 OBV
                direction(closes[-1], vwap),                 # 34 VWAP
                direction(ad_line[-1], ad_line[-6]),         # 35 Accumulation / Distribution
                direction(cmf, 0.0),                         # 36 Chaikin Money Flow
                direction(force_ema, 0.0),                   # 37 Force Index
                direction(emv[-1], 0.0),                     # 38 Ease of Movement
                direction(vol_osc, 0.0),                     # 39 Volume Oscillator
                direction(vol_roc, 0.0),                     # 40 Volume ROC
            ]
        else:
            volume_votes = [None] * 8

        # Trend structure / price action.
        high52, low52 = rolling_high(highs, 52), rolling_low(lows, 52)
        tenkan = (rolling_high(highs, 9) + rolling_low(lows, 9)) / 2.0
        kijun = (rolling_high(highs, 26) + rolling_low(lows, 26)) / 2.0
        span_a = (tenkan + kijun) / 2.0
        span_b = (high52 + low52) / 2.0
        cloud_top, cloud_bottom = max(span_a, span_b), min(span_a, span_b)

        # Parabolic SAR with standard 0.02 step / 0.20 maximum acceleration.
        bull = closes[1] >= closes[0]
        sar = lows[0] if bull else highs[0]
        extreme = highs[0] if bull else lows[0]
        af = 0.02
        for j in range(1, n):
            candidate_sar = sar + af * (extreme - sar)
            if bull:
                candidate_sar = min(candidate_sar, lows[j-1], lows[j-2] if j >= 2 else lows[j-1])
                if lows[j] < candidate_sar:
                    bull, sar, extreme, af = False, extreme, lows[j], 0.02
                else:
                    sar = candidate_sar
                    if highs[j] > extreme:
                        extreme, af = highs[j], min(0.20, af + 0.02)
            else:
                candidate_sar = max(candidate_sar, highs[j-1], highs[j-2] if j >= 2 else highs[j-1])
                if highs[j] > candidate_sar:
                    bull, sar, extreme, af = True, extreme, highs[j], 0.02
                else:
                    sar = candidate_sar
                    if lows[j] < extreme:
                        extreme, af = lows[j], min(0.20, af + 0.02)
        psar_vote = 1 if closes[-1] > sar else -1 if closes[-1] < sar else 0

        # Aroon oscillator.
        aroon_period = 25
        high_idx = max(range(n-aroon_period, n), key=lambda j: highs[j])
        low_idx = min(range(n-aroon_period, n), key=lambda j: lows[j])
        aroon_up = 100.0 * (aroon_period - (n - 1 - high_idx)) / aroon_period
        aroon_down = 100.0 * (aroon_period - (n - 1 - low_idx)) / aroon_period

        # Supertrend state using ATR(14) bands.
        st_dir = 1
        upper_band = lower_band = (highs[0] + lows[0]) / 2.0
        final_upper = final_lower = 0.0
        for j in range(1, n):
            mid = (highs[j] + lows[j]) / 2.0
            local_atr = wilder(true_ranges[max(0, j-14):j], 14) if j >= 15 else atr14
            basic_upper, basic_lower = mid + 3.0 * local_atr, mid - 3.0 * local_atr
            final_upper = basic_upper if j == 1 or basic_upper < upper_band or closes[j-1] > upper_band else upper_band
            final_lower = basic_lower if j == 1 or basic_lower > lower_band or closes[j-1] < lower_band else lower_band
            if st_dir > 0 and closes[j] < final_lower:
                st_dir = -1
            elif st_dir < 0 and closes[j] > final_upper:
                st_dir = 1
            upper_band, lower_band = final_upper, final_lower

        # Heikin-Ashi candles use the recursive prior HA open/close, not
        # an average of the last two raw candle bodies.
        ha_opens = [(opens[0] + closes[0]) / 2.0]
        ha_closes = [(opens[0] + highs[0] + lows[0] + closes[0]) / 4.0]
        for j in range(1, n):
            ha_opens.append((ha_opens[-1] + ha_closes[-1]) / 2.0)
            ha_closes.append((opens[j] + highs[j] + lows[j] + closes[j]) / 4.0)
        ha_vote = direction(ha_closes[-1], ha_opens[-1])

        # Pivot, support/resistance and recent fractal levels.
        pivot = (highs[-2] + lows[-2] + closes[-2]) / 3.0
        support = min(lows[-20:-1])
        resistance = max(highs[-20:-1])
        fractal_high = max(highs[-5:-1])
        fractal_low = min(lows[-5:-1])
        body = closes[-1] - opens[-1]
        candle_range = max(highs[-1] - lows[-1], 1e-12)
        upper_wick = highs[-1] - max(opens[-1], closes[-1])
        lower_wick = min(opens[-1], closes[-1]) - lows[-1]
        bullish_engulf = closes[-1] > opens[-1] and closes[-2] < opens[-2] and opens[-1] <= closes[-2] and closes[-1] >= opens[-2]
        bearish_engulf = closes[-1] < opens[-1] and closes[-2] > opens[-2] and opens[-1] >= closes[-2] and closes[-1] <= opens[-2]
        bullish_pin = lower_wick >= 2.0 * max(abs(body), 1e-12) and upper_wick <= candle_range * 0.25 and closes[-1] > opens[-1]
        bearish_pin = upper_wick >= 2.0 * max(abs(body), 1e-12) and lower_wick <= candle_range * 0.25 and closes[-1] < opens[-1]
        bullish_fvg = lows[-1] > highs[-3]
        bearish_fvg = highs[-1] < lows[-3]

        # Fibonacci retracement direction in the current 50-bar swing.
        swing_high, swing_low = rolling_high(highs, 50), rolling_low(lows, 50)
        swing_mid = swing_low + (swing_high - swing_low) * 0.618
        up_swing = closes[-1] >= closes[-50]
        fib_vote = 1 if up_swing and closes[-1] >= swing_mid else -1 if not up_swing and closes[-1] <= swing_high - (swing_high - swing_low) * 0.618 else 0

        # ZigZag proxy: compare the latest two local swing highs and lows.
        recent_high = max(highs[-10:])
        prior_high = max(highs[-20:-10])
        recent_low = min(lows[-10:])
        prior_low = min(lows[-20:-10])
        zigzag_vote = 1 if recent_high > prior_high and recent_low > prior_low else -1 if recent_high < prior_high and recent_low < prior_low else 0

        # 50 factors, in stable documented order.
        votes = [
            direction(mean(closes, 20), mean(closes, 50)),                 # 1 SMA
            direction(e9[-1], e21[-1]),                                    # 2 EMA
            direction(wma(closes, 20), wma(closes, 50)),                    # 3 WMA
            direction(wma([2*wma(closes[:j+1], 8)-wma(closes[:j+1], 16)
                           for j in range(n)], 4),
                      wma([2*wma(closes[:j+1], 16)-wma(closes[:j+1], 32)
                           for j in range(n)], 6)),                       # 4 HMA proxy
            direction(
                safe_div(sum(closes[j] * volumes[j] for j in range(n-20, n)), sum(volumes[-20:])),
                safe_div(sum(closes[j] * volumes[j] for j in range(n-50, n)), sum(volumes[-50:]))
            ) if volume_available else None,                               # 5 VWMA
            direction(dema20, closes[-1]),                                # 6 DEMA
            direction(tema20, closes[-1]),                                # 7 TEMA
            direction(macd_hist[-1], 0.0),                                 # 8 MACD
            direction(pdi, mdi) if adx >= 18.0 else 0,                    # 9 ADX / DI
            direction(aroon_up, aroon_down),                              # 10 Aroon
            1 if closes[-1] > cloud_top and tenkan > kijun else
                -1 if closes[-1] < cloud_bottom and tenkan < kijun else 0, # 11 Ichimoku
            psar_vote,                                                     # 12 Parabolic SAR
            direction(rsi14, 50.0) if 30.0 < rsi14 < 70.0 else 0,        # 13 RSI
            direction(stoch_k, stoch_d),                                   # 14 Stochastic
            direction(stoch_rsi, prev_stoch_rsi),                         # 15 Stoch RSI
            direction(cci, 0.0),                                           # 16 CCI
            direction(williams_r, -50.0),                                  # 17 Williams %R
            direction(roc10, 0.0),                                         # 18 ROC
            direction(momentum10, 0.0),                                    # 19 Momentum
            direction(mfi, 50.0) if volume_available else None,           # 20 MFI
            direction(ultimate, 50.0),                                     # 21 Ultimate Oscillator
            direction(trix, 0.0),                                          # 22 TRIX
            direction(ppo, 0.0),                                           # 23 PPO
            direction(ao, 0.0),                                            # 24 Awesome Oscillator
            direction(bb_percent, 0.5),                                    # 25 Bollinger Bands
            direction(body, 0.0) if abs(body) >= 0.15*max(atr14, 1e-12) else 0, # 26 ATR impulse
            direction(closes[-1], keltner_mid),                            # 27 Keltner
            1 if closes[-1] > donchian_hi else -1 if closes[-1] < donchian_lo else 0, # 28 Donchian
            direction(closes[-1], closes[-2]) if std_now > std_prev else 0, # 29 StdDev expansion confirms price direction only while expanding
            direction(closes[-1], closes[-2]) if chaikin_vol > 0 else 0, # 30 Chaikin Volatility confirms direction only while range expands
            direction(closes[-1], closes[-2]) if hist_vol > hist_vol_prev else 0, # 31 Historical Volatility confirms direction only while volatility expands
            direction(closes[-1], bb_mid) if bb_width > prev_bb_width else 0, # 32 Bollinger Bandwidth confirms trend only while bands expand
            *volume_votes,                                                  # 33-40 Volume / money flow
            fib_vote,                                                       # 41 Fibonacci
            direction(closes[-1], pivot),                                   # 42 Pivot Points
            1 if closes[-1] > resistance else -1 if closes[-1] < support else 0, # 43 Support / Resistance
            1 if closes[-1] > fractal_high else -1 if closes[-1] < fractal_low else 0, # 44 Fractals
            zigzag_vote,                                                    # 45 ZigZag
            st_dir,                                                         # 46 Supertrend
            ha_vote,                                                        # 47 Heikin Ashi
            1 if bullish_engulf else -1 if bearish_engulf else 0,          # 48 Engulfing
            1 if bullish_pin else -1 if bearish_pin else 0,                # 49 Pin Bar
            1 if bullish_fvg else -1 if bearish_fvg else 0,                # 50 Fair Value Gap
        ]

        factor_names = ["SMA (20/50)","EMA (9/21)","WMA (20/50)","HMA proxy","VWMA","DEMA","TEMA","MACD histogram","ADX / DI","Aroon","Ichimoku Cloud","Parabolic SAR","RSI (14)","Stochastic","Stochastic RSI","CCI","Williams %R","ROC (10)","Momentum (10)","MFI","Ultimate Oscillator","TRIX","PPO","Awesome Oscillator","Bollinger %B","ATR impulse","Keltner Channel","Donchian Channel","StdDev expansion","Chaikin Volatility","Historical Volatility","Bollinger Bandwidth","OBV","VWAP","Accumulation / Distribution","Chaikin Money Flow","Force Index","Ease of Movement","Volume Oscillator","Volume ROC","Fibonacci 61.8%","Pivot Points","Support / Resistance","Fractals","ZigZag","Supertrend","Heikin-Ashi","Engulfing","Pin Bar","Fair Value Gap"]
        factor_details = [
            {"id": index + 1, "name": name,
             "vote": "BUY" if vote == 1 else "SELL" if vote == -1 else "NEUTRAL" if vote == 0 else "UNAVAILABLE"}
            for index, (name, vote) in enumerate(zip(factor_names, votes))
        ]
        buy_votes = sum(1 for vote in votes if vote == 1)
        sell_votes = sum(1 for vote in votes if vote == -1)
        neutral_votes = sum(1 for vote in votes if vote == 0)
        unavailable = sum(1 for vote in votes if vote is None)
        available = factor_total - unavailable
        dominant_votes = max(buy_votes, sell_votes)
        quality_score = int(round(dominant_votes * 100.0 / max(available, 1)))
        extension = abs(closes[-1] - e21[-1]) / max(atr14, 1e-12)

        if available < 40:
            side = "WAIT"
            reason = "Доступно только " + str(available) + "/50 факторов; требуется минимум 40."
        elif buy_votes >= 40 and sell_votes <= 5 and extension <= 1.50:
            side = "BUY"
            reason = "BUY: " + str(buy_votes) + "/50 факторов за рост, " + str(sell_votes) + " против."
        elif sell_votes >= 40 and buy_votes <= 5 and extension <= 1.50:
            side = "SELL"
            reason = "SELL: " + str(sell_votes) + "/50 факторов за снижение, " + str(buy_votes) + " против."
        else:
            side = "WAIT"
            reason = ("Нет порога 40/50: BUY " + str(buy_votes) + ", SELL " +
                      str(sell_votes) + ", доступно " + str(available) + "/50; " +
                      ("цена слишком удалена от EMA21." if extension > 1.50 else "ожидаем согласования факторов."))

        return {
            "signal": side, "quality_score": quality_score,
            "indicator_count": factor_total, "available_factors": available,
            "buy_votes": buy_votes, "sell_votes": sell_votes,
            "neutral_votes": neutral_votes, "unavailable_factors": unavailable,
            "factors": factor_details,
            "rsi": round(rsi14, 2), "adx": round(adx, 2), "atr": atr14,
            "body_atr": round(safe_div(body, atr14), 3),
            "extension_atr": round(extension, 3), "price": closes[-1],
            "candleTime": rows[-1].get("time"),
            "reason": reason
        }

    @staticmethod
    def _candles_are_fresh(rows, timeframe):
        """Reject stale broker history before ranking or submitting an order."""
        if not rows:
            return False
        seconds = TIMEFRAME_SECONDS[timeframe]
        try:
            last_close = float(rows[-1]["time"]) + seconds
            return time.time() - last_close <= max(15, seconds * 3)
        except (KeyError, TypeError, ValueError):
            return False

    def _scan_initial_m1(self):
        """Fast first-entry pass: evaluate real broker-native M1 candles across Forex + OTC.

        This avoids waiting for 120 short bars that can only accumulate from live ticks.
        It does not manufacture short candles or bypass the 50-factor / freshness gates.
        """
        markets = [m for m in (self._get_markets() or [])
                   if m.get("assetType") in ("FOREX", "OTC") and m.get("symbol")]
        if not markets:
            return None, 0

        def evaluate(market):
            symbol = market["symbol"]
            try:
                raw = self._get_candles(symbol, "1m", 300)
                rows = self._closed_candles(raw, "1m")
                if len(rows) < MIN_CLOSED_CANDLES or not self._candles_are_fresh(rows, "1m"):
                    return None
                signal = self._quality_signal(rows)
                if (signal.get("signal") not in ("BUY", "SELL") or
                        int(signal.get("quality_score") or 0) < MIN_QUALITY_SCORE):
                    return None
                validation = walk_forward_validate(
                    rows, self._quality_signal, timeframe="1m",
                    required_side=signal.get("signal")
                )
                if validation.get("status") == "WEAK":
                    return None
                live_row = next((x for x in self._stats_store.summary(limit=500)
                                 if x.get("asset") == symbol and x.get("timeframe") == "1m"), None)
                live_resolved = int(live_row.get("wins", 0) + live_row.get("losses", 0)) if live_row else 0
                if (live_resolved >= MIN_VALIDATED_TRADES and
                        float(live_row.get("win_rate") or 0) < MIN_VALIDATED_WIN_RATE):
                    return None
                try:
                    payout = float(market.get("payout")) if market.get("payout") is not None else None
                except (TypeError, ValueError):
                    payout = None
                rank = (int(signal.get("quality_score") or 0) +
                        min(max(payout or 0.0, 0.0), 100.0) / 20.0 +
                        min(float(validation.get("win_rate") or 0), 100.0) / 100.0)
                return {
                    "asset": symbol, "name": market.get("name", symbol),
                    "asset_type": market.get("assetType", "FOREX"),
                    "timeframe": "1m", "signal": signal["signal"],
                    "quality_score": int(signal.get("quality_score") or 0),
                    "buy_votes": signal.get("buy_votes"), "sell_votes": signal.get("sell_votes"),
                    "indicator_count": signal.get("indicator_count"),
                    "available_factors": signal.get("available_factors"),
                    "neutral_votes": signal.get("neutral_votes"), "payout": payout,
                    "validation": validation,
                    "live_win_rate": live_row.get("win_rate") if live_row else None,
                    "live_resolved_trades": live_resolved,
                    "price": signal.get("price"), "candleTime": signal.get("candleTime"),
                    "rank": round(rank, 2)
                }
            except Exception as exc:
                logger.warning("Initial M1 scan failed for %s: %s", symbol, str(exc)[:160])
                return None

        candidates = []
        # Bounded parallelism shortens the first pass without flooding the broker socket.
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(evaluate, market) for market in markets]
            for future in as_completed(futures):
                if self._stop.is_set():
                    break
                candidate = future.result()
                if candidate:
                    candidates.append(candidate)

        best = max(candidates, key=lambda item: item.get("rank", 0), default=None)
        with self._lock:
            self._state["scan_cycle_market_count"] = len(markets)
            self._state["scan_cycle_scanned"] = len(markets)
            self._state["last_full_scan_combinations"] = len(markets)
            self._state["best_candidate"] = dict(best) if best else None
            self._state["accuracy_summary"] = {
                "pass": sum(x["validation"].get("status") == "PASS" for x in candidates),
                "weak": 0,
                "insufficient": sum(x["validation"].get("status") == "INSUFFICIENT_SAMPLE" for x in candidates)
            }
        logger.info("Initial M1 scan complete: assets=%s candidates=%s best=%s",
                    len(markets), len(candidates), best.get("asset") if best else None)
        return best, len(markets)

    def _scan_best_market(self):
        """Scan the complete Forex + OTC catalogue across six broker-native timeframes.

        Work is split into small asset batches. Candidates are accumulated across
        batches; no asset is eligible for entry until the entire active catalogue
        has been checked in the current cycle.
        """
        markets = [m for m in (self._get_markets() or [])
                   if m.get("assetType") in ("FOREX", "OTC") and m.get("symbol")]
        if not markets:
            with self._lock:
                self._state.update({
                    "scan_offset": 0, "scan_cycle_signature": None,
                    "scan_cycle_scanned": 0, "scan_cycle_asset_offset": 0,
                    "scan_cycle_market_count": 0, "scan_cycle_candidates": [],
                    "scan_cycle_complete": False, "best_candidate": None
                })
            return None, 0

        signature = "|".join(str(m["symbol"]) for m in markets)
        batch_size = min(12, len(markets))
        with self._lock:
            if self._state.get("scan_cycle_signature") != signature:
                self._state.update({
                    "scan_offset": 0, "scan_cycle_signature": signature,
                    "scan_cycle_scanned": 0, "scan_cycle_asset_offset": 0,
                    "scan_cycle_market_count": len(markets), "scan_cycle_candidates": [],
                    "scan_cycle_accuracy": {"pass": 0, "weak": 0, "insufficient": 0},
                    "scan_cycle_complete": False, "best_candidate": None
                })
            offset = int(self._state.get("scan_offset", 0)) % len(markets)
            prior_candidates = list(self._state.get("scan_cycle_candidates") or [])
            prior_scanned = int(self._state.get("scan_cycle_scanned", 0))
            prior_accuracy = dict(self._state.get("scan_cycle_accuracy") or
                                  {"pass": 0, "weak": 0, "insufficient": 0})

        batch = markets[offset:offset + batch_size]
        batch_candidates = []
        scanned = 0
        accuracy_counts = {"pass": 0, "weak": 0, "insufficient": 0}
        for market in batch:
            if self._stop.is_set():
                break
            symbol = market["symbol"]
            for timeframe in AUTO_SCAN_TIMEFRAMES:
                if self._stop.is_set():
                    break
                scanned += 1
                try:
                    raw = self._get_candles(symbol, timeframe, 300)
                    rows = self._closed_candles(raw, timeframe)
                    if len(rows) < MIN_CLOSED_CANDLES or not self._candles_are_fresh(rows, timeframe):
                        continue
                    signal = self._quality_signal(rows)
                    if signal.get("signal") not in ("BUY", "SELL"):
                        continue
                    score = int(signal.get("quality_score") or 0)
                    if score < MIN_QUALITY_SCORE:
                        continue

                    deep_raw = self._get_candles(symbol, timeframe, 1500, deep=True)
                    deep_rows = self._closed_candles(deep_raw, timeframe)
                    if (len(deep_rows) < MIN_CLOSED_CANDLES or
                            not self._candles_are_fresh(deep_rows, timeframe)):
                        accuracy_counts["insufficient"] += 1
                        continue
                    deep_signal = self._quality_signal(deep_rows)
                    if (deep_signal.get("signal") != signal.get("signal") or
                            int(deep_signal.get("quality_score") or 0) < MIN_QUALITY_SCORE):
                        continue
                    signal = deep_signal
                    score = int(signal.get("quality_score") or 0)
                    validation = walk_forward_validate(
                        deep_rows, self._quality_signal, timeframe=timeframe,
                        required_side=signal.get("signal")
                    )
                    status = validation.get("status")
                    if status == "PASS":
                        accuracy_counts["pass"] += 1
                    elif status == "WEAK":
                        accuracy_counts["weak"] += 1
                        continue
                    else:
                        # Insufficient OOS sample is not evidence of poor performance.
                        # Keep candidate eligible but mark it unvalidated; WEAK stays blocked.
                        accuracy_counts["insufficient"] += 1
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
                    batch_candidates.append({
                        "asset": symbol, "name": market.get("name", symbol),
                        "asset_type": market.get("assetType", "FOREX"),
                        "timeframe": timeframe, "signal": signal["signal"],
                        "quality_score": score, "buy_votes": signal.get("buy_votes"),
                        "sell_votes": signal.get("sell_votes"), "indicator_count": signal.get("indicator_count"),
                        "available_factors": signal.get("available_factors"),
                        "neutral_votes": signal.get("neutral_votes"), "payout": payout,
                        "validation": validation,
                        "live_win_rate": live_row.get("win_rate") if live_row else None,
                        "live_resolved_trades": live_resolved,
                        "price": signal.get("price"), "candleTime": signal.get("candleTime"),
                        "rank": round(score + payout_bonus + min(validation.get("win_rate") or 0, 100) / 100.0, 2)
                    })
                except Exception as exc:
                    logger.warning("Auto-scan failed for %s %s: %s", symbol, timeframe, str(exc)[:220])
                    continue

        cycle_candidates = prior_candidates + batch_candidates
        cycle_accuracy = {key: prior_accuracy.get(key, 0) + accuracy_counts.get(key, 0)
                          for key in ("pass", "weak", "insufficient")}
        cycle_scanned = prior_scanned + scanned
        next_offset = offset + len(batch)
        cycle_complete = next_offset >= len(markets)
        best = max(cycle_candidates, key=lambda item: item.get("rank", 0), default=None)

        with self._lock:
            self._state["scanned_markets"] = scanned
            self._state["scan_cycle_scanned"] = cycle_scanned
            self._state["scan_cycle_asset_offset"] = min(next_offset, len(markets))
            self._state["scan_cycle_market_count"] = len(markets)
            self._state["scan_cycle_complete"] = cycle_complete
            self._state["accuracy_summary"] = dict(cycle_accuracy)
            if cycle_complete:
                self._state["last_full_scan_combinations"] = cycle_scanned
                self._state["scan_offset"] = 0
                self._state["scan_cycle_scanned"] = 0
                self._state["scan_cycle_asset_offset"] = 0
                self._state["scan_cycle_candidates"] = []
                self._state["scan_cycle_accuracy"] = {"pass": 0, "weak": 0, "insufficient": 0}
                self._state["scan_cycle_complete"] = True
                self._state["best_candidate"] = dict(best) if best else None
            else:
                self._state["scan_offset"] = next_offset
                self._state["scan_cycle_candidates"] = cycle_candidates
                self._state["scan_cycle_accuracy"] = cycle_accuracy
                self._state["best_candidate"] = dict(best) if best else None
        return (best if cycle_complete else None), scanned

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
                    if first_entry_check:
                        candidate, scanned = self._scan_initial_m1()
                    else:
                        candidate, scanned = self._scan_best_market()
                    if self._stop.is_set():
                        break
                    if not candidate:
                        cycle = self.snapshot()
                        with self._lock:
                            self._state["first_entry_pending"] = False
                            if cycle.get("scan_cycle_complete"):
                                self._state["last_message"] = (
                                    "Полный проход каталога завершён: " +
                                    str(cycle.get("last_full_scan_combinations", 0)) +
                                    " проверок актив × таймфрейм. Подходящего сигнала нет; ждём следующий цикл."
                                )
                                self._state["scan_cycle_complete"] = False
                            else:
                                self._state["last_message"] = (
                                    "Поиск лучшего актива: проверено " +
                                    str(cycle.get("scan_cycle_asset_offset", 0)) + "/" +
                                    str(cycle.get("scan_cycle_market_count", 0)) +
                                    " активов · " + str(cycle.get("scan_cycle_scanned", 0)) +
                                    " комбинаций. Ждём завершения полного прохода каталога."
                                )
                        self._stop.wait(2)
                        continue
                    with self._lock:
                        self._state.update({
                            "asset": candidate["asset"], "timeframe": candidate["timeframe"],
                            "expiry_seconds": TIMEFRAME_SECONDS[candidate["timeframe"]],
                            "last_message": "Лучший рынок: " + candidate["asset"] + " · " +
                                candidate["timeframe"] + " · " + candidate["signal"] +
                                " · " + str(candidate.get("buy_votes")) + "/50 BUY · " +
                                str(candidate.get("sell_votes")) + "/50 SELL · " +
                                (("OOS PASS " + str(candidate["validation"].get("win_rate")) + "%") if candidate["validation"].get("status") == "PASS" else "OOS: мало исторических исходов; текущие фильтры сигнала обязательны.") 
                        })
                    state = self.snapshot()
                    state["first_entry_pending"] = first_entry_check
                    if first_entry_check:
                        # Initial candidate was already validated on the broker's
                        # native M1 history; avoid a slow multi-page deep-history fetch.
                        raw_rows = self._get_candles(state["asset"], state["timeframe"], 300)
                    else:
                        raw_rows = self._get_candles(
                            state["asset"], state["timeframe"], 1500, deep=True
                        )
                    rows = self._closed_candles(raw_rows, state["timeframe"])
                else:
                    # Manual mode also starts with a cheap recent window. It will
                    # request deep broker history only after a strong signal appears.
                    raw_rows = self._get_candles(state["asset"], state["timeframe"], 300)
                    rows = self._closed_candles(raw_rows, state["timeframe"])
                if len(rows) < MIN_CLOSED_CANDLES or not self._candles_are_fresh(rows, state["timeframe"]):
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
                        self._state["last_message"] = "Запуск подтверждён. Выполняем первую проверку Forex/OTC-сигнала."
                    state = self.snapshot()

                signal = self._quality_signal(rows)
                if (
                    not state.get("auto_select") and
                    signal.get("signal") in ("BUY", "SELL") and
                    int(signal.get("quality_score") or 0) >= MIN_QUALITY_SCORE
                ):
                    deep_raw = self._get_candles(
                        state["asset"], state["timeframe"], 1500, deep=True
                    )
                    deep_rows = self._closed_candles(deep_raw, state["timeframe"])
                    if len(deep_rows) >= MIN_CLOSED_CANDLES:
                        rows = deep_rows
                        signal = self._quality_signal(rows)
                    else:
                        with self._lock:
                            self._state["last_message"] = (
                                "Сильный сигнал найден, но глубокая история Pocket Option "
                                "недоступна: " + str(len(deep_rows)) + "/120 свечей. Вход заблокирован."
                            )
                        self._stop.wait(3)
                        continue

                # A measured WEAK OOS result blocks entry. If the history is too
                # short to produce 30 resolved OOS outcomes, current live signal
                # quality and the mandatory repeat-check remain the entry gates.
                # The 50-factor vote score is confluence, not a win probability.
                validation = None
                if signal.get("signal") in ("BUY", "SELL"):
                    if state.get("auto_select"):
                        candidate = state.get("best_candidate") or {}
                        validation = candidate.get("validation")
                    else:
                        validation = walk_forward_validate(
                            rows, self._quality_signal, timeframe=state["timeframe"],
                            required_side=signal.get("signal")
                        )
                    if not validation or validation.get("status") not in ("PASS", "INSUFFICIENT_SAMPLE"):
                        with self._lock:
                            self._state["last_message"] = (
                                "Сигнал " + signal.get("signal", "") + " найден, но историческая проверка показала слабый результат. "
                                "OOS: " + str((validation or {}).get("win_rate")) + "%, "
                                "разрешённых исходов: " + str((validation or {}).get("wins", 0) + (validation or {}).get("losses", 0)) + "."
                            )
                        self._stop.wait(3)
                        continue
                    live_row = next((x for x in self._stats_store.summary(limit=500)
                                     if x.get("asset") == state["asset"] and
                                     x.get("timeframe") == state["timeframe"]), None)
                    live_resolved = int(live_row.get("wins", 0) + live_row.get("losses", 0)) if live_row else 0
                    if (live_resolved >= MIN_VALIDATED_TRADES and
                            float(live_row.get("win_rate") or 0) < MIN_VALIDATED_WIN_RATE):
                        with self._lock:
                            self._state["last_message"] = (
                                "Вход заблокирован: фактическая DEMO-проходимость " +
                                str(live_row.get("win_rate")) + "% ниже 85% на " +
                                str(live_resolved) + " сделках."
                            )
                        self._stop.wait(3)
                        continue

                candle_key = state["asset"] + "|" + state["timeframe"] + "|" + str(signal.get("candleTime") or rows[-1].get("time"))
                with self._lock:
                    self._state["last_signal"] = {
                        "signal": signal.get("signal"),
                        "quality_score": signal.get("quality_score"),
                        "buy_votes": signal.get("buy_votes"), "sell_votes": signal.get("sell_votes"),
                        "indicator_count": signal.get("indicator_count"),
                        "available_factors": signal.get("available_factors"),
                        "rsi": signal.get("rsi"), "adx": signal.get("adx"),
                        "validation_status": (validation or {}).get("status"),
                        "historical_win_rate": (validation or {}).get("win_rate"),
                        "validated_trades": (validation or {}).get("wins", 0) + (validation or {}).get("losses", 0),
                        "validation_side": (validation or {}).get("required_side"),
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
                with self._lock:
                    self._state["last_message"] = (
                        ("Первая проверка: " if first_entry_check else "") +
                        signal["signal"] + " (" + str(signal["quality_score"]) +
                        "/100). Повторная проверка через 10 секунд перед DEMO-входом."
                    )
                if self._stop.wait(ENTRY_DELAY_SECONDS):
                    break
                if self._stop.is_set():
                    break

                client = self._get_client()
                if not client.is_connected() or client.is_demo() is not True:
                    raise RuntimeError("Соединение или DEMO-подтверждение потеряно перед ордером.")
                if first_entry_check:
                    confirm_raw = self._get_candles(
                        state["asset"], state["timeframe"], 300
                    )
                else:
                    confirm_raw = self._get_candles(
                        state["asset"], state["timeframe"], 1500, deep=True
                    )
                confirm_rows = self._closed_candles(confirm_raw, state["timeframe"])
                if (len(confirm_rows) < MIN_CLOSED_CANDLES or
                        not self._candles_are_fresh(confirm_rows, state["timeframe"])):
                    with self._lock:
                        self._state["last_message"] = "Повторная проверка: недостаточно свежих закрытых свечей. Вход отменён."
                    self._stop.wait(2)
                    continue
                confirm = self._quality_signal(confirm_rows)
                confirm_validation = walk_forward_validate(
                    confirm_rows, self._quality_signal, timeframe=state["timeframe"],
                    required_side=confirm.get("signal")
                )
                confirm_key = str(confirm.get("candleTime") or confirm_rows[-1].get("time"))
                if (
                    confirm.get("signal") != signal.get("signal") or
                    int(confirm.get("quality_score") or 0) < MIN_QUALITY_SCORE or
                    confirm_validation.get("status") not in ("PASS", "INSUFFICIENT_SAMPLE")
                ):
                    with self._lock:
                        self._state["last_message"] = "После 10-секундной перепроверки сигнал изменился, ослаб или историческая проверка показала слабый результат. Вход отменён."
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
                # Require a broker-reported balance before any order. This keeps
                # every opened DEMO trade auditable and prevents null starting balances.
                balance_before = self._read_balance(client)
                if balance_before is None:
                    with self._lock:
                        self._state["last_message"] = (
                            "Вход заблокирован: Pocket Option не вернул баланс DEMO-счёта. "
                            "Сделка не отправлена."
                        )
                    self._stop.wait(3)
                    continue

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
                        "quality_score": confirm.get("quality_score"),
                        "balance_before": balance_before, "balance_after": None
                    }
                    self._state["last_message"] = "DEMO-сделка открыта после 10-секундной перепроверки. Ожидаем расчёт результата."
                self._append_history({
                    "time": opened_at, "asset": state["asset"], "direction": direction,
                    "stake": state["stake"], "status": "OPEN", "quality_score": confirm.get("quality_score"),
                    "trade_id": str(trade_id), "balance_before": balance_before,
                    "balance_after": None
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
                # Re-read broker balance briefly after settlement; never fabricate P/L.
                balance_after = self._read_balance(client)
                for _ in range(5):
                    if balance_after is not None:
                        break
                    if self._stop.wait(1):
                        break
                    balance_after = self._read_balance(client)

                # A WIN/LOSS label alone is not enough to update session money.
                # Keep the trade unresolved and stop if broker P/L or balance is missing.
                if profit is None or balance_after is None:
                    missing = []
                    if profit is None:
                        missing.append("сумму P/L")
                    if balance_after is None:
                        missing.append("баланс после закрытия")
                    self.stop(
                        "Результат сделки получен, но Pocket Option не вернул " +
                        " и ".join(missing) +
                        ". Сделка оставлена для сверки; цель и прибыль сессии не обновлялись."
                    )
                    break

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
                        self._state["consecutive_losses"] = 0
                    self._state["last_message"] = (
                        "Результат: " + outcome.upper() +
                        " · P/L $" + format(profit, ".2f") +
                        " · баланс DEMO $" + format(balance_after, ".2f")
                    )
                    hit_profit_target = self._state["net_profit"] >= self._state["profit_target"]
                    hit_loss_limit = self._state["daily_loss"] >= self._state["daily_loss_limit"]
                    hit_loss_streak = self._state["consecutive_losses"] >= self._state["max_consecutive_losses"]
                self._append_history({
                    "time": datetime.now(timezone.utc).isoformat(), "asset": state["asset"],
                    "direction": direction, "stake": state["stake"], "status": outcome.upper(),
                    "profit": profit, "trade_id": str(trade_id),
                    "quality_score": confirm.get("quality_score"),
                    "balance_before": balance_before, "balance_after": balance_after
                })
                try:
                    self._stats_store.record_trade({
                        "trade_id": str(trade_id), "asset": state["asset"],
                        "timeframe": state["timeframe"], "direction": direction,
                        "stake": state["stake"], "outcome": outcome.upper(),
                        "profit": profit_for_accounting,
                        "quality_score": confirm.get("quality_score"),
                        "opened_at": opened_at,
                        "closed_at": datetime.now(timezone.utc).isoformat(),
                        "time": datetime.now(timezone.utc).isoformat(),
                        "status": outcome.upper(),
                        "balance_before": balance_before,
                        "balance_after": balance_after
                    })
                except Exception as stats_exc:
                    with self._lock:
                        self._state["last_message"] += " · Не удалось обновить статистику сессии: " + str(stats_exc)[:100]
                if hit_profit_target:
                    self.stop("Цель чистой прибыли за сессию достигнута: $" + format(self.snapshot()["net_profit"], ".2f") + " / $" + format(state["profit_target"], ".2f") + ".")
                    break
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
