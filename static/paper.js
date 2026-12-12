(()=>{
 const KEY='poai-paper-v1';
 const $=id=>document.getElementById(id);
 const defaults={balance:1000,stake:1,payout:80,enabled:false,lastCandle:null,pending:null,trades:[]};
 let state={...defaults,...(JSON.parse(localStorage.getItem(KEY)||'null')||{})};
 let timer=null,working=false;
 const save=()=>localStorage.setItem(KEY,JSON.stringify(state));
 const money=n=>Number(n).toFixed(2);
 const render=()=>{
  $('paperBalance').textContent='$'+money(state.balance);
  $('paperStake').value=state.stake;
  $('paperPayout').value=state.payout;
  $('paperMode').textContent=state.enabled?'АВТОДЕМО ВКЛЮЧЕНО':'АВТОДЕМО ВЫКЛЮЧЕНО';
  $('paperMode').className='paper-state '+(state.enabled?'on':'off');
  $('paperToggle').textContent=state.enabled?'ОСТАНОВИТЬ':'ЗАПУСТИТЬ АВТОДЕМО';
  $('paperPending').textContent=state.pending?state.pending.side+' • '+state.pending.symbol:'НЕТ';
  $('paperCount').textContent=state.trades.length;
  const wins=state.trades.filter(x=>x.result==='WIN').length;
  const losses=state.trades.filter(x=>x.result==='LOSS').length;
  $('paperWins').textContent=wins;$('paperLosses').textContent=losses;
  $('paperHistory').innerHTML='';
  state.trades.slice(0,12).forEach(t=>{
   const row=document.createElement('div');row.className='paper-row';
   const left=document.createElement('span');left.textContent=t.symbol+' · '+t.side+' · '+new Date(t.openedAt).toLocaleTimeString();
   const right=document.createElement('b');right.textContent=t.result==='OPEN'?'ОТКРЫТА':t.result+' '+(t.pnl>=0?'+':'')+money(t.pnl);
   right.className=t.result==='WIN'?'green':t.result==='LOSS'?'red':'';
   row.append(left,right);$('paperHistory').append(row);
  });
  if(!state.trades.length)$('paperHistory').textContent='Пока нет симулированных сделок.';
 };
 const status=t=>{$('paperMessage').textContent=t};
 async function tick(){
  if(working||!state.enabled)return;
  const symbol=$('symbol').value,interval=$('interval').value;
  if(!symbol||['3s','5s','10s','15s','30s'].includes(interval)){status('Автодемо работает на интервалах от 1 минуты.');return}
  working=true;
  try{
   const r=await fetch('/api/analyze?'+new URLSearchParams({symbol,interval}));
   const d=await r.json();if(!r.ok)throw Error(d.error||'Ошибка получения сигнала');
   const candle=String(d.candleTime||'');
   if(!candle||candle===state.lastCandle)return;
   state.lastCandle=candle;
   if(state.pending){
    const p=state.pending,delta=Number(d.price)-p.entry;
    const result=Math.abs(delta)<1e-12?'DRAW':((p.side==='BUY'&&delta>0)||(p.side==='SELL'&&delta<0))?'WIN':'LOSS';
    const pnl=result==='WIN'?p.stake*p.payout/100:result==='LOSS'?-p.stake:0;
    state.balance+=pnl;
    state.trades.unshift({...p,result,pnl,closedAt:new Date().toISOString(),exit:Number(d.price)});
    state.pending=null;
    status('Сделка завершена: '+result+' • '+(pnl>=0?'+':'')+'$'+money(pnl));
   }
   if(d.signal==='BUY'||d.signal==='SELL'){
    const stake=Math.max(0.01,Number(state.stake)||1),payout=Math.max(0,Math.min(100,Number(state.payout)||0));
    if(stake<=state.balance){
     state.pending={symbol,interval,side:d.signal,entry:Number(d.price),stake,payout,openedAt:new Date().toISOString(),candle};
     state.trades.unshift({...state.pending,result:'OPEN',pnl:0});
     status('Открыта учебная '+d.signal+' • '+symbol+' • $'+money(stake));
    }else status('Недостаточно виртуального баланса для следующей сделки.');
   }else status('Новый бар: HOLD — сделка пропущена.');
   state.trades=state.trades.slice(0,100);save();render();
  }catch(e){status('Ошибка автодемо: '+e.message)}
  finally{working=false}
 }
 function toggle(){
  state.enabled=!state.enabled;
  if(state.enabled){
   state.stake=Math.max(.01,Number($('paperStake').value)||1);
   state.payout=Math.max(0,Math.min(100,Number($('paperPayout').value)||80));
   status('Автодемо запущено. Система проверяет новый закрытый бар каждые 5 секунд.');
   tick();timer=setInterval(tick,5000);
  }else{
   clearInterval(timer);timer=null;
   status('Автодемо остановлено. Открытая учебная сделка остаётся в ожидании результата.');
  }
  save();render();
 }
 $('paperToggle').addEventListener('click',toggle);
 $('paperReset').addEventListener('click',()=>{
  if(state.enabled)return;
  state={...defaults};save();render();status('Виртуальный счёт сброшен.');
 });
 $('paperStake').addEventListener('change',()=>{state.stake=Math.max(.01,Number($('paperStake').value)||1);save()});
 $('paperPayout').addEventListener('change',()=>{state.payout=Math.max(0,Math.min(100,Number($('paperPayout').value)||80));save()});
 $('symbol').addEventListener('change',()=>{state.lastCandle=null;save()});
 $('interval').addEventListener('change',()=>{state.lastCandle=null;save()});
 render();
 if(state.enabled){state.enabled=false;save();render();status('После перезагрузки автодемо остановлено. Нажми «Запустить автодемо», чтобы продолжить.')}
})();