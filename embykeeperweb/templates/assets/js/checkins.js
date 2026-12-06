"use strict";
const prefix = document.documentElement.dataset.prefix || "";
const $ = id => document.getElementById(id);
let state = {}, busy = false, activeHistory = null, command = null, pending = null;
const labels = {SUCCESS:"签到成功", NONEED:"已签到", FAIL:"签到失败", ERROR:"运行错误", CANCELLED:"已取消", IGNORE:"已忽略", SKIP:"已跳过", RESCHEDULE:"等待重试"};
function txt(tag, value, cls) {
  const el = document.createElement(tag); el.textContent = value;
  if (cls) el.className = cls; return el;
}
function format(value) { return value ? value.replace("T"," ").slice(0,16) : "—"; }
async function api(path, body) {
  const response = await fetch(prefix + path, body === undefined ? {cache:"no-store"} :
    {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
  if (response.redirected) throw new Error("登录已失效，请重新登录");
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || "请求失败");
  return data;
}
function notice(message) { $("notice").textContent = message; }
function selectedRows() { return (state.sites || []).filter(r => r.account === $("account").value); }
function render() {
  $("sync").textContent = !state.available ? (state.error || "不支持此部署方式") : !state.online ?
    "运行进程未连接，配置尚未确认" : state.error ? "同步异常：" + state.error : state.applied ?
    "✓ 当前配置已生效" : "配置已保存，等待运行进程确认";
  $("revision").textContent = "配置版本 " + (state.desired || "—").slice(0,12) + " · 生效版本 " +
    (state.revision || "—").slice(0,12) + " · " + format(state.at);
  const previous = $("account").value;
  $("account").replaceChildren();
  for (const a of state.accounts || []) {
    const option = txt("option", a.name + (a.enabled ? "" : "（已禁用）"));
    option.value = a.id; option.disabled = !a.enabled; $("account").append(option);
  }
  if ([...$("account").options].some(o=>o.value===previous)) $("account").value=previous;
  if (!$("account").value) {
    const first=[...$("account").options].find(o=>!o.disabled);
    if(first) $("account").value=first.value;
  }
  if (!$("catalog").children.length) {
    for (const name of state.catalog || []) {
      const o=document.createElement("option");o.value=name;$("catalog").append(o);
    }
  }
  $("add").disabled = busy || !state.applied || !$("account").value;
  const all = selectedRows();
  const today = (state.at || "").slice(0,10);
  const latest = r => (r.history || []).slice(-1)[0];
  const todays = all.map(latest).filter(x=>x && x.at.slice(0,10)===today);
  $("total").textContent=all.length;
  $("success").textContent=todays.filter(x=>["SUCCESS","NONEED"].includes(x.status)).length;
  $("failed").textContent=todays.filter(x=>["FAIL","ERROR"].includes(x.status)).length;
  const q=$("search").value.trim().toLowerCase();
  const rows=all.filter(r=>(r.site+" "+r.name).toLowerCase().includes(q));
  $("rows").replaceChildren();
  for (const r of rows) {
    const tr=document.createElement("tr");
    const name=txt("td",r.name); name.append(txt("div",r.site,"muted"));tr.append(name);
    const last=latest(r);
    const status=txt("td",r.retry_at?"等待重试":r.running?"执行中":!r.scheduled?"调度已停止":last?(labels[last.status]||last.status):"等待首次签到");
    if(last)status.append(txt("div",format(last.at),"muted"));
    tr.append(status,txt("td",format(r.retry_at||r.next)));
    const actions=document.createElement("td");
    const button=(label,fn,disabled,cls="btn-outline-secondary")=>{
      const b=txt("button",label,"btn btn-sm "+cls+" me-1 mb-1");b.disabled=disabled;b.onclick=fn;actions.append(b);
    };
    button("立即签到",()=>run(r),busy||!state.applied||r.running||!!command,"btn-outline-primary");
    button("历史",()=>{activeHistory=r;renderHistory();},false);
    button("移除",()=>{if(confirm("确认移除 "+r.site+" 的签到计划？"))change(r.site,false);},busy||!state.applied,"btn-outline-danger");
    tr.append(actions);$("rows").append(tr);
  }
  if(!rows.length){const tr=document.createElement("tr"),td=txt("td","没有匹配的签到站点","muted");td.colSpan=4;tr.append(td);$("rows").append(tr);}
  if(activeHistory)renderHistory();
}
function renderHistory(){
  const r=selectedRows().find(x=>x.site===activeHistory.site&&x.variant===activeHistory.variant);
  if(!r){$("history-panel").hidden=true;activeHistory=null;return;}
  $("history-panel").hidden=false;$("history-title").textContent=r.name+" · 最近 30 次";
  $("history").replaceChildren();
  for(const item of [...(r.history||[])].reverse()){
    const tr=document.createElement("tr");tr.append(txt("td",format(item.at)),txt("td",labels[item.status]||item.status),txt("td",item.reason||"—"));$("history").append(tr);
  }
}
async function refresh(){
  try{
    state=await api("/checkins/status");
    if(pending){
      if(state.desired!==pending){notice("配置已被其他操作修改");pending=null;}
      else if(state.applied){notice("变更已生效");pending=null;}
      else if(state.error&&state.requested===pending){notice("未生效："+state.error);pending=null;}
    }
    if(command&&state.commands&&state.commands[command.id]){
      notice(state.commands[command.id]==="accepted"?"签到请求已接受，请查看运行结果":"签到请求未执行，请重试");command=null;
    } else if(command&&Date.now()-command.at>35000){notice("签到请求未收到确认");command=null;}
    render();
  }catch(e){state={...state, applied:false, online:false};render();$("sync").textContent="连接失败："+e.message;}
}
async function change(site,enabled){
  if(busy||!state.applied)return;
  if(!site.trim()){notice("请输入站点名称");return;}
  busy=true;render();
  try{
    const result=await api("/checkins/change",{account:$("account").value,site:site.trim(),enabled,revision:state.desired});
    pending=result.revision;notice("已保存，等待进程确认");if(enabled)$("site").value="";
  }catch(e){notice(e.message);}
  finally{busy=false;await refresh();}
}
async function run(r){
  if(busy||command||!state.applied)return;
  busy=true;render();
  try{const result=await api("/checkins/run",{account:r.account,site:r.site,variant:r.variant});
    command={id:result.command,at:Date.now()};notice("已发送签到请求，等待运行进程确认");
  }catch(e){notice(e.message);}finally{busy=false;await refresh();}
}
$("add").onclick=()=>change($("site").value,true);
$("account").onchange=()=>{activeHistory=null;$("history-panel").hidden=true;render();};
$("search").oninput=render;
(async function loop(){await refresh();setTimeout(loop,2000);})();
