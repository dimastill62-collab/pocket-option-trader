"""Historical backtest and chronological walk-forward validation.

Each signal sees only candles available at its decision close. The next candle
close is the one-candle settlement proxy. Simulated entries respect the agent's
single-position rule and 60-second post-settlement cooldown.
"""


def _outcome(rows, index, signal_fn, min_score, required_side=None):
    try:
        result = signal_fn(rows[:index + 1]) or {}
        side = str(result.get("signal", "WAIT")).upper()
        score = int(result.get("quality_score") or 0)
        if side not in ("BUY", "SELL") or score < min_score:
            return None
        if required_side and side != str(required_side).upper():
            return None
        entry = float(rows[index]["close"])
        exit_price = float(rows[index + 1]["close"])
        if exit_price == entry:
            return "draw"
        if (exit_price > entry and side == "BUY") or (exit_price < entry and side == "SELL"):
            return "win"
        return "loss"
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def _metrics(stats):
    resolved = stats["wins"] + stats["losses"]
    return {
        "trades": resolved + stats["draws"],
        "wins": stats["wins"], "losses": stats["losses"], "draws": stats["draws"],
        "resolved_trades": resolved,
        "win_rate": round(stats["wins"] * 100.0 / resolved, 2) if resolved else None
    }


def _evaluate(rows, positions, signal_fn, min_score, cooldown_bars, required_side=None):
    stats = {"wins": 0, "losses": 0, "draws": 0}
    next_allowed = -1
    for index in positions:
        if index < next_allowed:
            continue
        outcome = _outcome(rows, index, signal_fn, min_score, required_side)
        if outcome:
            stats[{"win": "wins", "loss": "losses", "draw": "draws"}[outcome]] += 1
            next_allowed = index + cooldown_bars
    return stats


def walk_forward_validate(rows, signal_fn, min_history=120, min_trades=30,
                          min_win_rate=85.0, min_score=80, folds=3,
                          timeframe="1m", required_side=None):
    """Run full-history backtest plus three chronological out-of-sample folds."""
    rows = list(rows or [])
    empty_stats = {"wins": 0, "losses": 0, "draws": 0}
    empty = {
        "status": "INSUFFICIENT_SAMPLE", "sample_count": 0, "wins": 0,
        "losses": 0, "draws": 0, "win_rate": None,
        "historical": _metrics(empty_stats), "folds": []
    }
    if len(rows) <= min_history + 2:
        return empty

    timeframe_seconds = {"5s": 5, "10s": 10, "15s": 15, "30s": 30, "45s": 45, "1m": 60}.get(timeframe, 60)
    # One candle to expiry, then the same 60-second cooldown as the live agent.
    cooldown_bars = max(1, int((timeframe_seconds + 60 + timeframe_seconds - 1) // timeframe_seconds))
    start = min_history - 1
    end = len(rows) - 1
    if end <= start:
        return empty

    # The live agent cannot enter more frequently than the expiry plus its
    # 60-second cooldown. Sample historical decisions at cooldown-safe,
    # evenly spaced bars so a 50-factor calculation remains bounded on Render.
    historical_step = max(cooldown_bars, (end - start + 89) // 90)
    positions = list(range(start, end, historical_step))
    oos_start = max(start, int(len(rows) * 0.55))
    raw_oos_bars = list(range(oos_start, end))
    oos_step = max(cooldown_bars, (len(raw_oos_bars) + 59) // 60)
    oos_positions = list(range(oos_start, end, oos_step))
    if not positions or not oos_positions:
        return empty

    historical_stats = _evaluate(rows, positions, signal_fn, min_score, cooldown_bars, required_side)

    fold_count = max(1, min(int(folds), len(oos_positions)))
    fold_size = (len(oos_positions) + fold_count - 1) // fold_count
    fold_rows = []
    oos_stats = {"wins": 0, "losses": 0, "draws": 0}
    next_allowed = -1
    for fold_index in range(fold_count):
        segment = oos_positions[fold_index * fold_size:(fold_index + 1) * fold_size]
        if not segment:
            continue
        fold_stats = {"wins": 0, "losses": 0, "draws": 0}
        for index in segment:
            if index < next_allowed:
                continue
            outcome = _outcome(rows, index, signal_fn, min_score, required_side)
            if outcome:
                key = {"win": "wins", "loss": "losses", "draw": "draws"}[outcome]
                fold_stats[key] += 1
                oos_stats[key] += 1
                next_allowed = index + cooldown_bars
        fold_rows.append({"fold": fold_index + 1, **_metrics(fold_stats)})

    oos = _metrics(oos_stats)
    status = "INSUFFICIENT_SAMPLE" if oos["resolved_trades"] < min_trades else (
        "PASS" if oos["win_rate"] is not None and oos["win_rate"] >= min_win_rate else "WEAK"
    )
    return {
        "status": status, "sample_count": oos["trades"],
        "wins": oos["wins"], "losses": oos["losses"], "draws": oos["draws"],
        "win_rate": oos["win_rate"], "historical": _metrics(historical_stats),
        "folds": fold_rows, "validation_bars": len(raw_oos_bars),
        "validation_samples": len(oos_positions), "sampling_step_bars": oos_step,
        "cooldown_bars": cooldown_bars,
        "required_win_rate": float(min_win_rate), "minimum_resolved_trades": int(min_trades),
        "required_side": str(required_side).upper() if required_side else "BOTH",
        "method": "cooldown-safe evenly sampled full-history backtest + 3 chronological out-of-sample folds; next candle close; threshold applies to out-of-sample results; direction-specific when required_side is set"
    }
