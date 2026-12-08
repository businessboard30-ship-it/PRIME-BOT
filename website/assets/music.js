(function(){
"use strict";
var list=document.getElementById("tracks"),empty=document.getElementById("tracks-empty"),q=document.getElementById("track-q");
if(!list)return;
var all=[];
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
  var c=el("article","card track reveal"+(live?"":" soon"));
  var art=el("div","track-art");art.setAttribute("aria-hidden","true");art.appendChild(el("span","",(t.title||"?").charAt(0).toUpperCase()));
  var body=el("div","track-body");
  body.appendChild(el("h3","",t.title||"Untitled"));
  var meta=[t.artist,t.genre,t.mood,mmss(t.duration)].filter(Boolean).join(" · ");
  body.appendChild(el("p","track-meta",meta));
  if(sc){
    body.appendChild(scEmbed(String(t.soundcloud_id)));
    if(/^https:\/\/soundcloud\.com\//i.test(t.soundcloud_page||"")){var l=el("a","btn sm","Open on SoundCloud");l.href=t.soundcloud_page;l.rel="noopener";l.target="_blank";var r2=el("div","track-actions");r2.appendChild(l);body.appendChild(r2)}
  }else if(live){
    var a=el("audio");a.controls=true;a.preload="none";a.src=t.url;a.setAttribute("aria-label","Play "+(t.title||"track"));body.appendChild(a);
    var row=el("div","track-actions");
    var d=el("a","btn sm primary","Download");d.href=dl;d.rel="noopener";d.setAttribute("download","");row.appendChild(d);
    var cmd=el("code","track-cmd","/sitemusic "+(t.title||""));row.appendChild(cmd);
    body.appendChild(row);
  }else{body.appendChild(el("p","track-soon","Coming soon"))}
  c.appendChild(art);c.appendChild(body);return c;
}
function render(){
  var s=(q&&q.value||"").trim().toLowerCase();
  var rows=all.filter(function(t){return !s||[t.title,t.artist,t.genre,t.mood].join(" ").toLowerCase().indexOf(s)>-1});
  list.textContent="";rows.forEach(function(t){list.appendChild(card(t))});
  if(empty)empty.hidden=rows.length>0;
}
fetch("/music/tracks.json",{cache:"no-cache"}).then(function(r){return r.json()}).then(function(d){
  all=(d&&d.tracks||[]).slice(0,200);render();
}).catch(function(){all=[];render()});
if(q)q.addEventListener("input",render);
})();
