const $ = id => document.getElementById(id);

/* Top market tabs mirror the compact instrument strip in the reference. */
function renderQuickAssets(){
 const host=$("quickAssets");if(!host)return;
 host.innerHTML="";
 assets.slice(0,8).forEach(item=>{
  const button=document.createElement("button");
  button.type="button";button.className="quick-asset"+(item.symbol===selectedSymbol?" active":"");
  const label=document.createElement("span");
  const name=document.createElement("strong");name.textContent=item.name;
  const symbol=document.createElement("small");symbol.textContent=item.symbol;
  label.append(name,symbol);
  const marker=document.createElement("i");marker.textContent="●";
  button.append(label,marker);button.addEventListener("click",()=>selectAsset(item.symbol));
  host.appendChild(button);
 });
}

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
   if(!r.ok){const error=new Error(d.error||"Ошибка сканера HTTP "+r.status);error.retryable=false;throw error;}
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
function setConnection(ok, detail, state){
 const status=state||(ok?"connected":"offline");
 const connected=status==="connected";
 $("connectionDot").classList.toggle("ok",connected);
 $("connectionText").textContent=connected?"Котировки идут":status==="waiting"?"Ожидание котировок":status==="checking"?"Проверка потока":"Нет соединения";
 $("connectionDetail").textContent=detail||"Pocket Option · read-only feed";
 const live=$("liveStatus");
 if(live){
  live.classList.toggle("ok",connected);
  live.classList.toggle("offline",status==="offline");
  live.classList.toggle("checking",status==="checking"||status==="waiting");
  live.lastChild.textContent=connected?" FEED CONNECTED":status==="waiting"?" FEED WAITING":status==="checking"?" FEED CHECKING":" FEED OFFLINE";
 }
}
const favoriteSymbols=new Set((()=>{try{return JSON.parse(localStorage.getItem("poFavoriteAssets")||"[]")}catch(e){return []}})());
let activeMarketFilter="all",activeCategoryFilter="ALL";
function toggleFavorite(symbol){
 if(favoriteSymbols.has(symbol))favoriteSymbols.delete(symbol);else favoriteSymbols.add(symbol);
 try{localStorage.setItem("poFavoriteAssets",JSON.stringify([...favoriteSymbols]));}catch(e){}
 renderAssets();
}
function renderAssets(){
 renderQuickAssets();
 const refSelect=$("referenceAsset");
 if(refSelect){const current=selectedSymbol;refSelect.innerHTML="";assets.forEach(x=>{const o=document.createElement("option");o.value=x.symbol;o.textContent=x.name+" · "+x.symbol+(x.assetType==="OTC"?" OTC":"");refSelect.appendChild(o)});refSelect.value=current;}
 const q=$("assetSearch").value.trim().toLowerCase();
 const filtered=assets.filter(x=>{
  const matchesQuery=(x.name+" "+x.symbol).toLowerCase().includes(q);
  const matchesMarket=activeMarketFilter==="all"||(activeMarketFilter==="OTC"?x.assetType==="OTC":activeMarketFilter==="EXCHANGE"?x.assetType!=="OTC":favoriteSymbols.has(x.symbol));
  const matchesCategory=activeCategoryFilter==="ALL"||x.assetType===activeCategoryFilter;
  return matchesQuery&&matchesMarket&&matchesCategory;
 });
 $("visibleCount").textContent=filtered.length+" / "+assets.length;
 $("assetList").innerHTML="";
 if(!filtered.length){$("assetList").innerHTML='<div class="list-placeholder">Активы не найдены в выбранном фильтре.</div>';return}
 filtered.forEach(x=>{
  const row=document.createElement("div");row.className="asset-row"+(x.symbol===selectedSymbol?" selected":"");
  const name=document.createElement("div");const strong=document.createElement("strong");strong.textContent=x.name;
  const sub=document.createElement("small");sub.textContent=x.symbol;name.append(strong,sub);
  const payout=document.createElement("span");payout.className="asset-payout";
  const payoutValue=Number(x.payout);payout.textContent=Number.isFinite(payoutValue)&&payoutValue>0?(payoutValue<=1?Math.round(payoutValue*100):Math.round(payoutValue))+"%":"—";
  const type=document.createElement("span");type.className="asset-type";type.textContent=x.assetType||"FOREX";
  const favorite=document.createElement("button");favorite.type="button";favorite.className="asset-favorite"+(favoriteSymbols.has(x.symbol)?" active":"");favorite.textContent=favoriteSymbols.has(x.symbol)?"★":"☆";favorite.title=favoriteSymbols.has(x.symbol)?"Убрать из избранного":"Добавить в избранное";favorite.setAttribute("aria-label",favorite.title);
  favorite.addEventListener("click",event=>{event.stopPropagation();toggleFavorite(x.symbol);});
  row.append(name,payout,type,favorite);row.addEventListener("click",()=>selectAsset(x.symbol));$("assetList").appendChild(row);
 });
}
document.querySelectorAll(".asset-filter").forEach(button=>{
 button.setAttribute("aria-pressed",String(button.classList.contains("active")));
 button.addEventListener("click",()=>{
  activeMarketFilter=button.dataset.market||"all";
  document.querySelectorAll(".asset-filter").forEach(item=>{const active=item===button;item.classList.toggle("active",active);item.setAttribute("aria-pressed",String(active));});
  renderAssets();
 });
});
document.querySelectorAll(".asset-category").forEach(button=>{
 button.setAttribute("aria-pressed",String(button.classList.contains("active")));
 button.addEventListener("click",()=>{
  activeCategoryFilter=button.dataset.category||"ALL";
  document.querySelectorAll(".asset-category").forEach(item=>{const active=item===button;item.classList.toggle("active",active);item.setAttribute("aria-pressed",String(active));});
  renderAssets();
 });
});

function selectAsset(symbol){
 selectedSymbol=symbol;renderAssets();loadDashboard();
}
async function loadMarkets(refresh=false){
 $("assetCount").textContent="…";$("assetList").innerHTML='<div class="list-placeholder">Подключение к брокеру…</div>';
 try{
  const d=await api("/api/bootstrap"+(refresh?"?refresh=1":""));
  assets=d.symbols||[];
  $("assetCount").textContent=assets.length;
  setConnection(true,"Каталог получен · проверяем реальные тики", "checking");
  if(!assets.length)throw new Error("Каталог Forex TradingView / Pocket Option пуст.");
  if(!selectedSymbol||!assets.some(x=>x.symbol===selectedSymbol)){const preferred=assets.find(x=>x.assetType==="FOREX")||assets.find(x=>x.assetType==="OTC")||assets[0];selectedSymbol=preferred.symbol;}
  renderAssets();await loadDashboard();
 }catch(e){
  setConnection(false,"Ошибка потока Pocket Option");
  $("assetCount").textContent="—";$("assetList").innerHTML="";
  const msg=document.createElement("div");msg.className="list-placeholder";msg.textContent=e.message;$("assetList").appendChild(msg);
  $("chartEmpty").hidden=false;$("chartEmpty").querySelector("b").textContent="Нет данных брокера";
  $("chartEmpty").querySelector("small").textContent="Проверь доступность read-only WebSocket Pocket Option";
  $("sourceLabel").textContent="DISCONNECTED";$("updatedAt").textContent="Connection error";
 }
}
const chartState={sma20:true,sma50:true,ema50:true,volume:true,band:true,bbPeriod:20,bbMultiplier:2,hoverIndex:-1,visibleCount:100,offset:0,livePrice:null,displayPrice:null};
let chartAnimationFrame=0;
function animateLivePrice(){
 if(chartAnimationFrame)cancelAnimationFrame(chartAnimationFrame);
 const started=performance.now(),from=Number.isFinite(chartState.displayPrice)?chartState.displayPrice:chartState.livePrice,to=chartState.livePrice;
 if(!Number.isFinite(from)||!Number.isFinite(to)||from===to){chartState.displayPrice=to;if(lastCandles.length)drawChart(lastCandles);return;}
 const tick=now=>{const t=Math.min(1,(now-started)/260),eased=1-Math.pow(1-t,3);chartState.displayPrice=from+(to-from)*eased;if(lastCandles.length)drawChart(lastCandles);if(t<1)chartAnimationFrame=requestAnimationFrame(tick);else chartAnimationFrame=0;};
 chartAnimationFrame=requestAnimationFrame(tick);
}
function rollingBands(rows,period=20,multiplier=2){
 return rows.map((row,index)=>{if(index+1<period)return null;let sum=0;for(let k=index-period+1;k<=index;k++)sum+=Number(rows[k].close);const mean=sum/period;let variance=0;for(let k=index-period+1;k<=index;k++)variance+=Math.pow(Number(rows[k].close)-mean,2);const deviation=Math.sqrt(variance/period)*multiplier;return {mid:mean,upper:mean+deviation,lower:mean-deviation};});
}
function movingAverage(rows,period){
 return rows.map((row,index)=>{
  if(index+1<period)return null;
  let sum=0;for(let k=index-period+1;k<=index;k++)sum+=Number(rows[k].close);
  return sum/period;
 });
}
function drawChart(rows){
 const canvas=$("priceChart"),ctx=canvas.getContext("2d"),rect=canvas.getBoundingClientRect();
 const dpr=window.devicePixelRatio||1,w=Math.max(300,rect.width),h=Math.max(180,rect.height);
 canvas.width=Math.round(w*dpr);canvas.height=Math.round(h*dpr);ctx.setTransform(dpr,0,0,dpr,0,0);
 ctx.clearRect(0,0,w,h);
 if(!rows||!rows.length)return;
 chartState.visibleCount=Math.max(20,Math.min(rows.length,chartState.visibleCount));
 chartState.offset=Math.max(0,Math.min(Math.max(0,rows.length-chartState.visibleCount),chartState.offset));
 const end=Math.max(1,rows.length-chartState.offset),start=Math.max(0,end-chartState.visibleCount);
 rows=rows.slice(start,end);
 const pad={top:16,right:66,bottom:25,left:8},cw=w-pad.left-pad.right,ch=h-pad.top-pad.bottom;
 const livePrice=chartState.offset===0&&Number.isFinite(chartState.displayPrice??chartState.livePrice)?(chartState.displayPrice??chartState.livePrice):null;
 const lo=Math.min(...rows.map(x=>Number(x.low)),...(livePrice===null?[]:[livePrice])),hi=Math.max(...rows.map(x=>Number(x.high)),...(livePrice===null?[]:[livePrice])),range=hi-lo||Math.max(Math.abs(hi)*.0001,.00001);
 const min=lo-range*.08,max=hi+range*.08,span=max-min;
 const visibleCount=$("chartVisibleCount"),visibleRange=$("chartVisibleRange"),lastCandle=$("chartLastCandle");
 if(visibleCount)visibleCount.textContent=String(rows.length);
 if(visibleRange)visibleRange.textContent=fmt(hi)+" / "+fmt(lo);
 if(lastCandle){const last=rows[rows.length-1],up=Number(last.close)>=Number(last.open),stamp=new Date(Number(last.time)*1000);lastCandle.textContent=(up?"▲ ":"▼ ")+(Number.isNaN(stamp.getTime())?"":stamp.toLocaleTimeString([],{hour:"2-digit",minute:"2-digit",second:"2-digit"}));lastCandle.dataset.state=up?"up":"down";lastCandle.title=up?"Последняя видимая свеча закрылась выше открытия":"Последняя видимая свеча закрылась ниже открытия";}

 const y=v=>pad.top+(max-v)/span*ch;
 const step=cw/rows.length,bodyW=Math.max(2,Math.min(10,step*.58));
 const volTop=pad.top+ch*.82,volHeight=ch*.15;
 ctx.strokeStyle="#202d3b";ctx.lineWidth=1;ctx.setLineDash([3,5]);
 for(let i=0;i<5;i++){const yy=pad.top+ch*i/4;ctx.beginPath();ctx.moveTo(pad.left,yy);ctx.lineTo(w-pad.right,yy);ctx.stroke()}
 ctx.setLineDash([]);
 // Soft, animated Bollinger envelope like the reference video. Values come only from broker candles.
 if(chartState.band){
  const bands=rollingBands(rows,chartState.bbPeriod||20,chartState.bbMultiplier||2),valid=bands.map((v,i)=>v?{...v,x:pad.left+step*(i+.5)}:null).filter(Boolean);
  if(valid.length>1){
   const fill=ctx.createLinearGradient(0,pad.top,0,pad.top+ch);fill.addColorStop(0,"rgba(92,184,126,.19)");fill.addColorStop(1,"rgba(92,184,126,.035)");
   ctx.beginPath();valid.forEach((v,i)=>{if(!i)ctx.moveTo(v.x,y(v.upper));else ctx.lineTo(v.x,y(v.upper));});
   for(let i=valid.length-1;i>=0;i--)ctx.lineTo(valid[i].x,y(valid[i].lower));
   ctx.closePath();ctx.fillStyle=fill;ctx.fill();
   ctx.beginPath();valid.forEach((v,i)=>{if(!i)ctx.moveTo(v.x,y(v.mid));else ctx.lineTo(v.x,y(v.mid));});
   ctx.strokeStyle="rgba(115,210,157,.42)";ctx.lineWidth=1.15;ctx.stroke();
   ctx.beginPath();valid.forEach((v,i)=>{if(!i)ctx.moveTo(v.x,y(v.upper));else ctx.lineTo(v.x,y(v.upper));});
   ctx.strokeStyle="rgba(115,210,157,.22)";ctx.lineWidth=1;ctx.stroke();
   ctx.beginPath();valid.forEach((v,i)=>{if(!i)ctx.moveTo(v.x,y(v.lower));else ctx.lineTo(v.x,y(v.lower));});
   ctx.strokeStyle="rgba(115,210,157,.22)";ctx.lineWidth=1;ctx.stroke();
  }
 }
 if(chartState.volume&&rows.some(r=>Number(r.volume)>0)){
  const maxVol=Math.max(...rows.map(r=>Number(r.volume)||0),1);
  rows.forEach((c,i)=>{const x=pad.left+step*(i+.5),v=Number(c.volume)||0;
   ctx.fillStyle=c.close>=c.open?"#35d69a33":"#ff687e33";
   ctx.fillRect(x-bodyW/2,volTop+volHeight*(1-v/maxVol),bodyW,volHeight*v/maxVol);
  });
 }
 if(chartState.chartType==="line"){
  ctx.beginPath();rows.forEach((c,i)=>{const x=pad.left+step*(i+.5),v=y(Number(c.close));if(!i)ctx.moveTo(x,v);else ctx.lineTo(x,v);});
  ctx.strokeStyle="#65dcb0";ctx.lineWidth=2;ctx.shadowColor="#32d69a55";ctx.shadowBlur=7;ctx.stroke();ctx.shadowBlur=0;
 }else{
 rows.forEach((c,i)=>{
  const x=pad.left+step*(i+.5),up=c.close>=c.open,color=up?"#35d69a":"#ff687e";
  ctx.strokeStyle=color;ctx.lineWidth=1;ctx.beginPath();ctx.moveTo(x,y(c.high));ctx.lineTo(x,y(c.low));ctx.stroke();
  const top=Math.min(y(c.open),y(c.close)),bh=Math.max(1.5,Math.abs(y(c.open)-y(c.close)));
  ctx.fillStyle=color;ctx.fillRect(x-bodyW/2,top,bodyW,bh);
 });
 }
 drawTrendRibbon(rows,pad,step,y,ctx);
 drawSignalMarker(rows,pad,step,y,ctx);
 const overlays=[["sma20",20,"#f2c66d",false],["sma50",50,"#8c9cff",false],["ema50",50,"#5bd7e8",true]];
 overlays.forEach(([key,period,color,isEma])=>{
  if(!chartState[key])return;
  const values=isEma?emaSeries(rows,period):movingAverage(rows,period);ctx.beginPath();ctx.strokeStyle=color;ctx.lineWidth=1.5;ctx.setLineDash([]);
  let started=false;values.forEach((v,i)=>{if(v===null)return;const x=pad.left+step*(i+.5);if(!started){ctx.moveTo(x,y(v));started=true}else ctx.lineTo(x,y(v));});
  if(started)ctx.stroke();
 });
 const last=rows[rows.length-1],displayPrice=livePrice===null?Number(last.close):livePrice,lastY=y(displayPrice);
 if(livePrice!==null){const glow=ctx.createRadialGradient(w-pad.right-2,lastY,1,w-pad.right-2,lastY,18);glow.addColorStop(0,"rgba(83,220,168,.24)");glow.addColorStop(1,"rgba(83,220,168,0)");ctx.fillStyle=glow;ctx.fillRect(w-pad.right-20,lastY-18,36,36);}
 ctx.strokeStyle="#53dca8";ctx.lineWidth=1;ctx.setLineDash([5,4]);ctx.beginPath();ctx.moveTo(pad.left,lastY);ctx.lineTo(w-pad.right,lastY);ctx.stroke();ctx.setLineDash([]);
 ctx.fillStyle="#13263a";ctx.fillRect(w-pad.right+4,lastY-9,58,18);ctx.fillStyle="#a9f4d5";ctx.font="9px monospace";ctx.fillText(fmt(displayPrice),w-pad.right+7,lastY+3);
 if(livePrice!==null){ctx.beginPath();ctx.arc(w-pad.right-2,lastY,3.2,0,Math.PI*2);ctx.fillStyle="#72e6b6";ctx.fill();}
 $("yTop").textContent=fmt(max);$("yMid").textContent=fmt((max+min)/2);$("yLow").textContent=fmt(min);
 $("candleCount").textContent=rows.length+" CANDLES";
 canvas._plot={rows,pad,cw,step,y,w,h,start,end};
}
function showChartPoint(event){
 const canvas=$("priceChart"),plot=canvas._plot,tip=$("chartTooltip"),line=$("chartCrosshair");
 if(!plot||!plot.rows.length)return;
 const rect=canvas.getBoundingClientRect(),x=event.clientX-rect.left;
 const index=Math.max(0,Math.min(plot.rows.length-1,Math.floor((x-plot.pad.left)/plot.step)));
 const candle=plot.rows[index];if(!candle)return;
 const px=plot.pad.left+plot.step*(index+.5);
 line.hidden=false;line.style.left=px+"px";
 tip.hidden=false;tip.style.left=Math.min(Math.max(8,px+12),rect.width-190)+"px";
 const date=new Date(Number(candle.time)*1000);
 tip.textContent="O "+fmt(candle.open)+" · H "+fmt(candle.high)+" · L "+fmt(candle.low)+" · C "+fmt(candle.close)+" · "+date.toLocaleTimeString()+" · VOL "+(Number.isFinite(Number(candle.volume))?Number(candle.volume).toLocaleString():"—");
}
const chartCanvas=$("priceChart");
let chartDrag=null;
chartCanvas.addEventListener("wheel",event=>{
 if(!lastCandles.length)return;
 event.preventDefault();
 const factor=event.deltaY>0?1.18:0.85;
 chartState.visibleCount=Math.max(20,Math.min(lastCandles.length,Math.round(chartState.visibleCount*factor)));
 chartState.offset=Math.min(chartState.offset,Math.max(0,lastCandles.length-chartState.visibleCount));
 drawChart(lastCandles);
},{passive:false});
chartCanvas.addEventListener("pointerdown",event=>{
 if(event.button!==0||!lastCandles.length)return;
 chartDrag={x:event.clientX,offset:chartState.offset};
 chartCanvas.setPointerCapture?.(event.pointerId);
 chartCanvas.style.cursor="grabbing";
});
chartCanvas.addEventListener("pointermove",event=>{
 if(chartDrag){
  const step=Math.max(1,chartCanvas._plot?.step||1);
  const delta=Math.round((event.clientX-chartDrag.x)/step);
  chartState.offset=Math.max(0,Math.min(Math.max(0,lastCandles.length-chartState.visibleCount),chartDrag.offset+delta));
  drawChart(lastCandles);
  return;
 }
 showChartPoint(event);
});
const stopChartDrag=()=>{chartDrag=null;chartCanvas.style.cursor="grab";};
chartCanvas.addEventListener("pointerup",stopChartDrag);
chartCanvas.addEventListener("pointercancel",stopChartDrag);
chartCanvas.addEventListener("pointerleave",()=>{if(!chartDrag){$("chartTooltip").hidden=true;$("chartCrosshair").hidden=true;}});
chartCanvas.style.cursor="grab";
const resetChartView=$("chartResetView");
if(resetChartView)resetChartView.addEventListener("click",()=>{
 chartState.offset=0;chartState.visibleCount=Math.min(lastCandles.length||100,100);
 if(lastCandles.length)drawChart(lastCandles);
 $("chartTooltip").hidden=true;$("chartCrosshair").hidden=true;
});
chartCanvas.addEventListener("keydown",event=>{
 if(!lastCandles.length)return;
 if(event.key==="Home"){event.preventDefault();chartState.offset=0;drawChart(lastCandles);}
 else if(event.key==="+"||event.key==="="||event.key==="-"){
  event.preventDefault();const factor=event.key==="-"?1.2:.83;
  chartState.visibleCount=Math.max(20,Math.min(lastCandles.length,Math.round(chartState.visibleCount*factor)));
  chartState.offset=Math.min(chartState.offset,Math.max(0,lastCandles.length-chartState.visibleCount));drawChart(lastCandles);
 }
});
document.querySelectorAll(".indicator-toggle").forEach(button=>button.addEventListener("click",()=>{
 const key=button.dataset.indicator;chartState[key]=!chartState[key];
 button.classList.toggle("active",chartState[key]);button.setAttribute("aria-pressed",String(chartState[key]));
 if(lastCandles.length)drawChart(lastCandles);
}));

/* Reference-terminal polish: trend ribbon, chart modes, signal history and indicator settings. */
chartState.chartType="candles";chartState.ribbon=true;chartState.ribbonPeriod=20;chartState.ribbonWidth=0.45;
function emaSeries(rows,period){
 const alpha=2/(period+1);let value=null;
 return rows.map(row=>{const close=Number(row.close);value=value===null?close:close*alpha+value*(1-alpha);return value;});
}
function drawTrendRibbon(rows,pad,step,y,ctx){
 if(!chartState.ribbon||rows.length<5)return;
 const mid=emaSeries(rows,chartState.ribbonPeriod||20);
 const width=rows.map((r,i)=>{const from=Math.max(1,i-9);let tr=0,n=0;for(let j=from;j<=i;j++){const prev=Number(rows[j-1].close);tr+=Math.max(Number(rows[j].high)-Number(rows[j].low),Math.abs(Number(rows[j].high)-prev),Math.abs(Number(rows[j].low)-prev));n++;}return n?tr/n*(chartState.ribbonWidth||.45):0;});
 ctx.beginPath();mid.forEach((v,i)=>{const x=pad.left+step*(i+.5);if(!i)ctx.moveTo(x,y(v+width[i]));else ctx.lineTo(x,y(v+width[i]));});
 for(let i=mid.length-1;i>=0;i--){const x=pad.left+step*(i+.5);ctx.lineTo(x,y(mid[i]-width[i]));}
 ctx.closePath();ctx.fillStyle="rgba(57,197,135,.105)";ctx.fill();
 ctx.beginPath();mid.forEach((v,i)=>{const x=pad.left+step*(i+.5);if(!i)ctx.moveTo(x,y(v));else ctx.lineTo(x,y(v));});
 ctx.strokeStyle="rgba(89,224,166,.62)";ctx.lineWidth=1.35;ctx.stroke();
}
function drawSignalMarker(rows,pad,step,y,ctx){
 const d=currentSignal;if(chartState.offset!==0||!d||!["BUY","SELL"].includes(d.signal)||d.modeGuardReason||d.historyReady!==true)return;
 const age=Date.now()/1000-Number(d.quoteTimestamp||0);if(age<0||age>30)return;
 const last=rows[rows.length-1];if(!last)return;
 const price=Number(d.price);if(!Number.isFinite(price))return;
 const x=pad.left+step*(rows.length-.5),yy=y(price),up=d.signal==="BUY",color=up?"#42e5a5":"#ff7187";
 ctx.save();ctx.shadowColor=color;ctx.shadowBlur=15;ctx.strokeStyle=color;ctx.fillStyle=color;ctx.lineWidth=1.8;
 ctx.setLineDash([4,4]);ctx.beginPath();ctx.moveTo(pad.left,yy);ctx.lineTo(pad.left+step*rows.length,yy);ctx.stroke();ctx.setLineDash([]);
 ctx.beginPath();ctx.arc(x,yy,5,0,Math.PI*2);ctx.fill();
 ctx.beginPath();ctx.moveTo(x,yy+(up?17:-17));ctx.lineTo(x-7,yy+(up?6:-6));ctx.lineTo(x+7,yy+(up?6:-6));ctx.closePath();ctx.fill();
 ctx.shadowBlur=0;ctx.font="bold 9px monospace";ctx.fillText(up?"BUY · ВВЕРХ":"SELL · ВНИЗ",Math.max(pad.left+3,x-78),Math.max(pad.top+11,yy+(up?-14:24)));
 ctx.restore();
}
function openIndicatorSettings(){
 let modal=$("indicatorSettingsOverlay");if(!modal){
  modal=document.createElement("div");modal.id="indicatorSettingsOverlay";modal.className="signal-launch-overlay settings-overlay";
  modal.innerHTML='<div class="signal-launch-card settings-card" role="dialog" aria-modal="true" aria-labelledby="indicatorSettingsTitle"><button class="signal-launch-close" type="button" aria-label="Закрыть">×</button><div class="signal-launch-kicker">CHART CONFIGURATION</div><h2 id="indicatorSettingsTitle">Настройки графика</h2><p>Параметры индикаторов рассчитываются по реальным свечам брокера.</p><label class="settings-row"><span>Период EMA-ленты</span><input id="ribbonPeriodSetting" type="range" min="8" max="40" value="'+(chartState.ribbonPeriod||20)+'"><b id="ribbonPeriodValue">'+(chartState.ribbonPeriod||20)+'</b></label><label class="settings-row"><span>Ширина ленты</span><input id="ribbonWidthSetting" type="range" min="0.2" max="1.2" step="0.05" value="'+(chartState.ribbonWidth||.45)+'"><b id="ribbonWidthValue">'+(chartState.ribbonWidth||.45)+'</b></label><label class="settings-check"><input id="ribbonEnabledSetting" type="checkbox" '+(chartState.ribbon?"checked":"")+'> Показывать зелёную ленту тренда</label><label class="settings-check"><input id="bbEnabledSetting" type="checkbox" '+(chartState.band?"checked":"")+'> Показывать Bollinger Bands</label><label class="settings-check"><input id="sma20EnabledSetting" type="checkbox" '+(chartState.sma20?"checked":"")+'> SMA 20</label><label class="settings-check"><input id="sma50EnabledSetting" type="checkbox" '+(chartState.sma50?"checked":"")+'> SMA 50</label><label class="settings-check"><input id="ema50EnabledSetting" type="checkbox" '+(chartState.ema50?"checked":"")+'> EMA 50</label><label class="settings-check"><input id="volumeEnabledSetting" type="checkbox" '+(chartState.volume?"checked":"")+'> Объём</label><button class="primary-button" id="saveIndicatorSettings" type="button">ПРИМЕНИТЬ</button></div>';
  const bbSettings='<label class="settings-row"><span>Период Bollinger</span><input id="bbPeriodSetting" type="range" min="10" max="50" value="'+(chartState.bbPeriod||20)+'"><b id="bbPeriodValue">'+(chartState.bbPeriod||20)+'</b></label><label class="settings-row"><span>Отклонение Bollinger</span><input id="bbMultiplierSetting" type="range" min="1" max="3" step="0.1" value="'+(chartState.bbMultiplier||2)+'"><b id="bbMultiplierValue">'+(chartState.bbMultiplier||2)+'</b></label>';
  modal.querySelector("#bbEnabledSetting").parentElement.insertAdjacentHTML("beforebegin",bbSettings);
  document.body.appendChild(modal);
  modal.querySelector(".signal-launch-close").addEventListener("click",()=>modal.hidden=true);
  modal.addEventListener("click",e=>{if(e.target===modal)modal.hidden=true;});
  const settingLabels={ribbonPeriodSetting:"ribbonPeriodValue",ribbonWidthSetting:"ribbonWidthValue",bbPeriodSetting:"bbPeriodValue",bbMultiplierSetting:"bbMultiplierValue"};Object.entries(settingLabels).forEach(([id,label])=>$(id).addEventListener("input",()=>{$(label).textContent=$(id).value;}));
  $("saveIndicatorSettings").addEventListener("click",()=>{
   chartState.ribbonPeriod=Number($("ribbonPeriodSetting").value);chartState.ribbonWidth=Number($("ribbonWidthSetting").value);chartState.bbPeriod=Number($("bbPeriodSetting").value);chartState.bbMultiplier=Number($("bbMultiplierSetting").value);
   chartState.ribbon=$("ribbonEnabledSetting").checked;chartState.band=$("bbEnabledSetting").checked;chartState.sma20=$("sma20EnabledSetting").checked;chartState.sma50=$("sma50EnabledSetting").checked;chartState.ema50=$("ema50EnabledSetting").checked;chartState.volume=$("volumeEnabledSetting").checked;
   document.querySelectorAll(".indicator-toggle").forEach(b=>{const k=b.dataset.indicator;b.classList.toggle("active",!!chartState[k]);b.setAttribute("aria-pressed",String(!!chartState[k]));});
   if(lastCandles.length)drawChart(lastCandles);modal.hidden=true;
  });
 }
 modal.hidden=false;
}
function newsAllowsSignal(d){return ["CLEAR","NOT_APPLICABLE"].includes(String(d?.newsGuard?.status||"UNKNOWN").toUpperCase());}
function saveSignalHistory(d){
 if(!d||!["BUY","SELL"].includes(d.signal)||d.modeGuardReason||d.historyReady!==true||!newsAllowsSignal(d))return;
 const key=[selectedSymbol,$("interval")?.value,activeMode,d.signal,d.candleTime||Math.floor(Number(d.quoteTimestamp||Date.now()/1000)/Math.max(1,Number(d.intervalSeconds)||60))].join("|");
 let items=[];try{items=JSON.parse(localStorage.getItem("poSignalHistory")||"[]");}catch(e){}
 if(items.some(x=>x.key===key))return;
 items.unshift({key,symbol:selectedSymbol,interval:$("interval")?.value,signal:d.signal,price:d.price,time:Date.now(),mode:activeMode,strength:d.strength});
 try{localStorage.setItem("poSignalHistory",JSON.stringify(items.slice(0,30)));}catch(e){}
 renderSignalHistory();
}
function renderSignalHistory(){
 const host=$("referenceSignalHistory");if(!host)return;let items=[];try{items=JSON.parse(localStorage.getItem("poSignalHistory")||"[]");}catch(e){}
 host.innerHTML="";
 if(!items.length){host.textContent="Подтверждённых сигналов пока нет.";return;}
 items.slice(0,12).forEach(item=>{const row=document.createElement("div");row.className="reference-history-row";const left=document.createElement("span");left.textContent=item.symbol+" · "+item.interval;const side=document.createElement("b");side.className=item.signal==="BUY"?"buy":"sell";side.textContent=item.signal==="BUY"?"↑ BUY":"↓ SELL";const time=document.createElement("small");time.textContent=new Date(item.time).toLocaleString();row.append(left,side,time);host.append(row);});
}
function wireReferenceControls(){
 const chartTools=[...document.querySelectorAll(".reference-tool")];
 chartTools.forEach(button=>{
  const label=button.textContent.trim();
  const active=(label==="Свечи"&&chartState.chartType==="candles")||(label==="Линия"&&chartState.chartType==="line")||label==="Индикаторы";
  button.setAttribute("aria-pressed",String(active));
  button.addEventListener("click",()=>{
   if(label==="Свечи"||label==="Линия"){
    chartState.chartType=label==="Линия"?"line":"candles";
    chartTools.forEach(item=>{
     const selected=item===button;
     item.classList.toggle("active",selected);
     item.setAttribute("aria-pressed",String(selected));
    });
    if(lastCandles.length)drawChart(lastCandles);
   }else openIndicatorSettings();
  });
 });
 const tabs=document.querySelectorAll(".reference-desk-tabs button");
 tabs.forEach(button=>button.addEventListener("click",()=>{
  const target=button.dataset.deskTab;
  tabs.forEach(x=>x.classList.toggle("active",x===button));
  if(target==="assets"){
   navToView("terminal");
   const panel=$("assetDirectory");
   if(panel)panel.scrollIntoView({behavior:"smooth",block:"nearest"});
   $("assetSearch")?.focus({preventScroll:true});
   return;
  }
  if(target==="multi"){
   navToView("scannerPanel");
  }
 }));

}

function calculateCci(rows,period=20){
 if(!Array.isArray(rows)||rows.length<period)return null;
 const typical=rows.slice(-period).map(c=>(Number(c.high)+Number(c.low)+Number(c.close))/3);
 if(typical.some(v=>!Number.isFinite(v)))return null;
 const mean=typical.reduce((a,b)=>a+b,0)/period;
 const deviation=typical.reduce((a,b)=>a+Math.abs(b-mean),0)/period;
 return deviation>0?(typical[typical.length-1]-mean)/(.015*deviation):0;
}
function renderMarketMetrics(d){
 const trend=$("metricTrend"),rsi=$("metricRsi"),atr=$("metricAtr"),vol=$("metricVolatility");
 const candles=$("metricCandles"),stamp=$("metricCandleTime");
 const state=d.trendState||"—";
 trend.textContent=state==="UP"?"ВОСХОДЯЩИЙ":state==="DOWN"?"НИСХОДЯЩИЙ":state==="SIDEWAYS"?"БОКОВОЙ":"—";
 trend.dataset.state=state.toLowerCase();
 rsi.textContent=Number.isFinite(Number(d.rsi))?Number(d.rsi).toFixed(1):"—";
 atr.textContent=Number.isFinite(Number(d.atr14))?fmt(d.atr14):"—";
 vol.textContent=Number.isFinite(Number(d.atrPercent))?Number(d.atrPercent).toFixed(3)+"%":"—";
 const macd=Number(d.macd),macdSignal=Number(d.macdSignal);
 $("metricMacd").textContent=Number.isFinite(macd)&&Number.isFinite(macdSignal)?fmt(macd)+" / "+fmt(macdSignal):"—";
 $("metricAdx").textContent=Number.isFinite(Number(d.adx))?Number(d.adx).toFixed(1):"—";
 const cci=calculateCci(lastCandles,20);
 $("metricCci").textContent=cci===null?"—":cci.toFixed(1);
 candles.textContent=Number.isFinite(Number(d.candleCount))?String(d.candleCount):"—";
 stamp.textContent=d.candleTime?new Date(Number(d.candleTime)*1000).toLocaleTimeString():"—";
}
function resetValidation(){
 const status=$("validationStatus"),host=$("validationResults"),button=$("validateButton");
 if(status)status.textContent="Историческая проверка не запускалась";
 if(host)host.textContent="";
 if(button){button.disabled=false;button.textContent="Проверить историю для всех режимов";}
}
function renderValidation(data){
 const host=$("validationResults");if(!host)return;
 host.textContent="";
 if(!data||data.status!=="COMPLETE"){
  const note=document.createElement("p");note.className="validation-note";
  note.textContent=data?.message||data?.error||"Недостаточно данных для достоверной проверки.";
  host.appendChild(note);return;
 }
 const intro=document.createElement("p");intro.className="validation-note";
 intro.textContent="Закрытых свечей: "+data.closedCandles+" · проверок индикатора: "+data.analysisPrefixesCalculated+" · вне обучающего окна.";
 host.appendChild(intro);
 const grid=document.createElement("div");grid.className="validation-grid";
 const labels={scalping:"Скальпинг",trend:"Тренд",safe:"Безопасный",sniper:"Снайпер"};
 const statuses={PASS:"Порог пройден",WEAK:"Ниже порога",INSUFFICIENT_SAMPLE:"Мало результатов",INVALID_DATA:"Ошибка данных"};
 Object.keys(labels).forEach(mode=>{
  const item=data.modes?.[mode]||{};
  const row=document.createElement("div");row.className="validation-row";
  const name=document.createElement("b");name.textContent=labels[mode];
  const result=document.createElement("span");
  result.textContent=(item.win_rate==null?"—":Number(item.win_rate).toFixed(1)+"%")+" · "+(item.resolved_trades??0)+" исходов";
  const payout=document.createElement("small");
  const payoutKnown=Number.isFinite(Number(item.payout_percent))&&Number(item.payout_percent)>0;
  if(payoutKnown){
   const breakEven=Number.isFinite(Number(item.breakeven_win_rate))?Number(item.breakeven_win_rate).toFixed(1)+"%":"—";
   const expectancy=Number.isFinite(Number(item.expected_return_per_resolved_trade_pct))?((Number(item.expected_return_per_resolved_trade_pct)>0?"+":"")+Number(item.expected_return_per_resolved_trade_pct).toFixed(2)+"%"):"—";
   payout.textContent="Выплата "+Number(item.payout_percent).toFixed(0)+"% · безубыточность "+breakEven+" · ожидание/исход "+expectancy;
   payout.className="validation-payout";
  }else{
   payout.textContent="Выплата брокера недоступна — ожидаемый результат не рассчитан";
   payout.className="validation-payout muted";
  }
  const status=document.createElement("small");status.textContent=statuses[item.status]||item.status||"Нет данных";
  const d=item.diagnostics||{};
  const diagnostics=document.createElement("small");diagnostics.className="validation-diagnostics";
  const reasons=[];
  if(d.no_directional_signal)reasons.push("WAIT "+d.no_directional_signal);
  if(d.quality_gate_rejected)reasons.push("качество "+d.quality_gate_rejected);
  if(d.factor_gate_rejected)reasons.push("факторы "+d.factor_gate_rejected);
  if(d.direction_mismatch)reasons.push("направление "+d.direction_mismatch);
  if(d.insufficient_contiguous_history)reasons.push("история "+d.insufficient_contiguous_history);
  if(d.noncontiguous_expiry_candle)reasons.push("разрыв свечей "+d.noncontiguous_expiry_candle);
  if(d.cooldown_suppressed)reasons.push("пауза "+d.cooldown_suppressed);
  const waitReasons=Object.entries(d.wait_reasons||{}).sort((a,b)=>b[1]-a[1]).slice(0,3);
  const waitText=waitReasons.map(([reason,count])=>reason+" ×"+count).join(" | ");
  diagnostics.textContent="Причины отбора: "+(reasons.join(" · ")||"нет отказов")+" · принято "+(d.accepted_outcomes??item.sample_count??0)+(waitText?" · WAIT: "+waitText:"");
  row.append(name,result,status,payout,diagnostics);grid.appendChild(row);
 });
 host.appendChild(grid);
 const note=document.createElement("p");note.className="validation-note";
 note.textContent="WIN / LOSS / FLAT: результаты по OPEN→CLOSE следующей непрерывной брокерской свечи. Минимум 30 исходов для оценки. Прошлый результат не гарантирует будущий; задержка клика и выплаты не моделируются.";
 host.appendChild(note);
}
async function runHistoricalValidation(){
 const button=$("validateButton"),status=$("validationStatus");
 if(!selectedSymbol)return;
 button.disabled=true;button.textContent="Проверяем историю…";
 status.textContent="Получаем реальные закрытые свечи и считаем walk-forward выборку.";
 $("validationResults").textContent="";
 try{
  const data=await api("/api/validate?"+new URLSearchParams({symbol:selectedSymbol,interval:$("interval").value}));
  renderValidation(data);
  status.textContent=data.status==="COMPLETE"?"Проверка завершена · "+selectedSymbol+" · "+$("interval").value:(data.message||data.error||data.status);
 }catch(error){
  renderValidation({status:"ERROR",error:error.message});
  status.textContent="Проверка не завершена: "+error.message;
 }finally{
  button.disabled=false;button.textContent="Повторить историческую проверку";
 }
}
function renderSignalOutcomes(o){
 const rate=$("outcomeRate"),sample=$("outcomeSample"),counts=$("outcomeCounts"),pending=$("outcomePending");
 if(!rate)return;
 rate.textContent=!o||o.winRate==null?"НЕДОСТАТОЧНО ДАННЫХ":Number(o.winRate).toFixed(1)+"%";
 sample.textContent=String(o?.directionalSample??0);
 counts.textContent=String(o?.wins??0)+" / "+String(o?.losses??0)+" / "+String(o?.flats??0)+" / "+String(o?.gaps??0);
 pending.textContent=String(o?.pending??0);
}
function updateQuoteFreshness(){
 const d=currentSignal;
 if(!d)return;
 const stamp=Number(d.quoteTimestamp),age=Date.now()/1000-stamp;
 const label=$("updatedAt");
 if(!Number.isFinite(stamp)||age>30||age< -5){
  if(label)label.textContent="Тик устарел · "+(Number.isFinite(age)?Math.max(0,age).toFixed(1):"—")+" сек";
  if(!d._staleBlocked){
   d._staleBlocked=true;
   $("signalWord").textContent="НЕТ СВЕЖЕЙ КОТИРОВКИ";
   $("signalCaption").textContent="Тик Pocket Option старше 30 секунд. Сигнал заблокирован — WAIT.";
   $("signalState").textContent="STALE · WAIT";
   $("signalArrow").textContent="—";
   $("signalOrb").className="signal-orb wait";
   $("confidence").textContent="—";
   $("confidenceBar").style.width="0%";
   setConnection(true,"Котировка выбранного актива устарела · ждём новый тик","waiting");
  }
  return;
 }
 if(label)label.textContent="Тик брокера · "+Math.max(0,age).toFixed(1)+" сек назад";
}
let sniperEntryState=null;
function updateSniperEntryTimer(){
 const value=$("sniperEntryTimer"),hint=$("sniperEntryHint"),box=$("sniperEntryBox");
 const action=$("sniperEntryAction"),priceLabel=$("sniperEntryPrice");
 if(!value||!hint||!box||!action||!priceLabel)return;
 const d=currentSignal;
 const wait=(message)=>{
  sniperEntryState=null;value.textContent="—";action.textContent="ТОЧКА ВХОДА";
  hint.textContent=message;priceLabel.textContent="Цена входа: —";
  box.classList.remove("ready");box.classList.add("wait");
 };
 if(!["sniper","scalping","safe"].includes(activeMode)){wait("Снайперская точка доступна в режимах «Снайпер», «Скальпинг» и «Безопасный».");return;}
 if(!d||!["BUY","SELL"].includes(d.signal)||d.modeGuardReason||d.historyReady!==true){wait("Нет подтверждённого сигнала — WAIT");return;}
 const now=Date.now()/1000,quoteTs=Number(d.quoteTimestamp||0),currentPrice=Number(d.price);
 if(!quoteTs||now-quoteTs>30||quoteTs-now>5||!Number.isFinite(currentPrice)){wait("Нет свежей котировки Pocket Option — ждём новый тик");return;}
 const side=d.signal,modeKey=selectedSymbol+"|"+$("interval").value+"|"+activeMode+"|"+side+"|"+String(d.candleTime||"");
 if(!sniperEntryState||sniperEntryState.key!==modeKey){
  sniperEntryState={key:modeKey,side,startedAt:now,deadline:now+60,lastQuoteTs:quoteTs,lastPrice:currentPrice,bestPrice:currentPrice,reversalTicks:0,readyAt:null,phase:"observing"};
 }else if(quoteTs>sniperEntryState.lastQuoteTs){
  const state=sniperEntryState,previous=state.lastPrice;
  if(side==="BUY"){
   if(currentPrice<=state.bestPrice){state.bestPrice=currentPrice;state.reversalTicks=0;}
   else if(currentPrice>state.bestPrice&&currentPrice>previous)state.reversalTicks++;
   else if(currentPrice<previous)state.reversalTicks=0;
  }else{
   if(currentPrice>=state.bestPrice){state.bestPrice=currentPrice;state.reversalTicks=0;}
   else if(currentPrice<state.bestPrice&&currentPrice<previous)state.reversalTicks++;
   else if(currentPrice>previous)state.reversalTicks=0;
  }
  state.lastPrice=currentPrice;state.lastQuoteTs=quoteTs;
 }
 const state=sniperEntryState,elapsed=Math.max(0,now-state.startedAt),remaining=Math.max(0,Math.ceil(state.deadline-now));
 priceLabel.textContent="Лучшая наблюдаемая цена: "+fmt(state.bestPrice)+" · текущая: "+fmt(currentPrice);
 if(state.phase==="observing"&&elapsed>=3&&state.reversalTicks>=3){
  state.phase="ready";state.readyAt=now;
 }
 if(state.phase==="ready"&&now-state.readyAt>5)state.phase="expired";
 if(state.phase==="observing"&&now>=state.deadline)state.phase="expired";
 if(state.phase==="ready"){
  action.textContent="ТОЧКА ВХОДА ПОДТВЕРЖДЕНА · "+(side==="BUY"?"ВВЕРХ":"ВНИЗ");
  hint.textContent="Цена отступила от локального экстремума на трёх последовательных свежих тиках. Проверьте котировку и направление вручную.";
  value.textContent="ГОТОВО · 5 СЕК";
  box.classList.add("ready");box.classList.remove("wait");
 }else if(state.phase==="expired"){
  action.textContent="ТОЧКА ВХОДА НЕ ПОДТВЕРЖДЕНА";
  hint.textContent="Окно ожидания завершено или подтверждение устарело. Не входите по старому сигналу — запустите новый анализ.";
  value.textContent="WAIT";
  box.classList.remove("ready");box.classList.add("wait");
 }else{
  action.textContent="СНАЙПЕРСКИЙ ВХОД ЗАРЯЖЕН · "+(side==="BUY"?"ВВЕРХ":"ВНИЗ");
  hint.textContent=(side==="BUY"?"Ищем локальную нижнюю точку":"Ищем локальную верхнюю точку")+" · ждём минимум 3 секунды и подтверждение разворота свежими тиками.";
  value.textContent=remaining+" сек";
  box.classList.remove("ready");box.classList.add("wait");
 }
}
function updateSignalLaunchModal(){
 const overlay=$("signalLaunchOverlay");if(!overlay||overlay.hidden)return;
 const title=$("signalLaunchTitle"),text=$("signalLaunchText"),timer=$("signalLaunchTimer"),label=$("signalLaunchTimerLabel"),direction=$("signalLaunchDirection"),price=$("signalLaunchPrice"),icon=$("signalLaunchIcon"),confirm=$("signalLaunchConfirm");
 const finish=(enabled,caption)=>{if(confirm){confirm.disabled=!enabled;confirm.textContent=caption;}};
 const d=currentSignal,state=sniperEntryState;
 if(!d){title.textContent="Проверяем рынок";icon.textContent="…";text.textContent="Получаем свежую котировку Pocket Option, проверяем закрытые свечи и фильтр новостей.";timer.textContent="…";label.textContent="проверка данных брокера";direction.textContent="НАПРАВЛЕНИЕ: ОЖИДАНИЕ";price.textContent="ЦЕНА: —";finish(false,"ОЖИДАНИЕ РЕЗУЛЬТАТА");return;}
 const quoteAge=Date.now()/1000-Number(d.quoteTimestamp);const fresh=Number.isFinite(Number(d.quoteTimestamp))&&quoteAge>=-5&&quoteAge<=30;
 const valid=["BUY","SELL"].includes(d.signal)&&!d.modeGuardReason&&d.historyReady===true&&fresh&&newsAllowsSignal(d);
 direction.textContent="НАПРАВЛЕНИЕ: "+(d.signal==="BUY"?"ВВЕРХ":d.signal==="SELL"?"ВНИЗ":"ОЖИДАНИЕ");
 price.textContent="ЦЕНА POCKET OPTION: "+(d.price!=null?fmt(d.price):"—");
 if(!valid){
  title.textContent="Сигнал не подтверждён";icon.textContent="!";text.textContent=d.modeGuardReason||(!fresh?"Котировка устарела. Дождитесь нового тика.":d.historyReady!==true?"Недостаточно закрытых свечей для проверки.":"Движок не нашёл подтверждённого направления. Не входите в рынок.");timer.textContent="WAIT";label.textContent="без подтверждения вход запрещён";finish(true,"ПОНЯТНО · ВЕРНУТЬСЯ К ГРАФИКУ");return;
 }
 if(activeMode==="sniper"){
  if(state?.phase==="ready"){
   title.textContent="Точка входа подтверждена";icon.textContent="◎";text.textContent="Локальная точка входа прошла проверку тиками. Сверьте цену с терминалом брокера; это аналитическая подсказка, не команда на сделку.";timer.textContent="ГОТОВО";label.textContent="проверьте цену вручную";
  }else if(state?.phase==="expired"){
   title.textContent="Подтверждение устарело";icon.textContent="×";text.textContent="Окно наблюдения завершилось. Использовать прежний результат нельзя — запустите новую проверку.";timer.textContent="WAIT";label.textContent="требуется новый анализ";
  }else{
   title.textContent="Проверяем точку входа";icon.textContent="◎";text.textContent=(d.signal==="BUY"?"Ищем локальную нижнюю точку для входа вверх.":"Ищем локальную верхнюю точку для входа вниз.")+" Наблюдаем реальные тики Pocket Option до 60 секунд.";timer.textContent=state?Math.max(0,Math.ceil(state.deadline-Date.now()/1000))+"с":"…";label.textContent="ожидание подтверждения тиками";finish(false,"ОЖИДАНИЕ ПОДТВЕРЖДЕНИЯ");
  }
 }else{
  title.textContent="Результат анализа готов";icon.textContent=d.signal==="BUY"?"↑":"↓";text.textContent="Получено направление "+(d.signal==="BUY"?"ВВЕРХ":"ВНИЗ")+". Сверьте актив, экспирацию и текущую цену в Pocket Option. Сайт не открывает сделки и не гарантирует исход.";timer.textContent=d.signal==="BUY"?"BUY":"SELL";label.textContent="сила сигнала: "+(d.strength??"—")+"/100 · не вероятность выигрыша";
 }
 finish(true,"ПОДТВЕРЖДАЮ · ТОЛЬКО РУЧНОЙ АНАЛИЗ");
}
function invalidateLiveSignal(reason){
 currentSignal={signal:"WAIT",historyReady:false,quoteTimestamp:0,price:null,reasons:[reason||"Нет свежей котировки Pocket Option."]};
 sniperEntryState=null;chartState.livePrice=null;
 $("signalOrb").className="signal-orb wait";
 $("signalArrow").textContent="—";
 $("signalWord").textContent="ОЖИДАНИЕ · WAIT";
 $("signalCaption").textContent=reason||"Нет свежей котировки Pocket Option.";
 $("signalState").textContent="WAIT · FEED";
 $("confidence").textContent="—";$("confidenceBar").style.width="0%";
 if(lastCandles.length){
  $("lastPrice").textContent=fmt(lastCandles[lastCandles.length-1].close);
  $("priceChange").textContent="LAST BROKER CANDLE · NOT LIVE";
  $("sourceLabel").textContent="POCKET OPTION HISTORY";
 }else{
  $("lastPrice").textContent="—";
  $("priceChange").textContent="NO LIVE QUOTE";
  $("sourceLabel").textContent="POCKET OPTION WAIT";
 }
 updateSniperEntryTimer();updateSignalLaunchModal();
}
function launchSignalAnalysis(){
 const overlay=$("signalLaunchOverlay");if(!overlay)return;overlay.hidden=false;updateSignalLaunchModal();
 if(liveSource){liveSource.close();liveSource=null;}liveKey=null;loadDashboard();
}
function renderNewsGuard(news){
 const host=$("newsGuardStatus");if(!host)return;
 const item=news||{status:"UNKNOWN",reason:"Статус календаря не получен."};
 const labels={CLEAR:"NEWS GUARD · ЧИСТО",BLOCKED:"NEWS GUARD · ПАУЗА",UNKNOWN:"NEWS GUARD · НЕИЗВЕСТНО",NOT_APPLICABLE:"NEWS GUARD · НЕ ПРИМЕНИМО"};
 host.dataset.status=item.status||"UNKNOWN";
 host.className="news-guard-status "+String(item.status||"UNKNOWN").toLowerCase();
 host.replaceChildren();
 const title=document.createElement("b");title.textContent=labels[item.status]||labels.UNKNOWN;
 const reason=document.createElement("span");reason.textContent=item.reason||"Нет пояснения от календаря.";
 const source=document.createElement("small");source.textContent="Пауза ±5 минут · только Forex · расписание может быть неполным или измениться";
 const link=document.createElement("a");link.href=item.source||"https://showmytrades.com/tools/economic-calendar";link.target="_blank";link.rel="noopener noreferrer";link.textContent="Economic calendar by ShowMyTrades";
 source.append(" · ",link);host.append(title,reason,source);
}
function renderSignal(d){
 d={...d};
 // Keep the broker's raw indicator direction so mode changes can re-evaluate it,
 // but never let the UI weaken any server-side WAIT decision.
 if(d._unfilteredSignal)d.signal=d._unfilteredSignal;
 else d._unfilteredSignal=d.signal;
 d.modeGuardReason=null;
 if(!newsAllowsSignal(d)&&d.signal!=="WAIT"){
  d.signal="WAIT";d.modeGuardReason="NEWS GUARD не разрешил сигнал: статус календаря не CLEAR/NOT_APPLICABLE.";
 }
 const modeRules={
  scalping:{quality:50,factors:20,minAdx:0,trendAlignment:false,maxExtensionAtr:2.5},
  trend:{quality:65,factors:30,minAdx:18,trendAlignment:true,maxExtensionAtr:2.25},
  safe:{quality:85,factors:40,minAdx:22,trendAlignment:true,maxExtensionAtr:2.0},
  sniper:{quality:92,factors:40,minAdx:25,trendAlignment:true,maxExtensionAtr:1.5}
 };
 const rule=modeRules[activeMode]||modeRules.scalping;
 const quality=Number(d.quality_score??d.qualityScore??d.strength??0);
 const available=Number(d.available_factors??d.availableFactors??0);
 const adx=Number(d.adx);
 const extension=Number(d.extension_atr??d.extensionAtr);
 const expectedTrend=d.signal==="BUY"?"UP":"DOWN";
 const failures=[];
 if(d.signal!=="WAIT"){
  if(!Number.isFinite(quality)||quality<rule.quality)failures.push("качество "+(Number.isFinite(quality)?quality:0)+"/100 (нужно "+rule.quality+")");
  if(!Number.isInteger(available)||available<rule.factors)failures.push("факторов "+(Number.isInteger(available)?available:0)+"/50 (нужно "+rule.factors+")");
  if(!Number.isFinite(adx)||adx<rule.minAdx)failures.push("ADX "+(Number.isFinite(adx)?adx.toFixed(2):"недоступен")+" (минимум "+rule.minAdx+")");
  if(!Number.isFinite(extension)||extension<0||extension>rule.maxExtensionAtr)failures.push("удаление от средней "+(Number.isFinite(extension)?extension.toFixed(2):"недоступно")+" ATR (максимум "+rule.maxExtensionAtr+")");
  if(rule.trendAlignment&&String(d.trendState||"").toUpperCase()!==expectedTrend)failures.push("тренд не подтверждает направление "+expectedTrend);
 }
 if(failures.length){
  d.signal="WAIT";
  d.modeGuardReason="Фильтр режима "+activeMode+": "+failures.join("; ")+". Сигнал заблокирован — WAIT.";
 }
 // If analysis is valid but no entry passes the selected mode, show a clearly
 // marked directional bias instead of an empty panel. Keep d.signal unchanged
 // (WAIT) so entry timers, confirmations and all execution guards remain closed.
 let displaySignal=d.signal, preliminary=false;
 const quoteAge=Date.now()/1000-Number(d.quoteTimestamp);
 const newsStatus=String(d.newsGuard?.status||"UNKNOWN").toUpperCase();
 if(displaySignal==="WAIT"&&d.historyReady===true&&Number.isFinite(quoteAge)&&quoteAge>=-5&&quoteAge<=30&&["CLEAR","NOT_APPLICABLE"].includes(newsStatus)){
  const buyVotes=Number(d.buy_votes??d.buyVotes??0),sellVotes=Number(d.sell_votes??d.sellVotes??0);
  if(Number.isFinite(buyVotes)&&Number.isFinite(sellVotes)&&buyVotes!==sellVotes){
   displaySignal=buyVotes>sellVotes?"BUY":"SELL";preliminary=true;
  }else{
   const trend=String(d.trendState||"").toUpperCase();
   if(trend==="UP"||trend==="DOWN"){displaySignal=trend==="UP"?"BUY":"SELL";preliminary=true;}
   else{
    const fast=Number(d.ema9),slow=Number(d.ema21);
    if(Number.isFinite(fast)&&Number.isFinite(slow)&&fast!==slow){displaySignal=fast>slow?"BUY":"SELL";preliminary=true;}
   }
  }
 }
 d.displaySignal=displaySignal;d.preliminaryDirection=preliminary;
 currentSignal=d;
 const incomingCandles=Array.isArray(d.candles)?d.candles:[];
 if(incomingCandles.length){
  lastCandles=incomingCandles;drawChart(lastCandles);$("chartEmpty").hidden=true;
 }else if(!lastCandles.length){
  $("chartEmpty").hidden=false;
  $("chartEmpty").querySelector("b").textContent="История свечей ещё загружается";
  $("chartEmpty").querySelector("small").textContent="Свежая котировка получена, но свечи брокера пока не пришли.";
 }
 renderProDetails(d);
 renderMarketMetrics(d);
 renderSignalOutcomes(d.outcomes);
 saveSignalHistory(d);
 chartState.livePrice=d.price!=null&&Number.isFinite(Number(d.price))?Number(d.price):null;
 if(chartState.displayPrice===null)chartState.displayPrice=chartState.livePrice;
 const asset=assets.find(x=>x.symbol===selectedSymbol);
 $("assetName").textContent=asset?.name||selectedSymbol;
 $("assetSymbol").textContent=selectedSymbol+" · "+(asset?.assetType||"FOREX");
 $("ticketPayout").textContent=d.payout!=null?String(d.payout)+"%":"Не получена";
 $("ticketSession").textContent="Feed only · режим аккаунта не подтверждён";
 const signalAssetContext=$("signalAssetContext"),signalTimeframeContext=$("signalTimeframeContext"),signalPriceContext=$("signalPriceContext");
 if(signalAssetContext)signalAssetContext.textContent=selectedSymbol;
 if(signalTimeframeContext)signalTimeframeContext.textContent=$("interval")?.selectedOptions?.[0]?.textContent?.trim()||$("interval")?.value||"—";
 if(signalPriceContext)signalPriceContext.textContent=fmt(d.price);
 $("lastPrice").textContent=fmt(d.price);
 $("priceChange").textContent="POCKET OPTION QUOTE";
 $("sourceLabel").textContent="POCKET OPTION WEBSOCKET";
 $("updatedAt").textContent=new Date().toLocaleTimeString();
 $("signalWord").textContent=displaySignal==="BUY"?"ВВЕРХ":displaySignal==="SELL"?"ВНИЗ":"НЕТ СИГНАЛА";
 $("signalCaption").textContent=d.historyReady===false?((Array.isArray(d.reasons)&&d.reasons.length)?d.reasons[0]:"Недостаточно непрерывной истории Pocket Option для анализа."):preliminary?"ПРЕДВАРИТЕЛЬНОЕ НАПРАВЛЕНИЕ · "+(displaySignal==="BUY"?"BUY":"SELL")+". Фильтры режима не подтвердили вход — это не сигнал для сделки.":(d.modeGuardReason|| (d.signal==="BUY"?"Направление цены вверх":d.signal==="SELL"?"Направление цены вниз":"Нет подтверждённого направления"));
 $("signalState").textContent=d.historyReady===false?"HISTORY WAIT":preliminary?"WEAK · "+(displaySignal==="BUY"?"UP":"DOWN"):d.signal==="BUY"?"UP":d.signal==="SELL"?"DOWN":"NO SIGNAL";
 $("signalArrow").textContent=displaySignal==="BUY"?"↑":displaySignal==="SELL"?"↓":"—";
 $("signalOrb").className="signal-orb "+(preliminary?"weak":d.signal.toLowerCase());
 $("confidence").textContent=(d.strength??0)+" / 100";
 const refScore=$("referenceAiScore"),refBar=$("referenceAiBar");
 if(refScore)refScore.textContent=(d.strength??0)+"%";
 if(refBar)refBar.style.width=(d.strength??0)+"%";

 $("confidenceBar").style.width=(d.strength??0)+"%";

 if(lastCandles.length)$("chartEmpty").hidden=true;animateLivePrice();updateSniperEntryTimer();updateSignalLaunchModal();
}
async function loadDashboard(){
 if(!selectedSymbol)return;
 const key=selectedSymbol+"|"+$("interval").value;
 if(liveKey===key&&liveSource)return;
 if(liveSource){liveSource.close();liveSource=null}
 liveKey=key;busy=false;currentSignal=null;lastCandles=[];
 chartState.offset=0;chartState.visibleCount=100;chartState.livePrice=null;chartState.displayPrice=null;if(chartAnimationFrame)cancelAnimationFrame(chartAnimationFrame);chartAnimationFrame=0;
 resetValidation();
 setConnection(true,"Проверяем свежую котировку выбранного актива","checking");
 $("lastPrice").textContent="—";$("confidence").textContent="—";$("confidenceBar").style.width="0%";
 ["signalAssetContext","signalTimeframeContext","signalPriceContext"].forEach(id=>{const node=$(id);if(node)node.textContent="—";});
 ["metricTrend","metricRsi","metricAtr","metricVolatility","metricMacd","metricAdx","metricCci","metricCandles","metricCandleTime"].forEach(id=>$(id).textContent="—");
 renderSignalOutcomes(null);
 $("signalOrb").className="signal-orb wait";$("signalWord").textContent="ПОИСК СИГНАЛА";
 $("chartEmpty").hidden=false;
 $("chartEmpty").querySelector("b").textContent="Подключаем живые свечи";
 $("chartEmpty").querySelector("small").textContent="Открываем поток Pocket Option";
 $("signalWord").textContent="ПОИСК СИГНАЛА";$("signalCaption").textContent="Ожидаем подтверждение направления";
 $("signalState").textContent="CONNECTING";
 const source=new EventSource("/api/stream?"+new URLSearchParams({symbol:selectedSymbol,interval:$("interval").value}));
 liveSource=source;
 source.onopen=()=>{if(liveSource!==source)return;setConnection(true,"Поток открыт · проверяем свежесть котировки", "checking");};
 source.onmessage=event=>{
  if(liveSource!==source)return;
  try{
   const d=JSON.parse(event.data);
   if(d.error)throw new Error(d.error);
   const quoteAge=Date.now()/1000-Number(d.quoteTimestamp);if(!Number.isFinite(Number(d.quoteTimestamp))||quoteAge < -5||quoteAge>30)throw new Error("Нет свежей котировки выбранного актива");
   renderSignal(d);
   setConnection(true,"Pocket Option · свежий тик получен","connected");
   $("updatedAt").textContent=new Date().toLocaleTimeString();
   $("sourceLabel").textContent="POCKET OPTION LIVE WEBSOCKET";
  }catch(e){invalidateLiveSignal(e&&e.message?e.message:"Не удалось проверить котировку Pocket Option");$("updatedAt").textContent="Feed wait";setConnection(true,"Котировка не подтверждена · WAIT","waiting");}
 };
 source.addEventListener("chart_data",event=>{
  if(liveSource!==source)return;
  try{
   const d=JSON.parse(event.data),rows=Array.isArray(d.candles)?d.candles:[];
   if(rows.length){
    lastCandles=rows;drawChart(rows);$("chartEmpty").hidden=true;
    $("lastPrice").textContent=fmt(d.lastClose);
    $("priceChange").textContent="LAST BROKER CANDLE · NOT LIVE";
    $("sourceLabel").textContent="POCKET OPTION HISTORY";
    $("updatedAt").textContent="История · без live-тиков";
    $("candleCount").textContent=rows.length+" CANDLES";
   }
   $("signalWord").textContent="ОЖИДАНИЕ LIVE-КОТИРОВКИ";
   $("signalCaption").textContent="Исторические свечи загружены; для сигнала ждём свежий тик.";
   $("signalState").textContent="HISTORY ONLY";
   setConnection(true,"История брокера доступна · ждём live tick","waiting");
  }catch(e){}
 });
 source.addEventListener("feed_wait",event=>{
  if(liveSource!==source)return;
  try{
   const d=JSON.parse(event.data);
   invalidateLiveSignal(d.error||"Нет свежего тика Pocket Option · WAIT");
   if(!lastCandles.length){
    $("chartEmpty").hidden=false;
    $("chartEmpty").querySelector("b").textContent="Ожидаем котировки Pocket Option";
    $("chartEmpty").querySelector("small").textContent=d.error||"Подписка на выбранный актив активна; ждём первые реальные тики.";
   }else{
    // Keep the historical chart visible while the live quote subscription warms up.
    // A waiting event must not cover already-rendered broker candles with the loader.
    $("chartEmpty").hidden=true;
    $("priceChange").textContent="LAST BROKER CANDLE · NOT LIVE";
    $("sourceLabel").textContent="POCKET OPTION HISTORY";
    $("updatedAt").textContent="История загружена · ждём live tick";
   }
   $("signalWord").textContent="ОЖИДАНИЕ ДАННЫХ";
   $("signalCaption").textContent="Поток не закрыт — получение котировок продолжается";
   $("signalState").textContent="WAITING FOR TICKS";
   setConnection(true,"Каталог доступен · ждём свежий тик выбранного актива","waiting");
  }catch(e){}
 });
 source.addEventListener("feed_error",event=>{
  if(liveSource!==source)return;
  try{
   const d=JSON.parse(event.data);
   invalidateLiveSignal(d.error||"Поток Pocket Option остановлен · WAIT");
   $("chartEmpty").hidden=false;
   $("chartEmpty").querySelector("b").textContent="Поток остановлен";
   $("chartEmpty").querySelector("small").textContent=d.error||"Ошибка Pocket Option feed";
   $("updatedAt").textContent="Feed error";setConnection(false,"WebSocket stream error");
  }catch(e){}
  source.close();if(liveSource===source)liveSource=null;
 });
 source.onerror=()=>{
  if(liveSource!==source)return;
  invalidateLiveSignal("Поток котировок прерван. Старый сигнал снят; ждём новое подтверждение Pocket Option.");
  $("updatedAt").textContent="Reconnecting…";
  $("signalState").textContent="RECONNECTING";
  setConnection(false,"Восстанавливаем поток котировок · брокерский WS на сервере");
 };
}


$("assetSearch").addEventListener("input",renderAssets);
function syncExpiryButtons(){
 const select=$("ticketExpiry");if(!select)return;
 document.querySelectorAll(".reference-expiries button").forEach(button=>{
  const option=[...select.options].find(x=>x.textContent.trim()===button.dataset.expiry);
  const active=!!option&&option.value===select.value;
  button.classList.toggle("active",active);
  button.setAttribute("aria-pressed",String(active));
  button.disabled=!option;
  if(!option)button.title="Этот интервал недоступен в текущем списке экспирации.";
 });
}
document.querySelectorAll(".reference-expiries button").forEach(button=>button.addEventListener("click",()=>{
 const select=$("ticketExpiry");if(!select)return;
 const option=[...select.options].find(x=>x.textContent.trim()===button.dataset.expiry);
 if(!option)return;
 select.value=option.value;
 select.dispatchEvent(new Event("change",{bubbles:true}));
 syncExpiryButtons();
}));
document.querySelectorAll(".reference-signal-modes button").forEach(button=>button.addEventListener("click",()=>{
 const mode=button.dataset.mode;const existing=document.querySelector('.mode-tab[data-mode="'+mode+'"]');if(existing)existing.click();
 document.querySelectorAll(".reference-signal-modes button").forEach(x=>x.classList.toggle("active",x===button));
}));
document.querySelectorAll(".reference-indicators button[data-indicator]").forEach(button=>{
 const key=button.dataset.indicator;
 const chartControl=document.querySelector('.indicator-toggle[data-indicator="'+key+'"]');
 const metricMap={rsi:"metricRsi",macd:"metricCardMacd",adx:"metricCardAdx",cci:"metricCardCci"};
 const metric=metricMap[key]?$(metricMap[key]):null;
 const tile=metric?(metric.classList.contains("market-metric")?metric:metric.closest(".market-metric")):null;
 if(tile){button.classList.add("active");button.setAttribute("aria-pressed","true");}
 else if(chartControl){button.classList.toggle("active",chartControl.classList.contains("active"));button.setAttribute("aria-pressed",String(chartControl.classList.contains("active")));}
 button.addEventListener("click",()=>{
  if(chartControl){
   chartControl.click();
   const active=chartControl.classList.contains("active");
   button.classList.toggle("active",active);button.setAttribute("aria-pressed",String(active));
   return;
  }
  if(tile){
   const visible=!tile.hidden;
   tile.hidden=visible;
   button.classList.toggle("active",!visible);
   button.setAttribute("aria-pressed",String(!visible));
   button.title=visible?"Показать метрику":"Скрыть метрику";
  }
 });
});
// The dedicated launch handler below performs one refresh and opens the signal guide.

const referenceAsset=$("referenceAsset");if(referenceAsset)referenceAsset.addEventListener("change",()=>selectAsset(referenceAsset.value));
$("interval").addEventListener("change",loadDashboard);

// Persist only the selected expiry as a local analysis preference.
(function initTicketPreferences(){
 const expiry=$("ticketExpiry");
 if(!expiry)return;
 try{
  const saved=JSON.parse(localStorage.getItem("poTicketPreferences")||"{}");
  if(saved.expiry&&[...expiry.options].some(option=>option.value===saved.expiry))expiry.value=saved.expiry;
 }catch(e){}
 expiry.addEventListener("change",()=>{
  try{localStorage.setItem("poTicketPreferences",JSON.stringify({expiry:expiry.value}));}catch(e){}
  syncExpiryButtons();
 });
 syncExpiryButtons();
})();
$("refreshMarkets").addEventListener("click",()=>loadMarkets(true));
$("analyzeButton").addEventListener("click",launchSignalAnalysis);
 $("signalLaunchClose")?.addEventListener("click",()=>{$("signalLaunchOverlay").hidden=true;});
 $("signalLaunchConfirm")?.addEventListener("click",()=>{if(!$("signalLaunchConfirm").disabled)$("signalLaunchOverlay").hidden=true;});
 $("signalLaunchOverlay")?.addEventListener("click",e=>{if(e.target===$("signalLaunchOverlay"))$("signalLaunchOverlay").hidden=true;});

 $("referenceGenerate")?.addEventListener("click",launchSignalAnalysis);
 setInterval(()=>{updateQuoteFreshness();updateSniperEntryTimer();updateSignalLaunchModal();},1000);
$("validateButton")?.addEventListener("click",runHistoricalValidation);


$("clock").textContent=new Date().toLocaleTimeString();
setInterval(()=>$("clock").textContent=new Date().toLocaleTimeString(),1000);

window.addEventListener("resize",()=>{if(lastCandles.length)drawChart(lastCandles)});
window.addEventListener("keydown",e=>{if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==="k"){e.preventDefault();$("assetSearch").focus()}});
loadMarkets();

const MODE_COPY={
 scalping:"Скальпинг: быстрый анализ от 3 секунд. Минимальный фильтр качества 50/100 и 20 доступных факторов.",
 trend:"Тренд: поиск устойчивого направления от 3 секунд. Требуется качество 65/100 и минимум 30 доступных факторов.",
 safe:"Безопасный: консервативный фильтр на любом интервале от 3 секунд. Требуется качество 85/100 и минимум 40 факторов; иначе WAIT. Безрисковой торговли не существует.",
 sniper:"Снайпер: точечный анализ от 3 секунд. Требуется качество 92/100 и минимум 40 доступных факторов; иначе WAIT."
};
let activeMode="scalping";
function setMode(mode){
 if(!MODE_COPY[mode])return;
 activeMode=mode;document.body.dataset.mode=mode;
 updateSniperEntryTimer();
 document.querySelectorAll(".mode-tab").forEach(button=>{
  const active=button.dataset.mode===mode;
  button.classList.toggle("active",active);button.setAttribute("aria-selected",String(active));
 });
 $("modeDescription").textContent=MODE_COPY[mode];
 document.querySelectorAll("[data-bot]").forEach(button=>{
  const selected=button.dataset.bot===mode;
  button.classList.toggle("chosen",selected);
  button.setAttribute("aria-pressed",String(selected));
  const card=button.closest(".bot-card,.bot-feature-card");
  if(card)card.classList.toggle("chosen",selected);
 });
 // Preserve the selected timeframe: every mode supports all intervals from 3s to 5h.
 if(currentSignal)renderSignal(currentSignal);
 const targets={scalping:"terminal",trend:"terminal",safe:"terminal",sniper:"terminal"};
 const target=$(targets[mode]||"terminal");
 if(target)target.scrollIntoView({behavior:"smooth",block:"start"});
}
function renderProDetails(d){
 const reasons=Array.isArray(d.reasons)?[...d.reasons]:[];
 if(d.modeGuardReason)reasons.unshift(d.modeGuardReason);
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
document.querySelectorAll(".mode-tab").forEach(button=>button.addEventListener("click",()=>setMode(button.dataset.mode)));

setMode("scalping");


/* OptionVision-style MTF and scanner workspaces; all outputs come from broker API. */
let scannerRunning=false, scannerOffset=0, scannerTotals={buy:0,sell:0,wait:0,no_data:0,scanned:0,total:0}, scannerRows=[];
function signalLabel(s){return s==="BUY"?"ВВЕРХ":s==="SELL"?"ВНИЗ":s==="NO_DATA"?"НЕТ ДАННЫХ":"ОЖИДАНИЕ";}
function signalClass(s){return s==="BUY"?"buy":s==="SELL"?"sell":"wait";}
function navToView(id){
 const target=id==="terminal"?document.querySelector(".workspace"):$(id);
 if(target)target.scrollIntoView({behavior:"smooth",block:"start"});
 document.querySelectorAll(".vision-tab,.reference-nav button,.sidebar .side-link[data-view]").forEach(b=>{
  const active=b.dataset.view===id;
  b.classList.toggle("active",active);
  if(b.matches(".vision-tab"))b.setAttribute("aria-current",active?"page":"false");
 });
}
document.querySelectorAll(".vision-tab,.reference-nav button[data-view],.sidebar .side-link[data-view]").forEach(b=>
 b.addEventListener("click",()=>navToView(b.dataset.view))
);
function renderScanRows(){
 const host=$("scanRows");host.innerHTML="";
 scannerRows.slice(0,40).forEach(x=>{
  const tr=document.createElement("tr");
  const freshness=x.quote_status==="LIVE"?"LIVE · тик "+Number(x.quote_age_seconds||0).toFixed(1)+"с":x.quote_status==="STALE"?"СТАРАЯ ЦЕНА · "+Math.round(Number(x.quote_age_seconds||0))+"с":(x.error||"Нет котировки Pocket Option");
  const news=x.news_guard;const newsText=news?("News Guard "+news.status+": "+(news.reason||"")):"";
  const reason=[...(x.reasons||[]).slice(0,2),newsText].filter(Boolean).join(" · ")||"Нет подтверждённых причин";
  const price=Number.isFinite(Number(x.price))&&x.price!==null?Number(x.price).toPrecision(8):"—";
  const values=[x.symbol+" · "+(x.name||""),price,signalLabel(x.signal),x.strength?String(x.strength)+"/100":"—",(x.buy_votes??"—")+" / "+(x.sell_votes??"—"),[reason,freshness,Number.isFinite(Number(x.candle_age_seconds))?"Свеча "+Math.round(Number(x.candle_age_seconds))+"с":""].filter(Boolean).join(" · ")];
  values.forEach((v,i)=>{const td=document.createElement("td");td.textContent=v;if(i===2)td.className=signalClass(x.signal);tr.appendChild(td);});
  host.appendChild(tr);
 });
 if(!scannerRows.length)host.innerHTML='<tr><td colspan="6">Пока нет подтверждённых результатов.</td></tr>';
}
function updateScanStats(){
 const t=scannerTotals,percent=t.total?Math.min(100,t.scanned/t.total*100):0;
 $("scanChecked").textContent=t.scanned+" / "+(t.total||"—");
 $("scanBuy").textContent=t.buy;$("scanSell").textContent=t.sell;
 $("scanWait").textContent=t.wait+" / "+t.no_data;
 $("scanProgressBar").style.width=percent+"%";
 $("scanProgress").textContent=t.total?(Math.round(percent)+"%"):"В ПРОЦЕССЕ";
}
async function runScanner(){
 if(scannerRunning||!assets.length)return;
 scannerRunning=true;scannerRows=[];scannerOffset=0;
 const category=$("scanCategory").value,interval=$("scanInterval").value,mode=activeMode;
 const pool=assets.filter(x=>category==="ALL"||assetCategory(x)===category);
 // Deduplicate broker catalogue rows before sampling: one instrument must never
 // consume two of the six analysis slots.
 const seenSymbols=new Set();
 const candidates=pool.filter(x=>{
  const symbol=String(x.symbol||"").trim();
  if(!symbol||seenSymbols.has(symbol))return false;
  seenSymbols.add(symbol);return true;
 });
 for(let i=candidates.length-1;i>0;i--){const j=Math.floor(Math.random()*(i+1));[candidates[i],candidates[j]]=[candidates[j],candidates[i]];}
 const selected=candidates.slice(0,6);
 scannerTotals={buy:0,sell:0,wait:0,no_data:0,scanned:0,total:selected.length};
 $("scanButton").disabled=true;$("scanStopButton").disabled=false;
 $("scanRows").innerHTML='<tr><td colspan="6">Подготавливаем шесть активов…</td></tr>';
 const winnerHost=$("scanWinner");if(winnerHost)winnerHost.textContent="";
 updateScanStats();
 try{
  if(!selected.length)throw new Error("В этой категории нет доступных активов.");
  for(let i=0;i<selected.length&&scannerRunning;i++){
   const asset=selected[i];
   $("scanMessage").textContent="Проверка "+(i+1)+"/"+selected.length+": "+asset.symbol+" · "+asset.name+" · режим "+mode+" · "+interval+".";
   let row;
   try{
    const d=await scanPage("/api/scan?"+new URLSearchParams({interval,category,mode,symbol:asset.symbol,offset:"0",limit:"1"}));
    const candidate=Array.isArray(d?.results)?d.results[0]:null;
    const validSignals=["BUY","SELL","WAIT","NO_DATA"];
    const validStrength=candidate&&(typeof candidate.strength==="number"||(typeof candidate.strength==="string"&&candidate.strength.trim()!==""))&&Number.isFinite(Number(candidate.strength))&&Number(candidate.strength)>=0&&Number(candidate.strength)<=100;
    if(!candidate||typeof candidate!=="object"||String(candidate.symbol||"").trim()!==String(asset.symbol).trim()||!validSignals.includes(candidate.signal)||!validStrength){
     row={symbol:asset.symbol,name:asset.name,signal:"NO_DATA",strength:0,quote_status:"UNAVAILABLE",reasons:["Ответ сканера не прошёл проверку актива или формата; результат отклонён."]};
    }else{
     row={...candidate};
     row.strength=Number(candidate.strength);
     row.reasons=Array.isArray(candidate.reasons)?candidate.reasons.filter(reason=>typeof reason==="string").slice(0,8):[];
     if(!["LIVE","STALE","UNAVAILABLE"].includes(row.quote_status))row.quote_status="UNAVAILABLE";
     const guard=candidate.news_guard;
     row.news_guard=guard&&typeof guard==="object"&&!Array.isArray(guard)?{
      status:typeof guard.status==="string"?guard.status.slice(0,40):"UNKNOWN",
      reason:typeof guard.reason==="string"?guard.reason.slice(0,180):""
     }:null;
     if(candidate.signal==="BUY"||candidate.signal==="SELL"){
      const requiredNumericFields=["price","quote_timestamp","quote_age_seconds","candle_age_seconds","candles","available_factors"];
      const malformed=requiredNumericFields.some(key=>candidate[key]===undefined||candidate[key]===null||candidate[key]===""||!Number.isFinite(Number(candidate[key])));
      const price=Number(candidate.price),timestamp=Number(candidate.quote_timestamp),quoteAge=Number(candidate.quote_age_seconds),candleAge=Number(candidate.candle_age_seconds),candles=Number(candidate.candles),factors=Number(candidate.available_factors);
      const invalidValues=price<=0||timestamp<=0||timestamp>Date.now()/1000+5||quoteAge<0||candleAge<0||candles<50||factors<0;
      if(malformed||invalidValues||row.quote_status!=="LIVE"){
       row.signal="WAIT";row.strength=0;
       row.reasons.push("Не подтверждены обязательные поля или статус LIVE; сигнал переведён в WAIT.");
      }
     }
    }
   }catch(error){
    row={symbol:asset.symbol,name:asset.name,signal:"NO_DATA",strength:0,quote_status:"UNAVAILABLE",reasons:[String(error.message||error).slice(0,160)]};
   }
   row._receivedAtMs=Date.now();
   scannerRows.push(row);
   scannerTotals.scanned++;scannerTotals.buy+=row?.signal==="BUY"?1:0;scannerTotals.sell+=row?.signal==="SELL"?1:0;scannerTotals.wait+=row?.signal==="WAIT"?1:0;scannerTotals.no_data+=row?.signal==="NO_DATA"?1:0;
   renderScanRows();updateScanStats();
  }
  if(scannerRunning){
   // Mirror the server's mode gates and independently re-check market-data
   // freshness before presenting a single best candidate.
   const modeRules={
    scalping:{quality:50,factors:20},
    trend:{quality:65,factors:30},
    safe:{quality:85,factors:40},
    sniper:{quality:92,factors:40}
   };
   const rule=modeRules[mode]||modeRules.scalping;
   const intervalMatch=String(interval).match(/^(\d+)(s|m|h)$/);
   const intervalSeconds=intervalMatch?Number(intervalMatch[1])*({s:1,m:60,h:3600}[intervalMatch[2]]):60;
   const finite=(value)=>value===null||value===undefined||value===""?null:(Number.isFinite(Number(value))?Number(value):null);
   // Quote age in the API response is only a snapshot. Account for time spent
   // scanning subsequent assets before selecting the final candidate.
   const currentQuoteAge=(x)=>{
    const age=finite(x.quote_age_seconds),received=finite(x._receivedAtMs);
    if(age===null||received===null)return null;
    const elapsedAge=age+Math.max(0,Date.now()-received)/1000;
    // Server timestamp also captures response transit time.
    const stamp=finite(x.quote_timestamp);
    const timestampAge=stamp===null?null:Date.now()/1000-stamp;
    return timestampAge===null?elapsedAge:Math.max(elapsedAge,timestampAge);
   };
   // Re-evaluate every displayed signal after the full sequential scan.
   scannerRows.forEach(x=>{
    const quoteAge=currentQuoteAge(x),baseCandleAge=finite(x.candle_age_seconds);
    const received=finite(x._receivedAtMs);
    const candleAge=baseCandleAge===null||received===null?null:baseCandleAge+Math.max(0,Date.now()-received)/1000;
    // Keep the displayed age aligned with the final eligibility check for
    // every row, including WAIT and NO_DATA results.
    if(quoteAge!==null&&quoteAge>=0)x.quote_age_seconds=quoteAge;
    if(candleAge!==null&&candleAge>=0)x.candle_age_seconds=candleAge;
    if(x.signal!=="BUY"&&x.signal!=="SELL")return;
    if(quoteAge===null||quoteAge<0||quoteAge>30||candleAge===null||candleAge<0||candleAge>Math.max(15,intervalSeconds*3)){
     x.signal="WAIT";x.strength=0;
     x.reasons=[...(x.reasons||[]),"Сигнал устарел во время сканирования; переведён в WAIT."];
    }
   });
   scannerTotals.buy=scannerRows.filter(x=>x.signal==="BUY").length;
   scannerTotals.sell=scannerRows.filter(x=>x.signal==="SELL").length;
   scannerTotals.wait=scannerRows.filter(x=>x.signal==="WAIT").length;
   scannerTotals.no_data=scannerRows.filter(x=>x.signal==="NO_DATA").length;
   renderScanRows();updateScanStats();
   const eligible=scannerRows.filter(x=>{
    const strength=finite(x.strength),factors=finite(x.available_factors);
    const quoteAge=currentQuoteAge(x),baseCandleAge=finite(x.candle_age_seconds);
    const received=finite(x._receivedAtMs);
    const candleAge=baseCandleAge===null||received===null?null:baseCandleAge+Math.max(0,Date.now()-received)/1000;
    const price=finite(x.price),candles=finite(x.candles);
    return (x.signal==="BUY"||x.signal==="SELL")
     &&x.quote_status==="LIVE"&&quoteAge!==null&&quoteAge>=0&&quoteAge<=30
     &&candleAge!==null&&candleAge>=0&&candleAge<=Math.max(15,intervalSeconds*3)
     &&price!==null&&price>0&&candles!==null&&candles>=50
     &&strength!==null&&strength>=rule.quality
     &&factors!==null&&factors>=rule.factors;
   });
   eligible.sort((a,b)=>{
    const strength=(finite(b.strength)||0)-(finite(a.strength)||0);
    if(strength)return strength;
    const factors=(finite(b.available_factors)||0)-(finite(a.available_factors)||0);
    if(factors)return factors;
    const margin=(Math.abs((finite(b.buy_votes)||0)-(finite(b.sell_votes)||0)))-(Math.abs((finite(a.buy_votes)||0)-(finite(a.sell_votes)||0)));
    if(margin)return margin;
    return (currentQuoteAge(a)||0)-(currentQuoteAge(b)||0);
   });
   const winner=eligible[0];
   if(winner&&winnerHost){
    const title=document.createElement("strong");title.textContent="ЛУЧШИЙ АКТИВ: "+winner.name+" ("+winner.symbol+")";
    const direction=document.createElement("span");direction.className="scan-winner-direction "+signalClass(winner.signal);direction.textContent=signalLabel(winner.signal);
    const detail=document.createElement("p");detail.textContent="Сила "+winner.strength+"/100 · цена "+Number(winner.price).toPrecision(8)+" · "+interval+" · свежая котировка "+Number(currentQuoteAge(winner)||0).toFixed(1)+"с. "+(winner.reasons||[]).slice(0,2).join(" · ");
    const open=document.createElement("button");open.type="button";open.className="outline-button";open.textContent="Открыть актив в терминале";open.addEventListener("click",()=>selectAsset(winner.symbol));
    winnerHost.append(title,direction,detail,open);
   }else if(winnerHost)winnerHost.textContent="ЛУЧШЕГО ПОДТВЕРЖДЁННОГО АКТИВА НЕТ — все "+scannerTotals.scanned+" проверены, но условия для BUY/SELL не выполнены.";
   $("scanProgress").textContent=scannerTotals.scanned+" / "+scannerTotals.total+" · ГОТОВО";
   $("scanMessage").textContent=winner?scannerTotals.scanned+" активов проверено. Выбран один подтверждённый кандидат; сила сигнала не является вероятностью выигрыша.":scannerTotals.scanned+" активов проверено. Надёжного кандидата нет — слабый или устаревший сигнал не выбран.";
  }else{
   // A stopped scan is partial, so never leave an earlier BUY/SELL visible
   // as though the complete candidate comparison had finished.
   scannerRows.forEach(x=>{
    if(x.signal==="BUY"||x.signal==="SELL"){
     x.signal="WAIT";x.strength=0;
     x.reasons=[...(x.reasons||[]),"Сканирование остановлено до завершения сравнения всех активов; сигнал не подтверждён."];
    }
   });
   scannerTotals.buy=scannerRows.filter(x=>x.signal==="BUY").length;
   scannerTotals.sell=scannerRows.filter(x=>x.signal==="SELL").length;
   scannerTotals.wait=scannerRows.filter(x=>x.signal==="WAIT").length;
   scannerTotals.no_data=scannerRows.filter(x=>x.signal==="NO_DATA").length;
   renderScanRows();updateScanStats();
   if(winnerHost)winnerHost.textContent="СРАВНЕНИЕ НЕ ЗАВЕРШЕНО — лучший актив не выбран.";
   $("scanProgress").textContent=scannerTotals.scanned+" / "+scannerTotals.total+" · ОСТАНОВЛЕНО";
   $("scanMessage").textContent="Сканирование остановлено. Частичные результаты не считаются подтверждёнными.";
  }
 }catch(e){
  // Unexpected UI/API failure also makes the comparison incomplete. Never
  // leave any partial BUY/SELL rows visible as confirmed recommendations.
  scannerRows.forEach(x=>{
   if(x.signal==="BUY"||x.signal==="SELL"){
    x.signal="WAIT";x.strength=0;
    x.reasons=[...(x.reasons||[]),"Сканирование завершилось ошибкой до полного сравнения; сигнал не подтверждён."];
   }
  });
  scannerTotals.buy=scannerRows.filter(x=>x.signal==="BUY").length;
  scannerTotals.sell=scannerRows.filter(x=>x.signal==="SELL").length;
  scannerTotals.wait=scannerRows.filter(x=>x.signal==="WAIT").length;
  scannerTotals.no_data=scannerRows.filter(x=>x.signal==="NO_DATA").length;
  renderScanRows();updateScanStats();
  if(winnerHost)winnerHost.textContent="СРАВНЕНИЕ НЕ ЗАВЕРШЕНО — лучший актив не выбран.";
  $("scanProgress").textContent=scannerTotals.scanned+" / "+scannerTotals.total+" · ОШИБКА";
  $("scanMessage").textContent="Мультианализ не завершён: "+String(e.message||e)+" Частичные сигналы переведены в WAIT.";
 }
 finally{scannerRunning=false;$("scanButton").disabled=false;$("scanStopButton").disabled=true;updateScanStats();}
}
function renderMtfResult(data){
 const rows=$("mtfRows");rows.innerHTML="";
 (Array.isArray(data.results)?data.results:[]).forEach(item=>{
  const tr=document.createElement("tr");
  const status=item.status==="ready"?"ГОТОВО":item.status==="invalid_history"?"ОШИБКА СВЕЧЕЙ":"НЕТ ДАННЫХ";
  const values=[item.timeframe,signalLabel(item.signal),item.strength?String(item.strength)+"/100":"—",item.closedCandles??"—",item.error||status];
  values.forEach((value,index)=>{const td=document.createElement("td");td.textContent=String(value);if(index===1)td.className=signalClass(item.signal);tr.appendChild(td);});
  rows.appendChild(tr);
 });
 if(!data.results?.length)rows.innerHTML='<tr><td colspan="5">Нет результатов проверки</td></tr>';
 $("mtfReady").textContent=(data.readyCount??0)+" / "+(data.requestedTimeframes?.length??0);
 $("mtfBuy").textContent=data.buyCount??0;$("mtfSell").textContent=data.sellCount??0;$("mtfWait").textContent=data.waitCount??0;
 const quoteAge=Number(data.quoteAgeSeconds);
 const quoteFresh=data.quoteReady===true&&Number.isFinite(quoteAge)&&quoteAge>=0&&quoteAge<=30;
 const requested=Array.isArray(data.requestedTimeframes)?data.requestedTimeframes:[];
 const completeRows=Array.isArray(data.results)&&requested.length>0&&data.results.length===requested.length&&data.results.every(item=>item.status==="ready");
 const unanimous=completeRows&&data.results.every(item=>item.signal===data.signal)&&(data.signal==="BUY"||data.signal==="SELL");
 const status=data.complete===true&&quoteFresh&&unanimous?data.signal:"WAIT";
 $("mtfStatus").textContent=status==="BUY"?"ВСЕ ЗА BUY":status==="SELL"?"ВСЕ ЗА SELL":"НЕТ СОГЛАСИЯ";
 const guardReason=!quoteFresh?"Нет подтверждённой свежей котировки — BUY/SELL заблокирован.":!completeRows?"Не все выбранные таймфреймы получили корректные данные — WAIT.":!unanimous?"Нет единогласия таймфреймов — WAIT.":"";
 $("mtfMessage").textContent=data.error||guardReason||("Актив "+data.symbol+" · итог: "+status+" · котировка "+quoteAge.toFixed(1)+"с. Сила согласования не является вероятностью выигрыша.");
}
function updateMtfSelectionUi(){
 const select=$("mtfTimeframes"),button=$("mtfRunButton"),counter=$("mtfSelectionCount");
 if(!select||!button)return;
 const count=select.selectedOptions.length;
 if(counter){counter.textContent="Выбрано: "+count+" / 8";counter.classList.toggle("over-limit",count>8);}
 button.disabled=count===0||count>8;
}
$("mtfTimeframes")?.addEventListener("change",updateMtfSelectionUi);
updateMtfSelectionUi();
async function runMtf(){
 const button=$("mtfRunButton"),select=$("mtfTimeframes");
 const frames=Array.from(select.selectedOptions).map(option=>option.value);
 if(!selectedSymbol){$("mtfMessage").textContent="Сначала выберите актив в терминале.";return;}
 if(!frames.length||frames.length>8){$("mtfMessage").textContent="Выберите от одного до восьми таймфреймов.";return;}
 button.disabled=true;$("mtfStatus").textContent="ПРОВЕРКА";$("mtfMessage").textContent="Проверяем закрытые свечи и свежесть котировки для "+selectedSymbol+"…";
 $("mtfRows").innerHTML='<tr><td colspan="5">Получаем данные брокера…</td></tr>';
 try{
  const data=await scanPage("/api/mtf?"+new URLSearchParams({symbol:selectedSymbol,timeframes:frames.join(",")}));
  renderMtfResult(data);
 }catch(error){
  $("mtfStatus").textContent="ОШИБКА";$("mtfMessage").textContent="Мультианализ не завершён: "+String(error.message||error);
  $("mtfRows").innerHTML='<tr><td colspan="5">Нет подтверждённого результата — WAIT</td></tr>';
  $("mtfReady").textContent="0 / "+frames.length;$("mtfBuy").textContent="0";$("mtfSell").textContent="0";$("mtfWait").textContent=String(frames.length);
 }finally{updateMtfSelectionUi();}
}
$("mtfRunButton")?.addEventListener("click",runMtf);
$("scanButton")?.addEventListener("click",runScanner);
$("scanStopButton")?.addEventListener("click",()=>{scannerRunning=false;$("scanMessage").textContent="Останавливаем сканирование после текущей страницы…";});


/* Market filters and favourites for the three-column terminal. */
let selectedMarket="all",selectedCategory="ALL";
const favouriteSymbols=new Set();
try{JSON.parse(localStorage.getItem("pocketOptionFavourites")||"[]").forEach(s=>favouriteSymbols.add(String(s)));}catch(e){}
function saveFavourites(){try{localStorage.setItem("pocketOptionFavourites",JSON.stringify([...favouriteSymbols]));}catch(e){}}
function assetMatchesMarket(x){
 const text=(String(x.assetType||"")+" "+String(x.symbol||"")).toUpperCase();
 if(selectedMarket==="FAV")return favouriteSymbols.has(x.symbol);
 if(selectedMarket==="OTC")return text.includes("OTC");
 if(selectedMarket==="EXCHANGE")return !text.includes("OTC");
 return true;
}
function assetCategory(x){
 const type=String(x.assetType||"").trim().toUpperCase();
 const t=(type+" "+String(x.symbol||"")+" "+String(x.name||"")).toUpperCase();
 // Broker OTC is a distinct category: pair names still contain currency codes.
 if(type==="OTC")return "OTC";
 // Prefer the broker's explicit asset class when it is available.
 if(/^(CRYPTO|CRYPTOCURRENCY|DIGITAL ASSET)/.test(type))return "CRYPTO";
 if(/^(STOCKS?|EQUITIES?)$/.test(type))return "STOCKS";
 if(/^(INDICES|INDEX)$/.test(type))return "INDICES";
 if(/^(COMMODITIES|COMMODITY)$/.test(type))return "COMMODITIES";
 if(/^(FOREX|CURRENCY|FX)$/.test(type))return "FOREX";
 if(/CRYPTO|BITCOIN|ETHEREUM|LITECOIN|\b(BTC|ETH|LTC|XRP|ADA|DOGE|SOL|BNB)\b/.test(t))return "CRYPTO";
 if(/STOCK|EQUITY|APPLE|TESLA|AMAZON|GOOGLE|MICROSOFT|\b(AAPL|TSLA|AMZN|GOOGL|MSFT|META|NVDA)\b/.test(t))return "STOCKS";
 if(/INDEX|INDICES|NASDAQ|DOW|S&P|\b(NDX|SPX|DJI|DAX|FTSE|CAC|NIKKEI)\b/.test(t))return "INDICES";
 if(/COMMODIT|GOLD|SILVER|OIL|BRENT|CRUDE|\b(XAU|XAG|WTI)\b/.test(t))return "COMMODITIES";
 if(/FOREX|CURRENCY|FX|EUR|USD|GBP|JPY|CHF|AUD|CAD|NZD/.test(t))return "FOREX";
 return "OTHER";
}
function assetMatchesCategory(x){
 return selectedCategory==="ALL"||assetCategory(x)===selectedCategory;
}
function setAssetFilter(kind,value){
 if(kind==="market")selectedMarket=value;else selectedCategory=value;
 const selector=kind==="market"?".asset-filter":".asset-category";
 const key=kind==="market"?"market":"category";
 document.querySelectorAll(selector).forEach(button=>{
  const active=button.dataset[key]===value;
  button.classList.toggle("active",active);
  button.setAttribute("aria-pressed",String(active));
 });
 renderAssets();
}
document.querySelectorAll(".asset-filter").forEach(b=>{
 b.setAttribute("aria-pressed",String(b.classList.contains("active")));
 b.addEventListener("click",()=>setAssetFilter("market",b.dataset.market));
});
document.querySelectorAll(".asset-category").forEach(b=>{
 b.setAttribute("aria-pressed",String(b.classList.contains("active")));
 b.addEventListener("click",()=>setAssetFilter("category",b.dataset.category));
});
const originalRenderAssets=renderAssets;
function assetBadge(x){
 const type=String(x.assetType||"").toUpperCase();
 if(type==="OTC")return "OTC";
 if(type==="FOREX")return "FX";
 if(type==="CRYPTO")return "CRYPTO";
 if(type==="INDICES")return "INDEX";
 if(type==="COMMODITIES")return "COMMODITY";
 return type==="STOCKS"?"STOCK":"MARKET";
}
function assetIcon(x){
 const t=(String(x.symbol||"")+" "+String(x.name||"")).toUpperCase();
 if(/BTC|BITCOIN/.test(t))return "₿";
 if(/ETH|ETHEREUM/.test(t))return "◆";
 if(/GOLD|XAU/.test(t))return "🟡";
 if(/SILVER|XAG/.test(t))return "⚪";
 if(/OIL|WTI|BRENT/.test(t))return "🛢️";
 if(/AAPL|APPLE/.test(t))return "◉";
 if(/TSLA|TESLA/.test(t))return "⚡";
 if(/EUR|USD|GBP|JPY|CHF|AUD|CAD|NZD/.test(t))return "🌐";
 return "◈";
}
renderAssets=function(){
 renderQuickAssets();
 const refSelect=$("referenceAsset");
 if(refSelect){
  const current=selectedSymbol;refSelect.innerHTML="";
  assets.forEach(x=>{const option=document.createElement("option");option.value=x.symbol;option.textContent=x.name+" · "+x.symbol+(x.assetType==="OTC"?" OTC":"");refSelect.appendChild(option)});
  refSelect.value=current;
 }
 const q=$("assetSearch").value.trim().toLowerCase();
 const filtered=assets.filter(x=>assetMatchesMarket(x)&&assetMatchesCategory(x)&&(x.name+" "+x.symbol+" "+x.assetType).toLowerCase().includes(q));
 $("visibleCount").textContent=filtered.length+" / "+assets.length;
 $("assetList").innerHTML="";
 if(!filtered.length){$("assetList").innerHTML='<div class="list-placeholder">Нет инструментов в этой категории.</div>';return;}
 filtered.forEach(x=>{
  const row=document.createElement("div");const isSelected=x.symbol===selectedSymbol;row.className="asset-row reference-asset-row"+(isSelected?" selected":"");
  row.setAttribute("role","button");row.setAttribute("tabindex","0");row.setAttribute("aria-pressed",String(isSelected));row.setAttribute("aria-label","Выбрать актив "+x.name+" ("+x.symbol+")");
  const activateAsset=()=>selectAsset(x.symbol);row.addEventListener("click",activateAsset);row.addEventListener("keydown",event=>{if(event.key==="Enter"||event.key===" "){event.preventDefault();activateAsset();}});
  const identity=document.createElement("div");identity.className="asset-identity";
  const icon=document.createElement("span");icon.className="asset-flag";icon.textContent=assetIcon(x);
  const name=document.createElement("div");name.className="asset-name-wrap";
  const strong=document.createElement("strong");strong.textContent=x.name;
  const sub=document.createElement("small");sub.textContent=x.symbol;
  const badge=document.createElement("em");badge.className="asset-mini-badge";badge.textContent=assetBadge(x);
  name.append(strong,sub);identity.append(icon,name,badge);
  const payout=document.createElement("span");payout.className="asset-payout";
  const rawPayout=Number(x.payout);
  const normalizedPayout=Number.isFinite(rawPayout)&&rawPayout>0?(rawPayout<=1?Math.round(rawPayout*100):Math.round(rawPayout)):null;
  payout.textContent=normalizedPayout===null?"—":normalizedPayout+"%";
  payout.title=normalizedPayout===null?"Выплата не предоставлена источником данных":"Выплата из каталога: "+normalizedPayout+"%";
  const market=document.createElement("span");market.className="asset-status";
  market.textContent=String(x.assetType||"").toUpperCase()==="OTC"?"OTC":"BROKER";
  const star=document.createElement("button");star.type="button";star.className="asset-favourite"+(favouriteSymbols.has(x.symbol)?" active":"");
  star.textContent=favouriteSymbols.has(x.symbol)?"★":"☆";star.title=favouriteSymbols.has(x.symbol)?"Убрать из избранного":"Добавить в избранное";star.setAttribute("aria-label",star.title);star.setAttribute("aria-pressed",String(favouriteSymbols.has(x.symbol)));
  star.addEventListener("click",e=>{e.stopPropagation();if(favouriteSymbols.has(x.symbol))favouriteSymbols.delete(x.symbol);else favouriteSymbols.add(x.symbol);saveFavourites();renderAssets();});
  row.append(identity,payout,market,star);
  $("assetList").appendChild(row);
 });
};

/* Keep the entry-mode selector in the signal column, like the reference trading desk. */
const modePanel=document.querySelector(".mode-toolbar");
const signalColumn=document.querySelector(".right-column");
const ticketPanel=document.querySelector(".ticket-panel");
if(modePanel&&signalColumn&&ticketPanel)signalColumn.insertBefore(modePanel,ticketPanel);

/* Keep the bot chooser and the analysis mode in sync, and make the header nav functional. */
document.querySelectorAll("[data-bot]").forEach(button=>{
 button.addEventListener("click",()=>{
  document.querySelectorAll("[data-bot]").forEach(item=>{
   const selected=item===button;
   item.classList.toggle("chosen",selected);
   item.setAttribute("aria-pressed",String(selected));
  });
  const modeButton=document.querySelector('.mode-tab[data-mode="'+button.dataset.bot+'"]');
  if(modeButton)modeButton.click();
  navToView("terminal");
 });
});

setInterval(()=>{updateQuoteFreshness();updateSniperEntryTimer();},1000);
wireReferenceControls();


/* Compact broker-style asset drawer used by the reference terminal. */
(function wireAssetDrawer(){
 const workspace=document.querySelector(".workspace");
 const toggle=$("assetPanelToggle"),panel=$("assetDirectory");
 if(!workspace||!toggle||!panel)return;
 const setOpen=open=>{
  workspace.classList.toggle("asset-panel-open",open);
  toggle.setAttribute("aria-expanded",String(open));
  toggle.textContent=open?"× ЗАКРЫТЬ":"☷ АКТИВЫ";
  if(open)setTimeout(()=>$("assetSearch")?.focus(),40);
 };
 toggle.addEventListener("click",()=>setOpen(!workspace.classList.contains("asset-panel-open")));
 panel.addEventListener("click",event=>event.stopPropagation());
 document.addEventListener("click",event=>{
  if(!workspace.classList.contains("asset-panel-open"))return;
  if(!panel.contains(event.target)&&event.target!==toggle)setOpen(false);
 });
 document.addEventListener("keydown",event=>{
  if(event.key==="Escape"&&workspace.classList.contains("asset-panel-open"))setOpen(false);
  if((event.ctrlKey||event.metaKey)&&event.key.toLowerCase()==="k"){
   event.preventDefault();setOpen(true);
  }
 });
 const originalSelectAsset=window.selectAsset;
 if(typeof originalSelectAsset==="function"){
  window.selectAsset=function(symbol){setOpen(false);return originalSelectAsset(symbol);};
 }
})();
