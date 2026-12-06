"use strict";
(() => {
const {$,el,api,toast,button,poll,closeDialog,status,prefix}=EK;
const meta={
  checkiner:{name:"Telegram 签到",desc:"管理签到站点和时间。"},
  emby:{name:"Emby 保活",desc:"定时播放视频，保持账号活跃。"},
  subsonic:{name:"Subsonic 保活",desc:"定时播放音乐，保持账号活跃。"},
  monitor:{name:"群组监控",desc:"监控 Telegram 群组中的消息。"},
  messager:{name:"自动发消息",desc:"按计划发送 Telegram 群组消息。"},
  registrar:{name:"自动注册",desc:"自动完成站点注册。"},
  notifier:{name:"消息通知",desc:"通过 Telegram 或 Apprise 接收通知。"}
};
const statuses={updating:["正在应用配置","wait"],active:["已启动","good"],idle:["暂无任务",""],stopped:["已停止","bad"],error:["运行异常","bad"],not_loaded:["未启动",""],disabled:["未启用",""],unavailable:["启动失败","bad"]};
let state={},busy=false,selected=null,edit=null,gridSig="",rowsSig="",refreshing=false,restartInstance=null,restartAt=0,awaitRevision=null;
const enabledRows=key=>key==="emby"||key==="subsonic"?(state.settings?.[key]||[]):(state.settings?.telegram||[]);
function configuredCount(key){
  if(key==="notifier")return state.settings?.notifier?.enabled?1:0;
  if(key==="emby"||key==="subsonic")return enabledRows(key).filter(r=>r.enabled).length;
  return enabledRows(key).filter(r=>r.enabled&&r.features[key]?.enabled).length;
}
function stateLabel(key){if(!state.online)return ["状态未知","wait"];return statuses[state.modules?.[key]]||["未知","wait"];}
function settingsReady(){return !!(state.available&&state.settings&&state.desired&&!busy&&!state.config_error&&!restartInstance);}
function drawStatus(){
  const issue=state.config_error||state.error;
  if(state.connectionError)status(null,"连接中断",state.connectionError,"bad");
  else if(state.available===undefined)status(null,"正在连接","正在获取服务状态…","wait");
  else if(!state.available)status(null,"不支持可视化设置","请使用高级配置修改设置。","wait");
  else if(restartInstance)status(null,"正在重启","正在重新启动服务…","wait");
  else if(state.restart_required)status(null,"已保存，待重启","点击「重启服务」使设置生效。","wait");
  else if(issue)status(null,"配置未生效",issue,"bad");
  else if(state.applied)status(null,"配置已生效","已加载最新设置。各服务状态见下方。","good");
  else if(!state.online)status(null,state.process_running?"正在启动":"服务未连接","请查看运行日志。","wait");
  else status(null,"正在应用配置","正在加载最新设置…","wait");
  $("revision").textContent="已保存："+(state.desired||"—").slice(0,12)+" · 已生效："+(state.revision||"—").slice(0,12);
  $("unsupported").hidden=state.available!==false;
  $("restore").hidden=!state.restore_available||state.applied;
  $("restore").disabled=busy||!!restartInstance;
  $("restart").textContent="重启服务";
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
      facts.append(st,el("span","muted module-count",state.settings?(k==="notifier"?(configuredCount(k)?"已启用":"未启用"):configuredCount(k)+" 个账号已启用"):"正在加载"));
      const actions=el("div","actions");
      if(k==="checkiner"){
        const link=el("a","btn small primary","管理站点");link.href=prefix+"/checkins";link.dataset.module=k;actions.append(link);
      }else{
        const b=button(selected===k?"收起":"设置",()=>{
          selected=selected===k?null:k;rowsSig="";draw();
          if(selected)$("module-panel").scrollIntoView({behavior:window.matchMedia("(prefers-reduced-motion: reduce)").matches?"instant":"smooth",block:"nearest"});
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
  $("module-note").textContent=["emby","notifier"].includes(selected)?"保存后自动应用，无需重启服务。":"此服务的设置保存后需重启服务。";
   const media=["emby","subsonic"].includes(selected);
  $("add-media").hidden=!media;$("add-media").disabled=!settingsReady();
  const container=$("module-rows");container.replaceChildren();
  if(selected==="notifier"){
    const row=el("div","settings-row"),left=el("div"),actions=el("div","actions");
    left.append(el("h3","",data.enabled?"通知已启用":"通知已停用"),el("p","muted",data.method==="apprise"?"Apprise · "+(data.has_apprise_uri?"已设置地址":"未设置地址"):"Telegram · "+(data.immediately?"即时通知":"汇总通知")));
    const b=button("编辑",()=>configureSite("notifier",data),"btn small");b.disabled=!settingsReady();actions.append(b);row.append(left,actions);container.append(row);return;
  }
  for(const r of data){
    const feature=media?r:r.features[selected];
    const row=el("div","settings-row"),left=el("div"),actions=el("div","actions");
    const enabled=!!feature?.enabled;
    let desc=enabled?"已启用":"已停用";
    if(!media&&!r.enabled)desc+=" · Telegram 账号已停用";
    if(media){const interval=r.interval_days||r.default_interval_days;desc+=" · "+(interval?interval+" 天":"默认间隔")+" · "+(r.time_range||r.default_time_range||"默认时间");}
    else desc+=" · "+(feature?.sites?.length?feature.sites.join(", "):feature?.inherited?.length?"继承："+feature.inherited.join(", "):"使用默认站点");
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
  if(!data.length)container.append(el("p","empty",media?"还没有账号，点击「添加账号」开始设置。":"请先在高级配置中添加 Telegram 账号。"));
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
  $("edit-title").textContent=adding?"添加 "+(module==="emby"?"Emby":"Subsonic")+" 账号":meta[module].name+"设置";
  $("edit-subtitle").textContent=r?.name||"";
  $("edit-hint").textContent=["emby","notifier"].includes(module)?"保存后自动生效，无需重启。":"保存后需重启服务。";
  if(adding){
    const url=field("服务器地址","media-url","","https://example.com");url.input.required=true;
    const username=field("用户名","media-user");username.input.required=true;username.input.autocomplete="off";
    const pass=field("密码","media-password","","","password");pass.input.required=true;pass.input.autocomplete="new-password";
    fields.append(field("显示名称（可选）","media-name").wrap,url.wrap,username.wrap,pass.wrap);
  }else fields.append(checkbox("启用服务","edit-enabled",module==="notifier"?r.enabled:module==="emby"||module==="subsonic"?r.enabled:r.features[module].enabled));
  if(module==="emby"||module==="subsonic"){
    const grid=el("div","form-two");
    grid.append(field("保活间隔（天）","edit-interval",r?.interval_days||"",r?.default_interval_days||"留空使用默认设置").wrap,
      field("保活时间","edit-time",r?.time_range||"",r?.default_time_range||"留空使用默认设置").wrap);
    fields.append(grid);$("edit-hint").textContent+=" 间隔可填 1 或 <7,12>；时间可填 12:00 或 <11:00,23:00>。添加后可编辑其他参数。";
  }else if(module==="notifier"){
    fields.append(selector("通知方式","notify-method",[["telegram","Telegram"],["apprise","Apprise"]],r.method||"telegram"));
    const accountOptions=[["","保持现有配置"],...(state.settings.telegram||[]).map((a,i)=>[String(i+1),a.name])];
    fields.append(selector("Telegram 通知账号","notify-account",accountOptions,r.account||""),checkbox("即时发送日志","notify-immediate",r.immediately));
    const uri=field("Apprise 通知地址","notify-uri","",r.has_apprise_uri?"已设置，留空保留":"请输入通知地址","password");uri.input.autocomplete="new-password";fields.append(uri.wrap);
    $("edit-hint").textContent+=" 已保存的通知地址不会显示。";
  }else{
    const box=el("label","field"),t=el("textarea");t.id="edit-sites";t.value=(r.features[module].sites||[]).join("\n");
    t.placeholder="每行一个站点代码，留空使用默认站点";box.append(el("span","","站点列表"),t);fields.append(box);
    $("edit-hint").textContent+=" 单个站点的参数可在「站点配置」中修改。";
  }
  $("edit-dialog").showModal();
}
async function saveEditor(e){
  e.preventDefault();if(!edit||busy)return;
  if(edit.revision!==state.desired){toast("配置已更新，请重新打开编辑窗口",true);return;}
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
  try{const r=await api(path,body);awaitRevision=r.revision;closeDialog($("edit-dialog"));toast("已保存设置");}
  catch(err){toast(err.message,true);}
  finally{busy=false;$("edit-save").disabled=false;refresh();}
}
async function removeMedia(module,row){
  if(!settingsReady()||!confirm("移除 "+row.name+" 的账号配置？"+(module==="emby"?"保存后自动生效。":"保存后需重启服务。")))return;
  busy=true;draw();
  try{const r=await api("/modules/media",{module,operation:"remove",index:row.index,revision:state.desired});awaitRevision=r.revision;toast("已移除账号");}
  catch(e){toast(e.message,true);}finally{busy=false;refresh();}
}
async function refresh(){
  if(refreshing)return;refreshing=true;
  try{
    state=await api("/modules/status");
    if(restartInstance&&state.instance===restartInstance&&state.online){
      if(state.applied){restartInstance=null;toast("服务已重启，配置已生效");}
      else if(state.error&&!state.restart_required){restartInstance=null;toast(state.error,true);}
    }
    if(restartInstance&&((!state.process_running&&!state.online)||Date.now()-restartAt>60000)){restartInstance=null;toast("未确认重启成功，请查看运行日志",true);}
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
$("restore").onclick=async()=>{if(busy||!confirm("恢复上次生效的配置？未生效的修改将丢失。"))return;busy=true;draw();try{const r=await api("/config/restore",{revision:state.desired});awaitRevision=r.revision;toast("已恢复配置，正在生效");}catch(e){toast(e.message,true);}finally{busy=false;refresh();}};
$("restart").onclick=async()=>{if(busy||!confirm("重启服务会中断正在执行的任务，确定重启？"))return;busy=true;draw();try{const r=await api("/modules/restart",{revision:state.desired,confirmed:true});restartInstance=r.instance;restartAt=Date.now();toast("重启请求已执行，正在应用配置");}catch(e){toast(e.message,true);}finally{busy=false;refresh();}};
poll(refresh);
})();