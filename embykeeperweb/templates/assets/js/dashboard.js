"use strict";
(() => {
const {$,el,api,toast,button,poll,closeDialog,status,prefix}=EK;
const meta={
  checkiner:{name:"Telegram 签到",desc:"管理签到站点和计划，支持热更新。"},
  emby:{name:"Emby 保活",desc:"管理媒体账号及播放保活计划，支持热更新。"},
  subsonic:{name:"Subsonic 保活",desc:"管理音乐服务器账号及保活计划。"},
  monitor:{name:"群组监控",desc:"按 Telegram 账号设置群组监控功能。"},
  messager:{name:"自动水群",desc:"管理已配置的自动消息任务。"},
  registrar:{name:"自动注册",desc:"管理原有注册器及注册站点。"},
  notifier:{name:"消息通知",desc:"配置 Telegram / Apprise 通知方式，支持热更新。"}
};
const statuses={updating:["正在应用配置","wait"],active:["任务活动中","good"],idle:["任务空闲 / 已结束",""],stopped:["任务已停止","bad"],error:["任务异常","bad"],not_loaded:["启动参数未加载",""],disabled:["未启用",""],unavailable:["初始化未成功","bad"]};
let state={},busy=false,selected=null,edit=null,gridSig="",rowsSig="",refreshing=false,restartInstance=null,restartAt=0,awaitRevision=null;
const enabledRows=key=>key==="emby"||key==="subsonic"?(state.settings?.[key]||[]):(state.settings?.telegram||[]);
function configuredCount(key){
  if(key==="notifier")return state.settings?.notifier?.enabled?1:0;
  if(key==="emby"||key==="subsonic")return enabledRows(key).filter(r=>r.enabled).length;
  return enabledRows(key).filter(r=>r.enabled&&r.features[key]?.enabled).length;
}
function stateLabel(key){if(!state.online)return ["运行状态未确认","wait"];return statuses[state.modules?.[key]]||["未知","wait"];}
function settingsReady(){return !!(state.available&&state.settings&&state.desired&&!busy&&!state.config_error&&!restartInstance);}
function drawStatus(){
  const issue=state.config_error||state.error;
  if(state.connectionError)status(null,"连接中断",state.connectionError,"bad");
  else if(state.available===undefined)status(null,"正在读取运行状态","正在连接服务…","wait");
  else if(!state.available)status(null,"当前部署模式不支持可视化配置","仍可使用高级配置及运行日志。","wait");
  else if(restartInstance)status(null,"正在重启","等待新运行进程确认设置…","wait");
  else if(state.restart_required)status(null,"配置已保存，等待应用","部分设置需要重启运行进程。","wait");
  else if(issue)status(null,"配置异常",issue,"bad");
  else if(state.applied)status(null,"运行进程已确认当前配置","各模块的实际任务状态见下方；不代表每次业务操作均已成功。","good");
  else if(!state.online)status(null,state.process_running?"运行进程正在启动":"运行进程未连接","请检查运行日志，必要时重启。","wait");
  else status(null,"等待配置确认","正在同步运行状态。","wait");
  $("revision").textContent="保存版本 "+(state.desired||"—").slice(0,12)+" / 载入版本 "+(state.revision||"—").slice(0,12);
  $("unsupported").hidden=state.available!==false;
  $("restore").hidden=!state.restore_available||state.applied;
  $("restore").disabled=busy||!!restartInstance;
  $("restart").textContent=state.restart_required?"重启并应用":"重启运行进程";
  $("restart").disabled=!settingsReady()||!!(state.error&&!state.restart_required&&state.online);
}
function drawGrid(){
  const signature=JSON.stringify([state.online,state.modules,state.settings,selected,busy]);
  if(signature===gridSig)return;gridSig=signature;
  const grid=$("module-grid");
  const focused=grid.contains(document.activeElement)?document.activeElement.dataset.module:null;
  const groups=[
    {title:"签到",keys:["checkiner"]},
    {title:"媒体保活",keys:["emby","subsonic"]},
    {title:"Telegram 自动化",keys:["monitor","messager","registrar"]},
    {title:"通知",keys:["notifier"]},
  ];
  const fragment=document.createDocumentFragment();
  for(const group of groups){
    const section=el("section","module-group");
    section.append(el("h3","module-group-title",group.title));
    const list=el("div","module-list");
    for(const k of group.keys){
      const m=meta[k], c=el("article","module-card"+(selected===k?" is-selected":""));
      c.dataset.module=k;
      const info=el("div","module-info"),title=el("h2","",m.name);
      info.append(title,el("p","muted",m.desc));
      const [label,tone]=stateLabel(k);
      const facts=el("div","module-facts");
      const st=el("span","module-state "+tone,label);
      facts.append(st,el("span","muted module-count",state.settings?configuredCount(k)+(k==="notifier"?" 项已启用":" 个账号启用"):"配置未读取"));
      const actions=el("div","actions");
      if(k==="checkiner"){
        const link=el("a","btn small primary","管理站点");link.href=prefix+"/checkins";link.dataset.module=k;actions.append(link);
      }else{
        const b=button(selected===k?"正在管理":"管理设置",()=>{
          selected=k;rowsSig="";draw();
          $("module-panel").scrollIntoView({behavior:window.matchMedia("(prefers-reduced-motion: reduce)").matches?"instant":"smooth",block:"nearest"});
        },"btn small");
        b.dataset.module=k;b.disabled=!state.available||!state.settings;
        b.setAttribute("aria-expanded",String(selected===k));b.setAttribute("aria-controls","module-panel");
        actions.append(b);
      }
      c.append(info,facts,actions);list.append(c);
    }
    section.append(list);fragment.append(section);
  }
  grid.replaceChildren(fragment);
  if(focused)grid.querySelector('button[data-module="'+focused+'"],a[data-module="'+focused+'"]')?.focus({preventScroll:true});
}
function savedSite(result){
  if(result.changed){awaitRevision=result.revision;refresh();}
}
function configureSite(module,row){
  if(!settingsReady())return;
  SiteEditor.open({module,index:row?.index,revision:state.desired},row?.name||meta[module].name,savedSite);
}
function configureSiteList(module,row){
  if(!settingsReady())return;
  SiteEditor.openList({module,account:row.id,revision:state.desired},meta[module].name+" · "+row.name,savedSite);
}
function drawRows(){
  $("module-panel").hidden=!selected||!state.settings;
  if($("module-panel").hidden)return;
  const m=meta[selected],data=selected==="notifier"?state.settings.notifier:enabledRows(selected);
  const sig=JSON.stringify([selected,data,state.desired,busy,!!restartInstance,state.available]);
  if(sig===rowsSig)return;rowsSig=sig;
  $("module-title").textContent=m.name;$("module-description").textContent=m.desc;
  $("module-note").textContent=["emby","notifier"].includes(selected)?"保存后自动应用，无需重启运行进程。":"此服务的设置保存后需重启运行进程。";
   const media=["emby","subsonic"].includes(selected);
  $("add-media").hidden=!media;$("add-media").disabled=!settingsReady();
  const container=$("module-rows");container.replaceChildren();
  if(selected==="notifier"){
    const row=el("div","settings-row"),left=el("div"),actions=el("div","actions");
    left.append(el("h3","",data.enabled?"通知已启用":"通知已停用"),el("p","muted",data.method==="apprise"?"Apprise · "+(data.has_apprise_uri?"已配置地址":"未配置地址"):"Telegram · "+(data.immediately?"即时通知":"汇总通知")));
    const b=button("编辑",()=>configureSite("notifier",data),"btn small");b.disabled=!settingsReady();actions.append(b);row.append(left,actions);container.append(row);return;
  }
  for(const r of data){
    const feature=media?r:r.features[selected];
    const row=el("div","settings-row"),left=el("div"),actions=el("div","actions");
    const enabled=!!feature?.enabled;
    let desc=enabled?"已启用":"已停用";
    if(!media&&!r.enabled)desc+=" · Telegram 账号已禁用";
    if(media)desc+=" · "+(r.interval_days||r.default_interval_days||"默认间隔")+" 天 · "+(r.time_range||r.default_time_range||"默认时间");
    else desc+=" · "+(feature?.sites?.length?feature.sites.join(", "):feature?.inherited?.length?"继承："+feature.inherited.join(", "):"使用原有默认站点规则");
    left.append(el("h3","",r.name),el("p","muted",desc));
    const b=button(media?"编辑":"账号设置",()=>media?configureSite(selected,r):openEditor(selected,r),"btn small");b.disabled=!settingsReady();actions.append(b);
    if(!media){
      const sites=button("站点配置",()=>configureSiteList(selected,r),"btn small");
      sites.disabled=!settingsReady();actions.append(sites);
    }
    if(media){
      const remove=button("移除",()=>removeMedia(selected,r),"btn small danger");remove.disabled=!settingsReady();actions.append(remove);
    }
    row.append(left,actions);container.append(row);
  }
  if(!data.length)container.append(el("p","empty",media?"尚无媒体账号，请点击添加账号。":"尚无 Telegram 账号，请先在高级配置中添加。"));
}
function draw(){drawStatus();drawGrid();drawRows();}
function field(label,id,value="",placeholder="",type="text"){
  const wrap=el("label","field"),t=el("span","",label),input=el("input","input");input.id=id;input.type=type;input.value=value??"";input.placeholder=placeholder;wrap.append(t,input);return {wrap,input};
}
function checkbox(label,id,checked){
  const wrap=el("label","check-field"),c=el("input");c.type="checkbox";c.id=id;c.checked=!!checked;wrap.append(c,el("span","",label));return wrap;
}
function selector(label,id,options,current){
  const wrap=el("label","field"),s=el("select");s.id=id;
  for(const [val,text] of options){const o=el("option","",text);o.value=val;s.append(o);}
  s.value=String(current??"");wrap.append(el("span","",label),s);return wrap;
}
function openEditor(module,r,adding=false){
  if(!settingsReady())return;
  edit={module,row:r,adding,revision:state.desired};const fields=$("edit-fields");fields.replaceChildren();
  $("edit-title").textContent=adding?"添加 "+meta[module].name+" 账号":"编辑 "+meta[module].name;
  $("edit-subtitle").textContent=r?.name||"";
  $("edit-hint").textContent=["emby","notifier"].includes(module)?"保存后自动应用，无需重启。":"修改将在保存后等待重启，原运行进程不会自动重启。";
  if(adding){
    const url=field("服务器地址","media-url","","https://example.com");url.input.required=true;
    const username=field("用户名","media-user");username.input.required=true;username.input.autocomplete="off";
    const pass=field("密码","media-password","","","password");pass.input.required=true;pass.input.autocomplete="new-password";
    fields.append(field("显示名称（可选）","media-name").wrap,url.wrap,username.wrap,pass.wrap);
  }else fields.append(checkbox("启用此功能","edit-enabled",module==="notifier"?r.enabled:module==="emby"||module==="subsonic"?r.enabled:r.features[module].enabled));
  if(module==="emby"||module==="subsonic"){
    const grid=el("div","form-two");
    grid.append(field("保活间隔（天）","edit-interval",r?.interval_days||"",r?.default_interval_days||"留空使用全局设置").wrap,
      field("执行时间","edit-time",r?.time_range||"",r?.default_time_range||"留空使用全局设置").wrap);
    fields.append(grid);$("edit-hint").textContent+=" 间隔支持 1 或 <7,12>；时间支持 12:00 或 <11:00,23:00>。其他参数可在站点编辑器中修改。";
  }else if(module==="notifier"){
    fields.append(selector("通知方式","notify-method",[["telegram","Telegram"],["apprise","Apprise"]],r.method||"telegram"));
    const accountOptions=[["","保持现有配置"],...(state.settings.telegram||[]).map((a,i)=>[String(i+1),a.name])];
    fields.append(selector("Telegram 通知账号","notify-account",accountOptions,r.account||""),checkbox("即时发送日志","notify-immediate",r.immediately));
    const uri=field("Apprise URI","notify-uri","",r.has_apprise_uri?"已配置，留空不修改":"请输入通知地址","password");uri.input.autocomplete="new-password";fields.append(uri.wrap);
    $("edit-hint").textContent+=" 通知地址不会回显；发送能力需在实际账号上验证。";
  }else{
    const box=el("label","field"),t=el("textarea");t.id="edit-sites";t.value=(r.features[module].sites||[]).join("\n");
    t.placeholder="留空继承全局或默认站点，每行一个站点代码";box.append(el("span","","站点列表"),t);fields.append(box);
    $("edit-hint").textContent+=" 站点选择规则沿用原有配置语法，单个站点参数请使用「站点配置」。";
  }
  $("edit-dialog").showModal();
}
async function saveEditor(e){
  e.preventDefault();if(!edit||busy)return;
  if(edit.revision!==state.desired){toast("配置已发生变化，请关闭并重新打开编辑",true);return;}
  const m=edit.module,adding=edit.adding;
  const body={module:m,revision:edit.revision};
  let path="/modules/change";
  if(adding){
    path="/modules/media";Object.assign(body,{operation:"add",name:$("media-name").value.trim(),url:$("media-url").value.trim(),username:$("media-user").value,password:$("media-password").value});
  }else{
    body.enabled=$("edit-enabled").checked;
    if(m!=="notifier")body.index=edit.row.index;
  }
  if(["emby","subsonic"].includes(m)){body.interval_days=$("edit-interval").value.trim();body.time_range=$("edit-time").value.trim();}
  else if(m==="notifier"){
    body.method=$("notify-method").value;body.immediately=$("notify-immediate").checked;
    if(body.method==="telegram"&&$("notify-account").value)body.account=Number($("notify-account").value);
    if(body.method==="apprise"&&$("notify-uri").value.trim())body.apprise_uri=$("notify-uri").value.trim();
  }else body.sites=$("edit-sites").value.trim().split(/[\s,，]+/).filter(Boolean);
  busy=true;$("edit-save").disabled=true;draw();
  try{const r=await api(path,body);awaitRevision=r.revision;closeDialog($("edit-dialog"));toast("配置已保存，请按提示应用");}
  catch(err){toast(err.message,true);}
  finally{busy=false;$("edit-save").disabled=false;refresh();}
}
async function removeMedia(module,row){
  if(!settingsReady()||!confirm("移除 "+row.name+" 的账号配置？"+(module==="emby"?"保存后自动应用。":"保存后需要重启应用。")))return;
  busy=true;draw();
  try{const r=await api("/modules/media",{module,operation:"remove",index:row.index,revision:state.desired});awaitRevision=r.revision;toast("账号配置已移除，请按提示应用");}
  catch(e){toast(e.message,true);}finally{busy=false;refresh();}
}
async function refresh(){
  if(refreshing)return;refreshing=true;
  try{
    state=await api("/modules/status");
    if(restartInstance&&state.instance===restartInstance&&state.online){
      if(state.applied){restartInstance=null;toast("新运行进程已确认配置");}
      else if(state.error&&!state.restart_required){restartInstance=null;toast(state.error,true);}
    }
    if(restartInstance&&((!state.process_running&&!state.online)||Date.now()-restartAt>60000)){restartInstance=null;toast("未收到新进程确认，请查看运行日志",true);}
    if(awaitRevision&&state.desired===awaitRevision&&(state.restart_required||state.applied||state.error)){
      awaitRevision=null;if(state.applied)toast("配置已生效");
    }
    draw();
  }catch(e){state={...state,online:false,applied:false,connectionError:e.message};draw();}
  finally{refreshing=false;}
}
$("edit-form").addEventListener("submit",saveEditor);
$("edit-close").onclick=$("edit-cancel").onclick=()=>closeDialog($("edit-dialog"));
$("edit-dialog").addEventListener("close",()=>{$("edit-fields").replaceChildren();edit=null;});
$("add-media").onclick=()=>openEditor(selected,null,true);
$("close-module").onclick=()=>{
  const previous=selected;selected=null;rowsSig="";gridSig="";draw();
  $("module-grid").querySelector('button[data-module="'+previous+'"]')?.focus({preventScroll:true});
};
$("restore").onclick=async()=>{if(busy||!confirm("恢复上次运行进程已确认的配置？未生效的修改将被覆盖。"))return;busy=true;draw();try{const r=await api("/config/restore",{revision:state.desired});awaitRevision=r.revision;toast("已恢复配置，等待运行进程确认");}catch(e){toast(e.message,true);}finally{busy=false;refresh();}};
$("restart").onclick=async()=>{if(busy||!confirm("将重启 Embykeeper 运行进程，正在执行的任务可能中断。确认继续？"))return;busy=true;draw();try{const r=await api("/modules/restart",{revision:state.desired,confirmed:true});restartInstance=r.instance;restartAt=Date.now();toast("重启请求已执行，等待配置确认");}catch(e){toast(e.message,true);}finally{busy=false;refresh();}};
poll(refresh);
})();