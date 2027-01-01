"""Chronological, read-only validation on real broker candles.

A decision is made after candle i closes. The evaluation proxy enters at the
next contiguous candle's real OPEN and exits at that candle's real CLOSE.
Gaps, malformed candles, and incomplete future candles are never scored.
"""
import math

TIMEFRAME_SECONDS = {
    "3s": 3, "5s": 5, "10s": 10, "15s": 15, "30s": 30,
    "1m": 60, "2m": 120, "3m": 180, "5m": 300,
    "10m": 600, "15m": 900, "20m": 1200, "30m": 1800,
    "1h": 3600, "2h": 7200, "3h": 10800, "4h": 14400, "5h": 18000,
}


def _valid_candle(row):
    try:
        stamp = float(row["time"])
        o, h, low, close = (float(row[key]) for key in ("open", "high", "low", "close"))
        if not math.isfinite(stamp) or stamp <= 0:
            return False
        if not all(math.isfinite(value) and value > 0 for value in (o, h, low, close)):
            return False
        return h >= max(o, close, low) and low <= min(o, close, h)
    except (KeyError, TypeError, ValueError, OverflowError):
        return False


def _metrics(stats):
    resolved = stats["wins"] + stats["losses"]
    return {
        "trades": resolved + stats["draws"],
        "wins": stats["wins"], "losses": stats["losses"], "draws": stats["draws"],
        "resolved_trades": resolved,
        "win_rate": round(stats["wins"] * 100.0 / resolved, 2) if resolved else None,
    }


def _outcome(rows, index, signal_fn, min_score, min_factors, timeframe_seconds,
             min_history, required_side=None, diagnostics=None):
    """Use only the latest uninterrupted decision history and next contiguous candle."""
    try:
        segment_start = index
        while segment_start > 0:
            current_time = float(rows[segment_start]["time"])
            previous_time = float(rows[segment_start - 1]["time"])
            if not math.isclose(current_time - previous_time, timeframe_seconds, rel_tol=0.0, abs_tol=1e-3):
                break
            segment_start -= 1
        prefix = rows[segment_start:index + 1]
        if len(prefix) < min_history:
            if diagnostics is not None:
                diagnostics["insufficient_contiguous_history"] += 1
            return None
        decision = signal_fn(prefix) or {}
        side = str(decision.get("signal", "WAIT")).upper()
        if side not in ("BUY", "SELL"):
            if diagnostics is not None:
                diagnostics["no_directional_signal"] += 1
                raw_reason = decision.get("mode_guard_reason")
                if not raw_reason:
                    reasons = decision.get("reasons")
                    raw_reason = reasons[-1] if isinstance(reasons, list) and reasons else "WAIT без указанной причины"
                reason = " ".join(str(raw_reason).split())[:240]
                counts = diagnostics.setdefault("wait_reasons", {})
                counts[reason] = counts.get(reason, 0) + 1
            return None
        score = float(decision.get("quality_score") or 0)
        raw_factors = decision.get("available_factors", 0)
        factors = float(raw_factors or 0)
        # Reject non-finite/out-of-range scores and non-integral factor counts.
        # A fractional count must not be silently truncated into a valid gate.
        if (not math.isfinite(score) or score < 0 or score > 100 or score < min_score):
            if diagnostics is not None:
                diagnostics["quality_gate_rejected"] += 1
            return None
        if (not math.isfinite(factors) or not factors.is_integer() or
                factors < min_factors or factors < 0 or factors > 50):
            if diagnostics is not None:
                diagnostics["factor_gate_rejected"] += 1
            return None
        if required_side and side != str(required_side).upper():
            if diagnostics is not None:
                diagnostics["direction_mismatch"] += 1
            return None
        decision_candle, expiry_candle = rows[index], rows[index + 1]
        if not math.isclose(
                float(expiry_candle["time"]) - float(decision_candle["time"]),
                timeframe_seconds, rel_tol=0.0, abs_tol=1e-3):
            if diagnostics is not None:
                diagnostics["noncontiguous_expiry_candle"] += 1
            return None
        entry = float(expiry_candle["open"])
        exit_price = float(expiry_candle["close"])
        if not math.isfinite(entry) or not math.isfinite(exit_price) or entry <= 0 or exit_price <= 0:
            if diagnostics is not None:
                diagnostics["invalid_outcome_price"] += 1
            return None
        if math.isclose(exit_price, entry, rel_tol=1e-12, abs_tol=1e-12):
            return "draw"
        if (exit_price > entry and side == "BUY") or (exit_price < entry and side == "SELL"):
            return "win"
        return "loss"
    except (KeyError, TypeError, ValueError, OverflowError):
        if diagnostics is not None:
            diagnostics["invalid_or_unreadable_sample"] += 1
        return None


def _evaluate(rows, positions, signal_fn, min_score, min_factors,
              timeframe_seconds, cooldown_bars, min_history, required_side=None, diagnostics=None):
    stats = {"wins": 0, "losses": 0, "draws": 0}
    next_allowed = -1
    for index in positions:
        if index < next_allowed:
            if diagnostics is not None:
                diagnostics["cooldown_suppressed"] += 1
            continue
        outcome = _outcome(
            rows, index, signal_fn, min_score, min_factors,
            timeframe_seconds, min_history, required_side, diagnostics,
        )
        if outcome:
            stats[{"win": "wins", "loss": "losses", "draw": "draws"}[outcome]] += 1
            next_allowed = index + cooldown_bars
    return stats


def attach_payout_metrics(result, payout):
    """Add binary-option break-even and expectancy metrics when broker payout is known.

    payout may be supplied as either a fraction (0.8) or percent (80).
    Draws are excluded from resolved-trade expectancy; no payout is assumed
    when the broker does not provide a valid positive value.
    """
    enriched = dict(result or {})
    try:
        rate = float(payout)
        if not math.isfinite(rate) or rate <= 0:
            return enriched
        if rate > 1.0:
            rate /= 100.0
        if rate <= 0 or rate > 1.5:
            return enriched
    except (TypeError, ValueError, OverflowError):
        return enriched

    wins = max(0, int(enriched.get("wins") or 0))
    losses = max(0, int(enriched.get("losses") or 0))
    resolved = wins + losses
    enriched["payout_percent"] = round(rate * 100.0, 2)
    enriched["breakeven_win_rate"] = round(100.0 / (1.0 + rate), 2)
    enriched["expected_return_per_resolved_trade_pct"] = (
        round(((wins * rate - losses) / resolved) * 100.0, 2)
        if resolved else None
    )
    return enriched


def walk_forward_validate(rows, signal_fn, min_history=120, min_trades=30,
                          min_win_rate=85.0, min_score=0, min_factors=0,
                          folds=3, timeframe="1m", required_side=None,
                          max_historical_samples=30, max_oos_samples=100):
    """Run bounded historical and chronological out-of-sample folds.

    Sample caps bound CPU work on the free web instance. The OOS cap remains
    above the 30 resolved-trade evidence gate; insufficient samples stay
    explicitly unscored rather than being presented as a win rate.
    """
    timeframe_seconds = TIMEFRAME_SECONDS.get(str(timeframe))
    empty_stats = {"wins": 0, "losses": 0, "draws": 0}
    empty = {
        "status": "INSUFFICIENT_SAMPLE", "sample_count": 0, "wins": 0,
        "losses": 0, "draws": 0, "win_rate": None,
        "historical": _metrics(empty_stats), "folds": [],
        "data_valid": False, "data_error": None,
        "diagnostics": {
            "attempted_positions": 0, "accepted_outcomes": 0,
            "cooldown_suppressed": 0, "insufficient_contiguous_history": 0,
            "no_directional_signal": 0, "quality_gate_rejected": 0,
            "factor_gate_rejected": 0, "direction_mismatch": 0,
            "noncontiguous_expiry_candle": 0, "invalid_outcome_price": 0,
            "invalid_or_unreadable_sample": 0,
            "wait_reasons": {},
        },
    }
    if timeframe_seconds is None:
        empty["status"] = "INVALID_TIMEFRAME"
        empty["data_error"] = "Unsupported timeframe."
        return empty

    normalized = []
    previous_stamp = None
    for row in list(rows or []):
        if not _valid_candle(row):
            empty["status"] = "INVALID_DATA"
            empty["data_error"] = "Malformed or non-finite OHLC candle."
            return empty
        stamp = float(row["time"])
        if previous_stamp is not None and stamp <= previous_stamp:
            empty["status"] = "INVALID_DATA"
            empty["data_error"] = "Candles are not strictly chronological and unique."
            return empty
        previous_stamp = stamp
        normalized.append(row)
    rows = normalized
    if len(rows) <= min_history + 2:
        empty["data_valid"] = True
        empty["data_error"] = "Not enough historical candles."
        return empty

    # Expiry is one candle; add the live agent's 60-second cooldown.
    cooldown_bars = max(1, (timeframe_seconds + 60 + timeframe_seconds - 1) // timeframe_seconds)
    start = min_history - 1
    end = len(rows) - 1
    historical_cap = max(1, int(max_historical_samples))
    oos_cap = max(1, int(max_oos_samples))
    historical_bars = end - start
    historical_step = max(
        cooldown_bars, (historical_bars + historical_cap - 1) // historical_cap
    )
    positions = list(range(start, end, historical_step))
    oos_start = max(start, int(len(rows) * 0.55))
    raw_oos_bars = list(range(oos_start, end))
    oos_step = max(
        cooldown_bars, (len(raw_oos_bars) + oos_cap - 1) // oos_cap
    )
    oos_positions = list(range(oos_start, end, oos_step))
    if not positions or not oos_positions:
        empty["data_valid"] = True
        return empty

    historical_stats = _evaluate(
        rows, positions, signal_fn, min_score, min_factors,
        timeframe_seconds, cooldown_bars, min_history, required_side,
    )

    fold_count = max(1, min(int(folds), len(oos_positions)))
    fold_size = (len(oos_positions) + fold_count - 1) // fold_count
    fold_rows = []
    oos_stats = {"wins": 0, "losses": 0, "draws": 0}
    diagnostics = dict(empty["diagnostics"])
    diagnostics["attempted_positions"] = len(oos_positions)
    next_allowed = -1
    for fold_index in range(fold_count):
        segment = oos_positions[fold_index * fold_size:(fold_index + 1) * fold_size]
        if not segment:
            continue
        fold_stats = {"wins": 0, "losses": 0, "draws": 0}
        for index in segment:
            if index < next_allowed:
                diagnostics["cooldown_suppressed"] += 1
                continue
            outcome = _outcome(
                rows, index, signal_fn, min_score, min_factors,
                timeframe_seconds, min_history, required_side, diagnostics,
            )
            if outcome:
                key = {"win": "wins", "loss": "losses", "draw": "draws"}[outcome]
                fold_stats[key] += 1
                oos_stats[key] += 1
                diagnostics["accepted_outcomes"] += 1
                next_allowed = index + cooldown_bars
        fold_rows.append({"fold": fold_index + 1, **_metrics(fold_stats)})

    oos = _metrics(oos_stats)
    enough_sample = oos["resolved_trades"] >= min_trades
    # A strong aggregate can hide a strategy that only worked in one market
    # regime. Require evidence in every chronological OOS fold before PASS.
    min_fold_resolved = 5
    min_fold_win_rate = 70.0
    fold_stability = all(
        fold["resolved_trades"] >= min_fold_resolved
        and fold["win_rate"] is not None
        and fold["win_rate"] >= min_fold_win_rate
        for fold in fold_rows
    ) and len(fold_rows) == fold_count
    status = "INSUFFICIENT_SAMPLE" if not enough_sample else (
        "PASS" if (
            oos["win_rate"] is not None
            and oos["win_rate"] >= min_win_rate
            and fold_stability
        ) else "WEAK"
    )
    return {
        "status": status, "sample_count": oos["trades"],
        "resolved_trades": oos["resolved_trades"],
        "wins": oos["wins"], "losses": oos["losses"], "draws": oos["draws"],
        # Do not publish a percentage from an under-sized out-of-sample sample.
        "win_rate": oos["win_rate"] if enough_sample else None,
        "historical": _metrics(historical_stats),
        "folds": fold_rows, "historical_validation_samples": len(positions),
        "validation_bars": len(raw_oos_bars),
        "validation_samples": len(oos_positions), "sampling_step_bars": oos_step,
        "max_historical_samples": historical_cap, "max_oos_samples": oos_cap,
        "cooldown_bars": cooldown_bars,
        "required_win_rate": float(min_win_rate), "minimum_resolved_trades": int(min_trades),
        "fold_stability": fold_stability,
        "minimum_resolved_trades_per_fold": min_fold_resolved,
        "minimum_fold_win_rate": min_fold_win_rate,
        "minimum_quality_score": float(min_score), "minimum_available_factors": int(min_factors),
        "required_side": str(required_side).upper() if required_side else "BOTH",
        "data_valid": True, "data_error": None,
        "diagnostics": diagnostics,
        "method": "decision after closed candle; next contiguous broker candle OPEN-to-CLOSE; chronological out-of-sample folds; no future candles in decision input",
    }
