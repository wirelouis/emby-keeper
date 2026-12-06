"use strict";
(() => {
const {$,el,api,toast,button,poll,fmt,closeDialog,status}=EK;
let state={},busy=false,pending=null,undo=null,filter="all",accountSig="",historyKey=null,historySig="",refreshing=false;
let catalogDraft=null,catalogSig="",catalogOnly=false, catalogInitial=null, catalogAccount="", catalogRevision="";
const rowNodes=new Map(),commands=new Map();
const labels={SUCCESS:"签到成功",NONEED:"已签到",FAIL:"签到失败",ERROR:"运行错误",CANCELLED:"已取消",IGNORE:"已忽略",SKIP:"已跳过",RESCHEDULE:"等待重试"};
const success=x=>["SUCCESS","NONEED"].includes(x?.status);
const failure=x=>["FAIL","ERROR"].includes(x?.status);
const key=r=>[r.account,r.site,r.variant].join("|");
const today=()=> (state.at||"").slice(0,10);
const last=r=>(r?.history||[]).slice(-1)[0];
const rows=()=> (state.sites||[]).filter(r=>r.account===$("account").value);
const canEdit=()=> !!(state.applied&&state.accounts?.some(a=>a.id===$("account").value&&a.enabled)&&!busy&&!pending);
const canGlobal=()=>!!(state.available&&state.desired&&!busy&&!pending);
const canConfigure=()=>!!(state.available&&state.desired&&$("account").value&&!busy&&!pending);
function savedSite(result,target){
  if(!result.changed)return;
  undo=null;
  if(state.applied){
    pending={account:target.account,before:target.revision,revision:result.revision,changes:[],at:Date.now(),siteEdit:true};
    $("notice").textContent="签到设置已保存，等待运行进程确认…";
  }else $("notice").textContent="签到设置已保存，请检查运行状态";
  render();refresh();
}
function editSite(site,name,account=$("account").value){
  if(!canConfigure())return;
  SiteEditor.open({module:"checkiner",account,site,revision:state.desired},name,savedSite);
}
const say=(message,bad=false)=>{$("notice").textContent=message;toast(message,bad);};
function category(r){
  if(r.running||r.retry_at)return "pending";
  const h=(r.history||[]).filter(x=>x.at.slice(0,10)===today());
  if(h.some(success))return "success";
  if(failure(h.slice(-1)[0]))return "failed";
  return "pending";
}
function setStatus(){
  if(state.connectionError)status(null,"连接中断",state.connectionError,"bad");
  else if(state.available===undefined)status(null,"正在读取签到状态","正在连接运行进程…","wait");
  else if(!state.available)status(null,"当前部署不支持签到管理","请使用本地 Docker 模式。","wait");
  else if(state.restart_required)status(null,"其他设置等待重启","请在概览页应用配置，或恢复上次有效配置。","wait");
  else if(state.error)status(null,"配置未确认",state.error,"bad");
  else if(pending||!state.applied)status(null,state.online?"等待配置生效":"运行进程未连接","尚未收到运行进程确认。","wait");
  else status(null,"当前签到配置已生效","自动同步 · 不需要重启","good");
  $("revision").textContent="保存 "+(state.desired||"—").slice(0,12)+" / 生效 "+(state.revision||"—").slice(0,12)+" · "+fmt(state.at,today());
  $("restore").hidden=!state.restore_available||!!state.applied;
  $("restore").disabled=busy;
}
function syncAccounts(){
  const items=state.accounts||[], sig=JSON.stringify(items);
  if(sig===accountSig)return;
  accountSig=sig;const old=$("account").value;
  $("account").replaceChildren();
  if(!items.length){const o=el("option","","未配置 Telegram 账号");o.value="";$("account").append(o);}
  for(const a of items){const o=el("option","",a.name+(a.enabled?"":"（签到未启用）"));o.value=a.id;$("account").append(o);}
  if(items.some(a=>a.id===old))$("account").value=old;
  else $("account").value=items.find(a=>a.enabled)?.id||items[0]?.id||"";
}
function makeRow(r){
  const node=el("article","task-row"), name=el("div","task-name"), title=el("strong"), code=el("div","task-code");
  name.append(title,code);
  const st=el("div","task-state"), stLabel=el("span","state-label"), stTime=el("div","task-time");
  st.append(stLabel,stTime);
  const next=el("div","task-next"), nextLabel=el("div","task-code","下次计划"), nextTime=el("div","mono");
  next.append(nextLabel,nextTime);
  const actions=el("div","task-actions");
  const runBtn=button("签到",()=>run(entry.row),"btn small");
  const historyBtn=button("历史",()=>openHistory(entry.row),"btn small");
  const toggle=button("",()=>change([{site:entry.row.site,enabled:false}]),"switch");
  toggle.setAttribute("role","switch");toggle.setAttribute("aria-checked","true");
  const editBtn=button("编辑",()=>editSite(entry.row.site,entry.row.name||entry.row.site,entry.row.account),"btn small");
  actions.append(runBtn,historyBtn,editBtn,toggle);node.append(name,st,next,actions);
  const entry={node,title,code,stLabel,stTime,nextTime,runBtn,historyBtn,editBtn,toggle,row:r};
  return entry;
}
function updateRow(entry,r){
  entry.row=r;
  const l=last(r), k=key(r), isPending=pending?.account===r.account&&pending.changes.some(x=>x.site===r.site);
  const cmd=commands.get(k);
  const label=isPending?"正在同步":r.retry_at?"等待重试":r.running?"执行中":cmd?"正在请求":!r.scheduled?"调度已停止":l?(labels[l.status]||l.status):"等待首次签到";
  const tone=isPending||r.running||r.retry_at||cmd?"wait":!r.scheduled||failure(l)?"bad":success(l)?"good":"";
  entry.title.textContent=r.name||r.site;entry.code.textContent=r.site+(r.variant&&rows().filter(x=>x.site===r.site).length>1?" · "+r.variant:"");
  entry.code.hidden=entry.code.textContent===entry.title.textContent;
  entry.stLabel.textContent=label;entry.stLabel.className="state-label "+tone;
  entry.stTime.textContent=l?fmt(l.at,today())+(l.reason&&!success(l)?" · "+l.reason.slice(0,60):""):"尚无记录";
  entry.stTime.title=l?.reason||"";
  entry.nextTime.textContent=fmt(r.retry_at||r.next,today());
  entry.runBtn.disabled=!canEdit()||r.running||!r.scheduled||!!cmd;
  entry.runBtn.textContent=failure(l)?"重试":"签到";
  entry.runBtn.setAttribute("aria-label","立即签到 "+r.site);
  entry.historyBtn.setAttribute("aria-label","查看 "+r.site+" 的历史");
  entry.editBtn.setAttribute("aria-label","编辑 "+r.site);entry.editBtn.disabled=!canConfigure();
  entry.toggle.disabled=!canEdit();entry.toggle.setAttribute("aria-label","停用 "+r.site);
}
function render(){
  syncAccounts();setStatus();$("manage").disabled=!canEdit();$("checkin-global").disabled=!canGlobal();
  $("configure-sites").hidden=canEdit()||!canConfigure();
  $("undo").hidden=!undo||undo.account!==$("account").value;$("undo").disabled=!canEdit();
  const all=rows(), groups={success:0,failed:0,pending:0};
  all.forEach(r=>groups[category(r)]++);
  $("total").textContent=state.online?all.length:"—";$("success").textContent=state.online?groups.success:"—";$("failed").textContent=state.online?groups.failed:"—";$("waiting").textContent=state.online?groups.pending:"—";
  for(const b of $("metrics").querySelectorAll("button"))b.setAttribute("aria-pressed",String(b.dataset.filter===filter));
  const query=$("search").value.trim().toLowerCase();
  const shown=all.filter(r=>(filter==="all"||category(r)===filter)&&(r.site+" "+r.name).toLowerCase().includes(query));
  $("list-count").textContent=state.online?(shown.length===all.length?all.length+" 个站点":shown.length+" / "+all.length+" 个站点"):"未连接";
  const desired=new Set(shown.map(key));
  for(const [k,v] of rowNodes)if(!desired.has(k)){v.node.remove();rowNodes.delete(k);}
  const container=$("rows");
  shown.forEach((r,i)=>{
    const k=key(r);
    if(!rowNodes.has(k))rowNodes.set(k,makeRow(r));
    const entry=rowNodes.get(k);updateRow(entry,r);
    if(container.children[i]!==entry.node)container.insertBefore(entry.node,container.children[i]||null);
  });
  $("empty").hidden=shown.length>0;
  $("empty").textContent=all.length?"没有匹配的签到站点":state.online?"还没有启用站点，点击「管理站点」添加。":"等待运行进程返回站点。";
  if($("history-dialog").open)renderHistory();
  if($("catalog-dialog").open)$("catalog-save").disabled=busy||!state.applied||state.desired!==catalogRevision||!draftChanges().length;
}
function catalogNames(){
  const active=new Map(rows().map(r=>[r.site,r.name||r.site]));
  const names=new Set([...(state.catalog||[]),...(state.configured_sites?.[catalogAccount]||[]),...active.keys(),...(catalogDraft||[])]);
  return [...names].sort((a,b)=>a.localeCompare(b)).map(site=>({site,name:active.get(site)||site}));
}
function visibleCatalog(){
  const q=$("catalog-search").value.toLowerCase().trim();
  return catalogNames().filter(r=>(!catalogOnly||catalogDraft.has(r.site))&&(r.site+" "+r.name).toLowerCase().includes(q));
}
function draftChanges(){
  if(!catalogDraft||!catalogInitial)return [];
  const changes=[];
  for(const s of catalogDraft)if(!catalogInitial.has(s))changes.push({site:s,enabled:true});
  for(const s of catalogInitial)if(!catalogDraft.has(s))changes.push({site:s,enabled:false});
  return changes;
}
function drawCatalog(){
  const list=$("catalog-list"),items=visibleCatalog();
  list.replaceChildren();
  for(const r of items){
    const label=el("label","catalog-item"),c=el("input");c.type="checkbox";c.checked=catalogDraft.has(r.site);c.dataset.site=r.site;
    const t=el("span","",r.name===r.site?r.site:r.name+" · "+r.site);
    const item=el("div","catalog-row");
    const configure=button("编辑",()=>{
      if(draftChanges().length){toast("请先应用或取消待保存的站点选择",true);return;}
      const account=catalogAccount;closeDialog($("catalog-dialog"));editSite(r.site,r.name,account);
    },"btn small");
    configure.setAttribute("aria-label","编辑 "+r.site);
    label.append(c,t);c.addEventListener("change",()=>{if(c.checked)catalogDraft.add(r.site);else catalogDraft.delete(r.site);catalogCount();if(catalogOnly&&!c.checked)item.remove();});
    item.append(label,configure);list.append(item);
  }
  if(!items.length)list.append(el("p","empty","没有匹配的站点"));
  catalogCount();
}
function catalogCount(){
  const n=draftChanges().length;
  $("catalog-count").textContent="选中 "+catalogDraft.size+" 个 · "+n+" 项修改";
  $("catalog-save").disabled=busy||!state.applied||state.desired!==catalogRevision||!n;
}
function openCatalog(){
  if(!canEdit())return;
  catalogAccount=$("account").value;catalogRevision=state.desired;
  catalogInitial=new Set(rows().map(r=>r.site));catalogDraft=new Set(catalogInitial);
  catalogOnly=false;$("catalog-enabled").setAttribute("aria-pressed","false");
  $("catalog-account").textContent=$("account").selectedOptions[0]?.textContent||"";
  $("catalog-search").value="";$("template-site").value="";drawCatalog();$("catalog-dialog").showModal();$("catalog-search").focus();
}
function openHistory(r){
  historyKey=key(r);historySig="";$("history-filter").value="all";
  $("history-dialog").showModal();renderHistory();
}
function renderHistory(){
  const r=(state.sites||[]).find(r=>key(r)===historyKey);
  if(!r){$("history").replaceChildren(el("p","empty","此站点已停用或不可用"));return;}
  const f=$("history-filter").value;
  const sig=JSON.stringify([r.history,f]);
  if(sig===historySig)return;historySig=sig;
  $("history-title").textContent=r.name||r.site;
  const h=[...(r.history||[])].reverse().filter(x=>f==="all"||f==="success"&&success(x)||f==="failed"&&failure(x)||f==="other"&&!success(x)&&!failure(x));
  $("history").replaceChildren();
  for(const x of h){
    const article=el("article","history-entry"),head=el("div","history-heading");
    head.append(el("strong",success(x)?"good-text":failure(x)?"bad-text":"",labels[x.status]||x.status),el("span","muted",fmt(x.at,today())));
    article.append(head,el("p","muted",x.reason||"—"));$("history").append(article);
  }
  if(!h.length)$("history").append(el("p","empty","暂无匹配记录"));
}
async function change(changes, account=$("account").value, expected=state.desired, isUndo=false){
  if(!canEdit()||!changes.length)return;
  busy=true;render();
  try{
    const before=state.desired, result=await api("/checkins/change",{account,revision:expected,changes});
    pending={account,before,revision:result.revision,changes,at:Date.now(),isUndo};
    $("notice").textContent="已保存，等待运行进程确认…";
    closeDialog($("catalog-dialog"));
  }catch(e){say(e.message,true);}
  finally{busy=false;render();refresh();}
}
async function run(r){
  if(!canEdit()||commands.has(key(r)))return;
  const k=key(r),cmd={at:Date.now(),before:last(r)?.at,site:r.site};
  commands.set(k,cmd);render();
  try{const result=await api("/checkins/run",{account:r.account,site:r.site,variant:r.variant});cmd.id=result.command;$("notice").textContent=r.site+" · 已发送签到请求";}
  catch(e){commands.delete(k);say(e.message,true);}
  finally{render();refresh();}
}
async function refresh(){
  if(refreshing)return;refreshing=true;
  try{
    state=await api("/checkins/status");
    if(pending){
      if(state.desired===pending.revision&&state.applied){
        undo=pending.isUndo||pending.siteEdit?null:{account:pending.account,revision:pending.revision,changes:pending.changes.map(x=>({site:x.site,enabled:!x.enabled}))};
        pending=null;say("签到配置已生效");
      }else if(state.desired===pending.revision&&state.requested===pending.revision&&state.error){
        say("未生效："+state.error,true);pending=null;
      }else if(state.desired!==pending.before&&state.desired!==pending.revision){
        say("配置已被其他操作修改，请重新检查",true);pending=null;undo=null;
      }else if(Date.now()-pending.at>35000){say("尚未收到生效确认，请检查运行状态",true);pending=null;}
    }
    if(undo&&state.desired!==undo.revision)undo=null;
    for(const [k,c] of commands){
      const r=(state.sites||[]).find(x=>key(x)===k), ack=state.commands?.[c.id];
      if(ack==="unavailable"){say(c.site+" · 签到请求未执行",true);commands.delete(k);}
      else if(ack==="accepted"&&(r?.running||last(r)?.at!==c.before)){
        if(r?.running)$("notice").textContent=c.site+" · 正在签到";
        else say(c.site+" · "+(labels[last(r)?.status]||"执行已结束"));
        commands.delete(k);
      }else if(Date.now()-c.at>35000){say(c.site+" · 请求未收到确认",true);commands.delete(k);}
    }
    render();
  }catch(e){state={...state,applied:false,connectionError:e.message};render();}
  finally{refreshing=false;}
}
$("manage").onclick=openCatalog;
$("checkin-global").onclick=()=>{if(canGlobal())SiteEditor.open({module:"checkiner_global",revision:state.desired},"签到统一设置",savedSite);};
$("configure-sites").onclick=()=>{if(canConfigure())SiteEditor.openList({module:"checkiner",account:$("account").value,revision:state.desired},"签到站点配置",savedSite);};
$("account").onchange=()=>{filter="all";undo=null;render();};
$("search").oninput=render;
$("metrics").addEventListener("click",e=>{const b=e.target.closest("[data-filter]");if(b){filter=b.dataset.filter;render();}});
$("catalog-search").oninput=drawCatalog;
$("catalog-enabled").onclick=()=>{catalogOnly=!catalogOnly;$("catalog-enabled").setAttribute("aria-pressed",String(catalogOnly));drawCatalog();};
$("catalog-all").onclick=()=>{visibleCatalog().forEach(r=>catalogDraft.add(r.site));drawCatalog();};
$("catalog-none").onclick=()=>{visibleCatalog().forEach(r=>catalogDraft.delete(r.site));drawCatalog();};
$("template-add").onclick=()=>{const s=$("template-site").value.trim();if(!/^templ_\w+<@?\w+>$/.test(s)){toast("请输入有效的模板站点名称",true);return;}catalogDraft.add(s);$("template-site").value="";$("catalog-search").value="";drawCatalog();};
$("catalog-save").onclick=()=>change(draftChanges(),catalogAccount,catalogRevision);
$("catalog-close").onclick=$("catalog-cancel").onclick=()=>closeDialog($("catalog-dialog"));
$("history-close").onclick=()=>closeDialog($("history-dialog"));
$("history-filter").onchange=()=>{historySig="";renderHistory();};
$("undo").onclick=()=>{if(undo)change(undo.changes,undo.account,state.desired,true);};
$("restore").onclick=async()=>{if(busy||!confirm("恢复上一次已确认的配置？未生效的修改将被覆盖。"))return;busy=true;render();try{await api("/config/restore",{revision:state.desired});say("已恢复配置，等待生效");}catch(e){say(e.message,true);}finally{busy=false;refresh();}};
poll(refresh);
})();