(function(){
"use strict";
var list=document.getElementById("tracks"),empty=document.getElementById("tracks-empty"),q=document.getElementById("track-q");
if(!list)return;
var all=[],stats={views:0,tracks:{}};
/* Anonymous counters (api/music_stats.py): no cookies, no IDs. text/plain keeps it a simple request (no preflight). */
var cfg=window.SITE_CONFIG||{};
var API=cfg.MUSIC_STATS_API_URL||(cfg.STATS_API_URL?String(cfg.STATS_API_URL).replace(/public_stats.*$/,"music_stats"):"");
function tid(t){return String(t.id||String(t.title||"").trim().toLowerCase().replace(/ /g,"-")).slice(0,80)}
function track(event,id){
  if(!API)return;
  try{fetch(API,{method:"POST",keepalive:true,headers:{"Content-Type":"text/plain"},body:JSON.stringify(id?{event:event,track:id}:{event:event})}).catch(function(){})}catch(e){}
}
var seen={};
function once(event,id){var k=event+":"+id;if(seen[k])return;seen[k]=1;track(event,id)}
function el(t,c,x){var e=document.createElement(t);if(c)e.className=c;if(x!=null)e.textContent=x;return e}
function okUrl(u){return typeof u==="string"&&/^https:\/\//i.test(u)}
function mmss(s){s=Math.round(+s||0);return s>0?Math.floor(s/60)+":"+("0"+(s%60)).slice(-2):""}
function scEmbed(id){
  var f=el("iframe");f.width="100%";f.height="166";f.setAttribute("scrolling","no");f.setAttribute("frameborder","no");
  f.setAttribute("allow","autoplay; encrypted-media");f.loading="lazy";f.title="SoundCloud player";
  f.src="https://w.soundcloud.com/player/?url=https%3A//api.soundcloud.com/tracks/soundcloud%253Atracks%253A"+id+"&color=%23ff5500&auto_play=false&hide_related=true&show_comments=false&show_user=true&show_reposts=false&show_teaser=false";
  return f;
}
function card(t){
  var sc=/^\d{5,15}$/.test(String(t.soundcloud_id||""));
  var live=sc||okUrl(t.url),dl=(!sc&&okUrl(t.download))?t.download:((!sc&&live)?t.url:"");
  var c=el("article","card track"+(live?"":" soon")+(t.featured===true?" featured":""));
  var art=el("div","track-art");art.setAttribute("aria-hidden","true");art.appendChild(el("span","",(t.title||"?").charAt(0).toUpperCase()));
  var body=el("div","track-body");
  if(t.featured===true)body.appendChild(el("span","track-badge",t.id==="no-reply"?"Trending now":"New banger"));
  body.appendChild(el("h3","",t.title||"Untitled"));
  var id=tid(t),st=stats.tracks[id]||{},taps=(st.plays||0)+(st.soundcloud||0);
  c.id=id;
  var meta=[t.artist,t.genre,t.mood,mmss(t.duration),taps>0?taps+(taps===1?" play":" plays"):""].filter(Boolean).join(" · ");
  body.appendChild(el("p","track-meta",meta));
  if(sc){
    var emb=scEmbed(String(t.soundcloud_id));body.appendChild(emb);
    /* A tap inside the cross-origin player can't be read; it shows up as the window losing focus to that iframe. */
    window.addEventListener("blur",function(){setTimeout(function(){if(document.activeElement===emb)once("soundcloud",id)},0)});
    if(/^https:\/\/soundcloud\.com\//i.test(t.soundcloud_page||"")){var l=el("a","btn sm","Open on SoundCloud");l.href=t.soundcloud_page;l.rel="noopener";l.target="_blank";l.addEventListener("click",function(){once("soundcloud",id)});var r2=el("div","track-actions");r2.appendChild(l);body.appendChild(r2)}
  }else if(live){
    var a=el("audio");a.controls=true;a.preload="none";a.src=t.url;a.addEventListener("play",function(){once("play",id)});a.setAttribute("aria-label","Play "+(t.title||"track"));body.appendChild(a);
    var row=el("div","track-actions");
    var d=el("a","btn sm primary","Download");d.href=dl;d.rel="noopener";d.setAttribute("download","");d.addEventListener("click",function(){track("download",id)});row.appendChild(d);
    body.appendChild(row);
  }else{body.appendChild(el("p","track-soon","Coming soon"))}
  c.appendChild(art);c.appendChild(body);return c;
}
function render(){
  var s=(q&&q.value||"").trim().toLowerCase();
  var rows=all.filter(function(t){return !s||[t.title,t.artist,t.genre,t.mood].join(" ").toLowerCase().indexOf(s)>-1});
  rows.sort(function(a,b){return (b.featured===true)-(a.featured===true)});   /* featured tracks first, the rest keep the file order */
  list.textContent="";rows.forEach(function(t){list.appendChild(card(t))});
  if(empty)empty.hidden=rows.length>0;
}
fetch("/music/tracks.json",{cache:"no-cache"}).then(function(r){return r.json()}).then(function(d){
  all=(d&&d.tracks||[]).slice(0,200);render();
}).catch(function(){all=[];render()});
function showViews(){
  var v=document.getElementById("music-views");
  if(v&&stats.views>0){v.textContent=stats.views.toLocaleString()+(stats.views===1?" page view":" page views");v.hidden=false}
}
if(API){
  track("view");
  fetch(API,{cache:"no-cache"}).then(function(r){return r.json()}).then(function(d){
    if(d&&d.status==="ok"){stats={views:+d.views||0,tracks:d.tracks||{}};showViews();render()}
  }).catch(function(){});
}
if(q)q.addEventListener("input",render);
})();
