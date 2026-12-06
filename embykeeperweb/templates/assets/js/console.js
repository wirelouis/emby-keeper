"use strict";
(() => {
const {$,toast,status,api}=EK;
const isLocal=document.documentElement.dataset.local==="true";
const tell=(title,detail,tone="")=>status(null,title,detail,tone);
const fallback=message=>{
  $("terminal-error").hidden=false;$("terminal-error").textContent=message;
  $("terminal").hidden=true;
  tell("终端未加载",message,"bad");
};
if(!window.Terminal||!window.FitAddon||!window.io){
  fallback("终端组件加载失败，请检查网络或重新拉取完整 Docker 镜像。");return;
}
const term=new Terminal({
  cursorBlink:false,cursorStyle:"bar",fontSize:13,lineHeight:1.2,scrollback:10000,
  fontFamily:'ui-monospace, SFMono-Regular, Consolas, "Liberation Mono", "Noto Sans Mono CJK SC", "Microsoft YaHei", monospace',
  macOptionIsMeta:true,rightClickSelectsWord:false,
  theme:{background:"#192229",foreground:"#e5ecee",cursor:"#d4e8e0",cursorAccent:"#192229",
    selectionBackground:"#3e665c",black:"#34434b",red:"#ff9ca5",green:"#9ed5b3",yellow:"#ebca89",
    blue:"#91baf0",magenta:"#d2b4e8",cyan:"#93d7dc",white:"#e5ecee",
    brightBlack:"#a3afb7",brightRed:"#ffb0b7",brightGreen:"#b9e8c9",brightYellow:"#f9deaa",
    brightBlue:"#bed9ff",brightMagenta:"#e4c9f7",brightCyan:"#b7edf0",brightWhite:"#ffffff"}
});
const fit=new FitAddon.FitAddon();
term.loadAddon(fit);
let search=null;
if(window.SearchAddon){search=new SearchAddon.SearchAddon();term.loadAddon(search);}
term.open($("terminal"));fit.fit();
const socket=io("/pty",{autoConnect:false,reconnection:true,transports:["websocket","polling"]});
let connected=false,restarting=false,resizeTimer,connectEpoch=0;
function controls(){
  $("restart-btn").disabled=restarting||!connected;
  $("reconnect-btn").disabled=restarting;
  $("log-bottom").disabled=false;
  $("log-copy").disabled=!term.hasSelection();
  const canSearch=!!search&&!!$("log-search").value.trim();
  $("search-prev").disabled=!canSearch;$("search-next").disabled=!canSearch;
}
function resize(){
  clearTimeout(resizeTimer);
  resizeTimer=setTimeout(()=>{
    fit.fit();if(socket.connected)socket.emit("resize",{rows:term.rows,cols:term.cols});
  },80);
}
if(window.ResizeObserver)new ResizeObserver(resize).observe($("terminal"));
else window.addEventListener("resize",resize);
function find(backwards=false){
  const q=$("log-search").value.trim();if(!search||!q)return;
  const found=backwards?search.findPrevious(q):search.findNext(q);
  if(!found)toast("没有找到匹配日志");
}
$("search-prev").onclick=()=>find(true);
$("search-next").onclick=()=>find(false);
$("log-search").oninput=()=>{if(search&&typeof search.clearDecorations==="function")search.clearDecorations();controls();};
$("log-search").onkeydown=e=>{if(e.key==="Enter"){e.preventDefault();find(e.shiftKey);}};
$("log-bottom").onclick=()=>term.scrollToBottom();
async function copySelection(){
  const selected=term.getSelection();if(!selected)return;
  try{await navigator.clipboard.writeText(selected);toast("已复制选中日志");}
  catch(_){toast("无法使用剪贴板，请使用系统复制功能",true);}
}
$("log-copy").onclick=copySelection;
term.onSelectionChange(controls);
term.attachCustomKeyEventHandler(e=>{
  if(e.type!=="keydown"||!(e.ctrlKey||e.metaKey))return true;
  if(e.key.toLowerCase()==="c"&&term.hasSelection()){
    if(navigator.clipboard){copySelection();return false;}
    return true;
  }
  return true;
});
term.onData(data=>{if(connected&&socket.connected&&!restarting)socket.emit("pty-input",{input:data});});
function reconnect(){
  connectEpoch++;connected=false;socket.disconnect();
  tell("正在连接终端","正在建立日志连接…","wait");controls();socket.connect();
}
$("reconnect-btn").onclick=reconnect;
$("restart-btn").onclick=async()=>{
  if(restarting||!connected||!confirm("重启运行进程会中断正在执行的任务，确定继续？"))return;
  restarting=true;controls();tell("正在重启","等待运行进程重新启动…","wait");
  try{
    if(isLocal){
      const state=await api("/modules/status");
      if(!state.available||!state.desired)throw new Error("无法确认当前配置");
      await api("/modules/restart",{revision:state.desired,confirmed:true});
    }else{
      await new Promise((resolve,reject)=>socket.timeout(15000).emit("embykeeper_kill",err=>err?reject(new Error("重启请求未确认")):resolve()));
    }
    toast("已发送重启请求");
    reconnect();
  }catch(err){tell("重启未确认",err.message,"bad");toast(err.message,true);}
  finally{restarting=false;controls();}
};
socket.on("pty-output",data=>{if(typeof data?.output==="string")term.write(data.output);});
socket.on("connect",()=>{
  const epoch=++connectEpoch;
  connected=false;term.reset();term.clear();fit.fit();
  tell("正在读取日志","正在连接运行进程…","wait");controls();
  socket.timeout(20000).emit("embykeeper_start",{rows:term.rows,cols:term.cols,instant:!isLocal},err=>{
    if(epoch!==connectEpoch)return;
    connected=!err&&socket.connected;
    tell(connected?"终端已连接":"连接未确认",connected?"可查看实时日志或进行交互输入。":"请点击重新连接。",connected?"good":"bad");
    controls();
  });
});
socket.on("disconnect",()=>{
  connectEpoch++;connected=false;controls();
  if(!restarting)tell("终端已断开","正在尝试恢复连接，也可手动重新连接。","wait");
});
socket.on("connect_error",()=>{connected=false;controls();tell("连接失败","请检查 Web 服务、登录状态或反向代理的 WebSocket 设置。","bad");});
socket.on("error",()=>{toast("终端连接发生错误，请重新连接",true);});
window.addEventListener("beforeunload",()=>socket.disconnect());
controls();socket.connect();
})();
