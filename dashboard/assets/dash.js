/* PRIME Control dashboard. Plain JS, no build step. All server data is written with
   textContent / attributes (never innerHTML), so channel and server names can't inject markup. */
(function () {
  "use strict";
  var CFG = window.DASH_CONFIG, API = CFG.API_BASE.replace(/\/$/, "") + "/api/dash";
  var KEY = "primebot.dash.session";
  var NS = "http://www.w3.org/2000/svg";
  var app = document.getElementById("app"), hdrRight = document.getElementById("hdrRight"), menuBtn = document.getElementById("menuBtn");
  var KEY_SUP = "primebot.dash.support";   // sessionStorage (this tab only): the support session id; the owner's own session stays in localStorage untouched
  var S = { support: null, clone: null, sid: null, user: null, servers: null, schema: null, guild: null, meta: null, orig: {}, draft: {}, mod: null, premium: false, errors: {}, unread: 0, isOwner: false, inbox: null };

  /* ---------- tiny DOM helpers ---------- */
  function h(tag, attrs) {
    var el = document.createElement(tag), i, k, v;
    if (attrs) for (k in attrs) {
      v = attrs[k]; if (v == null || v === false) continue;
      if (k === "class") el.className = v;
      else if (k === "text") el.textContent = v;
      else if (k.slice(0, 2) === "on") el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? "" : v);
    }
    for (i = 2; i < arguments.length; i++) add(el, arguments[i]);
    return el;
  }
  function add(el, c) {
    if (c == null || c === false) return;
    if (Array.isArray(c)) c.forEach(function (x) { add(el, x); });
    else el.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
  }
  function svg(tag, attrs) {
    var el = document.createElementNS(NS, tag), k;
    for (k in attrs) el.setAttribute(k, attrs[k]);
    for (var i = 2; i < arguments.length; i++) if (arguments[i]) el.appendChild(arguments[i]);
    return el;
  }
  var ICONS = {
    server: "M4 4h16v6H4z M4 14h16v6H4z M8 7h.01 M8 17h.01",
    users: "M9 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M3 20v-1a5 5 0 0 1 5-5h2a5 5 0 0 1 5 5v1 M17 8a3 3 0 0 1 0 6 M21 20v-1a4 4 0 0 0-3-3.8",
    key: "M14 10a4 4 0 1 0-3.9 4H12l1 1h2l1 1h2v-2l-3.5-3.5 M7.5 10h.01",
    sliders: "M5 4v16 M12 4v16 M19 4v16 M3 9h4 M10 14h4 M17 8h4",
    heart: "M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.6-7 10-7 10z",
    mail: "M3 6h18v12H3z M3 7l9 6 9-6",
    mega: "M4 10v4h3l7 4V6L7 10z M18 9a4 4 0 0 1 0 6",
    db: "M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3z M4 6v6c0 1.7 3.6 3 8 3s8-1.3 8-3V6 M4 12v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6",
    lock: "M6 11h12v9H6z M8 11V8a4 4 0 0 1 8 0v3",
    pulse: "M3 12h4l3-7 4 14 3-7h4",
    code: "M9 8l-4 4 4 4 M15 8l4 4-4 4",
    flag: "M5 21V4 M5 4h12l-2 4 2 4H5",
    home: "M4 11l8-7 8 7v9H4z M10 20v-6h4v6",
    wave: "M3 12c2-4 4-4 6 0s4 4 6 0 4-4 6 0",
    "shield-check": "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z M8.5 12l2.5 2.5 4.5-5",
    siren: "M6 18v-6a6 6 0 0 1 12 0v6 M4 18h16 M12 3v2 M3.5 6.5l1.5 1.5 M20.5 6.5L19 8",
    chart: "M4 20V11 M10 20V4 M16 20v-6 M22 20H2",
    gavel: "M14 4l6 6-3 3-6-6z M11 7L4 14l3 3 7-7 M4 20h9",
    scroll: "M6 4h12v14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2z M9 8h6 M9 12h6 M9 16h3",
    bug: "M9 9a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0z M4 10l3 1 M20 10l-3 1 M4 18l3-1 M20 18l-3-1 M9 5L7 3 M15 5l2-2",
    door: "M6 3h12v18H6z M14 12h2",
    trophy: "M8 4h8v5a4 4 0 0 1-8 0z M8 6H4v1a4 4 0 0 0 4 4 M16 6h4v1a4 4 0 0 1-4 4 M12 13v4 M8 20h8 M10 17h4",
    mic: "M12 3a3 3 0 0 0-3 3v5a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3z M6 11a6 6 0 0 0 12 0 M12 17v4 M9 21h6",
    star: "M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1L3.2 9.5l6.1-.9z",
    ticket: "M4 7h16v3a2 2 0 0 0 0 4v3H4v-3a2 2 0 0 0 0-4z M14 7v10",
    bulb: "M9 18h6 M10 21h4 M12 3a6 6 0 0 0-3.5 10.9c.6.5 1 1.2 1 2.1h5c0-.9.4-1.6 1-2.1A6 6 0 0 0 12 3z",
    link: "M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1 M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1",
    paw: "M12 20c-3 0-5-1.8-5-4 0-2.4 2.4-4.5 5-4.5s5 2.1 5 4.5c0 2.2-2 4-5 4z M5 11h.01 M9 6h.01 M15 6h.01 M19 11h.01",
    coins: "M12 4c4.4 0 8 1.3 8 3s-3.6 3-8 3-8-1.3-8-3 3.6-3 8-3z M4 7v5c0 1.7 3.6 3 8 3s8-1.3 8-3V7 M4 12v5c0 1.7 3.6 3 8 3s8-1.3 8-3v-5"
  };
  function icon(name) {
    return svg("svg", { viewBox: "0 0 24 24", "aria-hidden": "true" }, svg("path", { d: ICONS[name] || ICONS.star }));
  }
  function toast(msg, kind) {
    var t = h("div", { class: "toast " + (kind || ""), text: msg });
    document.getElementById("toasts").appendChild(t);
    setTimeout(function () { t.remove(); }, kind === "bad" ? 6500 : 3200);
  }
  function initial(name) { return (name || "?").trim().charAt(0).toUpperCase() || "?"; }
  function avatar(url, name) {
    var a = h("div", { class: "ava" });
    if (url) a.appendChild(h("img", { src: url, alt: "", loading: "lazy", referrerpolicy: "no-referrer" }));
    else a.textContent = initial(name);
    return a;
  }

  /* ---------- API ---------- */
  function api(action, params, body) {
    var url = API + "?action=" + encodeURIComponent(action), k;
    for (k in (params || {})) url += "&" + k + "=" + encodeURIComponent(params[k]);
    if (S.clone && action !== "me") url += "&clone_id=" + encodeURIComponent(S.clone);
    var opts = { headers: {}, cache: "no-store" }, sidUsed = S.sid;
    if (S.sid) opts.headers.Authorization = "Bearer " + S.sid;
    if (body) { opts.method = "POST"; opts.headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(Object.assign({ action: action }, S.clone && action !== "me" ? { clone_id: S.clone } : {}, body)); }
    return fetch(url, opts).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (j) {
        if (r.status === 401 && sidUsed !== S.sid) throw new Error("401");      // a late answer for a session we already left (e.g. support mode just ended): never sign the owner out for it
        if (r.status === 401 && S.support) { leaveSupport(j.message || "Support mode ended."); throw new Error("401"); }
        if (r.status === 401) { signedOut("Your session expired. Sign in again."); throw new Error("401"); }
        if (!r.ok || j.ok === false) { var e = new Error(j.message || "Something went wrong."); e.status = r.status; e.payload = j; throw e; }
        return j;
      });
    }, function () { throw new Error("Can't reach the server. Check your connection."); });
  }
  /* ---------- owner support mode ---------- */
  var supTimer = null;
  function supportHome() { return "#/" + (S.support && S.support.clone_id ? "c/" + S.support.clone_id + "/" : "") + "g/" + (S.support ? S.support.guild_id : ""); }
  function renderSupportBanner() {
    var old = document.getElementById("support-banner");
    if (old) old.remove();
    clearInterval(supTimer);
    document.body.classList.toggle("in-support", !!(S.support && S.support.id));
    if (!S.support || !S.support.id) return;
    var t0 = Date.now(), total = (S.support.seconds_left || 0) * 1000, left = h("b", { class: "sb-left" });
    function tick() {
      var ms = Math.max(0, total - (Date.now() - t0)), m = Math.floor(ms / 60000), s2 = Math.floor(ms / 1000) % 60;
      left.textContent = m + ":" + (s2 < 10 ? "0" : "") + s2 + " left";
      if (ms <= 0) { clearInterval(supTimer); api("me").catch(function () {}); }     // the server decides; this just makes it notice at once
    }
    var exit = h("button", { class: "btn sm sb-exit", type: "button", text: "Exit Support Mode" });
    exit.addEventListener("click", function () { exit.disabled = true; exitSupport(); });
    var info = h("div", { class: "sb-info" },
      h("strong", { class: "sb-title", text: "OWNER SUPPORT MODE ACTIVE" }),
      h("span", { class: "sb-item", text: "Server: " + S.support.guild_name + " (" + S.support.guild_id + ")" }),
      h("span", { class: "sb-item", text: "Bot: " + S.support.bot_name + (S.support.clone_id ? " (clone #" + S.support.clone_id + ")" : "") }),
      h("span", { class: "sb-item", text: "Customer: " + (S.support.customer_name || "unknown") + " (" + S.support.customer_id + ")" }));
    var toggle = h("button", { class: "sb-toggle", type: "button", "aria-expanded": "false", title: "Show support session details", text: "SUPPORT" });
    var bar = h("div", { id: "support-banner", class: "support-banner", role: "status" }, info, h("div", { class: "sb-row" }, toggle, left, exit));
    toggle.addEventListener("click", function () { var o = bar.classList.toggle("open"); toggle.setAttribute("aria-expanded", String(o)); });
    document.body.appendChild(bar);
    tick(); supTimer = setInterval(tick, 1000);
  }
  function loadMe(me) { S.user = me.user; S.servers = me.servers; S.unread = me.unread || 0; S.msgUnread = me.msg_unread || 0; S.isOwner = !!me.is_owner; S.ownerSections = me.owner_sections || []; }
  function enterSupport(r) {            // called by the owner page with the owner_support_start reply
    sessionStorage.setItem(KEY_SUP, r.support_sid);
    S.sid = r.support_sid; S.support = r.support; S.guild = null; S.meta = null; S.clone = null;
    return api("me").then(function (me) {
      loadMe(me); S.support = me.support; renderSupportBanner(); renderHeader();
      if (location.hash === r.path) route(); else location.hash = r.path;
    });
  }
  function leaveSupport(msg) {          // back to the owner's OWN session (still in localStorage), or to sign-in if it is gone
    if (!S.support) return;
    sessionStorage.removeItem(KEY_SUP); S.support = null; S.guild = null; S.meta = null; S.clone = null;
    S.sid = localStorage.getItem(KEY); renderSupportBanner();
    if (msg) toast(msg);
    if (!S.sid) { renderHeader(); return renderLogin(); }
    api("me").then(function (me) { loadMe(me); renderHeader(); if (location.hash === "#/owner/support") route(); else location.hash = "#/owner/support"; }).catch(function () {});
  }
  function exitSupport() {
    api("support_exit", {}, {}).catch(function () {}).then(function () { leaveSupport("Support mode ended."); });
  }
  var SUPPORT_HIDDEN = /\/(moderation|xp|warns|analytics|giveaways|raid|applications|tickethistory|audit|billing|support)$/;

  function signedOut(msg) {
    localStorage.removeItem(KEY); S.sid = S.user = S.servers = null; S.guild = null; S.unread = 0; S.msgUnread = 0; S.isOwner = false; S.ownerSections = []; S.inbox = null;
    renderHeader(); renderLogin(msg);
  }

  /* ---------- "More" links: Developer, Level tiers and Drop box live in the sidebars, not the top bar ---------- */
  var MORE = [["#/dev", "code", "Developer mode"], ["#/tiers", "trophy", "Level tiers"], ["#/inbox", "mail", "Drop box"]];
  function moreLink(m) {
    return h("a", { href: m[0], "data-q": m[2].toLowerCase(), "aria-current": location.hash === m[0] ? "page" : null }, icon(m[1]), h("span", { text: m[2] }),
      m[0] === "#/inbox" ? h("span", { class: "badge-n inbox-badge", text: S.unread > 99 ? "99+" : String(S.unread), hidden: S.unread ? null : "hidden" }) : null);
  }
  function addMore(nav, skip) {
    if (S.support) return;
    nav.appendChild(h("div", { class: "grp", text: "More" }));
    MORE.forEach(function (m) { if (m[0] !== skip) nav.appendChild(moreLink(m)); });
  }
  function paintUnread() {
    var n = S.unread || 0;
    document.querySelectorAll(".inbox-badge").forEach(function (b) { b.textContent = n > 99 ? "99+" : String(n); b.hidden = !n; });
    menuBtn.classList.toggle("has-unread", !!n && !S.support);
  }

  /* ---------- header ---------- */
  function renderHeader() {
    hdrRight.textContent = "";
    paintUnread();
    var inGuild = /^#\/g\//.test(location.hash);
    menuBtn.hidden = !(S.user && (inGuild || /^#\/(owner|me|dev|bots)/.test(location.hash)));
    if (!S.user) return;
    if (S.support) { hdrRight.appendChild(h("span", { class: "muted", text: "Owner support mode" })); return; }
    if (S.ownerSections && S.ownerSections.length) hdrRight.appendChild(h("a", { class: "btn sm ghost", href: "#/owner", text: "Owner" }));
    hdrRight.appendChild(h("a", { class: "btn sm ghost", href: "#/me", text: "My account" }));
    hdrRight.appendChild(h("div", { class: "user" }, h("img", { src: S.user.avatar_url, alt: "" }), h("span", { text: S.user.username })));
  }
  menuBtn.addEventListener("click", function () { document.body.classList.toggle("menu"); });

  /* ---------- loading screen: logo with rotating rings ---------- */
  function bootEl(label, mini) {
    var c = function (cls, r, w, dash) { return svg("circle", { "class": "br " + cls, cx: 60, cy: 60, r: r, fill: "none", stroke: "currentColor", "stroke-width": w, "stroke-dasharray": dash }); };
    return h("div", { class: "boot" + (mini ? " mini" : ""), role: "status" },
      svg("svg", { "class": "boot-rings", viewBox: "0 0 120 120", "aria-hidden": "true" },
        svg("polygon", { "class": "bh", points: "115,60 87.5,107.6 32.5,107.6 5,60 32.5,12.4 87.5,12.4", fill: "none", stroke: "currentColor", "stroke-width": 2 }),
        c("r1", 46, 3, "70 18 30 14 110 20"), c("r2 rev", 35, 2, "20 6 6 6 90 8"), c("r3", 24, 4, "60 30 40 21"),
        svg("circle", { "class": "bc", cx: 60, cy: 60, r: 6, fill: "currentColor" })),
      h("span", { class: "boot-txt" }, label, h("span", { class: "dots" })),
      mini ? null : bootTip());
  }
  var TIPS = ["Tip: Level cards can be customised in Leveling.", "Tip: Auto-mod can ignore trusted roles.", "Tip: Set a log channel to see every mod action.",
    "Tip: Premium unlocks every current and future package.", "Tip: Your changes are saved to an audit trail."];
  function bootTip() {
    var i = Math.floor(Math.random() * TIPS.length), el = h("span", { class: "boot-tip", text: TIPS[i] });
    var t = setInterval(function () {
      if (!el.isConnected) { clearInterval(t); return; }
      el.classList.add("out");
      setTimeout(function () { i = (i + 1) % TIPS.length; el.textContent = TIPS[i]; el.classList.remove("out"); }, 250);
    }, 3200);
    return el;
  }

  function loadEl(label) { return bootEl(label || "Loading", true); }

  /* ---------- login ---------- */
  function ringsArt() {
    var c = function (cls, r, w, dash, s) { return svg("circle", { "class": cls, cx: 180, cy: 180, r: r, fill: "none", stroke: "currentColor", "stroke-width": w, "stroke-dasharray": dash, style: "--s:" + s }); };
    return svg("svg", { "class": "rings", viewBox: "0 0 360 360", "aria-hidden": "true" },
      svg("polygon", { points: "345,180 262.5,322.9 97.5,322.9 15,180 97.5,37.1 262.5,37.1", fill: "none", stroke: "currentColor", "stroke-width": 2.2 }),
      c("spin", 118, 8, "110 18 55 22 190 24 90 30", "26s"), c("spin rev", 96, 4, "40 8 12 8 200 10", "16s"),
      c("spin", 76, 11, "190 66 110 94", "10s"), c("spin rev", 142, 6, "1.6 8", "34s"),
      svg("circle", { "class": "pulse", cx: 180, cy: 180, r: 14, fill: "currentColor" }));
  }
  function renderLogin(msg) {
    document.body.classList.remove("menu");
    app.textContent = "";
    var err = h("p", { class: "err", role: "alert", text: msg || "" });
    app.appendChild(h("main", { id: "main", class: "center" }, h("div", { class: "login" },
      h("div", { class: "rv", style: "--i:0" }, ringsArt()),
      h("p", { class: "eyebrow rv", style: "--i:1", text: "Server control panel" }),
      h("h1", { class: "rv", style: "--i:2", text: "Run your server from one place." }),
      h("p", { class: "lead rv", style: "--i:3", text: "Sign in with Discord to configure welcome cards, verification, anti-raid, moderation, leveling and more. You only see servers where you can manage the server." }),
      h("a", { class: "btn primary rv", style: "--i:4", href: API + "?action=login", text: "Sign in with Discord" }),
      err,
      h("ul", { class: "rv", style: "--i:5" }, h("li", { text: "Live settings" }), h("li", { text: "No commands needed" }), h("li", { text: "Per-server access" })))));
    renderHeader();
  }

  function gpath(gid, rest) { return "#/" + (S.clone ? "c/" + S.clone + "/" : "") + "g/" + gid + (rest ? "/" + rest : ""); }

  /* ---------- servers ---------- */
  function renderServers() {
    document.body.classList.remove("menu"); renderHeader();
    var grid = h("div", { class: "grid" }, [1, 2, 3].map(function () { return h("div", { class: "skel" }); }));
    app.textContent = "";
    app.appendChild(h("main", { id: "main", class: "page" },
      h("div", { class: "page-head rv" }, h("p", { class: "eyebrow", text: "Welcome back, " + S.user.username }), h("h1", { text: "Choose a server" }),
        h("p", { class: "muted", text: "Servers where you have Manage Server. Pick one that has the bot (or one of your custom bots) to configure it." })), grid,
      h("nav", { class: "more-links", "aria-label": "More" }, MORE.map(moreLink))));
    var done = function (servers) {
      grid.textContent = "";
      if (!servers.length) {
        grid.appendChild(h("div", { class: "card empty", style: "grid-column:1/-1" }, h("h3", { text: "No servers yet" }),
          h("p", { class: "muted", text: "You need Manage Server in a Discord server to see it here." })));
        return;
      }
      servers.forEach(function (g, i) {
        // A server is manageable when the main bot OR any custom bot (clone) is in it; the main bot is never required.
        var hasClone = !!(g.clones && g.clones.length);
        var live = g.bot_present || hasClone;
        var target = g.bot_present ? gpath(g.id) : (hasClone ? "#/c/" + g.clones[0].clone_id + "/g/" + g.id : null);
        var statusText = g.bot_present ? "Bot online" : (hasClone ? (g.clones.length === 1 ? g.clones[0].name : "Custom bots") + " online" : "Bot not added");
        var inner = [h("div", { class: "srv-top" }, avatar(g.icon_url, g.name), h("div", null, h("h3", { text: g.name }),
          h("span", { class: "tag" }, h("i", { class: "dot " + (live ? "on live" : "off") }), statusText))),
          h("span", { class: "btn sm " + (live ? "primary" : "ghost"), text: live ? "Manage" : "Add the bot" })];
        var el = live
          ? h("a", { class: "card srv rv", style: "--i:" + i, href: target }, inner)
          : h("a", { class: "card srv rv", style: "--i:" + i, href: CFG.INVITE_URL + "&guild_id=" + g.id + "&disable_guild_select=true", target: "_blank", rel: "noopener" }, inner);
        grid.appendChild(el);
      });
    };
    if (S.servers) return done(S.servers);
    api("me").then(function (j) { S.servers = j.servers; S.user = j.user; S.unread = j.unread || 0; S.msgUnread = j.msg_unread || 0; S.isOwner = !!j.is_owner; S.ownerSections = j.owner_sections || []; renderHeader(); done(S.servers); })
      .catch(function (e) { if (e.message !== "401") { grid.textContent = ""; grid.appendChild(h("div", { class: "card empty", style: "grid-column:1/-1" }, h("p", { text: e.message }), h("button", { class: "btn sm", text: "Try again", onclick: renderServers }))); } });
  }

  /* ---------- guild shell ---------- */
  function mods() { return S.schema.modules; }
  function modById(id) { return mods().filter(function (m) { return m.id === id; })[0]; }
  function statusOf(id) { var s = S.guild && S.guild.status ? S.guild.status[id] : null; return s === true ? "on" : s === false ? "off" : ""; }

  function loadGuild(gid) {
    if (S.guild && S.guild.id === gid && S.guild.clone === S.clone && S.meta) return Promise.resolve();
    return Promise.all([api("guild", { guild_id: gid }), api("meta", { guild_id: gid })]).then(function (r) {
      S.guild = r[0].guild; S.guild.clone = S.clone; S.meta = r[1]; S.premium = !!S.guild.premium;
    });
  }
  function renderShell(gid, modId) {
    app.textContent = ""; renderHeader();
    var nav = h("nav", { class: "nav", "aria-label": "Settings" });
    var search = h("input", { type: "text", class: "search", placeholder: "Search settings", "aria-label": "Search settings", autocomplete: "off" });
    var signOut = h("button", { class: "btn sm ghost side-signout", text: S.support ? "Exit support mode" : "Sign out", onclick: function () {
      signOut.disabled = true;
      if (S.support) return exitSupport();
      api("logout", {}, {}).catch(function () {}).then(function () { signedOut(); });
    } });
    var side = h("aside", { class: "side", id: "side" },
      h("div", { class: "srvhead" }, avatar(S.guild.icon_url, S.guild.name), h("div", null, h("b", { text: S.guild.name }), S.clone && S.guild.bot_name ? h("small", { class: "muted", text: "via " + S.guild.bot_name }) : null, S.support ? null : h("a", { href: "#/", text: "Switch server" }))),
      search, nav, h("div", { class: "side-footer" }, h("div", { class: "side-account" }, avatar(S.user.avatar_url, S.user.username), h("span", { text: S.user.username })), signOut));
    function link(href, name, label, current, mod) {
      if (S.support && SUPPORT_HIDDEN.test(href)) return document.createDocumentFragment();
      return h("a", { href: href, "aria-current": current ? "page" : null, "data-q": (label + " " + ((mod && mod.desc) || "")).toLowerCase() },
        icon(name), h("span", { text: label }), mod && statusOf(mod.id) ? h("i", { class: "dot " + statusOf(mod.id), title: statusOf(mod.id) === "on" ? "Enabled" : "Disabled" }) : null);
    }
    nav.appendChild(link(gpath(gid), "home", "Overview", !modId));
    nav.appendChild(link(gpath(gid, "billing"), "star", "Premium & billing", modId === "billing"));
    nav.appendChild(link(gpath(gid, "moderation"), "gavel", "Moderation", modId === "moderation"));
    nav.appendChild(link(gpath(gid, "members"), "users", "Member manager", modId === "members"));
    nav.appendChild(link(gpath(gid, "bans"), "gavel", "Banned members", modId === "bans"));
    nav.appendChild(link(gpath(gid, "timeouts"), "gavel", "Timeouts", modId === "timeouts"));
    nav.appendChild(link(gpath(gid, "roles"), "shield-check", "Roles & permissions", modId === "roles"));
    nav.appendChild(link(gpath(gid, "channels"), "scroll", "Channels", modId === "channels"));
    nav.appendChild(link(gpath(gid, "cleanup"), "gavel", "Moderation tools", modId === "cleanup"));
    nav.appendChild(link(gpath(gid, "xp"), "star", "Members & XP", modId === "xp"));
    nav.appendChild(link(gpath(gid, "levelroles"), "shield-check", "Level rewards", modId === "levelroles"));
    nav.appendChild(link(gpath(gid, "reactionroles"), "users", "Reaction roles", modId === "reactionroles"));
    nav.appendChild(link(gpath(gid, "warns"), "gavel", "Warns & timeouts", modId === "warns"));
    nav.appendChild(link(gpath(gid, "analytics"), "chart", "Analytics", modId === "analytics"));
    nav.appendChild(link(gpath(gid, "giveaways"), "star", "Giveaways", modId === "giveaways"));
    nav.appendChild(link(gpath(gid, "audit"), "scroll", "Audit log", modId === "audit"));
    nav.appendChild(link(gpath(gid, "raid"), "siren", "Anti-raid review", modId === "raid"));
    nav.appendChild(link(gpath(gid, "schedules"), "scroll", "Scheduled messages", modId === "schedules"));
    nav.appendChild(link(gpath(gid, "autoresponders"), "bulb", "Auto-responders", modId === "autoresponders"));
    nav.appendChild(link(gpath(gid, "commands"), "code", "Custom commands", modId === "commands"));
    nav.appendChild(link(gpath(gid, "quarantine"), "shield-check", "Quarantine role", modId === "quarantine"));
    nav.appendChild(link(gpath(gid, "applications"), "scroll", "Applications", modId === "applications"));
    nav.appendChild(link(gpath(gid, "tickethistory"), "ticket", "Ticket history", modId === "tickethistory"));
    nav.appendChild(link(gpath(gid, "support"), "bulb", "Setup help", modId === "support"));
    nav.appendChild(h("div", { class: "grp", text: "Music" }));
    nav.appendChild(link(gpath(gid, "music"), "star", "Music library", modId === "music"));
    S.schema.categories.forEach(function (cat) {
      var list = mods().filter(function (m) { return m.category === cat; });
      if (!list.length) return;
      var group = h("details", { class: "nav-group", open: list.some(function (m) { return m.id === modId; }) });
      group.appendChild(h("summary", { class: "nav-category" }, h("span", { text: cat }), h("span", { class: "nav-chevron", "aria-hidden": "true" })));
      var items = h("div", { class: "nav-group-items" });
      list.forEach(function (m) { items.appendChild(link(gpath(gid, m.id), m.icon, m.title, m.id === modId, m)); });
      group.appendChild(items);
      nav.appendChild(group);
    });
    addMore(nav);
    search.addEventListener("input", function () {
      var q = search.value.trim().toLowerCase();
      nav.querySelectorAll("a").forEach(function (a) { a.style.display = !q || a.getAttribute("data-q").indexOf(q) > -1 ? "" : "none"; });
      nav.querySelectorAll(".nav-group").forEach(function (group) {
        var links = Array.prototype.slice.call(group.querySelectorAll("a"));
        var any = links.some(function (a) { return a.style.display !== "none"; });
        group.hidden = !any;
        if (q && any) group.open = true;
        if (!q && !links.some(function (a) { return a.getAttribute("aria-current") === "page"; })) group.open = false;
      });
    });
    var main = h("main", { id: "main", class: "main" });
    app.appendChild(h("div", { class: "shell" }, side, main));
    side.addEventListener("click", function (e) { if (e.target.closest("a")) document.body.classList.remove("menu"); });
    return main;
  }

  function renderOverview(gid, main) {
    var g = S.guild, on = 0, total = 0;
    mods().forEach(function (m) { var s = statusOf(m.id); if (s) { total++; if (s === "on") on++; } });
    function stat(v, l) { return h("div", { class: "card stat rv" }, h("b", { text: String(v) }), h("span", { text: l })); }
    var quick = h("div", { class: "quick" });
    var manage = h("div", { class: "quick" });
    [["members", "users", "Member manager", "Search members, change roles and nicknames, warn, time out, kick or ban."],
     ["bans", "gavel", "Banned members", "See who is banned, search by name or ID, unban or ban by ID."],
     ["timeouts", "gavel", "Timeouts", "See who is timed out and remove timeouts early."],
     ["roles", "shield-check", "Roles & permissions", "Create, edit and delete roles and set their permissions."],
     ["channels", "scroll", "Channels", "Create, edit, lock channels, set slowmode and permission overrides."],
     ["cleanup", "gavel", "Moderation tools", "Warning history, message list and bulk delete."]
    ].forEach(function (x, i) {
      manage.appendChild(h("div", { class: "card q rv", style: "--i:" + i }, icon(x[1]),
        h("div", { class: "grow" }, h("a", { href: gpath(gid, x[0]), text: x[2] }), h("small", { text: x[3] })),
        h("a", { class: "btn sm", href: gpath(gid, x[0]), text: "Open" })));
    });
    mods().forEach(function (m, i) {
      var isToggle = m.fields.length && m.fields[0].key === "enabled" && !m.no_quick;
      var row = h("div", { class: "card q rv", style: "--i:" + Math.min(i, 12) }, icon(m.icon),
        h("div", { class: "grow" }, h("a", { href: gpath(gid, m.id), text: m.title }), h("small", { text: m.desc })));
      if (isToggle) {
        var sw = h("button", { class: "switch", role: "switch", "aria-label": m.title, "aria-checked": String(statusOf(m.id) === "on") });
        sw.addEventListener("click", function () {
          var next = sw.getAttribute("aria-checked") !== "true"; sw.disabled = true;
          api("save", {}, { guild_id: gid, module: m.id, values: { enabled: next } }).then(function (r) {
            S.guild.status[m.id] = !!r.values.enabled; sw.setAttribute("aria-checked", String(!!r.values.enabled));
            toast(m.title + (r.values.enabled ? " is on" : " is off"), "ok");
            var d = document.querySelector('.nav a[href="' + gpath(gid, m.id) + '"] .dot'); if (d) d.className = "dot " + (r.values.enabled ? "on" : "off");
          }).catch(function (e) { toast(e.message, "bad"); }).then(function () { sw.disabled = false; });
        });
        row.appendChild(sw);
      } else row.appendChild(h("a", { class: "btn sm ghost", href: gpath(gid, m.id), text: "Open" }));
      quick.appendChild(row);
    });
    add(main, [
      h("div", { class: "page-head rv" }, h("p", { class: "crumb", text: "Overview" }), h("h1", { text: g.name })),
      h("div", { class: "stats" }, stat(g.members == null ? "–" : g.members.toLocaleString(), "Members"), stat(g.online == null ? "–" : g.online.toLocaleString(), "Online now"),
        stat(on + " / " + total, "Features on"), stat(g.premium ? "Active" : "Free", "Plan")),
      !g.premium ? h("div", { class: "notice rv" }, "Premium unlocks anti-raid filters, honeypot extras and more. ", h("a", { href: CFG.SITE_URL + "/pricing/", target: "_blank", rel: "noopener", text: "See plans" })) : null,
      gaAssistant(gid),
      h("h2", { text: "Server management" }),
      manage,
      h("h2", { text: "Quick controls" }), quick]);
  }

  /* ---------- module form ---------- */
  function same(a, b) { return JSON.stringify(a) === JSON.stringify(b); }
  function dirtyKeys() { return Object.keys(S.draft).filter(function (k) { return !same(S.draft[k], S.orig[k]); }); }

  function control(f, onChange) {
    var v = S.draft[f.key], locked = !S.premium && !!f.premium, el;
    function set(x) { S.draft[f.key] = x; onChange(); }
    if (f.type === "toggle") {
      el = h("button", { class: "switch", role: "switch", id: "f_" + f.key, "aria-checked": String(!!v), disabled: locked });
      el.addEventListener("click", function () { var n = el.getAttribute("aria-checked") !== "true"; el.setAttribute("aria-checked", String(n)); set(n); });
    } else if (f.type === "number") {
      el = h("input", { type: "number", id: "f_" + f.key, min: f.min, max: f.max, value: v == null ? "" : v, disabled: locked });
      el.addEventListener("input", function () { set(el.value === "" ? null : Number(el.value)); });
    } else if (f.type === "select") {
      el = h("select", { id: "f_" + f.key, disabled: locked });
      f.options.forEach(function (o) {
        var gated = !S.premium && f.premium_values && f.premium_values.indexOf(o[0]) > -1;
        var op = h("option", { value: String(o[0]), text: o[1], disabled: gated });
        if (String(o[0]) === String(v)) op.selected = true; el.appendChild(op);
      });
      el.addEventListener("change", function () { set(f.numeric ? Number(el.value) : el.value); });
    } else if (f.type === "text") {
      el = h("input", { type: "text", id: "f_" + f.key, value: v || "", maxlength: f.maxlen || 200, disabled: locked, autocomplete: "off" });
      el.addEventListener("input", function () { set(el.value); });
    } else if (f.type === "textarea" || f.type === "list") {
      var isList = f.type === "list", max = f.maxlen || 1000;
      var ta = h("textarea", { id: "f_" + f.key, disabled: locked, maxlength: isList ? null : max, spellcheck: "false" });
      ta.value = isList ? (v || []).join("\n") : (v || "");
      var cnt = h("div", { class: "count" });
      var upd = function () { cnt.textContent = isList ? ta.value.split("\n").filter(Boolean).length + " entries" : ta.value.length + " / " + max; };
      ta.addEventListener("input", function () { upd(); set(isList ? ta.value.split("\n").map(function (s) { return s.trim(); }).filter(Boolean) : ta.value); });
      upd(); el = h("div", null, ta, cnt);
    } else if (f.type === "color") {
      var pick = h("input", { type: "color", "aria-label": f.label + " picker", value: /^#[0-9a-f]{6}$/i.test(v || "") ? v : "#5865f2", disabled: locked });
      var hex = h("input", { type: "text", id: "f_" + f.key, value: v || "", maxlength: 7, placeholder: "#5865F2", disabled: locked, autocomplete: "off" });
      pick.addEventListener("input", function () { hex.value = pick.value; set(pick.value); });
      hex.addEventListener("input", function () { if (/^#[0-9a-f]{6}$/i.test(hex.value)) pick.value = hex.value; set(hex.value); });
      el = h("div", { class: "colorrow" }, pick, hex);
    } else if (f.type === "channel" || f.type === "role") {
      var items = f.type === "role" ? S.meta.roles : (S.meta.channels[f.kind || "text"] || []);
      el = h("select", { id: "f_" + f.key, disabled: locked }, h("option", { value: "", text: "Not set" }));
      var seen = false;
      items.forEach(function (c) {
        var pre = f.type === "role" ? "@ " : f.kind === "voice" ? "~ " : f.kind === "category" ? "" : "# ";
        var op = h("option", { value: c.id, text: pre + c.name });
        if (c.id === v) { op.selected = true; seen = true; } el.appendChild(op);
      });
      if (v && !seen) { var gone = h("option", { value: v, text: "(deleted " + f.type + ")" }); gone.selected = true; el.appendChild(gone); }
      el.addEventListener("change", function () { set(el.value || null); });
    }
    return el;
  }

  function renderModule(gid, m, main) {
    S.mod = m.id;
    var bar = h("div", { class: "savebar", role: "region", "aria-label": "Unsaved changes" });
    var msg = h("p", { text: "Unsaved changes" });
    var saveBtn = h("button", { class: "btn sm primary", text: "Save changes" });
    var resetBtn = h("button", { class: "btn sm ghost", text: "Discard" });
    bar.appendChild(msg); bar.appendChild(resetBtn); bar.appendChild(saveBtn);
    var form = h("div", { class: "card fields rv" });
    var designer = m.designer === "welcome" ? makeWelcomePreview(gid) : null;
    var actionBtns = [], actionNote = h("p", { class: "help", text: "" });
    var actionsCard = m.actions ? h("div", { class: "card actions rv" }, h("h2", { text: "Actions" }),
      m.actions.map(function (a) {
        var b = h("button", { class: "btn sm", text: a.label });
        b.addEventListener("click", function () {
          b.classList.add("busy"); b.disabled = true;
          api("bot_action", {}, { guild_id: gid, id: a.id }).then(function (r) { toast(r.message, "ok"); })
            .catch(function (e) { toast(e.message, "bad"); })
            .then(function () { b.classList.remove("busy"); refresh(); });
        });
        actionBtns.push(b);
        return h("div", { class: "action" }, h("div", { class: "grow" }, h("b", { text: a.label }), h("p", { class: "help", text: a.help })), b);
      }), actionNote) : null;

    var fileIn = h("input", { type: "file", accept: "application/json,.json", style: "display:none", "aria-hidden": "true" });
    function toolBtn(label, fn) {
      var b = h("button", { class: "btn sm ghost", text: label });
      b.addEventListener("click", function () { b.classList.add("busy"); b.disabled = true; Promise.resolve().then(fn).catch(function (e) { toast(e.message, "bad"); }).then(function () { b.classList.remove("busy"); b.disabled = false; }); });
      return b;
    }
    var toolsRow = h("div", { class: "card actions rv" }, h("h2", { text: "Backup and reset" }),
      h("div", { class: "action" }, h("div", { class: "grow" }, h("b", { text: "Export or import" }),
        h("p", { class: "help", text: "Download this page's settings as a file, or load a file into the form. Importing only fills the form: nothing changes until you press Save." })),
        toolBtn("Export", function () {
          return api("export", { guild_id: gid, module: m.id }).then(function (r) {
            var a = h("a", { href: URL.createObjectURL(new Blob([JSON.stringify(r.file, null, 2)], { type: "application/json" })), download: r.filename });
            document.body.appendChild(a); a.click(); a.remove(); setTimeout(function () { URL.revokeObjectURL(a.href); }, 1000);
          });
        }),
        toolBtn("Import", function () { fileIn.value = ""; fileIn.click(); })),
      h("div", { class: "action" }, h("div", { class: "grow" }, h("b", { text: "Reset to defaults" }),
        h("p", { class: "help", text: "Puts every setting on this page back to factory settings. It's saved straight away and recorded in the audit log." })),
        toolBtn("Reset", function () {
          return api("reset", {}, { guild_id: gid, module: m.id }).then(function (r) {
            S.orig = r.values; S.draft = JSON.parse(JSON.stringify(r.values)); S.errors = {};
            if ("enabled" in r.values) S.guild.status[m.id] = !!r.values.enabled;
            build();
            toast("Reset " + m.title + (r.left_alone && r.left_alone.length ? ". Left as they were: " + r.left_alone.join(", ") : ""), "ok");
          });
        })), fileIn);
    fileIn.addEventListener("change", function () {
      var f = fileIn.files && fileIn.files[0];
      if (!f) return;
      if (f.size > 48 * 1024) { toast("That file is too big to be a settings file.", "bad"); return; }
      f.text().then(function (txt) {
        var data; try { data = JSON.parse(txt); } catch (e) { throw new Error("That file isn't valid JSON."); }
        return api("import_check", {}, { guild_id: gid, module: m.id, data: data });
      }).then(function (r) {
        Object.keys(r.values).forEach(function (k) { S.draft[k] = r.values[k]; });
        build();
        var n = Object.keys(r.values).length;
        toast("Loaded " + n + (n === 1 ? " setting" : " settings") + " into the form. Review and Save." + (r.skipped.length ? " Skipped " + r.skipped.length + ": " + r.skipped.slice(0, 2).join("; ") + (r.skipped.length > 2 ? "…" : "") : ""), r.skipped.length ? "bad" : "ok");
      }).catch(function (e) { toast(e.message, "bad"); });
    });

    function refresh() {
      if (designer) designer.update();
      if (actionsCard) {
        var dirty = dirtyKeys().length > 0;
        actionBtns.forEach(function (b) { b.disabled = dirty; });
        actionNote.textContent = dirty ? "Save your changes first. Actions use your saved settings." : "";
      }
      var keys = dirtyKeys();
      form.querySelectorAll(".field").forEach(function (row) { row.classList.toggle("chg", keys.indexOf(row.getAttribute("data-key")) > -1); });
      msg.textContent = keys.length + (keys.length === 1 ? " unsaved change" : " unsaved changes");
      bar.classList.toggle("show", keys.length > 0);
    }
    function build() {
      form.textContent = "";
      m.fields.forEach(function (f) {
        var locked = !S.premium && !!f.premium;
        var row = h("div", { class: "field", "data-key": f.key },
          h("div", null, h("label", { for: "f_" + f.key }, f.label, locked ? h("span", { class: "badge", text: "Premium" }) : null),
            f.help ? h("p", { class: "help", text: f.help }) : null,
            S.errors[f.key] ? h("p", { class: "msg", role: "alert", text: S.errors[f.key] }) : null),
          control(f, refresh));
        form.appendChild(row);
      });
      refresh();
    }
    resetBtn.addEventListener("click", function () { S.draft = JSON.parse(JSON.stringify(S.orig)); S.errors = {}; build(); });
    saveBtn.addEventListener("click", function () {
      var keys = dirtyKeys(), vals = {};
      if (!keys.length) return;
      keys.forEach(function (k) { vals[k] = S.draft[k]; });
      /* The server flips a welcome card to the plain style when a colour is saved without a card type.
         Send the card type explicitly so what you saved is what the preview showed. */
      if (m.id === "welcome" && (("accent_color" in vals) || ("background_color" in vals)) && !("use_template" in vals)) vals.use_template = !!S.draft.use_template;
      saveBtn.classList.add("busy"); S.errors = {};
      api("save", {}, { guild_id: gid, module: m.id, values: vals }).then(function (r) {
        S.orig = r.values; S.draft = JSON.parse(JSON.stringify(r.values));
        if ("enabled" in r.values) { S.guild.status[m.id] = !!r.values.enabled; var d = document.querySelector('.nav a[aria-current="page"] .dot'); if (d) d.className = "dot " + (r.values.enabled ? "on" : "off"); }
        build(); toast("Saved " + m.title, "ok");
      }).catch(function (e) {
        var errs = (e.payload && e.payload.errors) || [e.message];
        toast(errs[0], "bad");
        errs.forEach(function (t) { m.fields.forEach(function (f) { if (t.indexOf(f.label + ":") === 0) S.errors[f.key] = t.slice(f.label.length + 1).trim(); }); });
        build();
      }).then(function () { saveBtn.classList.remove("busy"); });
    });

    add(main, [
      h("div", { class: "panel-head rv" }, h("div", null, h("p", { class: "crumb", text: m.category }), h("h1", { text: m.title }), h("p", { class: "muted", text: m.desc })),
        h("a", { class: "btn sm ghost", href: gpath(gid), text: "Overview" })),
      m.note ? h("div", { class: "notice rv" }, m.note) : null,
      !S.premium && m.fields.some(function (f) { return f.premium || f.premium_values; })
        ? h("div", { class: "notice rv" }, "Some options here are Premium. ", h("a", { href: CFG.SITE_URL + "/pricing/", target: "_blank", rel: "noopener", text: "See plans" })) : null,
      designer ? designer.el : null, actionsCard, form, toolsRow, bar]);
    form.appendChild(h("div", { class: "skel", style: "height:160px" }));
    api("config", { guild_id: gid, module: m.id }).then(function (r) {
      S.premium = !!r.premium; S.orig = r.values; S.draft = JSON.parse(JSON.stringify(r.values)); S.errors = {}; build();
    }).catch(function (e) { if (e.message !== "401") { form.textContent = ""; form.appendChild(h("p", { text: e.message })); } });
  }

  /* ---------- drop box + announcements ---------- */
  var KIND_LABEL = { info: "Info", update: "Update", warning: "Warning", maintenance: "Maintenance" };
  function when(iso) { try { return new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }); } catch (e) { return ""; } }
  function setUnread(n) { S.unread = Math.max(0, n); renderHeader(); }

  function showAnnouncements() {
    var box = document.getElementById("announce");
    if (!box) { box = h("div", { id: "announce", class: "announce", role: "region", "aria-label": "Announcements" }); document.getElementById("hdr").after(box); }
    box.textContent = "";
    if (!S.sid) return;
    api("dropbox").then(function (j) {
      S.inbox = j.messages; setUnread(j.unread);
      box.textContent = "";
      j.messages.filter(function (m) { return m.announce && !m.read; }).slice(0, 3).forEach(function (m) {
        var row = h("div", { class: "ann " + m.kind },
          h("div", { class: "grow" }, h("b", { text: m.title }), h("span", { text: " " + m.body })),
          h("button", { class: "btn sm ghost", text: "Dismiss", onclick: function () {
            api("dropbox_read", {}, { id: m.id }).then(function () { row.remove(); setUnread(S.unread - 1); }).catch(function (e) { toast(e.message, "bad"); });
          } }));
        box.appendChild(row);
      });
    }).catch(function () {});
  }

  function renderComposer(onSent) {
    var title = h("input", { type: "text", maxlength: 100, placeholder: "Title", "aria-label": "Title", autocomplete: "off" });
    var body = h("textarea", { maxlength: 2000, placeholder: "Message to every dashboard admin", "aria-label": "Message", spellcheck: "true" });
    var kind = h("select", { "aria-label": "Type" }, Object.keys(KIND_LABEL).map(function (k) { return h("option", { value: k, text: KIND_LABEL[k] }); }));
    var expiry = h("select", { "aria-label": "Expires" }, [["", "Never expires"], ["24", "In 1 day"], ["168", "In 7 days"], ["720", "In 30 days"]].map(function (o) { return h("option", { value: o[0], text: o[1] }); }));
    var ann = h("input", { type: "checkbox", id: "annchk" });
    var aud = h("select", { "aria-label": "Audience" }, [["all", "Every dashboard admin"], ["premium", "Premium servers only"], ["min_members", "Servers over N members"], ["guild", "One server"]].map(function (o) { return h("option", { value: o[0], text: o[1] }); }));
    var minM = h("input", { type: "number", min: 1, max: 10000000, placeholder: "Minimum members", "aria-label": "Minimum members", style: "display:none" });
    var gid = h("input", { type: "text", inputmode: "numeric", maxlength: 20, placeholder: "Server ID", "aria-label": "Server ID", autocomplete: "off", style: "display:none" });
    var push = h("input", { type: "checkbox", id: "pushchk" });
    function syncAud() { minM.style.display = aud.value === "min_members" ? "" : "none"; gid.style.display = aud.value === "guild" ? "" : "none"; }
    aud.addEventListener("change", syncAud);
    var send = h("button", { class: "btn primary", text: "Send" });
    send.addEventListener("click", function () {
      if (!title.value.trim() || !body.value.trim()) return toast("Add a title and a message.", "bad");
      var who = aud.value === "all" ? "every admin who uses the dashboard" : "the owners of the matching servers";
      send.classList.add("busy");
      api("dropbox_send", {}, { title: title.value, body: body.value, kind: kind.value, announce: ann.checked,
        expires_hours: expiry.value ? Number(expiry.value) : null, push_dm: push.checked, audience: aud.value,
        min_members: aud.value === "min_members" ? Number(minM.value) : null, target_guild_id: aud.value === "guild" ? gid.value.trim() : null })
        .then(function (j) { toast(j.recipients ? "Sent to " + j.recipients + " server owner" + (j.recipients === 1 ? "" : "s") : "Sent to the drop box", "ok"); title.value = body.value = ""; ann.checked = push.checked = false; onSent(); })
        .catch(function (e) { toast(e.message, "bad"); }).then(function () { send.classList.remove("busy"); });
    });
    return h("div", { class: "card composer rv" }, h("h2", { text: "Send a message" }),
      h("p", { class: "muted", text: "Appears in the drop box. Pick an audience to target server owners, and tick DM to also message them on Discord. Targeted messages reach server owners only." }),
      title, body, h("div", { class: "row" }, kind, expiry, h("label", { class: "chk", for: "annchk" }, ann, " Also show as banner")),
      h("div", { class: "row" }, aud, minM, gid, h("label", { class: "chk", for: "pushchk" }, push, " Also DM server owners")), send);
  }

  function renderInbox() {
    document.body.classList.remove("menu"); S.mod = null; renderHeader();
    var list = h("div", { class: "inbox" }, h("div", { class: "skel", style: "height:120px" }));
    var parts = [h("div", { class: "page-head rv" }, h("p", { class: "eyebrow", text: "Messages from the PRIME platform team" }), h("h1", { text: "Drop box" }),
      h("div", null, h("a", { class: "btn sm ghost", href: "#/", text: "Back to servers" }), " ",
        h("button", { class: "btn sm ghost", text: "Mark all read", onclick: function () {
          api("dropbox_read", {}, {}).then(function () { setUnread(0); load(); }).catch(function (e) { toast(e.message, "bad"); });
        } })))];
    if (S.isOwner) parts.push(renderComposer(function () { load(); }));
    parts.push(list);
    app.textContent = "";
    app.appendChild(h("main", { id: "main", class: "page" }, parts));
    function load() {
      api("dropbox").then(function (j) {
        S.inbox = j.messages; setUnread(j.unread); list.textContent = "";
        if (!j.messages.length) return list.appendChild(h("div", { class: "card empty" }, h("h3", { text: "Nothing here yet" }), h("p", { class: "muted", text: "Announcements from the team will show up here." })));
        j.messages.forEach(function (m, i) {
          var card = h("div", { class: "card msg " + m.kind + (m.read ? "" : " unread") + " rv", style: "--i:" + Math.min(i, 10) },
            h("div", { class: "msg-top" }, h("span", { class: "tag", text: KIND_LABEL[m.kind] || "Info" }), !m.read ? h("i", { class: "dot on", title: "Unread" }) : null, h("small", { text: when(m.created_at) })),
            h("h3", { text: m.title }), h("p", { class: "msgbody", text: m.body }));
          var actions = h("div", { class: "msg-actions" });
          if (!m.read) actions.appendChild(h("button", { class: "btn sm ghost", text: "Mark read", onclick: function () {
            api("dropbox_read", {}, { id: m.id }).then(load).catch(function (e) { toast(e.message, "bad"); });
          } }));
          if (S.isOwner) {
            var dl = h("small", { class: "muted" });
            actions.appendChild(h("button", { class: "btn sm ghost", text: "Delivery", onclick: function () {
              api("dropbox_delivery", { id: m.id }).then(function (d) {
                dl.textContent = " " + (d.reads || 0) + " read, " + (d.sent || 0) + " DM sent, " + (d.pending || 0) + " pending, " + (d.failed || 0) + " failed (closed DMs)";
              }).catch(function (e) { toast(e.message, "bad"); });
            } }));
            actions.appendChild(dl);
          }
          if (S.isOwner) actions.appendChild(h("button", { class: "btn sm ghost danger", text: "Delete for everyone", onclick: function () {
            api("dropbox_delete", {}, { id: m.id }).then(load).catch(function (e) { toast(e.message, "bad"); });
          } }));
          card.appendChild(actions); list.appendChild(card);
        });
      }).catch(function (e) { if (e.message !== "401") { list.textContent = ""; list.appendChild(h("p", { text: e.message })); } });
    }
    load();
  }

  /* ---------- welcome card designer (live preview) ---------- */
  function makeWelcomePreview(gid) {
    var img = h("img", { alt: "Welcome card preview", class: "pv-img" });
    var note = h("p", { class: "muted pv-note" }, loadEl("Loading preview"));
    var box = h("div", { class: "card preview rv" },
      h("div", { class: "pv-head" }, h("h2", { text: "Live preview" }), h("small", { text: "Rendered with your name and avatar" })),
      h("div", { class: "pv-stage" }, img), note);
    var timer = null, seq = 0, lastKey = "", hex = /^#[0-9a-f]{6}$/i;
    function update() {
      var d0 = S.draft, key = JSON.stringify([d0.card_theme, d0.avatar_shape, d0.use_template, d0.background_color, d0.accent_color]);
      if (key === lastKey) return;
      lastKey = key; clearTimeout(timer);
      timer = setTimeout(function () {
        var d = S.draft, my = ++seq;
        box.classList.add("busy");
        api("welcome_preview", { guild_id: gid, theme: d.card_theme || "wolf", shape: d.avatar_shape || "circle", use_template: d.use_template === false ? "0" : "1",
          bg: hex.test(d.background_color || "") ? d.background_color : "#2b2d31", accent: hex.test(d.accent_color || "") ? d.accent_color : "#5865F2" })
          .then(function (r) { if (my !== seq) return; img.src = r.image; img.classList.add("ready"); note.textContent = ""; })
          .catch(function (e) {
            if (my !== seq || e.message === "401") return;
            if (e.status === 429) { lastKey = ""; setTimeout(update, 1600); return; }
            note.textContent = e.message;
          }).then(function () { if (my === seq) box.classList.remove("busy"); });
      }, 500);
    }
    return { el: box, update: update };
  }

  /* ---------- audit log ---------- */
  function fmtVal(f, v) {
    if (v == null || v === "") return "not set";
    if (f && f.type === "toggle") return v ? "On" : "Off";
    if (f && (f.type === "channel" || f.type === "role")) {
      var pool = f.type === "role" ? S.meta.roles : [].concat(S.meta.channels.text, S.meta.channels.voice, S.meta.channels.category);
      var hit = pool.filter(function (c) { return c.id === String(v); })[0];
      return hit ? (f.type === "role" ? "@" : "#") + hit.name : "(deleted " + f.type + ")";
    }
    if (f && f.type === "select") { var o = (f.options || []).filter(function (x) { return String(x[0]) === String(v); })[0]; return o ? o[1] : String(v); }
    if (Array.isArray(v)) return v.length ? v.slice(0, 5).join(", ") + (v.length > 5 ? " … +" + (v.length - 5) : "") : "empty list";
    return String(v);
  }
  function renderAudit(gid, main) {
    var list = h("div", { class: "audit" }), moreBtn = h("button", { class: "btn sm ghost", text: "Load more", hidden: true });
    var filter = h("select", { "aria-label": "Filter by area" }, h("option", { value: "", text: "All areas" }), mods().map(function (m) { return h("option", { value: m.id, text: m.title }); }));
    var cursor = null;
    function load(reset) {
      if (reset) { list.textContent = ""; cursor = null; list.appendChild(h("div", { class: "skel", style: "height:90px" })); }
      var params = { guild_id: gid }; if (cursor) params.before = cursor; if (filter.value) params.module = filter.value;
      api("audit", params).then(function (r) {
        if (reset) list.textContent = "";
        if (!r.entries.length && reset) list.appendChild(h("div", { class: "card empty" }, h("h3", { text: "No changes yet" }), h("p", { class: "muted", text: "Changes saved from this dashboard will be listed here." })));
        r.entries.forEach(function (e) {
          var m = modById(e.module), title = m ? m.title : e.module;
          var rows = Object.keys(e.changes || {}).map(function (k) {
            var f = m ? m.fields.filter(function (x) { return x.key === k; })[0] : null, c = e.changes[k];
            return h("li", null, h("b", { text: (f ? f.label : k) + ": " }), h("span", { class: "old", text: fmtVal(f, c.from) }), " → ", h("span", { class: "new", text: fmtVal(f, c.to) }));
          });
          list.appendChild(h("div", { class: "card entry rv" }, h("div", { class: "entry-top" }, h("b", { text: e.user_name }), h("span", { class: "tag", text: title }), h("small", { text: when(e.created_at) })), h("ul", null, rows)));
        });
        if (r.entries.length) cursor = r.entries[r.entries.length - 1].id;
        moreBtn.hidden = !r.more;
      }).catch(function (e) { if (e.message !== "401") { list.textContent = ""; list.appendChild(h("p", { text: e.message })); } });
    }
    filter.addEventListener("change", function () { load(true); });
    moreBtn.addEventListener("click", function () { load(false); });
    add(main, [h("div", { class: "panel-head rv" }, h("div", null, h("p", { class: "crumb", text: "Server" }), h("h1", { text: "Audit log" }),
        h("p", { class: "muted", text: "Who changed which setting, and when. Kept for 180 days. Changes made with slash commands in Discord are not listed." })), filter),
      list, h("div", { class: "more" }, moreBtn)]);
    load(true);
  }

  /* ---------- music library (read-only: what's streamable on the website) ---------- */
  function renderMusic(gid, main) {
    var list = h("div", { class: "audit" });
    add(main, [h("div", { class: "panel-head rv" }, h("div", null, h("p", { class: "crumb", text: "Music" }), h("h1", { text: "Music library" }),
      h("p", { class: "muted", text: "Tracks you can stream from our website. In Discord, run /music or just ask the AI what music is available." }))), list]);
    list.appendChild(h("div", { class: "skel", style: "height:90px" }));
    api("music", { guild_id: gid }).then(function (r) {
      list.textContent = "";
      if (!r.tracks.length) { list.appendChild(h("div", { class: "card empty" }, h("h3", { text: "No tracks yet" }), h("p", { class: "muted", text: "New music appears on the website first." }))); }
      r.tracks.sort(function (a, b) { return (b.featured === true) - (a.featured === true); });
      r.tracks.forEach(function (t) {
        list.appendChild(h("div", { class: "card entry rv" + (t.featured ? " music-featured" : "") }, h("div", { class: "entry-top" }, h("b", { text: t.title }), t.featured ? h("span", { class: "tag music-badge", text: "New banger" }) : null, t.genre ? h("span", { class: "tag", text: t.genre }) : null),
          h("p", { class: "muted", text: t.artist || "" }),
          h("a", { class: "btn sm primary", href: t.link, target: "_blank", rel: "noopener noreferrer", text: "Stream" })));
      });
      list.appendChild(h("div", { class: "more" }, h("a", { class: "btn sm ghost", href: r.page, target: "_blank", rel: "noopener noreferrer", text: "Open the Music page" })));
    }).catch(function (e) { if (e.message !== "401") { list.textContent = ""; list.appendChild(h("p", { text: e.message })); } });
  }

  /* ---------- anti-raid review ---------- */
  function ago(ms) {
    var d = Math.max(0, (Date.now() - ms) / 86400000);
    return d < 1 ? "under a day" : d < 60 ? Math.floor(d) + " days" : d < 730 ? Math.floor(d / 30) + " months" : Math.floor(d / 365) + " years";
  }
  function renderRaid(gid, main) {
    var list = h("div", { class: "audit" }), note = h("p", { class: "muted", text: "" });
    var head = h("div", { class: "panel-head rv" }, h("div", null, h("p", { class: "crumb", text: "Security" }), h("h1", { text: "Anti-raid review" }),
      h("p", { class: "muted", text: "People the anti-raid is holding in quarantine. Release them, kick them, or ban them." })),
      h("a", { class: "btn sm ghost", href: gpath(gid), text: "Overview" }));
    add(main, [head, h("div", { class: "card rv" }, note, list)]);
    list.appendChild(h("div", { class: "skel", style: "height:80px" }));
    function act(p, op, row, btns) {
      if (op === "ban" && !window.confirm("Ban " + p.name + "? This can't be undone from here.")) return;
      btns.forEach(function (b) { b.disabled = true; });
      api("raid_action", {}, { guild_id: gid, user_id: p.user_id, op: op }).then(function (r) {
        toast(r.message, "ok"); row.remove(); if (!list.children.length) load();
      }).catch(function (e) { toast(e.message, "bad"); btns.forEach(function (b) { b.disabled = false; }); });
    }
    function load() {
      api("raid_review", { guild_id: gid }).then(function (r) {
        list.textContent = "";
        note.textContent = r.total > r.people.length ? "Showing the oldest " + r.people.length + " of " + r.total + "." : "";
        if (!r.people.length) { list.appendChild(h("p", { class: "muted", text: "Nobody is waiting for review." })); return; }
        r.people.forEach(function (p) {
          var btns = [h("button", { class: "btn sm", text: "Release" }), h("button", { class: "btn sm ghost", text: "Kick" }), h("button", { class: "btn sm ghost", text: "Ban" })];
          var row = h("div", { class: "action" }, avatar(p.avatar_url, p.name),
            h("div", { class: "grow" }, h("b", { text: p.name }),
              h("p", { class: "help", text: "Account " + ago(p.account_created_ms) + " old" + (p.in_server ? "" : " · already left") + (p.reason ? " · " + p.reason : "") })),
            btns);
          btns[0].addEventListener("click", function () { act(p, "approve", row, btns); });
          btns[1].addEventListener("click", function () { act(p, "kick", row, btns); });
          btns[2].addEventListener("click", function () { act(p, "ban", row, btns); });
          list.appendChild(row);
        });
      }).catch(function (e) { list.textContent = ""; list.appendChild(h("p", { class: "muted", text: e.message })); });
    }
    load();
  }

  function fmtWhen(iso) { try { return new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }); } catch (e) { return ""; } }
  /* ---------- scheduled messages ---------- */
  function everyText(sec) { var m = Math.round(sec / 60); return m % 1440 === 0 ? (m / 1440) + " day(s)" : m % 60 === 0 ? (m / 60) + " hour(s)" : m + " min"; }
  function schedulePanel(gid, cfg) {
    var P = cfg.id, list = h("div", { class: "audit" }), note = h("p", { class: "help", text: "" });
    var chan = h("select", { id: P + "_chan", "aria-label": "Channel" }, S.meta.channels.text.map(function (c) { return h("option", { value: c.id, text: "#" + c.name }); }));
    var mode = h("select", { id: P + "_mode", "aria-label": "How often" }, [["once", "Once, after a delay"], ["interval", "Repeat on an interval"]].concat(cfg.daily ? [["daily", "Every day at a time (UTC)"]] : []).map(function (o) { return h("option", { value: o[0], text: o[1] }); }));
    var mins = h("input", { type: "number", min: "1", value: "60", "aria-label": "Minutes" });
    var tod = h("input", { type: "text", value: "09:00", placeholder: "09:00", "aria-label": "Time (UTC)", hidden: true });
    var hint = h("p", { class: "help", text: "Minutes from now." });
    var text = h("textarea", { rows: "3", maxlength: "2000", placeholder: "What should I post?", "aria-label": "Message" });
    var addBtn = h("button", { class: "btn sm primary", text: cfg.button });
    function syncMode() {
      tod.hidden = mode.value !== "daily"; mins.hidden = mode.value === "daily";
      hint.textContent = mode.value === "once" ? "Minutes from now." : mode.value === "interval" ? "Repeat every this many minutes (5 or more)." : "24-hour UTC time, e.g. 09:00.";
    }
    mode.addEventListener("change", syncMode);
    function load() {
      api(cfg.list, { guild_id: gid }).then(function (r) {
        list.textContent = "";
        note.textContent = r.schedules.length + " of " + r.limit + " used.";
        if (!r.schedules.length) { list.appendChild(h("p", { class: "muted", text: cfg.empty })); return; }
        r.schedules.forEach(function (sc) {
          var del = h("button", { class: "btn sm ghost", text: "Delete" });
          del.addEventListener("click", function () {
            del.disabled = true;
            api(cfg.del, {}, { guild_id: gid, id: sc.id }).then(function () { toast("Deleted", "ok"); load(); })
              .catch(function (e) { toast(e.message, "bad"); del.disabled = false; });
          });
          var ch = S.meta.channels.text.filter(function (c) { return c.id === sc.channel_id; })[0];
          list.appendChild(h("div", { class: "action" }, h("div", { class: "grow" },
            h("b", { text: (ch ? "#" + ch.name : "a deleted channel") + (sc.interval_seconds ? " · every " + everyText(sc.interval_seconds) : " · once") }),
            h("p", { class: "help", text: "Next: " + fmtWhen(sc.next_run_at) }),
            h("p", { text: sc.content, style: "white-space:pre-wrap;word-break:break-word" })), del));
        });
      }).catch(function (e) { list.textContent = ""; list.appendChild(h("p", { class: "muted", text: e.message })); });
    }
    addBtn.addEventListener("click", function () {
      var body = { guild_id: gid, channel_id: chan.value, mode: mode.value, content: text.value };
      if (mode.value === "daily") body.time_utc = tod.value; else body.minutes = Number(mins.value);
      addBtn.classList.add("busy"); addBtn.disabled = true;
      api(cfg.add, {}, body).then(function () { toast(cfg.done, "ok"); text.value = ""; load(); })
        .catch(function (e) { toast(e.message, "bad"); }).then(function () { addBtn.classList.remove("busy"); addBtn.disabled = false; });
    });
    syncMode(); load();
    return [h("div", { class: "card fields rv" }, h("h2", { text: cfg.newTitle }),
        h("div", { class: "field" }, h("div", null, h("label", { for: P + "_chan", text: "Channel" })), chan),
        h("div", { class: "field" }, h("div", null, h("label", { for: P + "_mode", text: "When" }), hint), h("div", null, mode, mins, tod)),
        h("div", { class: "field" }, h("div", null, h("label", { text: "Message" }), h("p", { class: "help", text: cfg.msgHelp })), text),
        h("div", { class: "action" }, h("div", { class: "grow" }), addBtn)),
      h("div", { class: "card rv" }, h("h2", { text: cfg.upTitle }), note, list)];
  }
  function renderSchedules(gid, main) {
    var sched = schedulePanel(gid, { id: "sc", list: "schedules", add: "schedule_add", del: "schedule_delete", daily: true,
      empty: "Nothing scheduled.", confirm: "Delete this scheduled message?", done: "Scheduled", button: "Schedule it",
      newTitle: "New message", upTitle: "Upcoming", msgHelp: "Up to 2000 characters. Mentions like @everyone will ping, same as the command." });
    var ann = schedulePanel(gid, { id: "an", list: "announcements", add: "announcement_add", del: "announcement_delete", daily: false,
      empty: "No announcements queued.", confirm: "Delete this announcement?", done: "Announcement queued", button: "Queue announcement",
      newTitle: "New announcement", upTitle: "Queued announcements",
      msgHelp: "Same as /announce. These post through the announcement scheduler, so they can be a minute or two late." });
    add(main, [h("div", { class: "panel-head rv" }, h("div", null, h("p", { class: "crumb", text: "Community" }), h("h1", { text: "Scheduled messages" }),
      h("p", { class: "muted", text: "Post a message later, or on repeat. Scheduled messages are the same as /schedule in Discord and announcements are the same as /announce. Times are UTC." })),
      h("a", { class: "btn sm ghost", href: gpath(gid), text: "Overview" }))].concat(sched, ann));
  }

  /* ---------- auto-responders ---------- */
  function renderPrefixCommands(gid, main) {
    var body = h("div", null, h("p", { class: "muted", text: "Loading…" }));
    function send(action, data, btn) {
      if (btn) btn.disabled = true;
      data.guild_id = gid;
      api(action, {}, data).then(function (r) { toast(r.note, "ok"); load(); })
        .catch(function (e) { toast(e.message, "bad"); if (btn) btn.disabled = false; });
    }
    function show(r) {
      body.textContent = "";
      if (!r.premium) {
        body.appendChild(h("div", { class: "notice" }, "Custom commands are a Premium feature. ", h("a", { href: gpath(gid, "billing"), text: "See plans" })));
        return;
      }
      var pre = h("input", { type: "text", maxlength: "5", value: r.prefix, "aria-label": "Prefix" });
      var name = h("input", { type: "text", maxlength: "32", placeholder: "e.g. rules", "aria-label": "Command name" });
      var reply = h("textarea", { rows: "3", maxlength: "1500", placeholder: "What should I say?", "aria-label": "Reply" });
      var savePre = h("button", { class: "btn sm", text: "Save prefix" }), save = h("button", { class: "btn sm primary", text: "Save command" });
      savePre.addEventListener("click", function () { send("prefix_set", { prefix: pre.value }, savePre); });
      save.addEventListener("click", function () { send("prefix_command_save", { name: name.value, response: reply.value }, save); });
      var list = h("div", { class: "audit" }, r.items.length ? null : h("p", { class: "muted", text: "No commands yet." }));
      r.items.forEach(function (it) {
        var edit = h("button", { class: "btn sm ghost", text: "Edit" }), del = h("button", { class: "btn sm ghost", text: "Delete" });
        edit.addEventListener("click", function () { name.value = it.name; reply.value = it.response; reply.focus(); });
        del.addEventListener("click", function () { send("prefix_command_delete", { name: it.name }, del); });
        list.appendChild(h("div", { class: "action" }, h("div", { class: "grow" }, h("b", { text: r.prefix + it.name }),
          h("p", { text: it.response, style: "white-space:pre-wrap;word-break:break-word" })), edit, del));
      });
      add(body, [h("div", { class: "card fields" }, h("h2", { text: "Prefix" }),
        h("div", { class: "field" }, h("div", null, h("label", { text: "Prefix" }), h("p", { class: "help", text: "1 to 5 characters, such as ! or ?. Once saved, it also runs help, invite, rank, leaderboard, kick, ban, unban, timeout, untimeout, warn and modlogs." })), pre),
        h("div", { class: "action" }, h("div", { class: "grow" }), savePre)),
        h("div", { class: "card fields" }, h("h2", { text: "New command" }),
          h("div", { class: "field" }, h("div", null, h("label", { text: "Name" }), h("p", { class: "help", text: "Without the prefix. Using an existing name replaces it." })), name),
          h("div", { class: "field" }, h("div", null, h("label", { text: "Reply" })), reply),
          h("div", { class: "action" }, h("div", { class: "grow" }), save)),
        h("div", { class: "card" }, h("h2", { text: "Your commands" }), h("p", { class: "help", text: r.items.length + " of " + r.limit + " used." }), list)]);
    }
    function load() {
      api("prefix_commands", { guild_id: gid }).then(show).catch(function (e) { body.textContent = e.message; });
    }
    load();
    add(main, [h("div", { class: "panel-head rv" }, h("div", null, h("p", { class: "crumb", text: "Community" }), h("h1", { text: "Custom commands" }),
      h("p", { class: "muted", text: "Make your own commands with your own prefix. Premium only." })),
      h("a", { class: "btn sm ghost", href: gpath(gid), text: "Overview" })), body]);
  }

  function renderAutoresponders(gid, main) {
    var list = h("div", { class: "audit" }), note = h("p", { class: "help", text: "" });
    var trig = h("input", { type: "text", maxlength: "100", placeholder: "e.g. rules", "aria-label": "Trigger" });
    var reply = h("textarea", { rows: "3", maxlength: "1500", placeholder: "What should I say?", "aria-label": "Reply" });
    var addBtn = h("button", { class: "btn sm primary", text: "Add auto-responder" });
    function load() {
      api("autoresponders", { guild_id: gid }).then(function (r) {
        list.textContent = "";
        note.textContent = r.items.length + " of " + r.limit + " used.";
        if (!r.items.length) { list.appendChild(h("p", { class: "muted", text: "No auto-responders yet." })); return; }
        r.items.forEach(function (it) {
          var del = h("button", { class: "btn sm ghost", text: "Delete" });
          del.addEventListener("click", function () {
            del.disabled = true;
            api("autoresponder_delete", {}, { guild_id: gid, id: it.id }).then(function () { toast("Deleted. The bot can take up to 5 minutes to stop using it.", "ok"); load(); })
              .catch(function (e) { toast(e.message, "bad"); del.disabled = false; });
          });
          list.appendChild(h("div", { class: "action" }, h("div", { class: "grow" },
            h("b", { text: "When a message contains: " + it.trigger }),
            h("p", { text: it.response, style: "white-space:pre-wrap;word-break:break-word" })), del));
        });
      }).catch(function (e) { list.textContent = ""; list.appendChild(h("p", { class: "muted", text: e.message })); });
    }
    addBtn.addEventListener("click", function () {
      addBtn.classList.add("busy"); addBtn.disabled = true;
      api("autoresponder_add", {}, { guild_id: gid, trigger: trig.value, response: reply.value }).then(function (r) { toast(r.note || "Added", "ok"); trig.value = ""; reply.value = ""; load(); })
        .catch(function (e) { toast(e.message, "bad"); }).then(function () { addBtn.classList.remove("busy"); addBtn.disabled = false; });
    });
    load();
    add(main, [h("div", { class: "panel-head rv" }, h("div", null, h("p", { class: "crumb", text: "Community" }), h("h1", { text: "Auto-responders" }),
      h("p", { class: "muted", text: "When a message contains the trigger, I reply with your text. Same as /autoresponder in Discord. Only the first match replies. @everyone, @here and role mentions aren't allowed." })),
      h("a", { class: "btn sm ghost", href: gpath(gid), text: "Overview" })),
      h("div", { class: "card fields rv" }, h("h2", { text: "New auto-responder" }),
        h("div", { class: "field" }, h("div", null, h("label", { text: "Trigger" }), h("p", { class: "help", text: "Not case sensitive. Matches anywhere in a message." })), trig),
        h("div", { class: "field" }, h("div", null, h("label", { text: "Reply" })), reply),
        h("div", { class: "action" }, h("div", { class: "grow" }), addBtn)),
      h("div", { class: "card rv" }, h("h2", { text: "Your auto-responders" }), note, list)]);
  }

  /* ---------- applications (read-only) ---------- */
  function renderApplications(gid, main) {
    var formsBox = h("div", { class: "audit" }), subsBox = h("div", { class: "audit" }), moreBtn = h("button", { class: "btn sm ghost", text: "Load more", hidden: true });
    var formSel = h("select", { "aria-label": "Form" }, [h("option", { value: "", text: "All forms" })]);
    var statSel = h("select", { "aria-label": "Status" }, [["", "Any status"], ["pending", "Pending"], ["accepted", "Accepted"], ["declined", "Declined"]].map(function (o) { return h("option", { value: o[0], text: o[1] }); }));
    var last = null;
    function loadSubs(append) {
      var q = { guild_id: gid }; if (formSel.value) q.form_id = formSel.value; if (statSel.value) q.status = statSel.value; if (append && last) q.before = last;
      api("application_submissions", q).then(function (r) {
        if (!append) subsBox.textContent = "";
        if (!r.submissions.length && !append) subsBox.appendChild(h("p", { class: "muted", text: "No applications." }));
        r.submissions.forEach(function (sb) {
          last = sb.id;
          var det = h("div", null, sb.answers.map(function (a) { return h("div", null, h("b", { text: a.q }), h("p", { text: a.a, style: "white-space:pre-wrap;word-break:break-word" })); }));
          subsBox.appendChild(h("div", { class: "action" }, h("div", { class: "grow" }, h("b", { text: "User " + sb.user_id + " · " + sb.status }), h("p", { class: "help", text: fmtWhen(sb.created_at) }), det)));
        });
        moreBtn.hidden = !r.more;
      }).catch(function (e) { subsBox.textContent = ""; subsBox.appendChild(h("p", { class: "muted", text: e.message })); });
    }
    formSel.addEventListener("change", function () { last = null; loadSubs(false); });
    statSel.addEventListener("change", function () { last = null; loadSubs(false); });
    moreBtn.addEventListener("click", function () { loadSubs(true); });
    api("applications", { guild_id: gid }).then(function (r) {
      formsBox.textContent = "";
      if (!r.forms.length) formsBox.appendChild(h("p", { class: "muted", text: "No application forms yet. Create one with /application in Discord." }));
      r.forms.forEach(function (f) {
        formSel.appendChild(h("option", { value: f.id, text: f.title }));
        formsBox.appendChild(h("div", { class: "action" }, h("div", { class: "grow" }, h("b", { text: f.title + " · " + f.status }),
          h("p", { class: "help", text: f.pending + " waiting for review · " + f.questions.length + " question(s)" }))));
      });
    }).catch(function (e) { formsBox.textContent = ""; formsBox.appendChild(h("p", { class: "muted", text: e.message })); });
    loadSubs(false);
    add(main, [h("div", { class: "panel-head rv" }, h("div", null, h("p", { class: "crumb", text: "Community" }), h("h1", { text: "Applications" }),
      h("p", { class: "muted", text: "Read-only. Create forms and accept or decline applicants in Discord (/application); answers are private to people who can manage this server." })),
      h("a", { class: "btn sm ghost", href: gpath(gid), text: "Overview" })),
      h("div", { class: "card rv" }, h("h2", { text: "Forms" }), formsBox),
      h("div", { class: "card rv" }, h("h2", { text: "Applications" }), h("div", { class: "action" }, formSel, statSel), subsBox, moreBtn)]);
  }

  /* ---------- quarantine role ---------- */
  function renderQuarantine(gid, main) {
    var sel = h("select", { "aria-label": "Quarantine role" }, [h("option", { value: "", text: "Pick a role" })].concat(S.meta.roles.map(function (r) { return h("option", { value: r.id, text: r.name }); })));
    var warn = h("p", { class: "help", text: "" }), save = h("button", { class: "btn sm primary", text: "Save role" });
    api("quarantine", { guild_id: gid }).then(function (r) { if (r.role_id) sel.value = r.role_id; warn.textContent = r.problem ? "Problem: " + r.problem : (r.role_id ? "This role is ready to use." : ""); })
      .catch(function (e) { warn.textContent = e.message; });
    save.addEventListener("click", function () {
      save.classList.add("busy"); save.disabled = true;
      api("quarantine_role_set", {}, { guild_id: gid, role_id: sel.value }).then(function () { toast("Quarantine role saved", "ok"); warn.textContent = "This role is ready to use."; })
        .catch(function (e) { toast(e.message, "bad"); }).then(function () { save.classList.remove("busy"); save.disabled = false; });
    });
    add(main, [h("div", { class: "panel-head rv" }, h("div", null, h("p", { class: "crumb", text: "Security" }), h("h1", { text: "Quarantine role" }),
      h("p", { class: "muted", text: "The role a quarantined member is moved to. Quarantining and releasing people stays in Discord. The role must be a normal role below my highest role, and I need Manage Roles." })),
      h("a", { class: "btn sm ghost", href: gpath(gid), text: "Overview" })),
      h("div", { class: "card fields rv" }, h("h2", { text: "Role" }), h("div", { class: "field" }, h("div", null, h("label", { text: "Quarantine role" }), warn), sel),
        h("div", { class: "action" }, h("div", { class: "grow" }), save))]);
  }

  /* ---------- analytics (read-only) ---------- */
  function barChart(labels, series, title) {
    var W = 640, H = 180, padL = 40, padB = 22, padT = 10, n = labels.length, max = 0;
    series.forEach(function (s2) { s2.values.forEach(function (v) { if (v > max) max = v; }); });
    if (max <= 0) max = 1;
    var root = svg("svg", { viewBox: "0 0 " + W + " " + H, class: "owner-chart", role: "img", "aria-label": title, preserveAspectRatio: "xMidYMid meet" });
    var t = svg("title", {}); t.textContent = title; root.appendChild(t);
    var plotW = W - padL - 6, plotH = H - padB - padT, slot = plotW / Math.max(n, 1), bw = Math.max(1, Math.min(18, slot * 0.8 / series.length));
    [0, 0.5, 1].forEach(function (f) {
      var y = padT + plotH - plotH * f, tick = svg("text", { x: padL - 5, y: y + 3, class: "tick", "text-anchor": "end" });
      tick.textContent = String(Math.round(max * f * 10) / 10);
      root.appendChild(svg("line", { x1: padL, x2: W - 6, y1: y, y2: y, class: "grid" })); root.appendChild(tick);
    });
    series.forEach(function (s2, si) {
      s2.values.forEach(function (v, i) {
        var bh = plotH * (v / max), x = padL + i * slot + (slot - bw * series.length) / 2 + si * bw;
        var r = svg("rect", { x: x, y: padT + plotH - bh, width: bw, height: Math.max(bh, v > 0 ? 1 : 0), class: "bar " + s2.cls });
        var rt = svg("title", {}); rt.textContent = labels[i] + ": " + s2.name + " " + v; r.appendChild(rt); root.appendChild(r);
      });
    });
    var step = Math.max(1, Math.ceil(n / 8));
    labels.forEach(function (l, i) {
      if (i % step !== 0 && i !== n - 1) return;
      var tx = svg("text", { x: padL + i * slot + slot / 2, y: H - 6, class: "tick", "text-anchor": "middle" }); tx.textContent = l; root.appendChild(tx);
    });
    return h("div", { class: "owner-chartwrap" }, root, h("div", { class: "owner-legend" }, series.map(function (s2) { return h("span", null, h("i", { class: "sw " + s2.cls }), s2.name); })));
  }
  function renderAnalytics(gid, main) {
    var range = h("select", { "aria-label": "Time range" }, [[7, "Last 7 days"], [30, "Last 30 days"], [90, "Last 90 days"]].map(function (o) { return h("option", { value: String(o[0]), text: o[1], selected: o[0] === 30 }); }));
    var body = h("div", null);
    function stat(label, value) { return h("div", { class: "card" }, h("p", { class: "muted", text: label }), h("h2", { text: value == null ? "N/A" : Number(value).toLocaleString() })); }
    function topList(title, rows, line, empty) {
      var c = h("div", { class: "card rv" }, h("h2", { text: title }));
      if (!rows.length) c.appendChild(h("p", { class: "muted", text: empty }));
      rows.forEach(function (r, i) { c.appendChild(h("div", { class: "action" }, h("div", { class: "grow" }, h("b", { text: "#" + (i + 1) + "  Member " + r.id }), h("p", { class: "help", text: line(r) })))); });
      return c;
    }
    function load() {
      body.textContent = ""; body.appendChild(h("div", { class: "skel", style: "height:160px" }));
      api("analytics", { guild_id: gid, days: range.value }).then(function (r) {
        body.textContent = "";
        body.appendChild(h("div", { class: "grid" }, stat("Members now", r.members), stat("Joined (" + r.days + "d)", r.joined), stat("Left (" + r.days + "d)", r.left),
          stat("Active today", r.active.d1), stat("Active (7d)", r.active.d7), stat("Active (30d)", r.active.d30)));
        var labels = r.series.map(function (d) { var p = d.day.split("-"); return Number(p[1]) + "/" + Number(p[2]); });
        body.appendChild(h("div", { class: "card rv" }, h("h2", { text: "Joins and leaves per day" }),
          barChart(labels, [{ name: "Joined", cls: "a", values: r.series.map(function (d) { return d.joined; }) }, { name: "Left", cls: "b", values: r.series.map(function (d) { return d.left; }) }], "Members joined and left per day (UTC)"),
          h("p", { class: "help", text: r.tracking_since ? "Join and leave tracking started " + fmtWhen(r.tracking_since) + ". Anyone who left before that is not counted. Days are UTC." : "No joins recorded yet. Days are UTC." })));
        body.appendChild(topList("Top members by XP", r.top_members, function (m) { return "Level " + m.level + " \u00b7 " + m.xp.toLocaleString() + " XP"; }, "Nobody has earned XP yet."));
        body.appendChild(topList("Top inviters", r.top_inviters, function (m) { return m.net + " still here \u00b7 " + m.joins + " joined in total"; }, "No tracked invites yet."));
        body.appendChild(h("p", { class: "help", text: "\"Active\" means at least one XP-earning message, which is a rough proxy rather than an exact message count. The bot does not store per-message or per-channel data, so message totals and top channels are not shown." }));
      }).catch(function (e) { body.textContent = ""; toast(e.message, "bad"); });
    }
    range.addEventListener("change", load);
    add(main, [h("div", { class: "panel-head rv" }, h("div", null, h("p", { class: "crumb", text: "Community" }), h("h1", { text: "Analytics" }),
      h("p", { class: "muted", text: "Joins, leaves and activity for this server. Read-only; the same data as /serveranalytics, with history." })),
      h("a", { class: "btn sm ghost", href: gpath(gid), text: "Overview" })), h("div", { class: "owner-bar" }, range), body]);
    load();
  }

  /* ---------- ticket history ---------- */
  function renderModeration(gid, main) {
    var list = h("div", { class: "audit" }), moreBtn = h("button", { class: "btn sm ghost", text: "Load more", hidden: true });
    var user = h("input", { type: "text", placeholder: "Member's Discord ID (optional)", "aria-label": "Filter by member ID", inputmode: "numeric", maxlength: 20 });
    var kind = h("select", { "aria-label": "Filter by action" }, h("option", { value: "", text: "All actions" }));
    var go = h("button", { class: "btn sm", text: "Search" });
    var warnsBox = h("div", { class: "card rv", hidden: true });
    var last = null, kindsLoaded = false;
    function load(reset) {
      if (reset) { list.textContent = ""; last = null; warnsBox.hidden = true; }
      var params = { guild_id: gid };
      if (user.value.trim()) params.user_id = user.value.trim();
      if (kind.value) params.kind = kind.value;
      if (last) params.before = last;
      api("moderation", params).then(function (r) {
        if (r.kinds && !kindsLoaded) { kindsLoaded = true; r.kinds.forEach(function (k) { kind.appendChild(h("option", { value: k, text: k })); }); }
        if (r.warns) {
          warnsBox.hidden = false; warnsBox.textContent = "";
          warnsBox.appendChild(h("h2", { text: r.warn_count + (r.warn_count === 1 ? " warn" : " warns") }));
          if (!r.warns.length) warnsBox.appendChild(h("p", { class: "muted", text: "No warns for this member." }));
          r.warns.forEach(function (w) {
            warnsBox.appendChild(h("div", { class: "action" }, h("div", { class: "grow" },
              h("b", { text: "Warn #" + w.id }), h("span", { class: "help", text: "  " + fmtWhen(w.at) + (w.by ? " \u00b7 by " + w.by : "") }),
              h("p", { text: w.reason || "No reason given." })),
              h("button", { class: "btn sm ghost", type: "button", text: "Remove", "aria-label": "Remove warn " + w.id, onclick: function () {
                api("warn_remove", null, { guild_id: gid, user_id: user.value.trim(), warn_id: w.id }).then(function (x) { toast(x.message); load(true); })
                  .catch(function (e) { toast((e && e.message) || "Couldn't remove that warn.", "bad"); });
              } })));
          });
        }
        r.cases.forEach(function (c) {
          list.appendChild(h("div", { class: "action" }, h("div", { class: "grow" },
            h("b", { text: c.kind + " #" + c.id }), h("span", { class: "help", text: "  " + fmtWhen(c.at) }),
            h("p", { class: "help", text: (c.target_id ? "Member " + c.target_id : "No member") + (c.by ? " \u00b7 by " + c.by : "") }),
            c.reason ? h("p", { text: c.reason }) : null)));
          last = c.id;
        });
        if (!list.children.length) list.appendChild(h("p", { class: "muted", text: "No moderation actions found." }));
        moreBtn.hidden = !r.more;
      }).catch(function (e) { toast(e.message, "bad"); });
    }
    go.addEventListener("click", function () { load(true); });
    user.addEventListener("keydown", function (e) { if (e.key === "Enter") load(true); });
    kind.addEventListener("change", function () { load(true); });
    moreBtn.addEventListener("click", function () { load(false); });
    add(main, [h("div", { class: "panel-head rv" }, h("div", null, h("p", { class: "crumb", text: "Security" }), h("h1", { text: "Moderation" }),
      h("p", { class: "muted", text: "Kicks, bans, timeouts and warns recorded by the bot, newest first. You can remove a single warn here (it is audited). To clear all of a member\u2019s warns, use /unwarn in Discord." })),
      h("a", { class: "btn sm ghost", href: gpath(gid), text: "Overview" })),
      h("div", { class: "card rv" }, h("div", { class: "owner-bar" }, user, kind, go), list, moreBtn), warnsBox]);
    load(true);
  }

  /* ---------- giveaways (read-only; start, end and reroll stay in Discord) ---------- */
  function renderGiveaways(gid, main) {
    var list = h("div", { class: "audit" }), moreBtn = h("button", { class: "btn sm ghost", text: "Load more", hidden: true });
    var filter = h("select", { "aria-label": "Filter by status" }, [["", "All giveaways"], ["active", "Running"], ["ended", "Ended"]].map(function (o) { return h("option", { value: o[0], text: o[1] }); }));
    var last = null;
    function load(reset) {
      if (reset) { list.textContent = ""; last = null; }
      var params = { guild_id: gid };
      if (filter.value) params.status = filter.value;
      if (last) params.before = last;
      api("giveaways", params).then(function (r) {
        r.giveaways.forEach(function (g) {
          var ch = S.meta.channels.text.filter(function (c) { return c.id === g.channel_id; })[0];
          list.appendChild(h("div", { class: "action" }, h("div", { class: "grow" },
            h("b", { text: g.prize || "Giveaway #" + g.id }), h("span", { class: "help", text: "  " + (g.status === "active" ? "Running" : "Ended") }),
            h("p", { class: "help", text: g.entrants + (g.entrants === 1 ? " entry" : " entries") + " \u00b7 " + g.winner_count + (g.winner_count === 1 ? " winner" : " winners")
              + (ch ? " \u00b7 #" + ch.name : "") + (g.ends_at ? " \u00b7 " + (g.status === "active" ? "ends " : "ended ") + fmtWhen(g.ends_at) : "") }),
            g.winner_ids.length ? h("p", { text: "Winners: " + g.winner_ids.join(", ") }) : null)));
          last = g.id;
        });
        if (!list.children.length) list.appendChild(h("p", { class: "muted", text: "No giveaways yet. Start one above, or in Discord with /giveaway start." }));
        moreBtn.hidden = !r.more;
      }).catch(function (e) { toast(e.message, "bad"); });
    }
    filter.addEventListener("change", function () { load(true); });
    moreBtn.addEventListener("click", function () { load(false); });
    var gwChan = h("select", { "aria-label": "Channel" }, [h("option", { value: "", text: "Pick a channel" })].concat(S.meta.channels.text.map(function (c) { return h("option", { value: c.id, text: "# " + c.name }); })));
    var gwPrize = h("input", { type: "text", maxlength: "200", placeholder: "What is being given away", "aria-label": "Prize" });
    var gwTime = h("input", { type: "text", maxlength: "20", placeholder: "30m, 2h, 1d12h", value: "1h", "aria-label": "Duration" });
    var gwWin = h("input", { type: "number", min: "1", max: "20", value: "1", "aria-label": "Winners" });
    var gwBtn = h("button", { class: "btn sm primary", text: "Start giveaway" });
    gwBtn.addEventListener("click", function () {
      gwBtn.classList.add("busy"); gwBtn.disabled = true;
      api("giveaway_start", {}, { guild_id: gid, channel_id: gwChan.value, prize: gwPrize.value, duration: gwTime.value, winners: gwWin.value })
        .then(function (r) { toast(r.message || "Giveaway started", "ok"); gwPrize.value = ""; load(true); })
        .catch(function (e) { toast(e.message, "bad"); }).then(function () { gwBtn.classList.remove("busy"); gwBtn.disabled = false; });
    });
    add(main, [h("div", { class: "panel-head rv" }, h("div", null, h("p", { class: "crumb", text: "Community" }), h("h1", { text: "Giveaways" }),
      h("p", { class: "muted", text: "Start a giveaway here, or with /giveaway start in Discord. They end by themselves; ending early and rerolling stay in Discord. Newest first below." })),
      h("a", { class: "btn sm ghost", href: gpath(gid), text: "Overview" })),
      h("div", { class: "card fields rv" }, h("h2", { text: "Start a giveaway" }),
        h("div", { class: "field" }, h("div", null, h("label", { text: "Channel" }), h("p", { class: "help", text: "I need to be able to see and post here." })), gwChan),
        h("div", { class: "field" }, h("div", null, h("label", { text: "Prize" })), gwPrize),
        h("div", { class: "field" }, h("div", null, h("label", { text: "Duration" }), h("p", { class: "help", text: "Up to 30 days. Examples: 30m, 2h, 1d12h." })), gwTime),
        h("div", { class: "field" }, h("div", null, h("label", { text: "Winners" }), h("p", { class: "help", text: "1 to 20." })), gwWin),
        h("div", { class: "action" }, h("div", { class: "grow" }), gwBtn)),
      h("div", { class: "card rv" }, h("div", { class: "owner-bar" }, filter), list, moreBtn)]);
    load(true);
  }

  function renderTickets(gid, main) {
    var list = h("div", { class: "audit" }), moreBtn = h("button", { class: "btn sm ghost", text: "Load more", hidden: true });
    var filter = h("select", { "aria-label": "Filter by status" }, [["", "All tickets"], ["open", "Open"], ["closed", "Closed"]].map(function (o) { return h("option", { value: o[0], text: o[1] }); }));
    var viewer = h("div", { class: "card rv", hidden: true });
    var last = null;
    function openTicket(t) {
      viewer.hidden = false; viewer.textContent = "";
      viewer.appendChild(h("div", { class: "skel", style: "height:120px" }));
      viewer.scrollIntoView({ behavior: "smooth", block: "nearest" });
      api("ticket_messages", { guild_id: gid, id: t.id }).then(function (r) {
        viewer.textContent = "";
        viewer.appendChild(h("h2", { text: "Ticket #" + t.id + " · " + r.ticket.status }));
        if (r.gone) { viewer.appendChild(h("p", { class: "muted", text: "The ticket channel was deleted, so the conversation is no longer available." })); return; }
        if (r.truncated) viewer.appendChild(h("p", { class: "help", text: "Showing the most recent " + r.messages.length + " messages." }));
        if (!r.messages.length) viewer.appendChild(h("p", { class: "muted", text: "No messages." }));
        r.messages.forEach(function (m) {
          var extra = (m.files.length ? " [" + m.files.join(", ") + "]" : "") + (m.embeds ? " [" + m.embeds + " embed" + (m.embeds > 1 ? "s" : "") + "]" : "");
          viewer.appendChild(h("div", { class: "action" }, h("div", { class: "grow" },
            h("b", { text: m.author + (m.bot ? " (bot)" : "") }), h("span", { class: "help", text: "  " + fmtWhen(m.at) }),
            h("p", { text: (m.text || "") + extra, style: "white-space:pre-wrap;word-break:break-word" }))));
        });
      }).catch(function (e) { viewer.textContent = ""; viewer.appendChild(h("p", { class: "muted", text: e.message })); });
    }
    function load(reset) {
      if (reset) { list.textContent = ""; last = null; viewer.hidden = true; }
      var params = { guild_id: gid };
      if (filter.value) params.status = filter.value;
      if (last) params.before = last;
      api("tickets", params).then(function (r) {
        r.tickets.forEach(function (t) {
          var b = h("button", { class: "btn sm ghost", text: "Read" });
          b.addEventListener("click", function () { openTicket(t); });
          list.appendChild(h("div", { class: "action" }, h("div", { class: "grow" },
            h("b", { text: "Ticket #" + t.id + " · " + t.status }),
            h("p", { class: "help", text: "Opened " + fmtWhen(t.created_at) + (t.closed_at ? " · closed " + fmtWhen(t.closed_at) : "") })), b));
          last = t.id;
        });
        if (!list.children.length) list.appendChild(h("p", { class: "muted", text: "No tickets yet." }));
        moreBtn.hidden = !r.more;
      }).catch(function (e) { toast(e.message, "bad"); });
    }
    filter.addEventListener("change", function () { load(true); });
    moreBtn.addEventListener("click", function () { load(false); });
    add(main, [h("div", { class: "panel-head rv" }, h("div", null, h("p", { class: "crumb", text: "Community" }), h("h1", { text: "Ticket history" }),
      h("p", { class: "muted", text: "Read what was said in a ticket, live from its channel. Closed tickets keep their channel hidden, so the conversation is still here." })),
      h("a", { class: "btn sm ghost", href: gpath(gid), text: "Overview" })), h("div", { class: "card rv" }, filter, list, moreBtn), viewer]);
    load(true);
  }

  /* ---------- premium & billing ---------- */
  function renderBilling(gid, main) {
    var body = h("div", { class: "billing" }, h("div", { class: "skel", style: "height:140px" }));
    add(main, [h("div", { class: "panel-head rv" }, h("div", null, h("p", { class: "crumb", text: "Server" }), h("h1", { text: "Premium & billing" }),
      h("p", { class: "muted", text: "Plans apply to this whole server. Prices are in USD." }))), body]);
    function money(n) { return "$" + (Math.round(n * 100) / 100).toString(); }
    api("billing", { guild_id: gid }).then(function (r) {
      body.textContent = "";
      var until = r.expires_at ? new Date(r.expires_at).toLocaleDateString([], { dateStyle: "medium" }) : null;
      body.appendChild(h("div", { class: "stats" },
        h("div", { class: "card stat rv" }, h("b", { text: r.premium ? "Active" : "Free" }), h("span", { text: "Premium" })),
        h("div", { class: "card stat rv" }, h("b", { text: until || "–" }), h("span", { text: r.premium ? "Current period ends" : "No active plan" })),
        h("div", { class: "card stat rv" }, h("b", { text: r.card_pack || r.premium ? "Unlocked" : "Locked" }), h("span", { text: "Welcome card themes" }))));
      var grid = h("div", { class: "plans" });
      r.plans.forEach(function (p, i) {
        var locked = p.owned || p.included, btns = [];
        var opts = (r.pay && r.pay.length) ? r.pay : [{ provider: "", label: "Choose " + p.label.replace("Premium: ", "") }];
        if (locked) btns.push(h("button", { class: "btn primary", text: p.owned ? "Owned" : "Included with Premium", disabled: true }));
        else opts.forEach(function (o) {
          var btn = h("button", { class: "btn primary", text: o.label });
          btn.addEventListener("click", function () {
            btns.forEach(function (b) { b.disabled = true; }); btn.classList.add("busy");
            api("checkout", {}, { guild_id: gid, plan: p.id, provider: o.provider || undefined }).then(function (c) {
              if (!/^https:\/\//.test(String(c.url || ""))) throw new Error("Couldn't start checkout.");
              location.href = c.url;
            }).catch(function (e) { toast(e.message, "bad"); btns.forEach(function (b) { b.disabled = false; }); btn.classList.remove("busy"); });
          });
          btns.push(btn);
        });
        var btn = h("div", { class: "row", style: "display:flex;gap:.5rem;flex-wrap:wrap" }, btns);
        grid.appendChild(h("div", { class: "card plan rv", style: "--i:" + i }, h("h3", { text: p.label }),
          h("div", { class: "price" }, h("b", { text: money(p.price_usd) }), h("span", { text: " " + p.period })), btn));
      });
      body.appendChild(grid);
      body.appendChild(h("div", { class: "notice rv" }, (r.clone ? "This is Premium for this custom bot only. " : "") + "Checkout opens in this tab on Paystack or Gumroad and is bound to this server. Premium turns on once the payment is confirmed; if it hasn't appeared after a few minutes, ",
        h("a", { href: CFG.SUPPORT_URL, target: "_blank", rel: "noopener", text: "contact support" }), ". First-time buyers get 50% off Yearly: run /premium in Discord to claim it."));
    }).catch(function (e) { if (e.message !== "401") { body.textContent = ""; body.appendChild(h("p", { text: e.message })); } });
  }

  /* ---------- Christmas offer pop-up (server admins) ---------- */
  function showOffer(gid) {
    var old = document.getElementById("offer-pop");
    if (old) old.remove();
    if (S.support) return;
    api("billing", { guild_id: gid }).then(function (r) {
      var o = r.offer;
      if (!o || !S.guild || S.guild.id !== gid || document.getElementById("offer-pop")) return;
      var key = "offer-removed:" + gid + ":" + o.ends_at;
      try { if (localStorage.getItem(key)) return; } catch (e) { /* storage blocked: show it */ }
      var box = h("div", { id: "offer-pop", class: "card offer-pop", role: "dialog", "aria-label": "Christmas offer" });
      var opts = (r.pay && r.pay.length) ? r.pay : [{ provider: "", label: "Get Lifetime" }];
      var btns = opts.map(function (p) {
        var btn = h("button", { class: "btn sm primary", text: p.label });
        btn.addEventListener("click", function () {
          btn.disabled = true;
          api("checkout", {}, { guild_id: gid, plan: "premium_lifetime", provider: p.provider || undefined }).then(function (c) {
            if (!/^https:\/\//.test(String(c.url || ""))) throw new Error("Couldn't start checkout.");
            location.href = c.url;
          }).catch(function (e) { toast(e.message, "bad"); btn.disabled = false; });
        });
        return btn;
      });
      var remove = h("button", { class: "btn sm ghost", text: "Remove" });
      remove.addEventListener("click", function () {
        try { localStorage.setItem(key, "1"); } catch (e) { /* gone until reload */ }
        box.remove();
      });
      var last = new Date(new Date(o.ends_at).getTime() - 1).toLocaleDateString([], { dateStyle: "medium", timeZone: "UTC" });
      add(box, [h("h3", { text: "Christmas offer: Lifetime Premium for $" + o.price_usd }),
        h("p", { class: "muted", text: "Usually $" + o.regular_usd + ". One payment for this server. Ends " + last + "." }),
        h("div", { class: "offer-actions" }, btns, remove)]);
      document.body.appendChild(box);
    }).catch(function () { /* the dashboard works without the offer */ });
  }

  /* ---------- level tier gallery (read-only; tiers are assigned by level) ---------- */
  function rangeText(t) { return t.max_level == null ? "Level " + t.min_level + "+" : (t.min_level === t.max_level ? "Level " + t.min_level : "Levels " + t.min_level + "\u2013" + t.max_level); }

  function renderTiers() {
    document.body.classList.remove("menu"); S.mod = null; renderHeader();
    var grid = h("div", { class: "tier-grid" }, h("div", { class: "skel", style: "height:160px" }));
    var find = h("input", { type: "number", min: 1, max: 1000, placeholder: "Find a level, e.g. 42", "aria-label": "Find a level", inputmode: "numeric" });
    var hint = h("p", { class: "muted", text: "" });
    app.textContent = "";
    app.appendChild(h("main", { id: "main", class: "page" },
      h("div", { class: "page-head rv" }, h("p", { class: "eyebrow", text: "Level-up artwork" }), h("h1", { text: "Level tiers" }),
        h("div", null, h("a", { class: "btn sm ghost", href: "#/", text: "Back to servers" }))),
      h("div", { class: "card rv" }, h("p", { class: "muted", text: "Members get the card for their level automatically. Every server uses the same ladder. Where several designs share a range, one is picked at random each time." }), find, hint),
      grid));
    fetch("assets/tiers/manifest.json", { cache: "no-cache" }).then(function (r) {
      if (!r.ok) throw new Error("Couldn't load the gallery.");
      return r.json();
    }).then(function (j) {
      var tiers = j.tiers || [], cards = [];
      grid.textContent = "";
      tiers.forEach(function (t, i) {
        var card = h("figure", { class: "tier", style: "--i:" + Math.min(i, 12) },
          h("img", { src: "assets/tiers/" + t.thumb, alt: t.label + " level-up card", loading: "lazy", decoding: "async" }),
          h("figcaption", null, h("b", { text: t.label }), h("small", { text: rangeText(t) + (t.random_pool ? " \u00b7 random pick" : "") })));
        cards.push({ t: t, el: card }); grid.appendChild(card);
      });
      find.addEventListener("input", function () {
        var lv = parseInt(find.value, 10), hits = 0, first = null;
        cards.forEach(function (c) {
          var on = lv > 0 && lv >= c.t.min_level && (c.t.max_level == null || lv <= c.t.max_level);
          c.el.classList.toggle("hit", on); c.el.classList.toggle("dim", lv > 0 && !on);
          if (on) { hits++; first = first || c.el; }
        });
        hint.textContent = !(lv > 0) ? "" : hits ? "Level " + lv + (hits > 1 ? " uses one of these " + hits + " designs." : " uses this design.")
          : "Level " + lv + " has no artwork; it gets the plain illustrated card.";
        if (first) first.scrollIntoView({ block: "center", behavior: "smooth" });
      });
    }).catch(function (e) { grid.textContent = ""; grid.appendChild(h("p", { text: e.message || "Couldn't load the gallery." })); });
  }

  /* ---------- owner area (lazy-loaded; the server gates every call, this only hides pages) ---------- */
  var ownerLoading = null;
  function loadOwner() {
    if (window.DashOwner) return Promise.resolve();
    if (!ownerLoading) ownerLoading = new Promise(function (ok, bad) {
      window.DashOwnerHost = { loadEl: loadEl, S: S, api: api, h: h, app: app, toast: toast, icon: icon, enterSupport: enterSupport, addMore: addMore };
      var el = document.createElement("script");
      el.src = "assets/owner.js?v=20261224e"; el.onload = function () { if (window.DashOwner) return ok(); ownerLoading = null; el.remove(); bad(new Error("Couldn't load the owner area. Please refresh and try again.")); }; el.onerror = function () { ownerLoading = null; bad(new Error("Couldn't load the owner area.")); };
      document.head.appendChild(el);
    });
    return ownerLoading;
  }
  /* ---------- member area (#/me): the signed-in user's own plans; server decides everything ---------- */
  var PRODUCT_LABEL = { card_plan: "Custom level-up card", dev_monthly: "Developer mode (monthly)", dev_yearly: "Developer mode (yearly)", anime_plus: "Anime feed upgrade" };
  var STATE_LABEL = { active: "Active", cancelled: "Ends at period end", past_due: "Payment failed (grace period)", expired: "Expired", none: "None" };
  function section(title) { return h("div", { class: "card rv", style: "margin-bottom:16px" }, h("h3", { text: title })); }
  function fail(box, e) { box.appendChild(h("p", { class: "muted", text: (e && e.message) || "Couldn't load this." })); }
  function selectRow(label, opts, current, kind, extra) {
    var sel = h("select", { "aria-label": label }, opts.map(function (o) { return h("option", { value: o[0], text: o[1] }); }));
    sel.value = current == null ? "" : current;
    sel.addEventListener("change", function () {
      api("member_pref_set", null, Object.assign({ kind: kind, value: sel.value }, extra || {})).then(function () { toast("Saved"); }).catch(function (e) { toast(e.message, "err"); });
    });
    return h("p", null, h("b", { text: label + " " }), sel);
  }
  /* Card plan: 10 free website AI chats a week. The conversation lives only in this page (never stored); the server
     enforces the plan and the weekly allowance. */
  function cardChat(usage, meter) {
    var history = [], busy = false;
    var box = section("Free AI chat (card plan)");
    var log = h("div", { "aria-live": "polite", style: "max-height:360px;overflow:auto;margin:8px 0" });
    var input = h("textarea", { rows: 3, maxlength: 4000, "aria-label": "Message", placeholder: "Ask for card ideas, or anything else\u2026", style: "width:100%" });
    var send = h("button", { class: "btn sm", type: "button", text: "Send" });
    var fresh = h("button", { class: "btn sm ghost", type: "button", text: "New chat" });
    function line(role, text) {
      log.appendChild(h("div", { style: "margin:8px 0;white-space:pre-wrap;word-break:break-word" }, h("b", { text: role === "user" ? "You: " : "AI: " }), h("span", { text: text })));
      log.scrollTop = log.scrollHeight;
    }
    function show(u) { meter.textContent = "Free website AI chats this week: " + u.used + " / " + u.limit + " \u00b7 resets " + new Date(u.resets_at).toLocaleString(); }
    if (usage) show(usage);
    function go() {
      var text = input.value.trim();
      if (!text || busy) return;
      busy = true; send.disabled = true; input.value = "";
      history.push({ role: "user", content: text }); line("user", text);
      api("member_chat", null, { messages: history }).then(function (r) {
        history.push({ role: "assistant", content: r.reply }); line("assistant", r.reply); show(r);
      }).catch(function (e) {
        history.pop(); input.value = text; meter.textContent = (e && e.message) || "That didn't work. Try again.";
      }).then(function () { busy = false; send.disabled = false; input.focus(); });
    }
    send.addEventListener("click", go);
    input.addEventListener("keydown", function (ev) { if ((ev.ctrlKey || ev.metaKey) && ev.key === "Enter") go(); });
    fresh.addEventListener("click", function () { history = []; log.textContent = ""; });
    box.appendChild(h("p", { class: "muted", text: "10 free chats a week with the bot's AI, on this website only. Chats aren't saved on our servers; closing this page clears the conversation. Never paste passwords or API keys." }));
    box.appendChild(log); box.appendChild(input);
    box.appendChild(h("div", { class: "row" }, send, " ", fresh));
    return box;
  }

  /* ---------- custom level-up card editor (card plan). Preview is open to all; the server gates Save (402). ---------- */
  function renderCardEditor(box) {
    api("member_card").then(function (j) {
      var o = j.options, d = Object.assign({}, j.design), timer = null;
      var img = h("img", { alt: "Level-up card preview", width: 900, height: 300 });
      img.style.width = "100%"; img.style.maxWidth = "560px"; img.style.borderRadius = "12px";
      var msg = h("p", { class: "muted", role: "status", text: "" });
      var meter = h("p", { class: "muted", text: "" });
      var pay = h("p", null);
      function optList(map) { return Object.keys(map).map(function (k) { return [k, map[k]]; }); }
      function sel(label, key, map) {
        var s = h("select", { "aria-label": label }, optList(map).map(function (x) { return h("option", { value: x[0], text: x[1] }); }));
        s.value = d[key]; s.addEventListener("change", function () { d[key] = s.value; queue(); });
        return h("p", null, h("b", { text: label + " " }), s);
      }
      var color = h("input", { type: "color", "aria-label": "Accent colour" }); color.value = d.accent.toLowerCase();
      color.addEventListener("input", function () { d.accent = color.value.toUpperCase(); queue(); });
      var bio = h("input", { type: "text", maxlength: o.bio_max, "aria-label": "Bio line", placeholder: "Short line under your XP bar" }); bio.value = d.bio || "";
      bio.addEventListener("input", function () { d.bio = bio.value; queue(); });
      function preview() {
        api("member_card_preview", null, { design: d }).then(function (r) { img.src = r.image; msg.textContent = ""; })
          .catch(function (e) { msg.textContent = e.message; });
      }
      function queue() { clearTimeout(timer); timer = setTimeout(preview, 350); }
      var save = h("button", { class: "btn sm", type: "button", text: j.access ? "Save card" : "Save (needs card plan)" });
      save.addEventListener("click", function () {
        save.disabled = true; pay.textContent = "";
        api("member_card_save", null, { design: d }).then(function () { msg.textContent = "Saved. Your next level-up uses this card."; toast("Saved"); })
          .catch(function (e) {
            msg.textContent = e.message;
            if (e.status === 402 && e.payload && e.payload.plans_path) {
              pay.appendChild(h("a", { class: "btn sm", href: e.payload.plans_path, text: "Subscribe" }));
            }
          }).then(function () { save.disabled = false; });
      });
      box.appendChild(h("p", { class: "muted", text: j.access ? "Your design is used on your level-up cards." : "Preview any design for free. Saving needs the card plan; if it lapses, the default card comes back and your design is kept." }));
      box.appendChild(img);
      box.appendChild(sel("Background", "background", o.backgrounds));
      box.appendChild(sel("Font", "font", o.fonts));
      box.appendChild(sel("Avatar shape", "shape", o.shapes));
      box.appendChild(h("p", null, h("b", { text: "Accent " }), color));
      box.appendChild(h("p", null, h("b", { text: "Bio " }), bio));
      /* uploads: background + logo (card plan). Server validates, re-encodes and moderates; only approved files are drawn. */
      var ST = { approved: "Approved", pending: "Waiting for a check (not shown on your card yet)", rejected: "Rejected" };
      function upRow(kind, label, flag, maxBytes, help) {
        var status = h("span", { class: "muted", text: "" }), use = h("input", { type: "checkbox", "aria-label": "Use my " + label }), file = h("input", { type: "file", accept: "image/png,image/jpeg", "aria-label": "Upload " + label });
        var del = h("button", { class: "btn sm ghost", type: "button", text: "Remove" });
        use.checked = !!d[flag];
        use.addEventListener("change", function () { d[flag] = use.checked; queue(); });
        function show(a) { status.textContent = a ? " " + (ST[a.status] || a.status) + (a.reason && a.status !== "approved" ? " \u2013 " + a.reason : "") : " Nothing uploaded"; del.hidden = !a; }
        show(j.assets && j.assets[kind]);
        file.addEventListener("change", function () {
          var f = file.files && file.files[0]; if (!f) return;
          if (f.size > maxBytes) { msg.textContent = label + " is too big (max " + Math.round(maxBytes / 1048576) + " MB)."; file.value = ""; return; }
          status.textContent = " Uploading and checking\u2026"; pay.textContent = "";
          var r = new FileReader();
          r.onload = function () {
            api("member_card_asset", null, { kind: kind, data: String(r.result).split(",")[1] || "" }).then(function (res) {
              show({ status: res.status, reason: res.reason }); if (res.status !== "rejected") { d[flag] = true; use.checked = true; } queue();
            }).catch(function (e) {
              show(j.assets && j.assets[kind]); msg.textContent = e.message;
              if (e.status === 402 && e.payload && e.payload.plans_path) pay.appendChild(h("a", { class: "btn sm", href: e.payload.plans_path, text: "Subscribe" }));
            }).then(function () { file.value = ""; });
          };
          r.readAsDataURL(f);
        });
        del.addEventListener("click", function () {
          api("member_card_asset_delete", null, { kind: kind }).then(function () { d[flag] = false; use.checked = false; show(null); queue(); })
            .catch(function (e) { msg.textContent = e.message; });
        });
        return h("div", { style: "margin:10px 0" }, h("p", null, h("b", { text: label }), status), h("p", { class: "muted", text: help }),
          h("p", null, file, " ", del), h("label", null, use, " Use my " + label.toLowerCase()));
      }
      box.appendChild(h("h4", { text: "Your own artwork" }));
      box.appendChild(upRow("background", "Background", "custom_bg", 8388608, "PNG or JPEG, any shape (it is cropped to 3:1), up to 8 MB. A bigger image makes a bigger, sharper card. Keep the left side calm (avatar) and the middle dark and plain (text)."));
      box.appendChild(upRow("logo", "Logo or picture", "logo", 8388608, "PNG with transparency works best, up to 8 MB. It is placed in the right-hand box and never covers the text."));
      var idea = h("input", { type: "text", maxlength: 120, "aria-label": "Your style idea", placeholder: "e.g. neon city at night, purple and gold" });
      var copy = h("button", { class: "btn sm ghost", type: "button", text: "Copy AI prompt" });
      copy.addEventListener("click", function () {
        var t = String(j.prompt || "").replace("{idea}", idea.value.trim() || "your idea");
        (navigator.clipboard ? navigator.clipboard.writeText(t) : Promise.reject()).then(function () { toast("Prompt copied"); })
          .catch(function () { msg.textContent = "Couldn't copy. Select and copy it from the box below."; box.appendChild(h("textarea", { readonly: "readonly", rows: 6, "aria-label": "AI prompt" , text: t })); });
      });
      box.appendChild(h("p", null, h("b", { text: "Make it with AI " }), idea, " ", copy));
      box.appendChild(h("p", { class: "muted", text: "Paste the prompt into any AI image tool, then upload the result above. Uploads are checked automatically; anything rejected is never shown." }));
      box.appendChild(h("p", null, save)); box.appendChild(pay); box.appendChild(msg);
      if (j.ai) { meter.textContent = "Free website AI chats this week: " + j.ai.used + " / " + j.ai.limit + " \u00b7 resets " + new Date(j.ai.resets_at).toLocaleString(); box.appendChild(meter); }
      if (j.access) { box.appendChild(cardChat(j.ai, meter)); }
      preview();
    }).catch(function (e) { fail(box, e); });
  }

  /* Subscribe: full-screen loader (same rings as the sign-in page) while the server makes the checkout link, so the
     jump to the payment page never looks frozen. Always recoverable: Cancel after a while, and Back from the
     payment page (bfcache restore) clears it. Nothing is granted here; only the payment webhook grants. */
  var payBox = null, payTimer = 0;
  function endCheckoutUi() {
    clearTimeout(payTimer);
    if (payBox && payBox.parentNode) payBox.parentNode.removeChild(payBox);
    payBox = null;
    document.body.classList.remove("paying");
    Array.prototype.forEach.call(document.querySelectorAll("button[data-paybusy]"), function (b) { b.disabled = false; b.removeAttribute("data-paybusy"); });
  }
  window.addEventListener("pageshow", function (ev) { if (ev.persisted || payBox) endCheckoutUi(); });
  function startCheckout(product, provider, btn, msg, guildId) {
    if (payBox) return;
    btn.disabled = true; btn.setAttribute("data-paybusy", "1"); msg.textContent = "";
    var note = h("p", { class: "muted", role: "status", text: "Opening secure checkout\u2026" });
    var cancel = h("button", { class: "btn sm ghost", type: "button", text: "Cancel", hidden: true });
    cancel.addEventListener("click", endCheckoutUi);
    payBox = h("div", { class: "payload", role: "dialog", "aria-modal": "true", "aria-label": "Opening checkout" }, ringsArt(), note, cancel);
    document.body.classList.add("paying");
    document.body.appendChild(payBox);
    payTimer = setTimeout(function () { note.textContent = "Taking longer than usual\u2026"; cancel.hidden = false; }, 8000);
    api("checkout_user", null, { product: product, provider: provider || undefined, guild_id: guildId || undefined }).then(function (r) {
      if (!/^https:\/\//.test(String(r.checkout_url || ""))) throw new Error("Couldn't start checkout.");
      window.location.href = r.checkout_url;
    }).catch(function (e) { endCheckoutUi(); msg.textContent = (e && e.message) || "Couldn't start checkout."; });
  }

  /* Plan cards: one Pay button per gateway the server offers (`pay` follows the bot's payment mode:
     split = Paystack + Gumroad, Paystack only, or Gumroad only). The server re-checks the choice at checkout. */
  function planGrid(offers, pay, msg) {
    var grid = h("div", { class: "quick" });
    var options = (pay && pay.length) ? pay : [{ provider: "", label: "Subscribe" }];
    (offers || []).forEach(function (p) {
      var can = p.state === "none" || p.state === "expired";
      var per = p.period_days > 100 ? "year" : "month";
      var actions = h("div", { class: "row", style: "display:flex;gap:.5rem;flex-wrap:wrap" });
      if (can) options.forEach(function (o) {
        var btn = h("button", { class: "btn sm", type: "button", text: o.label });
        btn.addEventListener("click", function () { startCheckout(p.product, o.provider, btn, msg); });
        actions.appendChild(btn);
      });
      else actions.appendChild(h("span", { class: "badge", text: STATE_LABEL[p.state] || "Active" }));
      grid.appendChild(h("div", { class: "card rv" }, h("h3", { text: p.label }),
        h("div", { class: "stat" }, h("b", { text: "$" + p.price_usd }), h("span", { text: "per " + per })), actions));
    });
    return grid;
  }

  /* ---------- member shell (same sidebar + cards layout as the server dashboard) ---------- */
  var ME_NAV = [["", "home", "Overview"], ["music", "star", "Music"], ["plans", "star", "Plans & billing"], ["servers", "server", "My servers"], ["rank", "trophy", "My rank"], ["clan", "flag", "My clan"], ["leaderboard", "trophy", "Leaderboard"],
    ["card", "trophy", "Level-up card"], ["messages", "mail", "Messages"], ["prefs", "sliders", "Preferences"], ["purchases", "scroll", "Purchases"], ["privacy", "lock", "Privacy & data"]];
  function renderMemberShell(cur) {
    document.body.classList.remove("menu"); S.mod = null;
    app.textContent = ""; renderHeader();
    var nav = h("nav", { class: "nav", "aria-label": "My account" });
    function link(href, name, label, current) {
      return h("a", { href: href, "aria-current": current ? "page" : null }, icon(name), h("span", { text: label }),
        name === "mail" && S.msgUnread ? h("span", { class: "badge-n", text: S.msgUnread > 99 ? "99+" : String(S.msgUnread), "aria-label": S.msgUnread + " unread messages" }) : null);
    }
    ME_NAV.forEach(function (n) { nav.appendChild(link("#/me" + (n[0] ? "/" + n[0] : ""), n[1], n[2], cur === n[0])); });
    nav.appendChild(h("div", { class: "grp", text: "Builders" }));
    nav.appendChild(link("#/dev", "code", "Developer mode", cur === "dev"));
    nav.appendChild(link("#/bots", "code", "My bots", cur === "bots"));
    addMore(nav, "#/dev");
    var side = h("aside", { class: "side", id: "side" },
      h("div", { class: "srvhead" }, avatar(S.user.avatar_url, S.user.username),
        h("div", null, h("b", { text: S.user.username }), h("a", { href: "#/", text: "Switch to servers" }))), nav);
    var main = h("main", { id: "main", class: "main" });
    app.appendChild(h("div", { class: "shell" }, side, main));
    side.addEventListener("click", function (e) { if (e.target.closest("a")) document.body.classList.remove("menu"); });
    return main;
  }
  function pageHead(crumb, title) { return h("div", { class: "page-head rv" }, h("p", { class: "crumb", text: crumb }), h("h1", { text: title })); }
  function when2(iso) { try { return new Date(iso).toLocaleDateString(); } catch (e) { return ""; } }

  function trackCard(t) {
    return h("div", { class: "card entry rv" + (t.featured ? " music-featured" : "") },
      h("div", { class: "entry-top" }, h("b", { text: t.title }), t.featured ? h("span", { class: "tag music-badge", text: "New banger" }) : null, t.genre ? h("span", { class: "tag", text: t.genre }) : null),
      h("p", { class: "muted", text: t.artist || "" }),
      h("a", { class: "btn sm primary", href: t.link, target: "_blank", rel: "noopener noreferrer", text: "Stream" }));
  }
  // limit: how many tracks to show (the overview shows a few, the Music page shows all).
  function myMusic(limit) {
    var list = h("div", { class: "audit" }, h("div", { class: "skel", style: "height:90px" }));
    api("member_music").then(function (r) {
      list.textContent = "";
      var tracks = r.tracks.slice().sort(function (a, b) { return (b.featured === true) - (a.featured === true); });
      if (!tracks.length) list.appendChild(h("p", { class: "muted", text: "No tracks yet. New music appears here first." }));
      (limit ? tracks.slice(0, limit) : tracks).forEach(function (t) { list.appendChild(trackCard(t)); });
      list.appendChild(h("div", { class: "owner-bar" }, limit ? h("a", { class: "btn sm primary", href: "#/me/music", text: "All music" }) : null,
        h("a", { class: "btn sm ghost", href: r.page, target: "_blank", rel: "noopener noreferrer", text: "Open the Music page" })));
    }).catch(function (e) { if (e.message !== "401") { list.textContent = ""; fail(list, e); } });
    return list;
  }
  function meMusic(main) {
    add(main, [pageHead("Music", "Music library"), h("p", { class: "muted", text: "Stream our tracks from the website. In Discord, run /music." }), myMusic()]);
  }

  function meOverview(main) {
    var stats = h("div", { class: "stats" }), quick = h("div", { class: "quick" });
    function stat(v, l) { return h("div", { class: "card stat rv" }, h("b", { text: String(v) }), h("span", { text: l })); }
    add(main, [pageHead("Overview", "Welcome, " + S.user.username), stats,
      h("h2", { text: "\uD83C\uDFA7 Music" }), myMusic(3)]);
    var go = [["plans", "star", "Plans & billing", "Subscribe, renew and see what is active."], ["servers", "server", "My servers", "Your level, rank and coins in each server."], ["rank", "trophy", "My rank", "Your global rank and best server rank."], ["clan", "flag", "My clan", "Your clan and chief seat in each server."], ["leaderboard", "trophy", "Leaderboard", "See the top players across every server."],
      ["card", "trophy", "Level-up card", "Design the card shown when you level up."], ["prefs", "sliders", "Preferences", "Language, currency, AI character and pings."],
      ["messages", "mail", "Messages", "Message friends from your servers."], ["purchases", "scroll", "Purchases", "Every payment on your account."], ["privacy", "lock", "Privacy & data", "Pricing, what we store, and deleting your data."]];
    go.forEach(function (g, i) {
      quick.appendChild(h("div", { class: "card q rv", style: "--i:" + i }, icon(g[1]), h("div", { class: "grow" }, h("a", { href: "#/me/" + g[0], text: g[2] }), h("small", { text: g[3] })),
        h("a", { class: "btn sm ghost", href: "#/me/" + g[0], text: "Open" })));
    });
    quick.appendChild(h("div", { class: "card q rv" }, icon("code"), h("div", { class: "grow" }, h("a", { href: "#/dev", text: "Developer mode" }), h("small", { text: "AI chat and tools for builders." })),
      h("a", { class: "btn sm ghost", href: "#/dev", text: "Open" })));
    var meters = h("div", null);
    main.appendChild(meters);
    api("member_usage").then(function (j) {
      (j.meters || []).forEach(function (m) {
        var pct = m.limit ? Math.min(100, Math.round(100 * m.used / m.limit)) : 0;
        meters.appendChild(h("div", { class: "card rv", style: "margin-bottom:12px" }, h("h3", { text: m.label }),
          h("div", { role: "progressbar", "aria-valuemin": 0, "aria-valuemax": m.limit, "aria-valuenow": m.used, "aria-label": m.label, style: "height:8px;border-radius:4px;background:var(--tint)" },
            h("div", { style: "height:8px;border-radius:4px;background:var(--accent,#5865F2);width:" + pct + "%" })),
          h("p", { class: "muted", text: m.used + " of " + m.limit + " used \u00b7 resets " + new Date(m.resets_at).toLocaleString() })));
      });
    }).catch(function () { /* meters are optional; the rest of the page still works */ });
    main.appendChild(h("h2", { text: "Your account" })); main.appendChild(quick);
    Promise.all([api("member_servers"), api("member_status")]).then(function (res) {
      var list = res[0].servers || [], items = (res[1].entitlements || []).filter(function (e) { return e.state === "active" || e.state === "cancelled" || e.state === "past_due"; });
      var best = list.reduce(function (m, g) { return Math.max(m, g.level || 0); }, 0);
      add(stats, [stat(list.length, "Servers with XP"), stat(best || "\u2013", "Highest level"), stat(items.length, "Active plans"), stat((S.unread || 0) + (S.msgUnread || 0), "Unread messages")]);
    }).catch(function (e) { fail(stats, e); });
  }

  function mePlans(main) {
    var msg = h("p", { class: "muted", role: "status", text: "" }), active = section("Active plans"), shop = h("div", null, loadEl());
    add(main, [pageHead("Plans & billing", "Plans & purchases"), active, h("h2", { text: "Subscriptions" }),
      h("p", { class: "muted", text: "Subscriptions renew automatically until cancelled. Access starts after payment is confirmed." }), shop,
      h("h2", { text: "One-time purchases" }), h("p", { class: "muted", text: "These are the same add-ons and server upgrades sold inside the Discord bot. Select the server they should unlock on." }),
      h("div", { id: "member-purchase-grid", class: "quick" }), msg]);
    Promise.all([api("member_status"), api("member_plans")]).then(function (res) {
      var items = res[0].entitlements || [];
      if (!items.length) active.appendChild(h("p", { class: "muted", text: "You have no active plans." }));
      items.forEach(function (e) { active.appendChild(h("p", null, h("b", { text: PRODUCT_LABEL[e.product] || e.product }), " · " + (STATE_LABEL[e.state] || e.state) + (e.expires_at ? " · until " + when2(e.expires_at) : ""))); });
      shop.textContent = ""; shop.appendChild(planGrid(res[1].plans, res[1].pay, msg));
      var grid = document.getElementById("member-purchase-grid"), servers = res[1].servers || [], options = res[1].pay || [];
      grid.textContent = "";
      (res[1].purchases || []).forEach(function (p) {
        var selector = h("select", { class: "input", "aria-label": "Server for " + p.label });
        selector.appendChild(h("option", { value: "", text: "Choose a server…" }));
        servers.forEach(function (sv) { selector.appendChild(h("option", { value: sv.guild_id, text: sv.name })); });
        var actions = h("div", { class: "row", style: "display:flex;gap:.5rem;flex-wrap:wrap" });
        options.forEach(function (o) {
          var btn = h("button", { class: "btn sm", type: "button", text: o.label });
          btn.addEventListener("click", function () {
            if (p.server_required && !selector.value) { msg.textContent = "Choose the server this purchase should unlock on."; selector.focus(); return; }
            startCheckout(p.product, o.provider, btn, msg, p.server_required ? selector.value : null);
          });
          actions.appendChild(btn);
        });
        var card = h("div", { class: "card rv" }, h("h3", { text: p.label }), h("p", { class: "muted", text: p.description }),
          h("div", { class: "stat" }, h("b", { text: "$" + p.price_usd }), h("span", { text: "one-time" })));
        if (p.server_required) card.appendChild(selector);
        card.appendChild(actions); grid.appendChild(card);
      });
      if (!(res[1].purchases || []).length) grid.appendChild(h("p", { class: "muted", text: "No one-time products are currently configured." }));
    }).catch(function (e) { shop.textContent = ""; fail(shop, e); });
  }

  function meServers(main) {
    var box = h("div", null, loadEl());
    add(main, [pageHead("My servers", "Your levels"), box]);
    api("member_servers").then(function (j) {
      box.textContent = "";
      var list = j.servers || [];
      if (!list.length) { box.appendChild(h("div", { class: "card empty" }, h("p", { class: "muted", text: "Chat in a server with the bot to start earning XP. Your levels will show up here." }))); return; }
      var grid = h("div", { class: "grid" }); box.appendChild(grid);
      list.forEach(function (g) {
        var pct = g.xp_for_next ? Math.min(100, Math.round(100 * g.xp_in_level / g.xp_for_next)) : 0;
        var ping = h("input", { type: "checkbox", "aria-label": "Level-up pings in " + g.name }); ping.checked = !g.ping_optout;
        ping.addEventListener("change", function () {
          api("member_pref_set", null, { kind: "level_ping", guild_id: g.guild_id, value: !ping.checked }).then(function () { toast("Saved"); })
            .catch(function (e) { ping.checked = !ping.checked; toast(e.message, "err"); });
        });
        grid.appendChild(h("div", { class: "card rv" }, h("h3", { text: g.name }), g.bot ? h("small", { class: "muted", text: "via " + g.bot }) : null,
          h("p", { class: "muted", text: "Level " + g.level + " \u00b7 Rank #" + g.rank + " of " + g.players + (g.coins == null ? "" : " \u00b7 " + g.coin_symbol + " " + g.coins.toLocaleString() + " " + g.coin_name) }),
          h("div", { role: "progressbar", "aria-valuemin": 0, "aria-valuemax": 100, "aria-valuenow": pct, "aria-label": "Progress to next level", style: "height:8px;border-radius:4px;background:var(--tint)" },
            h("div", { style: "height:8px;border-radius:4px;background:var(--accent,#5865F2);width:" + pct + "%" })),
          h("p", { class: "muted", text: g.xp_in_level.toLocaleString() + " / " + g.xp_for_next.toLocaleString() + " XP to level " + (g.level + 1) }),
          h("label", null, ping, " Ping me when I level up")));
      });
    }).catch(function (e) { box.textContent = ""; fail(box, e); });
  }

  function meBoard(main) {
    var box = h("div", { class: "lbx" }, loadEl()), page = 0, top3 = null, seq = 0;
    add(main, [h("section", { class: "lbx-hero rv" },
      h("p", { class: "lbx-eyebrow", text: "PRIME COMMUNITY" }),
      h("h1", { text: "Global XP Leaderboard" }),
      h("p", { class: "lbx-intro", text: "The top players across PRIME communities, ranked by total XP." })), box]);
    function fmt(n) { return (+n || 0).toLocaleString("en-US"); }
    function okAvatar(u) { return typeof u === "string" && /^https:\/\/(cdn|media)\.discordapp\.(com|net)\//.test(u); }
    function av(e, size) {
      var a = h("span", { class: "lbx-av " + size + (e.hidden ? " is-hidden" : ""), "aria-hidden": "true" },
        h("span", { class: "lbx-av-i", text: e.hidden ? "?" : (String(e.name || "?").trim().charAt(0) || "?").toUpperCase() }));
      if (!e.hidden && okAvatar(e.avatar)) {
        var img = h("img", { alt: "", width: 96, height: 96, loading: "lazy", referrerpolicy: "no-referrer" });
        img.addEventListener("error", function () { img.remove(); });
        img.addEventListener("load", function () { a.classList.add("has-img"); });
        img.src = e.avatar; a.appendChild(img);
      }
      return a;
    }
    function nm(e, cls) { return h("span", { class: cls + (e.hidden ? " is-hidden" : ""), text: (e.hidden ? "Hidden player" : e.name) + (e.you ? " (you)" : "") }); }
    function podium(list) {
      var wrap = h("div", { class: "lbx-podium", role: "list", "aria-label": "Top three players" });
      list.slice(0, 3).forEach(function (e) {
        wrap.appendChild(h("article", { class: "lbx-pod pod-" + e.rank + (e.you ? " is-you" : ""), role: "listitem",
          "aria-label": "Rank " + e.rank + ": " + (e.hidden ? "Hidden player" : e.name) + ", level " + e.level + ", " + fmt(e.xp) + " XP" },
          h("span", { class: "lbx-medal", text: String(e.rank) }), av(e, "xl"), nm(e, "lbx-pod-name"),
          h("span", { class: "lbx-pod-level", text: "Level " + e.level }), h("span", { class: "lbx-pod-xp", text: fmt(e.xp) + " XP" }),
          h("span", { class: "lbx-step", "aria-hidden": "true" }, h("b", { text: String(e.rank) }))));
      });
      return wrap;
    }
    function load() {
      var my = ++seq;
      var main = api("member_leaderboard", { page: page });
      var extra = (page > 0 && !top3) ? api("member_leaderboard", { page: 0 }).catch(function () { return null; }) : null;
      Promise.all([main, extra]).then(function (res) {
        if (my !== seq) return;
        var j = res[0];
        if (page === 0) top3 = j.entries.slice(0, 3); else if (res[1]) top3 = res[1].entries.slice(0, 3);
        box.textContent = "";
        var show = h("input", { type: "checkbox", "aria-label": "Show my name on the web leaderboard" }); show.checked = !!j.show_me;
        show.addEventListener("change", function () {
          api("member_board_pref", null, { show: show.checked }).then(function () { toast("Saved"); top3 = null; load(); })
            .catch(function (e) { show.checked = !show.checked; toast(e.message, "err"); });
        });
        if (j.total > 0) box.appendChild(h("p", { class: "lbx-total", text: fmt(j.total) + (j.total === 1 ? " ranked player" : " ranked players") }));
        if (j.me) box.appendChild(h("div", { class: "lbx-me" }, h("b", { text: "You: #" + fmt(j.me.rank) + " of " + fmt(j.me.players) }),
          h("span", { class: "muted", text: fmt(j.me.xp) + " XP \u00b7 Level " + j.me.level })));
        if (!j.entries.length) { box.appendChild(h("div", { class: "card empty" }, h("p", { class: "muted", text: "Nobody has earned XP yet." }))); }
        else {
          if (top3 && top3.length) box.appendChild(podium(top3));
          var rows = page === 0 ? j.entries.slice(3) : j.entries;
          if (rows.length) {
            var ol = h("ol", { class: "lbx-list", "aria-label": "Player rankings" }); box.appendChild(ol);
            rows.forEach(function (e) {
              ol.appendChild(h("li", { class: "lbx-row" + (e.you ? " is-you" : "") }, h("span", { class: "lbx-rank", text: "#" + e.rank }), av(e, "sm"), nm(e, "lbx-name"),
                h("span", { class: "lbx-stats" }, h("span", { class: "lbx-level", text: "Level " + e.level }), h("span", { class: "lbx-xp", text: fmt(e.xp) + " XP" }))));
            });
          }
          var prev = h("button", { class: "btn sm", text: "\u2190 Previous", type: "button" }), next = h("button", { class: "btn sm", text: "Next \u2192", type: "button" });
          prev.disabled = page <= 0; next.disabled = page >= j.pages - 1;
          prev.addEventListener("click", function () { page--; load(); }); next.addEventListener("click", function () { page++; load(); });
          if (j.pages > 1) box.appendChild(h("nav", { class: "lbx-pager", "aria-label": "Leaderboard pages" }, prev, h("span", { class: "lbx-page", "aria-live": "polite", text: "Page " + (page + 1) + " of " + j.pages }), next));
        }
        box.appendChild(h("label", { class: "lbx-pref muted" }, show, h("span", { text: " Show my name and picture on the leaderboard, including the public website (otherwise I appear as \u201cHidden player\u201d)" })));
      }).catch(function (e) { if (my !== seq) return; box.textContent = ""; fail(box, e); });
    }
    load();
  }

  function meRank(main) {
    var box = h("div", null, loadEl());
    add(main, [pageHead("My rank", "Where you stand"), box]);
    api("member_rank").then(function (j) {
      box.textContent = "";
      if (!j.global) { box.appendChild(h("div", { class: "card empty" }, h("p", { class: "muted", text: "You have no XP yet. Chat in a server with the bot and your rank will appear here." }))); return; }
      var g = j.global, pct = g.xp_for_next ? Math.min(100, Math.round(100 * g.xp_in_level / g.xp_for_next)) : 0;
      box.appendChild(h("div", { class: "card rv" }, h("h3", { text: "Global rank" }),
        h("p", { text: "#" + g.rank.toLocaleString() + " of " + g.players.toLocaleString() + " players" }),
        h("p", { class: "muted", text: g.total_xp.toLocaleString() + " XP \u00b7 Level " + g.level }),
        h("div", { role: "progressbar", "aria-valuemin": 0, "aria-valuemax": 100, "aria-valuenow": pct, "aria-label": "Progress to next level", style: "height:8px;border-radius:4px;background:var(--tint)" },
          h("div", { style: "height:8px;border-radius:4px;background:var(--accent,#5865F2);width:" + pct + "%" })),
        h("p", { class: "muted", text: g.xp_in_level.toLocaleString() + " / " + g.xp_for_next.toLocaleString() + " XP to level " + (g.level + 1) })));
      if (j.best) box.appendChild(h("div", { class: "card rv" }, h("h3", { text: "Server ranks" }),
        h("p", { class: "muted", text: "Best: #" + j.best.rank + " of " + j.best.players + " in " + j.best.name + (j.best.bot ? " (" + j.best.bot + ")" : "") }),
        h("p", { class: "muted", text: "Lowest: #" + j.worst.rank + " of " + j.worst.players + " in " + j.worst.name + (j.worst.bot ? " (" + j.worst.bot + ")" : "") }),
        h("a", { class: "btn sm ghost", href: "#/me/servers", text: "All my servers" })));
    }).catch(function (e) { box.textContent = ""; fail(box, e); });
  }

  function meClan(main) {
    var box = h("div", null, loadEl());
    add(main, [pageHead("My clan", "Your clan in each server"), box]);
    api("member_clans").then(function (j) {
      box.textContent = "";
      var list = j.servers || [];
      if (!list.length) { box.appendChild(h("div", { class: "card empty" }, h("p", { class: "muted", text: "You have no XP yet. Chat in a server with the bot and your clan will appear here." }))); return; }
      box.appendChild(h("p", { class: "muted", text: "Everyone is locked into one clan in each server, and it never changes. A chief seat goes to the top 5 players by XP who are at least level 3. Each seat keeps its own clan name, so a seat belongs to the seat, not to the person. This page is read-only." }));
      list.forEach(function (s) {
        var card = h("div", { class: "card rv" }, h("h3", { text: s.name + (s.bot ? " \u00b7 " + s.bot : "") }),
          h("p", { class: "muted", text: "Level " + s.level + " \u00b7 rank #" + s.rank + " of " + s.players }));
        card.appendChild(h("p", { text: s.clan ? "Your clan: " + s.clan.name + " (" + s.clan.members.toLocaleString() + " members)" : "You are not locked into a clan here yet. It happens automatically as you chat." }));
        if (s.chief) card.appendChild(h("p", { text: "You hold chief seat #" + s.chief.seat + " (" + s.chief.clan + ")." }));
        else card.appendChild(h("p", { class: "muted", text: "No chief seat yet. You need rank #" + s.needs.rank + " or better" + (s.needs.rank_ok ? " (you have it)" : "") + " and level " + s.needs.level + "+" + (s.needs.level_ok ? " (you have it)" : "") + "." }));
        if (s.seats.length) {
          card.appendChild(h("h4", { text: "Chief seats" }));
          s.seats.forEach(function (x) {
            card.appendChild(h("p", { class: "muted", text: "#" + x.seat + " " + x.clan + " \u00b7 " + (x.filled ? (x.you ? "You" : x.holder) : "Empty") }));
          });
        }
        box.appendChild(card);
      });
    }).catch(function (e) { box.textContent = ""; fail(box, e); });
  }

  function mePrefs(main) {
    var prefs = section("My preferences");
    add(main, [pageHead("Preferences", "Preferences"), prefs]);
    api("member_prefs").then(function (j) {
      prefs.appendChild(selectRow("Language", Object.keys(j.languages).map(function (k) { return [k, j.languages[k]]; }), j.language, "language"));
      prefs.appendChild(selectRow("Currency", [["", "Default"]].concat(j.currencies.map(function (c) { return [c, c]; })), j.currency, "currency"));
      prefs.appendChild(selectRow("AI character", Object.keys(j.characters).map(function (k) { return [k, j.characters[k]]; }), j.character, "character"));
      prefs.appendChild(selectRow("AI voice notes", [["auto", "Automatic"], ["off", "Off"]], j.voice, "voice"));
      (j.bot_languages || []).forEach(function (b) {
        prefs.appendChild(selectRow("Language on " + b.bot, Object.keys(j.languages).map(function (k) { return [k, j.languages[k]]; }), b.language, "language", { clone: b.clone }));
      });
      prefs.appendChild(h("p", { class: "muted", text: "Language is saved per bot (the main bot and each custom bot you use). Theme is in the top bar." }));
    }).catch(function (e) { fail(prefs, e); });
  }

  function mePurchases(main) {
    var buys = section("My purchases");
    add(main, [pageHead("Purchases", "Purchases"), buys]);
    api("member_purchases").then(function (j) {
      var list = j.purchases || [];
      if (!list.length) { buys.appendChild(h("p", { class: "muted", text: "No purchases yet." })); return; }
      list.forEach(function (p) {
        buys.appendChild(h("p", null, h("b", { text: p.type.replace(/_/g, " ") }), " \u00b7 " + p.amount.toFixed(2) + " \u00b7 " + p.status + (p.at ? " \u00b7 " + when2(p.at) : "") + (p.bot ? " \u00b7 " + p.bot : "")));
      });
    }).catch(function (e) { fail(buys, e); });
  }

  function meCard(main) {
    var cardSec = section("Custom level-up card");
    add(main, [pageHead("Level-up card", "Level-up card"), cardSec]);
    renderCardEditor(cardSec);
  }

  /* ---------- Messages (Part D): friends from your servers. Text only; the server enforces every rule. ---------- */
  function meMessages(main) {
    var top = h("div"), find = section("Find people"), reqBox = section("Friend requests"), friendsBox = section("Friends"),
      threadBox = h("div"), setBox = section("Settings"), blockBox = section("Blocked");
    add(main, [pageHead("Messages", "Messages"), top, threadBox, friendsBox, find, reqBox, setBox, blockBox]);
    var state = null, openWith = null, timer = 0;

    function person(p, extra) {
      return h("div", { class: "row", style: "align-items:center;gap:10px;margin:6px 0" }, p.avatar ? h("img", { src: p.avatar, alt: "", width: 28, height: 28, referrerpolicy: "no-referrer", style: "border-radius:50%" }) : null,
        h("span", { class: "grow", text: p.name }), extra || null);
    }
    function btn(label, fn, ghost) { return h("button", { class: "btn sm" + (ghost ? " ghost" : ""), type: "button", text: label, onclick: fn }); }
    function act(action, body, done, okMsg) {
      return api(action, null, body).then(function (r) { if (okMsg || r.message) toast(okMsg || r.message); if (done) done(r); return load(); })
        .catch(function (e) { toast((e && e.message) || "That didn't work.", "bad"); });
    }
    function badge(n) { return n ? h("span", { class: "badge-n", text: String(n) }) : null; }

    function draw() {
      top.textContent = ""; friendsBox.textContent = ""; reqBox.textContent = ""; blockBox.textContent = ""; setBox.textContent = "";
      friendsBox.appendChild(h("h3", { text: "Friends" })); reqBox.appendChild(h("h3", { text: "Friend requests" }));
      blockBox.appendChild(h("h3", { text: "Blocked" })); setBox.appendChild(h("h3", { text: "Settings" }));
      top.appendChild(h("p", { class: "muted", text: "Message people who share a server with you and have used this website, once they accept your friend request. Messages are text only and are deleted after " + state.limits.retention_days + " days. Never share passwords or codes." }));
      if (state.banned) top.appendChild(h("p", { role: "alert", text: "Messaging is turned off for your account." }));
      else if (state.messaging_off) top.appendChild(h("p", { role: "alert", text: "Messaging is switched off right now. You can still read, block, report and delete." }));

      if (!state.friends.length) friendsBox.appendChild(h("p", { class: "muted", text: "No friends yet. Find someone from one of your servers below." }));
      state.friends.forEach(function (f) {
        friendsBox.appendChild(person(f, h("span", null, badge(f.unread), " ", btn("Open", function () { openThread(f.user_id); }))));
      });
      if (!state.incoming.length && !state.outgoing.length) reqBox.appendChild(h("p", { class: "muted", text: "No requests waiting." }));
      state.incoming.forEach(function (p) {
        reqBox.appendChild(person(p, h("span", null,
          btn("Accept", function () { act("friend_respond", { other_id: p.user_id, accept: true }, null, "You're now friends."); }), " ",
          btn("Decline", function () { act("friend_respond", { other_id: p.user_id, accept: false }, null, "Declined."); }, true), " ",
          btn("Block", function () { act("friend_block", { other_id: p.user_id }, null, "Blocked."); }, true))));
      });
      state.outgoing.forEach(function (p) {
        reqBox.appendChild(person(p, h("span", null, h("small", { class: "muted", text: "waiting " }), btn("Cancel", function () { act("friend_remove", { other_id: p.user_id }, null, "Request cancelled."); }, true))));
      });
      if (!state.blocked.length) blockBox.appendChild(h("p", { class: "muted", text: "Nobody blocked." }));
      state.blocked.forEach(function (p) { blockBox.appendChild(person(p, btn("Unblock", function () { act("friend_unblock", { other_id: p.user_id }, null, "Unblocked."); }, true))); });

      function toggle(label, key, help) {
        var cb = h("input", { type: "checkbox", id: "set-" + key });
        cb.checked = !!state.settings[key];
        cb.addEventListener("change", function () {
          var b = {}; b[key] = cb.checked;
          act("msg_prefs_set", b, null, "Saved.");
        });
        return h("p", null, cb, " ", h("label", { for: "set-" + key, text: label }), h("br"), h("small", { class: "muted", text: help }));
      }
      setBox.appendChild(toggle("Let people in my servers send me friend requests", "allow_requests", "On by default. Turn it off and nobody new can ask; current friends stay."));
      setBox.appendChild(toggle("Send me a Discord DM when I have unread messages", "dm_notify", "Off by default. At most one generic DM an hour, with no names or message text."));
    }

    function findUi() {
      find.textContent = ""; find.appendChild(h("h3", { text: "Find people" }));
      if (!state.servers.length) { find.appendChild(h("p", { class: "muted", text: "Earn some XP in a server where the bot is, then come back to find people there." })); return; }
      var pick = h("select", { "aria-label": "Server" }, state.servers.map(function (g) { return h("option", { value: g.guild_id + (g.clone ? "@" + g.clone : ""), text: g.clone ? g.name + " \u00b7 " + g.bot : g.name }); }));
      var term = h("input", { type: "text", maxlength: 32, placeholder: "Name starts with\u2026", "aria-label": "Name starts with" });
      var out = h("div", { "aria-live": "polite" });
      function go() {
        var t = term.value.trim(); if (t.length < 2) { toast("Type at least 2 letters.", "bad"); return; }
        out.textContent = "Searching\u2026";
        var pv = pick.value.split("@"), sp = { guild_id: pv[0], query: t }; if (pv[1]) sp.clone = pv[1];
        api("friends_search", sp).then(function (r) {
          out.textContent = "";
          if (!r.results.length) { out.appendChild(h("p", { class: "muted", text: "Nobody found. They may not use this website yet, or they may have requests turned off." })); return; }
          r.results.forEach(function (p) {
            var right = p.relation === "friends" ? h("small", { class: "muted", text: "Friends" })
              : p.relation === "pending_out" ? h("small", { class: "muted", text: "Requested" })
              : btn(p.relation === "pending_in" ? "Accept" : "Add friend", function () { act("friend_request", { other_id: p.user_id }, function (x) { out.textContent = ""; }, null); });
            out.appendChild(person(p, right));
          });
        }).catch(function (e) { out.textContent = ""; out.appendChild(h("p", { class: "muted", text: (e && e.message) || "Search failed." })); });
      }
      term.addEventListener("keydown", function (ev) { if (ev.key === "Enter") go(); });
      find.appendChild(h("div", { class: "row" }, pick, " ", term, " ", btn("Search", go)));
      find.appendChild(out);
    }

    function openThread(id) {
      openWith = id; threadBox.textContent = "";
      var box = section("Conversation"), log = h("div", { "aria-live": "polite", style: "max-height:420px;overflow:auto;margin:8px 0" }), note = h("p", { class: "muted", role: "status" });
      var input = h("textarea", { rows: 3, maxlength: state.limits.max_chars, "aria-label": "Message", style: "width:100%", placeholder: "Write a message\u2026" });
      var send = btn("Send", null), who = h("b", { text: "" });
      box.appendChild(who); box.appendChild(log); box.appendChild(note); box.appendChild(input);
      var bar = h("div", { class: "row" }, send, " ", btn("Refresh", function () { refresh(true); }, true), " ",
        btn("Delete conversation", function () { act("message_thread_delete", { other_id: id }, function () { closeThread(); }, "Deleted."); }, true), " ",
        btn("Unfriend", function () { act("friend_remove", { other_id: id }, function () { closeThread(); }, "Removed."); }, true), " ",
        btn("Block", function () { act("friend_block", { other_id: id }, function () { closeThread(); }, "Blocked."); }, true), " ",
        btn("Report", function () {
          {
            var also = confirm("Block this person as well?");
            act("message_report", { other_id: id, also_block: also }, function () { if (also) closeThread(); });
          }
        }, true), " ", btn("Close", closeThread, true));
      box.appendChild(bar); threadBox.appendChild(box);
      function paint(r) {
        who.textContent = "Chat with " + r.with.name; log.textContent = "";
        r.messages.forEach(function (m) {
          log.appendChild(h("div", { style: "margin:6px 0;white-space:pre-wrap;word-break:break-word;text-align:" + (m.mine ? "right" : "left") },
            h("small", { class: "muted", text: (m.mine ? "You" : r.with.name) + " \u00b7 " + new Date(m.at).toLocaleString() + (m.mine && m.read ? " \u00b7 read" : "") }), h("br"), h("span", { text: m.body })));
        });
        log.scrollTop = log.scrollHeight;
        input.disabled = send.disabled = !r.can_send;
        note.textContent = r.messaging_off ? "Messaging is switched off right now." : r.paused ? "Messaging is paused: you no longer share a server with this person." : "";
      }
      function refresh(markRead) {
        api("messages_thread", { other_id: id }).then(function (r) {
          if (openWith !== id) return; paint(r);
          if (markRead && r.messages.some(function (m) { return !m.mine && !m.read; })) {
            api("message_read", null, { other_id: id }).then(function (x) { S.msgUnread = x.unread_total || 0; load(); }).catch(function () {});
          }
        }).catch(function (e) { note.textContent = (e && e.message) || "Couldn't load this conversation."; });
      }
      function doSend() {
        var text = input.value.trim(); if (!text) return;
        send.disabled = true;
        api("message_send", null, { other_id: id, body: text }).then(function () { input.value = ""; refresh(false); })
          .catch(function (e) { note.textContent = (e && e.message) || "That didn't send."; })
          .then(function () { send.disabled = false; });
      }
      send.addEventListener("click", doSend);
      input.addEventListener("keydown", function (ev) { if ((ev.ctrlKey || ev.metaKey) && ev.key === "Enter") doSend(); });
      refresh(true);
      clearInterval(timer);
      timer = setInterval(function () { if (!document.body.contains(box) || document.hidden) { if (!document.body.contains(box)) clearInterval(timer); return; } refresh(true); }, 20000);
      box.scrollIntoView && box.scrollIntoView({ block: "nearest" });
    }
    function closeThread() { openWith = null; clearInterval(timer); threadBox.textContent = ""; }

    function load() {
      return api("friends_list").then(function (r) {
        state = r; S.msgUnread = r.unread_total || 0; draw(); findUi();
      }).catch(function (e) { top.textContent = ""; fail(top, e); });
    }
    load();
  }

  function mePrivacy(main) {
    var plans = section("Pricing"), data = section("Your data"), danger = section("Delete my data");
    var note = h("p", { class: "muted", role: "status", text: "" });
    add(main, [pageHead("Privacy & data", "Privacy & data"), plans, data, danger]);
    plans.appendChild(h("p", { class: "muted", text: "Prices are in USD. Plans renew automatically and you can cancel any time; access runs to the end of the period you paid for." }));
    api("member_plans").then(function (j) {
      (j.plans || []).forEach(function (p) {
        plans.appendChild(h("p", null, h("b", { text: p.label }), " \u00b7 $" + p.price_usd + " per " + (p.period_days >= 360 ? "year" : "month")));
      });
      plans.appendChild(h("a", { class: "btn sm ghost", href: "#/me/plans", text: "Plans & billing" }));
    }).catch(function (e) { fail(plans, e); });
    [["What we store", "Your level-up card design and uploads, your saved AI provider keys (encrypted, never shown again), receipts for saved exports (the files themselves are encrypted), and a record that you signed in to this dashboard."],
     ["What we keep either way", "Payment records and your plans (needed for billing and refunds), weekly chat counters (so limits can't be reset), and your XP, coins and moderation records inside servers."],
     ["What we don't store", "Your AI chats. They live only in this page and disappear when you close it."]
    ].forEach(function (r) { data.appendChild(h("p", null, h("b", { text: r[0] + ". " }), r[1])); });
    danger.appendChild(h("p", { class: "muted", text: "This removes your card design and uploads, saved AI keys, export receipts and files, and signs you out everywhere. It can't be undone. Payments and in-server records are kept." }));
    var box = h("input", { type: "text", autocomplete: "off", spellcheck: "false", "aria-label": "Type DELETE MY DATA to confirm", placeholder: "DELETE MY DATA", style: "max-width:260px" });
    var go = h("button", { class: "btn sm", type: "button", text: "Delete my data" });
    function stepUp() {
      note.textContent = "Confirm it's you: opening Discord\u2026";
      api("member_stepup", null, {}).then(function (r) { location.href = r.url; })
        .catch(function (e) { note.textContent = (e && e.message) || "Couldn't start the sign-in."; });
    }
    go.addEventListener("click", function () {
      if (box.value !== "DELETE MY DATA") { note.textContent = "Type DELETE MY DATA to confirm."; return; }
      go.disabled = true; note.textContent = "Deleting\u2026";
      api("member_data_delete", null, { confirm: box.value }).then(function () {
        localStorage.removeItem(KEY); note.textContent = "Your data was deleted. Signing you out\u2026";
        setTimeout(function () { location.href = location.pathname; }, 1500);
      }).catch(function (e) {
        go.disabled = false;
        if (e && e.payload && e.payload.code === "stepup_required") {
          note.textContent = ""; note.appendChild(document.createTextNode("Confirm it's you first. "));
          note.appendChild(h("button", { class: "btn sm ghost", type: "button", text: "Sign in with Discord again", onclick: stepUp }));
        } else { note.textContent = (e && e.message) || "That didn't work. Try again."; }
      });
    });
    danger.appendChild(h("div", { class: "row", style: "gap:8px;flex-wrap:wrap" }, box, go)); danger.appendChild(note);
  }

  function renderMe(sec) {
    var pages = { "": meOverview, plans: mePlans, servers: meServers, rank: meRank, music: meMusic, clan: meClan, leaderboard: meBoard, prefs: mePrefs, purchases: mePurchases, card: meCard, messages: meMessages, privacy: mePrivacy };
    sec = sec || "";
    if (!pages[sec]) { location.hash = "#/me"; return; }
    pages[sec](renderMemberShell(sec));
  }

  /* ---------- Developer mode (#/dev): always opens; the server decides what is unlocked (402 on every other dev_* route) ---------- */
  /* Developer chat: the conversation lives only in this page (never stored); the server enforces the weekly allowance. */
  function devChat() {
    var box = section("AI chat"), history = [], busy = false;
    var meter = h("p", { class: "muted", role: "status", text: "" });
    var log = h("div", { "aria-live": "polite", style: "max-height:420px;overflow:auto;margin:8px 0" });
    var input = h("textarea", { rows: 3, maxlength: 4000, "aria-label": "Message", placeholder: "Ask anything about your code\u2026", style: "width:100%" });
    var pick = h("select", { "aria-label": "Model", style: "margin-right:8px" }, h("option", { value: "default", text: "Bot AI (default)" }));
    var send = h("button", { class: "btn sm", type: "button", text: "Send" });
    var fresh = h("button", { class: "btn sm ghost", type: "button", text: "New chat" });
    var saveChat = h("button", { class: "btn sm ghost", type: "button", text: "Save chat" });
    S.chatInsert = function (text) { input.value = (input.value ? input.value + "\n\n" : "") + text; input.focus(); };
    function line(role, text) {
      log.appendChild(h("div", { style: "margin:8px 0;white-space:pre-wrap;word-break:break-word" }, h("b", { text: role === "user" ? "You: " : "AI: " }), h("span", { text: text })));
      log.scrollTop = log.scrollHeight;
    }
    function showModels(u) {
      var cur = pick.value || "default";
      pick.textContent = "";
      (u.models || []).forEach(function (m) { pick.appendChild(h("option", { value: m.id, text: m.label })); });
      pick.value = cur; if (pick.value !== cur) pick.value = "default";
    }
    function showUsage(u) {
      showModels(u);
      meter.textContent = u.remaining + " of " + u.limit + " chats left this week \u00b7 resets " + new Date(u.resets_at).toLocaleString();
    }
    api("dev_usage").then(showUsage).catch(function (e) { meter.textContent = (e && e.message) || "Couldn't load your usage."; });
    function go() {
      var text = input.value.trim();
      if (!text || busy) return;
      busy = true; send.disabled = true; input.value = "";
      history.push({ role: "user", content: text }); line("user", text);
      api("dev_chat", null, { messages: history, model: pick.value || "default" }).then(function (r) {
        history.push({ role: "assistant", content: r.reply }); line("assistant", r.reply);
        if (r.own_key) { meter.textContent = "Answered with your own key. This doesn't use your weekly chats."; } else { showUsage(r); }
      }).catch(function (e) {
        history.pop(); input.value = text; meter.textContent = (e && e.message) || "That didn't work. Try again.";
      }).then(function () { busy = false; send.disabled = false; input.focus(); });
    }
    send.addEventListener("click", go);
    input.addEventListener("keydown", function (ev) { if ((ev.ctrlKey || ev.metaKey) && ev.key === "Enter") go(); });
    fresh.addEventListener("click", function () { history = []; log.textContent = ""; });
    saveChat.addEventListener("click", function () {
      if (!history.length) { meter.textContent = "Nothing to save yet."; return; }
      var md = history.map(function (m) { return (m.role === "user" ? "**You:** " : "**AI:** ") + m.content; }).join("\n\n");
      saveChat.disabled = true;
      api("dev_export_create", null, { kind: "note", name: "chat " + new Date().toISOString().slice(0, 16).replace("T", " "), content: md })
        .then(function (r) { meter.textContent = r.dm_sent ? "Saved. A copy is in your DMs and on this page under Exports." : "Saved under Exports below (we couldn't DM you)."; refreshExports(); })
        .catch(function (e) { meter.textContent = (e && e.message) || "Couldn't save the chat."; })
        .then(function () { saveChat.disabled = false; });
    });
    box.appendChild(h("p", { class: "muted", text: "Uses the bot's own AI. Chats aren't saved on our servers; closing this page clears the conversation. Never paste passwords or API keys." }));
    box.appendChild(meter); box.appendChild(log); box.appendChild(input);
    box.appendChild(h("div", { class: "row" }, pick, send, " ", fresh, " ", saveChat));
    return box;
  }

  /* Exports: files are encrypted before they leave this server; the list shows names, sizes and dates only. */
  var refreshExports = function () {};
  function devExports() {
    var box = section("Exports");
    var note = h("p", { class: "muted", role: "status", text: "" });
    var list = h("div", null);
    box.appendChild(h("p", { class: "muted", text: "Saved chats and files. They are encrypted when stored. You also get a copy by DM when you save one. After your plan ends you can still download them for 7 days." }));
    box.appendChild(list); box.appendChild(note);
    function save(name, text) {
      var url = URL.createObjectURL(new Blob([text], { type: "text/plain;charset=utf-8" }));
      var a = h("a", { href: url, download: name }); document.body.appendChild(a); a.click(); a.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 4000);
    }
    function draw(r) {
      list.textContent = "";
      var xs = r.exports || [];
      if (!xs.length) list.appendChild(h("p", { class: "muted", text: "Nothing exported yet. Use \"Save chat\" in the chat." }));
      xs.forEach(function (x) {
        var dl = h("button", { class: "btn sm ghost", type: "button", text: "Download" });
        var rm = h("button", { class: "btn sm ghost", type: "button", text: "Delete" });
        dl.addEventListener("click", function () {
          api("dev_export_download", { id: x.id }).then(function (f) { save(f.name, f.content); }).catch(function (e) { note.textContent = (e && e.message) || "Couldn't download that."; });
        });
        rm.addEventListener("click", function () {
          api("dev_export_delete", null, { id: x.id }).then(load).catch(function (e) { note.textContent = (e && e.message) || "Couldn't delete that."; });
        });
        list.appendChild(h("div", { class: "row", style: "margin:6px 0;gap:8px;align-items:center" },
          h("b", { text: x.name }), h("span", { class: "muted", text: Math.max(1, Math.round(x.size / 1024)) + " KB \u00b7 " + when2(x.created_at) }), dl, rm));
      });
    }
    function load() { return api("dev_export_list").then(draw).catch(function (e) { list.textContent = ""; fail(list, e); }); }
    refreshExports = load; load();
    return box;
  }

  /* Bring your own AI key. The key goes server to provider only and is never shown again (last 4 + date only). */
  function devKeys() {
    var box = section("Your own AI keys");
    var note = h("p", { class: "muted", role: "status", text: "" });
    var list = h("div", null);
    box.appendChild(h("p", { class: "muted", text: "Add an API key from Anthropic, Groq or OpenAI (not a Claude.ai or ChatGPT login). It is encrypted, never shown again, and used only to answer your own chats. Chats on your own key don't use your weekly 50." }));
    box.appendChild(list); box.appendChild(note);
    var prov = h("select", { "aria-label": "Provider" });
    var key = h("input", { type: "password", autocomplete: "off", spellcheck: "false", maxlength: 300, "aria-label": "API key", placeholder: "Paste API key", style: "width:100%;max-width:420px" });
    var save = h("button", { class: "btn sm", type: "button", text: "Save key" });
    var form = h("div", { class: "row", style: "margin-top:8px;gap:8px;flex-wrap:wrap" }, prov, key, save);
    box.appendChild(form);
    function stepUp() {
      note.textContent = "Confirm it's you: opening Discord\u2026";
      api("dev_stepup", null, {}).then(function (r) { location.href = r.url; })
        .catch(function (e) { note.textContent = (e && e.message) || "Couldn't start the sign-in."; });
    }
    function guard(p) {
      return p.catch(function (e) {
        if (e && e.payload && e.payload.code === "stepup_required") {
          note.textContent = "";
          note.appendChild(document.createTextNode("Confirm it's you first. "));
          note.appendChild(h("button", { class: "btn sm ghost", type: "button", text: "Sign in with Discord again", onclick: stepUp }));
          return null;
        }
        note.textContent = (e && e.message) || "That didn't work. Try again."; return null;
      });
    }
    function draw(r) {
      if (!r) return;
      list.textContent = "";
      var cs = r.connections || [];
      if (!cs.length) list.appendChild(h("p", { class: "muted", text: "No keys saved yet." }));
      cs.forEach(function (c) {
        var rm = h("button", { class: "btn sm ghost", type: "button", text: "Remove" });
        rm.addEventListener("click", function () {
          guard(api("dev_key_remove", null, { provider: c.provider })).then(function (x) { if (x) { note.textContent = c.label + " key removed."; draw(x); } });
        });
        list.appendChild(h("div", { class: "row", style: "margin:6px 0;gap:8px;align-items:center" },
          h("b", { text: c.label }), h("span", { class: "muted", text: "ends in " + c.last4 + (c.updated_at ? " \u00b7 added " + when2(c.added_at) : "") }), rm));
      });
    }
    save.addEventListener("click", function () {
      var v = key.value.trim();
      if (!v) { note.textContent = "Paste your API key first."; return; }
      save.disabled = true; note.textContent = "Checking the key\u2026";
      guard(api("dev_key_save", null, { provider: prov.value, key: v })).then(function (x) {
        save.disabled = false;
        if (x) { key.value = ""; note.textContent = "Saved. The key is hidden from now on."; draw(x); }
      });
    });
    api("dev_keys").then(function (r) {
      (r.providers || []).forEach(function (p) { prov.appendChild(h("option", { value: p.id, text: p.label })); });
      draw(r);
    }).catch(function (e) { fail(box, e); });
    return box;
  }

  /* GitHub connect (C4, read-only): browse a repo, attach a file or a diff to the AI chat. Server data only ever goes in via textContent. */
  /* Scheduled jobs: presets only (UTC); the server enforces the cap, the interval and the plan. */
  function devJobs() {
    var box = section("Scheduled jobs"), list = h("div", null), note = h("p", { class: "muted", role: "status", text: "" }), editing = null;
    box.appendChild(h("p", { class: "muted", text: "Run a reminder, a saved note or an AI prompt on a schedule (UTC, at most 5 jobs, never closer than an hour). Results arrive by DM and in Exports. AI prompts use your weekly 50 chats unless you pick your own key." }));
    box.appendChild(list);
    var kind = h("select", { "aria-label": "Kind" }), name = h("input", { type: "text", maxlength: 60, placeholder: "Job name", "aria-label": "Job name" });
    var preset = h("select", { "aria-label": "How often" }, [["hourly", "Every hour"], ["daily", "Every day"], ["weekly", "Every week"]].map(function (o) { return h("option", { value: o[0], text: o[1] }); }));
    var day = h("select", { "aria-label": "Day" }), hour = h("input", { type: "number", min: 0, max: 23, value: 9, "aria-label": "Hour (UTC)", style: "width:64px" });
    var minute = h("input", { type: "number", min: 0, max: 59, value: 0, "aria-label": "Minute", style: "width:64px" });
    var text = h("textarea", { rows: 3, maxlength: 4000, placeholder: "Text or prompt", "aria-label": "Text or prompt", style: "width:100%;max-width:520px" });
    var model = h("select", { "aria-label": "Model" }, [h("option", { value: "default", text: "Bot AI (default)" }), h("option", { value: "anthropic", text: "Claude (my key)" }),
      h("option", { value: "groq", text: "Groq (my key)" }), h("option", { value: "openai", text: "OpenAI (my key)" })]);
    var save = h("button", { class: "btn sm", type: "button", text: "Add job" }), cancel = h("button", { class: "btn sm ghost", type: "button", text: "Cancel edit" });
    cancel.hidden = true;
    var form = h("div", { class: "row", style: "margin-top:8px;gap:8px;flex-wrap:wrap" }, kind, name, preset, day, hour, minute, model, text, save, cancel);
    box.appendChild(form); box.appendChild(note);
    function fit() { day.hidden = preset.value !== "weekly"; hour.hidden = preset.value === "hourly"; model.hidden = kind.value !== "ai_prompt"; }
    preset.addEventListener("change", fit); kind.addEventListener("change", fit);
    function reset() { editing = null; name.value = ""; text.value = ""; kind.disabled = false; save.textContent = "Add job"; cancel.hidden = true; }
    cancel.addEventListener("click", reset);
    function draw(j) {
      list.textContent = "";
      if (j.switched_off) list.appendChild(h("p", { class: "muted", text: "Scheduled jobs are switched off by the bot owner right now." }));
      if (!j.jobs.length) list.appendChild(h("p", { class: "muted", text: "No jobs yet." }));
      j.jobs.forEach(function (x) {
        var tog = h("button", { class: "btn sm ghost", type: "button", text: x.enabled ? "Pause" : "Resume" }), ed = h("button", { class: "btn sm ghost", type: "button", text: "Edit" });
        var del = h("button", { class: "btn sm ghost", type: "button", text: "Delete" });
        tog.addEventListener("click", function () { api("dev_job_toggle", null, { id: x.id, enabled: !x.enabled }).then(load).catch(function (e) { note.textContent = e.message; }); });
        del.addEventListener("click", function () { api("dev_job_delete", null, { id: x.id }).then(function () { reset(); load(); }).catch(function (e) { note.textContent = e.message; }); });
        ed.addEventListener("click", function () {
          editing = x; var sc = x.schedule.split("@");
          kind.value = x.kind; kind.disabled = true; name.value = x.name; text.value = x.text; model.value = x.model || "default";
          preset.value = sc[0]; if (sc[0] === "hourly") minute.value = sc[1]; else { var t = sc[sc.length - 1].split(":"); hour.value = t[0]; minute.value = t[1]; if (sc[0] === "weekly") day.value = sc[1]; }
          save.textContent = "Save changes"; cancel.hidden = false; fit();
        });
        list.appendChild(h("div", { class: "row", style: "margin:6px 0;gap:8px;align-items:center;flex-wrap:wrap" },
          h("b", { text: x.name }), h("span", { class: "muted", text: j.kinds[x.kind] + " \u00b7 " + x.schedule.replace("@", " ") + " UTC"
            + (x.paused ? " \u00b7 paused (plan ended)" : (x.enabled ? "" : " \u00b7 off")) + (x.last_status ? " \u00b7 last: " + x.last_status : "") }), tog, ed, del));
      });
    }
    function load() { return api("dev_jobs").then(function (j) { draw(j); }).catch(function (e) { fail(list, e); }); }
    api("dev_jobs").then(function (j) {
      Object.keys(j.kinds).forEach(function (k) { kind.appendChild(h("option", { value: k, text: j.kinds[k] })); });
      j.days.forEach(function (d, i) { day.appendChild(h("option", { value: i, text: d.charAt(0).toUpperCase() + d.slice(1) })); });
      fit(); draw(j);
    }).catch(function (e) { fail(list, e); });
    save.addEventListener("click", function () {
      var body = { kind: kind.value, name: name.value, schedule: { preset: preset.value, minute: +minute.value, hour: +hour.value, day: +day.value } };
      if (kind.value === "ai_prompt") { body.prompt = text.value; body.model = model.value; } else body.text = text.value;
      if (editing) body.id = editing.id;
      api("dev_job_save", null, body).then(function () { note.textContent = "Saved."; reset(); load(); }).catch(function (e) { note.textContent = (e && e.message) || "Couldn't save that."; });
    });
    return box;
  }
  function devGithub() {
    var box = section("GitHub (read-only)");
    var note = h("p", { class: "muted", role: "status", text: "" });
    var body = h("div", null);
    box.appendChild(h("p", { class: "muted", text: "Connect GitHub to browse your repositories and attach a file or a diff to your AI chat. It is read-only: nothing is ever written to GitHub from here. The token is encrypted and never shown again, and you can disconnect any time." }));
    box.appendChild(body); box.appendChild(note);
    function stepUp() {
      note.textContent = "Confirm it's you: opening Discord\u2026";
      api("dev_stepup", null, {}).then(function (r) { location.href = r.url; })
        .catch(function (e) { note.textContent = (e && e.message) || "Couldn't start the sign-in."; });
    }
    function guard(p) {
      return p.catch(function (e) {
        if (e && e.payload && e.payload.code === "stepup_required") {
          note.textContent = "";
          note.appendChild(document.createTextNode("Confirm it's you first. "));
          note.appendChild(h("button", { class: "btn sm ghost", type: "button", text: "Sign in with Discord again", onclick: stepUp }));
          return null;
        }
        note.textContent = (e && e.message) || "That didn't work. Try again."; return null;
      });
    }
    function attach(label, text) {
      var room = 3500 - label.length - 16;
      var clipped = text.length > room;
      var msg = label + "\n```\n" + text.slice(0, room) + "\n```" + (clipped ? "\n(first " + room + " characters)" : "");
      if (S.chatInsert) { S.chatInsert(msg); note.textContent = clipped ? "Attached the first " + room + " characters to your chat message." : "Attached to your chat message."; }
    }
    function viewer(label, text, extra) {
      var pre = h("pre", { style: "max-height:360px;overflow:auto;white-space:pre-wrap;word-break:break-word;margin:8px 0", text: text });
      var go = h("button", { class: "btn sm", type: "button", text: "Attach to chat", onclick: function () { attach(label, text); } });
      return h("div", null, extra || null, pre, go);
    }
    function drawBrowser(wrap) {
      var crumb = h("p", { class: "muted", text: "" }), list = h("div", null), view = h("div", null), cur = { repo: "", path: "" };
      function open(repo, path) {
        cur.repo = repo; cur.path = path; view.textContent = ""; list.textContent = "";
        crumb.textContent = repo + (path ? "/" + path : "");
        api("dev_github_browse", { repo: repo, path: path }).then(function (r) {
          if (r.type === "file") {
            if (r.text === null) { view.appendChild(h("p", { class: "muted", text: r.note || "This file can't be shown." })); return; }
            view.appendChild(viewer("File " + repo + "/" + r.path + ":", r.text, r.truncated ? h("p", { class: "muted", text: "Showing the first part of a long file." }) : null));
            return;
          }
          if (path) list.appendChild(h("button", { class: "btn sm ghost", type: "button", text: "\u2190 Up", onclick: function () { open(repo, path.split("/").slice(0, -1).join("/")); } }));
          (r.entries || []).forEach(function (en) {
            list.appendChild(h("div", null, h("button", { class: "btn sm ghost", type: "button", text: (en.type === "dir" ? "\uD83D\uDCC1 " : "") + en.name, onclick: function () { open(repo, en.path); } })));
          });
          if (!(r.entries || []).length) list.appendChild(h("p", { class: "muted", text: "This folder is empty." }));
        }).catch(function (e) { note.textContent = (e && e.message) || "Couldn't open that."; });
      }
      var repos = h("div", null);
      api("dev_github_repos").then(function (r) {
        if (!(r.repos || []).length) repos.appendChild(h("p", { class: "muted", text: "No repositories found." }));
        (r.repos || []).forEach(function (rp) {
          repos.appendChild(h("div", { style: "margin:4px 0" }, h("button", { class: "btn sm ghost", type: "button", text: rp.full_name + (rp.private ? " (private)" : ""), onclick: function () { open(rp.full_name, ""); } }),
            rp.description ? h("span", { class: "muted", text: "  " + rp.description }) : null));
        });
      }).catch(function (e) { note.textContent = (e && e.message) || "Couldn't load your repositories."; });
      // diff loader
      var repoIn = h("input", { type: "text", maxlength: 201, placeholder: "owner/repo", "aria-label": "Repository", style: "max-width:200px" });
      var kind = h("select", { "aria-label": "Diff type" }, h("option", { value: "commit", text: "Commit" }), h("option", { value: "pull", text: "Pull request" }), h("option", { value: "compare", text: "Compare two refs" }));
      var a = h("input", { type: "text", maxlength: 100, placeholder: "hash / number / base", "aria-label": "First value", style: "max-width:170px" });
      var b = h("input", { type: "text", maxlength: 100, placeholder: "head (compare only)", "aria-label": "Second value", style: "max-width:170px" });
      var dview = h("div", null);
      var load = h("button", { class: "btn sm", type: "button", text: "Load diff", onclick: function () {
        dview.textContent = "";
        api("dev_github_diff", { repo: repoIn.value.trim(), kind: kind.value, a: a.value.trim(), b: b.value.trim() }).then(function (r) {
          dview.appendChild(viewer("Diff " + repoIn.value.trim() + " (" + kind.value + " " + a.value.trim() + (kind.value === "compare" ? "..." + b.value.trim() : "") + "):", r.diff || "(empty diff)", r.truncated ? h("p", { class: "muted", text: "Showing the first part of a long diff." }) : null));
        }).catch(function (e) { note.textContent = (e && e.message) || "Couldn't load that diff."; });
      } });
      add(wrap, [h("h3", { text: "Your repositories" }), repos, crumb, list, view, h("h3", { text: "Attach a diff" }),
        h("div", { class: "row", style: "gap:8px;flex-wrap:wrap" }, repoIn, kind, a, b, load), dview]);
    }
    function draw(st) {
      body.textContent = "";
      if (!st.configured) { body.appendChild(h("p", { class: "muted", text: "GitHub connect isn't set up yet." })); return; }
      if (!st.connected) {
        body.appendChild(h("button", { class: "btn sm", type: "button", text: "Connect GitHub", onclick: function () {
          guard(api("dev_github_connect", null, {})).then(function (r) { if (r && r.url) location.href = r.url; });
        } }));
        return;
      }
      var off = h("button", { class: "btn sm ghost", type: "button", text: "Disconnect", onclick: function () {
        guard(api("dev_github_disconnect", null, {})).then(function (x) { if (x) { note.textContent = "GitHub disconnected."; draw(x); } });
      } });
      body.appendChild(h("div", { class: "row", style: "gap:8px;align-items:center" }, h("b", { text: "Connected as " + st.login }), off));
      var wrap = h("div", null); body.appendChild(wrap); drawBrowser(wrap);
    }
    function loadStatus() { return api("dev_github").then(draw).catch(function (e) { fail(box, e); }); }
    if (S.ghError) { S.ghError = false; note.textContent = "The GitHub connection was cancelled."; }
    if (S.ghPending) {
      var pend = S.ghPending; S.ghPending = null; note.textContent = "Finishing the GitHub connection\u2026";
      api("dev_github_finish", null, pend).then(function (st) { note.textContent = "GitHub connected."; draw(st); })
        .catch(function (e) { note.textContent = (e && e.message) || "Couldn't finish the GitHub connection."; loadStatus(); });
    } else loadStatus();
    return box;
  }

  function renderDev() {
    var main = renderMemberShell("dev");
    var body = h("div", null, loadEl());
    add(main, [pageHead("For builders", "Developer mode"), body]);
    api("dev_status").then(function (st) {
      body.textContent = "";
      var feats = h("ul", null, (st.features || []).map(function (f) { return h("li", { text: f.label + (f.ready ? "" : " (coming soon)") }); }));
      if (st.unlocked) {
        var c = section("Developer mode is active");
        c.appendChild(h("p", { class: "muted", text: "Active" + (st.expires_at ? " until " + when2(st.expires_at) : "") + ". Features are switched on one at a time as they ship." }));
        c.appendChild(feats); body.appendChild(c);
        body.appendChild(devChat());
        body.appendChild(devExports());
        body.appendChild(devKeys());
        body.appendChild(devGithub());
        body.appendChild(devJobs());
        return;
      }
      var lock = section("Locked");
      lock.appendChild(h("p", null, "Developer mode needs a subscription. This is what it includes:"));
      lock.appendChild(feats);
      if (st.export_available) lock.appendChild(h("p", { class: "muted", text: "Your plan has ended. Export stays available for 7 days after it ends." }));
      var msg = h("p", { class: "muted", role: "status", text: "" });
      lock.appendChild(h("p", { class: "muted", text: "Plans renew automatically until you cancel. Access starts after the payment is confirmed." }));
      body.appendChild(lock);
      body.appendChild(planGrid(st.plans, st.pay, msg)); body.appendChild(msg);
      if (st.export_available) body.appendChild(devExports());
    }).catch(function (e) { body.textContent = ""; fail(body, e); });
  }

  /* ---------- My bots (#/bots): the owner's Build-your-own-bot orders. The server scopes everything to the signed-in user. ---------- */
  var BOT_STATUS = { draft: "Draft", awaiting_payment: "Waiting for payment", paid: "Paid, building", provisioning: "Building your repo", active: "Active", expired: "Expired", cancelled: "Cancelled" };
  function botCard(b, rules, reload) {
    var card = h("div", { class: "card rv", style: "margin-bottom:16px" });
    card.appendChild(h("h3", { text: (b.bot_name || "Bot #" + b.id) + " \u00b7 " + (BOT_STATUS[b.status] || b.status) }));
    card.appendChild(h("p", { class: "muted", text: b.functions.length ? b.functions.map(function (f) { return f.emoji + " " + f.label; }).join("   ") : "No functions picked yet." }));
    var facts = [];
    if (b.paid_at) facts.push("Paid " + when2(b.paid_at));
    if (b.status === "paid" || b.status === "provisioning") facts.push("Ready by " + when2(b.activate_by) + " (we aim for " + rules.ready_hours + " hours; it can take up to " + rules.delivery_days + " days)");
    if (b.expires_at) facts.push((b.status === "expired" ? "Ended " : "Covered until ") + when2(b.expires_at) + (b.status === "active" && b.days_left != null ? " (" + b.days_left + " days left)" : ""));
    facts.push("Database: " + (b.db_mode === "own" ? "your own Postgres" : "managed by us"));
    card.appendChild(h("p", { class: "muted", text: facts.join(" \u00b7 ") }));
    if (b.repo_url) card.appendChild(h("p", null, "Your repo: ", h("a", { href: b.repo_url, target: "_blank", rel: "noopener noreferrer", text: b.repo_url.replace("https://github.com/", "") })));
    if (b.status === "active") {
      card.appendChild(h("p", { class: "muted", text: "On your own host set DISCORD_TOKEN (your bot's token), LICENSE_KEY and DATABASE_URL (both were sent to you in a Discord DM). Never put them in the repo. Your bot's /shop can sell priced functions; connect payment accounts and manage prices below." }));
    }
    var msg = h("p", { class: "muted", role: "status", text: "" });
    if (b.can_change_github) {
      var gh = h("input", { type: "text", value: b.github_username || "", placeholder: "GitHub username", autocomplete: "off", spellcheck: "false", "aria-label": "GitHub username" });
      var save = h("button", { class: "btn sm", type: "button", text: b.status === "active" ? "Save and send a new invite" : "Save" });
      save.addEventListener("click", function () {
        save.disabled = true; msg.textContent = "Saving\u2026";
        api("build_set_github", null, { id: b.id, github: gh.value.trim() }).then(function (r) { msg.textContent = r.invited ? "Saved. A GitHub invite was sent." : "Saved."; save.disabled = false; })
          .catch(function (e) { msg.textContent = e.message; save.disabled = false; });
      });
      card.appendChild(h("div", { class: "field" }, h("label", { text: "GitHub username for the repo invite" }), gh, save));
    }
    if (b.can_rotate_db) {
      var rot = h("button", { class: "btn sm", type: "button", text: "Get a new database URL" });
      var out = h("div", null);
      rot.addEventListener("click", function () {
        if (!window.confirm("Your running bot loses its database until you put the new DATABASE_URL on your host. Continue?")) return;
        rot.disabled = true; msg.textContent = "Creating\u2026";
        api("build_rotate_db", null, { id: b.id, confirm: true }).then(function (r) {
          msg.textContent = "Shown once. Copy it now and set it as DATABASE_URL on your host.";
          out.textContent = ""; out.appendChild(h("code", { style: "display:block;word-break:break-all;margin-top:8px", text: r.database_url }));
          rot.disabled = false;
        }).catch(function (e) {
          rot.disabled = false;
          if (e && e.payload && e.payload.code === "stepup_required") {
            msg.textContent = "Confirming it is you with Discord\u2026";
            api("member_stepup", null, {}).then(function (r) { location.href = r.url; }).catch(function (x) { msg.textContent = x.message; });
          } else msg.textContent = e.message;
        });
      });
      card.appendChild(h("div", { class: "field" }, rot, out));
    }
    card.appendChild(msg);
    return card;
  }
  function botBuilder(j, open) {
    var picks = open ? open.functions.map(function (f) { return f.key; }) : [];
    var card = section(open ? "Finish your order" : "Build a bot");
    card.appendChild(h("p", { class: "muted", text: "Pick up to " + j.rules.max_functions + " functions. $" + j.rules.price_usd + " once, covered for " + j.rules.years + " years, ready within about " + j.rules.ready_hours + " hours (if it runs late, delivery can take up to " + j.rules.delivery_days + " days). Non-refundable. We don't host it: you get a private GitHub repo to deploy on your own host." }));
    var boxes = [];
    var list = h("div", { class: "field" });
    j.functions.forEach(function (f) {
      var cb = h("input", { type: "checkbox", value: f.key, id: "fn_" + f.key });
      cb.checked = picks.indexOf(f.key) >= 0; boxes.push(cb);
      list.appendChild(h("label", { class: "row", for: "fn_" + f.key, style: "display:flex;gap:10px;align-items:flex-start;margin:6px 0" }, cb, h("span", null, h("b", { text: f.emoji + " " + f.label }), h("br"), h("small", { class: "muted", text: f.blurb }))));
    });
    function chosen() { return boxes.filter(function (b) { return b.checked; }).map(function (b) { return b.value; }); }
    function limit() { var n = chosen().length; boxes.forEach(function (b) { if (!b.checked) b.disabled = n >= j.rules.max_functions; }); }
    boxes.forEach(function (b) { b.addEventListener("change", limit); }); limit();
    card.appendChild(list);
    var msg = h("p", { class: "muted", role: "status", text: "" });
    var save = h("button", { class: "btn sm", type: "button", text: open ? "Update picks" : "Save my picks" });
    save.addEventListener("click", function () {
      if (!chosen().length) { msg.textContent = "Pick at least one function."; return; }
      save.disabled = true; msg.textContent = "Saving\u2026";
      api("build_save_functions", null, { functions: chosen() }).then(function () { renderBots(); })
        .catch(function (e) { msg.textContent = e.message; save.disabled = false; });
    });
    card.appendChild(save);
    if (open && picks.length) {
      card.appendChild(h("h3", { text: "Your bot's details", style: "margin-top:20px" }));
      var tok = h("input", { type: "password", autocomplete: "off", spellcheck: "false", placeholder: "From your application's Bot page", "aria-label": "Bot token" });
      var gh = h("input", { type: "text", autocomplete: "off", spellcheck: "false", placeholder: "octocat", value: open.github_username || "", "aria-label": "GitHub username" });
      var dbm = h("select", { "aria-label": "Database" }, h("option", { value: "managed", text: "Managed by us (recommended)" }), h("option", { value: "own", text: "My own Postgres" }));
      var go = h("button", { class: "btn primary", type: "button", text: "Continue to payment" });
      go.addEventListener("click", function () {
        if (!tok.value.trim() || !gh.value.trim()) { msg.textContent = "Fill in your bot token and GitHub username."; return; }
        go.disabled = true; msg.textContent = "Checking your token with Discord\u2026";
        api("build_start", null, { token: tok.value.trim(), github: gh.value.trim(), db_mode: dbm.value }).then(function (r) {
          tok.value = ""; msg.textContent = "Token accepted for " + r.bot_name + ". Opening payment\u2026"; location.href = r.url;
        }).catch(function (e) { tok.value = ""; msg.textContent = e.message; go.disabled = false; });
      });
      card.appendChild(h("div", { class: "field" }, h("label", { text: "Bot token" }), tok, h("small", { class: "muted", text: "Developer Portal, your application, Bot, Reset Token. We check it with Discord once and throw it away. It is never saved or logged. You set it yourself as DISCORD_TOKEN on your own host." })));
      card.appendChild(h("div", { class: "field" }, h("label", { text: "Your GitHub username" }), gh, h("small", { class: "muted", text: "We add you to a private repo with your bot's code." })));
      card.appendChild(h("div", { class: "field" }, h("label", { text: "Database" }), dbm));
      card.appendChild(go);
    }
    card.appendChild(msg);
    return card;
  }

  /* ---------- Payments (on #/bots): connect your own payment account, price your functions, see sales. Secrets are never shown back. ---------- */
  function money(minor, cur) { return (minor / 100).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) + " " + cur; }
  function paymentsCard(j) {
    var card = section("Get paid by your bot's users");
    card.appendChild(h("p", { class: "muted", text: j.note + " Connect a supported account, verify it, set a price for each function and let other servers buy through /shop. Buyers pay you directly; PRIME BOT never holds your sales funds." }));
    j.bots.forEach(function (bot) {
      var box = h("div", { class: "card", style: "margin:12px 0" });
      box.appendChild(h("h3", { text: bot.bot_name || "Bot #" + bot.id }));
      var msg = h("p", { class: "muted", role: "status", text: "" });
      function stepup(e) { if (e && e.payload && e.payload.code === "stepup_required") { msg.textContent = "Confirming it is you with Discord\u2026"; api("member_stepup", null, {}).then(function (r) { location.href = r.url; }).catch(function (x) { msg.textContent = x.message; }); return true; } return false; }
      box.appendChild(h("h4", { text: "Payment accounts" }));
      var connected = h("div", null);
      if (!bot.accounts.length) connected.appendChild(h("p", { class: "muted", text: "Nothing connected yet." }));
      bot.accounts.forEach(function (a) {
        var p = j.providers.filter(function (x) { return x.key === a.provider; })[0];
        var rm = h("button", { class: "btn sm", type: "button", text: "Disconnect" });
        rm.addEventListener("click", function () {
          api("payments_disconnect", null, { id: bot.id, provider: a.provider }).then(renderBots).catch(function (e) { if (!stepup(e)) msg.textContent = e.message; });
        });
        connected.appendChild(h("p", null, h("b", { text: (p ? p.label : a.provider) }), " \u00b7 key " + a.hint + (a.mode === "sandbox" ? " \u00b7 sandbox" : "") + " \u00b7 checked " + when2(a.verified_at) + " ", rm));
      });
      box.appendChild(connected);
      var sel = h("select", { "aria-label": "Payment provider" });
      j.providers.forEach(function (p) { sel.appendChild(h("option", { value: p.key, text: p.label + (p.status === "ready" ? "" : " (coming soon)"), disabled: p.status !== "ready" })); });
      var fields = h("div", null), inputs = {}, mode = h("select", { "aria-label": "Mode" }, h("option", { value: "live", text: "Live" }), h("option", { value: "sandbox", text: "Sandbox (testing)" }));
      function drawFields() {
        var p = j.providers.filter(function (x) { return x.key === sel.value; })[0]; fields.textContent = ""; inputs = {};
        if (!p) return;
        if (p.note) fields.appendChild(h("small", { class: "muted", text: p.note }));
        p.fields.forEach(function (f) {
          var i = h("input", { type: f.secret ? "password" : "text", autocomplete: "off", spellcheck: "false", "aria-label": f.label, placeholder: f.label }); inputs[f.name] = i;
          fields.appendChild(h("div", { class: "field" }, h("label", { text: f.label }), i));
        });
        if (p.modes) fields.appendChild(h("div", { class: "field" }, h("label", { text: "Mode" }), mode));
      }
      sel.addEventListener("change", drawFields); drawFields();
      var go = h("button", { class: "btn primary sm", type: "button", text: "Check and connect" });
      go.addEventListener("click", function () {
        var creds = {}; Object.keys(inputs).forEach(function (k) { creds[k] = inputs[k].value.trim(); });
        go.disabled = true; msg.textContent = "Checking with the provider\u2026";
        api("payments_connect", null, { id: bot.id, provider: sel.value, credentials: creds, mode: mode.value }).then(function () {
          Object.keys(inputs).forEach(function (k) { inputs[k].value = ""; }); renderBots();
        }).catch(function (e) { go.disabled = false; Object.keys(inputs).forEach(function (k) { inputs[k].value = ""; }); if (!stepup(e)) msg.textContent = e.message; });
      });
      box.appendChild(h("div", { class: "field" }, h("label", { text: "Connect an account" }), sel)); box.appendChild(fields); box.appendChild(go);
      box.appendChild(h("h4", { text: "Prices", style: "margin-top:16px" }));
      bot.functions.forEach(function (f) {
        var price = h("input", { type: "text", inputmode: "decimal", value: f.price == null ? "" : String(f.price), placeholder: "4.99", "aria-label": f.label + " price", style: "width:110px" });
        var cur = h("select", { "aria-label": "Currency" }); j.currencies.forEach(function (c) { cur.appendChild(h("option", { value: c, text: c })); }); cur.value = f.currency;
        var on = h("input", { type: "checkbox" }); on.checked = f.active;
        var save = h("button", { class: "btn sm", type: "button", text: "Save" });
        save.addEventListener("click", function () {
          save.disabled = true;
          api("payments_set_price", null, { id: bot.id, function: f.key, price: price.value.trim(), currency: cur.value, active: on.checked })
            .then(function () { msg.textContent = f.label + " saved."; save.disabled = false; }).catch(function (e) { msg.textContent = e.message; save.disabled = false; });
        });
        box.appendChild(h("div", { style: "display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:6px 0" }, h("b", { text: f.emoji + " " + f.label, style: "min-width:130px" }), price, cur, h("label", null, on, " On sale"), save));
      });
      box.appendChild(h("h4", { text: "Sales", style: "margin-top:16px" }));
      if (!bot.sales.recent.length) box.appendChild(h("p", { class: "muted", text: "No sales yet." }));
      bot.sales.totals.forEach(function (t) { box.appendChild(h("p", { text: t.count + " sale" + (t.count === 1 ? "" : "s") + " \u00b7 " + money(t.total_minor, t.currency) })); });
      bot.sales.recent.forEach(function (s) { box.appendChild(h("p", { class: "muted", text: when2(s.at) + " \u00b7 " + s.function + " \u00b7 " + money(s.amount_minor, s.currency) + " via " + s.provider })); });
      box.appendChild(msg); card.appendChild(box);
    });
    return card;
  }
  function renderBots() {
    var main = renderMemberShell("bots");
    var body = h("div", null, loadEl());
    add(main, [pageHead("For builders", "My bots"), body]);
    api("builds_list").then(function (j) {
      body.textContent = "";
      var open = j.builds.filter(function (b) { return b.status === "draft" || b.status === "awaiting_payment"; })[0] || null;
      body.appendChild(botBuilder(j, open));
      j.builds.filter(function (b) { return b !== open; }).forEach(function (b) { body.appendChild(botCard(b, j.rules, renderBots)); });
      api("payments_get").then(function (p) { if (p.bots.length) body.appendChild(paymentsCard(p)); }).catch(function () {});
    }).catch(function (e) { body.textContent = ""; fail(body, e); });
  }

  function renderOwner(hash) {
    S.guild = null; S.clone = null; renderHeader();
    if (!S.ownerSections || !S.ownerSections.length) { location.hash = "#/"; return; }
    loadOwner().then(function () { window.DashOwner.render(hash.replace(/^#\/owner\/?/, "")); })
      .catch(function (e) { app.textContent = ""; app.appendChild(h("main", { id: "main", class: "center" }, h("div", { class: "card empty" }, h("p", { class: "muted", text: e.message })))); });
  }

  /* ---------- router ---------- */
  function route() {
    var pop = document.getElementById("offer-pop");
    if (pop) pop.remove();
    document.body.classList.remove("menu"); S.mod = null;
    var hash = location.hash || "#/", m = hash.match(/^#\/(?:c\/(\d+)\/)?g\/(\d+)(?:\/([a-z_]+))?$/);
    if (!S.sid) return renderLogin();
    if (S.support) {                      // support mode lives in exactly one server: anything else bounces back to it
      var sm = hash.match(/^#\/(?:c\/(\d+)\/)?g\/(\d+)(?:\/([a-z_]+))?$/);
      if (!sm || sm[2] !== String(S.support.guild_id) || (S.support.clone_id ? sm[1] !== String(S.support.clone_id) : !!sm[1]) || (SUPPORT_HIDDEN.test("/" + (sm[3] || "")) && sm[3])) { if (location.hash !== supportHome()) { location.hash = supportHome(); return; } }
    }
    showAnnouncements();
    if (/^#\/owner(\/|$)/.test(hash)) return renderOwner(hash);
    if (hash === "#/inbox") { S.guild = null; S.clone = null; return renderInbox(); }
    var me = hash.match(/^#\/me(?:\/([a-z]+))?$/);
    if (me) { S.guild = null; S.clone = null; return renderMe(me[1]); }
    if (hash === "#/dev") { S.guild = null; S.clone = null; return renderDev(); }
    if (hash === "#/bots") { S.guild = null; S.clone = null; return renderBots(); }
    if (hash === "#/tiers") { S.guild = null; S.clone = null; return renderTiers(); }
    if (!m) { S.guild = null; S.clone = null; return renderServers(); }
    var clone = m[1] || null;
    if (clone !== S.clone) { S.clone = clone; S.guild = null; S.meta = null; }
    var gid = m[2], modId = m[3];
    app.textContent = ""; app.appendChild(h("main", { id: "main", class: "center" }, bootEl("Loading server")));
    renderHeader();
    loadGuild(gid).then(function () {
      var mod = modId ? modById(modId) : null;
      var PAGES = { members: renderMemberManager, bans: renderBans, timeouts: renderTimeouts, roles: renderRoles, channels: renderChannels, cleanup: renderCleanup, xp: renderMembers, levelroles: renderLevelRoles, reactionroles: renderReactionRoles, warns: renderWarns, analytics: renderAnalytics, moderation: renderModeration, giveaways: renderGiveaways, audit: renderAudit, raid: renderRaid, schedules: renderSchedules, autoresponders: renderAutoresponders, commands: renderPrefixCommands, applications: renderApplications, quarantine: renderQuarantine, tickethistory: renderTickets, billing: renderBilling, music: renderMusic, support: renderSupport };
      if (modId && !PAGES[modId] && !mod) { location.hash = gpath(gid); return; }
      var main = renderShell(gid, modId);
      showOffer(gid);
      if (modId && PAGES[modId]) PAGES[modId](gid, main); else if (mod) renderModule(gid, mod, main); else { renderOverview(gid, main); addHealthBanner(gid, main); }
      window.scrollTo(0, 0);
    }).catch(function (e) {
      if (e.message === "401") return;
      app.textContent = "";
      app.appendChild(h("main", { id: "main", class: "center" }, h("div", { class: "card empty" }, h("h3", { text: "Can't open this server" }), h("p", { class: "muted", text: e.message }),
        h("a", { class: "btn sm", href: "#/", text: "Back to servers" }))));
    });
  }

  /* ---------- server admin tools: members & XP, level roles, warns, status ---------- */
  function sHead(crumb, title, text, gid) {
    return h("div", { class: "panel-head rv" }, h("div", null, h("p", { class: "crumb", text: crumb }), h("h1", { text: title }), h("p", { class: "muted", text: text })),
      h("a", { class: "btn sm ghost", href: gpath(gid), text: "Overview" }));
  }
  function sInp(ph) { return h("input", { type: "text", placeholder: ph, "aria-label": ph, autocomplete: "off" }); }
  function sFail(e) { toast((e && e.message) || "Something went wrong.", "bad"); }
  function sBtn(label, cls, fn) { var b = h("button", { class: "btn sm " + (cls || ""), type: "button", text: label }); b.addEventListener("click", function () { b.disabled = true; Promise.resolve(fn()).then(function () { b.disabled = false; }, function () { b.disabled = false; }); }); return b; }

  function renderMembers(gid, main) {
    var uid = sInp("Member ID"), card = h("div", { class: "card rv" }, h("p", { class: "muted", text: "Look a member up by ID, or press Edit on the leaderboard below." }));
    var MODES = [["level", "Set level"], ["xp", "Set total XP"], ["add", "Add XP"], ["reduce", "Remove XP"], ["reset", "Reset to 0"]];
    var mode = h("select", { "aria-label": "Action" }, MODES.map(function (m) { return h("option", { value: m[0], text: m[1] }); }));
    var val = sInp("Value"), conf = sInp("Type RESET to reset"), board = h("div", { class: "audit" }), pager = h("div", { class: "owner-bar" });
    var page = 0, current = "";
    function look(id) {
      id = (id || uid.value).trim(); uid.value = id;
      if (!/^\d{10,20}$/.test(id)) { toast("Paste a full member ID.", "bad"); return Promise.resolve(); }
      return api("xp_member", { guild_id: gid, user_id: id }).then(function (r) {
        current = r.user_id; card.textContent = "";
        card.appendChild(h("h2", { text: r.name }));
        card.appendChild(h("p", { class: "help", text: "Level " + r.level + " \u00b7 " + r.total_xp.toLocaleString() + " XP" + (r.rank ? " \u00b7 rank #" + r.rank : "") }));
        card.appendChild(h("div", { class: "owner-bar" }, mode, val, conf, sBtn("Apply", "primary", apply)));
        card.appendChild(h("p", { class: "help", text: "Setting a level puts them at the start of it. Level-reward roles are updated right away." }));
      }).catch(sFail);
    }
    function apply() {
      var m = mode.value;
      if (m !== "reset" && !/^[\d,]+$/.test(val.value.trim())) { toast("Enter a whole number.", "bad"); return Promise.resolve(); }
      return api("xp_change", {}, { guild_id: gid, user_id: current, mode: m, amount: val.value.trim(), confirm: conf.value.trim() }).then(function (r) {
        toast("Level " + r.old_level + " to " + r.new_level + ", XP " + r.old_xp.toLocaleString() + " to " + r.new_xp.toLocaleString() + ".", "ok");
        conf.value = ""; look(current); loadBoard();
      }).catch(sFail);
    }
    function loadBoard() {
      return api("xp_board", { guild_id: gid, page: page }).then(function (r) {
        board.textContent = "";
        r.rows.forEach(function (x) {
          board.appendChild(h("div", { class: "action" }, h("div", { class: "grow" }, h("b", { text: "#" + x.rank + "  " + (x.name || x.user_id) }),
            h("p", { class: "help", text: "Level " + x.level + " \u00b7 " + x.total_xp.toLocaleString() + " XP" })),
            h("button", { class: "btn sm ghost", type: "button", text: "Edit", onclick: function () { look(x.user_id); window.scrollTo({ top: 0, behavior: "smooth" }); } })));
        });
        if (!r.rows.length) board.appendChild(h("p", { class: "muted", text: "Nobody has XP in this server yet." }));
        pager.textContent = "";
        pager.appendChild(sBtn("Previous", "ghost", function () { if (page > 0) { page--; return loadBoard(); } }));
        pager.appendChild(h("span", { class: "help", text: "Page " + (page + 1) + " of " + Math.max(1, Math.ceil(r.total / r.per_page)) }));
        pager.appendChild(sBtn("Next", "ghost", function () { if ((page + 1) * r.per_page < r.total) { page++; return loadBoard(); } }));
      }).catch(sFail);
    }
    var wipe = sInp("Type RESET");
    add(main, [sHead("Leveling", "Members & XP", "Look up a member, change their level or XP, and see the server leaderboard. Every change is written to the audit log.", gid),
      h("div", { class: "card rv" }, h("div", { class: "owner-bar" }, uid, sBtn("Look up", "primary", function () { return look(); }))), card,
      h("div", { class: "card rv" }, h("h2", { text: "Leaderboard" }), board, pager),
      h("div", { class: "card rv" }, h("h2", { text: "Reset the whole server" }), h("p", { class: "help", text: "Puts every member back to level 0 for a new season. This can't be undone." }),
        h("div", { class: "owner-bar" }, wipe, sBtn("Reset everyone", "danger", function () {
          return api("xp_reset_server", {}, { guild_id: gid, confirm: wipe.value.trim() }).then(function (r) { toast(r.reset + " member(s) reset.", "ok"); wipe.value = ""; page = 0; loadBoard(); }).catch(sFail);
        })))]);
    loadBoard();
  }

  function renderLevelRoles(gid, main) {
    var list = h("div", { class: "audit" }), level = sInp("Level (1-500)");
    var role = h("select", { "aria-label": "Role" }, [h("option", { value: "", text: "Pick a role" })].concat(S.meta.roles.map(function (r) { return h("option", { value: r.id, text: r.name }); })));
    function nameOf(id) { var r = S.meta.roles.filter(function (x) { return x.id === id; })[0]; return r ? r.name : "(deleted role)"; }
    function load() {
      return api("level_roles", { guild_id: gid }).then(function (r) {
        list.textContent = "";
        r.rows.forEach(function (x) {
          list.appendChild(h("div", { class: "action" }, h("div", { class: "grow" }, h("b", { text: "Level " + x.level }), h("p", { class: "help", text: "Gets " + nameOf(x.role_id) })),
            h("button", { class: "btn sm ghost", type: "button", text: "Remove", onclick: function () {
              api("level_role_remove", {}, { guild_id: gid, level: x.level }).then(function () { toast("Reward removed.", "ok"); load(); }).catch(sFail);
            } })));
        });
        if (!r.rows.length) list.appendChild(h("p", { class: "muted", text: "No level rewards yet." }));
      }).catch(sFail);
    }
    add(main, [sHead("Leveling", "Level rewards", "Members get a role when they reach a level. I need Manage Roles, and my role must sit above the reward role.", gid),
      h("div", { class: "card rv" }, h("h2", { text: "Add a reward" }), h("div", { class: "owner-bar" }, level, role, sBtn("Add", "primary", function () {
        return api("level_role_add", {}, { guild_id: gid, level: level.value.trim(), role_id: role.value }).then(function () { toast("Reward added.", "ok"); level.value = ""; load(); }).catch(sFail);
      }))), h("div", { class: "card rv" }, list)]);
    load();
  }

  function renderReactionRoles(gid, main) {
    var list = h("div", { class: "audit" }), picked = [], chips = h("div", { class: "audit" });
    var chan = h("select", { "aria-label": "Channel" }, [h("option", { value: "", text: "Pick a channel" })].concat(S.meta.channels.text.map(function (c) { return h("option", { value: c.id, text: "#" + c.name }); })));
    var title = sInp("Panel title"), desc = sInp("Description (optional)");
    var role = h("select", { "aria-label": "Role" }, [h("option", { value: "", text: "Pick a role" })].concat(S.meta.roles.map(function (r) { return h("option", { value: r.id, text: r.name }); })));
    var label = sInp("Button label (optional)"), emoji = sInp("Emoji (optional)");
    function nameOf(id) { var r = S.meta.roles.filter(function (x) { return x.id === id; })[0]; return r ? r.name : "(deleted role)"; }
    function chanOf(id) { var c = S.meta.channels.text.filter(function (x) { return x.id === id; })[0]; return c ? "#" + c.name : "(unknown channel)"; }
    function drawPicked() {
      chips.textContent = "";
      picked.forEach(function (x, i) {
        chips.appendChild(h("div", { class: "action" }, h("div", { class: "grow" }, h("b", { text: (x.emoji ? x.emoji + " " : "") + x.label }), h("p", { class: "help", text: "Gives " + nameOf(x.role_id) })),
          h("button", { class: "btn sm ghost", type: "button", text: "Remove", onclick: function () { picked.splice(i, 1); drawPicked(); } })));
      });
      if (!picked.length) chips.appendChild(h("p", { class: "muted", text: "No roles added to the new panel yet." }));
    }
    function load() {
      return api("rr_panels", { guild_id: gid }).then(function (r) {
        list.textContent = "";
        r.panels.forEach(function (p) {
          list.appendChild(h("div", { class: "action" }, h("div", { class: "grow" }, h("b", { text: chanOf(p.channel_id) }),
            h("p", { class: "help", text: p.roles.map(function (x) { return (x.emoji ? x.emoji + " " : "") + x.label; }).join(", ") })),
            h("button", { class: "btn sm ghost", type: "button", text: "Delete panel", onclick: function () {
              if (!window.confirm("Delete this panel and its message? Members keep the roles they already have.")) return;
              api("rr_delete", {}, { guild_id: gid, message_id: p.message_id }).then(function () { toast("Panel deleted.", "ok"); load(); }).catch(sFail);
            } })));
        });
        if (!r.panels.length) list.appendChild(h("p", { class: "muted", text: "No panels yet." }));
      }).catch(sFail);
    }
    add(main, [sHead("Community", "Reaction roles", "Members tap a button to get or remove a role. I need Manage Roles, and my role must sit above every role on the panel. A new panel's buttons start working within about 20 seconds.", gid),
      h("div", { class: "card rv" }, h("h2", { text: "New panel" }), h("div", { class: "owner-bar" }, chan, title, desc),
        h("div", { class: "owner-bar" }, role, label, emoji, sBtn("Add role", "", function () {
          if (!role.value) { toast("Pick a role first.", "bad"); return; }
          if (picked.length >= 25) { toast("A panel holds up to 25 roles.", "bad"); return; }
          if (picked.some(function (x) { return x.role_id === role.value; })) { toast("That role is already on the panel.", "bad"); return; }
          picked.push({ role_id: role.value, label: label.value.trim() || nameOf(role.value), emoji: emoji.value.trim() });
          role.value = ""; label.value = ""; emoji.value = ""; drawPicked();
        })), chips,
        h("div", { class: "owner-bar" }, sBtn("Post panel", "primary", function () {
          return api("rr_create", {}, { guild_id: gid, channel_id: chan.value, title: title.value.trim(), description: desc.value.trim(), roles: picked }).then(function () {
            toast("Panel posted.", "ok"); picked = []; title.value = ""; desc.value = ""; drawPicked(); load();
          }).catch(sFail);
        }))),
      h("div", { class: "card rv" }, h("h2", { text: "Existing panels" }), list)]);
    drawPicked();
    load();
  }

  function renderWarns(gid, main) {
    var uid = sInp("Member ID"), reason = sInp("Reason (optional)"), mins = sInp("Timeout minutes (0 removes)"), conf = sInp("Type CLEAR"), box = h("div", { class: "card rv", hidden: true }), current = "";
    function look() {
      var id = uid.value.trim();
      if (!/^\d{10,20}$/.test(id)) { toast("Paste a full member ID.", "bad"); return Promise.resolve(); }
      return api("moderation", { guild_id: gid, user_id: id }).then(function (r) {
        current = id; box.hidden = false; box.textContent = "";
        box.appendChild(h("h2", { text: r.warn_count + (r.warn_count === 1 ? " warn" : " warns") }));
        (r.warns || []).forEach(function (w) {
          box.appendChild(h("div", { class: "action" }, h("div", { class: "grow" }, h("b", { text: "Warn #" + w.id }), h("span", { class: "help", text: "  " + fmtWhen(w.at) + (w.by ? " \u00b7 by " + w.by : "") }), h("p", { text: w.reason || "No reason given." })),
            h("button", { class: "btn sm ghost", type: "button", text: "Remove", onclick: function () { api("warn_remove", null, { guild_id: gid, user_id: id, warn_id: w.id }).then(function (x) { toast(x.message); look(); }).catch(sFail); } })));
        });
        box.appendChild(h("h2", { text: "Actions" }));
        box.appendChild(h("div", { class: "owner-bar" }, reason, sBtn("Add warn", "primary", function () {
          return api("warn_add", {}, { guild_id: gid, user_id: id, reason: reason.value.trim() }).then(function (x) { toast(x.message, "ok"); reason.value = ""; look(); }).catch(sFail); })));
        box.appendChild(h("div", { class: "owner-bar" }, mins, sBtn("Set timeout", "", function () {
          return api("timeout_set", {}, { guild_id: gid, user_id: id, minutes: mins.value.trim(), reason: reason.value.trim() }).then(function (x) { toast(x.message, "ok"); }).catch(sFail); })));
        box.appendChild(h("div", { class: "owner-bar" }, conf, sBtn("Clear all warns", "danger", function () {
          return api("warns_clear", {}, { guild_id: gid, user_id: id, confirm: conf.value.trim() }).then(function (x) { toast(x.message, "ok"); conf.value = ""; look(); }).catch(sFail); })));
      }).catch(sFail);
    }
    add(main, [sHead("Security", "Warns & timeouts", "Warn, time out or clear warns for a member. You need Timeout Members, and you can only act on people below your top role. Everything is logged.", gid),
      h("div", { class: "card rv" }, h("div", { class: "owner-bar" }, uid, sBtn("Look up", "primary", look))), box]);
  }

  /* ---------- server administration: members, bans, timeouts, roles, channels, message cleanup ---------- */
  function gaColor(n) { return n ? "#" + ("000000" + Number(n).toString(16)).slice(-6) : ""; }
  function gaLeft(iso) {
    var s = Math.max(0, Math.round((new Date(iso) - Date.now()) / 1000));
    if (s >= 86400) return Math.floor(s / 86400) + "d " + Math.floor(s % 86400 / 3600) + "h left";
    if (s >= 3600) return Math.floor(s / 3600) + "h " + Math.floor(s % 3600 / 60) + "m left";
    return Math.max(1, Math.ceil(s / 60)) + "m left";
  }
  function gaSel(options, value) {
    var s = h("select", null);
    options.forEach(function (o) { s.appendChild(h("option", { value: o[0], text: o[1] })); });
    if (value != null) s.value = value;
    return s;
  }
  // First press arms the button, a second press within 4 seconds does it. Used for kick, ban, unban and other hard-to-undo actions.
  function gaArm(label, cls, fn, disabledWhy) {
    var timer = null, b = h("button", { class: "btn sm " + (cls || ""), type: "button", text: label });
    if (disabledWhy) { b.disabled = true; b.title = disabledWhy; return b; }
    function reset() { b.textContent = label; b.dataset.armed = ""; }
    b.addEventListener("click", function () {
      if (!b.dataset.armed) { b.dataset.armed = "1"; b.textContent = "Press again to confirm"; timer = setTimeout(reset, 4000); return; }
      clearTimeout(timer); reset(); b.disabled = true;
      Promise.resolve(fn()).then(function () { b.disabled = false; }, function () { b.disabled = false; });
    });
    return b;
  }
  function gaWhy(can, key, ok) {
    var c = can && can[key];
    if (!c) return null;
    if (!c.you) return "You don't have this permission.";
    if (!c.bot) return "I don't have this permission. Give it to my role in Server Settings > Roles.";
    return ok === false ? "That person ranks at or above you or me." : null;
  }
  function gaRoleChip(r, onRemove) {
    var chip = h("span", { class: "pill", title: r.name }, h("span", { text: r.name }));
    if (r.color) chip.style.borderColor = gaColor(r.color);
    if (onRemove) chip.appendChild(h("button", { class: "btn sm ghost", type: "button", text: "\u00d7", "aria-label": "Remove " + r.name, style: "padding:0 6px;margin-left:4px", onclick: onRemove }));
    return chip;
  }
  function gaMore(label, fn) { var b = sBtn(label, "ghost", fn); b.hidden = true; return b; }

  /* AI assistant: the server only proposes; confirmed actions run through the normal admin routes. */
  function gaAssistant(gid, onDone) {
    if (S.support) return null;
    var history = [], picked = {}, busy = false, timer = null, seq = 0;
    var meter = h("p", { class: "help" }), log = h("div", { "aria-live": "polite", style: "max-height:360px;overflow:auto;margin:8px 0" });
    var menu = h("div", { hidden: true });
    var input = h("textarea", { rows: 3, maxlength: 2000, "aria-label": "Ask the AI", placeholder: "e.g. time out @name for 10 minutes. Type @ to mention a member." });
    var send = sBtn("Send", "primary", go);
    function usage(u) { meter.textContent = (u.premium ? "Premium" : "Free") + " \u00b7 " + u.used + " / " + u.limit + " requests today \u00b7 up to " + u.max_actions + " action(s) per request"; }
    function line(who, text) { log.appendChild(h("p", { style: "white-space:pre-wrap;word-break:break-word" }, h("b", { text: who + ": " }), h("span", { text: text }))); log.scrollTop = log.scrollHeight; }
    function hideMenu() { seq++; clearTimeout(timer); menu.hidden = true; menu.textContent = ""; }
    function atToken() { return /(^|\s)@([^\s@]{1,32})$/.exec(input.value.slice(0, input.selectionStart)); }
    function pick(m) {
      var t = atToken(); if (!t) return hideMenu();
      var end = input.selectionStart, start = end - t[2].length - 1;
      var tag = "@" + (m.username || m.id);
      picked[tag] = m.id;
      input.value = input.value.slice(0, start) + tag + " " + input.value.slice(end);
      hideMenu(); input.focus(); input.selectionStart = input.selectionEnd = start + tag.length + 1;
    }
    input.addEventListener("input", function () {
      var t = atToken(); hideMenu(); if (!t) return;
      var mine = seq;
      timer = setTimeout(function () {
        api("members_list", { guild_id: gid, q: t[2], limit: 6 }).then(function (r) {
          if (mine !== seq) return;
          r.members.forEach(function (m) { menu.appendChild(h("button", { class: "btn sm ghost", type: "button", text: m.name + " (@" + (m.username || m.id) + ")", onclick: function () { pick(m); } })); });
          menu.hidden = !r.members.length;
        }).catch(function () {});
      }, 300);
    });
    function proposal(a) {
      var row = h("div", { class: "action" }, h("div", { class: "grow" }, h("span", { text: a.summary })));
      var done = false;
      row.appendChild(gaArm("Run", "danger", function () {
        if (done) return;
        return api(a.action, {}, Object.assign({ guild_id: gid }, a.params)).then(function (x) {
          done = true; row.textContent = ""; row.appendChild(h("span", { text: "\u2713 " + a.summary })); toast(x.message || "Done.", "ok"); if (onDone) onDone();
        }).catch(sFail);
      }));
      log.appendChild(row); log.scrollTop = log.scrollHeight;
    }
    function go() {
      var text = input.value.trim();
      if (!text || busy) return Promise.resolve();
      busy = true; hideMenu();
      var mentions = Object.keys(picked).filter(function (k) { return (" " + text + " ").indexOf(k + " ") >= 0; }).map(function (k) { return picked[k]; });
      var shown = text;
      Object.keys(picked).forEach(function (k) { text = text.split(k + " ").join(k + " (id " + picked[k] + ") "); if (text.slice(-k.length) === k) text += " (id " + picked[k] + ")"; });
      history.push({ role: "user", content: text }); history = history.slice(-6); line("You", shown); input.value = "";
      return api("server_ai_chat", null, { guild_id: gid, messages: history, mentions: mentions }).then(function (r) {
        history.push({ role: "assistant", content: r.reply }); line("AI", r.reply); r.actions.forEach(proposal); usage(r);
      }).catch(function (e) { history.pop(); input.value = shown; sFail(e); }).then(function () { busy = false; });
    }
    api("server_ai_status", { guild_id: gid }).then(usage).catch(function () {});
    return h("div", { class: "card rv", style: "margin-bottom:16px" }, h("h3", { text: "AI assistant" }), meter, log, input, menu, h("div", { class: "owner-bar" }, send));
  }

  /* Members */
  function renderMemberManager(gid, main) {
    var q = sInp("Search by name or username"), list = h("div", { class: "audit" }), more = gaMore("Load more", function () { return load(false); });
    var panel = h("div", { class: "card rv", hidden: true }), cursor = null, roles = [], rolesById = {}, can = null;
    function rowFor(m) {
      var chips = h("span", null);
      m.roles.slice(0, 3).forEach(function (id) { if (rolesById[id]) chips.appendChild(gaRoleChip(rolesById[id])); });
      if (m.roles.length > 3) chips.appendChild(h("span", { class: "help", text: " +" + (m.roles.length - 3) }));
      return h("div", { class: "action", "data-id": m.id }, avatar(m.avatar, m.name),
        h("div", { class: "grow" }, h("b", { text: m.name }), h("span", { class: "help", text: "  @" + (m.username || m.id) + (m.bot ? " \u00b7 bot" : "") }),
          m.timeout_until ? h("span", { class: "pill warn", text: " timed out" }) : null, h("div", null, chips)),
        sBtn("Manage", "ghost", function () { return openProfile(m.id); }));
    }
    function load(reset) {
      if (reset) { cursor = null; list.textContent = ""; }
      var params = { guild_id: gid };
      if (q.value.trim()) params.q = q.value.trim();
      if (cursor) params.after = cursor;
      return api("members_list", params).then(function (r) {
        roles = r.roles; rolesById = {}; roles.forEach(function (x) { rolesById[x.id] = x; }); can = r.can;
        r.members.forEach(function (m) { list.appendChild(rowFor(m)); });
        if (!list.children.length) list.appendChild(h("p", { class: "muted", text: q.value.trim() ? "Nobody matches that search." : "No members found." }));
        cursor = r.next; more.hidden = !r.next;
      }).catch(sFail);
    }
    function openProfile(id) {
      panel.hidden = false; panel.textContent = ""; panel.appendChild(h("div", { class: "skel", style: "height:120px" }));
      return api("member_profile", { guild_id: gid, user_id: id }).then(function (r) { drawProfile(r); panel.scrollIntoView({ behavior: "smooth", block: "start" }); })
        .catch(function (e) { panel.hidden = true; sFail(e); });
    }
    function refresh(id) { return api("member_profile", { guild_id: gid, user_id: id }).then(drawProfile).catch(sFail); }
    function dropRow(id) { var el = list.querySelector('[data-id="' + id + '"]'); if (el) el.remove(); panel.hidden = true; }
    function drawProfile(r) {
      var m = r.member, c = r.can, reason = sInp("Reason (optional)"), nick = sInp("Nickname (empty resets)"), amt = sInp("Duration"), unit = gaSel([["minutes", "minutes"], ["hours", "hours"], ["days", "days"]]);
      var okRank = m.actionable, byId = {}; r.roles.forEach(function (x) { byId[x.id] = x; });
      var days = gaSel([["0", "Keep messages"], ["1", "Delete 1 day"], ["7", "Delete 7 days"]]), rolePick = gaSel([["", "Add a role\u2026"]]);
      nick.value = m.nick || ""; amt.value = "10";
      r.roles.filter(function (x) { return !x.managed && m.roles.indexOf(x.id) < 0; }).forEach(function (x) { rolePick.appendChild(h("option", { value: x.id, text: x.name })); });
      var roleBox = h("div", null);
      m.roles.forEach(function (id) { if (byId[id]) roleBox.appendChild(gaRoleChip(byId[id], byId[id].managed ? null : function () {
        api("member_role", {}, { guild_id: gid, user_id: m.id, role_id: id, op: "remove" }).then(function (x) { toast(x.message, "ok"); refresh(m.id); }).catch(sFail); })); });
      if (!m.roles.length) roleBox.appendChild(h("span", { class: "help", text: "No roles." }));
      panel.textContent = "";
      panel.appendChild(h("div", { class: "action" }, avatar(m.avatar, m.name), h("div", { class: "grow" }, h("h2", { text: m.name }),
        h("p", { class: "help", text: "@" + (m.username || "") + " \u00b7 ID " + m.id + (m.joined_at ? " \u00b7 joined " + fmtWhen(m.joined_at) : "") + " \u00b7 account created " + fmtWhen(m.created_at) }),
        m.timeout_until ? h("p", { class: "help", text: "Timed out \u00b7 " + gaLeft(m.timeout_until) }) : null),
        sBtn("Close", "ghost", function () { panel.hidden = true; return Promise.resolve(); })));
      if (!okRank) panel.appendChild(h("p", { class: "notice", text: "This person ranks at or above you (or me), is the owner, or is you, so actions are locked." }));
      panel.appendChild(h("h2", { text: "Nickname" }));
      panel.appendChild(h("div", { class: "owner-bar" }, nick, sBtn("Save nickname", "", function () {
        return api("member_nick", {}, { guild_id: gid, user_id: m.id, nick: nick.value.trim() }).then(function (x) { toast(x.message, "ok"); return refresh(m.id); }).catch(sFail); })));
      if (!okRank || gaWhy(c, "nick")) panel.lastChild.querySelectorAll("button,input").forEach(function (e) { e.disabled = true; e.title = gaWhy(c, "nick") || "Locked."; });
      panel.appendChild(h("h2", { text: "Roles" })); panel.appendChild(roleBox);
      var addRole = sBtn("Add role", "", function () {
        if (!rolePick.value) { toast("Pick a role first.", "bad"); return Promise.resolve(); }
        return api("member_role", {}, { guild_id: gid, user_id: m.id, role_id: rolePick.value, op: "add" }).then(function (x) { toast(x.message, "ok"); return refresh(m.id); }).catch(sFail); });
      panel.appendChild(h("div", { class: "owner-bar" }, rolePick, addRole));
      if (gaWhy(c, "roles")) { rolePick.disabled = addRole.disabled = true; addRole.title = gaWhy(c, "roles"); }
      panel.appendChild(h("h2", { text: "Moderation" }));
      panel.appendChild(h("div", { class: "owner-bar" }, reason));
      var tw = gaWhy(c, "timeout", okRank), kw = gaWhy(c, "kick", okRank), bw = gaWhy(c, "ban", okRank);
      var bar = h("div", { class: "owner-bar" }, amt, unit, gaArm("Timeout", "", function () {
        return api("member_timeout", {}, { guild_id: gid, user_id: m.id, amount: amt.value.trim(), unit: unit.value, reason: reason.value.trim() }).then(function (x) { toast(x.message, "ok"); return refresh(m.id); }).catch(sFail); }, tw));
      if (m.timeout_until) bar.appendChild(sBtn("Remove timeout", "ghost", function () {
        return api("member_untimeout", {}, { guild_id: gid, user_id: m.id }).then(function (x) { toast(x.message, "ok"); return refresh(m.id); }).catch(sFail); }));
      panel.appendChild(bar);
      panel.appendChild(h("div", { class: "owner-bar" }, sBtn("Warn", "", function () {
        return api("warn_add", {}, { guild_id: gid, user_id: m.id, reason: reason.value.trim() }).then(function (x) { toast(x.message, "ok"); reason.value = ""; return refresh(m.id); }).catch(sFail); }),
        gaArm("Kick", "danger", function () {
          return api("member_kick", {}, { guild_id: gid, user_id: m.id, reason: reason.value.trim() }).then(function (x) { toast(x.message, "ok"); dropRow(m.id); }).catch(sFail); }, kw),
        days, gaArm("Ban", "danger", function () {
          return api("member_ban", {}, { guild_id: gid, user_id: m.id, reason: reason.value.trim(), delete_days: days.value }).then(function (x) { toast(x.message, "ok"); dropRow(m.id); }).catch(sFail); }, bw)));
      panel.appendChild(h("h2", { text: r.member.warn_count + (r.member.warn_count === 1 ? " warn" : " warns") }));
      r.member.warns.forEach(function (w) {
        panel.appendChild(h("div", { class: "action" }, h("div", { class: "grow" }, h("b", { text: "Warn #" + w.id }), h("span", { class: "help", text: "  " + fmtWhen(w.at) }), h("p", { text: w.reason || "No reason given." })),
          h("button", { class: "btn sm ghost", type: "button", text: "Remove", onclick: function () { api("warn_remove", null, { guild_id: gid, user_id: m.id, warn_id: w.id }).then(function (x) { toast(x.message); refresh(m.id); }).catch(sFail); } })));
      });
      if (r.member.cases.length) {
        panel.appendChild(h("h2", { text: "Recent moderation" }));
        r.member.cases.forEach(function (x) { panel.appendChild(h("p", { class: "help", text: x.kind + " \u00b7 " + fmtWhen(x.at) + (x.reason ? " \u00b7 " + x.reason : "") })); });
      }
    }
    q.addEventListener("keydown", function (e) { if (e.key === "Enter") load(true); });
    add(main, [sHead("Server", "Member manager", "Search members, open a profile, then change nicknames and roles, warn, time out, kick or ban. You can only act on people ranked below you, and so must I. Everything is logged.", gid),
      gaAssistant(gid, function () { load(true); panel.hidden = true; }),
      h("div", { class: "card rv" }, h("div", { class: "owner-bar" }, q, sBtn("Search", "primary", function () { return load(true); })), list, h("div", { class: "owner-bar" }, more)), panel]);
    load(true);
  }

  /* Banned members */
  function renderBans(gid, main) {
    var q = sInp("Search name, ID or reason"), list = h("div", { class: "audit" }), more = gaMore("Load more", function () { return load(false); }), note = h("p", { class: "help", hidden: true });
    var banId = sInp("User ID to ban"), banReason = sInp("Reason (optional)"), cursor = null;
    function row(b) {
      var el = h("div", { class: "action", "data-id": b.id }, avatar(b.avatar, b.name), h("div", { class: "grow" }, h("b", { text: b.name }), h("span", { class: "help", text: "  ID " + b.id }),
        h("p", { text: b.reason || "No reason recorded." }), h("p", { class: "help", text: b.banned_at ? "Banned " + fmtWhen(b.banned_at) + (b.banned_by ? " by " + b.banned_by : "") : "Ban date unknown (banned outside this bot)" })),
        gaArm("Unban", "", function () {
          return api("member_unban", {}, { guild_id: gid, user_id: b.id }).then(function (x) { toast(x.message, "ok"); el.remove(); if (!list.children.length) list.appendChild(h("p", { class: "muted", text: "No banned members." })); }).catch(function (e) { if (e.status === 404) el.remove(); sFail(e); }); }));
      return el;
    }
    function load(reset) {
      if (reset) { cursor = null; list.textContent = ""; }
      var p = { guild_id: gid }; if (q.value.trim()) p.q = q.value.trim(); if (cursor) p.after = cursor;
      return api("bans_list", p).then(function (r) {
        r.bans.forEach(function (b) { list.appendChild(row(b)); });
        if (!list.children.length) list.appendChild(h("p", { class: "muted", text: q.value.trim() ? "No bans match that." : "No banned members." }));
        cursor = r.next; more.hidden = !r.next; note.hidden = !r.partial;
        note.textContent = r.partial ? "This server has more than 5,000 bans; only the first 5,000 can be searched here." : "";
      }).catch(sFail);
    }
    q.addEventListener("keydown", function (e) { if (e.key === "Enter") load(true); });
    add(main, [sHead("Server", "Banned members", "Everyone banned from this server, with the reason Discord has on file. Unban puts the ban down immediately.", gid),
      h("div", { class: "card rv" }, h("div", { class: "owner-bar" }, q, sBtn("Search", "primary", function () { return load(true); })), list, note, h("div", { class: "owner-bar" }, more)),
      h("div", { class: "card rv" }, h("h2", { text: "Ban by ID" }), h("p", { class: "help", text: "Works for people who aren't in the server too." }),
        h("div", { class: "owner-bar" }, banId, banReason, gaArm("Ban", "danger", function () {
          return api("member_ban", {}, { guild_id: gid, user_id: banId.value.trim(), reason: banReason.value.trim(), delete_days: 0 }).then(function (x) { toast(x.message, "ok"); banId.value = ""; banReason.value = ""; return load(true); }).catch(sFail); })))]);
    load(true);
  }

  /* Timeouts */
  function renderTimeouts(gid, main) {
    var list = h("div", { class: "audit" }), pager = h("div", { class: "owner-bar" }), note = h("p", { class: "help", hidden: true }), offset = 0;
    var uid = sInp("Member ID"), amt = sInp("Duration"), unit = gaSel([["minutes", "minutes"], ["hours", "hours"], ["days", "days"]]), why = sInp("Reason (optional)");
    amt.value = "10";
    function load() {
      return api("timeouts_list", { guild_id: gid, offset: offset }).then(function (r) {
        list.textContent = "";
        r.members.forEach(function (m) {
          var el = h("div", { class: "action" }, avatar(m.avatar, m.name), h("div", { class: "grow" }, h("b", { text: m.name }), h("span", { class: "help", text: "  ID " + m.id }), h("p", { class: "help", text: "Until " + fmtWhen(m.timeout_until) + " \u00b7 " + gaLeft(m.timeout_until) })),
            sBtn("Remove early", "ghost", function () { return api("member_untimeout", {}, { guild_id: gid, user_id: m.id }).then(function (x) { toast(x.message, "ok"); return load(); }).catch(sFail); }));
          list.appendChild(el);
        });
        if (!r.members.length) list.appendChild(h("p", { class: "muted", text: offset ? "No more timeouts." : "Nobody is timed out right now." }));
        note.hidden = !r.partial; note.textContent = r.partial ? "Only the first 5,000 members were checked." : "";
        pager.textContent = "";
        pager.appendChild(sBtn("Previous", "ghost", function () { if (offset > 0) { offset = Math.max(0, offset - 25); return load(); } return Promise.resolve(); }));
        pager.appendChild(h("span", { class: "help", text: r.total + " timed out" }));
        pager.appendChild(sBtn("Next", "ghost", function () { if (offset + 25 < r.total) { offset += 25; return load(); } return Promise.resolve(); }));
      }).catch(sFail);
    }
    add(main, [sHead("Server", "Timeouts", "Time a member out for any length up to 28 days, and lift one early. The list is read live from Discord.", gid),
      h("div", { class: "card rv" }, h("h2", { text: "Apply a timeout" }), h("div", { class: "owner-bar" }, uid, amt, unit, why, gaArm("Timeout", "", function () {
        return api("member_timeout", {}, { guild_id: gid, user_id: uid.value.trim(), amount: amt.value.trim(), unit: unit.value, reason: why.value.trim() }).then(function (x) { toast(x.message, "ok"); uid.value = ""; return load(); }).catch(sFail); }))),
      h("div", { class: "card rv" }, h("h2", { text: "Active timeouts" }), list, note, pager)]);
    load();
  }

  /* Roles & permissions */
  function renderRoles(gid, main) {
    var list = h("div", { class: "audit" }), editor = h("div", { class: "card rv", hidden: true }), data = null;
    function permBox(role, r) {
      var box = h("div", { style: "display:grid;grid-template-columns:repeat(auto-fill,minmax(210px,1fr));gap:6px" }), checks = {};
      r.catalog.forEach(function (p) {
        var cb = h("input", { type: "checkbox" }), mine = r.your_permissions.indexOf(p.name) > -1;
        cb.checked = !!role && role.permissions.indexOf(p.name) > -1;
        if (!mine) { cb.disabled = true; cb.title = "You don't have this permission, so you can't change it."; }
        checks[p.name] = cb;
        box.appendChild(h("label", { class: p.danger ? "pill warn" : "", style: "justify-content:flex-start" }, cb, h("span", { text: " " + p.label })));
      });
      return { el: box, value: function () { return Object.keys(checks).filter(function (k) { return checks[k].checked; }); } };
    }
    function openEditor(role) {
      var r = data, name = sInp("Role name"), color = h("input", { type: "color", "aria-label": "Colour", value: role && role.color ? gaColor(role.color) : "#99aab5" });
      var hoist = h("input", { type: "checkbox" }), ment = h("input", { type: "checkbox" }), perms = permBox(role, r), conf = sInp("Type DELETE");
      name.value = role ? role.name : ""; hoist.checked = !!(role && role.hoist); ment.checked = !!(role && role.mentionable);
      editor.hidden = false; editor.textContent = "";
      editor.appendChild(h("h2", { text: role ? "Edit " + role.name : "New role" }));
      if (role && role.everyone) editor.appendChild(h("p", { class: "help", text: "@everyone's permissions apply to every member. Only its permissions can be changed." }));
      editor.appendChild(h("div", { class: "owner-bar" }, name, color, h("label", null, hoist, " Show separately"), h("label", null, ment, " Anyone can mention")));
      if (role && role.everyone) { name.disabled = color.disabled = hoist.disabled = ment.disabled = true; }
      editor.appendChild(h("p", { class: "help", text: "Permissions (highlighted ones are powerful). You can only switch on or off permissions you have yourself." }));
      editor.appendChild(perms.el);
      var body = function () { return { guild_id: gid, name: name.value.trim(), color: color.value, hoist: hoist.checked, mentionable: ment.checked, permissions: perms.value() }; };
      var bar = h("div", { class: "owner-bar", style: "margin-top:16px" }, sBtn(role ? "Save changes" : "Create role", "primary", function () {
        var b = body(); if (role) b.role_id = role.id;
        if (role && role.everyone) { b = { guild_id: gid, role_id: role.id, permissions: perms.value() }; }
        return api(role ? "role_edit" : "role_create", {}, b).then(function (x) { toast(x.message, "ok"); editor.hidden = true; return load(); }).catch(sFail); }),
        sBtn("Cancel", "ghost", function () { editor.hidden = true; return Promise.resolve(); }));
      if (role && role.editable) bar.appendChild(h("span", { class: "owner-bar", style: "margin:0" }, conf, sBtn("Delete role", "danger", function () {
        return api("role_delete", {}, { guild_id: gid, role_id: role.id, confirm: conf.value.trim() }).then(function (x) { toast(x.message, "ok"); editor.hidden = true; conf.value = ""; return load(); }).catch(sFail); })));
      editor.appendChild(bar);
      if (role && !role.editable && !role.everyone) editor.appendChild(h("p", { class: "notice", text: role.managed ? "This role belongs to an integration and can't be edited." : "This role is at or above your top role (or mine), so it's read-only." }));
      editor.scrollIntoView({ behavior: "smooth", block: "start" });
    }
    function load() {
      return api("roles_list", { guild_id: gid }).then(function (r) {
        data = r; list.textContent = "";
        r.roles.forEach(function (x) {
          list.appendChild(h("div", { class: "action" }, h("div", { class: "grow" }, gaRoleChip({ name: x.name, color: x.color }), h("span", { class: "help", text: "  " + x.permissions.length + " permission" + (x.permissions.length === 1 ? "" : "s") + (x.managed ? " \u00b7 integration" : "") + (x.hoist ? " \u00b7 shown separately" : "") })),
            sBtn(x.editable || x.everyone ? "Edit" : "View", "ghost", function () { openEditor(x); return Promise.resolve(); })));
        });
        if (!r.can.roles.you) editor.hidden = true;
      }).catch(sFail);
    }
    add(main, [sHead("Server", "Roles & permissions", "Create, edit and delete roles and choose their Discord permissions. I can only manage roles below my own role, and you only roles below yours. To give or take a role from a member, use the Member manager.", gid),
      h("div", { class: "card rv" }, h("div", { class: "owner-bar" }, sBtn("New role", "primary", function () { if (data) openEditor(null); return Promise.resolve(); })), list), editor]);
    load();
  }

  /* Channels */
  function renderChannels(gid, main) {
    var tree = h("div", { class: "audit" }), panel = h("div", { class: "card rv", hidden: true }), chans = [];
    var nm = sInp("New channel name"), kind = gaSel([["text", "Text"], ["voice", "Voice"], ["category", "Category"]]), parent = gaSel([["", "No category"]]);
    var invCh = gaSel([]), invAge = gaSel([["1800", "30 minutes"], ["3600", "1 hour"], ["21600", "6 hours"], ["43200", "12 hours"], ["86400", "1 day"], ["604800", "7 days"], ["0", "Never expires"]], "86400");
    var invUses = gaSel([["0", "No use limit"], ["1", "1 use"], ["5", "5 uses"], ["10", "10 uses"], ["25", "25 uses"], ["50", "50 uses"], ["100", "100 uses"]]), invLink = sInp("Your invite link appears here");
    invLink.readOnly = true;
    invLink.addEventListener("focus", function () { invLink.select(); });
    function cats() { return chans.filter(function (c) { return c.kind === "category"; }); }
    function glyph(c) { return c.kind === "category" ? "\u25be " : c.kind === "voice" || c.kind === "stage" ? "\ud83d\udd0a " : "# "; }
    function rowFor(c) {
      var el = h("div", { class: "action", "data-id": c.id, style: c.kind === "category" ? "" : "margin-left:18px" }, h("div", { class: "grow" }, h("b", { text: glyph(c) + c.name }),
        c.locked ? h("span", { class: "pill warn", text: " locked" }) : null, c.slowmode ? h("span", { class: "pill", text: " slowmode " + c.slowmode + "s" }) : null, c.nsfw ? h("span", { class: "pill", text: " 18+" }) : null),
        sBtn("Edit", "ghost", function () { editChannel(c); return Promise.resolve(); }),
        c.kind === "category" || ["forum", "media", "other"].indexOf(c.kind) > -1 ? null : sBtn(c.locked ? "Unlock" : "Lock", "ghost", function () {
          return api(c.locked ? "channel_unlock" : "channel_lock", {}, { guild_id: gid, channel_id: c.id }).then(function (x) { toast(x.message, "ok"); c.locked = !c.locked; el.replaceWith(rowFor(c)); }).catch(sFail); }),
        sBtn("Permissions", "ghost", function () { return permsFor(c); }));
      return el;
    }
    function draw() {
      tree.textContent = "";
      var byParent = {};
      chans.forEach(function (c) { if (c.kind !== "category") (byParent[c.parent_id || ""] = byParent[c.parent_id || ""] || []).push(c); });
      (byParent[""] || []).forEach(function (c) { tree.appendChild(rowFor(c)); });
      cats().forEach(function (cat) { tree.appendChild(rowFor(cat)); (byParent[cat.id] || []).forEach(function (c) { tree.appendChild(rowFor(c)); }); });
      parent.textContent = ""; parent.appendChild(h("option", { value: "", text: "No category" }));
      cats().forEach(function (c) { parent.appendChild(h("option", { value: c.id, text: c.name })); });
      if (!chans.length) tree.appendChild(h("p", { class: "muted", text: "No channels." }));
      var keep = invCh.value;
      invCh.textContent = "";
      chans.forEach(function (c) { if (c.kind !== "category" && c.kind !== "other") invCh.appendChild(h("option", { value: c.id, text: glyph(c) + c.name })); });
      if (keep) invCh.value = keep;
    }
    function load() { return api("channels_list", { guild_id: gid }).then(function (r) { chans = r.channels; draw(); }).catch(sFail); }
    function editChannel(c) {
      var name = sInp("Name"), topic = sInp("Topic"), slow = sInp("Slowmode seconds (0-21600)"), nsfw = h("input", { type: "checkbox" }), cat = gaSel([["", "No category"]].concat(cats().map(function (x) { return [x.id, x.name]; })), c.parent_id || "");
      var conf = sInp("Type DELETE");
      name.value = c.name; topic.value = c.topic || ""; slow.value = String(c.slowmode); nsfw.checked = c.nsfw;
      panel.hidden = false; panel.textContent = "";
      panel.appendChild(h("h2", { text: "Edit " + c.name }));
      var fields = [name]; if (c.kind === "text" || c.kind === "announcement") fields.push(topic);
      if (c.kind !== "category") fields.push(slow, cat, h("label", null, nsfw, " Age-restricted"));
      panel.appendChild(h("div", { class: "owner-bar" }, fields));
      panel.appendChild(h("div", { class: "owner-bar" }, sBtn("Save", "primary", function () {
        var b = { guild_id: gid, channel_id: c.id, name: name.value.trim() };
        if (c.kind === "text" || c.kind === "announcement") b.topic = topic.value.trim();
        if (c.kind !== "category") { b.slowmode = slow.value.trim(); b.nsfw = nsfw.checked; b.parent_id = cat.value || null; }
        return api("channel_edit", {}, b).then(function (x) { toast(x.message, "ok"); panel.hidden = true; return load(); }).catch(sFail); }),
        sBtn("Cancel", "ghost", function () { panel.hidden = true; return Promise.resolve(); }), conf,
        sBtn("Delete channel", "danger", function () {
          return api("channel_delete", {}, { guild_id: gid, channel_id: c.id, confirm: conf.value.trim() }).then(function (x) { toast(x.message, "ok"); panel.hidden = true; return load(); }).catch(sFail); })));
      panel.scrollIntoView({ behavior: "smooth", block: "start" });
    }
    function permsFor(c) {
      return api("channel_overwrites", { guild_id: gid, channel_id: c.id }).then(function (r) {
        var target = gaSel([["", "Pick a role\u2026"], [gid, "@everyone"]].concat(r.roles.filter(function (x) { return !x.managed; }).map(function (x) { return [x.id, x.name]; })));
        var memberId = sInp("or a member ID"), grid = h("div", { style: "display:grid;grid-template-columns:repeat(auto-fill,minmax(250px,1fr));gap:8px" }), sels = {};
        var existing = h("div", null);
        panel.hidden = false; panel.textContent = "";
        panel.appendChild(h("h2", { text: "Permissions for " + glyph(c) + c.name }));
        panel.appendChild(h("p", { class: "help", text: "Each permission can inherit, be allowed or be denied for one role or member in this channel. Clear all to remove the override." }));
        r.overwrites.forEach(function (o) {
          existing.appendChild(h("div", { class: "action" }, h("div", { class: "grow" }, h("b", { text: o.name || o.id }), h("span", { class: "help", text: "  " + o.type }),
            h("p", { class: "help", text: (o.allow.length ? "Allow: " + o.allow.join(", ") + ". " : "") + (o.deny.length ? "Deny: " + o.deny.join(", ") + "." : "") })),
            sBtn("Edit", "ghost", function () { fill(o); return Promise.resolve(); })));
        });
        if (!r.overwrites.length) existing.appendChild(h("p", { class: "muted", text: "No custom permissions in this channel." }));
        panel.appendChild(existing);
        r.catalog.forEach(function (p) {
          var s = gaSel([["", "Inherit"], ["allow", "Allow"], ["deny", "Deny"]]); sels[p.name] = s;
          grid.appendChild(h("label", { class: p.danger ? "pill warn" : "", style: "justify-content:space-between;gap:8px" }, h("span", { text: p.label }), s));
        });
        function fill(o) { target.value = o.type === "role" ? o.id : ""; memberId.value = o.type === "member" ? o.id : ""; Object.keys(sels).forEach(function (k) { sels[k].value = o.allow.indexOf(k) > -1 ? "allow" : o.deny.indexOf(k) > -1 ? "deny" : ""; }); }
        panel.appendChild(h("h2", { text: "Change a role or member" }));
        panel.appendChild(h("div", { class: "owner-bar" }, target, memberId)); panel.appendChild(grid);
        panel.appendChild(h("div", { class: "owner-bar", style: "margin-top:16px" }, sBtn("Save permissions", "primary", function () {
          var id = memberId.value.trim() || target.value, isMember = !!memberId.value.trim();
          if (!id) { toast("Pick a role or enter a member ID.", "bad"); return Promise.resolve(); }
          var allow = [], deny = [];
          Object.keys(sels).forEach(function (k) { if (sels[k].value === "allow") allow.push(k); else if (sels[k].value === "deny") deny.push(k); });
          return api("channel_overwrite_set", {}, { guild_id: gid, channel_id: c.id, target_id: id, type: isMember ? "member" : "role", allow: allow, deny: deny }).then(function (x) { toast(x.message, "ok"); return load().then(function () { return permsFor(c); }); }).catch(sFail); }),
          sBtn("Close", "ghost", function () { panel.hidden = true; return Promise.resolve(); })));
        panel.scrollIntoView({ behavior: "smooth", block: "start" });
      }).catch(sFail);
    }
    add(main, [sHead("Server", "Channels", "Create, edit, delete and lock channels, set slowmode and fine-tune who can see or speak in each one.", gid),
      h("div", { class: "card rv" }, h("h2", { text: "New channel" }), h("div", { class: "owner-bar" }, nm, kind, parent, sBtn("Create", "primary", function () {
        return api("channel_create", {}, { guild_id: gid, name: nm.value.trim(), kind: kind.value, parent_id: kind.value === "category" ? "" : parent.value }).then(function (x) { toast(x.message, "ok"); nm.value = ""; return load(); }).catch(sFail); }))),
      h("div", { class: "card rv" }, h("h2", { text: "Invite link" }), h("div", { class: "owner-bar" }, invCh, invAge, invUses, sBtn("Create invite", "primary", function () {
        return api("invite_create", {}, { guild_id: gid, channel_id: invCh.value, max_age: invAge.value, max_uses: invUses.value }).then(function (x) { invLink.value = x.url; toast(x.message, "ok"); }).catch(sFail); })),
        h("div", { class: "owner-bar" }, invLink, sBtn("Copy", "ghost", function () {
          if (!invLink.value) { toast("Create an invite first.", "bad"); return Promise.resolve(); }
          return navigator.clipboard.writeText(invLink.value).then(function () { toast("Copied.", "ok"); }, function () { invLink.select(); toast("Select the link and copy it.", "bad"); }); }))),
      h("div", { class: "card rv" }, tree), panel]);
    load();
  }

  /* Moderation tools: server-wide warnings, message cleanup */
  function renderCleanup(gid, main) {
    var warnBox = h("div", { class: "audit" }), msgBox = h("div", { class: "audit" }), chan = gaSel([["", "Pick a channel\u2026"]]), user = sInp("Only this member's ID (optional)"), bar = h("div", { class: "owner-bar", hidden: true }), picked = {};
    api("channels_list", { guild_id: gid }).then(function (r) {
      r.channels.filter(function (c) { return ["text", "announcement", "voice", "stage"].indexOf(c.kind) > -1; }).forEach(function (c) { chan.appendChild(h("option", { value: c.id, text: (c.kind === "text" || c.kind === "announcement" ? "# " : "\ud83d\udd0a ") + c.name })); });
    }).catch(sFail);
    api("mod_warns", { guild_id: gid }).then(function (r) {
      r.warns.forEach(function (w) { warnBox.appendChild(h("div", { class: "action" }, h("div", { class: "grow" }, h("b", { text: "Warn #" + w.id }), h("span", { class: "help", text: "  member " + w.user_id + " \u00b7 " + (w.at ? fmtWhen(w.at) : "") + (w.by ? " \u00b7 by " + w.by : "") }), h("p", { text: w.reason || "No reason given." })))); });
      if (!r.warns.length) warnBox.appendChild(h("p", { class: "muted", text: "Nobody has been warned yet." }));
    }).catch(function (e) { warnBox.appendChild(h("p", { class: "muted", text: (e && e.message) || "Couldn't load warnings." })); });
    function drawMsgs(r) {
      msgBox.textContent = ""; picked = {};
      r.messages.forEach(function (m) {
        var cb = h("input", { type: "checkbox", "aria-label": "Select message" });
        cb.addEventListener("change", function () { if (cb.checked) picked[m.id] = row; else delete picked[m.id]; });
        var row = h("div", { class: "action" }, cb, h("div", { class: "grow" }, h("b", { text: m.author }), h("span", { class: "help", text: "  " + (m.at ? fmtWhen(m.at) : "") + (m.pinned ? " \u00b7 pinned" : "") }), h("p", { text: m.content || "(empty)" })));
        row.cb = cb; msgBox.appendChild(row);
      });
      if (!r.messages.length) msgBox.appendChild(h("p", { class: "muted", text: "No recent messages found." }));
      bar.hidden = !r.messages.length;
    }
    function ids() { return Object.keys(picked); }
    bar.appendChild(sBtn("Select all", "ghost", function () { Array.prototype.forEach.call(msgBox.querySelectorAll(".action"), function (row) { if (row.cb && !row.cb.checked) { row.cb.checked = true; row.cb.dispatchEvent(new Event("change")); } }); return Promise.resolve(); }));
    bar.appendChild(gaArm("Delete selected", "danger", function () {
      var sel = ids(); if (!sel.length) { toast("Select some messages first.", "bad"); return Promise.resolve(); }
      return api("mod_delete_messages", {}, { guild_id: gid, channel_id: chan.value, message_ids: sel }).then(function (x) { toast(x.message, "ok"); sel.forEach(function (id) { picked[id].remove(); delete picked[id]; }); if (!msgBox.querySelector(".action")) bar.hidden = true; }).catch(sFail); }));
    add(main, [sHead("Security", "Moderation tools", "Review recent warnings and delete messages in bulk. Full moderation history is on the Moderation page, and automatic rules are under Auto-moderation.", gid),
      h("div", { class: "card rv" }, h("div", { class: "owner-bar" }, h("a", { class: "btn sm ghost", href: gpath(gid, "moderation"), text: "Moderation log" }), h("a", { class: "btn sm ghost", href: gpath(gid, "automod"), text: "Auto-moderation settings" }), h("a", { class: "btn sm ghost", href: gpath(gid, "warns"), text: "Warns & timeouts" }))),
      h("div", { class: "card rv" }, h("h2", { text: "Delete messages" }), h("p", { class: "help", text: "Loads the 50 most recent messages in a channel. Messages older than 14 days are removed one at a time (up to 20)." }),
        h("div", { class: "owner-bar" }, chan, user, sBtn("Load messages", "primary", function () {
          if (!chan.value) { toast("Pick a channel first.", "bad"); return Promise.resolve(); }
          var p = { guild_id: gid, channel_id: chan.value }; if (user.value.trim()) p.user_id = user.value.trim();
          return api("mod_messages", p).then(drawMsgs).catch(sFail); })), msgBox, bar),
      h("div", { class: "card rv" }, h("h2", { text: "Recent warnings" }), warnBox)]);
  }

  function addHealthBanner(gid, main) {
    var slot = h("div", null);
    main.insertBefore(slot, main.children[1] || null);
    api("server_health", { guild_id: gid }).then(function (r) {
      (r.issues || []).forEach(function (i) { slot.appendChild(h("div", { class: "notice rv", text: (i.level === "bad" ? "\u26a0\ufe0f " : "\u23f3 ") + i.text })); });
    }).catch(function () {});
  }

  /* ---------- setup help: ask the owner to configure this server, consent, revoke ---------- */
  function renderSupport(gid, main) {
    var body = h("div", null, h("div", { class: "skel", style: "height:120px" }));
    add(main, [h("div", { class: "panel-head rv" }, h("div", null, h("p", { class: "crumb", text: "Server" }), h("h1", { text: "Setup help" }),
      h("p", { class: "muted", text: "Stuck? Ask the bot owner to set things up for you. Nothing happens unless you say yes below, and you can take access back at any moment." }))), body]);
    function pill(text, cls) { return h("span", { class: "pill " + (cls || ""), text: text }); }
    function act(label, cls, fn) { return sBtn(label, cls, function () { return fn().then(load, function (e) { sFail(e); }); }); }
    function load() {
      return api("support_status", { guild_id: gid }).then(function (r) { body.textContent = ""; draw(r); }).catch(function (e) { if (e.message !== "401") { body.textContent = ""; fail(body, e); } });
    }
    function draw(r) {
      var q = r.request, live = q && (q.status === "open" || q.status === "in_progress");
      if (!live) {
        var ta = h("textarea", { rows: 5, maxlength: String(r.limits.description_max), placeholder: "What do you need help with? For example: my welcome message does not show up.", "aria-label": "What do you need help with?" });
        body.appendChild(h("div", { class: "card rv" }, h("h3", { text: q ? "Need more help?" : "Ask for help" }),
          q ? h("p", { class: "muted", text: "Your last request is " + q.status + "." }) : null,
          h("p", { class: "muted", text: "Describe what you want. The owner only gets in after you explicitly allow it in the next step." }), ta,
          h("div", { class: "row-actions" }, act("Send request", "", function () {
            return api("support_request", {}, { guild_id: gid, description: ta.value }).then(function () { toast("Request sent. Now choose whether to allow access.", "ok"); });
          }))));
      } else {
        var state = q.consent;
        body.appendChild(h("div", { class: "card rv" }, h("div", { class: "entry-top" }, h("h3", { text: "Your request" }), pill(q.status === "in_progress" ? "Being worked on" : "Waiting", q.status === "in_progress" ? "ok" : "warn")),
          h("p", { text: q.description }), h("small", { class: "muted", text: "Sent " + when(q.created_at) })));
        if (state === "active") {
          body.appendChild(h("div", { class: "card rv" }, h("div", { class: "entry-top" }, h("h3", { text: "Access allowed" }), pill("Until " + when(q.consent_expires_at), "ok")),
            h("p", { class: "muted", text: "The bot owner can change this server's bot settings until then. A session lasts at most " + r.limits.session_minutes + " minutes." }),
            h("div", { class: "row-actions" }, act("Revoke access now", "danger", function () { return api("support_revoke", {}, { guild_id: gid, request_id: q.id }).then(function () { toast("Access revoked."); }); }))));
        } else {
          var hrs = h("select", { "aria-label": "How long to allow access" }, [1, 6, 24, 72].filter(function (n) { return n <= r.limits.consent_max_hours; }).map(function (n) { return h("option", { value: String(n), text: n === 1 ? "1 hour" : n + " hours", selected: n === r.limits.consent_default_hours }); }));
          var ok = h("input", { type: "checkbox", id: "sup-ok" }), inviteOk = h("input", { type: "checkbox", id: "sup-invite" });
          var btn = act("Allow access", "", function () { return api("support_consent", {}, { guild_id: gid, request_id: q.id, hours: Number(hrs.value), confirm: ok.checked, invite: inviteOk.checked }).then(function () { toast("Access allowed.", "ok"); }); });
          body.appendChild(h("div", { class: "card rv" }, h("h3", { text: "Allow the owner to help?" }),
            state === "revoked" || state === "expired" ? h("p", { class: "muted", text: "Your earlier permission " + (state === "revoked" ? "was revoked." : "ran out.") }) : null,
            h("p", { class: "muted", text: "The owner can change this server's bot settings (welcome, roles, verification, anti-raid, logging, leveling and more) AND manage the server through the dashboard: view the member list and member profiles, change nicknames and roles, warn, time out, kick or ban members (except you), manage bans, create, edit and delete roles and channels, and delete messages. They act with the bot's permissions only, every action is recorded in your audit log, and you can revoke access at any time. They cannot see your password, payment details or Discord login, cannot read tickets, applications or private messages, and cannot do anything in your other servers." }),
            h("label", { class: "check" }, ok, " I allow the bot owner to change this server's bot settings and manage its members, roles and channels (including kick, ban and delete actions) while support access is on."),
            h("label", { class: "check" }, inviteOk, " Optional: they may also create a one-use invite and join my server to check the setup. They would see the channels their membership allows, and stay a member after access ends until I remove them."),
            h("label", null, "Allow for ", hrs), h("div", { class: "row-actions" }, btn)));
        }
        body.appendChild(h("div", { class: "row-actions rv" }, act("Withdraw request", "ghost", function () { return api("support_revoke", {}, { guild_id: gid, request_id: q.id, close: true }).then(function () { toast("Request withdrawn."); }); })));
      }
      if (r.sessions && r.sessions.length) {
        body.appendChild(h("div", { class: "card rv" }, h("h3", { text: "Support sessions" }), h("ul", { class: "plain" }, r.sessions.map(function (s) {
          return h("li", null, h("b", { text: s.owner_name || "Owner" }), " " + when(s.started_at) + (s.ended_at ? " → ended (" + String(s.end_reason || "").replace(/_/g, " ") + ")" : " → in progress"));
        }))));
      }
      if (r.activity && r.activity.length) {
        body.appendChild(h("div", { class: "card rv" }, h("h3", { text: "What happened" }), h("ul", { class: "plain" }, r.activity.map(function (a) {
          var label = { session_start: "Support session started", session_end: "Support session ended", consent_granted: "You allowed access", consent_revoked: "Access revoked" }[a.event] || ("Changed " + (a.module || a.action));
          return h("li", null, h("b", { text: label }), " " + when(a.at));
        })), h("p", { class: "muted", text: "Exact before/after values are in the Audit log." })));
      }
    }
    load();
  }

  /* ---------- boot ---------- */
  function boot() {
    var frag = new URLSearchParams(location.hash.replace(/^#/, "")), err = null;
    if (frag.get("me") === "stepup_ok") { history.replaceState(null, "", location.pathname + "#/me/privacy"); }
    else if (frag.get("gh_code") && frag.get("gh_state")) { S.ghPending = { code: frag.get("gh_code"), state: frag.get("gh_state") }; history.replaceState(null, "", location.pathname + "#/dev"); }
    else if (frag.get("gh_error")) { S.ghError = true; history.replaceState(null, "", location.pathname + "#/dev"); }
    else if (frag.get("dev") === "stepup_ok") { history.replaceState(null, "", location.pathname + "#/dev"); }
    else if (frag.get("owner") === "stepup_ok") { S.stepupDone = true; history.replaceState(null, "", location.pathname + "#/owner/security"); }
    else if (frag.get("session")) { sessionStorage.removeItem(KEY_SUP); localStorage.setItem(KEY, frag.get("session")); history.replaceState(null, "", location.pathname + "#/"); }
    else if (frag.get("error")) { err = frag.get("error"); history.replaceState(null, "", location.pathname); }
    S.sid = sessionStorage.getItem(KEY_SUP) || localStorage.getItem(KEY);
    if (sessionStorage.getItem(KEY_SUP)) S.support = { pending: true };      // a 401 now ends support mode instead of signing the owner out
    fetch(API + "?action=schema", { cache: "no-store" }).then(function (r) { return r.json(); }).then(function (j) {
      S.schema = j;
      if (!S.sid) return renderLogin(err);
      return api("me").then(function (me) { loadMe(me); if (S.support) { S.support = me.support || null; renderSupportBanner(); } renderHeader(); route(); });
    }).catch(function (e) { if (e.message !== "401") renderLogin(err || "Can't reach the server right now. Try again in a moment."); });
  }
  window.addEventListener("hashchange", function () { if (S.sid && S.schema && S.user) route(); });
  window.addEventListener("beforeunload", function (e) { if (S.mod !== null && dirtyKeys().length) { e.preventDefault(); e.returnValue = ""; } });
  boot();
})();
