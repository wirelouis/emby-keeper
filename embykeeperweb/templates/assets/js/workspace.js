"use strict";
window.EK = (() => {
  const prefix = document.documentElement.dataset.prefix || "";
  const $ = id => document.getElementById(id);
  let toastTimer;
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text !== undefined) node.textContent = String(text);
    return node;
  };
  async function api(path, body) {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 35000);
    try {
      const opts = {cache:"no-store",signal:ctrl.signal};
      if (body !== undefined) Object.assign(opts,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
      const res = await fetch(prefix+path,opts);
      if (res.redirected || res.status === 401) throw new Error("登录已过期，请重新登录");
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "操作失败");
      return data;
    } catch(e) {
      if(e.name === "AbortError") throw new Error("连接超时，请检查网络后重试");
      throw e;
    } finally {clearTimeout(timer);}
  }
  function toast(message, bad=false) {
    const node=$("toast");node.textContent=message;node.classList.toggle("bad",bad);node.hidden=false;
    clearTimeout(toastTimer);toastTimer=setTimeout(()=>{node.hidden=true;},5000);
  }
  function button(text, callback, cls="btn", title) {
    const b=el("button",cls,text);b.type="button";b.addEventListener("click",callback);
    if(title)b.title=title;return b;
  }
  function poll(refresh, ms=2000) {
    let timer, active=false;
    async function run() {
      clearTimeout(timer);
      if(active)return;
      active=true;
      try {await refresh();} finally {active=false;timer=setTimeout(run,document.hidden?8000:ms);}
    }
    document.addEventListener("visibilitychange",()=>{if(!document.hidden)run();});
    run();return run;
  }
  const fmt = (v, today) => !v?"—":v.slice(0,10)===today?"今天 "+v.slice(11,16):v.replace("T"," ").slice(0,16);
  function closeDialog(dialog) {if(dialog.open)dialog.close();}
  function status(dot,title,description,tone) {
    const indicator=$("status-dot"),heading=$("status-title"),detail=$("status-detail");
    if(indicator.className!=="dot "+tone)indicator.className="dot "+tone;
    if(heading.textContent!==title)heading.textContent=title;
    if(detail.textContent!==description)detail.textContent=description;
    const surface=indicator.closest(".statusbar");if(surface)surface.dataset.tone=tone;
  }
  return {$,el,api,toast,button,poll,fmt,closeDialog,status,prefix};
})();