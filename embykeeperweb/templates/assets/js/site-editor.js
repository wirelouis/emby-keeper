"use strict";
(() => {
  const {$,el,api,toast,button,closeDialog}=EK;
  let active=null, list=null, serial=0, loadingList=false;
  const dialog=$("site-editor-dialog"), listDialog=$("service-sites-dialog");
  function setError(message) {
    $("site-editor-error").textContent=message||"";
    $("site-editor-error").hidden=!message;
  }
  function showField(f) {
    const wrap=el("label","field"),label=el("span","",f.label),control=f.kind==="bool"?el("select"):el("input","input");
    control.id="site-field-"+f.key;control.dataset.key=f.key;
    if(f.kind==="bool"){
      for(const [value,name] of [["","使用默认值"],["true",f.key==="enabled"?"启用":"是"],["false",f.key==="enabled"?"停用":"否"]]){
        const o=el("option","",name);o.value=value;control.append(o);
      }
    }else{
      control.type=f.kind==="secret"?"password":f.kind==="int"?"number":"text";
      control.autocomplete=f.kind==="secret"?"new-password":"off";
      control.spellcheck=false;control.placeholder=active?.target.module==="checkiner_global"||f.kind==="bot"?"":(f.hint||"");
      if(f.kind==="int")control.step="1";
    }
    control.value=f.value;
    wrap.append(label,control);
    if(f.kind==="secret"&&f.present)wrap.append(el("span","hint","已设置，留空保留"));
    else if(f.hint&&(["bool","bot"].includes(f.kind)||active?.target.module==="checkiner_global"))wrap.append(el("span","hint",f.hint));
    return wrap;
  }
  function dirty(){
    if(!active?.view)return false;
    return active.view.fields.some(f=>$("site-field-"+f.key).value!==f.value)||$("site-editor-extra").value!==active.view.extra;
  }
  function requestClose(){
    if(active?.saving)return;
    if(dirty()&&!confirm("放弃未保存的修改？"))return;
    closeDialog(dialog);
  }
  function updateSave(){ $("site-editor-save").disabled=!active?.view||active.saving||!dirty(); }
  async function open(target,title,onSaved){
    if(dialog.open||!target.revision)return;
    const id=++serial;
    active={id,target:{...target},onSaved,view:null,saving:false};
    $("site-editor-title").textContent=["checkiner_global","notifier"].includes(target.module)?title:title+"设置";
    $("site-editor-path").textContent="";$("site-editor-path").closest("details").open=false;
    $("site-editor-fields").replaceChildren();
    $("site-editor-extra").value="";
    $("site-extra-details").hidden=true;
    $("site-extra-details").open=false;
    $("site-editor-hint").hidden=true;
    $("site-editor-message").textContent="正在加载设置…";
    $("site-editor-save").disabled=true;
    setError("");
    dialog.showModal();
    try{
      const view=await api("/sites/editor",target);
      if(active?.id!==id||!dialog.open)return;
      active.view=view;active.target.revision=view.revision;
      $("site-editor-path").textContent=view.path;
      const shared=view.scope==="shared"&&["checkiner","monitor","messager","registrar"].includes(target.module);
      $("site-editor-message").textContent=target.module==="checkiner_global"?"适用于未单独设置的签到任务。账号和站点的单独设置优先。":shared?"站点共用设置，适用于使用该站点的账号。":target.module==="notifier"?"通知设置":"仅修改当前账号。";
      $("site-editor-fields").append(...view.fields.map(showField));
      $("site-editor-extra").value=view.extra;
      $("site-extra-details").hidden=view.allow_extra===false;
      $("site-extra-details").open=!view.fields.length;
      $("site-editor-hint").hidden=false;
      $("site-editor-hint").textContent=target.module==="checkiner_global"?"保存后自动生效。留空恢复程序默认值。":target.module==="checkiner"?"保存后自动生效。机器人用户名留空使用原机器人；时间和间隔留空使用默认值。":["emby","notifier"].includes(target.module)?"保存后自动生效，无需重启。可选参数留空使用默认值。":"保存后需重启服务。可选参数留空使用默认值。";
      updateSave();
    }catch(e){
      if(active?.id===id){$("site-editor-message").textContent="读取失败";setError(e.message);}
    }
  }
  $("site-editor-form").addEventListener("input",updateSave);
  $("site-editor-form").addEventListener("change",updateSave);
  $("site-editor-close").onclick=$("site-editor-cancel").onclick=requestClose;
  dialog.addEventListener("cancel",e=>{e.preventDefault();requestClose();});
  dialog.addEventListener("close",()=>{
    serial++;active=null;$("site-editor-fields").replaceChildren();$("site-editor-extra").value="";setError("");
  });
  $("site-editor-form").onsubmit=async e=>{
    e.preventDefault();
    if(!active?.view||active.saving||!dirty())return;
    const session=active,body={...session.target,updates:{}};
    for(const f of session.view.fields){
      const value=$("site-field-"+f.key).value;
      if(value!==f.value)body.updates[f.key]=value;
    }
    if($("site-editor-extra").value!==session.view.extra)body.extra=$("site-editor-extra").value;
    session.saving=true;updateSave();setError("");
    $("site-editor-cancel").disabled=$("site-editor-close").disabled=true;
    try{
      const result=await api("/sites/save",body);
      if(active?.id!==session.id)return;
      closeDialog(dialog);
      toast(result.changed?"已保存设置":"没有修改");
      if(session.onSaved)session.onSaved(result,session.target);
    }catch(e){if(active?.id===session.id)setError(e.message);}
    finally{
      if(active?.id===session.id){active.saving=false;updateSave();}
      $("site-editor-cancel").disabled=$("site-editor-close").disabled=false;
    }
  };
  function renderList(){
    if(!list?.view)return;
    const q=$("service-sites-search").value.trim().toLowerCase(), all=$("service-sites-all").checked;
    const configured=new Set(list.view.configured);
    const rows=list.view.sites.filter(r=>(all||r.selected!==false||configured.has(r.site))&&(r.site+" "+r.name).toLowerCase().includes(q));
    $("service-sites-list").replaceChildren();
    for(const r of rows){
      const item=el("div","catalog-row"),info=el("div","site-list-info");
      info.append(el("strong","",r.name),el("span","muted",(r.name===r.site?"":r.site+" · ")+(r.selected===true?"已选中":r.selected===false?"未选中":"状态未知")+(configured.has(r.site)?" · 已配置":"")));
      const b=button("编辑",()=>open({...list.target,site:r.site,revision:list.view.revision},r.name,(result,target)=>{
        const saved=list?.onSaved;
        if(list&&result.changed){list.target.revision=result.revision;list.view.revision=result.revision;loadList();}
        if(saved)saved(result,target);
      }),"btn small");
      b.setAttribute("aria-label","编辑 "+r.site);
      item.append(info,b);$("service-sites-list").append(item);
    }
    if(!rows.length)$("service-sites-list").append(el("p","empty","没有符合条件的站点，可勾选「显示全部站点」。"));
  }
  async function loadList(){
    if(!list||loadingList)return;
    loadingList=true;const session=list;
    $("service-sites-message").textContent="正在加载站点…";$("service-sites-list").replaceChildren();
    try{
      const view=await api("/sites/catalog",session.target);
      if(list!==session||!listDialog.open)return;
      list.view=view;
      $("service-sites-message").textContent=(view.warning?view.warning+" · ":"")+(view.scope==="account"?"当前账号设置":"站点共用设置")+(view.sites.length?" · "+view.sites.length+" 个站点":"");
      if(!view.sites.some(r=>r.selected||view.configured.includes(r.site)))$("service-sites-all").checked=true;
      renderList();
    }catch(e){if(list===session)$("service-sites-message").textContent=e.message;}
    finally{loadingList=false;}
  }
  function openList(target,title,onSaved){
    if(listDialog.open||loadingList)return;
    list={target:{...target},onSaved,view:null};$("service-sites-title").textContent=title;
    $("service-sites-subtitle").textContent="点击站点旁的「编辑」修改设置。";
    $("service-sites-search").value="";$("service-sites-all").checked=false;
    listDialog.showModal();loadList();
  }
  $("service-sites-search").oninput=renderList;$("service-sites-all").onchange=renderList;
  $("service-sites-close").onclick=$("service-sites-done").onclick=()=>closeDialog(listDialog);
  listDialog.addEventListener("close",()=>{list=null;$("service-sites-list").replaceChildren();});
  window.SiteEditor={open,openList};
})();
