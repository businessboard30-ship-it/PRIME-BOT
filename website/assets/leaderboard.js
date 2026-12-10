(function(){
"use strict";
/* Public global XP leaderboard. Reads /api/public_leaderboard (api/public_leaderboard.py): read-only, no sign-in, no cookies,
   nothing per-viewer. Names are inserted with textContent only; avatars only if they are Discord CDN https URLs. */
var list=document.getElementById("lb-list");
if(!list)return;
var cfg=window.SITE_CONFIG||{};
var API=cfg.LEADERBOARD_API_URL||(cfg.STATS_API_URL?String(cfg.STATS_API_URL).replace(/public_stats.*$/,"public_leaderboard"):"");
var podium=document.getElementById("lb-podium"),stateBox=document.getElementById("lb-state"),totalEl=document.getElementById("lb-total");
var pager=document.getElementById("lb-pager"),prev=document.getElementById("lb-prev"),next=document.getElementById("lb-next");
var pageEl=document.getElementById("lb-page"),noteEl=document.getElementById("lb-page-note");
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
  return fetch(API+"?page="+p,{headers:{Accept:"application/json"},credentials:"omit",signal:signal}).then(function(r){
    return r.json().catch(function(){return {}}).then(function(j){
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
    if(j.total===0){setState("empty","No one is ranked yet. Level up in any PRIME BOT server to get on the board.");podium.hidden=true}
    else if(!rows.length&&p===0){setState("")}
    updatePager();
    if(push)history.pushState({p:p},"",urlFor(p));
  }).catch(function(err){
    if(my!==ticket)return;clearTimeout(to);
    list.textContent="";list.removeAttribute("aria-busy");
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
window.addEventListener("popstate",function(){load(pageFromUrl(),false)});
load(pageFromUrl(),false);
})();
