(function(){
"use strict";
/* Global XP leaderboard, gated by Discord sign-in AND Terms acceptance. Reads /api/public_leaderboard (api/public_leaderboard.py),
   which enforces both checks itself; this script only shows the sign-in prompt and the Terms popup. The browser keeps just an
   opaque session id (Bearer header, no cookies). Whether the Terms were accepted is stored on the server, never here.
   Names are inserted with textContent only; avatars only if they are Discord CDN https URLs. */
var list=document.getElementById("lb-list");
if(!list)return;
var cfg=window.SITE_CONFIG||{};
var API=cfg.LEADERBOARD_API_URL||(cfg.STATS_API_URL?String(cfg.STATS_API_URL).replace(/public_stats.*$/,"public_leaderboard"):"");
var podium=document.getElementById("lb-podium"),stateBox=document.getElementById("lb-state"),totalEl=document.getElementById("lb-total");
var pager=document.getElementById("lb-pager"),prev=document.getElementById("lb-prev"),next=document.getElementById("lb-next");
var pageEl=document.getElementById("lb-page"),noteEl=document.getElementById("lb-page-note");
var gate=document.getElementById("lb-gate"),gateErr=document.getElementById("lb-gate-err"),signin=document.getElementById("lb-signin");
var terms=document.getElementById("lb-terms"),agree=document.getElementById("tc-agree"),accept=document.getElementById("tc-accept"),decline=document.getElementById("tc-decline"),tcErr=document.getElementById("tc-err");
var shop=document.getElementById("lb-shop"),heading=document.querySelector(".lb-head"),KEY="primeSiteSession",termsVersion="";
function sid(){try{return localStorage.getItem(KEY)||""}catch(e){return ""}}
function setSid(v){try{if(v)localStorage.setItem(KEY,v);else localStorage.removeItem(KEY)}catch(e){}}
function hdrs(extra){var h={Accept:"application/json"},t=sid();if(t)h.Authorization="Bearer "+t;for(var k in extra)h[k]=extra[k];return h}
var LOGIN=API?API.replace(/public_leaderboard.*$/,"dash")+"?action=login&return=site":"";
var top3=null,current=0,pages=1,ticket=0;

function el(t,c,x){var e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e}
function fmt(n){return (+n||0).toLocaleString("en-US")}
function okAvatar(u){return typeof u==="string"&&/^https:\/\/(cdn|media)\.discordapp\.(com|net)\//.test(u)}
function pageFromUrl(){var m=/[?&]page=(\d{1,3})(?:&|$)/.exec(location.search);var n=m?parseInt(m[1],10):1;return n>=1?n-1:0}
function urlFor(p){return location.pathname+(p>0?"?page="+(p+1):"")+location.hash}

function avatar(e,size){
  var a=el("span","lb-av "+size+(e.hidden?" is-hidden":""));a.setAttribute("aria-hidden","true");
  var initial=e.hidden?"?":(String(e.name||"?").trim().charAt(0)||"?").toUpperCase();
  var fb=el("span","lb-av-i",initial);a.appendChild(fb);
  if(!e.hidden&&okAvatar(e.avatar)){
    var img=el("img");img.alt="";img.width=96;img.height=96;img.loading="lazy";img.decoding="async";img.referrerPolicy="no-referrer";
    img.addEventListener("error",function(){img.remove()});
    img.addEventListener("load",function(){a.classList.add("has-img")});
    img.src=e.avatar;a.appendChild(img);
  }
  return a;
}
function nameNode(e,cls){return el("span",cls+(e.hidden?" is-hidden":""),e.hidden?"Hidden player":e.name)}

function crown(){
  var NS="http://www.w3.org/2000/svg",svg=document.createElementNS(NS,"svg"),p=document.createElementNS(NS,"path");
  svg.setAttribute("viewBox","0 0 24 24");svg.setAttribute("aria-hidden","true");svg.setAttribute("fill","none");
  svg.setAttribute("stroke","currentColor");svg.setAttribute("stroke-width","1.6");svg.setAttribute("stroke-linejoin","round");
  p.setAttribute("d","M3 8l4.5 4L12 5l4.5 7L21 8l-2 11H5z");svg.appendChild(p);return svg;
}

function renderPodium(entries){
  podium.textContent="";
  entries.slice(0,3).forEach(function(e){
    var c=el("article","lb-pod pod-"+e.rank);c.setAttribute("role","listitem");
    c.setAttribute("aria-label","Rank "+e.rank+": "+(e.hidden?"Hidden player":e.name)+", level "+e.level+", "+fmt(e.xp)+" XP");
    var medal=el("span","lb-medal");if(e.rank===1){medal.appendChild(crown())}else{medal.textContent=String(e.rank)}
    c.appendChild(medal);
    c.appendChild(avatar(e,"xl"));
    c.appendChild(nameNode(e,"lb-pod-name"));
    c.appendChild(el("span","lb-pod-level","Level "+e.level));
    c.appendChild(el("span","lb-pod-xp",fmt(e.xp)+" XP"));
    var step=el("span","lb-step");step.setAttribute("aria-hidden","true");step.appendChild(el("b","",String(e.rank)));c.appendChild(step);
    podium.appendChild(c);
  });
  podium.hidden=entries.length===0;
}
function renderRows(entries){
  list.textContent="";
  entries.forEach(function(e){
    var li=el("li","lb-row");
    li.appendChild(el("span","lb-rank","#"+e.rank));
    li.appendChild(avatar(e,"sm"));
    li.appendChild(nameNode(e,"lb-name"));
    var r=el("span","lb-stats");r.appendChild(el("span","lb-level","Level "+e.level));r.appendChild(el("span","lb-xp",fmt(e.xp)+" XP"));li.appendChild(r);
    list.appendChild(li);
  });
}
function setState(kind,msg,action){
  stateBox.textContent="";
  if(!kind){stateBox.hidden=true;return}
  stateBox.hidden=false;
  var n=el("div","note"+(kind==="error"?" lb-err":""));n.appendChild(el("p","mb0",msg));
  if(action){var b=el("button","btn sm mt","");b.type="button";b.textContent=action.label;b.addEventListener("click",action.fn);n.appendChild(b)}
  stateBox.appendChild(n);
}
function skeleton(){
  list.textContent="";
  for(var i=0;i<7;i++){var li=el("li","lb-row skel");li.setAttribute("aria-hidden","true");list.appendChild(li)}
  list.setAttribute("aria-busy","true");
}
function get(p,signal){
  return fetch(API+"?page="+p,{headers:hdrs(),credentials:"omit",signal:signal}).then(function(r){
    return r.json().catch(function(){return {}}).then(function(j){
      if(r.status===401)throw {kind:"signin"};
      if(r.status===403&&j&&j.code==="terms_required"){termsVersion=j.terms_version||termsVersion;throw {kind:"terms"}}
      if(r.status===400)throw {kind:"range"};
      if(r.status===429)throw {kind:"busy"};
      if(!r.ok||!j||j.ok!==true||!Array.isArray(j.entries))throw {kind:"error"};
      return j;
    });
  });
}
function updatePager(){
  pager.hidden=pages<=1&&current===0;
  pageEl.textContent="Page "+(current+1)+" of "+pages;
  prev.disabled=current<=0;next.disabled=current>=pages-1;
  noteEl.textContent=pages>1?"Showing "+(current*10+1)+"–"+(current*10+list.children.length)+" of the ranked players":"";
}
function load(p,push){
  if(!API){setState("error","The leaderboard isn't configured yet.");return}
  var my=++ticket,ctl=window.AbortController?new AbortController():null,to=setTimeout(function(){ctl&&ctl.abort()},12000);
  current=p;setState("");skeleton();
  var wantTop=top3===null&&p!==0;
  var main=get(p,ctl&&ctl.signal);
  var top=wantTop?get(0,ctl&&ctl.signal).catch(function(){return null}):null;
  Promise.all([main,top]).then(function(res){
    if(my!==ticket)return;clearTimeout(to);
    var j=res[0];
    if(p===0)top3=j.entries.slice(0,3);else if(res[1])top3=res[1].entries.slice(0,3);
    pages=Math.max(1,j.pages||1);
    totalEl.textContent=j.total>0?fmt(j.total)+(j.total===1?" ranked player":" ranked players"):"";
    list.removeAttribute("aria-busy");
    if(top3)renderPodium(top3);
    var rows=p===0?j.entries.slice(3):j.entries;
    renderRows(rows);
    if(j.total===0){setState("empty","No one is ranked yet. Level up in any WELCOME BOT server to get on the board.");podium.hidden=true}
    else if(!rows.length&&p===0){setState("")}
    updatePager();
    if(push)history.pushState({p:p},"",urlFor(p));
  }).catch(function(err){
    if(my!==ticket)return;clearTimeout(to);
    list.textContent="";list.removeAttribute("aria-busy");
    if(err&&err.kind==="signin"){setSid("");showSignin();return}
    if(err&&err.kind==="terms"){showTerms();return}
    if(err&&err.kind==="range"){
      pages=Math.max(pages,1);
      setState("error","That page doesn't exist.",{label:"Go to the first page",fn:function(){load(0,true)}});
    }else if(err&&err.kind==="busy"){
      setState("error","Lots of people are looking at this right now. Try again in a minute.",{label:"Retry",fn:function(){load(p,false)}});
    }else{
      setState("error","Couldn't load the leaderboard.",{label:"Retry",fn:function(){load(p,false)}});
    }
    pager.hidden=true;
  });
}
function go(p){
  load(p,true);
  var r=document.getElementById("rankings");if(r&&r.scrollIntoView)r.scrollIntoView({block:"start"});
}
prev.addEventListener("click",function(){if(current>0)go(current-1)});
next.addEventListener("click",function(){if(current<pages-1)go(current+1)});
window.addEventListener("popstate",function(){if(unlocked)load(pageFromUrl(),false)});

/* ---- gate: sign-in prompt, then the mandatory Terms popup, then the board ---- */
var unlocked=false;
function lock(on){
  heading.hidden=on;if(shop)shop.hidden=on;
  if(on){podium.hidden=true;podium.textContent="";list.textContent="";totalEl.textContent="";pager.hidden=true;stateBox.hidden=true;stateBox.textContent="";top3=null}
}
function closeTerms(){terms.hidden=true;document.body.classList.remove("tc-open")}
function showSignin(msg){
  unlocked=false;lock(true);closeTerms();
  gate.hidden=false;
  if(msg){gateErr.textContent=msg;gateErr.hidden=false}else{gateErr.hidden=true}
  if(LOGIN)signin.href=LOGIN;else{signin.removeAttribute("href");gateErr.textContent="Sign-in isn't configured yet.";gateErr.hidden=false}
}
function showTerms(){
  unlocked=false;lock(true);gate.hidden=true;
  agree.checked=false;accept.disabled=true;tcErr.hidden=true;
  terms.hidden=false;document.body.classList.add("tc-open");
  setTimeout(function(){agree.focus()},0);
}
function unlock(){
  unlocked=true;gate.hidden=true;closeTerms();lock(false);
  load(pageFromUrl(),false);
}
agree.addEventListener("change",function(){accept.disabled=!agree.checked;tcErr.hidden=true});
accept.addEventListener("click",function(){
  if(!agree.checked){accept.disabled=true;return}
  accept.disabled=true;tcErr.hidden=true;
  fetch(API,{method:"POST",headers:hdrs({"Content-Type":"application/json"}),credentials:"omit",
    body:JSON.stringify({action:"accept",version:termsVersion,agree:true})}).then(function(r){
    return r.json().catch(function(){return {}}).then(function(j){
      if(r.status===401){setSid("");showSignin("Your session expired. Sign in again.");return}
      if(r.status===409){termsVersion=j.terms_version||termsVersion;agree.checked=false;tcErr.textContent="The Terms were updated. Please review them and accept again.";tcErr.hidden=false;return}
      if(!r.ok||!j||j.accepted!==true){accept.disabled=!agree.checked;tcErr.textContent="Couldn't save your choice. Try again.";tcErr.hidden=false;return}
      unlock();
    });
  }).catch(function(){accept.disabled=!agree.checked;tcErr.textContent="Couldn't save your choice. Try again.";tcErr.hidden=false});
});
decline.addEventListener("click",function(){location.replace("/")});
terms.addEventListener("keydown",function(ev){   /* keep keyboard focus inside the popup */
  if(ev.key!=="Tab")return;
  var f=[agree,decline,accept].filter(function(n){return !n.disabled});
  var first=f[0],last=f[f.length-1];
  if(ev.shiftKey&&document.activeElement===first){ev.preventDefault();last.focus()}
  else if(!ev.shiftKey&&document.activeElement===last){ev.preventDefault();first.focus()}
});

function start(){
  if(!API){lock(true);setState("error","The leaderboard isn't configured yet.");stateBox.hidden=false;return}
  var m=/[#&]session=([A-Za-z0-9_-]{8,200})/.exec(location.hash),err=/[#&]error=([a-z]+)/.exec(location.hash),note="";
  if(m){setSid(m[1])}
  if(m||err){history.replaceState(null,"",location.pathname+location.search)}
  if(err)note=err[1]==="cancelled"?"Sign-in was cancelled.":"Something went wrong signing you in. Try again.";
  if(!sid()){showSignin(note);return}
  lock(true);
  fetch(API+"?action=status",{headers:hdrs(),credentials:"omit"}).then(function(r){return r.json().catch(function(){return {}})}).then(function(j){
    if(!j||j.ok!==true){showSignin("Couldn't check your sign-in. Try again.");return}
    termsVersion=j.terms_version||"";
    if(!j.signed_in){setSid("");showSignin(note);return}
    if(!j.accepted){showTerms();return}
    unlock();
  }).catch(function(){showSignin("Couldn't reach the leaderboard. Try again.")});
}
start();
})();
