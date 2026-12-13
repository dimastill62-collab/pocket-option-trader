const agentEl = id => document.getElementById(id);
async function agentRequest(path, method="GET", body=null){
  const headers={"Content-Type":"application/json"};\n  if(path==="/api/agent/start"||path==="/api/agent/stop")headers["X-NOVA-Agent-Key"]=agentEl("agentKey").value.trim();\n  const response = await fetch(path,{method,headers,body:body?JSON.stringify(body):undefined,cache:"no-store"});
  const data = await response.json().catch(()=>({}));
  if(!response.ok) throw new Error(data.error||"Ошибка NOVA Agent API");
  return data;
}
function renderAgentState(data){
  const demo = data.demo_confirmed === true;
  agentEl("agentMode").textContent = demo ? "DEMO CONFIRMED" : data.account_mode==="NOT_DEMO" ? "REAL / BLOCKED" : "NO SESSION";
  agentEl("agentMode").classList.toggle("ok",demo);
  agentEl("agentState").textContent = data.running ? "РАБОТАЕТ" : "ОСТАНОВЛЕН";
  agentEl("agentTrades").textContent = (data.trades_today||0)+" / "+(data.max_trades||10);
  agentEl("agentResults").textContent = (data.wins||0)+" / "+(data.losses||0)+" / "+(data.draws||0);
  agentEl("agentLoss").textContent = "$"+Number(data.daily_loss||0).toFixed(2)+" / $"+Number(data.daily_loss_limit||5).toFixed(2);
  agentEl("agentMessage").textContent = data.last_message || data.connection_error || "Ожидание статуса.";
  agentEl("agentStart").disabled = !!data.running || !demo;
  agentEl("agentStop").disabled = !data.running;
  agentEl("agentSelection").textContent = (selectedSymbol||"Актив не выбран")+" · "+agentEl("interval").value;
  const history=agentEl("agentHistory");
  history.innerHTML="";
  const rows=(data.history||[]).slice().reverse();
  if(!rows.length){history.textContent="История автоматических сделок появится здесь.";return;}
  rows.forEach(item=>{
    const row=document.createElement("div");row.className="agent-history-row";
    const left=document.createElement("span");left.textContent=(item.asset||"")+" · "+(item.direction||"");
    const result=document.createElement("b");result.textContent=item.status||"";
    result.className=String(item.status||"").toLowerCase();
    const right=document.createElement("span");right.textContent=item.time?new Date(item.time).toLocaleTimeString():"";
    row.append(left,result,right);history.appendChild(row);
  });
}
async function refreshAgentStatus(){
  try{const data=await agentRequest("/api/agent/status");renderAgentState(data);}
  catch(error){agentEl("agentMessage").textContent=error.message;agentEl("agentMode").textContent="STATUS ERROR";}
}
agentEl("agentStart").addEventListener("click",async()=>{
  const button=agentEl("agentStart");button.disabled=true;button.textContent="ПРОВЕРКА DEMO…";
  try{
    await agentRequest("/api/agent/start","POST",{asset:selectedSymbol,timeframe:agentEl("interval").value});
    await refreshAgentStatus();
  }catch(error){agentEl("agentMessage").textContent=error.message;}
  finally{button.textContent="ЗАПУСТИТЬ DEMO-АГЕНТА";await refreshAgentStatus();}
});
agentEl("agentStop").addEventListener("click",async()=>{
  agentEl("agentStop").disabled=true;
  try{await agentRequest("/api/agent/stop","POST",{});await refreshAgentStatus();}
  catch(error){agentEl("agentMessage").textContent=error.message;}
});
agentEl("interval").addEventListener("change",()=>{agentEl("agentSelection").textContent=(selectedSymbol||"Актив не выбран")+" · "+agentEl("interval").value;});
setInterval(refreshAgentStatus,5000);
refreshAgentStatus();
