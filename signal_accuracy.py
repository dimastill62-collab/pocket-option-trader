"""Chronological walk-forward validation for broker-native candle signals.

Only information available at each candle close is passed to the signal function.
The next candle close is used as the one-candle settlement proxy. This is a
historical diagnostic, not a promise of future win rate.
"""


def walk_forward_validate(rows, signal_fn, min_history=120, min_trades=8,
                          min_win_rate=55.0, min_score=80, folds=3):
    """Evaluate signals on the latest 45% of history in chronological folds."""
    rows = list(rows or [])
    empty = {
        "status": "INSUFFICIENT_SAMPLE", "sample_count": 0, "wins": 0,
        "losses": 0, "draws": 0, "win_rate": None, "folds": []
    }
    if len(rows) <= min_history + 2:
        return empty

    start = max(min_history - 1, int(len(rows) * 0.55))
    end = len(rows) - 1  # final candle has no known next-close outcome
    positions = list(range(start, end))
    if not positions:
        return empty

    fold_count = max(1, min(int(folds), len(positions)))
    fold_size = (len(positions) + fold_count - 1) // fold_count
    fold_rows = []
    totals = {"wins": 0, "losses": 0, "draws": 0}

    for fold_index in range(fold_count):
        segment = positions[fold_index * fold_size:(fold_index + 1) * fold_size]
        if not segment:
            continue
        stats = {"wins": 0, "losses": 0, "draws": 0}
        for index in segment:
            try:
                result = signal_fn(rows[:index + 1]) or {}
                side = str(result.get("signal", "WAIT")).upper()
                score = int(result.get("quality_score") or 0)
                if side not in ("BUY", "SELL") or score < min_score:
                    continue
                entry = float(rows[index]["close"])
                exit_price = float(rows[index + 1]["close"])
                if exit_price == entry:
                    stats["draws"] += 1
                elif (exit_price > entry and side == "BUY") or (exit_price < entry and side == "SELL"):
                    stats["wins"] += 1
                else:
                    stats["losses"] += 1
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
        for key in totals:
            totals[key] += stats[key]
        resolved = stats["wins"] + stats["losses"]
        fold_rows.append({
            "fold": fold_index + 1,
            "trades": resolved + stats["draws"],
            "wins": stats["wins"], "losses": stats["losses"],
            "draws": stats["draws"],
            "win_rate": round(stats["wins"] * 100.0 / resolved, 2) if resolved else None
        })

    resolved = totals["wins"] + totals["losses"]
    sample_count = resolved + totals["draws"]
    win_rate = round(totals["wins"] * 100.0 / resolved, 2) if resolved else None
    status = "INSUFFICIENT_SAMPLE" if resolved < min_trades else (
        "PASS" if win_rate is not None and win_rate >= min_win_rate else "WEAK"
    )
    return {
        "status": status, "sample_count": sample_count,
        "wins": totals["wins"], "losses": totals["losses"],
        "draws": totals["draws"], "win_rate": win_rate,
        "folds": fold_rows, "validation_bars": len(positions),
        "method": "3 chronological out-of-sample folds; next candle close"
    }
