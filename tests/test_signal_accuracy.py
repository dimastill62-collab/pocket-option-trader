import unittest
from signal_accuracy import TIMEFRAME_SECONDS, walk_forward_validate


class WalkForwardTests(unittest.TestCase):
    def make_rows(self, count=240):
        return [{"time": 1_700_000_000 + i * 60, "open": float(i + 1), "high": float(i + 2),
                 "low": float(i + 1), "close": float(i + 2)}
                for i in range(count)]

    def test_out_of_sample_only_and_passes_consistent_signal(self):
        rows = self.make_rows()

        def signal(prefix):
            return {"signal": "BUY", "quality_score": 90}

        result = walk_forward_validate(rows, signal, min_history=120, min_trades=8)
        self.assertEqual(result["status"], "PASS")
        self.assertGreaterEqual(result["wins"], 8)
        self.assertEqual(result["losses"], 0)
        self.assertEqual(len(result["folds"]), 3)
        self.assertGreater(result["historical"]["trades"], 0)
        self.assertEqual(result["historical"]["win_rate"], 100.0)

    def test_weak_signal_is_rejected(self):
        rows = self.make_rows()

        def signal(prefix):
            return {"signal": "SELL", "quality_score": 90}

        result = walk_forward_validate(rows, signal, min_history=120, min_trades=8)
        self.assertEqual(result["status"], "WEAK")
        self.assertEqual(result["win_rate"], 0.0)

    def test_insufficient_history_or_sample_is_not_claimed_as_valid(self):
        rows = self.make_rows(130)

        def no_signal(prefix):
            return {"signal": "WAIT", "quality_score": 0}

        result = walk_forward_validate(rows, no_signal, min_history=120)
        self.assertEqual(result["status"], "INSUFFICIENT_SAMPLE")
        self.assertIsNone(result["win_rate"])

    def test_result_exposes_resolved_trade_count_for_ui(self):
        rows = self.make_rows(240)

        def consistent_buy(prefix):
            return {"signal": "BUY", "quality_score": 99, "available_factors": 50}

        result = walk_forward_validate(rows, consistent_buy, timeframe="1m")
        self.assertEqual(result["resolved_trades"], result["wins"] + result["losses"])
        self.assertEqual(result["sample_count"], result["resolved_trades"] + result["draws"])

    def test_out_of_sample_percentage_is_hidden_below_minimum_sample(self):
        rows = self.make_rows(130)

        def consistent_buy(prefix):
            return {"signal": "BUY", "quality_score": 99}

        result = walk_forward_validate(rows, consistent_buy, timeframe="1m")
        self.assertEqual(result["status"], "INSUFFICIENT_SAMPLE")
        self.assertLess(result["wins"] + result["losses"], 30)
        self.assertIsNone(result["win_rate"])

    def test_backtest_respects_timeframe_cooldown(self):
        rows = self.make_rows()

        def signal(prefix):
            return {"signal": "BUY", "quality_score": 90}

        fast = walk_forward_validate(rows, signal, timeframe="5s")
        slow = walk_forward_validate(rows, signal, timeframe="1m")
        self.assertEqual(fast["cooldown_bars"], 13)
        self.assertEqual(slow["cooldown_bars"], 2)
        self.assertLess(fast["sample_count"], slow["sample_count"])

    def test_default_gate_requires_30_oos_trades_and_85_percent(self):
        rows = self.make_rows(240)

        def consistent_buy(prefix):
            return {"signal": "BUY", "quality_score": 90}

        one_minute = walk_forward_validate(rows, consistent_buy, timeframe="1m")
        five_seconds = walk_forward_validate(rows, consistent_buy, timeframe="5s")
        self.assertEqual(one_minute["status"], "PASS")
        self.assertGreaterEqual(one_minute["win_rate"], 85.0)
        self.assertGreaterEqual(one_minute["wins"] + one_minute["losses"], 30)
        self.assertEqual(five_seconds["status"], "INSUFFICIENT_SAMPLE")
        self.assertLess(five_seconds["wins"] + five_seconds["losses"], 30)

    def test_walk_forward_sampling_is_bounded_and_cooldown_safe(self):
        rows = self.make_rows(1500)

        def consistent_buy(prefix):
            return {"signal": "BUY", "quality_score": 90}

        result = walk_forward_validate(rows, consistent_buy, timeframe="5s")
        self.assertLessEqual(result["validation_samples"], 240)
        self.assertGreaterEqual(result["sampling_step_bars"], result["cooldown_bars"])
        self.assertEqual(result["validation_bars"], int(len(rows) - max(119, int(len(rows) * 0.55)) - 1))

        # Slower cooldowns naturally reduce attempts; M1 should use the larger
        # validation window rather than silently capping OOS sampling at 60.
        dense = walk_forward_validate(rows, consistent_buy, timeframe="1m")
        self.assertGreater(dense["validation_samples"], 60)
        self.assertLessEqual(dense["validation_samples"], 240)

    def test_validation_supports_all_eighteen_project_timeframes(self):
        self.assertEqual(len(TIMEFRAME_SECONDS), 18)
        self.assertEqual(TIMEFRAME_SECONDS["3s"], 3)
        self.assertEqual(TIMEFRAME_SECONDS["5s"], 5)
        self.assertEqual(TIMEFRAME_SECONDS["5h"], 18000)

    def test_walk_forward_uses_real_interval_spacing_for_every_timeframe(self):
        for timeframe, seconds in TIMEFRAME_SECONDS.items():
            with self.subTest(timeframe=timeframe):
                rows = [
                    {
                        "time": 1_700_000_000 + index * seconds,
                        "open": 100.0 + index,
                        "high": 102.0 + index,
                        "low": 99.0 + index,
                        "close": 101.5 + index,
                    }
                    for index in range(180)
                ]
                observed_deltas = []

                def consistent_buy(prefix):
                    observed_deltas.extend(
                        right["time"] - left["time"]
                        for left, right in zip(prefix, prefix[1:])
                    )
                    return {
                        "signal": "BUY", "quality_score": 99,
                        "available_factors": 50,
                    }

                result = walk_forward_validate(
                    rows, consistent_buy, min_history=40, min_trades=1,
                    min_win_rate=0, folds=1, timeframe=timeframe,
                    max_oos_samples=80,
                )
                self.assertTrue(result["data_valid"])
                self.assertNotEqual(result["status"], "INVALID_TIMEFRAME")
                self.assertTrue(observed_deltas)
                self.assertTrue(all(delta == seconds for delta in observed_deltas))

    def test_gap_between_candles_is_not_scored_or_used_in_indicator_prefix(self):
        rows = self.make_rows(240)
        seen_prefixes = []

        def consistent_buy(prefix):
            seen_prefixes.append(prefix)
            return {"signal": "BUY", "quality_score": 90, "available_factors": 50}

        baseline = walk_forward_validate(rows, consistent_buy, timeframe="1m")
        seen_prefixes.clear()
        # Break history after an otherwise valid decision candle.
        for row in rows[179:]:
            row["time"] += 60
        result = walk_forward_validate(rows, consistent_buy, timeframe="1m")
        self.assertLess(result["sample_count"], baseline["sample_count"])
        self.assertTrue(all(
            all(int(b["time"]) - int(a["time"]) == 60 for a, b in zip(prefix, prefix[1:]))
            for prefix in seen_prefixes
        ))

    def test_validation_rewarms_full_contiguous_history_after_a_gap(self):
        rows = self.make_rows(300)
        for row in rows[150:]:
            row["time"] += 60
        seen_prefixes = []

        def consistent_buy(prefix):
            seen_prefixes.append(prefix)
            return {"signal": "BUY", "quality_score": 90, "available_factors": 50}

        walk_forward_validate(
            rows, consistent_buy, min_history=120, min_trades=1,
            min_win_rate=0, timeframe="1m",
        )
        self.assertTrue(seen_prefixes)
        self.assertTrue(any(prefix[0]["time"] == rows[150]["time"] for prefix in seen_prefixes))
        self.assertTrue(all(len(prefix) >= 120 for prefix in seen_prefixes))
        self.assertTrue(all(
            int(b["time"]) - int(a["time"]) == 60
            for prefix in seen_prefixes
            for a, b in zip(prefix, prefix[1:])
        ))

    def test_validation_sample_caps_bound_compute_without_changing_cooldown(self):
        rows = self.make_rows(1600)

        def consistent_buy(prefix):
            return {"signal": "BUY", "quality_score": 90, "available_factors": 50}

        result = walk_forward_validate(rows, consistent_buy, timeframe="1m")
        self.assertLessEqual(result["historical_validation_samples"], 30)
        self.assertLessEqual(result["validation_samples"], 100)
        self.assertEqual(result["max_historical_samples"], 30)
        self.assertEqual(result["max_oos_samples"], 100)
        self.assertGreaterEqual(result["sampling_step_bars"], result["cooldown_bars"])

    def test_malformed_or_nonfinite_candle_rejects_validation(self):
        rows = self.make_rows(240)
        rows[150]["high"] = float("inf")

        result = walk_forward_validate(rows, lambda prefix: {"signal": "BUY", "quality_score": 99})
        self.assertEqual(result["status"], "INVALID_DATA")
        self.assertIsNone(result["win_rate"])

    def test_mode_factor_gate_is_applied_during_validation(self):
        rows = self.make_rows(240)

        def limited_factors(prefix):
            return {"signal": "BUY", "quality_score": 99, "available_factors": 25}

        result = walk_forward_validate(
            rows, limited_factors, timeframe="1m", min_trades=1, min_score=50, min_factors=30
        )
        self.assertEqual(result["status"], "INSUFFICIENT_SAMPLE")
        self.assertEqual(result["sample_count"], 0)

    def test_signal_entry_uses_next_candle_open_not_decision_close(self):
        rows = self.make_rows(240)
        rows[180]["open"] = rows[180]["close"] * 0.8
        rows[180]["low"] = rows[180]["open"]
        rows[180]["high"] = rows[180]["close"]

        def buy(prefix):
            return {"signal": "BUY", "quality_score": 90}

        result = walk_forward_validate(rows, buy, timeframe="1m", min_trades=1, min_win_rate=0)
        self.assertGreater(result["wins"], 0)

    def test_nonfinite_quality_and_invalid_factor_counts_are_rejected(self):
        rows = self.make_rows(240)

        for quality in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(quality=quality):
                result = walk_forward_validate(
                    rows,
                    lambda prefix, value=quality: {
                        "signal": "BUY", "quality_score": value, "available_factors": 50
                    },
                    min_trades=1, min_win_rate=0,
                )
                self.assertEqual(result["sample_count"], 0)
                self.assertEqual(result["status"], "INSUFFICIENT_SAMPLE")

        for factors in (-1, 51, 500):
            with self.subTest(factors=factors):
                result = walk_forward_validate(
                    rows,
                    lambda prefix, value=factors: {
                        "signal": "BUY", "quality_score": 99, "available_factors": value
                    },
                    min_trades=1, min_win_rate=0,
                )
                self.assertEqual(result["sample_count"], 0)
                self.assertEqual(result["status"], "INSUFFICIENT_SAMPLE")

    def test_signal_function_never_receives_future_candles(self):
        rows = self.make_rows()
        seen_lengths = []

        def signal(prefix):
            seen_lengths.append(len(prefix))
            return {"signal": "BUY", "quality_score": 90}

        walk_forward_validate(rows, signal, min_history=120)
        self.assertTrue(all(length < len(rows) for length in seen_lengths))

    def test_quality_must_be_within_zero_to_one_hundred(self):
        rows = self.make_rows(240)
        for score in (-0.1, 100.1):
            with self.subTest(score=score):
                result = walk_forward_validate(
                    rows, lambda prefix, value=score: {
                        "signal": "BUY", "quality_score": value, "available_factors": 50
                    }, min_trades=1, min_win_rate=0,
                )
                self.assertEqual(result["sample_count"], 0)

    def test_fractional_factor_count_is_rejected_not_truncated(self):
        rows = self.make_rows(240)
        result = walk_forward_validate(
            rows, lambda prefix: {
                "signal": "BUY", "quality_score": 99, "available_factors": 49.9
            }, min_trades=1, min_win_rate=0, min_factors=40,
        )
        self.assertEqual(result["sample_count"], 0)

    def test_fractional_timestamp_deltas_are_not_rounded_into_valid_candles(self):
        rows = self.make_rows(240)
        rows[180]["time"] += 0.5
        result = walk_forward_validate(
            rows, lambda prefix: {
                "signal": "BUY", "quality_score": 99, "available_factors": 50
            }, min_trades=1, min_win_rate=0,
        )
        # The altered timestamp breaks continuity; no synthetic rounded match.
        self.assertLess(result["sample_count"], 30)


    def test_pass_requires_minimum_evidence_in_each_oos_fold(self):
        rows = self.make_rows(1000)
        first_fold_end = 1_700_000_000 + 720 * 60

        def regime_dependent(prefix):
            if prefix[-1]["time"] < first_fold_end:
                return {"signal": "WAIT", "quality_score": 0, "available_factors": 50}
            return {"signal": "BUY", "quality_score": 99, "available_factors": 50}

        result = walk_forward_validate(rows, regime_dependent, timeframe="1m")
        self.assertGreaterEqual(result["resolved_trades"], 30)
        self.assertFalse(result["fold_stability"])
        self.assertEqual(result["status"], "WEAK")

    def test_consistent_results_pass_all_fold_stability_gates(self):
        rows = self.make_rows(1000)

        def consistent_buy(prefix):
            return {"signal": "BUY", "quality_score": 99, "available_factors": 50}

        result = walk_forward_validate(rows, consistent_buy, timeframe="1m")
        self.assertEqual(result["status"], "PASS")
        self.assertTrue(result["fold_stability"])
        self.assertTrue(all(fold["resolved_trades"] >= 5 for fold in result["folds"]))
        self.assertTrue(all(fold["win_rate"] >= 70 for fold in result["folds"]))

    def test_payout_metrics_report_break_even_and_expected_return(self):
        from signal_accuracy import attach_payout_metrics

        profitable = attach_payout_metrics(
            {"wins": 8, "losses": 2, "draws": 1}, 80
        )
        self.assertEqual(profitable["payout_percent"], 80.0)
        self.assertEqual(profitable["breakeven_win_rate"], 55.56)
        self.assertEqual(profitable["expected_return_per_resolved_trade_pct"], 44.0)

        losing = attach_payout_metrics(
            {"wins": 2, "losses": 8, "draws": 0}, 0.8
        )
        self.assertEqual(losing["expected_return_per_resolved_trade_pct"], -64.0)

    def test_payout_metrics_are_omitted_when_payout_is_unavailable(self):
        from signal_accuracy import attach_payout_metrics

        result = attach_payout_metrics({"wins": 5, "losses": 3}, None)
        self.assertNotIn("breakeven_win_rate", result)
        self.assertNotIn("expected_return_per_resolved_trade_pct", result)


    def test_diagnostics_explain_wait_signal_rejections_without_publishing_win_rate(self):
        rows = self.make_rows(240)

        def waiting(prefix):
            return {"signal": "WAIT", "quality_score": 0, "available_factors": 0}

        result = walk_forward_validate(rows, waiting, timeframe="1m")
        diagnostics = result["diagnostics"]
        self.assertEqual(result["status"], "INSUFFICIENT_SAMPLE")
        self.assertIsNone(result["win_rate"])
        self.assertGreater(diagnostics["no_directional_signal"], 0)
        self.assertEqual(diagnostics["accepted_outcomes"], 0)
        self.assertEqual(
            diagnostics["attempted_positions"],
            diagnostics["cooldown_suppressed"] +
            diagnostics["insufficient_contiguous_history"] +
            diagnostics["no_directional_signal"] +
            diagnostics["quality_gate_rejected"] +
            diagnostics["factor_gate_rejected"] +
            diagnostics["direction_mismatch"] +
            diagnostics["noncontiguous_expiry_candle"] +
            diagnostics["invalid_outcome_price"] +
            diagnostics["invalid_or_unreadable_sample"],
        )

    def test_diagnostics_preserve_exact_mode_wait_reasons(self):
        rows = self.make_rows(240)

        def mode_wait(prefix):
            return {
                "signal": "WAIT",
                "quality_score": 0,
                "available_factors": 0,
                "mode_guard_reason": "Фильтр режима safe: ADX 12 (минимум 20). Сигнал заблокирован — WAIT.",
            }

        result = walk_forward_validate(rows, mode_wait, timeframe="1m")
        reasons = result["diagnostics"]["wait_reasons"]
        self.assertGreater(sum(reasons.values()), 0)
        self.assertEqual(
            list(reasons),
            ["Фильтр режима safe: ADX 12 (минимум 20). Сигнал заблокирован — WAIT."],
        )

    def test_diagnostics_separate_factor_gate_from_quality_gate(self):
        rows = self.make_rows(240)

        def limited_factors(prefix):
            return {"signal": "BUY", "quality_score": 99, "available_factors": 25}

        result = walk_forward_validate(
            rows, limited_factors, timeframe="1m", min_trades=1,
            min_score=50, min_factors=30,
        )
        self.assertEqual(result["diagnostics"]["factor_gate_rejected"],
                         result["diagnostics"]["attempted_positions"] -
                         result["diagnostics"]["cooldown_suppressed"])
        self.assertEqual(result["diagnostics"]["quality_gate_rejected"], 0)
        self.assertEqual(result["diagnostics"]["accepted_outcomes"], 0)


class LiveAuditSampleSelectionTests(unittest.TestCase):
    def test_selects_two_forex_and_two_otc_samples(self):
        from scripts.live_market_audit import choose_samples

        symbols = [
            {"symbol": "EURUSD", "assetType": "FOREX"},
            {"symbol": "GBPUSD", "assetType": "FOREX"},
            {"symbol": "USDJPY", "assetType": "FOREX"},
            {"symbol": "EURUSD_otc", "assetType": "OTC"},
            {"symbol": "GBPUSD_otc", "assetType": "OTC"},
        ]
        selected, forex_count, otc_count = choose_samples(symbols)
        self.assertEqual([x["symbol"] for x in selected], [
            "EURUSD", "GBPUSD", "EURUSD_otc", "GBPUSD_otc"
        ])
        self.assertEqual((forex_count, otc_count), (3, 2))

    def test_sample_selection_falls_back_to_available_catalogue_assets(self):
        from scripts.live_market_audit import choose_samples

        symbols = [
            {"symbol": "AUDCAD", "assetType": "FOREX"},
            {"symbol": "NZDJPY", "assetType": "FOREX"},
            {"symbol": "AUDCAD_otc", "assetType": "OTC"},
            {"symbol": "NZDJPY_otc", "assetType": "OTC"},
        ]
        selected, forex_count, otc_count = choose_samples(symbols)
        self.assertEqual(len(selected), 4)
        self.assertEqual((forex_count, otc_count), (2, 2))


if __name__ == "__main__":
    unittest.main()
