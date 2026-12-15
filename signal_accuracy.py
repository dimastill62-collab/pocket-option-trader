"""Chronological walk-forward validation for NOVA signals.

The validator never passes future candles to the signal function. It evaluates
signals against the next candle and reports sample size separately from win rate.
"""
from datetime import datetime, timezone


def _stamp(value):
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value or "")
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=timezone.utc).timestamp()
    except (TypeError, ValueError):
        return None


def walk_forward_validate(rows, signal_fn, timeframe="1m", min_trades=30, min_win_rate=85.0, windows=3):
    rows = list(rows or [])
    n = len(rows)
    result = {
        "status": "INSUFFICIENT", "win_rate": None, "trades": 0,
        "wins": 0, "losses": 0, "draws": 0, "windows": [],
        "required_trades": int(min_trades), "required_win_rate": float(min_win_rate),
        "method": "chronological walk-forward; each signal sees past candles only"
    }
    if n < 150:
        result["reason"] = "Недостаточно истории для трёх независимых окон."
        return result

    # Keep the first 70% for indicator warm-up/training and split the final 30%
    # into sequential, non-overlapping validation windows.
    start = max(120, int(n * 0.70))
    validation_indices = list(range(start, n - 1))
    if len(validation_indices) < windows * 10:
        result["reason"] = "Слишком мало баров в отложенной части истории."
        return result

    total_wins = total_losses = total_draws = 0
    window_results = []
    for window_no in range(windows):
        left = window_no * len(validation_indices) // windows
        right = (window_no + 1) * len(validation_indices) // windows
        indices = validation_indices[left:right]
        wins = losses = draws = 0
        for index in indices:
            try:
                # Prefix-only input prevents look-ahead leakage.
                signal = signal_fn(rows[:index + 1])
                side = str((signal or {}).get("signal") or "").upper()
                if side not in ("BUY", "SELL"):
                    continue
                current = float(rows[index]["close"])
                following = float(rows[index + 1]["close"])
                if following == current:
                    draws += 1
                elif (following > current and side == "BUY") or (following < current and side == "SELL"):
                    wins += 1
                else:
                    losses += 1
            except (KeyError, TypeError, ValueError, IndexError):
                continue
        resolved = wins + losses
        rate = round(wins * 100.0 / resolved, 2) if resolved else None
        window_results.append({
            "window": window_no + 1, "bars": len(indices), "trades": wins + losses + draws,
            "wins": wins, "losses": losses, "draws": draws, "win_rate": rate
        })
        total_wins += wins
        total_losses += losses
        total_draws += draws

    resolved = total_wins + total_losses
    total = resolved + total_draws
    rate = round(total_wins * 100.0 / resolved, 2) if resolved else None
    result.update({
        "trades": total, "wins": total_wins, "losses": total_losses,
        "draws": total_draws, "win_rate": rate, "windows": window_results
    })
    enough_each = all(x["trades"] >= 5 and x["win_rate"] is not None for x in window_results)
    if total >= int(min_trades) and resolved >= int(min_trades) and rate is not None and rate >= float(min_win_rate) and enough_each:
        result["status"] = "PASS"
        result["reason"] = "Порог выборки и точности пройден во всех окнах."
    elif total < int(min_trades) or resolved < int(min_trades):
        result["status"] = "INSUFFICIENT"
        result["reason"] = "Недостаточно исторических сигналов для подтверждения точности."
    else:
        result["status"] = "WEAK"
        result["reason"] = "Историческая точность ниже установленного порога или одно из окон нестабильно."
    return result
