const $=id=>document.getElementById(id);
let busy=false, marketsLoaded=false;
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
  wrap.title=new Date(x.time).toLocaleString()+' • O '+fmt(x.open)+' H '+fmt(x.high)+' L '+fmt(x.low)+' C '+fmt(x.close);
  wrap.append(wick,body);el.appendChild(wrap)
 })
}
async function loadOtcMarkets(refresh=false){
 const select=$('symbol');select.disabled=true;select.innerHTML='<option value="">Загрузка всех OTC-активов Pocket Option...</option>';
 $('assetCount').textContent='ЗАГРУЗКА СПИСКА';
 try{
  const d=await get('/api/otc/markets'+(refresh?'?refresh=1':''));
  select.innerHTML='';
  d.symbols.forEach(x=>{
   const o=document.createElement('option');o.value=x.symbol;
   const raw=x.payout;
   const payoutValue=raw&&typeof raw==='object'?(raw.value??raw.percentage??raw.percent??raw.payout??raw.rate):raw;
   const payoutNumber=typeof payoutValue==='string'?Number(payoutValue.replace('%','').trim()):Number(payoutValue);
   const payout=Number.isFinite(payoutNumber)&&payoutValue!==null&&payoutValue!==''?' • '+payoutNumber+'%':'';
   o.textContent=(x.name||x.symbol)+' ['+x.symbol+']'+(x.open===false?' • закрыт':'')+payout;
   select.appendChild(o)
  });
  if(!d.symbols.length)throw Error('Pocket Option не вернул OTC-активы.');
  const first=d.symbols.find(x=>x.open!==false)||d.symbols[0];
  select.value=first.symbol;marketsLoaded=true;
  $('assetCount').textContent=d.count+' OTC-АКТИВОВ • POCKET OPTION';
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
async function analyze(){
 if(busy||!marketsLoaded||!$('symbol').value)return;
 busy=true;$('analyze').disabled=true;$('analyze').textContent='АНАЛИЗ...';
 try{
  const p=new URLSearchParams({symbol:$('symbol').value,interval:$('interval').value});
  const d=await get('/api/analyze?'+p);
  $('signal').className='signal '+d.signal.toLowerCase();
  $('signalIcon').textContent=d.signal==='BUY'?'↗':d.signal==='SELL'?'↘':'—';
  $('signalText').textContent=d.signal;$('price').textContent=fmt(d.price);
  $('confidence').textContent=d.confidence+' / 100';$('score').textContent=d.score+'/5';
  $('expiry').textContent=({'5s':'5 секунд','15s':'15 секунд','30s':'30 секунд','1m':'1 минута','2m':'2 минуты','3m':'3 минуты','5m':'5 минут','10m':'10 минут','15m':'15 минут','30m':'30 минут','1h':'1 час'}[d.interval]||d.interval);$('payoutBox').hidden=d.payout==null;
  $('payout').textContent=d.payout==null?'—':String(d.payout).replace('%','')+'%';
  $('rsi').textContent=d.rsi;$('adx').textContent=d.adx;
  $('ema').textContent=d.ema9>d.ema21?'BULLISH':d.ema9<d.ema21?'BEARISH':'NEUTRAL';
  $('macd').textContent=d.macd>d.macdSignal?'BULLISH':'BEARISH';
  $('source').textContent=d.dataSource;$('updated').textContent='СИГНАЛ ОБНОВЛЁН '+new Date().toLocaleTimeString();
  $('reasons').innerHTML='';d.reasons.forEach(t=>{const s=document.createElement('span');s.className='reason';s.textContent=t;$('reasons').appendChild(s)});
  drawChart(d.candles);
 }catch(e){$('updated').textContent='ОШИБКА АНАЛИЗА';$('reasons').textContent=e.message}
 finally{busy=false;$('analyze').disabled=false;$('analyze').innerHTML='АНАЛИЗИРОВАТЬ <span>↗</span>'}
}
async function backtest(){
 if(!marketsLoaded||!$('symbol').value)return;
 const b=$('backtest');b.disabled=true;b.textContent='ПРОВЕРКА...';
 try{
  const p=new URLSearchParams({symbol:$('symbol').value,interval:$('interval').value});
  const d=await get('/api/backtest?'+p);
  $('btTrades').textContent=d.trades;$('btWins').textContent=d.wins;$('btLosses').textContent=d.losses;
  $('btRate').textContent=d.winRate===null?'—':d.winRate+'%';$('btMethod').textContent='Holdout 30%: '+d.testBars+' свечей • покрытие сигналами '+d.coverage+'% • '+d.method;
 }catch(e){$('btMethod').textContent=e.message}
 finally{b.disabled=false;b.textContent='ЗАПУСТИТЬ BACKTEST'}
}
$('symbol').addEventListener('change',analyze);
$('interval').addEventListener('change',analyze);
$('refreshMarkets').addEventListener('click',()=>loadOtcMarkets(true));
$('analyze').onclick=analyze;$('backtest').onclick=backtest;
setInterval(()=>$('clock').textContent=new Date().toLocaleTimeString(),1000);
loadOtcMarkets();
