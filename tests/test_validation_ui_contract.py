from pathlib import Path
import unittest


class ValidationUiContractTests(unittest.TestCase):
    def test_validation_ui_displays_broker_payout_economics(self):
        source = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("item.payout_percent", source)
        self.assertIn("item.breakeven_win_rate", source)
        self.assertIn("item.expected_return_per_resolved_trade_pct", source)
        self.assertIn("Выплата брокера недоступна", source)
        self.assertIn("ожидание/исход", source)


    def test_live_signal_is_blocked_when_broker_quote_ages_past_thirty_seconds(self):
        source = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("function updateQuoteFreshness()", source)
        self.assertIn("age>30", source)
        self.assertIn("Сигнал заблокирован — WAIT.", source)
        self.assertIn("STALE · WAIT", source)
        self.assertIn("updateQuoteFreshness();updateSniperEntryTimer();", source)

    def test_news_guard_blocks_every_client_entry_path(self):
        source = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn('function newsAllowsSignal(d)', source)
        self.assertIn('!newsAllowsSignal(d)', source)
        self.assertIn('fresh&&newsAllowsSignal(d)', source)
        self.assertIn('NEWS GUARD не разрешил сигнал', source)

    def test_news_guard_only_allows_clear_or_not_applicable_status(self):
        source = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn('["CLEAR","NOT_APPLICABLE"].includes', source)
        self.assertIn('newsGuard?.status||"UNKNOWN"', source)


    def test_six_asset_scanner_uses_one_category_and_sequential_unique_assets(self):
        html = (Path(__file__).parents[1] / "templates" / "index.html").read_text(encoding="utf-8")
        source = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn('<option value="FOREX" selected>Forex</option>', html)
        self.assertIn('const selected=candidates.slice(0,6);', source)
        self.assertIn('for(let i=0;i<selected.length&&scannerRunning;i++)', source)
        self.assertIn('seenSymbols.has(symbol)', source)
        self.assertIn('await scanPage("/api/scan?"+new URLSearchParams', source)
        self.assertNotIn('Promise.all(selected.map', source)
        self.assertIn(r'match(/^(\d+)(s|m|h)$/)', source)

    def test_scanner_sanitizes_response_fields_before_rendering(self):
        source = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn('const validStrength=candidate&&(typeof candidate.strength==="number"||(typeof candidate.strength==="string"&&candidate.strength.trim()!==""))', source)
        self.assertIn("candidate.strength!==null&&candidate.strength!==undefined&&candidate.strength!==\"\"", source)
        self.assertIn('typeof candidate.strength==="number"||(typeof candidate.strength==="string"&&candidate.strength.trim()!=="")', source)
        self.assertIn("candidate.reasons.filter(reason=>typeof reason===\"string\").slice(0,8)", source)
        self.assertIn('["LIVE","STALE","UNAVAILABLE"].includes(row.quote_status)', source)
        self.assertIn('const requiredNumericFields=["price","quote_timestamp","quote_age_seconds","candle_age_seconds","candles","available_factors"];', source)
        self.assertIn('row.quote_status!=="LIVE"', source)
        self.assertIn('row.news_guard=guard&&typeof guard==="object"&&!Array.isArray(guard)?{', source)
        self.assertIn("Не подтверждены обязательные поля или статус LIVE; сигнал переведён в WAIT.", source)
        self.assertIn("Не подтверждены обязательные поля или статус LIVE; сигнал переведён в WAIT.", source)

    def test_scanner_rejects_mismatched_or_malformed_asset_responses(self):
        source = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("const candidate=Array.isArray(d?.results)?d.results[0]:null;", source)
        self.assertIn('String(candidate.symbol||"").trim()!==String(asset.symbol).trim()', source)
        self.assertIn('!validSignals.includes(candidate.signal)', source)
        self.assertIn("Ответ сканера не прошёл проверку актива или формата; результат отклонён.", source)

    def test_scanner_does_not_retry_broker_http_errors(self):
        source = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn('if(!r.ok){const error=new Error(d.error||"Ошибка сканера HTTP "+r.status);error.retryable=false;throw error;}', source)
        self.assertIn("if(error.name===\"AbortError\"||error.retryable===false||attempt===2)break;", source)

    def test_scanner_error_downgrades_partial_signals_and_clears_winner(self):
        source = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("Сканирование завершилось ошибкой до полного сравнения; сигнал не подтверждён.", source)
        self.assertIn('СРАВНЕНИЕ НЕ ЗАВЕРШЕНО — лучший актив не выбран.', source)
        self.assertIn('Частичные сигналы переведены в WAIT.', source)
        self.assertIn(' · ОШИБКА', source)

    def test_manual_stop_downgrades_partial_scanner_signals(self):
        source = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("Сканирование остановлено до завершения сравнения всех активов; сигнал не подтверждён.", source)
        self.assertIn('+" / "+scannerTotals.total+" · ОСТАНОВЛЕНО"', source)
        self.assertIn('СРАВНЕНИЕ НЕ ЗАВЕРШЕНО — лучший актив не выбран.', source)
        self.assertIn('scannerTotals.buy=scannerRows.filter(x=>x.signal==="BUY").length;', source)

    def test_scanner_rechecks_quote_age_after_sequential_asset_scans(self):
        source = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("row._receivedAtMs=Date.now();", source)
        self.assertIn("const currentQuoteAge=(x)=>", source)
        self.assertIn("age+Math.max(0,Date.now()-received)/1000", source)
        self.assertIn("const timestampAge=stamp===null?null:Date.now()/1000-stamp;", source)
        self.assertIn("Math.max(elapsedAge,timestampAge)", source)
        self.assertIn("Сигнал устарел во время сканирования; переведён в WAIT.", source)
        self.assertIn("baseCandleAge+Math.max(0,Date.now()-received)/1000", source)
        self.assertIn("renderScanRows();updateScanStats();", source)
        self.assertIn("const quoteAge=currentQuoteAge(x)", source)
        self.assertIn("(currentQuoteAge(a)||0)-(currentQuoteAge(b)||0)", source)


    def test_scanner_renders_final_quote_and_candle_ages_after_full_scan(self):
        source = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("if(quoteAge!==null&&quoteAge>=0)x.quote_age_seconds=quoteAge;", source)
        self.assertIn("if(candleAge!==null&&candleAge>=0)x.candle_age_seconds=candleAge;", source)
        self.assertIn("scannerRows.forEach(x=>{", source)
        self.assertIn("renderScanRows();updateScanStats();", source)

    def test_validation_ui_keeps_all_four_analysis_modes(self):
        source = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        for mode in ("scalping", "trend", "safe", "sniper"):
            self.assertIn(mode, source)



    def test_multi_timeframe_workspace_calls_broker_mtf_endpoint_and_defaults_to_wait(self):
        html = (Path(__file__).parents[1] / "templates" / "index.html").read_text(encoding="utf-8")
        source = (Path(__file__).parents[1] / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn('id="mtfTimeframes" multiple', html)
        for timeframe in ("3s", "5s", "10s", "15s", "30s", "1m", "2m", "3m", "5m", "10m", "15m", "20m", "30m", "1h", "2h", "3h", "4h", "5h"):
            self.assertIn(f'value="{timeframe}"', html)
        self.assertIn('id="mtfRunButton"', html)
        self.assertIn('id="mtfSelectionCount"', html)
        self.assertIn("function updateMtfSelectionUi()", source)
        self.assertIn('button.disabled=count===0||count>8;', source)
        self.assertIn('"Выбрано: "+count+" / 8"', source)
        self.assertIn('id="mtfRows"', html)
        self.assertIn('"/api/mtf?"+new URLSearchParams', source)
        self.assertIn('const status=data.complete===true&&quoteFresh&&unanimous?data.signal:"WAIT";', source)
        self.assertIn('Нет подтверждённого результата — WAIT', source)
        self.assertIn('data.quoteReady===true', source)
        self.assertIn('quoteAge<=30', source)
        self.assertIn('data.results.length===requested.length', source)
        self.assertIn('data.results.every(item=>item.signal===data.signal)', source)
        self.assertIn('Нет подтверждённой свежей котировки — BUY/SELL заблокирован.', source)

if __name__ == "__main__":
    unittest.main()
