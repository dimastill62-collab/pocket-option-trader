const $ = id => document.getElementById(id);
let assets = [], selectedSymbol = "", busy = false, lastCandles = [], currentSignal = null, liveSource = null, liveKey = "";
const TF_SECONDS = {"3s":3,"5s":5,"10s":10,"15s":15,"30s":30,"1m":60,"2m":120,"3m":180,"5m":300,"10m":600,"15m":900,"20m":1200,"30m":1800,"1h":3600,"2h":7200,"3h":10800,"4h":14400,"5h":18000};
const fmt = n => Number(n).toLocaleString("en-US",{maximumFractionDigits:6});
const timeFmt = t => new Date(Number(t)*1000).toLocaleTimeString([], {hour:"2-digit",minute:"2-digit",second:TF_SECONDS[$("interval").value]<60?"2-digit":undefined});
async function api(url){
 let lastError;
 for(let attempt=0;attempt<3;attempt++){
  try{
   const r=await fetch(url,{cache:"no-store"});
   let d={};try{d=await r.json()}catch(e){}
   if(!r.ok){
    const error=new Error(d.error||"Ошибка запроса HTTP "+r.status);
    error.retryable=[502,503,504].includes(r.status);
    throw error;
   }
   return d;
  }catch(error){
   lastError=error;
   if(error.retryable===false||attempt===2)throw error;
   await new Promise(resolve=>setTimeout(resolve,700*(2**attempt)));
  }
 }
 throw lastError||new Error("Сетевая ошибка");
}
async function scanPage(url){
 let lastError;
 for(let attempt=0;attempt<3;attempt++){
  const controller=new AbortController();
  const timeout=setTimeout(()=>controller.abort(),65000);
  try{
   const r=await fetch(url,{signal:controller.signal,cache:"no-store"});
   let d={};try{d=await r.json()}catch(e){}
   if(!r.ok){const error=new Error(d.error||"Ошибка сканера HTTP "+r.status);error.retryable=[408,429,500,502,503,504].includes(r.status);throw error;}
   return d;
  }catch(error){
   lastError=error;
   // A timed-out market is isolated by scan(); never repeat the same slow broker request.
   if(error.name==="AbortError"||error.retryable===false||attempt===2)break;
   await new Promise(resolve=>setTimeout(resolve,[1200,3000][attempt]));
  }finally{clearTimeout(timeout);}
 }
 throw new Error("Рынок пропущен после ожидания: "+(lastError?.name==="AbortError"?"тайм-аут 65 секунд":(lastError?.message||"ошибка сети")));
}
function setConnection(ok, detail){
 $("connectionDot").classList.toggle("ok",!!ok);
 $("connectionText").textContent=ok?"Подключено":"Нет соединения";
 $("connectionDetail").textContent=detail||"Pocket Option · guest demo";
}
function renderAssets(){
 const q=$("assetSearch").value.trim().toLowerCase();
 const filtered=assets.filter(x=>(x.name+" "+x.symbol).toLowerCase().includes(q));
 $("visibleCount").textContent=filtered.length+" / "+assets.length;
 $("assetList").innerHTML="";
 if(!filtered.length){$("assetList").innerHTML='<div class="list-placeholder">Активы не найдены.</div>';return}
 filtered.forEach(x=>{
  const row=document.createElement("div");row.className="asset-row"+(x.symbol===selectedSymbol?" selected":"");
  const name=document.createElement("div");const strong=document.createElement("strong");strong.textContent=x.name;
  const sub=document.createElement("small");sub.textContent=x.symbol;name.append(strong,sub);
  const type=document.createElement("span");type.className="asset-type";type.textContent=x.assetType||"FOREX";
  const status=document.createElement("span");status.className="asset-status";status.textContent="● ACTIVE";
  row.append(name,type,status);row.addEventListener("click",()=>selectAsset(x.symbol));$("assetList").appendChild(row);
 });
}
function selectAsset(symbol){
 selectedSymbol=symbol;renderAssets();loadDashboard();loadMTF();
}
async function loadMarkets(refresh=false){
 $("assetCount").textContent="…";$("assetList").innerHTML='<div class="list-placeholder">Подключение к брокеру…</div>';
 try{
  const d=await api("/api/bootstrap"+(refresh?"?refresh=1":""));
  assets=d.symbols||[];
  $("assetCount").textContent=assets.length;
  setConnection(true,"TradingView Forex + Pocket Option OTC");
  if(!assets.length)throw new Error("Каталог Forex TradingView / Pocket Option пуст.");
  if(!selectedSymbol||!assets.some(x=>x.symbol===selectedSymbol))selectedSymbol=assets[0].symbol;
  renderAssets();await loadDashboard();loadMTF();
 }catch(e){
  setConnection(false,"Ошибка WebSocket / guest demo");
  $("assetCount").textContent="—";$("assetList").innerHTML="";
  const msg=document.createElement("div");msg.className="list-placeholder";msg.textContent=e.message;$("assetList").appendChild(msg);
  $("chartEmpty").hidden=false;$("chartEmpty").querySelector("b").textContent="Нет данных брокера";
  $("chartEmpty").querySelector("small").textContent="Проверь доступность Pocket Option guest demo";
  $("sourceLabel").textContent="DISCONNECTED";$("updatedAt").textContent="Connection error";
 }
}
function drawChart(rows){
 const canvas=$("priceChart"),ctx=canvas.getContext("2d"),rect=canvas.getBoundingClientRect();
 const dpr=window.devicePixelRatio||1,w=Math.max(300,rect.width),h=Math.max(180,rect.height);
 canvas.width=Math.round(w*dpr);canvas.height=Math.round(h*dpr);ctx.setTransform(dpr,0,0,dpr,0,0);
 ctx.clearRect(0,0,w,h);
 if(!rows||!rows.length)return;
 const pad={top:14,right:12,bottom:22,left:5},cw=w-pad.left-pad.right,ch=h-pad.top-pad.bottom;
 const lo=Math.min(...rows.map(x=>x.low)),hi=Math.max(...rows.map(x=>x.high)),range=hi-lo||Math.max(Math.abs(hi)*.0001,.00001);
 const min=lo-range*.08,max=hi+range*.08,span=max-min;
 const y=v=>pad.top+(max-v)/span*ch;
 const step=cw/rows.length,bodyW=Math.max(2,Math.min(10,step*.58));
 ctx.strokeStyle="#202d3b";ctx.lineWidth=1;ctx.setLineDash([3,5]);
 for(let i=0;i<5;i++){const yy=pad.top+ch*i/4;ctx.beginPath();ctx.moveTo(pad.left,yy);ctx.lineTo(w-pad.right,yy);ctx.stroke()}
 ctx.setLineDash([]);
 rows.forEach((c,i)=>{
  const x=pad.left+step*(i+.5),up=c.close>=c.open,color=up?"#35d69a":"#ff687e";
  ctx.strokeStyle=color;ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(x,y(c.high));ctx.lineTo(x,y(c.low));ctx.stroke();
  const top=Math.min(y(c.open),y(c.close)),bh=Math.max(1.5,Math.abs(y(c.open)-y(c.close)));
  ctx.fillStyle=color;ctx.fillRect(x-bodyW/2,top,bodyW,bh);
 });
 const last=rows[rows.length-1],lastY=y(last.close);
 ctx.strokeStyle="#53dca8";ctx.setLineDash([4,4]);ctx.beginPath();ctx.moveTo(pad.left,lastY);ctx.lineTo(w-pad.right,lastY);ctx.stroke();ctx.setLineDash([]);
 $("yTop").textContent=fmt(max);$("yMid").textContent=fmt((max+min)/2);$("yLow").textContent=fmt(min);
 $("candleCount").textContent=rows.length+" CANDLES";
}
function renderSignal(d){
 d={...d};
 if(activeMode==="safe"||activeMode==="sniper"){
  const required=activeMode==="sniper"?92:85;
  const score=Number(d.quality_score??d.qualityScore??d.strength??0);
  const factors=Number(d.available_factors??d.availableFactors??0);
  if(score<required||factors<40){d.signal="WAIT";d.modeGuardReason="Консервативный фильтр: требуется качество "+required+"/100 и не менее 40 доступных факторов."}
 }
 renderProDetails(d);recordSignal(d);
 currentSignal=d;lastCandles=d.candles||[];
 const asset=assets.find(x=>x.symbol===selectedSymbol);
 $("assetName").textContent=asset?.name||selectedSymbol;
 $("assetSymbol").textContent=selectedSymbol+" · "+(asset?.assetType||"FOREX");
 $("ticketPayout").textContent=d.payout!=null?String(d.payout)+"%":"Не получена";
 $("ticketSession").textContent="Feed only · режим аккаунта не подтверждён";
 $("lastPrice").textContent=fmt(d.price);
 $("priceChange").textContent="POCKET OPTION QUOTE";
 $("sourceLabel").textContent="POCKET OPTION WEBSOCKET";
 $("updatedAt").textContent=new Date().toLocaleTimeString();
 $("signalWord").textContent=d.signal==="BUY"?"ВВЕРХ":d.signal==="SELL"?"ВНИЗ":"НЕТ СИГНАЛА";
 $("signalCaption").textContent=d.modeGuardReason|| (d.signal==="BUY"?"Направление цены вверх":d.signal==="SELL"?"Направление цены вниз":"Нет подтверждённого направления");
 $("signalState").textContent=d.signal==="BUY"?"UP":d.signal==="SELL"?"DOWN":"NO SIGNAL";
 $("signalArrow").textContent=d.signal==="BUY"?"↑":d.signal==="SELL"?"↓":"—";
 $("signalOrb").className="signal-orb "+d.signal.toLowerCase();
 $("confidence").textContent=(d.strength??0)+" / 100";
 $("confidenceBar").style.width=(d.strength??0)+"%";

 $("chartEmpty").hidden=true;drawChart(lastCandles);
}
async function loadDashboard(){
 if(!selectedSymbol)return;
 const key=selectedSymbol+"|"+$("interval").value;
 if(liveKey===key&&liveSource)return;
 if(liveSource){liveSource.close();liveSource=null}
 liveKey=key;busy=false;
 $("chartEmpty").hidden=false;
 $("chartEmpty").querySelector("b").textContent="Подключаем живые свечи";
 $("chartEmpty").querySelector("small").textContent="Открываем поток Pocket Option";
 $("signalWord").textContent="ПОИСК СИГНАЛА";$("signalCaption").textContent="Ожидаем подтверждение направления";
 $("signalState").textContent="CONNECTING";
 const source=new EventSource("/api/stream?"+new URLSearchParams({symbol:selectedSymbol,interval:$("interval").value}));
 liveSource=source;
 source.onopen=()=>setConnection(true,"Pocket Option · live candle stream");
 source.onmessage=event=>{
  try{
   const d=JSON.parse(event.data);
   if(d.error)throw new Error(d.error);
   renderSignal(d);
   $("updatedAt").textContent=new Date().toLocaleTimeString();
   $("sourceLabel").textContent="POCKET OPTION LIVE WEBSOCKET";
  }catch(e){$("updatedAt").textContent="Feed parse error"}
 };
 source.addEventListener("feed_wait",event=>{
  try{
   const d=JSON.parse(event.data);
   $("chartEmpty").hidden=false;
   $("chartEmpty").querySelector("b").textContent="Ожидаем котировки Pocket Option";
   $("chartEmpty").querySelector("small").textContent=d.error||"Подписка на выбранный актив активна; ждём первые реальные тики.";
   $("signalWord").textContent="ОЖИДАНИЕ ДАННЫХ";
   $("signalCaption").textContent="Поток не закрыт — получение котировок продолжается";
   $("signalState").textContent="WAITING FOR TICKS";
   setConnection(true,"Pocket Option · ждём тики выбранного актива");
  }catch(e){}
 });
 source.addEventListener("feed_error",event=>{
  try{
   const d=JSON.parse(event.data);
   $("chartEmpty").hidden=false;
   $("chartEmpty").querySelector("b").textContent="Поток остановлен";
   $("chartEmpty").querySelector("small").textContent=d.error||"Ошибка Pocket Option feed";
   $("updatedAt").textContent="Feed error";setConnection(false,"WebSocket stream error");
  }catch(e){}
  source.close();if(liveSource===source)liveSource=null;
 });
 source.onerror=()=>{
  $("updatedAt").textContent="Reconnecting…";
  $("signalState").textContent="RECONNECTING";
  setConnection(false,"Восстанавливаем поток котировок · брокерский WS на сервере");
 };
}


async function loadMTF(){
 if(!selectedSymbol)return;
 const box=$("mtfResults"),button=$("mtfRefresh");
 if(button)button.disabled=true;
 box.innerHTML='<div class="list-placeholder">Сравниваем закрытые свечи 3m · 5m · 15m · 1h…</div>';
 try{
  const d=await api("/api/mtf?"+new URLSearchParams({symbol:selectedSymbol,timeframes:"3m,5m,15m,1h"}));
  $("mtfDecision").textContent=d.signal||"WAIT";
  $("mtfDecision").className="mtf-"+String(d.signal||"WAIT").toLowerCase();
  $("mtfReady").textContent=(d.readyCount??0)+" / "+(d.requestedTimeframes||[]).length;
  $("mtfConflict").textContent=d.conflict?"YES":"NO";
  $("mtfNote").textContent=d.note||"";
  box.innerHTML="";
  (d.results||[]).forEach(x=>{
   const card=document.createElement("div");card.className="mtf-card";
   const head=document.createElement("div");head.className="mtf-card-head";
   const tf=document.createElement("b");tf.textContent=x.timeframe;
   const sig=document.createElement("span");sig.className="mtf-"+String(x.signal||"WAIT").toLowerCase();sig.textContent=x.status==="ready"?x.signal:"NO DATA";
   head.append(tf,sig);
   const detail=document.createElement("div");detail.className="mtf-card-detail";
   detail.textContent=x.status==="ready"?"Strength "+x.strength+"/100 · BUY "+x.buyVotes+" · SELL "+x.sellVotes:x.error||"Недостаточно данных";
   card.append(head,detail);box.appendChild(card);
  });
 }catch(e){
  $("mtfDecision").textContent="WAIT";$("mtfReady").textContent="0 / 4";$("mtfConflict").textContent="—";
  box.innerHTML="";const msg=document.createElement("div");msg.className="list-placeholder";msg.textContent=e.message;box.appendChild(msg);
 }finally{if(button)button.disabled=false}
}

async function scan(){
 const b=$("scanButton"),interval=$("interval").value;
 b.disabled=true;
 const all=[];
 let offset=0,total=assets.length,buy=0,sell=0,wait=0,noData=0;
 $("scanResults").innerHTML='<div class="list-placeholder">Сканируем Forex и OTC-рынки…</div>';
 const meta=$("scanMeta");
 try{
  do{
   b.textContent="SCANNING "+Math.min(offset+1,total||119)+"/"+(total||"…");
   let d;
   try{
    d=await scanPage("/api/scan?interval="+encodeURIComponent(interval)+"&offset="+offset+"&limit=2");
   }catch(pageError){
    const failed=assets[offset];
    if(!failed)throw pageError;
    all.push({symbol:failed.symbol,name:failed.name,signal:"NO_DATA",strength:0,error:pageError.message});
    noData++;offset++;
    $("scanBuy").textContent=buy;$("scanSell").textContent=sell;$("scanTotal").textContent=all.length;
    if(meta)meta.textContent="Проверено "+all.length+" / "+total+" · WAIT "+wait+" · NO DATA "+noData+" · пропущен медленный рынок "+failed.symbol+" · "+interval;
    $("scanResults").innerHTML='<div class="list-placeholder">Проверено '+all.length+' из '+total+' рынков… Медленный актив пропущен, сканирование продолжается.</div>';
    continue;
   }
   total=d.total??total;
   all.push(...(d.results||[]));
   buy+=d.buy||0;sell+=d.sell||0;wait+=d.wait||0;noData+=d.no_data||0;
   offset=d.next_offset??(offset+(d.results||[]).length);
   $("scanBuy").textContent=buy;$("scanSell").textContent=sell;$("scanTotal").textContent=all.length;
   if(meta)meta.textContent="Проверено "+all.length+" / "+total+" · WAIT "+wait+" · NO DATA "+noData+" · "+interval;
   $("scanResults").innerHTML='<div class="list-placeholder">Проверено '+all.length+' из '+total+' рынков…</div>';
   if(!(d.results||[]).length)break;
  }while(offset<total);
  const directional=all.filter(x=>x.signal==="BUY"||x.signal==="SELL");
  directional.sort((a,b)=>(b.strength||0)-(a.strength||0));
  $("scanResults").innerHTML="";
  directional.forEach(x=>{
   const row=document.createElement("div");row.className="scan-row";
   const n=document.createElement("div"),s=document.createElement("strong"),sub=document.createElement("small");
   s.textContent=x.name||x.symbol;sub.textContent=x.symbol;n.append(s,sub);
   const side=document.createElement("span");side.className="scan-side "+String(x.signal).toLowerCase();side.textContent=x.signal==="BUY"?"↑ ВВЕРХ":"↓ ВНИЗ";
   const conf=document.createElement("span");conf.className="scan-conf";
   conf.textContent=(x.strength!=null?x.strength+"/100":"—");
   const detail=document.createElement("small");detail.className="scan-detail";
   detail.textContent="BUY "+(x.buy_votes??"—")+" · SELL "+(x.sell_votes??"—")+" / 50 факторов · сила сигнала";
   row.append(n,side,conf,detail);row.addEventListener("click",()=>selectAsset(x.symbol));$("scanResults").appendChild(row);
  });
  if(!directional.length)$("scanResults").textContent="Пока нет подтверждённых сигналов вверх или вниз.";
  const waitRows=all.filter(x=>x.signal==="WAIT");
  const noDataRows=all.filter(x=>x.signal==="NO_DATA");
  const scoreCounts={};
  waitRows.forEach(x=>{const k=String(x.score??0);scoreCounts[k]=(scoreCounts[k]||0)+1});
  const scoreText=Object.entries(scoreCounts).sort((a,b)=>Number(a[0])-Number(b[0])).map(([k,v])=>k+":"+v).join(" ");
  const examples=waitRows.slice().sort((a,b)=>Math.max(b.buy_votes||0,b.sell_votes||0)-Math.max(a.buy_votes||0,a.sell_votes||0)).slice(0,4)
    .map(x=>(x.symbol||x.name)+" BUY "+(x.buy_votes??0)+"/50 · SELL "+(x.sell_votes??0)+"/50"+(x.indicator_buy_votes!=null?" · IND "+x.indicator_buy_votes+"/"+x.indicator_sell_votes+" · TA "+x.ta_buy_votes+"/"+x.ta_sell_votes:"")).join(" · ");
  const errors=noDataRows.slice(0,3).map(x=>(x.symbol||"")+": "+(x.error||"нет данных")).join(" · ");
  if(meta)meta.textContent="Готово: "+all.length+" проверено · сигналов вверх: "+buy+" · вниз: "+sell+" · "+interval+". Публикуются только подтверждённые направления.";

 }catch(e){
  $("scanResults").textContent="Ошибка сканирования после "+all.length+" активов: "+e.message;
  if(meta)meta.textContent="Сканирование прервано на "+all.length+" / "+(total||"неизвестно");
 }finally{b.disabled=false;b.textContent="SCAN ALL ↗"}
}
$("assetSearch").addEventListener("input",renderAssets);
$("interval").addEventListener("change",()=>{loadDashboard();loadMTF()});
$("refreshMarkets").addEventListener("click",()=>loadMarkets(true));
$("analyzeButton").addEventListener("click",loadDashboard);
$("scanButton").addEventListener("click",scan);
$("mtfRefresh").addEventListener("click",loadMTF);
$("clock").textContent=new Date().toLocaleTimeString();
setInterval(()=>$("clock").textContent=new Date().toLocaleTimeString(),1000);

window.addEventListener("resize",()=>{if(lastCandles.length)drawChart(lastCandles)});
window.addEventListener("keydown",e=>{if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==="k"){e.preventDefault();$("assetSearch").focus()}});
loadMarkets();

const MODE_COPY={
 fast:"Быстрое направление по текущему активу и выбранному таймфрейму.",
 pro:"AI PRO раскрывает доступные факторы, голоса индикаторов и причины BUY / SELL / WAIT.",
 mtf:"Сверка направлений по нескольким независимым таймфреймам. При конфликте или нехватке истории — WAIT.",
 scanner:"Последовательная проверка доступных Forex и OTC активов. Автоматическое открытие сделок отключено.",
 scalping:"Скальпинг: короткий интервал 3 секунды для быстрых наблюдений. Высокая волатильность и шум; сигнал не гарантирован.",
 trend:"Тренд: рабочий интервал 5 минут для поиска устойчивого направления. Подтверждение тренда не означает прогноз результата.",
 safe:"Безопасный: консервативный профиль на 15 минутах. Показывает направление только при строгом качестве данных и сильном подтверждении; иначе WAIT. Риска без потерь не существует.",
 sniper:"Снайпер: редкие точечные сигналы на 1 минуте. Требует качества не ниже 92/100 и минимум 40 доступных факторов; иначе WAIT.",
 analytics:"Локальная история наблюдений текущей сессии. Статистика точности не заявляется без отдельного проверенного теста."
};
let activeMode="fast",signalHistory=[];
function setMode(mode){
 if(!MODE_COPY[mode])return;
 activeMode=mode;document.body.dataset.mode=mode;
 document.querySelectorAll(".mode-tab").forEach(button=>{
  const active=button.dataset.mode===mode;
  button.classList.toggle("active",active);button.setAttribute("aria-selected",String(active));
 });
 $("modeDescription").textContent=MODE_COPY[mode];
 const presets={scalping:"3s",trend:"5m",safe:"15m",sniper:"1m"};
 if(presets[mode]&&$("interval").value!==presets[mode]){$("interval").value=presets[mode];loadDashboard();loadMTF();}
 const targets={mtf:"mtf",scanner:"scanner",analytics:"analytics",pro:"proDetails",fast:"terminal",scalping:"terminal",trend:"terminal",safe:"terminal",sniper:"terminal"};
 const target=$(targets[mode]||"terminal");
 if(target)target.scrollIntoView({behavior:"smooth",block:"start"});
}
function renderProDetails(d){
 const reasons=Array.isArray(d.reasons)?d.reasons:[];
 const factors=Array.isArray(d.factors)?d.factors:[];
 $("proFactorCount").textContent=(d.available_factors??d.availableFactors??factors.length??0)+" / 50 ФАКТОРОВ";
 $("proSummary").textContent="Решение: "+(d.signal||"WAIT")+" · сила: "+(d.strength??0)+"/100 · BUY: "+(d.buy_votes??d.buyVotes??"—")+" · SELL: "+(d.sell_votes??d.sellVotes??"—")+". Сила индикаторного согласия не является вероятностью выигрыша.";
 $("proReasons").innerHTML="";
 (reasons.length?reasons:["Нет подтверждённых причин — ожидание данных или сигнала."]).slice(0,12).forEach(reason=>{
  const item=document.createElement("span");item.className="pro-reason";item.textContent=String(reason);$("proReasons").appendChild(item);
 });
 $("proFactors").innerHTML="";
 factors.slice(0,50).forEach(factor=>{
  const item=document.createElement("div");item.className="pro-factor";
  const name=document.createElement("span");name.textContent=factor.name||factor.label||factor.id||"Фактор";
  const value=document.createElement("b");value.textContent=factor.signal||factor.vote||factor.value||"—";
  item.append(name,value);$("proFactors").appendChild(item);
 });
}
function recordSignal(d){
 const stamp=d.candleTime||d.candle_time||d.updatedAt||d.updated_at||"";
 const key=[selectedSymbol,$("interval").value,d.signal,stamp].join("|");
 if(signalHistory.length&&signalHistory[0].key===key)return;
 signalHistory.unshift({key,symbol:selectedSymbol,interval:$("interval").value,signal:d.signal||"WAIT",strength:d.strength??0,time:new Date().toLocaleTimeString()});
 signalHistory=signalHistory.slice(0,100);
 renderHistory();
}
function renderHistory(){
 const counts={BUY:0,SELL:0,WAIT:0};
 signalHistory.forEach(row=>counts[row.signal]=(counts[row.signal]||0)+1);
 $("historyTotal").textContent=signalHistory.length;$("historyBuy").textContent=counts.BUY;$("historySell").textContent=counts.SELL;$("historyWait").textContent=counts.WAIT;
 const list=$("historyList");list.innerHTML="";
 if(!signalHistory.length){list.innerHTML='<div class="list-placeholder">История появится после получения сигналов.</div>';return;}
 signalHistory.forEach(row=>{
  const item=document.createElement("div");item.className="history-row";
  const symbol=document.createElement("b");symbol.textContent=row.symbol;
  const side=document.createElement("span");side.className="history-side "+row.signal.toLowerCase();side.textContent=row.signal;
  const strength=document.createElement("span");strength.textContent=row.strength+"/100";
  const time=document.createElement("small");time.textContent=row.time+" · "+row.interval;
  item.append(symbol,side,strength,time);list.appendChild(item);
 });
}
document.querySelectorAll(".mode-tab").forEach(button=>button.addEventListener("click",()=>setMode(button.dataset.mode)));

setMode("fast");
