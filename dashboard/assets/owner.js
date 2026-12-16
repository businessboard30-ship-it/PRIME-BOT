/* Owner area (Phase 0 shell). Lazy-loaded by dash.js for #/owner/<section>.
   Holds no secrets. Every call is gated on the server; owner_sections only decides which pages to show.
   Server data is only ever written with textContent (via h(..., {text}) or string children). */
(function () {
  "use strict";
  var H = window.DashOwnerHost, S = H.S, api = H.api, h = H.h, app = H.app, toast = H.toast, icon = H.icon, loadEl = H.loadEl;

  // Every page: group (sidebar heading), icon, one-line description. `need` is the server-side section.
  var PAGES = [
    { id: "", label: "Overview", icon: "home", group: "", need: null, desc: "Your bot at a glance." },
    { id: "health", label: "Health", icon: "pulse", group: "Monitor", need: "health", desc: "Is the bot up, how fast, and are any clones quiet." },
    { id: "servers", label: "Servers", icon: "server", group: "Monitor", need: "servers", desc: "Every server the bot and its clones are in." },
    { id: "users", label: "Users", icon: "users", group: "Monitor", need: "inspect", desc: "Look up one person by their Discord id." },
    { id: "logs", label: "Logs", icon: "scroll", group: "Monitor", need: "logs", desc: "Recent warnings and errors, with secrets hidden." },
    { id: "payments", label: "Payments", icon: "coins", group: "Money", need: "money", desc: "Look up, reverse and review payments, coupons and failures." },
    { id: "premium", label: "Premium", icon: "star", group: "Money", need: "premium", desc: "Give, extend or remove a server's premium." },
    { id: "controls", label: "Kill switches", icon: "sliders", group: "Controls", need: "controls", desc: "Turn features off for everyone, or put the bot in maintenance." },
    { id: "blacklist", label: "Blacklist", icon: "gavel", group: "Controls", need: "blacklist", desc: "Block a user or a whole server." },
    { id: "announce", label: "Announcements", icon: "mega", group: "Controls", need: "broadcast", desc: "Message every server admin through the Drop box." },
    { id: "feedback", label: "Feedback", icon: "mail", group: "Controls", need: "feedback", desc: "What people are telling you." },
    { id: "watchlist", label: "Abuse watchlist", icon: "siren", group: "Safety", need: "watchlist", desc: "Users and servers that keep getting reported." },
    { id: "reports", label: "Report queue", icon: "flag", group: "Safety", need: "reports", desc: "Reports waiting for a decision." },
    { id: "msgreports", label: "Message reports", icon: "flag", group: "Safety", need: "msgreports", desc: "Reports from member messaging, with the last messages." },
    { id: "scamshield", label: "Scam Shield", icon: "shield-check", group: "Safety", need: "scamshield", desc: "Words and links deleted in every server." },
    { id: "honeypot", label: "Honeypots", icon: "bug", group: "Safety", need: "honeypot", desc: "Trap channels set up across servers." },
    { id: "status", label: "Bot status", icon: "wave", group: "Safety", need: "status", desc: "What the bot shows as its status." },
    { id: "ads", label: "Ads & Marketplace", icon: "trophy", group: "Growth", need: "ads", desc: "Approve ads and manage marketplace listings." },
    { id: "bump", label: "Bump network", icon: "link", group: "Growth", need: "bump", desc: "The bump network and its cooldown." },
    { id: "visitors", label: "Visitors", icon: "users", group: "Owner only", need: "access", desc: "Who opened the dashboard today, and how traffic is trending." },
    { id: "helpers", label: "Helpers", icon: "users", group: "Owner only", need: "access", desc: "Who can use parts of the panel in Discord." },
    { id: "builds", label: "Built bots", icon: "server", group: "Owner only", need: "servers", desc: "Build-your-own-bot orders: status, retry, database switch." },
    { id: "clones", label: "Clone Management", icon: "server", group: "Owner only", need: "servers", desc: "Every clone, the proposed replacement, register, relink or stop." },
    { id: "database", label: "Database", icon: "db", group: "Owner only", need: "database", desc: "Table sizes and the one safe cleanup." },
    { id: "config", label: "Config", icon: "code", group: "Owner only", need: "config", desc: "Settings the bot is running with (secrets hidden)." },
    { id: "audit", label: "Audit log", icon: "scroll", group: "Owner only", need: "audit", desc: "Everything done from the panel and Discord." },
    { id: "security", label: "Security", icon: "lock", group: "Owner only", need: "controls", desc: "Confirm it's you, or sign out everywhere." }
  ];
  function allowed(p) { return !p.need || (S.ownerSections || []).indexOf(p.need) !== -1; }
  function pageById(id) { return PAGES.filter(function (p) { return p.id === id; })[0]; }

  // Same layout as a server's settings: sidebar on the left, page header, then cards.
  function shell(current, content) {
    var me = pageById(current) || PAGES[0];
    clearTimers();
    app.textContent = ""; document.body.classList.remove("menu");
    var nav = h("nav", { class: "nav", "aria-label": "Owner sections" });
    var search = h("input", { type: "text", class: "search", placeholder: "Search the owner panel", "aria-label": "Search the owner panel", autocomplete: "off" });
    var group = null;
    PAGES.filter(allowed).forEach(function (p) {
      if (p.group !== group) { group = p.group; if (group) nav.appendChild(h("div", { class: "grp", text: group })); }
      nav.appendChild(h("a", { href: "#/owner" + (p.id ? "/" + p.id : ""), "aria-current": p.id === current ? "page" : null, "data-q": (p.label + " " + p.desc).toLowerCase() },
        icon(p.icon), h("span", { text: p.label })));
    });
    search.addEventListener("input", function () {
      var q = search.value.trim().toLowerCase();
      nav.querySelectorAll("a").forEach(function (a) { a.style.display = !q || a.getAttribute("data-q").indexOf(q) > -1 ? "" : "none"; });
      nav.querySelectorAll(".grp").forEach(function (g) {
        var n = g.nextElementSibling, any = false;
        while (n && !n.classList.contains("grp")) { if (n.style.display !== "none") any = true; n = n.nextElementSibling; }
        g.style.display = any ? "" : "none";
      });
    });
    var ava = h("div", { class: "ava" });
    if (S.user && S.user.avatar_url) ava.appendChild(h("img", { src: S.user.avatar_url, alt: "", referrerpolicy: "no-referrer" })); else ava.textContent = "O";
    var side = h("aside", { class: "side", id: "side" },
      h("div", { class: "srvhead" }, ava, h("div", null, h("b", { text: "Owner panel" }), h("small", { class: "muted", text: S.user && S.user.username || "" }), h("a", { href: "#/", text: "Back to servers" }))),
      search, nav);
    side.addEventListener("click", function (e) { if (e.target.closest("a")) document.body.classList.remove("menu"); });
    var bar = h("div", { class: "owner-top" }, allowed(pageById("users")) ? globalSearch() : null, allowed(pageById("health")) ? alertsBell() : null);
    var main = h("main", { id: "main", class: "main owner-page" }, bar,
      h("div", { class: "page-head" }, h("p", { class: "crumb", text: me.group || "Owner" }), h("h1", { text: me.label }), h("p", { class: "muted", text: me.desc })),
      content);
    app.appendChild(h("div", { class: "shell" }, side, main)); window.scrollTo(0, 0);
  }


  /* ---------- Phase 6: timers, charts, global search, alerts ---------- */
  var timers = [], prefill = null;
  function clearTimers() { timers.forEach(clearInterval); timers = []; }
  // Runs fn every `ms` while the tab is visible and this page is still the one shown. Cleared by the next shell().
  function every(ms, fn) {
    var id = setInterval(function () { if (!document.hidden) fn(); }, ms);
    timers.push(id); return id;
  }
  function takePrefill(page) { var p = prefill && prefill.page === page ? prefill.value : null; if (p != null) prefill = null; return p; }
  function jumpTo(page, value) {
    prefill = { page: page, value: value };
    if (location.hash === "#/owner/" + page) window.DashOwner.render(page); else location.hash = "#/owner/" + page;
  }

  var SVGNS = "http://www.w3.org/2000/svg";
  function svg(tag, attrs, text) {
    var el = document.createElementNS(SVGNS, tag), k;
    for (k in attrs) el.setAttribute(k, attrs[k]);
    if (text != null) el.textContent = text;
    return el;
  }
  // Grouped bar chart. series: [{name, cls, values:[n...]}], labels: [string...]. Server data only ever goes in via textContent.
  function barChart(labels, series, opts) {
    opts = opts || {};
    var W = 640, Hh = opts.height || 180, padL = 40, padB = 22, padT = 10, n = labels.length;
    var max = 0; series.forEach(function (s2) { s2.values.forEach(function (v) { if (v > max) max = v; }); });
    if (max <= 0) max = 1;
    var root = svg("svg", { viewBox: "0 0 " + W + " " + Hh, class: "owner-chart", role: "img", "aria-label": opts.title || "Chart", preserveAspectRatio: "xMidYMid meet" });
    root.appendChild(svg("title", {}, opts.title || "Chart"));
    var plotW = W - padL - 6, plotH = Hh - padB - padT, slot = plotW / Math.max(n, 1), bw = Math.max(1, Math.min(18, slot * 0.8 / series.length));
    [0, 0.5, 1].forEach(function (f) {
      var y = padT + plotH - plotH * f;
      root.appendChild(svg("line", { x1: padL, x2: W - 6, y1: y, y2: y, class: "grid" }));
      root.appendChild(svg("text", { x: padL - 5, y: y + 3, class: "tick", "text-anchor": "end" }, String(Math.round(max * f * 100) / 100)));
    });
    series.forEach(function (s2, si) {
      s2.values.forEach(function (v, i) {
        var bh = plotH * (v / max), x = padL + i * slot + (slot - bw * series.length) / 2 + si * bw;
        var r = svg("rect", { x: x, y: padT + plotH - bh, width: bw, height: Math.max(bh, v > 0 ? 1 : 0), class: "bar " + (s2.cls || "a") });
        r.appendChild(svg("title", {}, labels[i] + ": " + s2.name + " " + v));
        root.appendChild(r);
      });
    });
    var step = Math.max(1, Math.ceil(n / 8));
    labels.forEach(function (l, i) { if (i % step === 0 || i === n - 1) root.appendChild(svg("text", { x: padL + i * slot + slot / 2, y: Hh - 6, class: "tick", "text-anchor": "middle" }, l)); });
    var wrap = h("div", { class: "owner-chartwrap" }, root);
    if (series.length > 1 || opts.legend) wrap.appendChild(h("div", { class: "owner-legend" }, series.map(function (s2) { return h("span", null, h("i", { class: "sw " + (s2.cls || "a") }), s2.name); })));
    return wrap;
  }
  function dayLabel(iso) { var d = new Date(iso); return isNaN(d) ? String(iso) : (d.getUTCMonth() + 1) + "/" + d.getUTCDate(); }

  function growthChart(days) {
    var box = h("div", { class: "card" }, h("h3", { text: "Server growth, last " + days + " days" }));
    var body = h("div", null); box.appendChild(body);
    loadInto(body, "owner_growth", { days: days }, function (j) {
      body.appendChild(h("p", { class: "muted", text: "Net " + (j.net >= 0 ? "+" : "") + j.net + " servers (joined minus left, main bot and clones)." }));
      body.appendChild(barChart(j.series.map(function (r) { return dayLabel(r.start); }),
        [{ name: "Joined", cls: "a", values: j.series.map(function (r) { return r.joined; }) }, { name: "Left", cls: "b", values: j.series.map(function (r) { return r.left; }) }], { title: "Servers joined and left per day" }));
    });
    return box;
  }

  function globalSearch() {
    var inp = h("input", { type: "search", placeholder: "Search servers, users, payments", "aria-label": "Global search", autocomplete: "off" });
    var res = h("div", { class: "card owner-results" }); res.hidden = true;
    function go() {
      var t = inp.value.trim();
      if (t.length < 2) { res.hidden = true; return; }
      res.hidden = false;
      loadInto(res, "owner_search", { q: t }, function (j) {
        var any = false;
        function item(label, fn) { any = true; res.appendChild(h("button", { class: "btn sm ghost owner-hit", text: label, onclick: function () { res.hidden = true; fn(); } })); }
        if (j.user_id) item("User " + j.user_id, function () { jumpTo("users", j.user_id); });
        if (j.payment) item("Payment " + j.payment.paystack_reference + " (" + j.payment.status + ", " + money(j.payment.amount) + ")", function () { jumpTo("payments", j.payment.paystack_reference); });
        (j.servers || []).forEach(function (r) {
          item("Server " + (r.guild_name || "unnamed") + " | " + r.guild_id + (r.left ? " | left" : "") + (r.clone_id ? " | clone " + r.clone_id : ""), function () { jumpTo("servers", r.guild_id); });
        });
        if (!any) res.appendChild(h("p", { class: "muted", text: "Nothing matched \u201c" + j.q + "\u201d." }));
      });
    }
    inp.addEventListener("keydown", function (e) { if (e.key === "Enter") go(); else if (e.key === "Escape") res.hidden = true; });
    return h("div", { class: "owner-search" }, inp, h("button", { class: "btn sm", text: "Search", onclick: go }), res);
  }

  function alertsBell() {
    var count = h("span", { class: "owner-badge", text: "0" }); count.hidden = true;
    var btn = h("button", { class: "btn sm ghost", "aria-label": "Alerts", "aria-expanded": "false" }, icon("siren"), h("span", { text: "Alerts" }), count);
    var panel = h("div", { class: "card owner-results" }); panel.hidden = true;
    function refresh() {
      api("owner_alerts").then(function (j) {
        count.textContent = String(j.count); count.hidden = !j.count; count.className = "owner-badge" + (j.bad ? " bad" : "");
        panel.textContent = "";
        if (!j.alerts.length) panel.appendChild(h("p", { class: "muted", text: "All clear. Checked " + new Date().toLocaleTimeString() + "." }));
        j.alerts.forEach(function (a) {
          panel.appendChild(h("a", { class: "owner-alert " + a.level, href: "#/owner/" + a.page, text: a.title, onclick: function () { panel.hidden = true; btn.setAttribute("aria-expanded", "false"); } }));
        });
      }).catch(function () {});
    }
    btn.addEventListener("click", function () { panel.hidden = !panel.hidden; btn.setAttribute("aria-expanded", String(!panel.hidden)); if (!panel.hidden) refresh(); });
    refresh(); every(60000, refresh);
    return h("div", { class: "owner-alerts" }, btn, panel);
  }

  function overview() {
    var wrap = h("div", null), stats = h("div", { class: "stats" }), quick = h("div", { class: "quick" });
    var seen = null;
    PAGES.filter(function (p) { return p.id && allowed(p); }).forEach(function (p, i) {
      if (p.group !== seen) { seen = p.group; if (quick.childNodes.length) { wrap.appendChild(quick); quick = h("div", { class: "quick" }); } wrap.appendChild(h("h2", { text: p.group })); }
      quick.appendChild(h("div", { class: "card q" }, icon(p.icon), h("div", { class: "grow" }, h("a", { href: "#/owner/" + p.id, text: p.label }), h("small", { text: p.desc })),
        h("a", { class: "btn sm ghost", href: "#/owner/" + p.id, text: "Open" })));
    });
    wrap.appendChild(quick);
    function stat(v, l) { return h("div", { class: "card stat" }, h("b", { text: String(v) }), h("span", { text: l })); }
    var top = h("div", null, stats);
    shell("", h("div", null, top, wrap));
    if (allowed(pageById("visitors"))) api("owner_visitors", { days: 7 }).then(function (j) {
      stats.appendChild(stat(j.today_count, "Visitors today"));
    }).catch(function () {});
    if (allowed(pageById("health"))) api("owner_health").then(function (j) {
      var sv = j.servers || {}, lb = j.live_bot;
      stats.appendChild(stat((sv.main || 0) + (sv.clones || 0), "Servers"));
      stats.appendChild(stat(j.clones_active == null ? "–" : j.clones_active, "Active clones"));
      stats.appendChild(stat(j.db_ping_ms == null ? "Down" : Math.round(j.db_ping_ms) + " ms", "Database"));
      stats.appendChild(stat(!lb ? "No data" : lb.stale ? "Stale" : "Online", "Bot worker"));
      if (j.clones_quiet && j.clones_quiet.length) top.appendChild(h("div", { class: "notice" }, j.clones_quiet.length + " clone(s) have gone quiet. ", h("a", { href: "#/owner/health", text: "See Health" })));
    }).catch(function () {});
  }

  function fmt(iso) { try { return new Date(iso).toLocaleString(); } catch (e) { return String(iso); } }


  /* ---------- shared bits for read-only pages ---------- */
  function table(headers, rows) {
    return h("div", { class: "owner-scroll" }, h("table", { class: "owner-table" },
      h("thead", null, h("tr", null, headers.map(function (t) { return h("th", { text: t }); }))),
      h("tbody", null, rows.map(function (r) { return h("tr", null, r.map(function (v) { return v && v.nodeType ? h("td", { class: "act" }, v) : h("td", { text: String(v == null ? "" : v) }); })); }))));
  }
  function rowBtn(label, fn) { return h("button", { class: "btn sm ghost", text: label, onclick: fn }); }
  function loadInto(box, action, params, draw) {
    box.textContent = ""; box.appendChild(loadEl());
    api(action, params || {}).then(function (j) { box.textContent = ""; draw(j); })
      .catch(function (e) { if (e.message !== "401") { box.textContent = ""; box.appendChild(h("p", { class: "muted", text: e.message })); } });
  }
  function kv(pairs) {
    return h("dl", { class: "owner-kv" }, pairs.map(function (p) { return [h("dt", { text: p[0] }), h("dd", { text: String(p[1] == null ? "n/a" : p[1]) })]; }));
  }
  function money(n) { return (Math.round((n || 0) * 100) / 100).toFixed(2); }

  function health() {
    var box = h("div", { class: "card" }), live = h("input", { type: "checkbox", id: "own-live" }), stamp = h("small", { class: "muted" });
    live.checked = true;
    shell("health", box);
    function draw(j) {
      var sv = j.servers || {};
      box.textContent = "";
      box.appendChild(h("div", { class: "owner-bar" }, h("label", null, live, " Live (refreshes every 15 s)"), stamp));
      box.appendChild(kv([["Database round trip", j.db_ping_ms == null ? "unreachable" : j.db_ping_ms + " ms"],
        ["Servers (main bot)", sv.main], ["Servers (clones)", sv.clones], ["Active clones", j.clones_active],
        ["Quiet clones", j.clones_quiet == null ? "unknown" : j.clones_quiet.length], ["As of", fmt(j.as_of)]]));
      var lb = j.live_bot;
      if (!lb) { box.appendChild(h("p", { class: "muted", text: "No live bot snapshot yet. The bot worker publishes one about every minute once it is running the latest version." })); }
      else {
        box.appendChild(h("h3", { text: "Live bot (as of " + lb.age_s + " s ago)" }));
        if (lb.stale) box.appendChild(h("p", { class: "owner-warn", text: "This snapshot is old. The bot worker may be down or stuck." }));
        box.appendChild(kv([["Uptime", lb.uptime], ["Gateway latency", lb.latency_ms == null ? "n/a" : lb.latency_ms + " ms"],
          ["Memory", lb.memory_mb == null ? "n/a" : Math.round(lb.memory_mb) + " MB"], ["Servers", lb.servers], ["Cogs", lb.cogs],
          ["Loops running", lb.loops_running], ["Stopped loops", (lb.loops_stopped || []).join(", ") || "none"],
          ["Errors (last " + Math.round(lb.window_s / 60) + " min)", lb.errors_window], ["Warnings", lb.warnings_window]]));
      }
      if (j.clones_quiet && j.clones_quiet.length) {
        box.appendChild(h("h3", { text: "Clones with no heartbeat in " + j.heartbeat_stale_minutes + " minutes" }));
        box.appendChild(table(["Clone", "Bot", "Last heartbeat"], j.clones_quiet.map(function (c) { return [c.clone_id, c.bot_username, c.last_heartbeat ? fmt(c.last_heartbeat) : "never"]; })));
      }
      stamp.textContent = "Updated " + new Date().toLocaleTimeString();
    }
    function first() { loadInto(box, "owner_health", {}, draw); }
    function tick() {
      if (!live.checked || !box.isConnected) return;
      api("owner_health").then(function (j) { if (box.isConnected) { var keep = live.checked; draw(j); live.checked = keep; } }).catch(function () {});
    }
    first(); every(15000, tick);
  }

  function servers() {
    var page = 0, q = h("input", { type: "search", placeholder: "Name or server id", "aria-label": "Search servers" });
    var which = h("select", { "aria-label": "Which bot" }, h("option", { value: "", text: "All bots" }), h("option", { value: "main", text: "Main bot only" }));
    var left = h("input", { type: "checkbox", id: "own-left" });
    var out = h("div", null), detail = h("div", { class: "card" });
    function go() {
      loadInto(out, "owner_servers", { q: q.value, clone: which.value, active: left.checked ? "0" : "1", page: page }, function (j) {
        out.appendChild(table(["Server", "Id", "Members", "Bot", "Joined", "Left"], j.rows.map(function (r) {
          return [r.guild_name, r.guild_id, r.member_count, r.clone_id ? "clone " + r.clone_id + (r.bot_username ? " (" + r.bot_username + ")" : "") : "main", fmt(r.joined_at), r.left_at ? fmt(r.left_at) : ""];
        })));
        var last = Math.max(0, Math.ceil(j.total / j.per_page) - 1);
        out.appendChild(h("p", { class: "muted", text: j.total + " servers. Page " + (page + 1) + " of " + (last + 1) + "." }));
        out.appendChild(h("button", { class: "btn sm ghost", text: "Previous", disabled: page <= 0, onclick: function () { page--; go(); } }));
        out.appendChild(h("button", { class: "btn sm ghost", text: "Next", disabled: page >= last, onclick: function () { page++; go(); } }));
      });
    }
    function inspect() {
      var id = q.value.trim();
      if (!/^\d{10,20}$/.test(id)) { toast("Type a full server id to inspect it.", "bad"); return; }
      loadInto(detail, "owner_server", { guild_id: id }, function (j) {
        detail.appendChild(h("h3", { text: "Server " + j.guild_id }));
        detail.appendChild(table(["Bot", "Name", "Members", "Owner", "Joined", "Left"], j.bots.map(function (r) {
          return [r.clone_id ? "clone " + r.clone_id : "main", r.guild_name, r.member_count, r.owner_id, fmt(r.joined_at), r.left_at ? fmt(r.left_at) : ""]; })));
        detail.appendChild(kv([["Blocked", j.blocked ? "yes: " + (j.blocked.reason || "no reason") : "no"],
          ["Premium", (j.premium || []).map(function (p) { return (p.clone_id ? "clone " + p.clone_id : "main") + " until " + fmt(p.expires_at); }).join("; ") || "none"],
          ["Reports", Object.keys(j.reports || {}).map(function (k) { return k + ": " + j.reports[k]; }).join(", ") || "none"]]));
      });
    }
    shell("servers", h("div", null, growthChart(30), h("div", { class: "owner-bar" }, q, which, h("label", null, left, " include left"),
      h("button", { class: "btn sm", text: "Search", onclick: function () { page = 0; go(); } }),
      h("button", { class: "btn sm ghost", text: "Inspect id", onclick: inspect })), out, detail));
    var pre = takePrefill("servers");
    if (pre) { q.value = pre; left.checked = true; go(); inspect(); } else go();
  }

  function users() {
    var id = h("input", { type: "text", placeholder: "User id or username", "aria-label": "User id or username", autocomplete: "off" }), out = h("div", { class: "card" });
    var xg = h("input", { type: "text", placeholder: "Server id", inputmode: "numeric", autocomplete: "off" });
    var xc = h("input", { type: "text", placeholder: "Blank = main bot", inputmode: "numeric", autocomplete: "off" });
    var MODES = [["level", "Set level"], ["xp", "Set total XP"], ["add", "Add XP"], ["reduce", "Remove XP"], ["reset", "Reset to 0"]];
    var xm = h("select", { "aria-label": "Action" }, MODES.map(function (m) { return h("option", { value: m[0], text: m[1] }); }));
    var xa = h("input", { type: "text", placeholder: "e.g. 25", inputmode: "numeric", autocomplete: "off" });
    var uid = "";
    function look() {
      var v = id.value.trim();
      if (v.length < 2) { toast("Type a user id or part of a username.", "bad"); return; }
      loadInto(out, "owner_user", { user_id: v }, function (u) {
        if (u.matches) {
          if (!u.matches.length) { out.appendChild(h("p", { class: "muted", text: "No username matches that." })); return; }
          out.appendChild(table(["Username", "Id", ""], u.matches.map(function (m) {
            return [m.username, h("code", { text: String(m.user_id) }), rowBtn("Open", function () { id.value = String(m.user_id); look(); })]; })));
          return;
        }
        uid = String(u.user_id);
        out.appendChild(kv([["User", (u.username || "unknown") + " (" + u.user_id + ")"],
          ["Blocked", u.blocked ? "yes: " + (u.blocked.reason || "no reason") : "no"],
          ["Coins total", u.coins_total + " across " + u.coins_servers + " servers"], ["XP in", u.xp_servers + " servers"]]));
        if (u.xp_all && u.xp_all.length) out.appendChild(h("div", { class: "card flush" }, table(["Server", "Name", "Bot", "Level", "XP", ""], u.xp_all.map(function (r) {
          return [h("code", { text: String(r.guild_id) }), r.guild_name || "–", r.clone_id ? "Clone " + r.clone_id : "Main", r.level, Number(r.total_xp).toLocaleString(),
            rowBtn("Edit", function () { xg.value = String(r.guild_id); xc.value = r.clone_id ? String(r.clone_id) : ""; xa.focus(); window.scrollTo({ top: 0, behavior: "smooth" }); })]; }))));
        if (u.owned.length) out.appendChild(table(["Owns server", "Id", "Bot"], u.owned.map(function (g) { return [g.guild_name, g.guild_id, g.clone_id ? "clone " + g.clone_id : "main"]; })));
        if (u.clones.length) out.appendChild(table(["Clone", "Bot", "Status"], u.clones.map(function (c) { return [c.clone_id, c.bot_username, c.status]; })));
        if (u.payments.length) out.appendChild(table(["Payments", "Count", "Total"], u.payments.map(function (p) { return [p.status, p.n, money(p.total)]; })));
      });
    }
    var xform = h("div", { class: "card" }, h("h3", { text: "Change level or XP" }),
      h("p", { class: "muted", text: "Look a user up first, then pick a server with Edit. Setting a level puts them at the start of it, and their level-reward roles are updated right away (main bot)." }),
      h("div", { class: "form-grid" }, field("Server id", xg), field("Clone number", xc, "Only for clone bots."), field("Action", xm), field("Value", xa, "Not needed for Reset.")),
      h("div", { class: "form-actions" }, h("button", { class: "btn primary", text: "Apply", onclick: function () {
        if (!/^\d{10,20}$/.test(uid) || !/^\d{10,20}$/.test(xg.value.trim())) { toast("Look up a user, then give a full server id.", "bad"); return; }
        var reset = xm.value === "reset";
        if (!reset && !/^[\d,]+$/.test(xa.value.trim())) { toast("Enter a whole number.", "bad"); return; }
        var label = xm.options[xm.selectedIndex].text;
        askConfirm({ title: label + (reset ? "?" : ": " + xa.value.trim() + "?"), body: "User " + uid + " in server " + xg.value.trim() + ".", word: reset ? "RESET" : "SET", confirmText: "Apply", danger: reset }).then(function (c) {
          if (c === null) return;
          api("owner_xp_set", {}, { user_id: uid, guild_id: xg.value.trim(), clone: xc.value.trim(), mode: xm.value, amount: xa.value.trim(), confirm: c })
            .then(function (r) {
              var ro = r.roles ? " Roles +" + r.roles.added + " / -" + r.roles.removed + (r.roles.failed ? " (" + r.roles.failed + " failed)" : "") + "." : " Roles update on their next level-up.";
              toast("Level " + r.old_level + " to " + r.new_level + ", XP " + r.old_xp + " to " + r.new_xp + "." + ro, "ok"); look();
            }).catch(fail);
        });
      } })));
    out.appendChild(h("p", { class: "muted", text: "Look up a user by id or username." }));
    id.addEventListener("keydown", function (e) { if (e.key === "Enter") look(); });
    shell("users", h("div", null, h("div", { class: "owner-bar" }, id, h("button", { class: "btn sm", text: "Look up", onclick: look })), xform, out));
    var pre = takePrefill("users"); if (pre) { id.value = pre; look(); }
  }

  function payments() {
    var view = "pending", out = h("div", { class: "card" }), nav = h("div", { class: "owner-bar" });
    function tab(id, label) { return h("button", { class: "btn sm " + (view === id ? "primary" : "ghost"), text: label, onclick: function () { view = id; draw(); } }); }
    function drawReverse() {
      out.textContent = "";
      var ref = h("input", { type: "text", placeholder: "Payment reference", "aria-label": "Payment reference" }), res = h("div", null);
      function look() {
        loadInto(res, "owner_payment", { reference: ref.value.trim() }, function (j) {
          var p = j.payment;
          res.appendChild(kv([["Payment", p.payment_id], ["User", p.user_id], ["Amount", money(p.amount)], ["Type", p.payment_type], ["Status", p.status], ["Server", p.chat_id], ["Created", fmt(p.created_date)]]));
          if (!j.can_reverse) { res.appendChild(h("p", { class: "muted", text: j.problem })); return; }
          res.appendChild(h("button", { class: "btn", text: "Reverse this payment", onclick: function () {
            var c = typed("REVERSE", "This takes the premium days back off the server and marks the payment reversed. Refund the money at the gateway yourself."); if (c === null) return;
            api("owner_payment_reverse", {}, { reference: p.paystack_reference, confirm: c }).then(function (r) { toast(r.message, r.changed ? "ok" : "bad"); look(); }).catch(fail);
          } }));
        });
      }
      out.appendChild(h("div", { class: "owner-bar" }, ref, h("button", { class: "btn sm", text: "Look up", onclick: look })));
      out.appendChild(h("p", { class: "muted", text: "Only completed Premium payments can be reversed. Needs a fresh Discord sign-in and typing REVERSE." }));
      out.appendChild(res);
    }
    function drawCoupons() {
      var code = h("input", { type: "text", placeholder: "CODE", maxlength: "24", "aria-label": "Code" });
      var pct = h("input", { type: "text", placeholder: "% off", inputmode: "numeric", "aria-label": "Percent off" });
      var uses = h("input", { type: "text", placeholder: "Max uses (blank = unlimited)", inputmode: "numeric", "aria-label": "Max uses" });
      var days = h("input", { type: "text", placeholder: "Valid days (blank = never expires)", inputmode: "numeric", "aria-label": "Valid days" });
      var list = h("div", null);
      function reload() {
        loadInto(list, "owner_coupons", {}, function (j) {
          list.appendChild(j.rows.length ? table(["Code", "% off", "Uses", "Expires", "State"], j.rows.map(function (c) { return [c.code, c.percent_off, c.uses + (c.max_uses == null ? "" : "/" + c.max_uses), c.expires_at ? fmt(c.expires_at) : "never", c.state]; })) : h("p", { class: "muted", text: "No codes yet." }));
          j.rows.forEach(function (c) {
            var on = c.state !== "disabled";
            list.appendChild(h("button", { class: "btn sm ghost", text: (on ? "Disable " : "Enable ") + c.code, onclick: function () {
              api("owner_coupon_toggle", {}, { code: c.code, active: !on }).then(function () { reload(); }).catch(fail);
            } }));
          });
        });
      }
      out.textContent = "";
      out.appendChild(h("p", { class: "muted", text: "Codes of 50% or more need a fresh Discord sign-in and typing CREATE." }));
      out.appendChild(h("div", { class: "owner-bar" }, code, pct, uses, days, h("button", { class: "btn sm", text: "Create", onclick: function () {
        var b = { code: code.value, percent: pct.value, max_uses: uses.value, days: days.value };
        if (parseInt(pct.value, 10) >= 50) { var c = typed("CREATE", "A " + pct.value + "% discount."); if (c === null) return; b.confirm = c; }
        api("owner_coupon_create", {}, b).then(function (r) { toast(r.created ? "Created " + r.code : "That code already exists.", r.created ? "ok" : "bad"); reload(); }).catch(fail);
      } })));
      out.appendChild(list); reload();
    }
    function draw() {
      nav.textContent = ""; [tab("pending", "Pending"), tab("failures", "Failed"), tab("revenue", "Revenue"), tab("expiries", "Expiries"), tab("reverse", "Reverse"), tab("coupons", "Coupons")].forEach(function (b) { nav.appendChild(b); });
      if (view === "reverse") return drawReverse();
      if (view === "coupons") return drawCoupons();
      if (view === "expiries") return loadInto(out, "owner_expiries", { days: 7 }, function (j) {
        out.appendChild(j.rows.length ? table(["Server", "Bot", "Expires", "Auto-renews"], j.rows.map(function (r) { return [r.guild_id, r.clone_id ? "clone " + r.clone_id : "main", fmt(r.expires_at), r.auto_renews ? "yes" : "no"]; })) : h("p", { class: "muted", text: "Nothing expires in the next 7 days." }));
      });
      loadInto(out, "owner_payments", { view: view }, function (j) {
        if (view === "pending") {
          out.appendChild(h("p", { class: "muted", text: j.total + " pending (showing " + j.rows.length + "). Approve and reject stay in Discord for now." }));
          out.appendChild(table(["Id", "Reference", "User", "Amount", "Type", "Provider", "Created"], j.rows.map(function (r) { return [r.payment_id, r.paystack_reference, r.user_id, money(r.amount), r.payment_type, r.provider, fmt(r.created_date)]; })));
          out.appendChild(h("button", { class: "btn sm ghost", text: "Clear abandoned checkouts (older than 6 h)", onclick: function () {
            var c = typed("CLEAR", "Marks old pending checkouts as expired. Rows are kept."); if (c === null) return;
            api("owner_pending_clear", {}, { confirm: c }).then(function (r) { toast("Expired " + r.expired + " checkout(s).", "ok"); draw(); }).catch(fail);
          } }));
        } else if (view === "failures") {
          out.appendChild(j.rows.length ? table(["When", "Source", "Kind", "Reference", "Detail"], j.rows.map(function (r) { return [fmt(r.created_at), r.source, r.kind, r.reference, r.detail]; })) : h("p", { class: "muted", text: "No open payment failures." }));
          j.rows.forEach(function (r) {
            out.appendChild(h("button", { class: "btn sm ghost", text: "Dismiss " + r.id, onclick: function () {
              api("owner_failure_dismiss", {}, { id: String(r.id) }).then(function () { draw(); }).catch(fail);
            } }));
          });
        } else {
          ["GHS", "USD"].forEach(function (cur) {
            var rows = j.series[cur] || [], sum = rows.reduce(function (a, r) { return a + r.total; }, 0);
            out.appendChild(h("h3", { text: cur + ": " + money(sum) + " over " + rows.length + " days" }));
            out.appendChild(barChart(rows.map(function (r) { return dayLabel(r.start); }), [{ name: cur, cls: cur === "USD" ? "b" : "a", values: rows.map(function (r) { return r.total; }) }], { title: "Revenue per day in " + cur, legend: true }));
            out.appendChild(table(["Day", "Total", "Payments"], rows.slice().reverse().map(function (r) { return [fmt(r.start).split(",")[0], money(r.total), r.count]; })));
          });
        }
      });
    }
    shell("payments", h("div", null, nav, out));
    var pre = takePrefill("payments"); if (pre) view = "reverse";
    draw();
    if (pre) { var rin = out.querySelector("input"); if (rin) { rin.value = pre; var rb = out.querySelector("button"); if (rb) rb.click(); } }
  }

  function audit() {
    var box = h("div", { class: "card" }, loadEl());
    shell("audit", box);
    api("owner_audit").then(function (j) {
      box.textContent = "";
      if (!j.entries.length) { box.appendChild(h("p", { class: "muted", text: "No owner actions recorded yet." })); botAudit(box); return; }
      var tbl = h("table", { class: "owner-table" },
        h("thead", null, h("tr", null, ["When", "Who", "Source", "Section", "Action", "Target", "Result"].map(function (t) { return h("th", { text: t }); }))),
        h("tbody", null, j.entries.map(function (r) {
          return h("tr", null, [fmt(r.created_at), r.user_name || r.user_id, r.source, r.section, r.action, r.target, r.result].map(function (v) { return h("td", { text: String(v == null ? "" : v) }); }));
        })));
      box.appendChild(h("div", { class: "owner-scroll" }, tbl));
      botAudit(box);
    }).catch(function (e) { if (e.message !== "401") { box.textContent = ""; box.appendChild(h("p", { class: "muted", text: e.message })); } });
  }

  function botAudit(into) {
    var act = h("input", { type: "text", placeholder: "Action, e.g. premium.grant", "aria-label": "Action" });
    var gid = h("input", { type: "text", placeholder: "Server id", inputmode: "numeric", "aria-label": "Server id" });
    var adm = h("input", { type: "text", placeholder: "Admin id", inputmode: "numeric", "aria-label": "Admin id" });
    var out = h("div", null);
    function go() {
      loadInto(out, "owner_botaudit", { what: act.value.trim(), guild_id: gid.value.trim(), admin_id: adm.value.trim() }, function (j) {
        out.appendChild(j.rows.length ? table(["When", "Admin", "Action", "Server", "Details"], j.rows.map(function (r) { return [fmt(r.created_at), r.admin_id, r.action, r.guild_id, r.details]; })) : h("p", { class: "muted", text: "No matching entries." }));
      });
    }
    into.appendChild(h("h3", { text: "Discord panel audit (the bot's own log)" }));
    into.appendChild(h("div", { class: "owner-bar" }, act, gid, adm, h("button", { class: "btn sm", text: "Filter", onclick: go })));
    into.appendChild(out); go();
  }

  function security() {
    var note = h("p", { class: "muted", text: S.stepupDone ? "Confirmed. Destructive actions are unlocked for a few minutes." : "Destructive actions need a fresh Discord sign-in (valid for a few minutes) and a typed confirmation." });
    S.stepupDone = false;
    var confirmBtn = h("button", { class: "btn", text: "Confirm it's me (sign in with Discord)", onclick: function () {
      confirmBtn.disabled = true;
      api("owner_stepup", {}, {}).then(function (j) { location.href = j.url; })
        .catch(function (e) { confirmBtn.disabled = false; if (e.message !== "401") toast(e.message, "bad"); });
    } });
    var typed = h("input", { type: "text", placeholder: "Type SIGN OUT", autocomplete: "off", "aria-label": "Type SIGN OUT to confirm" });
    var outBtn = h("button", { class: "btn", text: "Sign out everywhere", onclick: function () {
      outBtn.disabled = true;
      api("owner_signout_all", {}, { confirm: typed.value }).then(function () {
        localStorage.removeItem("primebot.dash.session"); location.hash = "#/"; location.reload();
      }).catch(function (e) {
        outBtn.disabled = false;
        if (e.message === "401") return;
        toast(e.payload && e.payload.code === "stepup_required" ? "Confirm it's you first (button above)." : e.message, "bad");
      });
    } });
    shell("security", h("div", { class: "card" }, h("h3", { text: "Step-up sign-in" }), note, confirmBtn,
      h("h3", { text: "Sign out everywhere" }),
      h("p", { class: "muted", text: "Ends every dashboard session for your account, on every device." }), typed, outBtn));
  }

  /* ---------- Phase 2: safe controls ---------- */
  // No confirmation boxes: the panel does what you click. The server still wants its confirm word on risky actions,
  // so the page sends it for you.
  function typed(word) { return word; }

  /* One-click confirmation: nothing to type. Resolves with the phrase the server expects, or null on Cancel / Escape. */
  function typedTakeover(phrase, body) {
    return new Promise(function (resolve) {
      var ok = h("button", { class: "btn sm danger", text: "Confirm" });
      var no = h("button", { class: "btn sm ghost", text: "Cancel" });
      var wrap = h("div", { role: "dialog", "aria-modal": "true", style: "position:fixed;inset:0;z-index:1000;display:flex;align-items:center;justify-content:center;background:rgba(0,0,0,.6);padding:16px" },
        h("div", { class: "card", style: "max-width:420px;width:100%" }, h("p", { text: body }), h("div", { class: "owner-bar" }, no, ok)));
      function done(v) { wrap.remove(); resolve(v); }
      ok.onclick = function () { done(phrase); };
      no.onclick = function () { done(null); };
      wrap.onkeydown = function (e) { if (e.key === "Escape") done(null); };
      document.body.appendChild(wrap); no.focus();
    });
  }
  function fail(e) {
    if (e.message === "401") return;
    toast(e.payload && e.payload.code === "stepup_required" ? "Confirm it's you first: Security page, then try again." : e.message, "bad");
  }
  function age(j) { return j.available === false ? "The bot worker has not published this yet." : "Snapshot is " + j.age_s + " s old" + (j.stale ? " (stale: the worker may be down)." : "."); }

  /* Confirmations are off: resolves at once with the confirm word the server expects ("ok" when it expects none). */
  function askConfirm(o) { return Promise.resolve(o.word || "ok"); }

  function pill(text, tone) { return h("span", { class: "pill " + (tone || ""), text: text }); }
  function field(label, control, hint) {
    return h("label", { class: "field" }, h("span", { class: "field-l", text: label }), control, hint ? h("small", { class: "muted", text: hint }) : null);
  }

  function controls() {
    var box = h("div", null); shell("controls", box);
    var filterText = "";
    function draw() {
      loadInto(box, "owner_controls", {}, function (j) {
        var maint = j.switches.filter(function (x) { return x.kind === "maintenance"; })[0];
        var feats = j.switches.filter(function (x) { return x.kind !== "maintenance"; });
        var running = feats.filter(function (x) { return x.kind === "feature" ? !x.engaged : x.engaged; }).length;
        function save(sw, body, okMsg) {
          return api("owner_switch", {}, body).then(function () { toast(okMsg, "ok"); draw(); }).catch(function (e) { fail(e); draw(); });
        }
        // Maintenance: the big red one, separate from the feature switches.
        if (maint) {
          var m = maint.engaged;
          box.appendChild(h("div", { class: "card sw-maint" + (m ? " on" : "") },
            h("div", { class: "sw-maint-text" },
              h("div", { class: "sw-title" }, h("strong", { text: "Maintenance mode" }), pill(m ? "ON: bot is paused" : "Off", m ? "bad" : "ok")),
              h("p", { class: "muted", text: "Blocks every command for everyone until you turn it off. Use it for emergencies or big updates." })),
            h("button", { class: "switch", role: "switch", "aria-checked": m ? "true" : "false", "aria-label": "Maintenance mode", onclick: function () {
              if (m) { save(maint, { switch: maint.key, engaged: false }, "Maintenance mode is off."); return; }
              askConfirm({ title: "Turn maintenance mode on?", body: "Every command stops working for everyone until you turn this off.", word: "MAINTENANCE", confirmText: "Turn on", danger: true })
                .then(function (c) { if (c !== null) save(maint, { switch: maint.key, engaged: true, confirm: c }, "Maintenance mode is on."); });
            } })));
        }
        box.appendChild(h("div", { class: "sw-head" },
          h("div", null, h("h2", { text: "Features" }), h("p", { class: "muted", text: running + " of " + feats.length + " running. Switch one off to stop it for every server. The bot picks changes up within about 20 seconds." })),
          (function () {
            var f = h("input", { type: "search", placeholder: "Filter features", "aria-label": "Filter features", value: filterText });
            f.addEventListener("input", function () {
              filterText = f.value.trim().toLowerCase();
              grid.querySelectorAll(".sw-card").forEach(function (c) { c.style.display = !filterText || c.getAttribute("data-q").indexOf(filterText) > -1 ? "" : "none"; });
            });
            return f;
          })()));
        var grid = h("div", { class: "sw-grid" });
        feats.forEach(function (sw) {
          var opt = sw.kind === "opt_in", on = opt ? sw.engaged : !sw.engaged;          // on = the feature is available
          var chips = (sw.commands || []).map(function (c) { return h("code", { class: "chip", text: "/" + c }); });
          var card = h("div", { class: "card sw-card" + (on ? "" : " off"), "data-q": (sw.label + " " + (sw.commands || []).join(" ")).toLowerCase() },
            h("div", { class: "sw-row" },
              h("div", { class: "sw-title" }, h("strong", { text: sw.label }), pill(opt ? (on ? "Open to everyone" : "Owner only") : (on ? "Running" : "Turned off"), on ? "ok" : (opt ? "" : "bad"))),
              h("button", { class: "switch", role: "switch", "aria-checked": on ? "true" : "false", "aria-label": sw.label, onclick: function () {
                if (opt) {
                  if (!on) askConfirm({ title: "Open " + sw.label + " to everyone?", body: "Every server will be able to use it.", word: "OPEN", confirmText: "Open it" })
                    .then(function (c) { if (c !== null) save(sw, { switch: sw.key, engaged: true, confirm: c }, "Opened."); });
                  else save(sw, { switch: sw.key, engaged: false }, "Back to owner only.");
                } else if (on) {
                  askConfirm({ title: "Turn off " + sw.label + "?", body: "It stops working in every server until you turn it back on.", confirmText: "Turn off", danger: true })
                    .then(function (c) { if (c !== null) save(sw, { switch: sw.key, engaged: true }, sw.label + " is off."); });
                } else save(sw, { switch: sw.key, engaged: false }, sw.label + " is back on.");
              } })),
            chips.length ? h("div", { class: "chips" }, chips) : null);
          grid.appendChild(card);
        });
        box.appendChild(grid);
      });
    }
    draw();
  }

  function blacklist() {
    var kind = h("select", { "aria-label": "Kind" }, h("option", { value: "user", text: "A user" }), h("option", { value: "guild", text: "A whole server" }));
    var id = h("input", { type: "text", placeholder: "Paste the full id", inputmode: "numeric", autocomplete: "off" });
    var why = h("input", { type: "text", placeholder: "Why (optional)", maxlength: "300" });
    var out = h("div", null);
    function draw() {
      loadInto(out, "owner_blacklist", {}, function (j) {
        out.appendChild(h("h2", { text: "Blocked (" + j.rows.length + ")" }));
        if (!j.rows.length) { out.appendChild(h("div", { class: "card empty" }, h("p", { class: "muted", text: "Nobody is blocked." }))); return; }
        out.appendChild(h("div", { class: "card flush" }, table(["Type", "Id", "Reason", "Added", ""], j.rows.map(function (r) {
          return [pill(r.kind === "guild" ? "Server" : "User", r.kind === "guild" ? "warn" : ""), h("code", { text: String(r.target_id) }), r.reason || "–", fmt(r.created_at),
            rowBtn("Unblock", function () {
              askConfirm({ title: "Unblock this " + (r.kind === "guild" ? "server" : "user") + "?", body: String(r.target_id) + (r.reason ? " (" + r.reason + ")" : ""), confirmText: "Unblock" }).then(function (c) {
                if (c === null) return;
                api("owner_blacklist_remove", {}, { kind: r.kind, target_id: r.target_id }).then(function () { toast("Unblocked.", "ok"); draw(); }).catch(fail);
              });
            })];
        }))));
      });
    }
    var form = h("div", { class: "card" }, h("h3", { text: "Block someone" }),
      h("p", { class: "muted", text: "A blocked user can't use the bot. A blocked server is cut off completely." }),
      h("div", { class: "form-grid" }, field("Block", kind), field("Id", id, "Right-click, Copy ID (turn on Developer Mode)."), field("Reason", why)),
      h("div", { class: "form-actions" }, h("button", { class: "btn primary", text: "Block", onclick: function () {
        var bl = { kind: kind.value, target_id: id.value.trim(), reason: why.value };
        if (!/^\d{10,20}$/.test(bl.target_id)) { toast("Paste the full id (numbers only).", "bad"); return; }
        function go(extra) {
          if (extra) bl.confirm = extra;
          api("owner_blacklist_add", {}, bl).then(function () { id.value = ""; why.value = ""; toast("Blocked.", "ok"); draw(); }).catch(fail);
        }
        if (kind.value === "guild") askConfirm({ title: "Block this server?", body: "Server " + bl.target_id + " will be cut off from the bot.", word: "BLOCK", confirmText: "Block server", danger: true }).then(function (c) { if (c !== null) go(c); });
        else go();
      } })));
    shell("blacklist", h("div", null, form, out));
    draw();
  }

  function premium() {
    var out = h("div", null);
    var gid = h("input", { type: "text", placeholder: "Server id", inputmode: "numeric", autocomplete: "off" });
    var clone = h("input", { type: "text", placeholder: "Blank = main bot", inputmode: "numeric", autocomplete: "off" });
    var days = h("input", { type: "text", placeholder: "e.g. 30", inputmode: "numeric", autocomplete: "off" });
    function left(iso) { var d = Math.ceil((new Date(iso).getTime() - Date.now()) / 86400000); return isNaN(d) ? ["", ""] : d < 0 ? ["Expired", "bad"] : d <= 7 ? [d + " day" + (d === 1 ? "" : "s") + " left", "warn"] : [d + " days left", "ok"]; }
    function draw() {
      loadInto(out, "owner_premium", {}, function (j) {
        out.appendChild(h("h2", { text: "Premium servers (" + j.rows.length + ")" }));
        out.appendChild(h("p", { class: "muted", text: "Soonest to expire first." }));
        if (!j.rows.length) { out.appendChild(h("div", { class: "card empty" }, h("p", { class: "muted", text: "No server has Premium right now." }))); return; }
        out.appendChild(h("div", { class: "card flush" }, table(["Server", "Name", "Bot", "Expires", ""], j.rows.map(function (r) {
          var l = left(r.expires_at);
          return [h("code", { text: String(r.guild_id) }), r.guild_name || "–", r.clone_id ? "Clone " + r.clone_id : "Main", h("span", null, fmt(r.expires_at), " ", pill(l[0], l[1])),
            rowBtn("Use this server", function () { gid.value = String(r.guild_id); clone.value = r.clone_id ? String(r.clone_id) : ""; gid.focus(); window.scrollTo({ top: 0, behavior: "smooth" }); })];
        }))));
      });
    }
    function target() { return { guild_id: gid.value.trim(), clone: clone.value.trim() }; }
    function ready() { if (!/^\d{10,20}$/.test(gid.value.trim())) { toast("Paste the full server id first.", "bad"); return false; } return true; }
    var form = h("div", { class: "card" }, h("h3", { text: "Give or remove Premium" }),
      h("p", { class: "muted", text: "Granting adds days on top of what the server has left. Removing ends Premium immediately." }),
      h("div", { class: "form-grid" }, field("Server id", gid), field("Clone number", clone, "Only for clone bots."), field("Days to add", days)),
      h("div", { class: "form-actions" },
        h("button", { class: "btn primary", text: "Add days", onclick: function () {
          if (!ready()) return;
          if (!/^\d{1,4}$/.test(days.value.trim()) || +days.value < 1) { toast("Enter how many days to add.", "bad"); return; }
          askConfirm({ title: "Add " + days.value.trim() + " day(s) of Premium?", body: "Server " + gid.value.trim() + (clone.value.trim() ? " on clone " + clone.value.trim() : "") + ".", word: "GRANT", confirmText: "Add days" }).then(function (c) {
            if (c === null) return;
            api("owner_premium_grant", {}, Object.assign(target(), { days: days.value.trim(), confirm: c })).then(function (r) { toast("Premium now runs until " + fmt(r.expires_at) + ".", "ok"); draw(); }).catch(fail);
          });
        } }),
        h("button", { class: "btn danger", text: "Remove Premium", onclick: function () {
          if (!ready()) return;
          askConfirm({ title: "Remove Premium now?", body: "Server " + gid.value.trim() + " loses Premium immediately.", word: "REVOKE", confirmText: "Remove", danger: true }).then(function (c) {
            if (c === null) return;
            api("owner_premium_revoke", {}, Object.assign(target(), { confirm: c })).then(function (r) { toast(r.revoked ? "Premium removed." : "No subscription found.", r.revoked ? "ok" : "bad"); draw(); }).catch(fail);
          });
        } })));
    shell("premium", h("div", null, form, out));
    draw();
  }

  function announce() {
    var title = h("input", { type: "text", placeholder: "Title", maxlength: "100", "aria-label": "Title" });
    var body = h("textarea", { placeholder: "Message", rows: "5", maxlength: "2000", "aria-label": "Message" });
    var push = h("input", { type: "checkbox", id: "own-push" });
    var out = h("div", null);
    function draw() {
      loadInto(out, "dropbox", {}, function (j) {
        out.appendChild(j.messages.length ? table(["Id", "Title", "Sent", ""], j.messages.map(function (m) { return [m.id, m.title, fmt(m.created_at), ""]; })) : h("p", { class: "muted", text: "Nothing sent yet." }));
        j.messages.forEach(function (m) {
          out.appendChild(h("button", { class: "btn sm ghost", text: "Delete " + m.id, onclick: function () {
            api("owner_announce_delete", {}, { id: m.id }).then(function () { toast("Deleted.", "ok"); draw(); }).catch(fail);
          } }));
        });
      });
    }
    shell("announce", h("div", null, h("div", { class: "card" },
      h("p", { class: "muted", text: "Posts to every dashboard admin's inbox. Ticking DM also messages server owners: that needs a step-up and typed SEND." }),
      title, body, h("label", null, push, " Also DM server owners"),
      h("button", { class: "btn", text: "Send", onclick: function () {
        var b = { title: title.value, body: body.value, kind: "info", announce: true, audience: "all", push_dm: push.checked };
        if (push.checked) { var c = typed("SEND", "This DMs server owners."); if (c === null) return; b.confirm = c; }
        api("owner_announce", {}, b).then(function (j) { title.value = ""; body.value = ""; toast("Sent (" + j.recipients + " DMs queued).", "ok"); draw(); }).catch(fail);
      } })), out));
    draw();
  }

  function feedback() {
    var box = h("div", { class: "card" }); shell("feedback", box);
    loadInto(box, "owner_feedback", {}, function (j) {
      box.appendChild(j.rows.length ? table(["When", "User", "Server", "Message"], j.rows.map(function (r) { return [fmt(r.created_at), r.user_id, r.guild_id, r.message]; })) : h("p", { class: "muted", text: "No feedback yet." }));
    });
  }

  function logs() {
    var level = h("select", { "aria-label": "Level" }, h("option", { value: "", text: "Warnings and errors" }), h("option", { value: "ERROR", text: "Errors only" }));
    var out = h("div", null);
    function draw() {
      loadInto(out, "owner_logs", { level: level.value }, function (j) {
        out.appendChild(h("p", { class: "muted", text: age(j) + " Secrets are masked by the bot before they are published." }));
        out.appendChild(j.lines.length ? table(["When", "Level", "Logger", "Message"], j.lines.map(function (l) { return [new Date(l.ts * 1000).toLocaleString(), l.level, l.logger, l.message]; })) : h("p", { class: "muted", text: "No recent warnings." }));
      });
    }
    level.onchange = draw;
    shell("logs", h("div", null, h("div", { class: "owner-bar" }, level, h("button", { class: "btn sm ghost", text: "Refresh", onclick: draw })), h("div", { class: "card" }, out)));
    draw();
  }

  function config() {
    var q = h("input", { type: "search", placeholder: "Filter by name", "aria-label": "Filter settings" }), out = h("div", null);
    function draw() {
      loadInto(out, "owner_config", { q: q.value }, function (j) {
        out.appendChild(h("p", { class: "muted", text: age(j) + " Values come from the bot worker. Secrets only show set or not set." }));
        out.appendChild(table(["Setting", "Value"], j.entries.map(function (e) { return [e.name, e.shown]; })));
      });
    }
    shell("config", h("div", null, h("div", { class: "owner-bar" }, q, h("button", { class: "btn sm", text: "Filter", onclick: draw })), h("div", { class: "card" }, out)));
    draw();
  }

  /* ---------- Phase 3 remainder: Ads, Marketplace, Bump ---------- */
  function ads() {
    var view = "ads", flt = "pending", page = 0;
    var nav = h("div", { class: "owner-bar" }), out = h("div", null);
    function tab(id, label) { return h("button", { class: "btn sm " + (view === id ? "primary" : "ghost"), text: label, onclick: function () { view = id; draw(); } }); }
    function act(action, body, done) { api(action, {}, body).then(function (r) { toast(r.message || "Done.", r.changed === false || r.removed === false ? "bad" : "ok"); done(); }).catch(fail); }
    function drawAds() {
      var bar = h("div", { class: "owner-bar" }), list = h("div", null), detail = h("div", { class: "card" });
      [["pending", "Pending"], ["live", "Live"], ["paused", "Paused"], ["rejected", "Rejected"]].forEach(function (f) {
        bar.appendChild(h("button", { class: "btn sm " + (flt === f[0] ? "primary" : "ghost"), text: f[1], onclick: function () { flt = f[0]; draw(); } }));
      });
      out.appendChild(bar); out.appendChild(list); out.appendChild(detail);
      function show(id) {
        loadInto(detail, "owner_ad", { ad_id: String(id) }, function (j) {
          var a = j.ad;
          detail.appendChild(h("h3", { text: "#" + a.id + " " + (a.company_name || "") + ": " + (a.ad_title || "") }));
          detail.appendChild(h("p", { text: a.ad_description || "" }));
          detail.appendChild(kv([["Status", a.status], ["Link (text only, do not trust)", a.target_url], ["Budget (USD)", a.budget_usd], ["Submitter", a.user_id], ["Image", a.has_image ? "yes" : "no"], ["Submitted", a.submitted_at ? fmt(a.submitted_at) : "n/a"], ["Rejected because", a.rejection_reason || ""]]));
          function btn(label, cls, fn) { detail.appendChild(h("button", { class: "btn sm " + cls, text: label, onclick: fn })); }
          if (a.status === "pending") {
            btn("Approve", "", function () { act("owner_ad_approve", { ad_id: String(a.id) }, draw); });
            btn("Reject", "ghost", function () { var r = window.prompt("Reason (the submitter sees it, 200 characters max)"); if (r === null) return; act("owner_ad_reject", { ad_id: String(a.id), reason: r }, draw); });
          } else if (a.status === "approved") btn("Deactivate", "ghost", function () { act("owner_ad_deactivate", { ad_id: String(a.id) }, draw); });
          else if (a.status === "deactivated") btn("Reactivate", "", function () { act("owner_ad_reactivate", { ad_id: String(a.id) }, draw); });
        });
      }
      loadInto(list, "owner_ads", { status: flt }, function (j) {
        var c = j.counts || {};
        list.appendChild(h("p", { class: "muted", text: "Pending " + (c.pending || 0) + " | Live " + (c.approved || 0) + " | Paused " + (c.deactivated || 0) + " | Rejected " + (c.rejected || 0) + ". Newest first, up to " + j.limit + "." }));
        if (!j.rows.length) { list.appendChild(h("p", { class: "muted", text: "No ads here." })); return; }
        j.rows.forEach(function (r) { list.appendChild(h("button", { class: "btn sm ghost", text: "#" + r.id + " " + r.company_name + ": " + r.ad_title, onclick: function () { detail.textContent = ""; show(r.id); } })); });
      });
    }
    function drawMarket() {
      loadInto(out, "owner_market", { page: page }, function (j) {
        out.appendChild(h("p", { class: "muted", text: "Active listings, newest first. Removing needs a fresh sign-in and typed REMOVE, and there is no undo." }));
        out.appendChild(j.rows.length ? table(["Title", "Service", "Price", "Seller", "Clicks"], j.rows.map(function (r) { return [r.service_title, r.service_name, r.price_usd, r.user_id, r.clicks]; })) : h("p", { class: "muted", text: "No active listings on this page." }));
        j.rows.forEach(function (r) {
          out.appendChild(h("button", { class: "btn sm ghost", text: "Remove: " + (r.service_title || r.id), onclick: function () {
            var c = typed("REMOVE", "Remove listing \"" + (r.service_title || r.id) + "\" by seller " + r.user_id + "."); if (c === null) return;
            act("owner_listing_remove", { listing_id: r.id, confirm: c }, draw);
          } }));
        });
        out.appendChild(h("button", { class: "btn sm ghost", text: "Previous", disabled: page <= 0, onclick: function () { page--; draw(); } }));
        out.appendChild(h("button", { class: "btn sm ghost", text: "Next", disabled: !j.has_more, onclick: function () { page++; draw(); } }));
      });
    }
    function draw() {
      nav.textContent = ""; out.textContent = "";
      nav.appendChild(tab("ads", "Ads")); nav.appendChild(tab("market", "Marketplace"));
      return view === "ads" ? drawAds() : drawMarket();
    }
    shell("ads", h("div", null, nav, out));
    draw();
  }

  function bump() {
    var out = h("div", { class: "card" }); shell("bump", out);
    function draw() {
      out.textContent = "";
      loadInto(out, "owner_bump", {}, function (j) {
        out.appendChild(kv([["Cooldown", j.cooldown_seconds == null ? "default" : Math.round(j.cooldown_seconds / 60) + " min"], ["Servers set up (main bot)", j.guild_total], ["Listings waiting for review", j.pending_total]]));
        var m = h("input", { type: "text", placeholder: "New cooldown (minutes)", inputmode: "numeric", "aria-label": "Cooldown in minutes" });
        out.appendChild(h("div", { class: "owner-bar" }, m, h("button", { class: "btn sm", text: "Set cooldown", onclick: function () {
          api("owner_bump_cooldown", {}, { minutes: m.value.trim() }).then(function (r) { toast(r.message, "ok"); draw(); }).catch(fail);
        } })));
        out.appendChild(h("h3", { text: "Servers" }));
        out.appendChild(j.guilds.length ? table(["Server", "Channel", "Receives bumps", "Premium"], j.guilds.map(function (g) { return [g.guild_id, g.bump_channel_id, g.receives_bumps ? "yes" : "no", g.is_premium ? "yes" : "no"]; })) : h("p", { class: "muted", text: "No servers have set up bump." }));
        out.appendChild(h("h3", { text: "Waiting for review" }));
        out.appendChild(j.pending.length ? table(["Id", "Name", "Server", "Submitted by", "Description"], j.pending.map(function (p) { return [p.id, p.name, p.guild_id, p.verified_owner_id, p.description]; })) : h("p", { class: "muted", text: "Nothing waiting." }));
        out.appendChild(h("p", { class: "muted", text: "Approving or rejecting a bot listing is done in Discord (/admin bump review): it needs the live bot." }));
      });
    }
    draw();
  }

  /* ---------- Phase 4: safety ---------- */
  function watchlist() {
    var kind = "user", days = 7, out = h("div", { class: "card" }), bar = h("div", { class: "owner-bar" });
    function draw() {
      bar.textContent = ""; out.textContent = "";
      [["user", "Users"], ["guild", "Servers"]].forEach(function (k) { bar.appendChild(h("button", { class: "btn sm " + (kind === k[0] ? "primary" : "ghost"), text: k[1], onclick: function () { kind = k[0]; draw(); } })); });
      [7, 30].forEach(function (d) { bar.appendChild(h("button", { class: "btn sm " + (days === d ? "primary" : "ghost"), text: d + " days", onclick: function () { days = d; draw(); } })); });
      loadInto(out, "owner_watchlist", { kind: kind, days: days }, function (j) {
        out.appendChild(h("p", { class: "muted", text: j.note }));
        out.appendChild(j.rows.length ? table([kind === "user" ? "User" : "Server", "Auto-mod hits", "Servers", "Last"], j.rows.map(function (r) { return [r.target_id, r.hits, r.guilds, r.last_at ? fmt(r.last_at) : ""]; })) : h("p", { class: "muted", text: "Nobody on the list for this window." }));
      });
    }
    shell("watchlist", h("div", null, bar, out));
    draw();
  }

  function reports() {
    var out = h("div", { class: "card" }); shell("reports", out);
    function draw() {
      out.textContent = "";
      loadInto(out, "owner_reports", {}, function (j) {
        var c = j.counts || {};
        out.appendChild(h("p", { class: "muted", text: "New " + (c["new"] || 0) + " | Reviewed " + (c.reviewed || 0) + " | Dismissed " + (c.dismissed || 0) + ". Showing the newest " + j.limit + " new reports. Report text is written by other users: read it, do not trust it." }));
        if (!j.rows.length) { out.appendChild(h("p", { class: "muted", text: "No new reports." })); return; }
        j.rows.forEach(function (r) {
          out.appendChild(h("div", { class: "owner-bar" }, h("strong", { text: "#" + r.id + " server " + r.guild_id }), h("span", { class: "muted", text: fmt(r.created_at) }),
            h("button", { class: "btn sm", text: "Reviewed", onclick: function () { api("owner_report_resolve", {}, { report_id: String(r.id), status: "reviewed" }).then(function () { draw(); }).catch(fail); } }),
            h("button", { class: "btn sm ghost", text: "Dismiss", onclick: function () { api("owner_report_resolve", {}, { report_id: String(r.id), status: "dismissed" }).then(function () { draw(); }).catch(fail); } })));
          out.appendChild(h("p", { text: r.reason || "(no reason given)" }));
        });
      });
    }
    draw();
  }

  function msgReports() {
    var out = h("div", { class: "card" }); shell("msgreports", out);
    function draw() {
      out.textContent = "";
      var uid = h("input", { type: "text", placeholder: "Discord id to allow messaging again", inputmode: "numeric", "aria-label": "Discord id to allow messaging again" });
      out.appendChild(h("div", { class: "owner-bar" }, uid, h("button", { class: "btn sm ghost", text: "Allow messaging again", onclick: function () {
        api("owner_msg_unban", {}, { user_id: uid.value.trim() }).then(function (r) { toast(r.message, "ok"); uid.value = ""; }).catch(fail);
      } })));
      loadInto(out, "owner_msg_reports", {}, function (j) {
        var c = j.counts || {};
        out.appendChild(h("p", { class: "muted", text: "New " + (c["new"] || 0) + " | Reviewed " + (c.reviewed || 0) + " | Dismissed " + (c.dismissed || 0) + ". Showing the newest " + j.limit + ". Message text is written by members: read it, do not trust it. The switch for all messaging is under Controls (Member messaging)." }));
        if (!j.rows.length) { out.appendChild(h("p", { class: "muted", text: "No new reports." })); return; }
        j.rows.forEach(function (r) {
          var bar = h("div", { class: "owner-bar" }, h("strong", { text: "#" + r.id }), h("span", { class: "muted", text: "reported " + r.reported_id + " by " + r.reporter_id + " \u00b7 " + fmt(r.created_at) }));
          j.actions.forEach(function (a) {
            bar.appendChild(h("button", { class: "btn sm " + (a.id === "reviewed" ? "" : "ghost"), text: a.label, onclick: function () {
              api("owner_msg_report_resolve", {}, { report_id: String(r.id), action: a.id }).then(function (x) { toast(x.message, "ok"); draw(); }).catch(fail);
            } }));
          });
          out.appendChild(bar);
          r.messages.forEach(function (m) {
            out.appendChild(h("p", { style: "white-space:pre-wrap;word-break:break-word;margin:2px 0" }, h("b", { text: (m.from === "reported" ? "Reported person: " : "Reporter: ") }), h("span", { text: m.body })));
          });
        });
      });
    }
    draw();
  }

  function statusPage() {
    var out = h("div", { class: "card" }); shell("status", out);
    function draw() {
      out.textContent = "";
      loadInto(out, "owner_status", {}, function (j) {
        out.appendChild(h("p", { class: "muted", text: j.note }));
        out.appendChild(h("p", { text: "Presence: " + (j.presences[j.presence] || j.presence) }));
        var presBar = h("div", { class: "owner-bar" }); out.appendChild(presBar);
        Object.keys(j.presences).forEach(function (k) { presBar.appendChild(h("button", { class: "btn sm " + (j.presence === k ? "primary" : "ghost"), text: j.presences[k], onclick: function () { api("owner_presence_set", {}, { presence: k }).then(function () { draw(); }).catch(fail); } })); });
        out.appendChild(h("h3", { text: "Custom statuses (" + j.entries.length + "/" + j.max_entries + ")" }));
        out.appendChild(j.entries.length ? table(["Id", "Type", "Text", ""], j.entries.map(function (e) { return [e.id, j.kinds[e.kind] || e.kind, e.text, rowBtn("Remove", function () { api("owner_status_remove", {}, { id: String(e.id) }).then(function () { draw(); }).catch(fail); })]; })) : h("p", { class: "muted", text: "None: the bot uses its built-in rotation." }));
        var kind = h("select", { "aria-label": "Status type" }, Object.keys(j.kinds).map(function (k) { return h("option", { value: k, text: j.kinds[k] }); }));
        var text = h("input", { type: "text", maxlength: String(j.max_text), placeholder: "e.g. over {servers} servers", "aria-label": "Status text" });
        out.appendChild(h("div", { class: "owner-bar" }, kind, text, h("button", { class: "btn sm", text: "Add", onclick: function () {
          api("owner_status_add", {}, { kind: kind.value, text: text.value }).then(function (r) { toast(r.message, r.added ? "ok" : "bad"); draw(); }).catch(fail);
        } })));
        out.appendChild(h("button", { class: "btn sm ghost", text: "Reset to built-in rotation", onclick: function () {
          var c = typed("RESET", "Deletes every custom status and the presence override."); if (c === null) return;
          api("owner_status_reset", {}, { confirm: c }).then(function () { draw(); }).catch(fail);
        } }));
      });
    }
    draw();
  }

  function honeypot() {
    var out = h("div", { class: "card" }); shell("honeypot", out);
    loadInto(out, "owner_honeypot", {}, function (j) {
      out.appendChild(h("p", { class: "muted", text: j.note }));
      out.appendChild(kv([["Servers configured", j.totals.configured], ["Enabled", j.totals.enabled], ["Total triggers", j.totals.triggers]]));
      out.appendChild(j.rows.length ? table(["Server", "Bot", "Enabled", "Action", "Channel", "Triggers", "Last triggered"], j.rows.map(function (r) { return [r.guild_id, r.clone_id ? "clone " + r.clone_id : "main", r.enabled ? "yes" : "no", r.action, r.channel_id, r.triggered_count, r.last_triggered_at ? fmt(r.last_triggered_at) : "never"]; })) : h("p", { class: "muted", text: "No honeypots set up." }));
    });
  }

  function scamshield() {
    var out = h("div", { class: "card" }); shell("scamshield", out);
    function draw() {
      out.textContent = "";
      loadInto(out, "owner_scamshield", {}, function (j) {
        out.appendChild(h("p", { class: "muted", text: j.note + " Staff (Manage Messages / Manage Server / Admin) are never checked. Scam images can only be added in Discord." }));
        out.appendChild(h("p", { text: j.enabled ? "ON in every server." : "OFF. Nothing is being checked." }));
        out.appendChild(h("button", { class: "btn sm " + (j.enabled ? "ghost" : "primary"), text: j.enabled ? "Turn OFF" : "Turn ON", onclick: function () {
          var b = { enabled: !j.enabled };
          if (j.enabled) { var c = typed("DISABLE", "This stops scam filtering in EVERY server."); if (c === null) return; b.confirm = c; }
          api("owner_scam_toggle", {}, b).then(function (r) { toast(r.message, "ok"); draw(); }).catch(fail);
        } }));
        out.appendChild(kv([["Words", j.counts.word], ["Domains", j.counts.domain], ["Known scam images", j.counts.image], ["Caught so far", j.hit_total], ["Rule limit", j.max_rules]]));
        var t = h("input", { type: "text", maxlength: "100", placeholder: "Word, phrase or domain", "aria-label": "New rule" });
        out.appendChild(h("div", { class: "owner-bar" }, t, h("button", { class: "btn sm", text: "Add rule", onclick: function () {
          api("owner_scam_add", {}, { text: t.value }).then(function (r) { toast(r.message, r.added ? "ok" : "bad"); draw(); }).catch(fail);
        } })));
        out.appendChild(h("h3", { text: "Rules" }));
        out.appendChild(j.rules.length ? table(["#", "Kind", "Pattern", "Note", ""], j.rules.map(function (r) { return [r.id, r.kind, r.kind === "image" ? "image " + r.pattern : r.pattern, r.note || "", rowBtn("Remove", function () { api("owner_scam_remove", {}, { id: String(r.id) }).then(function (x) { toast(x.message, x.removed ? "ok" : "bad"); draw(); }).catch(fail); })]; })) : h("p", { class: "muted", text: "No rules yet." }));
        out.appendChild(h("h3", { text: "Latest catches" }));
        out.appendChild(j.hits.length ? table(["When", "Server", "User", "Kind", "Deleted"], j.hits.map(function (x) { return [fmt(x.created_at), x.guild_id, x.user_id, x.kind, x.deleted ? "yes" : "NO"]; })) : h("p", { class: "muted", text: "None yet." }));
      });
    }
    draw();
  }

  /* ---------- Phase 5: helpers, clones, database (owner-only, step-up on the dangerous ones) ---------- */
  function helpersPage() {
    var out = h("div", { class: "card" }); shell("helpers", out);
    function draw() {
      out.textContent = "";
      loadInto(out, "owner_helpers", {}, function (j) {
        out.appendChild(h("p", { class: "muted", text: j.note }));
        var uid = h("input", { type: "text", inputmode: "numeric", placeholder: "User id", "aria-label": "Helper user id" });
        var boxes = Object.keys(j.grantable).map(function (k) {
          var cb = h("input", { type: "checkbox", value: k, id: "hp-" + k });
          return { k: k, cb: cb, el: h("label", null, cb, " " + j.grantable[k]) };
        });
        out.appendChild(h("div", { class: "owner-bar" }, uid, boxes.map(function (b) { return b.el; }), h("button", { class: "btn sm", text: "Save helper", onclick: function () {
          var sections = boxes.filter(function (b) { return b.cb.checked; }).map(function (b) { return b.k; });
          api("owner_helper_set", {}, { user_id: uid.value.trim(), sections: sections }).then(function (r) { toast(r.message, "ok"); draw(); }).catch(fail);
        } })));
        out.appendChild(h("h3", { text: "Current helpers" }));
        out.appendChild(j.rows.length ? table(["User", "Sections", "Added by", "Updated", ""], j.rows.map(function (r) { return [r.user_id, r.sections.join(", "), r.added_by, fmt(r.updated_at || r.created_at), rowBtn("Remove", function () {
          var c = typed("REMOVE", "Remove helper " + r.user_id + "."); if (c === null) return;
          api("owner_helper_remove", {}, { user_id: r.user_id, confirm: c }).then(function (x) { toast(x.message, x.removed ? "ok" : "bad"); draw(); }).catch(fail);
        })]; })) : h("p", { class: "muted", text: "No helpers." }));
      });
    }
    draw();
  }

  function buildsPage() {
    var out = h("div", { class: "card" }); shell("builds", out);
    function draw() {
      out.textContent = "";
      loadInto(out, "owner_builds", {}, function (j) {
        var s = j.summary;
        out.appendChild(h("p", { class: "muted", text: s.paid + " paid ($" + s.paid_usd + " at list price), " + s.active + " active, " + s.needs_you + " need you. Refunds are made at the payment provider; this page only flags them." }));
        out.appendChild(j.rows.length ? table(["#", "Owner", "Bot", "Status", "Functions", "Paid", "Ready by / expires", "Payment", "Needs you", ""], j.rows.map(function (r) {
          var acts = h("span", null);
          if (r.can_retry) acts.appendChild(rowBtn("Retry", function () {
            var c = typed("RETRY", "Put order #" + r.id + " back in the activation queue."); if (c === null) return;
            api("owner_build_retry", {}, { order: String(r.id), confirm: c }).then(function (x) { toast(x.message, "ok"); draw(); }).catch(fail);
          }));
          if (r.can_switch_db) {
            acts.appendChild(rowBtn("DB off", function () {
              var c = typed("DISABLE", "Switch OFF the database of order #" + r.id + ". Its bot stops working."); if (c === null) return;
              api("owner_build_db", {}, { order: String(r.id), enable: false, confirm: c }).then(function (x) { toast(x.message, "ok"); draw(); }).catch(fail);
            }));
            acts.appendChild(rowBtn("DB on", function () {
              var c = typed("ENABLE", "Switch ON the database of order #" + r.id + "."); if (c === null) return;
              api("owner_build_db", {}, { order: String(r.id), enable: true, confirm: c }).then(function (x) { toast(x.message, "ok"); draw(); }).catch(fail);
            }));
          }
          return [r.id, r.owner_user_id, r.bot_name || "", r.status + (r.last_error ? " (" + r.last_error + ")" : ""), r.functions.join(", "),
            r.paid_at ? fmt(r.paid_at) : "", (r.status === "active" || r.status === "expired") ? fmt(r.expires_at) : (r.activate_by ? fmt(r.activate_by) : ""),
            (r.provider || "") + " " + (r.provider_ref || ""), r.flags.join("; "), acts];
        })) : h("p", { class: "muted", text: "No orders yet." }));
      });
    }
    draw();
  }

  function approvalsPanel(box, t, reload) {
    if (!t) return;
    var card = h("div", { class: "card" }, h("h3", { text: "Takeover approvals" }),
      h("p", { class: "muted", text: "Every switch is off until you turn it on, and each one is tied to the clone proposed right now. Changing the proposal switches them all off. Switching one on records your permission only; later phases do the work." }));
    if (t.paused) card.appendChild(h("p", { class: "notice", text: "All approved operations are PAUSED." }));
    function act(body, okMsg) { api(body.action, {}, body).then(function (r) { toast(r.message || okMsg, "ok"); reload(); }).catch(fail); }
    t.items.forEach(function (it) {
      card.appendChild(h("div", { class: "owner-bar" },
        h("div", null, h("strong", { text: it.title }), h("p", { class: "muted", text: it.effect }),
          it.enabled ? h("p", { class: "muted", text: "Approved for clone #" + it.for_clone + (it.approved_at ? " on " + fmt(it.approved_at) : "") + (it.active ? "" : " (not active right now)") }) : null),
        it.enabled
          ? h("button", { class: "btn sm ghost", text: "Withdraw", onclick: function () { act({ action: "owner_clone_approval_set", key: it.key, enable: false }); } })
          : h("button", { class: "btn sm", text: "Approve", disabled: t.selected == null, onclick: function () {
              typedTakeover("APPROVE", it.title + ". " + it.effect + " This applies only to clone #" + t.selected + ".").then(function (c) {
                if (c !== null) act({ action: "owner_clone_approval_set", key: it.key, enable: true, confirm: c });
              });
            } })));
    });
    card.appendChild(h("div", { class: "owner-bar" },
      h("button", { class: "btn sm ghost", text: t.paused ? "Resume approved operations" : "Pause all operations", onclick: function () { act({ action: "owner_clone_takeover_pause", paused: !t.paused }); } }),
      h("button", { class: "btn sm ghost", text: "Cancel pending operations", onclick: function () { act({ action: "owner_clone_pending_cancel" }); } }),
      h("button", { class: "btn sm ghost", text: "Revoke all authorization", onclick: function () {
        act({ action: "owner_clone_approvals_revoke" });
      } })));
    box.appendChild(card);
  }

  var transferMonitorReload = function () {};

  function backupsPanel(box) {
    var card = h("section", { class: "card clone-section" }); box.appendChild(card);
    function draw() {
      loadInto(card, "owner_clone_backups", {}, function (j) {
        card.textContent = "";
        var days = h("input", { type: "number", min: String(j.min_days), max: String(j.max_days), value: String(j.retention_days), "aria-label": "Retention days" });
        function send(action, word, text, body) {
          typedTakeover(word, text).then(function (c) {
            if (c === null) return; body.confirm = c;
            api(action, {}, body).then(function (r) { toast(r.message, "ok"); draw(); }).catch(fail);
          });
        }
        card.appendChild(h("h3", { text: "Transfer backups" }));
        card.appendChild(h("p", { class: "muted", text: "Nothing is deleted automatically. Purging removes only expired backups of verified or rolled-back transfers; those can then no longer be rolled back." }));
        card.appendChild(h("div", { class: "owner-bar" }, days,
          h("button", { class: "btn sm ghost", text: "Save retention days", onclick: function () { send("owner_clone_backup_retention", "RETENTION", "Keep backups for " + days.value + " days.", { days: days.value }); } }),
          h("button", { class: "btn sm danger ghost", text: "Purge expired backups", onclick: function () { send("owner_clone_backup_purge", "PURGE", "Permanently delete expired backups.", {}); } })));
        card.appendChild(table(["Server", "Clones", "Rows", "Expires", "Purgeable"], j.runs.map(function (r) {
          return [r.guild_id, "#" + r.from_clone + " to #" + r.to_clone, String(r.rows), fmt(r.expires_at), r.purgeable ? "Yes" : "No"];
        })));
      });
    }
    draw();
  }

  function watchProgress(card, s) {
    var line = h("p", { class: "muted", role: "status", text: "Starting transfer..." }), timer = null, over = false;
    card.appendChild(line);
    function poll() {
      api("owner_clone_progress", { guild: s.guild_id, old: String(s.from_clone) }).then(function (p) {
        if (p.known && !over) line.textContent = "Transferring: " + p.done + " of " + p.total + " tables (" + p.percent + "%)" + (p.table ? ", " + p.table : "");
      }).catch(function () {}).then(function () { if (!over) timer = setTimeout(poll, 1500); });
    }
    timer = setTimeout(poll, 700);
    return function () { over = true; clearTimeout(timer); line.remove(); };
  }

  function showResults(card, s) {
    api("owner_clone_results", { guild: s.guild_id, old: String(s.from_clone) }).then(function (j) {
      var old = card.querySelector(".clone-results"); if (old) old.remove();
      card.appendChild(h("div", { class: "clone-results", style: "overflow-x:auto" },
        j.tables.length ? table(["Table", "Backed up", "Moved", "Skipped", "Result"], j.tables.map(function (t) {
          return [t.table, t.backed_up == null ? "Unavailable" : String(t.backed_up), String(t.moved), String(t.skipped), t.error ? t.status + " (" + t.error + ")" : t.status];
        })) : h("p", { class: "muted", text: "No per-table results recorded for this server." })));
    }).catch(fail);
  }

  function mainBotPanel(box) {
    var card = h("div", { class: "card" }, h("h3", { text: "Main bot authorization" }));
    box.appendChild(card);
    function draw() {
      loadInto(card, "owner_main_bot_status", {}, function (j) {
        card.textContent = ""; card.appendChild(h("h3", { text: "Main bot authorization" }));
        card.appendChild(h("p", { class: "muted", text: "PRIME BOT is refused by every clone control. This only records a separate " + j.minutes + "-minute authorization; no clone control accepts it." }));
        card.appendChild(j.active ? h("p", { class: "notice", text: "Authorized until " + fmt(j.expires_at) + "." }) : h("p", { class: "muted", text: "Not authorized." }));
        card.appendChild(j.active
          ? h("button", { class: "btn sm ghost", text: "Remove authorization", onclick: function () { api("owner_main_bot_revoke", {}, {}).then(function (r) { toast(r.message, "ok"); draw(); }).catch(fail); } })
          : h("button", { class: "btn sm", text: "Authorize main-bot operation", onclick: function () {
              typedTakeover("MAIN BOT", "Authorize a main-bot operation for " + j.minutes + " minutes.").then(function (c) {
                if (c === null) return;
                typedTakeover("THE MAIN BOT IS LIVE", "Second acknowledgement: this concerns the live main bot.").then(function (a) {
                  if (a === null) return;
                  api("owner_main_bot_authorize", {}, { confirm: c, acknowledge: a }).then(function (r) { toast(r.message, "ok"); draw(); }).catch(fail);
                });
              });
            } }));
      });
    }
    draw();
  }

  function transferMonitor(box) {
    var card = h("section", { class: "card clone-section clone-transfers" });
    var head = h("div", { class: "clone-section-head" },
      h("div", null, h("span", { class: "clone-eyebrow", text: "OPERATIONS" }), h("h3", { text: "Transfer activity" }),
        h("p", { class: "muted", text: "Review each server move, verify its result and take an explicitly approved next step." })),
      h("button", { class: "btn sm ghost", text: "Refresh", onclick: function () { transferMonitorReload(); } }));
    card.appendChild(head); box.appendChild(card);
    transferMonitorReload = function () { transferMonitor(card.parentNode ? (function () { var n = card.parentNode; n.removeChild(card); return n; })() : box); };
    var na = "Unavailable", v = function (x) { return x == null ? na : String(x); };
    loadInto(card, "owner_clone_transfer_monitor", {}, function (j) {
      card.textContent = ""; card.appendChild(head);
      if (!j.servers.length) {
        card.appendChild(h("div", { class: "clone-empty" }, h("span", { class: "clone-empty-icon", text: "↗" }),
          h("strong", { text: "No transfer activity yet" }), h("p", { class: "muted", text: "Server transfers will appear here after you approve and start one." })));
        return;
      }
      var summary = h("div", { class: "clone-mini-stats" });
      var verified = j.servers.filter(function (s) { return !!s.verified; }).length;
      var failed = j.servers.filter(function (s) { return Number(s.records_failed || 0) > 0 || Object.keys(s.failed_tables || {}).length > 0; }).length;
      [[j.servers.length,"Servers tracked"],[verified,"Verified"],[failed,"Need attention"]].forEach(function (x) {
        summary.appendChild(h("div", { class: "clone-mini-stat" }, h("b", { text: String(x[0]) }), h("span", { text: x[1] })));
      });
      card.appendChild(summary);
      var grid = h("div", { class: "clone-transfer-list" }); card.appendChild(grid);
      j.servers.forEach(function (s) {
        function go(act, word, label, extra) {
          return h("button", { class: "btn sm " + (act === "owner_clone_server_rollback" ? "ghost" : ""), text: label, onclick: function () {
            (word ? typedTakeover(word, label + " for server " + s.guild_id + " (clone #" + s.from_clone + "). " + (extra || "")) : Promise.resolve("")).then(function (c) {
              if (c === null) return;
              var b = { guild: s.guild_id, old: String(s.from_clone) }; if (word) b.confirm = c;
              if (act === "owner_clone_server_hold") b.hold = !s.held;
                var stop = act === "owner_clone_server_transfer" ? watchProgress(acts.parentNode, s) : function () {};
              api(act, {}, b).then(function (r) { stop(); toast(r.message || "Done.", "ok"); transferMonitorReload(); }).catch(function (e) { stop(); fail(e); });
            });
          } });
        }
        var acts = h("div", { class: "clone-actions" });
        if (!s.held && (s.status === "waiting" || s.status === "approved" || s.retry_available) && j.approved) acts.appendChild(go("owner_clone_server_transfer", "TRANSFER", s.retry_available ? "Retry transfer" : "Start transfer", "A backup is taken first."));
        if (s.status === "waiting" || s.status === "approved" || s.held) acts.appendChild(go("owner_clone_server_hold", "", s.held ? "Resume" : "Hold"));
        if (s.rollback_available) acts.appendChild(go("owner_clone_server_rollback", "ROLLBACK", "Roll back", "Only unchanged rows are restored."));
        if (s.verified && !s.departed && !s.departure_ready) acts.appendChild(go("owner_clone_server_departure", "DEPART", "Mark ready to leave", "The clone re-checks all conditions before leaving."));
        if (s.status === "rolled_back" && !s.departed) acts.appendChild(h("button", { class: "btn sm ghost", text: "Recover changed rows", onclick: function () {
          var b = { guild: s.guild_id, old: String(s.from_clone) };
          api("owner_clone_recover_preview", {}, b).then(function (p) {
            return typedTakeover("RECOVER", p.message + " Rows keep their current values.").then(function (c) {
              if (c === null) return;
              b.confirm = c;
              return api("owner_clone_recover", {}, b).then(function (r) { toast(r.message, "ok"); transferMonitorReload(); });
            });
          }).catch(fail);
        } }));
        if (s.departed) acts.appendChild(go("owner_clone_server_rejoin", "REJOIN", "Confirm rejoin", "Invite the old clone back in Discord first. No data is moved."));
        acts.appendChild(h("button", { class: "btn sm ghost", text: "Table results", onclick: function () { showResults(acts.parentNode, s); } }));
        var bad = Object.keys(s.failed_tables || {}).concat(Object.keys(s.skipped_tables || {}));
        var statusTone = s.verified ? "ok" : (s.records_failed || bad.length ? "bad" : "warn");
        var metrics = [
          ["Tables",v(s.tables_discovered)],["Records found",v(s.records_identified)],
          ["Moved",v(s.records_transferred)],["Skipped",v(s.records_skipped)],["Failed",v(s.records_failed)]
        ];
        var meter = h("div", { class: "clone-progress" },
          h("div", { class: "clone-progress-label" }, h("span", { text: "Transfer progress" }), h("b", { text: s.progress == null ? "Unavailable" : s.progress + "%" })),
          h("div", { class: "clone-progress-track" }, h("span", { style: "width:" + (s.progress == null ? 0 : Math.max(0,Math.min(100,Number(s.progress)))) + "%" })));
        var item = h("article", { class: "clone-transfer-card" },
          h("div", { class: "clone-transfer-head" },
            h("div", null, h("strong", { text: s.guild_name || "Unnamed server" }), h("small", { text: "Server ID " + s.guild_id })),
            pill(s.status_label || s.status, statusTone)),
          h("div", { class: "clone-route" }, h("span", null, h("small", { text: "SOURCE" }), h("b", { text: "Clone #" + s.from_clone })),
            h("span", { class: "clone-route-line" }), h("span", null, h("small", { text: "REPLACEMENT" }), h("b", { text: "Clone #" + s.to_clone }))),
          meter,
          h("div", { class: "clone-transfer-metrics" }, metrics.map(function (m) { return h("div", null, h("span", { text: m[0] }), h("b", { text: m[1] })); })),
          h("div", { class: "clone-transfer-foot" }, h("span", { text: s.verified ? "Verification passed" : "Not yet verified" }),
            h("span", { text: s.departed ? "Old clone departed" : s.departure_ready ? "Ready to leave" : s.finished_at ? "Updated " + fmt(s.finished_at) : "Awaiting action" })),
          bad.length ? h("p", { class: "clone-warning", text: "Review required: " + bad.join(", ") }) : null,
          acts);
        grid.appendChild(item);
      });
      if (j.events.length) {
        var recent = h("details", { class: "clone-recent-events" }, h("summary", { text: "Recent transfer events (" + j.events.length + ")" }));
        recent.appendChild(table(["When","Event","By"], j.events.map(function (e) { return [fmt(e.at), e.kind + (e.detail && e.detail.guild_id ? " · server " + e.detail.guild_id : ""), v(e.actor)]; })));
        card.appendChild(recent);
      }
    });
  }

    function timelinePanel(box) {
    var card = h("section", { class: "card clone-section clone-timeline" }, h("div", { class: "clone-section-head" },
      h("div", null, h("span", { class: "clone-eyebrow", text: "ACCOUNTABILITY" }), h("h3", { text: "Activity history" }),
        h("p", { class: "muted", text: "A trace of approvals and actions taken in clone management." }))));
    var kind = h("select", { "aria-label": "Filter by event" }), term = h("input", { type: "search", placeholder: "Find a clone or server ID", "aria-label": "Filter timeline" });
    var body = h("div", { class: "clone-event-list" });
    card.appendChild(h("div", { class: "clone-filterbar" }, kind, term)); card.appendChild(body); box.appendChild(card);
    function draw() {
      var t = term.value.trim(), k = kind.value;
      var rows = data.events.filter(function (e) {
        var d = e.detail || {};
        return (!k || e.kind === k) && (!t || [d.clone_id,d.from,d.to,d.guild_id].join(" ").indexOf(t) >= 0);
      });
      body.textContent = "";
      if (!rows.length) { body.appendChild(h("p", { class: "muted", text: "No events match these filters." })); return; }
      rows.forEach(function (e) {
        body.appendChild(h("article", { class: "clone-event" },
          h("span", { class: "clone-event-dot" }),
          h("div", null, h("strong", { text: e.text || e.kind }), h("p", { class: "muted", text: "By " + (e.actor == null ? "Unavailable" : e.actor) })),
          h("time", { text: fmt(e.at) })));
      });
    }
    var data = null;
    loadInto(body, "owner_clone_timeline", {}, function (j) {
      data = j; kind.appendChild(h("option", { value: "", text: "All activity" }));
      Object.keys(j.kinds).forEach(function (key) { kind.appendChild(h("option", { value: key, text: j.kinds[key] })); });
      term.oninput = kind.onchange = draw; draw();
    });
  }

    function cloneOverview(box, registry) {
    var na = "Unavailable";
    box.classList.add("clone-center");
    var q = h("input", { type: "search", placeholder: "Search by bot name, clone number or ID", "aria-label": "Search clones" });
    function pick(label, opts) { return h("select", { "aria-label": label }, opts.map(function (o) { return h("option", { value: o[0], text: o[1] }); })); }
    var filt = pick("Filter clones by status", [["","All statuses"],["online","Online"],["offline","Offline"],["stopped","Stopped"]]);
    var sort = pick("Sort clones", [["clone_id","Clone number"],["servers","Most servers"],["members","Most members"],["last_heartbeat","Latest heartbeat"]]);
    var list = h("div", { class: "clone-grid" }), top = h("div", { class: "clone-overview-content" }), data = null;
    var tools = h("div", { class: "clone-toolbar" }, h("div", { class: "clone-search" }, icon("search"), q), filt, sort);
    var tab = "clones";
    box.appendChild(top);
    function choose(id) {
      api("owner_clone_replacement_set", {}, { clone: id }).then(function (r) { toast(r.message, "ok"); load(); }).catch(fail);
    }
    function render() {
      var t = q.value.trim().toLowerCase(), k = sort.value;
      var cards = data.cards.filter(function (c) {
        return (!filt.value || c.state === filt.value) && (!t || [c.clone_id,c.bot_username,c.bot_user_id,c.application_id].join(" ").toLowerCase().indexOf(t) >= 0);
      }).sort(function (a,b) {
        if (k === "clone_id") return a.clone_id - b.clone_id;
        var x = a[k] == null ? "" : a[k], y = b[k] == null ? "" : b[k];
        return x < y ? 1 : x > y ? -1 : 0;
      });
      list.textContent = "";
      cards.forEach(function (c) {
        var val = function (v) { return v == null ? na : String(v); };
        var stateTone = c.state === "online" ? "ok" : c.state === "offline" ? "bad" : "warn";
        var isSelected = c.role === "Proposed Replacement";
        var stats = h("div", { class: "clone-card-stats" },
          [["Servers",val(c.servers)],["Members",val(c.members)],["Heartbeat",c.last_heartbeat ? fmt(c.last_heartbeat) : "Never"]].map(function (x) {
            return h("div", null, h("span", { text: x[0] }), h("b", { text: x[1] }));
          }));
        var details = h("details", { class: "clone-card-details" }, h("summary", { text: "Technical details" }),
          h("dl", null, h("dt", { text: "Bot user ID" }), h("dd", { text: val(c.bot_user_id) }),
            h("dt", { text: "Application ID" }), h("dd", { text: val(c.application_id) }),
            h("dt", { text: "Role" }), h("dd", { text: c.role || "Clone" })));
        var actions = h("div", { class: "clone-card-actions" });
        if (c.role === "Retired") actions.appendChild(h("button", { class: "btn sm ghost", text: "Unretire", onclick: function () {
          typedTakeover("UNRETIRE", "Make clone #" + c.clone_id + " active again. All takeover approvals are switched off.").then(function (w) {
            if (w === null) return;
            api("owner_clone_unretire", {}, { clone: String(c.clone_id), confirm: w }).then(function (r) { toast(r.message, "ok"); load(); }).catch(fail);
          });
        } }));
        if (isSelected) actions.appendChild(h("button", { class: "btn sm ghost", text: "Clear replacement", onclick: function () { choose(""); } }));
        else if (c.eligible && c.role !== "Retired") actions.appendChild(h("button", { class: "btn sm", text: "Set as replacement", onclick: function () { choose(String(c.clone_id)); } }));
        if (c.eligible && !isSelected && c.role !== "Retired" && data.selection) actions.appendChild(h("button", { class: "btn sm danger ghost", text: "Retire clone", onclick: function () {
          typedTakeover("RETIRE", "Final retirement of clone #" + c.clone_id + ". It is stopped for good. It is refused unless it is in no server, every transfer is verified and the replacement is online. Data and the clone record are kept.").then(function (cf) {
            if (cf === null) return;
            api("owner_clone_retire", {}, { clone: String(c.clone_id), confirm: cf }).then(function (r) { toast(r.message, "ok"); load(); }).catch(fail);
          });
        } }));
        list.appendChild(h("article", { class: "clone-card" },
          h("div", { class: "clone-card-head" },
            h("img", { class: "clone-avatar", src: c.avatar_url, alt: "", loading: "lazy", width: "56", height: "56" }),
            h("div", { class: "clone-identity" }, h("span", { class: "clone-number", text: "CLONE " + c.clone_id }),
              h("h3", { text: c.bot_username || "Unnamed bot" }), h("span", { class: "clone-role", text: c.role || "Registered clone" })),
            pill(c.state || "unknown", stateTone)),
          isSelected ? h("div", { class: "clone-selected" }, icon("check-circle"), h("span", { text: "Current proposed replacement" })) : null,
          stats,
          c.warnings && c.warnings.length ? h("div", { class: "clone-card-warnings" }, c.warnings.map(function (w) { return h("p", { text: w }); })) : null,
          details, actions));
      });
      if (!cards.length) list.appendChild(h("div", { class: "clone-empty" }, h("strong", { text: "No clones found" }), h("p", { class: "muted", text: "Try changing the search or status filter." })));
    }
    function load() {
      loadInto(top, "owner_clone_overview", {}, function (j) {
        data = j; top.textContent = "";
        var cards = j.cards || [], online = cards.filter(function (c) { return c.state === "online"; }).length;
        var offline = cards.filter(function (c) { return c.state === "offline"; }).length;
        var selected = j.selection ? "Clone #" + j.selection.clone_id : "None selected";
        top.appendChild(h("div", { class: "clone-hero" },
          h("div", { class: "clone-hero-copy" }, h("span", { class: "clone-eyebrow", text: "INFRASTRUCTURE CONTROL" }),
            h("h2", { text: "Clone management" }),
            h("p", { text: "Monitor every bot instance, choose a replacement and control each migration step from one place." })),
          h("div", { class: "clone-hero-state" }, h("span", { text: "MAIN BOT" }), h("b", { text: "PRIME BOT" }), pill("Protected","ok"))));
        var stats = h("div", { class: "clone-summary" });
        [[cards.length,"Registered clones"],[online,"Online"],[offline,"Offline"],[selected,"Proposed replacement"]].forEach(function (x) {
          stats.appendChild(h("div", { class: "clone-summary-card" }, h("span", { text: x[1] }), h("b", { text: String(x[0]) })));
        });
        top.appendChild(stats);
        top.appendChild(h("div", { class: "clone-safety-note" }, icon("shield-check"),
          h("p", { text: "No action happens just because a clone is selected. Selection is preparation only. Transfers, redirects, departures and retirement remain separately controlled by your explicit approvals." })));
        if (j.selection) top.appendChild(h("div", { class: "clone-selected-banner" },
          h("div", null, h("span", { class: "clone-eyebrow", text: "CURRENT PROPOSAL" }), h("strong", { text: "Clone #" + j.selection.clone_id + " is the proposed replacement." })),
          h("button", { class: "btn sm ghost", text: "Clear proposal", onclick: function () { choose(""); } })));
        var bar = h("div", { class: "clone-tabs", role: "group", "aria-label": "Clone management sections" }), panes = {}, buttons = {};
        function show(id) {
          tab = id;
          Object.keys(panes).forEach(function (k) { panes[k].hidden = k !== id; buttons[k].setAttribute("aria-pressed", String(k === id)); });
        }
        top.appendChild(bar);
        [["clones","Clones"],["transfers","Transfers"],["approvals","Approvals"],["register","Add or relink"],["history","History"]].forEach(function (x) {
          buttons[x[0]] = h("button", { type: "button", class: "clone-tab", text: x[1], onclick: function () { show(x[0]); } });
          panes[x[0]] = h("div", { class: "clone-pane" });
          bar.appendChild(buttons[x[0]]); top.appendChild(panes[x[0]]);
        });
        var src = h("select", { "aria-label": "Which clones move" }, [h("option", { value: "", text: "All clones" })].concat(cards.map(function (c) {
          return h("option", { value: String(c.clone_id), text: "Only clone #" + c.clone_id + " " + (c.bot_username || "") });
        })));
        src.value = j.takeover && j.takeover.source != null ? String(j.takeover.source) : "";
        src.onchange = function () { api("owner_clone_source_set", {}, { clone: src.value }).then(function (r) { toast(r.message, "ok"); load(); }).catch(function (e) { fail(e); load(); }); };
        panes.clones.appendChild(field("Which clones move to the replacement", src));
        panes.clones.appendChild(tools); panes.clones.appendChild(list);
        var moves = h("div"); panes.transfers.appendChild(moves);
        transferMonitor(moves);
        backupsPanel(panes.transfers);
        approvalsPanel(panes.approvals, j.takeover, load);
        mainBotPanel(panes.approvals);
        panes.register.appendChild(registry);
        timelinePanel(panes.history);
        show(tab);
        if (j.approved_transfers == null) top.appendChild(h("p", { class: "notice", text: "Existing transfer approvals are unavailable." }));
        else if (j.approved_transfers.length) top.appendChild(h("p", { class: "notice", text: "Legacy Discord approvals exist: " +
          j.approved_transfers.map(function (a) { return "clone #" + a.from_clone + " to #" + a.to_clone; }).join(", ") + ". Review and revoke these using /admin clonedata status." }));
        render();
      });
    }
    q.oninput = filt.onchange = sort.onchange = function () { if (data) render(); };
    load();
  }

    function clonesPage() {
    var out = h("div", { class: "card clone-registry" }); shell("clones", out);
    var over = h("div", { class: "card clone-management-panel" }); out.parentNode.insertBefore(over, out); cloneOverview(over, out);
    function tokenInput(label) { return h("input", { type: "password", autocomplete: "off", spellcheck: "false", placeholder: label, "aria-label": label }); }
    function done(r, what) { toast(what + " " + (r.bot_username || "") + ". " + r.note, "ok"); }
    function draw() {
      out.textContent = "";
      loadInto(out, "owner_clones", {}, function (j) {
        var intro = h("div", { class: "clone-section-head" },
          h("div", null, h("span", { class: "clone-eyebrow", text: "BOT REGISTRY" }), h("h3", { text: "Register and maintain clones" }),
            h("p", { class: "muted", text: "Add a new bot instance or safely relink an existing clone. Credentials are never displayed again." })));
        out.appendChild(intro);
        out.appendChild(h("div", { class: "clone-safety-note" }, icon("lock"),
          h("p", { text: "Bot tokens are sent once and stored encrypted. Every sensitive action requires a fresh sign-in from the Security page. " + j.stop_note })));
        var registerToken = tokenInput("Paste the new clone bot token");
        var register = h("section", { class: "clone-registry-action" },
          h("div", null, h("span", { class: "clone-eyebrow", text: "ADD INSTANCE" }), h("h4", { text: "Register a clone" }), h("p", { class: "muted", text: "Connect a new bot token to your owner account." })),
          h("div", { class: "clone-registry-form" }, registerToken, h("button", { class: "btn sm", text: "Register clone", onclick: function () {
            var c = typed("REGISTER", "Register a new clone for your account."); if (c === null) return;
            var t = registerToken.value; registerToken.value = "";
            api("owner_clone_register", {}, { token: t, confirm: c }).then(function (r) { done(r, "Registered"); draw(); }).catch(fail);
          } })));
        var rid = h("input", { type: "text", inputmode: "numeric", placeholder: "Clone number", "aria-label": "Clone number to relink" });
        var rtok = tokenInput("Paste replacement bot token");
        var relink = h("section", { class: "clone-registry-action" },
          h("div", null, h("span", { class: "clone-eyebrow", text: "UPDATE CREDENTIALS" }), h("h4", { text: "Relink an existing clone" }), h("p", { class: "muted", text: "Replace its bot token without changing its stored data." })),
          h("div", { class: "clone-registry-form" }, rid, rtok, h("button", { class: "btn sm ghost", text: "Relink clone", onclick: function () {
            var c = typed("RELINK", "Point clone " + rid.value + " at a new bot token. Its data stays."); if (c === null) return;
            var t = rtok.value; rtok.value = "";
            api("owner_clone_relink", {}, { clone: rid.value.trim(), token: t, confirm: c }).then(function (r) { done(r, "Relinked to"); draw(); }).catch(fail);
          } })));
        out.appendChild(h("div", { class: "clone-registry-grid" }, register, relink));
        out.appendChild(h("div", { class: "clone-section-head clone-registry-list-head" },
          h("div", null, h("span", { class: "clone-eyebrow", text: "REGISTERED INSTANCES" }), h("h3", { text: "All registered clones" }),
            h("p", { class: "muted", text: "Stopping a clone interrupts its service. The record and stored data are retained." }))));
        if (!j.rows.length) { out.appendChild(h("p", { class: "muted", text: "No clones registered yet." })); return; }
        var rows = h("div", { class: "clone-registry-list" }); out.appendChild(rows);
        j.rows.forEach(function (r) {
          var action = r.status !== "active" ? h("span", { class: "muted", text: "Not running" }) : rowBtn("Stop clone", function () {
            var c = typed("STOP", "Stop clone #" + r.clone_id + " (" + (r.bot_username || "unnamed") + "). Its servers lose the bot until it is relinked.");
            if (c === null) return;
            api("owner_clone_stop", {}, { clone: String(r.clone_id), confirm: c }).then(function (x) { toast(x.message, "ok"); draw(); }).catch(fail);
          });
          rows.appendChild(h("article", { class: "clone-registry-row" },
            h("div", null, h("strong", { text: "Clone #" + r.clone_id + " · " + (r.bot_username || "Unnamed bot") }),
              h("small", { text: "Owner " + r.owner_id + " · Added " + fmt(r.created_at) })),
            h("div", null, pill(r.status, r.status === "active" ? "ok" : "warn"), h("small", { text: "Heartbeat " + (r.last_heartbeat ? fmt(r.last_heartbeat) : "never") })),
            action));
        });
      });
    }
    draw();
  }

    function databasePage() {
    var out = h("div", { class: "card" }); shell("database", out);
    function draw() {
      out.textContent = "";
      loadInto(out, "owner_database", {}, function (j) {
        out.appendChild(h("p", { class: "muted", text: "Read-only counts plus one named cleanup. There is no way to run your own SQL here." }));
        out.appendChild(table(["Table", "Rows"], j.counts.map(function (c) { return [c.table, c.rows == null ? "n/a" : (c.approx ? "~" : "") + c.rows]; })));
        out.appendChild(h("p", { text: j.stale_payments + " checkout(s) pending for more than " + j.stale_hours + " hours." }));
        out.appendChild(h("button", { class: "btn sm", text: "Mark stale checkouts expired", disabled: !j.stale_payments, onclick: function () {
          var c = typed("CLEANUP", "Mark " + j.stale_payments + " abandoned checkout(s) as expired. Rows are kept."); if (c === null) return;
          api("owner_db_cleanup_stale", {}, { confirm: c }).then(function (r) { toast(r.message, "ok"); draw(); }).catch(fail);
        } }));
      });
    }
    draw();
  }

  /* ---------- Visitors (owner only: names and ids of people who used the dashboard) ---------- */
  var PLAN_LABEL = { card_plan: "Card plan", dev_monthly: "Developer", dev_yearly: "Developer", anime_plus: "Anime upgrade" };
  function visitorsPage() {
    var out = h("div", null), days = 14; shell("visitors", out);
    function draw() {
      out.textContent = "";
      var box = h("div", { class: "card" }); out.appendChild(box);
      loadInto(box, "owner_visitors", { days: days }, function (j) {
        function stat(v, l) { return h("div", { class: "card stat" }, h("b", { text: String(v) }), h("span", { text: l })); }
        box.appendChild(h("div", { class: "owner-bar" },
          h("small", { class: "muted", text: "Day = " + j.timezone + " (" + j.as_of_day + "). A visit counts when someone uses the dashboard while signed in." }),
          [7, 14, 30].map(function (n) { return h("button", { class: "btn sm " + (n === days ? "" : "ghost"), text: n + " days", onclick: function () { days = n; draw(); } }); }),
          h("button", { class: "btn sm ghost", text: "Refresh", onclick: draw })));
        box.appendChild(h("div", { class: "stats" },
          stat(j.today_count, "Visitors today"), stat(j.yesterday, "Yesterday"), stat(j.unique_7d, "Unique, 7 days"), stat(j.unique_30d, "Unique, 30 days"),
          stat(j.new_today, "New sign-ups today"), stat(j.new_7d, "New sign-ups, 7 days"), stat(j.returning_today, "Returning today"),
          stat(j.total_users, "Everyone who signed in"), stat(j.paying, "People on a plan")));
        box.appendChild(barChart(j.series.map(function (r) { return dayLabel(r.day); }),
          [{ name: "Visitors", cls: "a", values: j.series.map(function (r) { return r.visitors; }) }], { title: "Unique visitors per day" }));
        box.appendChild(h("h3", { text: "Today" }));
        if (!j.visitors.length) { box.appendChild(h("p", { class: "muted", text: "Nobody has opened the dashboard yet today." })); return; }
        box.appendChild(table(["Name", "User ID", "First active", "Last active", "Checks", "Tags"], j.visitors.map(function (v) {
          var tags = [];
          if (v.new_today) tags.push("New today"); else if (v.returning) tags.push("Returning");
          (v.plans || []).forEach(function (p) { tags.push(PLAN_LABEL[p] || p); });
          return [v.name || "Unknown", v.user_id, fmt(v.first_at), fmt(v.last_at), v.touches, tags.join(", ")];
        })));
        box.appendChild(h("p", { class: "muted", text: "Checks is how many times they were recorded (at most one about every 10 minutes), so it roughly shows how long they stayed. Rows are kept 90 days." }));
      });
    }
    draw();
  }

  window.DashOwner = {
    render: function (sub) {
      var page = PAGES.filter(function (p) { return p.id === (sub || "") && allowed(p); })[0];
      if (!page) { location.hash = "#/owner"; return; }
      ({ "": overview, health: health, servers: servers, users: users, payments: payments, audit: audit, security: security,
        controls: controls, blacklist: blacklist, premium: premium, announce: announce, feedback: feedback, logs: logs, config: config,
        ads: ads, bump: bump, watchlist: watchlist, reports: reports, msgreports: msgReports, status: statusPage, honeypot: honeypot, scamshield: scamshield,
        helpers: helpersPage, visitors: visitorsPage, clones: clonesPage, builds: buildsPage, database: databasePage })[page.id]();
    }
  };
})();
