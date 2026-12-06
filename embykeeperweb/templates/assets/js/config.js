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
    tell(dirty()?"未保存":"配置已保存",dirty()?"点击「保存」提交修改。":"前往概览查看生效状态。",dirty()?"wait":"good");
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
    if(response.redirected||response.status===401)throw new Error("登录已过期，请重新登录");
    const type=response.headers.get("content-type")||"";
    const data=type.includes("application/json")?await response.json():await response.text();
    return {response,data};
  }catch(err){
    if(err.name==="AbortError")throw new Error("连接超时，请重试");
    throw err;
  }finally{clearTimeout(timer);}
}
function discard(){
  return !dirty()||confirm("当前未保存，确定放弃？");
}
async function load(first=false){
  if(busy||(!first&&!discard()))return;
  generation++;awaiting=false;busy=true;draw();
  tell("正在加载配置","正在读取 config.toml…","wait");
  try{
    const {response,data}=await request("/config/current");
    if(response.ok&&typeof data==="string"){
      revision=response.headers.get("X-Config-Revision");
      original=data;ready=true;setValue(data);
      tell("配置已加载","修改后点击「保存」。","good");
    }else if((response.status===404||response.status===400)&&document.documentElement.dataset.local!=="true"){
      revision=null;original="";ready=true;setValue("");
      tell("还没有有效配置","点击「加载示例」，填写账号信息后保存。","wait");
    }else throw new Error("无法读取配置，请重试");
  }catch(err){tell("读取失败",err.message,"bad");toast(err.message,true);}
  finally{busy=false;draw();if(editor)editor.refresh();}
}
async function example(){
  if(busy||!ready)return;
  if((dirty()||value().trim())&&!confirm("加载示例将覆盖编辑区内容，但不会保存。确定继续？"))return;
  generation++;awaiting=false;busy=true;draw();
  try{
    const {response,data}=await request("/config/example");
    if(!response.ok||typeof data!=="string")throw new Error("无法加载示例配置");
    setValue(data);
    tell("示例已加载","填写实际账号和参数后保存。","wait");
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
        tell("配置已被修改","配置已在其他页面更新，请重新读取。","wait");awaiting=false;return;
      }
      if(data.applied){
        tell("配置已生效","已加载最新设置。","good");toast("配置已生效");awaiting=false;return;
      }
      if(data.requested===expected&&data.restart_required){
        tell("已保存，待重启","前往概览，点击「重启服务」。","wait");awaiting=false;return;
      }
      if(data.requested===expected&&data.error){
        tell("配置未生效",data.error,"bad");awaiting=false;return;
      }
    }catch(_){break;}
  }
  if(token===generation){awaiting=false;tell("配置已保存","暂未确认生效，请前往概览查看。","wait");}
}
async function save(){
  if(busy||!ready||!dirty())return;
  const draft=value(),token=++generation;awaiting=false;busy=true;draw();
  tell("正在保存","正在检查配置格式…","wait");
  try{
    const {response,data}=await request("/config/save",{config:draft,revision});
    if(!response.ok){
      if(response.status===409)throw new Error("配置已更新，请重新读取后再保存");
      throw new Error(data?.error||"配置有误，请检查参数和格式");
    }
    original=draft;
    if(data&&data.saved){
      revision=data.revision;
      tell("配置已保存","正在应用配置…","wait");
      confirmRevision(revision,token);
    }else{
      tell("配置已保存","托管部署可能需要更新环境变量或重启。","good");
      const encoded=typeof data==="string"&&data.length>0?data:"";
      $("cloud-description").textContent=encoded?
        "已保存到当前会话。请更新部署环境变量，避免重建后丢失。":
        "已保存配置。请查看日志，确认是否需要重启或登录。";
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
  }catch(_){$("cloud-value").focus();$("cloud-value").select();toast("已选中配置，请手动复制");}
};
window.addEventListener("beforeunload",e=>{if(dirty()){e.preventDefault();e.returnValue="";}});
document.addEventListener("keydown",e=>{if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==="s"){e.preventDefault();save();}});
load(true);
})();
