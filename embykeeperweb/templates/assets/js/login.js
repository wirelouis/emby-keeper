"use strict";
(() => {
  const input=document.getElementById("password"), toggle=document.getElementById("password-toggle");
  toggle.addEventListener("click",()=>{
    const visible=input.type==="password";
    input.type=visible?"text":"password";
    toggle.textContent=visible?"隐藏":"显示";
    toggle.setAttribute("aria-pressed",String(visible));
  });
})();
