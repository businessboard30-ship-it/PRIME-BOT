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
var gameFilters=$$(".game-filter"),gameCards=$$(".game-card[data-game-category]");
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

/* ---- page views box: one count per page per browser tab session, a small box in the corner of every page (articles too).
   No cookies, no ids; hides itself if the API is down or the page opts out with <meta name="page-views" content="off"> ---- */
(function(){
  var url=C.PAGE_VIEWS_API_URL,off=document.querySelector('meta[name="page-views"][content="off"]');
  if(!url||!window.fetch||off||!document.body)return;
  var path=(location.pathname||"/").toLowerCase().replace(/index\.html$/,"").replace(/\/+$/,"")||"/";
  if(!/^\/[a-z0-9._~\/-]{0,119}$/.test(path)&&path!=="/")return;
  var key="primePv:"+path,counted=false;try{counted=sessionStorage.getItem(key)==="1"}catch(e){}
  var opts=counted?{method:"GET",headers:{Accept:"application/json"},credentials:"omit"}
    :{method:"POST",headers:{Accept:"application/json","Content-Type":"application/json"},credentials:"omit",body:JSON.stringify({path:path})};
  fetch(counted?url+"?path="+encodeURIComponent(path):url,opts).then(function(r){if(!r.ok)throw 0;return r.json()}).then(function(d){
    if(!d||d.status!=="ok"||typeof d.count!=="number"||d.count<1)return;
    try{sessionStorage.setItem(key,"1")}catch(e){}
    var box=document.createElement("div");box.className="pv-box";box.setAttribute("role","status");
    box.setAttribute("aria-label",d.count.toLocaleString("en-US")+" views of this page");
    var NS="http://www.w3.org/2000/svg",svg=document.createElementNS(NS,"svg");
    [["viewBox","0 0 24 24"],["width","14"],["height","14"],["aria-hidden","true"],["fill","none"],["stroke","currentColor"],["stroke-width","2"],["stroke-linecap","round"],["stroke-linejoin","round"]].forEach(function(a){svg.setAttribute(a[0],a[1])});
    var eye=document.createElementNS(NS,"path");eye.setAttribute("d","M1 12s4-7 11-7 11 7 11 7-4 7-11 7S1 12 1 12z");
    var pupil=document.createElementNS(NS,"circle");pupil.setAttribute("cx","12");pupil.setAttribute("cy","12");pupil.setAttribute("r","3");
    svg.appendChild(eye);svg.appendChild(pupil);box.appendChild(svg);
    var n=document.createElement("span");n.textContent=d.count.toLocaleString("en-US")+(d.count===1?" view":" views");
    box.appendChild(n);document.body.appendChild(box);
  }).catch(function(){});
})();

/* ---- public PRIME clone network ---- */
(function(){
  var list=$("#clone-network-list"),status=$("#clone-network-status");
  if(!list||!C.CLONES_API_URL||!window.fetch)return;
  fetch(C.CLONES_API_URL,{headers:{Accept:"application/json"}}).then(function(r){if(!r.ok)throw new Error("network");return r.json()}).then(function(d){
    var bots=Array.isArray(d.bots)?d.bots:[];list.textContent="";
    if(!bots.length){status.textContent="No active clones listed";var empty=document.createElement("span");empty.className="clone-loading";empty.textContent="No active clone bots are available to display right now.";list.appendChild(empty);return}
    status.textContent=bots.length+" active listing"+(bots.length===1?"":"s");
    bots.slice(0,6).forEach(function(bot){
      var card=document.createElement("div");card.className="clone-mini";
      var img=document.createElement("img");img.alt="";img.loading="lazy";
      img.src=typeof bot.avatar_url==="string"&&/^https:\/\/cdn\.discordapp\.com\//.test(bot.avatar_url)?bot.avatar_url:"/favicon.svg";
      var body=document.createElement("div"),name=document.createElement("strong"),meta=document.createElement("span"),pill=document.createElement("i");
      name.textContent=String(bot.name||"Discord bot").slice(0,80);meta.textContent=(Number(bot.servers)||0).toLocaleString("en-US")+" servers";
      pill.className=bot.online?"online":"offline";pill.textContent=bot.online?"Online":"Offline";
      body.appendChild(name);body.appendChild(meta);card.appendChild(img);card.appendChild(body);card.appendChild(pill);list.appendChild(card);
    });
  }).catch(function(){status.textContent="Temporarily unavailable";list.textContent="";var msg=document.createElement("span");msg.className="clone-loading";msg.textContent="The live clone directory is temporarily unavailable. Please check back soon.";list.appendChild(msg)});
})();

/* ---- random hover colour: whatever the pointer is over (or a finger taps) takes a new random colour ---- */
(function(){
  var SEL="h1,h2,h3,h4,h5,p,li,a,span,strong,em,label,button,summary,.btn,.card,.eyebrow,.ico,.brand,.lead,.price,.step,.n,.ecosystem-card,.games-teaser-card,.clone-mini";
  var cur=null,lastTouch=0;
  function randColor(){return "hsl("+Math.floor(Math.random()*360)+" 80% 42%)"}
  function on(el){el.style.setProperty("--rc",randColor());el.classList.add("rc-on")}
  function off(el){el.classList.remove("rc-on");el.style.removeProperty("--rc")}
  function pick(e){var t=e.target;if(t&&t.nodeType===3)t=t.parentNode;return t&&t.closest?t.closest(SEL):null}
  function enter(e){var t=pick(e);if(t===cur)return;if(cur)off(cur);cur=t;if(t)on(t)}
  document.addEventListener("mouseover",function(e){if(Date.now()-lastTouch<800)return;enter(e)});
  document.addEventListener("mouseout",function(e){if(!e.relatedTarget&&cur){off(cur);cur=null}});
  document.addEventListener("touchstart",function(e){lastTouch=Date.now();enter(e)},{passive:true});
})();

})();
/* ---- Christmas: hats and the Lifetime offer. Removes itself when the offer ends (same date as modules/christmas_offer.py). ---- */
(function(){
  if(Date.now()>=Date.parse("2027-01-01T00:00:00Z"))return;
  document.documentElement.classList.add("xmas");
  var walk=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT),node,found=[];
  while((node=walk.nextNode()))if(node.nodeValue.indexOf("$99.99")>-1&&!/^(SCRIPT|STYLE)$/.test(node.parentNode.nodeName))found.push(node);
  found.forEach(function(n){
    if(n.parentNode.classList.contains("price")){
      n.nodeValue=n.nodeValue.replace("$99.99","$35");
      var was=document.createElement("small");was.className="xmas-was";was.textContent="Christmas offer, usually $99.99";
      n.parentNode.appendChild(was);
    }else n.nodeValue=n.nodeValue.replace("$99.99","$35 (Christmas offer, usually $99.99)");
  });
  var header=document.querySelector(".site-header");
  if(header){
    var strip=document.createElement("a");strip.className="xmas-strip";strip.href="/pricing/";
    strip.textContent="Christmas offer: Lifetime Premium is $35, usually $99.99. Ends 31 December (UTC).";
    header.insertAdjacentElement("afterend",strip);
  }
})();
