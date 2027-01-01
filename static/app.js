const $=id=>document.getElementById(id);
let busy=false, marketsLoaded=false, liveSource=null, liveKey="", liveCandles=[], liveCurrent=null, lastStreamAnalysis=0;
const FOREX_ASSETS=[
 ["AUD/CAD","FX:AUDCAD"],["AUD/CHF","FX:AUDCHF"],["AUD/NZD","FX:AUDNZD"],["CAD/CHF","FX:CADCHF"],["CAD/JPY","FX:CADJPY"],["CHF/JPY","FX:CHFJPY"],["EUR/AUD","FX:EURAUD"],["EUR/CAD","FX:EURCAD"],["EUR/CHF","FX:EURCHF"],["EUR/GBP","FX:EURGBP"],["EUR/JPY","FX:EURJPY"],["EUR/NZD","FX:EURNZD"],["EUR/USD","FX:EURUSD"],["GBP/AUD","FX:GBPAUD"],["GBP/CAD","FX:GBPCAD"],["GBP/CHF","FX:GBPCHF"],["GBP/JPY","FX:GBPJPY"],["GBP/NZD","FX:GBPNZD"],["GBP/USD","FX:GBPUSD"],["NZD/JPY","FX:NZDJPY"],["NZD/USD","FX:NZDUSD"],["USD/CAD","FX:USDCAD"],["USD/CHF","FX:USDCHF"],["USD/DZD","FX:USDDZD"],["USD/IDR","FX:USDIDR"],["USD/JPY","FX:USDJPY"],["USD/THB","FX:USDTHB"],["EUR/RUB","FX:EURRUB"]
];
function isForex(){return $('marketType').value==='forex'}
function loadTradingViewChart(){
 const symbol=$('symbol').value, intervalMap={'3s':'1','5s':'1','10s':'1','15s':'1','30s':'1','1m':'1','2m':'2','3m':'3','5m':'5','10m':'10','15m':'15','30m':'30','1h':'60'};
 $('chart').hidden=true;$('tvChart').hidden=false;$('tvChart').innerHTML='';
 const host=document.createElement('div');host.className='tradingview-widget-container';host.style.height='500px';host.style.width='100%';
 const widget=document.createElement('div');widget.className='tradingview-widget-container__widget';widget.style.height='calc(100% - 32px)';widget.style.width='100%';
 const copyright=document.createElement('div');copyright.className='tradingview-widget-copyright';copyright.innerHTML='<a href="https://www.tradingview.com/" target="_blank" rel="noopener">TradingView</a>';
 const script=document.createElement('script');script.type='text/javascript';script.src='https://s3.tradingview.com/external-embedding/embed-widget-advanced-chart.js';script.async=true;
 script.text=JSON.stringify({autosize:true,symbol,interval:intervalMap[$('interval').value]||'1',timezone:'Etc/UTC',theme:'dark',style:'1',locale:'ru',allow_symbol_change:false,calendar:false,hide_top_toolbar:false,hide_side_toolbar:false,withdateranges:true,details:true,hotlist:false,show_popup_button:true,studies:[],support_host:'https://www.tradingview.com'});
 host.append(widget,copyright,script);$('tvChart').append(host);
 $('source').textContent='TRADINGVIEW • '+symbol;
}
function loadForexMarkets(){
 stopLiveStream();const s=$('symbol');s.innerHTML='';
 FOREX_ASSETS.forEach(([name,tv])=>{const o=document.createElement('option');o.value=tv;o.textContent=name+' • TradingView';s.append(o)});
 s.disabled=false;$('analyze').disabled=false;$('assetCount').textContent=FOREX_ASSETS.length+' FOREX-ПАР • TRADINGVIEW';
 $('marketLabel')?.remove();$('previewAsset').textContent=s.selectedOptions[0]?.textContent||'FOREX';$('previewPair').textContent=s.value+' • '+$('interval').value;
 $('signal').className='signal hold';$('signalIcon').textContent='↗';$('signalText').textContent='ГРАФИК LIVE';$('price').textContent='СМОТРИ TRADINGVIEW';$('score').textContent='—';$('expiry').textContent='—';$('confidence').textContent='—';
 $('updated').textContent='ВСТРОЕННЫЙ ГРАФИК TRADINGVIEW';$('source').textContent='TRADINGVIEW';$('reasons').textContent='TradingView отображает график и котировки. Виджет не предоставляет свечи нашему серверу, поэтому собственный BUY/SELL и backtest для Forex не рассчитываются.';
 $('backtest').disabled=true;$('backtest').title='Для собственного бэктеста нужен отдельный API с доступом к свечам.';
 loadTradingViewChart();
}

function fmt(n){return Number(n).toLocaleString('en-US',{maximumFractionDigits:6})}
async function get(url){const r=await fetch(url);const j=await r.json();if(!r.ok)throw Error(j.error||'Request failed');return j}
function drawChart(rows){
 const el=$('chart');el.innerHTML='';
 if(!rows||!rows.length){el.textContent='Нет свечей';return}
 const lo=Math.min(...rows.map(x=>x.low)),hi=Math.max(...rows.map(x=>x.high)),span=hi-lo||1;
 rows.forEach(x=>{
  const wrap=document.createElement('div');wrap.className='candle '+(x.close<x.open?'down':'up');
  const top=(hi-x.high)/span*100,bottom=(hi-x.low)/span*100,open=(hi-Math.max(x.open,x.close))/span*100,close=(hi-Math.min(x.open,x.close))/span*100;
  const wick=document.createElement('i');wick.className='wick';wick.style.top=top+'%';wick.style.height=Math.max(.6,bottom-top)+'%';
  const body=document.createElement('i');body.className='body';body.style.top=open+'%';body.style.height=Math.max(.8,close-open)+'%';
  wrap.title=new Date(typeof x.time==='number'?x.time*1000:x.time).toLocaleString()+' • O '+fmt(x.open)+' H '+fmt(x.high)+' L '+fmt(x.low)+' C '+fmt(x.close);
  wrap.append(wick,body);el.appendChild(wrap)
 })
}
async function loadOtcMarkets(refresh=false){
 if(isForex()){loadForexMarkets();return}
 $('chart').hidden=false;$('tvChart').hidden=true;$('backtest').disabled=false;
 const select=$('symbol');select.disabled=true;select.innerHTML='<option value="">Загрузка всех OTC-активов Pocket Option...</option>';
 $('assetCount').textContent='ЗАГРУЗКА СПИСКА';
 try{
  const d=await get('/api/bootstrap'+(refresh?'?refresh=1':''));
  // Frontend guard: render only Pocket Option's own OTC namespace.
  const pocketSymbols=(d.symbols||[]).filter(x=>String(x.symbol||'').toLowerCase().startsWith('po.')&&String(x.symbol||'').toLowerCase().endsWith('_otc'));
  if(!pocketSymbols.length)throw Error('В каталоге нет подтверждённых OTC-активов Pocket Option.');
  select.innerHTML='';
  pocketSymbols.forEach(x=>{
   const o=document.createElement('option');o.value=x.symbol;
   const raw=x.payout;
   const payoutValue=raw&&typeof raw==='object'?(raw.value??raw.percentage??raw.percent??raw.payout??raw.rate):raw;
   const payoutNumber=typeof payoutValue==='string'?Number(payoutValue.replace('%','').trim()):Number(payoutValue);
   const payout=Number.isFinite(payoutNumber)&&payoutValue!==null&&payoutValue!==''?' • '+payoutNumber+'%':'';
   o.textContent=(x.name||x.symbol)+' ['+x.symbol+']'+(x.open===false?' • закрыт':'')+(Number(x.historyBars)>=60?' • '+x.historyBars+' свечей':' • нет архива')+payout;
   select.appendChild(o)
  });
  if(!pocketSymbols.length)throw Error('Pocket Option не вернул OTC-активы.');
  // Start with a Pocket Option symbol that actually has enough archived candles.
  const first=pocketSymbols.find(x=>x.open!==false&&Number(x.historyBars)>=60)||pocketSymbols.find(x=>Number(x.historyBars)>=60)||pocketSymbols.find(x=>x.open!==false)||pocketSymbols[0];
  select.value=first.symbol;const firstOption=select.selectedOptions[0];$('previewAsset').textContent=firstOption?firstOption.textContent.split(' [')[0]:'POCKET OPTION OTC';$('previewPair').textContent=first.symbol+' • '+$('interval').value;marketsLoaded=true;
  $('assetCount').textContent=pocketSymbols.length+' OTC-АКТИВОВ • POCKET OPTION';
  $('updated').textContent='СПИСОК ОБНОВЛЁН '+new Date().toLocaleTimeString();
  select.disabled=false;
  await analyze();
 }catch(e){
  marketsLoaded=false;select.innerHTML='<option value="">Не удалось загрузить OTC-активы</option>';
  $('assetCount').textContent='НЕТ ПОДКЛЮЧЕНИЯ';
  $('updated').textContent='ОШИБКА ЗАГРУЗКИ';
  $('reasons').textContent=e.message;
 }finally{select.disabled=false}
}
function showSignal(d){
 const selected=$('symbol').selectedOptions[0];$('previewAsset').textContent=selected?selected.textContent.split(' [')[0]:'POCKET OPTION OTC';$('previewPair').textContent=(d.symbol||$('symbol').value)+' • '+d.interval;if($('signalAsset'))$('signalAsset').textContent=selected?selected.textContent.split(' [')[0]:'POCKET OPTION OTC';if($('confidenceBar'))$('confidenceBar').style.width=Math.max(0,Math.min(100,Number(d.confidence)||0))+'%';
 $('signal').className='signal '+d.signal.toLowerCase();
 $('signalIcon').textContent=d.signal==='BUY'?'↗':d.signal==='SELL'?'↘':'—';
 $('signalText').textContent=d.signal;$('price').textContent=fmt(d.price);
 $('confidence').textContent=d.confidence+' / 100';$('score').textContent=d.score+'/5';
 $('expiry').textContent=({'3s':'3 секунды','5s':'5 секунд','10s':'10 секунд','15s':'15 секунд','30s':'30 секунд','1m':'1 минута','2m':'2 минуты','3m':'3 минуты','5m':'5 минут','10m':'10 минут','15m':'15 минут','30m':'30 минут','1h':'1 час'}[d.interval]||d.interval);
 $('payoutBox').hidden=d.payout==null;$('payout').textContent=d.payout==null?'—':String(d.payout).replace('%','')+'%';
 $('rsi').textContent=d.rsi;$('adx').textContent=d.adx;
 $('ema').textContent=d.ema9>d.ema21?'BULLISH':d.ema9<d.ema21?'BEARISH':'NEUTRAL';
 $('macd').textContent=d.macd>d.macdSignal?'BULLISH':'BEARISH';
 $('source').textContent=d.dataSource;$('updated').textContent='СИГНАЛ ОБНОВЛЁН '+new Date().toLocaleTimeString();
 $('reasons').innerHTML='';d.reasons.forEach(t=>{const s=document.createElement('span');s.className='reason';s.textContent=t;$('reasons').appendChild(s)});
 drawChart(d.candles);
}
function stopLiveStream(){if(liveSource){liveSource.close();liveSource=null}liveKey='';liveCandles=[];liveCurrent=null;lastStreamAnalysis=0}
function parseStreamTime(v){
 if(v===undefined||v===null)return Date.now()/1000;
 if(typeof v==='number')return v>1e12?v/1000:v;
 const n=Number(v);if(Number.isFinite(n)&&n>0)return n>1e12?n/1000:n;
 const d=Date.parse(v);return Number.isFinite(d)?d/1000:Date.now()/1000;
}
async function analyzeLiveBars(){
 if(busy||liveCandles.length<60)return;
 busy=true;
 try{
  const response=await fetch('/api/analyze-stream-bars',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({symbol:$('symbol').value,interval:$('interval').value,candles:liveCandles.slice(-500)})});
  const d=await response.json();if(!response.ok)throw Error(d.error||'Ошибка анализа');
  showSignal(d);
 }catch(e){$('updated').textContent='ОЖИДАНИЕ ДАННЫХ';$('reasons').textContent=e.message}
 finally{busy=false}
}
function startLiveStream(){
 const symbol=$('symbol').value, interval=$('interval').value, key=symbol+'|'+interval;
 if(liveKey===key&&liveSource)return;
 stopLiveStream();liveKey=key;
 $('signalText').textContent='СБОР ДАННЫХ';$('signalIcon').textContent='…';
 $('updated').textContent='НАКАПЛИВАЕМ СЕКУНДНЫЕ СВЕЧИ';$('source').textContent='OTCFeed live sampled stream';
 liveSource=new EventSource('/api/live-stream?symbol='+encodeURIComponent(symbol));
 const handleStreamUpdate=(event)=>{
  try{
   const p=JSON.parse(event.data), ts=parseStreamTime(p.at??p.timestamp??p.time), price=Number(p.close??p.price);
   if(!Number.isFinite(price)||price<=0)return;
   const period=Number(interval.replace('s','')) , bucket=Math.floor(ts/period)*period;
   if(!liveCurrent||bucket>liveCurrent.time){
    if(liveCurrent){liveCandles.push(liveCurrent);if(liveCandles.length>500)liveCandles.shift();drawChart(liveCandles.slice(-100));analyzeLiveBars()}
    liveCurrent={time:bucket,open:price,high:price,low:price,close:price};
   }else if(bucket===liveCurrent.time){liveCurrent.high=Math.max(liveCurrent.high,price);liveCurrent.low=Math.min(liveCurrent.low,price);liveCurrent.close=price}
   const needed=60-liveCandles.length;
   $('updated').textContent=liveCandles.length<60?'СБОР ИСТОРИИ: '+liveCandles.length+'/60 СВЕЧЕЙ':'ПОТОК ОБНОВЛЯЕТСЯ • '+new Date().toLocaleTimeString();
   if(liveCandles.length<60)$('signalText').textContent='СБОР '+Math.max(0,needed);
  }catch(e){}
 };
 // OTCFeed currently emits ordinary SSE "message" events; also accept named "tick" events for compatibility.
 liveSource.onmessage=handleStreamUpdate;
 liveSource.addEventListener('tick',handleStreamUpdate);
 liveSource.onerror=()=>{$('updated').textContent='ПЕРЕПОДКЛЮЧЕНИЕ К OTCFEED...'};
}
async function analyze(){
 if(isForex()){loadTradingViewChart();$('updated').textContent='ГРАФИК ОБНОВЛЁН • СОБСТВЕННЫЙ СИГНАЛ НЕ РАССЧИТЫВАЕТСЯ';return}
 if(busy||!marketsLoaded||!$('symbol').value)return;
 const interval=$('interval').value;
 if(['3s','5s','10s','15s','30s'].includes(interval)){startLiveStream();return}
 stopLiveStream();busy=true;$('analyze').disabled=true;$('analyze').textContent='АНАЛИЗ...';
 try{
  const p=new URLSearchParams({symbol:$('symbol').value,interval});
  const d=await get('/api/analyze?'+p);showSignal(d);
 }catch(e){$('updated').textContent='ОШИБКА АНАЛИЗА';$('reasons').textContent=e.message}
 finally{busy=false;$('analyze').disabled=false;$('analyze').innerHTML='АНАЛИЗИРОВАТЬ <span>↗</span>'}
}

async function scanMarkets(){
 if(isForex()){$('scanResults').textContent='Сканирование Forex недоступно: TradingView не передаёт свечи серверному алгоритму.';return}
 if(!marketsLoaded)return;
 const b=$('scanMarkets');b.disabled=true;b.textContent='СКАНИРОВАНИЕ...';$('scanResults').textContent='Проверяем все OTC-активы Pocket Option...';
 try{
  const d=await get('/api/scan?interval='+encodeURIComponent($('interval').value));
  const rows=d.results||[];
  $('scanResults').innerHTML='';
  const summary=document.createElement('div');summary.className='scan-summary';summary.textContent='Проверено: '+d.scanned+' • BUY: '+d.buy+' • SELL: '+d.sell+' • сигналов: '+d.signals; $('scanResults').appendChild(summary);
  rows.forEach(x=>{
   const row=document.createElement('div');row.className='scan-row';
   const name=document.createElement('span');name.textContent=x.name||x.symbol;
   const side=document.createElement('b');side.textContent=x.signal+(x.confidence?' • '+x.confidence+'/100':'');side.className=x.signal==='BUY'?'green':x.signal==='SELL'?'red':'muted';
   const payout=document.createElement('span');payout.textContent=x.payout==null?'':String(x.payout).replace('%','')+'%';
   row.append(name,side,payout);$('scanResults').appendChild(row);
  });
 }catch(e){$('scanResults').textContent=e.message}
 finally{b.disabled=false;b.textContent='СКАН ВСЕХ OTC'}
}

async function backtest(){
 if(isForex()){$('btMethod').textContent='Для Forex нужен отдельный источник исторических свечей.';return;}
 if(!marketsLoaded||!$('symbol').value)return;
 if(['3s','5s','10s','15s','30s'].includes($('interval').value)){$('btMethod').textContent='Для секундных интервалов пока нет архивной истории: бэктест станет доступен после накопления отдельного архива.';return;}
 const b=$('backtest');b.disabled=true;b.textContent='ПРОВЕРКА...';
 try{
  const p=new URLSearchParams({symbol:$('symbol').value,interval:$('interval').value});
  const d=await get('/api/backtest?'+p);
  $('btTrades').textContent=d.trades;$('btWins').textContent=d.wins;$('btLosses').textContent=d.losses;
  $('btRate').textContent=d.winRate===null?'—':d.winRate+'%';$('btMethod').textContent='Holdout 30%: '+d.testBars+' свечей • покрытие сигналами '+d.coverage+'% • '+d.method;
 }catch(e){$('btMethod').textContent=e.message}
 finally{b.disabled=false;b.textContent='ЗАПУСТИТЬ BACKTEST'}
}
$('marketType').addEventListener('change',()=>{marketsLoaded=false;loadOtcMarkets(true)});
$('symbol').addEventListener('change',()=>{if(isForex()){loadTradingViewChart();$('previewAsset').textContent=$('symbol').selectedOptions[0]?.textContent||'FOREX';$('previewPair').textContent=$('symbol').value+' • '+$('interval').value;return}stopLiveStream();const o=$('symbol').selectedOptions[0];$('previewAsset').textContent=o?o.textContent.split(' [')[0]:'POCKET OPTION OTC';$('previewPair').textContent=$('symbol').value+' • '+$('interval').value;analyze()});
$('interval').addEventListener('change',()=>{if(isForex()){loadTradingViewChart();$('previewPair').textContent=$('symbol').value+' • '+$('interval').value;return}stopLiveStream();$('previewPair').textContent=$('symbol').value+' • '+$('interval').value;analyze()});
$('refreshMarkets').addEventListener('click',()=>loadOtcMarkets(true));
$('analyze').onclick=analyze;$('backtest').onclick=backtest;$('scanMarkets').onclick=scanMarkets;
setInterval(()=>$('clock').textContent=new Date().toLocaleTimeString(),1000);
loadOtcMarkets();
