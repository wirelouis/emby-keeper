"use strict";
(() => {
const {$,toast,status,prefix,closeDialog}=EK;
const input=$("toml-editor"), dialog=$("save-dialog");
let editor=null, revision=null, original="", ready=false, busy=false, generation=0, awaiting=false;
if (window.CodeMirror && CodeMirror.fromTextArea) {
  editor=CodeMirror.fromTextArea(input,{
    mode:"toml",lineNumbers:true,lineWrapping:false,indentUnit:2,tabSize:2,
    indentWithTabs:false,readOnly:true,inputStyle:"textarea",
  });
  editor.getInputField().setAttribute("aria-label","TOML 配置编辑器");
  editor.on("change",onEdit);
} else input.addEventListener("input",onEdit);
const value=()=>editor?editor.getValue():input.value;
const setValue=text=>{if(editor)editor.setValue(text);else input.value=text;};
const dirty=()=>ready&&value()!==original;
const tell=(title,detail,tone="")=>status(null,title,detail,tone);
function onEdit(){
  if(!busy&&ready){
    if(awaiting){generation++;awaiting=false;}
    tell(dirty()?"有未保存的修改":"配置与已保存版本一致",dirty()?"保存后才会更新运行配置。":"如需确认运行状态，请查看概览。",dirty()?"wait":"good");
  }
  draw();
}
function draw(){
  const text=value();
  $("editor-meta").textContent=text.split("\n").length+" 行 · TOML";
  $("dirty-indicator").hidden=!dirty();
  $("save-btn").disabled=!ready||busy||!dirty();
  $("reload-btn").disabled=busy;
  $("example-btn").disabled=!ready||busy;
  if(editor)editor.setOption("readOnly",busy||!ready);else input.disabled=busy||!ready;
}
async function request(path,body){
  const ctrl=new AbortController(),timer=setTimeout(()=>ctrl.abort(),35000);
  try{
    const opts={cache:"no-store",signal:ctrl.signal};
    if(body!==undefined)Object.assign(opts,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
    const response=await fetch(prefix+path,opts);
    if(response.redirected||response.status===401)throw new Error("登录已失效，请重新登录");
    const type=response.headers.get("content-type")||"";
    const data=type.includes("application/json")?await response.json():await response.text();
    return {response,data};
  }catch(err){
    if(err.name==="AbortError")throw new Error("连接超时，请重试");
    throw err;
  }finally{clearTimeout(timer);}
}
function discard(){
  return !dirty()||confirm("当前有未保存的修改，确定放弃？");
}
async function load(first=false){
  if(busy||(!first&&!discard()))return;
  generation++;awaiting=false;busy=true;draw();
  tell("正在读取配置","从服务器加载当前保存的配置。","wait");
  try{
    const {response,data}=await request("/config/current");
    if(response.ok&&typeof data==="string"){
      revision=response.headers.get("X-Config-Revision");
      original=data;ready=true;setValue(data);
      tell("配置已加载","修改后点击「保存配置」应用。","good");
    }else if((response.status===404||response.status===400)&&document.documentElement.dataset.local!=="true"){
      revision=null;original="";ready=true;setValue("");
      tell("尚无有效配置","可加载示例配置后再填写账号信息。","wait");
    }else throw new Error("无法读取当前配置，请重新加载");
  }catch(err){tell("读取失败",err.message,"bad");toast(err.message,true);}
  finally{busy=false;draw();if(editor)editor.refresh();}
}
async function example(){
  if(busy||!ready)return;
  if((dirty()||value().trim())&&!confirm("加载示例会替换编辑区内容，不会直接保存。确定继续？"))return;
  generation++;awaiting=false;busy=true;draw();
  try{
    const {response,data}=await request("/config/example");
    if(!response.ok||typeof data!=="string")throw new Error("无法加载示例配置");
    setValue(data);
    tell("示例已加载","请填写实际配置，确认后再保存。","wait");
  }catch(err){tell("加载失败",err.message,"bad");toast(err.message,true);}
  finally{busy=false;draw();}
}
async function confirmRevision(expected,token){
  awaiting=true;
  for(let i=0;i<12;i++){
    await new Promise(resolve=>setTimeout(resolve,1000));
    if(token!==generation)return;
    try{
      const {response,data}=await request("/modules/status");
      if(token!==generation)return;
      if(!response.ok)break;
      if(data.desired!==expected){
        tell("配置已被修改","其他页面或会话保存了新配置，请重新加载。","wait");awaiting=false;return;
      }
      if(data.applied){
        tell("配置已生效","运行进程已确认当前保存的配置。","good");toast("配置已生效");awaiting=false;return;
      }
      if(data.requested===expected&&data.restart_required){
        tell("配置已保存，等待重启","请前往概览页，确认重启运行进程后应用。","wait");awaiting=false;return;
      }
      if(data.requested===expected&&data.error){
        tell("配置未生效",data.error,"bad");awaiting=false;return;
      }
    }catch(_){break;}
  }
  if(token===generation){awaiting=false;tell("配置已保存","尚未收到运行进程确认，请在概览页查看。","wait");}
}
async function save(){
  if(busy||!ready||!dirty())return;
  const draft=value(),token=++generation;awaiting=false;busy=true;draw();
  tell("正在保存配置","正在校验 TOML 格式。","wait");
  try{
    const {response,data}=await request("/config/save",{config:draft,revision});
    if(!response.ok){
      if(response.status===409)throw new Error("配置已被其他操作修改，请重新加载后再保存");
      throw new Error(data?.error||"配置格式或字段无效");
    }
    original=draft;
    if(data&&data.saved){
      revision=data.revision;
      tell("配置已保存","正在等待运行进程确认…","wait");
      confirmRevision(revision,token);
    }else{
      tell("配置已保存","托管模式可能需要重启或更新环境变量。","good");
      const encoded=typeof data==="string"&&data.length>0?data:"";
      $("cloud-description").textContent=encoded?
        "已保存到当前 Web 会话。请同步更新部署环境变量，确保配置持久化。":
        "已写入托管配置。请在运行日志中确认是否需要重启或登录账号。";
      $("cloud-export").hidden=!encoded;
      $("cloud-value").value=encoded;
      dialog.showModal();
    }
  }catch(err){tell("保存失败",err.message,"bad");toast(err.message,true);}
  finally{busy=false;draw();}
}
$("save-btn").onclick=save;
$("reload-btn").onclick=()=>load();
$("example-btn").onclick=example;
$("save-close").onclick=$("save-done").onclick=()=>closeDialog(dialog);
dialog.addEventListener("close",()=>{$("cloud-value").value="";});
$("copy-config").onclick=async()=>{
  const text=$("cloud-value").value;
  try{
    if(!navigator.clipboard)throw Error("clipboard unavailable");
    await navigator.clipboard.writeText(text);toast("已复制 EK_CONFIG");
  }catch(_){$("cloud-value").focus();$("cloud-value").select();toast("请手动复制选中的配置");}
};
window.addEventListener("beforeunload",e=>{if(dirty()){e.preventDefault();e.returnValue="";}});
document.addEventListener("keydown",e=>{if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==="s"){e.preventDefault();save();}});
load(true);
})();
