(function(){
"use strict";
var C=window.SITE_CONFIG||{};
var $=function(s,r){return (r||document).querySelector(s)};
var $$=function(s,r){return Array.prototype.slice.call((r||document).querySelectorAll(s))};
var reduce=matchMedia("(prefers-reduced-motion: reduce)").matches;
var lowPower=reduce||innerWidth<700||(navigator.hardwareConcurrency&&navigator.hardwareConcurrency<=4)||(navigator.connection&&navigator.connection.saveData);
if(lowPower)document.documentElement.classList.add("no-motion");

/* seeded RNG so layouts are stable between loads */
function rng(seed){var s=seed|0;return function(){s|=0;s=s+0x6D2B79F5|0;var t=Math.imul(s^s>>>15,1|s);t=t+Math.imul(t^t>>>7,61|t)^t;return((t^t>>>14)>>>0)/4294967296}}

/* ---- config-driven links ---- */
$$("[data-invite]").forEach(function(a){var u=a.dataset.invite==="prime"?C.PRIME_INVITE_URL:C.WELCOME_INVITE_URL;if(u){a.href=u;a.rel="noopener"}});
$$("[data-dash]").forEach(function(a){if(C.DASHBOARD_URL){a.href=C.DASHBOARD_URL+"/"+(a.getAttribute("data-dash-hash")||"");a.rel="noopener"}});
$$("[data-support]").forEach(function(a){if(C.SUPPORT_SERVER_URL){a.href=C.SUPPORT_SERVER_URL;a.rel="noopener"}});
$$("[data-topgg]").forEach(function(a){if(C.TOPGG_URL){a.href=C.TOPGG_URL;a.rel="noopener"}else{a.hidden=true}});
$$("[data-dthings-vote]").forEach(function(a){if(C.DTHINGS_VOTE_URL){a.href=C.DTHINGS_VOTE_URL;a.rel="noopener"}else{a.hidden=true}});
$$("[data-dthings]").forEach(function(a){if(C.DTHINGS_URL){a.href=C.DTHINGS_URL;a.rel="noopener"}else{a.hidden=true}});
var vs=$("#vote");if(vs&&!C.DTHINGS_VOTE_URL&&!C.DTHINGS_URL&&!C.TOPGG_URL)vs.hidden=true;

/* ---- mobile menu ---- */
var mb=$(".menu-btn"),nav=$("#nav");
var catalogue=nav&&$(".nav-catalogue",nav);
if(mb&&nav){
  mb.addEventListener("click",function(){var o=nav.classList.toggle("open");mb.setAttribute("aria-expanded",o)});
  document.addEventListener("keydown",function(e){if(e.key==="Escape"&&nav.classList.contains("open")){nav.classList.remove("open");mb.setAttribute("aria-expanded","false");mb.focus()}});
  nav.addEventListener("click",function(e){if(e.target.closest("a")){if(catalogue)catalogue.open=false;nav.classList.remove("open");mb.setAttribute("aria-expanded","false")}});
  document.addEventListener("click",function(e){if(catalogue&&catalogue.open&&!catalogue.contains(e.target))catalogue.open=false});
}

/* ---- reveal observer ---- */
var targets=$$(".reveal");
if("IntersectionObserver" in window&&!reduce){
  var io=new IntersectionObserver(function(es){es.forEach(function(e){if(e.isIntersecting){e.target.classList.add("in");io.unobserve(e.target)}})},{threshold:.15,rootMargin:"0px 0px -6% 0px"});
  targets.forEach(function(t){io.observe(t)});
}else targets.forEach(function(t){t.classList.add("in")});

/* ---- pricing toggle ---- */
var seg=$(".seg[data-plans]");
if(seg){
  var btns=$$("button",seg),plans=$$(".plan");
  var pick=function(k){btns.forEach(function(b){b.setAttribute("aria-pressed",b.dataset.plan===k)});plans.forEach(function(p){p.classList.toggle("on",p.dataset.plan===k)})};
  btns.forEach(function(b){b.addEventListener("click",function(){pick(b.dataset.plan)})});
  pick("yearly");
}

/* ---- commands search + filter ---- */
var cin=$("#cmd-q");
if(cin){
  var rows=$$(".cmd-row"),cats=$$(".cmd-cat"),chips=$$(".chip"),cur="all",cnt=$("#cmd-count"),emp=$("#cmd-empty");
  var apply=function(){
    var q=cin.value.trim().toLowerCase().replace(/^\//,""),shown=0;
    rows.forEach(function(r){var ok=(cur==="all"||r.dataset.cat===cur)&&(!q||r.dataset.s.indexOf(q)>-1);r.hidden=!ok;if(ok)shown++});
    cats.forEach(function(c){c.hidden=!$$(".cmd-row:not([hidden])",c).length});
    cnt.textContent=shown+" shown";emp.hidden=shown>0;
  };
  cin.addEventListener("input",apply);
  chips.forEach(function(c){c.addEventListener("click",function(){cur=c.dataset.cat;chips.forEach(function(x){x.setAttribute("aria-pressed",x===c)});apply()})});
  apply();
}

/* ---- live-ready stats strip: hides itself unless the endpoint answers ---- */
var st=$("#stats"),api=$("[data-api-status]");
if(api&&C.STATS_API_URL&&window.fetch){
  fetch(C.STATS_API_URL,{headers:{Accept:"application/json"}}).then(function(r){if(!r.ok)throw 0;return r.json()}).then(function(d){
    api.textContent="Operational";api.className="pill ok";
    var sv=$("[data-api-servers]");if(sv&&typeof d.servers==="number")sv.textContent=d.servers.toLocaleString("en-US")+" servers";
  }).catch(function(){api.textContent="Unreachable right now";api.className="pill bad"});
}
if(st&&C.STATS_API_URL&&window.fetch){
  var ctl=window.AbortController?new AbortController():null,to=setTimeout(function(){ctl&&ctl.abort()},4000);
  fetch(C.STATS_API_URL,{headers:{Accept:"application/json"},signal:ctl&&ctl.signal}).then(function(r){if(!r.ok)throw 0;return r.json()}).then(function(d){
    var map=[["servers","Servers"],["commands","Commands"]],h="";
    map.forEach(function(m){if(typeof d[m[0]]==="number")h+='<div class="stat"><b>'+d[m[0]].toLocaleString("en-US")+"</b><span>"+m[1]+"</span></div>"});
    if(h){st.innerHTML=h;st.classList.add("on")}
  }).catch(function(){}).then(function(){clearTimeout(to)});
}

/* ---- Games catalogue filters ---- */
var gameFilters=$(".game-filter"),gameCards=$(".game-card[data-game-category]");
if(gameFilters.length&&gameCards.length){
  gameFilters.forEach(function(btn){btn.addEventListener("click",function(){
    var filter=btn.getAttribute("data-game-filter")||"all";
    gameFilters.forEach(function(b){b.setAttribute("aria-pressed",b===btn?"true":"false")});
    gameCards.forEach(function(card){var cats=(card.getAttribute("data-game-category")||"").split(/\s+/);card.hidden=filter!=="all"&&cats.indexOf(filter)===-1});
  })});
}

/* ---- visit counter: one count per browser tab session, shown in the footer. No cookies, no ids; hides itself if the API is down ---- */
(function(){
  var bottom=$(".f-bottom"),url=C.VISITS_API_URL;
  if(!bottom||!url||!window.fetch)return;
  var counted=false;try{counted=sessionStorage.getItem("primeVisitCounted")==="1"}catch(e){}
  fetch(url,{method:counted?"GET":"POST",headers:{Accept:"application/json"},credentials:"omit"}).then(function(r){if(!r.ok)throw 0;return r.json()}).then(function(d){
    if(!d||d.status!=="ok"||typeof d.count!=="number")return;
    try{sessionStorage.setItem("primeVisitCounted","1")}catch(e){}
    var el=document.createElement("span");el.className="visit-count";el.textContent=d.count.toLocaleString("en-US")+" site visits";
    bottom.appendChild(el);
  }).catch(function(){});
})();
})();
