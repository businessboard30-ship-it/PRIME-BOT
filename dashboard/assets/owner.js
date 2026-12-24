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
    { id: "recovery", label: "Recovery", icon: "db", group: "Monitor", need: "servers", desc: "What came back from Discord after the database reset." },
    { id: "users", label: "Users", icon: "users", group: "Monitor", need: "inspect", desc: "Look up one person by their Discord id." },
    { id: "logs", label: "Logs", icon: "scroll", group: "Monitor", need: "logs", desc: "Recent warnings and errors, with secrets hidden." },
    { id: "payments", label: "Payments", icon: "coins", group: "Money", need: "money", desc: "Look up, reverse and review payments, coupons and failures." },
    { id: "premium", label: "Premium", icon: "star", group: "Money", need: "premium", desc: "Give, extend or remove a server's premium." },
    { id: "controls", label: "Kill switches", icon: "sliders", group: "Controls", need: "controls", desc: "Turn features off for everyone, or put the bot in maintenance." },
    { id: "blacklist", label: "Blacklist", icon: "gavel", group: "Controls", need: "blacklist", desc: "Block a user or a whole server." },
    { id: "announce", label: "Announcements", icon: "mega", group: "Controls", need: "broadcast", desc: "Broadcast to users or admins through your bots, or post to the Drop box." },
    { id: "feedback", label: "Feedback", icon: "mail", group: "Controls", need: "feedback", desc: "What people are telling you." },
    { id: "watchlist", label: "Abuse watchlist", icon: "siren", group: "Safety", need: "watchlist", desc: "Users and servers that keep getting reported." },
    { id: "reports", label: "Report queue", icon: "flag", group: "Safety", need: "reports", desc: "Reports waiting for a decision." },
    { id: "msgreports", label: "Message reports", icon: "flag", group: "Safety", need: "msgreports", desc: "Reports from member messaging, with the last messages." },
    { id: "scamshield", label: "Scam Shield", icon: "shield-check", group: "Safety", need: "scamshield", desc: "Words and links deleted in every server." },
    { id: "honeypot", label: "Honeypots", icon: "bug", group: "Safety", need: "honeypot", desc: "Trap channels set up across servers." },
    { id: "status", label: "Bot status", icon: "wave", group: "Safety", need: "status", desc: "What the bot shows as its status." },
    { id: "ads", label: "Ads & Marketplace", icon: "trophy", group: "Growth", need: "ads", desc: "Approve ads and manage marketplace listings." },
    { id: "bump", label: "Bump network", icon: "link", group: "Growth", need: "bump", desc: "The bump network and its cooldown." },
    { id: "support", label: "Customer Support", icon: "users", group: "Owner only", need: "access", desc: "Setup help requests: open a customer's dashboard with their consent and configure their bot." },
    { id: "visitors", label: "Visitors", icon: "users", group: "Owner only", need: "access", desc: "Who opened the dashboard today, and how traffic is trending." },
    { id: "helpers", label: "Helpers", icon: "users", group: "Owner only", need: "access", desc: "Who can use parts of the panel in Discord." },
    { id: "builds", label: "Built bots", icon: "server", group: "Owner only", need: "servers", desc: "Build-your-own-bot orders: status, retry, database switch." },
    { id: "clones", label: "Clone Management", icon: "server", group: "Owner only", need: "servers", desc: "Every clone, the proposed replacement, register, relink or stop." },
    { id: "database", label: "Database", icon: "db", group: "Owner only", need: "database", desc: "Table sizes and the one safe cleanup." },
    { id: "db-usage", label: "DB transfer", icon: "db", group: "Owner only", need: "database", desc: "Which queries and processes use the database transfer quota." },
    { id: "global-settings", label: "Global Settings", icon: "sliders", group: "Owner only", need: "database", desc: "Inspect bot-wide settings stored in the database." },
    { id: "config", label: "Config", icon: "code", group: "Owner only", need: "config", desc: "Settings the bot is running with (secrets hidden)." },
    { id: "env", label: "Environment variables", icon: "sliders", group: "Owner only", need: "config", desc: "Edit shared bot keys and URLs from the dashboard." },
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
    H.addMore(nav);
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

  function recovery() {
    var box = h("div", null), out = h("div", null);
    var find = h("input", { type: "search", placeholder: "Server, id, channel or role", "aria-label": "Search recovered items" });
    var data = null;
    function stat(v, l) { return h("div", { class: "card stat" }, h("b", { text: String(v) }), h("span", { text: l })); }
    function bot(id) { return id ? "clone " + id : "main"; }
    function list() {
      var term = find.value.trim().toLowerCase();
      var rows = data.rows.filter(function (r) { return !term || JSON.stringify(r).toLowerCase().indexOf(term) > -1; });
      out.textContent = "";
      if (!rows.length) { out.appendChild(h("p", { class: "muted", text: data.rows.length ? "No match." : "Nothing recorded yet. Refresh after the bot has started." })); return; }
      out.appendChild(table(["Server", "Id", "Bot", "Background", "Panels", "Recovered panels"], rows.map(function (r) {
        var panels = r.panels.length ? h("details", null, h("summary", { text: "Show " + r.panels.length }),
          r.panels.map(function (p) { return h("div", { text: "#" + (p.channel || "unknown") + ": " + p.roles.join(", ") }); })) : "None found";
        return [r.name || "Unknown", r.guild_id, bot(r.clone_id), r.background ? "Restored" : "None found", r.panels.length, panels];
      })));
    }
    function draw(j) {
      data = j; box.textContent = "";
      box.appendChild(h("div", { class: "stats" }, stat(j.totals.servers, "Servers identified"), stat(j.totals.panels, "Reaction role panels"),
        stat(j.totals.roles, "Role buttons"), stat(j.totals.backgrounds, "Custom backgrounds")));
      j.scans.forEach(function (s) {
        box.appendChild(h("p", { class: "muted", text: "Panel scan (" + bot(s.clone_id) + "): " + s.done + " of " + s.total + " servers" +
          (s.done < s.total ? ", still running" : ", finished") + ". " + s.unreadable + " channels could not be read. Updated " + fmt(s.updated_at) + "." }));
      });
      box.appendChild(h("div", { class: "owner-bar" }, find, rowBtn("Refresh", load)));
      box.appendChild(out);
      list();
      box.appendChild(h("p", { class: "muted", text: "Not recoverable from Discord: XP, economy, warnings, settings, Premium records and other panel types. The panel scan reads only the newest 200 messages in each channel." }));
    }
    function load() { loadInto(box, "owner_recovery", {}, draw); }
    find.addEventListener("input", list);
    var pay = h("div", { class: "card" });
    shell("recovery", h("div", null, box, pay));
    load();
    if (allowed(pageById("payments"))) payments_(pay);
  }

  function payments_(card) {
    var out = h("div", null);
    function post(name, body) { return api(name, {}, body).then(function (r) { toast(r.message || "Done.", "ok"); show(); }).catch(fail); }
    function day(s) { return s ? s.slice(0, 10) : "Never"; }
    function where(p) { return p.guild_id + (p.clone_id ? " (clone " + p.clone_id + ")" : ""); }
    function picker(r) {
      var id = h("input", { type: "text", inputmode: "numeric", placeholder: "Server id", "aria-label": "Server id", value: r.target ? r.target.guild_id : "" });
      var sel = r.choices.length ? h("select", { "aria-label": "Servers this buyer owns" }, h("option", { value: "", text: "Owns " + r.choices.length }),
        r.choices.map(function (c, i) { return h("option", { value: String(i), text: where(c) }); })) : null;
      var clone = r.target ? r.target.clone_id : 0;
      if (sel) sel.addEventListener("change", function () { var c = r.choices[sel.value]; if (c) { id.value = c.guild_id; clone = c.clone_id; } });
      id.addEventListener("input", function () { clone = 0; });
      return h("div", { class: "owner-bar" }, sel, id, rowBtn("Save", function () { api("owner_restore_assign", {}, { reference: r.reference, guild_id: id.value.trim(), clone: String(clone) })
        .then(function () { post("owner_restore_apply", { confirm: "APPLY" }); }).catch(fail); }));
    }
    var NAMES = { needs_server: "Needs a server", ready: "Ready", restored: "Restored", follow_up: "Ask buyer to resend", by_hand: "Restore by hand", expired: "Expired" };
    function show() {
      loadInto(out, "owner_restore_preview", {}, function (j) {
        if (!j.rows.length) { out.appendChild(h("p", { class: "muted", text: "No purchases loaded yet." })); return; }
        out.appendChild(table(["Status", "Buyer", "Product", "Last paid", "Payments", "Ends", "Server"], j.rows.map(function (r) {
          return [NAMES[r.status], r.user_id, r.product.replace(/_/g, " "), day(r.paid_at), r.payments, day(r.expires),
            r.server && (r.status === "ready" || r.status === "needs_server") ? picker(r) : r.server ? "" : "Not needed"];
        })));
        if (j.unreadable) out.appendChild(h("p", { class: "muted", text: j.unreadable + " sale(s) had no usable reference. Check them in Gumroad." }));
      });
    }
    card.appendChild(h("h3", { text: "Paid purchases" }));
    card.appendChild(h("p", { class: "muted", text: "Paid, unexpired purchases are restored automatically. Rows marked Needs a server wait for you." }));
    card.appendChild(h("div", { class: "owner-bar" },
      rowBtn("Load and restore now", function () { post("owner_restore_sync", {}); })));
    card.appendChild(out);
    show();
  }

  function servers() {
    var page = 0, q = h("input", { type: "search", placeholder: "Name or server id", "aria-label": "Search servers" });
    var which = h("select", { "aria-label": "Which bot" }, h("option", { value: "", text: "All bots" }), h("option", { value: "main", text: "Main bot only" }));
    var left = h("input", { type: "checkbox", id: "own-left" });
    var out = h("div", null), detail = h("div", { class: "card" });
    function go() {
      loadInto(out, "owner_servers", { q: q.value, clone: which.value, active: left.checked ? "0" : "1", page: page }, function (j) {
        out.appendChild(table(["Server", "Id", "Members", "Bot", "Joined", "Left", ""], j.rows.map(function (r) {
          return [r.guild_name, r.guild_id, r.member_count, r.clone_id ? "clone " + r.clone_id + (r.bot_username ? " (" + r.bot_username + ")" : "") : "main", fmt(r.joined_at), r.left_at ? fmt(r.left_at) : "",
            rowBtn("Permissions", function () { inspect(String(r.guild_id)); detail.scrollIntoView({ behavior: "smooth" }); })];
        })));
        if (j.rows.length === 1 && q.value.trim()) inspect(String(j.rows[0].guild_id));
        var last = Math.max(0, Math.ceil(j.total / j.per_page) - 1);
        out.appendChild(h("p", { class: "muted", text: j.total + " servers. Page " + (page + 1) + " of " + (last + 1) + "." }));
        out.appendChild(h("button", { class: "btn sm ghost", text: "Previous", disabled: page <= 0, onclick: function () { page--; go(); } }));
        out.appendChild(h("button", { class: "btn sm ghost", text: "Next", disabled: page >= last, onclick: function () { page++; go(); } }));
      });
    }
    function permsBlock(p, title) {
      var box = h("div", { class: "perm-box" }, h("h4", { text: title || "Bot permissions in this server" }));
      if (!p || !p.available) { box.appendChild(h("p", { class: "muted", text: (p && p.reason) || "Not available." })); return box; }
      if (p.administrator) box.appendChild(h("p", { class: "muted", text: "Administrator: the bot can do everything here." }));
      else if (p.missing && p.missing.length) box.appendChild(h("p", { class: "muted", text: "Missing (it normally needs these): " + p.missing.join(", ") + "." }));
      else box.appendChild(h("p", { class: "muted", text: "Has everything it normally needs." }));
      box.appendChild(h("p", { text: p.permissions.length ? p.permissions.join(", ") : "No permissions at all." }));
      return box;
    }
    function kickBox(gid, mainHere) {
      var box = h("div", { class: "perm-box" }, h("h4", { text: "Remove members (main bot, your own server only)" }));
      if (!mainHere) { box.appendChild(h("p", { class: "muted", text: "The main bot isn't in this server." })); return box; }
      var mode = h("select", { "aria-label": "Who to remove" },
        h("option", { value: "no_roles", text: "Members with no roles" }),
        h("option", { value: "joined_within_hours", text: "Joined in the last N hours" }),
        h("option", { value: "new_accounts_days", text: "Accounts newer than N days" }));
      var val = h("input", { type: "text", inputmode: "numeric", placeholder: "N", "aria-label": "N", autocomplete: "off" });
      var out = h("div", null), shown = null;
      function body() { return { guild_id: gid, mode: mode.value, value: val.value.trim() }; }
      var kickBtn = h("button", { class: "btn sm danger", text: "Remove them", onclick: function () {
        if (!shown) return;
        askConfirm({ title: "Remove " + shown.count + " member(s) from server " + gid + "?", body: "They can rejoin with an invite. Bots, admins and the owner are never touched.", word: "KICK", confirmText: "Remove", danger: true }).then(function (c) {
          if (c === null) return;
          var b = body(); b.expected = String(shown.count); b.confirm = c;
          api("owner_server_kick", {}, b).then(function (r) { toast(r.message || "Done.", "ok"); shown = null; kickBtn.hidden = true; out.textContent = ""; }).catch(fail);
        });
      } });
      kickBtn.hidden = true;
      var pv = h("button", { class: "btn sm ghost", text: "Preview", onclick: function () {
        shown = null; kickBtn.hidden = true;
        api("owner_server_kick_preview", {}, body()).then(function (r) {
          shown = r; out.textContent = "";
          out.appendChild(h("p", { text: r.matched + " match" + (r.capped ? " (a run removes at most " + r.count + ")" : "") + ". " + r.protected + " skipped as protected. Scanned " + r.scanned + (r.truncated ? "+" : "") + " members." }));
          if (r.sample.length) out.appendChild(h("p", { class: "muted", text: "First: " + r.sample.join(", ") }));
          kickBtn.hidden = !r.count;
        }).catch(fail);
      } });
      box.appendChild(h("div", { class: "form-grid" }, field("Who", mode), field("N", val, "Not needed for no roles.")));
      box.appendChild(h("div", { class: "form-actions" }, pv, kickBtn));
      box.appendChild(out);
      return box;
    }
    function inspect(given) {
      var id = (typeof given === "string" ? given : q.value).trim();
      if (!/^\d{10,20}$/.test(id)) { toast("Type a full server id to inspect it.", "bad"); return; }
      loadInto(detail, "owner_server", { guild_id: id }, function (j) {
        detail.appendChild(h("h3", { text: "Server " + j.guild_id }));
        detail.appendChild(table(["Bot", "Name", "Members", "Owner", "Joined", "Left"], j.bots.map(function (r) {
          return [r.clone_id ? "clone " + r.clone_id : "main", r.guild_name, r.member_count, r.owner_id, fmt(r.joined_at), r.left_at ? fmt(r.left_at) : ""]; })));
        detail.appendChild(kv([["Blocked", j.blocked ? "yes: " + (j.blocked.reason || "no reason") : "no"],
          ["Premium", (j.premium || []).map(function (p) { return (p.clone_id ? "clone " + p.clone_id : "main") + " until " + fmt(p.expires_at); }).join("; ") || "none"],
          ["Reports", Object.keys(j.reports || {}).map(function (k) { return k + ": " + j.reports[k]; }).join(", ") || "none"]]));
        var gid = String(j.guild_id), live = j.bots.filter(function (b) { return !b.left_at; });
        live.forEach(function (b) {
          var key = b.clone_id ? String(b.clone_id) : "main", label = b.clone_id ? "clone " + b.clone_id + (b.bot_username ? " (" + b.bot_username + ")" : "") : "main bot";
          detail.appendChild(permsBlock((j.bots_permissions || {})[key], "Permissions: " + label));
        });
        var acts = h("div", { class: "form-actions" });
        acts.appendChild(h("button", { class: "btn sm ghost", text: "Clear all warns", onclick: function () {
          askConfirm({ title: "Clear every warn in server " + gid + "?", body: "All members. This can't be undone.", word: "CLEAR", confirmText: "Clear", danger: true }).then(function (c) {
            if (c === null) return;
            api("owner_server_warns_clear", {}, { guild_id: gid, confirm: c }).then(function (r) { toast(r.message || "Done.", "ok"); }).catch(fail);
          });
        } }));
        live.forEach(function (b) {
          var label = b.clone_id ? "clone " + b.clone_id : "the main bot";
          acts.appendChild(h("button", { class: "btn sm danger", text: "Make " + label + " leave", onclick: function () {
            askConfirm({ title: "Make " + label + " leave server " + gid + "?", body: "It stays gone until someone re-invites it.", word: "LEAVE", confirmText: "Leave", danger: true }).then(function (c) {
              if (c === null) return;
              api("owner_server_leave", {}, { guild_id: gid, clone: b.clone_id ? String(b.clone_id) : "", confirm: c })
                .then(function (r) { toast(r.message || "Left.", "ok"); inspect(gid); }).catch(fail);
            });
          } }));
        });
        detail.appendChild(acts);
        detail.appendChild(kickBox(gid, live.some(function (b) { return !b.clone_id; })));
      });
    }
    shell("servers", h("div", null, growthChart(30), h("div", { class: "owner-bar" }, q, which, h("label", null, left, " include left"),
      h("button", { class: "btn sm", text: "Search", onclick: function () { page = 0; go(); } }),
      h("button", { class: "btn sm ghost", text: "Inspect id", onclick: function () { inspect(); } })), out, detail));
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
          res.appendChild(kv([["Payment", p.payment_id], ["User", p.user_id], ["Amount", money(p.amount)], ["Type", p.payment_type], ["Provider", p.provider], ["Status", p.status], ["Server", p.chat_id], ["Created", fmt(p.created_date)]]));
          if (!j.can_reverse) { res.appendChild(h("p", { class: "muted", text: j.problem })); return; }
          res.appendChild(h("button", { class: "btn", text: "Reverse this payment", onclick: function () {
            var c = typed("REVERSE", "This takes the premium days back off the server and marks the payment reversed. Refund the money at the gateway yourself."); if (c === null) return;
            api("owner_payment_reverse", {}, { reference: p.paystack_reference, confirm: c }).then(function (r) { toast(r.message, r.changed ? "ok" : "bad"); look(); }).catch(fail);
          } }));
        });
      }
      out.appendChild(h("div", { class: "owner-bar" }, ref, h("button", { class: "btn sm", text: "Look up", onclick: look })));
      out.appendChild(h("p", { class: "muted", text: "Only completed Premium payments can be reversed. Needs a fresh Discord sign-in and typed REVERSE. Refunds must still be handled at the payment provider." }));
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
    function drawPaid() {
      out.textContent = "";
      var page = 0, product = h("select", { "aria-label": "Filter by product" }, h("option", { value: "", text: "All products" }));
      var buyer = h("input", { type: "text", placeholder: "Discord buyer ID", "aria-label": "Filter by buyer ID", inputmode: "numeric" });
      var rows = h("div", null), pager = h("div", { class: "owner-bar" }), current = 0, totalPages = 1;
      function loadPaid() {
        rows.textContent = ""; pager.textContent = "";
        loadInto(rows, "owner_payments", { view: "paid", page: page, product: product.value, user_id: buyer.value.trim() }, function (j) {
          var sum = j.summary || [];
          var gateways = j.gateways || [];
          rows.appendChild(h("div", { class: "stats" },
            h("div", { class: "card stat" }, h("b", { text: String(sum.reduce(function (n, x) { return n + Number(x.n || 0); }, 0)) }), h("span", { text: "Completed purchases" })),
            h("div", { class: "card stat" }, h("b", { text: String(gateways.reduce(function (n, x) { return n + Number(x.buyers || 0); }, 0)) }), h("span", { text: "Buyer counts by gateway (not deduplicated)" })),
            h("div", { class: "card stat" }, h("b", { text: String(gateways.length) }), h("span", { text: "Gateway / currency groups" }))));
          rows.appendChild(h("h3", { text: "Gateway performance" }));
          rows.appendChild(gateways.length ? table(["Gateway", "Currency", "Orders", "Gross", "Buyers", "Average order"], gateways.map(function (g) {
            return [g.gateway, g.currency, g.orders, money(g.gross) + " " + g.currency, g.buyers, money(g.average_order) + " " + g.currency];
          })) : h("p", { class: "muted", text: "No gateway sales yet." }));
          if (!product.options.length || product.options.length === 1) sum.forEach(function (x) {
            if (!Array.from(product.options).some(function (o) { return o.value === x.product; })) product.appendChild(h("option", { value: x.product, text: x.product === "keep_clone" ? "Keep this bot" : x.product }));
          });
          rows.appendChild(sum.length ? table(["Product", "Currency", "Sales", "Gross", "Buyers", "Last sale"], sum.map(function (x) { return [x.product === "keep_clone" ? "Keep this bot" : x.product, x.currency, x.n, money(x.total) + " " + x.currency, x.buyers, fmt(x.last)]; })) : h("p", { class: "muted", text: "No completed sales yet." }));
          rows.appendChild(h("h3", { text: "Completed transactions" }));
          rows.appendChild(j.rows.length ? table(["Date", "Product", "Buyer ID", "Amount", "Gateway", "Server", "Reference"], j.rows.map(function (r) {
            return [fmt(r.created_date), r.payment_type === "keep_clone" ? "Keep this bot" : (r.payment_type || "unknown"), r.user_id, money(r.amount) + " " + (r.provider === "gumroad" ? "USD" : "GHS"), r.provider || "Paystack", r.chat_id || "—", r.paystack_reference || "—"];
          })) : h("p", { class: "muted", text: "No completed payments match these filters." }));
          var historical = j.gumroad_history || [];
          rows.appendChild(h("h3", { text: "Imported Gumroad history · manual review" }));
          rows.appendChild(h("p", { class: "muted", text: "These are historical Gumroad sales from the import ledger. Discord user IDs are shown for you to review. No Premium access is granted or changed here." }));
          rows.appendChild(historical.length ? table(["Sale date", "Product", "Discord user ID", "Amount", "Sale ID", "Checkout reference", "Status", "Match"], historical.map(function (r) {
            return [fmt(r.sold_at), r.product_name || "Unknown product", r.discord_user_id || "ID unavailable", r.amount == null ? "—" : money(r.amount) + " " + (r.currency || "USD"), r.sale_id, r.reference || "—", r.status, r.match_method || "unmatched"];
          })) : h("p", { class: "muted", text: "No imported Gumroad history is available yet." }));
          current = j.page || 0; totalPages = Math.max(1, Math.ceil((j.total || 0) / (j.page_size || 10)));
          pager.appendChild(h("span", { class: "muted", text: "Page " + (current + 1) + " of " + totalPages + " · " + j.total + " matching payments" }));
          pager.appendChild(h("button", { class: "btn sm ghost", text: "Previous", disabled: current <= 0, onclick: function () { page = Math.max(0, page - 1); loadPaid(); } }));
          pager.appendChild(h("button", { class: "btn sm ghost", text: "Next", disabled: current + 1 >= totalPages, onclick: function () { page += 1; loadPaid(); } }));
        });
      }
      product.onchange = function () { page = 0; loadPaid(); };
      var search = h("button", { class: "btn sm", text: "Filter", onclick: function () { page = 0; loadPaid(); } });
      var exportBtn = h("button", { class: "btn sm ghost", text: "Export CSV", onclick: function () {
        exportBtn.disabled = true;
        api("owner_payments", { view: "paid", export: "1", product: product.value, user_id: buyer.value.trim() }).then(function (j) {
          var cols = ["payment_id", "created_date", "payment_type", "user_id", "amount", "currency", "provider", "chat_id", "paystack_reference"];
          function cell(v) { var s = String(v == null ? "" : v); return '"' + s.replace(/"/g, '""') + '"'; }
          var lines = [cols.join(",")].concat((j.export_rows || []).map(function (r) {
            return [r.payment_id, r.created_date, r.payment_type || "unknown", r.user_id, r.amount,
              r.provider === "gumroad" ? "USD" : "GHS", r.provider, r.chat_id, r.paystack_reference].map(cell).join(",");
          }));
          var blob = new Blob([lines.join("\n")], { type: "text/csv;charset=utf-8" });
          var url = URL.createObjectURL(blob), link = h("a", { href: url, download: "paid-transactions.csv" });
          document.body.appendChild(link); link.click(); link.remove(); URL.revokeObjectURL(url);
          if ((j.export_rows || []).length >= (j.export_limit || 5000)) toast("Export capped at " + j.export_limit + " rows. Apply filters for a smaller export.", "bad");
        }).catch(fail).finally(function () { exportBtn.disabled = false; });
      } });
      out.appendChild(h("p", { class: "muted", text: "All completed purchases from every supported payment gateway. Revenue is kept separate by currency; exports include up to 5,000 matching transactions." }));
      out.appendChild(h("div", { class: "owner-bar" }, product, buyer, search, exportBtn));
      out.appendChild(rows); out.appendChild(pager); loadPaid();
    }
    function draw() {
      nav.textContent = "";
      [["pending", "Pending"], ["paid", "Paid products"], ["failures", "Failed"], ["revenue", "Revenue"], ["expiries", "Expiries"], ["reverse", "Reverse"], ["coupons", "Coupons"]].forEach(function (x) { nav.appendChild(tab(x[0], x[1])); });
      if (view === "reverse") return drawReverse();
      if (view === "coupons") return drawCoupons();
      if (view === "paid") return drawPaid();
      if (view === "expiries") {
        var days = 7;
        function drawExpiries() {
          out.textContent = "";
          loadInto(out, "owner_expiries", { days: days }, function (j) {
            var s = j.overview || {};
            out.appendChild(h("div", { class: "owner-bar" },
              [7, 14, 30].map(function (n) { return h("button", { class: "btn sm " + (days === n ? "primary" : "ghost"), text: n + " days", onclick: function () { days = n; drawExpiries(); } }); })));
            out.appendChild(h("div", { class: "stats" },
              h("div", { class: "card stat" }, h("b", { text: String(s.active || 0) }), h("span", { text: "Active subscriptions" })),
              h("div", { class: "card stat" }, h("b", { text: String(s.expiring || 0) }), h("span", { text: "Expiring in " + days + " days" })),
              h("div", { class: "card stat" }, h("b", { text: String(s.expired || 0) }), h("span", { text: "Expired subscriptions" })),
              h("div", { class: "card stat" }, h("b", { text: String(s.auto_renews || 0) }), h("span", { text: "Active auto-renewals" }))));
            out.appendChild(j.rows.length ? table(["Server", "Bot", "Expires", "Auto-renews"], j.rows.map(function (r) { return [r.guild_id, r.clone_id ? "clone " + r.clone_id : "main", fmt(r.expires_at), r.auto_renews ? "yes" : "no"]; })) : h("p", { class: "muted", text: "Nothing expires in the next " + days + " days." }));
          });
        }
        return drawExpiries();
      }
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
          [ "GHS", "USD" ].forEach(function (cur) {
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

  /* A single, cancellable confirmation before takeover actions; the server independently validates it. */
  function typedTakeover(phrase, body) {
    return new Promise(function (resolve) {
      var ok = h("button", { class: "btn sm danger", text: "Confirm" });
      var no = h("button", { class: "btn sm ghost", text: "Cancel" });
      var wrap = h("div", { role: "dialog", "aria-modal": "true", style: "position:fixed;inset:0;z-index:1000;display:flex;align-items:center;justify-content:center;background:rgba(0,0,0,.6);padding:16px" },
        h("div", { class: "card", style: "max-width:420px;width:100%" }, h("p", { text: body }), h("div", { class: "owner-bar" }, no, ok)));
      function done(value) { wrap.remove(); resolve(value); }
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
      h("p", { class: "muted", text: "Add days puts time on top of what the server has left. Remove days takes time off (taking off everything ends it). Remove Premium ends it immediately." }),
      h("div", { class: "form-grid" }, field("Server id", gid), field("Clone number", clone, "Only for clone bots."), field("Days", days, "Used by Add days and Remove days.")),
      h("div", { class: "form-actions" },
        h("button", { class: "btn primary", text: "Add days", onclick: function () {
          if (!ready()) return;
          if (!/^\d{1,4}$/.test(days.value.trim()) || +days.value < 1) { toast("Enter how many days to add.", "bad"); return; }
          askConfirm({ title: "Add " + days.value.trim() + " day(s) of Premium?", body: "Server " + gid.value.trim() + (clone.value.trim() ? " on clone " + clone.value.trim() : "") + ".", word: "GRANT", confirmText: "Add days" }).then(function (c) {
            if (c === null) return;
            api("owner_premium_grant", {}, Object.assign(target(), { days: days.value.trim(), confirm: c })).then(function (r) { toast("Premium now runs until " + fmt(r.expires_at) + ".", "ok"); draw(); }).catch(fail);
          });
        } }),
        h("button", { class: "btn", text: "Remove days", onclick: function () {
          if (!ready()) return;
          if (!/^\d{1,4}$/.test(days.value.trim()) || +days.value < 1) { toast("Enter how many days to remove.", "bad"); return; }
          askConfirm({ title: "Remove " + days.value.trim() + " day(s) of Premium?", body: "Server " + gid.value.trim() + (clone.value.trim() ? " on clone " + clone.value.trim() : "") + ". If it has fewer days left, Premium ends now.", word: "REDUCE", confirmText: "Remove days", danger: true }).then(function (c) {
            if (c === null) return;
            api("owner_premium_reduce", {}, Object.assign(target(), { days: days.value.trim(), confirm: c })).then(function (r) {
              if (!r.found) { toast("No subscription found.", "bad"); return; }
              toast(r.ended ? "Premium ended." : "Premium now runs until " + fmt(r.expires_at) + ".", "ok"); draw();
            }).catch(fail);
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

  function broadcastCard() {
    var target = h("select", { "aria-label": "Who receives it" }, [["users", "Users"], ["admins", "Admins (clone owners and operators)"],
      ["servers", "Server owners"], ["modlogs", "Mod-log channels"]].map(function (o) { return h("option", { value: o[0], text: o[1] }); }));
    var bot = h("select", { "aria-label": "Which bot" }, h("option", { value: "", text: "Main bot and all clones" }));
    var text = h("textarea", { placeholder: "Message", rows: "5", maxlength: "2000", "aria-label": "Broadcast message" });
    var send = h("button", { class: "btn", text: "Send\u2026" });
    var out = h("div", null), armed = false, filled = false;
    function disarm() { armed = false; send.textContent = "Send\u2026"; }
    function syncBot() { bot.disabled = target.value === "admins"; if (bot.disabled) bot.value = ""; disarm(); }
    target.addEventListener("change", syncBot);
    bot.addEventListener("change", disarm);
    text.addEventListener("input", disarm);
    function draw() {
      loadInto(out, "owner_broadcast_meta", {}, function (j) {
        if (!filled) { j.clones.forEach(function (c) { bot.appendChild(h("option", { value: String(c.id), text: "Clone #" + c.id + " \u2014 " + c.name })); }); filled = true; }
        out.appendChild(j.recent.length ? table(["Id", "Message", "Status", "Sent", "Failed", "Total"], j.recent.map(function (r) { return [r.id, r.message, r.status, r.sent, r.failed, r.total]; })) : h("p", { class: "muted", text: "No broadcasts yet." }));
        out.appendChild(h("button", { class: "btn sm ghost", text: "Refresh", onclick: draw }));
      });
    }
    send.addEventListener("click", function () {
      if (!text.value.trim()) { toast("Write a message first.", "bad"); return; }
      if (!armed) { armed = true; send.textContent = "Confirm and send to real people"; return; }
      disarm(); send.disabled = true;
      api("owner_broadcast", {}, { message: text.value, target: target.value, clone_id: bot.value, confirm: typed("SEND") })
        .then(function (j) {
          if (!j.recipients) { toast("Nobody matches that choice. Nothing was sent.", "bad"); return; }
          text.value = ""; toast("Broadcast #" + j.id + " queued for " + j.recipients + ".", "ok"); draw();
        }).catch(fail).then(function () { send.disabled = false; });
    });
    draw();
    return h("div", { class: "card" }, h("h2", { text: "Broadcast" }),
      h("p", { class: "muted", text: "Sends through your bots, like /admin broadcast. Delivery is gradual." }),
      h("div", { class: "owner-bar" }, target, bot), text, send, out);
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
    shell("announce", h("div", null, broadcastCard(), h("div", { class: "card" },
      h("h2", { text: "Dashboard Drop box" }),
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
        j.tables.length ? table(["Table", "Backed up", "Moved", "Replaced (old won)", "Merged", "Skipped", "Result"], j.tables.map(function (t) {
          return [t.table, t.backed_up == null ? "Unavailable" : String(t.backed_up), String(t.moved), String(t.replaced || 0), String(t.merged || 0), String(t.skipped), t.error ? t.status + " (" + t.error + ")" : t.status];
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

  /* ---------- Clone management ---------- */
  var tmState = { page: 1, search: "", clone: "", status: "", open: {} };
  function transferMonitor(box) {
    var root = h("div", { class: "cm-mon" }); box.appendChild(root);
    var cards = h("div", { class: "cm-cards" });
    var q = h("input", { type: "search", placeholder: "Search server name or ID", "aria-label": "Search servers" });
    var cloneSel = h("select", { "aria-label": "Filter by clone" }), statusSel = h("select", { "aria-label": "Filter by status" });
    var info = h("p", { class: "muted cm-info", role: "status" }), list = h("div"), pager = h("nav", { class: "cm-pager", "aria-label": "Server pages" });
    var bulkBar = h("div", { class: "cm-actions cm-bulk-actions" }), bulkStatus = h("span", { class: "muted", text: "Fleet-wide actions apply to every eligible server across all pages." });
    root.appendChild(cards);
    root.appendChild(h("div", { class: "cm-filters" }, q, cloneSel, statusSel, h("button", { class: "btn sm", text: "Recover all eligible", onclick: function (e) {
      typedTakeover("RECOVER ALL", "Recover changed rows for every eligible server?").then(function (confirm) {
        if (confirm === null) return;
        var btn = e.currentTarget; btn.disabled = true; btn.textContent = "Recovering…";
        api("owner_clone_recover_all", {}, { confirm: confirm }).then(function (r) { toast(r.message || "Bulk recovery finished.", r.servers_failed ? "warn" : "ok"); load(true); }).catch(fail).finally(function () { btn.disabled = false; btn.textContent = "Recover all eligible"; });
      });
    } }), h("button", { class: "btn sm ghost", text: "Refresh", onclick: function () { load(); } })));
    bulkBar.appendChild(bulkStatus);
    [
      ["hold", "Hold all"],
      ["resume", "Resume all"],
      ["rollback", "Undo all moves"],
      ["recover", "Recover all"],
      ["rejoin", "Rejoin all"]
    ].forEach(function (item) {
      bulkBar.appendChild(h("button", { class: "btn sm ghost", text: item[1], onclick: function (e) {
        var btn = e.currentTarget; btn.disabled = true;
        var run = item[0] === "resume" ? resumeAllHeld() : bulkRunAll(item[0], item[1]);
        run.finally(function () { btn.disabled = false; });
      } }));
    });
    root.appendChild(bulkBar);
    [info, list, pager].forEach(function (x) { root.appendChild(x); });
    root.appendChild(errorLog());
    q.value = tmState.search;
    var seq = 0, timer = null;
    transferMonitorReload = function () { load(true); };
    var v = function (x) { return x == null ? "Unavailable" : String(x); };
    function refilter() { tmState.page = 1; load(); }
    q.oninput = function () { clearTimeout(timer); timer = setTimeout(function () { tmState.search = q.value; refilter(); }, 350); };
    cloneSel.onchange = function () { tmState.clone = cloneSel.value; refilter(); };
    statusSel.onchange = function () { tmState.status = statusSel.value; refilter(); };
    function tone(m) { return m === "verified" ? "ok" : m === "failed" || m === "partial" ? "bad" : m === "no_data" ? "" : "warn"; }
    function facts(items) {
      return h("dl", { class: "cm-facts" }, items.map(function (m) { return h("div", null, h("dt", { text: m[0] }), h("dd", { text: m[1] })); }));
    }
    function errorLog() {
      var box = h("details", { class: "card cm-errorlog" }), body = h("div"), loaded = false, lines = [];
      box.appendChild(h("summary", { text: "Error log: why transfers failed or skipped records" }));
      box.appendChild(body);
      function draw() {
        body.textContent = "";
        body.appendChild(h("p", { class: "muted", text: "Collecting the problems recorded for every server…" }));
        var all = [];
        function get(pg) { return api("owner_clone_transfer_monitor", { page: pg, per_page: 100, status: "attention" }); }
        get(1).then(function (d) {
          all = d.servers || [];
          var rest = [];
          for (var i = 2; i <= (d.pages || 1); i++) rest.push(get(i));
          return Promise.all(rest).then(function (more) { more.forEach(function (m) { all = all.concat(m.servers || []); }); });
        }).then(function () {
          var rows = []; lines = [];
          all.forEach(function (sv) {
            (sv.pairs || []).forEach(function (pr) {
              var rep = pr.report || {}, who = (sv.guild_name || "Unnamed server") + " (" + sv.guild_id + ") clone #" + pr.from_clone + " to #" + pr.to_clone;
              var when = pr.finished_at ? fmt(pr.finished_at) : "Unknown time";
              (rep.problems || []).forEach(function (x) {
                var why = x.reason || "No reason recorded", key = x.key ? JSON.stringify(x.key) : "";
                rows.push([when, who, x.table || "", x.constraint || "", key, why]);
                lines.push([when, who, x.table, x.constraint, key, why].join(" | "));
              });
              (rep.backup_retries || []).forEach(function (x) {
                rows.push([when, who, "Backup", "Attempt " + x.attempt, "", x.reason || ""]);
                lines.push([when, who, "Backup attempt " + x.attempt, x.reason].join(" | "));
              });
              var tables = Object.keys(pr.failed_tables || {}).concat(Object.keys(pr.skipped_tables || {}));
              if (!(rep.problems || []).length && tables.length) {
                rows.push([when, who, tables.join(", "), "", "", pr.note || "Skipped or failed; no row-level reason was recorded for this run."]);
                lines.push([when, who, tables.join(", "), pr.note || "no reason recorded"].join(" | "));
              }
            });
          });
          body.textContent = "";
          body.appendChild(h("div", { class: "owner-bar" },
            h("button", { class: "btn sm ghost", text: "Refresh log", onclick: draw }),
            h("button", { class: "btn sm ghost", text: "Copy log", onclick: function () {
              if (navigator.clipboard) navigator.clipboard.writeText(lines.join("\n")).then(function () { toast("Error log copied.", "ok"); }).catch(fail);
            } })));
          body.appendChild(rows.length
            ? h("div", { style: "overflow-x:auto" }, table(["When", "Server", "Table", "Constraint", "Record", "Reason"], rows))
            : h("p", { class: "muted", text: "No errors recorded for any server." }));
        }).catch(fail);
      }
      box.addEventListener("toggle", function () { if (box.open && !loaded) { loaded = true; draw(); } });
      return box;
    }
    function resumeAllHeld() {
      bulkStatus.textContent = "Resuming all held transfers…";
      return api("owner_clone_resume_all", {}, {}).then(function (r) {
        bulkStatus.textContent = r.message || "Resume all finished.";
        toast(r.message || "All held transfers resumed.", r.failed ? "warn" : "ok");
        load(true);
      }).catch(fail);
    }
    function bulkRunAll(action, label) {
      var pages = [], page = 1;
      bulkStatus.textContent = "Loading all servers…";
      function fetchPage() {
        return api("owner_clone_transfer_monitor", { page: page, per_page: 100 }).then(function (data) {
          pages = pages.concat(data.servers || []);
          if (page < (data.pages || 1)) { page++; return fetchPage(); }
        });
      }
      return fetchPage().then(function () {
        var targets = [];
        pages.forEach(function (server) {
          (server.pairs || []).forEach(function (s) {
            var eligible = action === "hold" ? s.migration !== "in_progress" && !s.held && !s.recorded && s.has_data :
              action === "resume" ? !!s.held && s.migration !== "in_progress" :
              action === "rollback" ? !!s.rollback_available :
              action === "recover" ? s.status === "rolled_back" && !s.departed :
              !!s.departed;
            if (eligible) targets.push({ guild: server.guild_id, old: String(s.from_clone) });
          });
        });
        if (!targets.length) { bulkStatus.textContent = "No eligible servers for " + label.toLowerCase() + "."; toast("No eligible servers for " + label.toLowerCase() + ".", "warn"); return; }
        var word = action === "rollback" ? "ROLLBACK" : action === "recover" ? "RECOVER" : action === "rejoin" ? "REJOIN" : "";
        var ask = word ? typedTakeover(word, label + " for " + targets.length + " eligible server(s).") : Promise.resolve("");
        return ask.then(function (confirmation) {
          if (confirmation === null) return;
          bulkStatus.textContent = label + " on " + targets.length + " server(s)…";
          return targets.reduce(function (chain, target) {
            return chain.then(function (out) {
              var body = { guild: target.guild, old: target.old };
              if (action === "hold" || action === "resume") body.hold = action === "hold";
              if (word) body.confirm = confirmation;
              var endpoint = action === "hold" || action === "resume" ? "owner_clone_server_hold" :
                action === "rollback" ? "owner_clone_server_rollback" :
                action === "recover" ? "owner_clone_recover" : "owner_clone_server_rejoin";
              return api(endpoint, {}, body).then(function () { out.ok++; }).catch(function () { out.failed++; }).then(function () { return out; });
            });
          }, Promise.resolve({ ok: 0, failed: 0 })).then(function (out) {
            bulkStatus.textContent = label + ": " + out.ok + " succeeded, " + out.failed + " failed.";
            toast(label + ": " + out.ok + " succeeded, " + out.failed + " failed.", out.failed ? "warn" : "ok");
            load(true);
          });
        });
      }).catch(fail);
    }
    function pairBox(sv, p, approved) {
      var s = Object.assign({}, p, { guild_id: sv.guild_id });
      var acts = h("div", { class: "cm-actions" });
      function go(act, word, label, extra, main) {
        return h("button", { class: "btn sm " + (main ? "" : "ghost"), text: label, onclick: function () {
          var run = function (confirmation) {
            var b = { guild: s.guild_id, old: String(s.from_clone) };
            if (word) b.confirm = confirmation;
            if (act === "owner_clone_server_hold") b.hold = !s.held;
            var stop = act === "owner_clone_server_transfer" ? watchProgress(acts.parentNode, s) : function () {};
            api(act, {}, b).then(function (r) { stop(); toast(r.message || "Done.", "ok"); load(true); }).catch(function (e) { stop(); fail(e); load(true); });
          };
          if (word) typedTakeover(word, label + " for server " + s.guild_id + " (clone #" + s.from_clone + "). " + (extra || "")).then(function (confirmation) {
            if (confirmation !== null) run(confirmation);
          });
          else run("");
        } });
      }
      var idle = s.migration !== "in_progress";
      // Transfers run automatically after replacement selection; no per-server Move/Retry confirmation.
      if (idle && (s.held || (!s.recorded && s.has_data))) acts.appendChild(go("owner_clone_server_hold", "", s.held ? "Resume" : "Hold"));
      if (idle && s.rollback_available) acts.appendChild(go("owner_clone_server_rollback", "ROLLBACK", "Undo move", "Only unchanged rows are restored."));
      // Departure is handled automatically after verification and policy checks.
      if (s.status === "rolled_back" && !s.departed) acts.appendChild(h("button", { class: "btn sm ghost", text: "Recover changed rows", onclick: function () {
        var b = { guild: s.guild_id, old: String(s.from_clone) };
        api("owner_clone_recover_preview", {}, b).then(function (r0) {
          return typedTakeover("RECOVER", r0.message + " Rows keep their current values.").then(function (confirm) {
            if (confirm !== null) {
              b.confirm = confirm;
              return api("owner_clone_recover", {}, b).then(function (r) { toast(r.message, "ok"); load(true); });
            }
          });
        }).catch(fail);
      } }));
      if (s.departed) acts.appendChild(go("owner_clone_server_rejoin", "REJOIN", "Confirm rejoin", "Invite the old clone back in Discord first. No data is moved."));
      if (idle && (s.has_data || s.status === "rolled_back" || s.status === "failed" || s.status === "partial")) acts.appendChild(h("button", { class: "btn sm ghost", text: "Test transfer (no changes)", onclick: function (e) {
        var btn = e.currentTarget; btn.disabled = true; btn.textContent = "Starting…";
        api("owner_clone_dry_run", { guild: s.guild_id, old: String(s.from_clone) }).then(function (r) {
          if (r.started) { toast(r.message, "ok"); return; }
          var old = acts.parentNode.querySelector(".cm-dryrun"); if (old) old.remove();
          var rows = (r.problems || []).map(function (x) { return [x.table || "", x.constraint || "", x.key ? JSON.stringify(x.key) : "", x.reason || ""]; });
          var text = rows.map(function (x) { return x.join(" | "); }).join("\n");
          var box = h("div", { class: "cm-dryrun", style: "overflow-x:auto" },
            h("h4", { text: "Test result (nothing was changed)" }),
            h("p", { class: r.ok && r.would_verify ? "notice" : "cm-warn", text: !r.ok ? r.why : (r.would_verify ? "This transfer would succeed." : "This transfer would NOT verify.") + " Would move " + r.moved + " of " + r.planned + ", skip " + r.skipped + ", fail " + r.failed + "." }),
            rows.length ? table(["Table", "Constraint", "Record", "Reason"], rows) : (r.ok ? h("p", { class: "muted", text: "No row-level problems found." }) : null),
            rows.length ? h("button", { class: "btn sm ghost", text: "Copy test result", onclick: function () { if (navigator.clipboard) navigator.clipboard.writeText(text).then(function () { toast("Copied.", "ok"); }).catch(fail); } }) : null);
          acts.parentNode.appendChild(box);
        }).catch(fail).finally(function () { btn.disabled = false; btn.textContent = "Test transfer (no changes)"; });
      } }));
      if (s.recorded) acts.appendChild(h("button", { class: "btn sm ghost", text: "What moved", onclick: function () { showResults(acts.parentNode, s); } }));
      var pct = s.recorded && s.progress != null ? Math.max(0, Math.min(100, Number(s.progress))) : null;
      var bad = Object.keys(s.failed_tables || {}).concat(Object.keys(s.skipped_tables || {}));
      return h("div", { class: "cm-pair" },
        h("div", { class: "cm-pair-head" }, h("strong", { text: "Clone #" + s.from_clone + " → #" + s.to_clone }), pill(s.migration_label, tone(s.migration))),
        h("small", { class: "muted", text: s.old_present ? "Old bot is still in this server" : s.old_left ? "Old bot has left" : "Old bot is not in this server" }),
        s.note ? h("p", { class: "cm-warn", text: s.note }) : null,
        pct == null ? null : h("div", { class: "cm-bar", role: "progressbar", "aria-label": "Records handled", "aria-valuenow": String(pct), "aria-valuemin": "0", "aria-valuemax": "100" }, h("span", { style: "width:" + pct + "%" })),
        facts([["Tables discovered", v(s.tables_discovered)], ["Records available to move", v(s.records_available)],
          ["Records backed up", s.recorded ? v(s.records_backed_up) : "Not run"], ["Records moved", s.recorded ? v(s.records_transferred) : "Not run"],
          ["Records skipped", s.recorded ? v(s.records_skipped) : "Not run"], ["Tables failed", s.recorded ? v(s.records_failed) : "Not run"],
          ["Conflicts: old bot's value kept", s.recorded ? v(s.records_replaced) : "Not run"], ["Duplicates merged", s.recorded ? v(s.records_merged) : "Not run"],
          ["Verification", !s.recorded ? "Not run" : s.verified ? "Passed" : s.status === "rolled_back" ? "Rolled back" : "Not passed"],
          ["Last transfer", s.finished_at ? fmt(s.finished_at) : "Never"]]),
        bad.length ? h("p", { class: "cm-warn", text: "Check these: " + bad.join(", ") }) : null,
        s.report ? h("details", { class: "cm-conflicts" }, h("summary", { text: "Verification details" }),
          s.report.aborted ? h("p", { class: "cm-warn", text: "Nothing was changed. The old bot's data is where it was. Fix the problems listed below, then press Resume or Retry transfer." }) : null,
          h("ul", null,
            (s.report.problems || []).map(function (x) { return h("li", { text: "Problem: " + x.table + (x.constraint ? " · " + x.constraint : "") + (x.key ? " · " + JSON.stringify(x.key) : "") + " · " + x.reason }); }),
            (s.report.backup_retries || []).map(function (x) { return h("li", { text: "Retry " + x.attempt + ": " + x.reason }); }),
            Object.keys(s.report.tables || {}).map(function (n) { var t = s.report.tables[n]; return h("li", { text: n + " · planned " + t.planned + ", backed up " + t.backed_up + (s.report.aborted ? ", nothing moved" : ", moved " + t.moved + ", replaced " + t.replaced + ", merged " + t.merged + ", preserved " + t.preserved + ", expected " + t.expected + ", found " + t.actual) + ", skipped " + t.skipped }); }))) : null,
        (s.conflicts && s.conflicts.length) ? h("details", { class: "cm-conflicts" }, h("summary", { text: "Conflicts resolved (old bot always wins): " + s.conflicts.length + (s.records_replaced + s.records_merged > s.conflicts.length ? " shown of " + (s.records_replaced + s.records_merged) : "") }),
          h("ul", null, s.conflicts.map(function (c) { return h("li", { text: c.table + " · " + c.resolution + " · old bot: " + JSON.stringify(c.old) + " · replacement had: " + JSON.stringify(c.replacement) }); }))) : null,
        acts);
    }
    function row(sv, data) {
      var rep = data.replacement;
      var d = h("details", { class: "cm-server" + (sv.migration === "in_progress" ? " cm-moving" : "") },
        h("summary", null,
          h("span", { class: "cm-server-name" }, h("strong", { text: sv.guild_name || "Unnamed server" }), h("small", { text: sv.guild_id })),
          h("span", { class: "cm-badges" }, pill(sv.presence_label, sv.presence === "both" ? "warn" : ""), pill(sv.migration_label, tone(sv.migration)))),
        h("div", { class: "cm-server-body" },
          facts([["New bot", !sv.replacement_present ? "Not in this server" : "Installed, " + (rep && rep.online ? "online" : "offline")],
            ["Old clones here", sv.old_present.length ? sv.old_present.map(function (c) { return "#" + c.clone_id + (c.name ? " " + c.name : ""); }).join(", ") : "None"],
            ["Movable data", sv.has_data ? "Yes" : "None found"], ["Members", v(sv.member_count)],
            ["New bot joined", sv.joined_at ? fmt(sv.joined_at) : "Unavailable"],
            ["New bot last activity", rep && rep.last_activity ? fmt(rep.last_activity) : "Unavailable"]]),
          sv.pairs.length ? sv.pairs.map(function (p) { return pairBox(sv, p, data.approved); }) : h("p", { class: "muted", text: "No old clone is linked to this server, so there is nothing to move." }),
          h("h4", { text: "Transfer history" }),
          sv.history.length ? h("ul", { class: "cm-history" }, sv.history.map(function (e) {
            var f = Object.keys(e.failed_tables);
            return h("li", { text: fmt(e.at) + " · #" + e.from_clone + " → #" + e.to_clone + " · " + e.status + " · " + e.moved + " moved, " + (e.replaced || 0) + " replaced, " + (e.merged || 0) + " merged, " + e.skipped + " skipped" + (f.length ? ", failed: " + f.join(", ") : "") + (e.note ? " · " + e.note : "") });
          })) : h("p", { class: "muted", text: "No transfers recorded." })));
      d.open = !!tmState.open[sv.guild_id];
      d.addEventListener("toggle", function () { if (d.open) tmState.open[sv.guild_id] = 1; else delete tmState.open[sv.guild_id]; });
      return d;
    }
    function options(sel, items, value) {
      sel.textContent = "";
      items.forEach(function (x) { sel.appendChild(h("option", { value: x[0], text: x[1] })); });
      sel.value = value;
    }
    function render(data) {
      tmState.page = data.page;
      cards.textContent = "";
      [["detected", "Detected servers", ""], ["both", "Both bots present", "both"], ["awaiting", "Awaiting transfer", "awaiting"], ["verified", "Verified", "verified"], ["attention", "Failed / attention", "attention"], ["departed", "Old bot departed", "departed"]].forEach(function (x) {
        cards.appendChild(h("button", { type: "button", class: "cm-card", "aria-pressed": String(tmState.status === x[2]), onclick: function () { tmState.status = x[2]; refilter(); } },
          h("b", { text: String(data.summary[x[0]]) }), h("span", { text: x[1] })));
      });
      options(cloneSel, [["", "All clones"]].concat(data.clones.map(function (c) { return [String(c.clone_id), "#" + c.clone_id + (c.name ? " " + c.name : "")]; })), tmState.clone);
      options(statusSel, [["", "All statuses"], ["awaiting", "Awaiting transfer"], ["attention", "Failed or partial"]].concat(Object.keys(data.statuses).map(function (k) { return [k, data.statuses[k]]; })), tmState.status);
      var done = data.summary.verified, total = done + data.summary.awaiting + data.summary.attention;
      info.textContent = data.total + (data.total === 1 ? " server" : " servers") + (total ? " · " + done + " of " + total + " with data to handle are verified" : "");
      list.textContent = "";
      if (!data.servers.length) list.appendChild(h("p", { class: "cm-empty", text: data.summary.detected ? "No servers match these filters." : "No servers yet. They show up here once you choose the new bot and it or an old clone is in a server." }));
      data.servers.forEach(function (sv) { list.appendChild(row(sv, data)); });
      pager.textContent = "";
      if (data.pages > 1) {
        var btn = function (label, to) { var b = h("button", { type: "button", class: "btn sm ghost", text: label, onclick: function () { tmState.page = to; load(); } }); b.disabled = to < 1 || to > data.pages || to === data.page; return b; };
        [btn("First", 1), btn("Previous", data.page - 1), h("span", { class: "muted", text: "Page " + data.page + " of " + data.pages }), btn("Next", data.page + 1), btn("Last", data.pages)].forEach(function (x) { pager.appendChild(x); });
      }
    }
    function load(fresh) {
      var mine = ++seq;
      info.textContent = "Loading...";
      var p = { page: tmState.page, search: tmState.search, clone: tmState.clone, status: tmState.status };
      if (fresh) p.fresh = "1";
      api("owner_clone_transfer_monitor", p).then(function (j) { if (mine === seq) render(j); })
        .catch(function (e) { if (mine === seq && e.message !== "401") info.textContent = e.message; });
    }
    load();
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

  var SWITCHES = {
    replacement_mode: "Start the move", command_redirect: "Commands point to the new bot", interaction_redirect: "Old buttons point to the new bot",
    server_transfer: "Allow data to be moved", auto_transfer_new: "Move each server automatically", auto_departure: "Old bot leaves when done",
    final_retirement: "Allow old bots to be retired"
  };

  function switchRow(it, t, reload) {
    var locked = t.selected == null || (it.key !== "replacement_mode" && !t.items.some(function (x) { return x.key === "replacement_mode" && x.enabled && x.for_clone == t.selected; }));
    var on = !!it.enabled;
    function send(body) { api("owner_clone_approval_set", {}, body).then(function (r) { toast(r.message || "Saved.", "ok"); reload(); }).catch(fail); }
    return h("div", { class: "cm-switch-row" },
      h("div", null, h("strong", { text: SWITCHES[it.key] || it.title }), h("p", { text: it.effect }),
        on && !it.active ? h("p", { class: "cm-warn", text: "On, but not in effect right now." }) : null),
      h("button", { type: "button", class: "cm-switch", role: "switch", "aria-checked": String(on), "aria-label": SWITCHES[it.key] || it.title, disabled: !on && locked, onclick: function () {
        if (on) return send({ key: it.key, enable: false });
        typedTakeover("APPROVE", it.title + ". " + it.effect + " This applies only to clone #" + t.selected + ".").then(function (confirm) {
          if (confirm !== null) send({ key: it.key, enable: true, confirm: confirm });
        });
      } }));
  }

  function clonesPage() {
    var root = h("div", { class: "cm" }); shell("clones", root);
    var tab = "move";
    function load() { loadInto(root, "owner_clone_overview", {}, draw); }

    function draw(j) {
      var cards = j.cards || [], t = j.takeover || { items: [], paused: false, selected: null, source: null };
      var chosen = j.selection ? j.selection.clone_id : null;
      function botName(id) { var c = cards.filter(function (x) { return x.clone_id === id; })[0]; return "#" + id + (c && c.bot_username ? " " + c.bot_username : ""); }
      function sw(key) { var it = t.items.filter(function (x) { return x.key === key; })[0]; return it ? switchRow(it, t, load) : null; }
      function isOn(key) { return t.items.some(function (x) { return x.key === key && x.enabled; }); }
      function post(action, body) { api(action, {}, body).then(function (r) { toast(r.message || "Done.", "ok"); load(); }).catch(function (e) { fail(e); load(); }); }

      var next = chosen == null ? "Choose the new bot." : !isOn("replacement_mode") ? "Turn on Start the move."
        : !isOn("server_transfer") ? "Turn on Allow data to be moved, or only point people to the new bot."
        : t.paused ? "Everything is paused. Resume when you are ready." : "You are set up. Watch progress under Servers.";

      root.appendChild(h("header", { class: "cm-head" },
        h("div", null, h("h2", { text: "Move to a new bot" }), h("p", { class: "cm-next" }, h("b", { text: "Next: " }), next),
          h("p", { class: "muted", text: "PRIME BOT, the main bot, is never touched by anything on this page." })),
        h("button", { class: "btn sm " + (t.paused ? "" : "ghost"), text: t.paused ? "Resume" : "Pause everything", onclick: function () { post("owner_clone_takeover_pause", { paused: !t.paused }); } })));

      var bar = h("div", { class: "cm-tabs", role: "group", "aria-label": "Clone management sections" }), panes = {}, buttons = {}, built = {};
      root.appendChild(bar);
      [["move", "Set up"], ["servers", "Servers"], ["bots", "Bots"], ["history", "History"], ["more", "More"]].forEach(function (x) {
        buttons[x[0]] = h("button", { type: "button", class: "cm-tab", text: x[1], onclick: function () { show(x[0]); } });
        panes[x[0]] = h("section", { class: "cm-pane" });
        bar.appendChild(buttons[x[0]]); root.appendChild(panes[x[0]]);
      });
      function show(id) {
        tab = id;
        Object.keys(panes).forEach(function (k) { panes[k].hidden = k !== id; buttons[k].setAttribute("aria-pressed", String(k === id)); });
        if (!built[id]) { built[id] = true; BUILD[id](panes[id]); }
      }

      function step(n, title, hint, body) {
        return h("div", { class: "cm-step" }, h("span", { class: "cm-num", text: String(n) }),
          h("div", { class: "cm-step-body" }, h("h3", { text: title }), h("p", { class: "muted", text: hint }), body));
      }

      var BUILD = {
        move: function (box) {
          function opt(c) { return h("option", { value: String(c.clone_id), text: botName(c.clone_id) }); }
          var from = h("select", { "aria-label": "Source bots to consolidate", multiple: true, size: Math.min(6, Math.max(3, cards.length + 1)) },
            [h("option", { value: "*", text: "All other clones" })].concat(cards.filter(function (c) { return c.clone_id !== chosen && c.role !== "Retired"; }).map(opt)));
          Array.from(from.options).forEach(function (o) {
            o.selected = t.source == null ? o.value === "*" : o.value !== "*" && t.source.indexOf(Number(o.value)) >= 0;
          });
          from.onchange = function () {
            var selected = Array.from(from.selectedOptions).map(function (o) { return o.value; });
            if (selected.indexOf("*") >= 0) post("owner_clone_source_set", { clone: "" });
            else post("owner_clone_source_set", { clones: selected });
          };
          var to = h("select", { "aria-label": "New bot" }, [h("option", { value: "", text: "Choose a bot" })].concat(
            cards.filter(function (c) { return c.clone_id === chosen || (c.eligible && c.role !== "Retired"); }).map(opt)));
          to.value = chosen == null ? "" : String(chosen);
          to.onchange = function () { post("owner_clone_replacement_set", { clone: to.value }); };
          box.appendChild(step(1, "Choose the bots", "Select one or more source bots and one active replacement. Changing either selection switches approvals off.",
            h("div", { class: "cm-route" }, field("Move from (select multiple)", from), h("span", { class: "cm-arrow", "aria-hidden": "true", text: "→" }), field("Move to", to))));
          box.appendChild(step(2, "Choose what happens", "Switches take effect immediately for the selected replacement. You can turn them off any time.",
            h("div", null, sw("replacement_mode"),
              h("h4", { text: "Tell people" }), sw("command_redirect"), sw("interaction_redirect"),
              h("h4", { text: "Move their data" }), sw("server_transfer"), sw("auto_transfer_new"), sw("auto_departure"))));
          box.appendChild(step(3, "Watch it work", "Each server shows what moved, and anything that needs you.",
            h("button", { class: "btn sm", text: "Open Servers", onclick: function () { show("servers"); } })));
        },
        servers: function (box) { transferMonitor(box); },
        bots: function (box) {
          var q = h("input", { type: "search", placeholder: "Search by name or number", "aria-label": "Search bots" });
          var list = h("div", { class: "cm-bots" }), rows = {};
          function draw() {
            var term = q.value.trim().toLowerCase();
            list.textContent = "";
            cards.filter(function (c) { return !term || [c.clone_id, c.bot_username, c.bot_user_id, c.application_id].join(" ").toLowerCase().indexOf(term) >= 0; }).forEach(function (c) {
              var r = rows[c.clone_id], isNew = c.clone_id === chosen, acts = h("div", { class: "cm-actions" });
              if (c.role === "Retired") acts.appendChild(h("button", { class: "btn sm ghost", text: "Unretire", onclick: function () {
                typedTakeover("UNRETIRE", "Make clone #" + c.clone_id + " active again. All takeover approvals are switched off.").then(function (confirm) {
                  if (confirm !== null) post("owner_clone_unretire", { clone: String(c.clone_id), confirm: confirm });
                });
              } }));
              else if (isNew) acts.appendChild(h("button", { class: "btn sm ghost", text: "Stop using as new bot", onclick: function () { post("owner_clone_replacement_set", { clone: "" }); } }));
              else if (c.eligible) acts.appendChild(h("button", { class: "btn sm", text: "Use as new bot", onclick: function () { post("owner_clone_replacement_set", { clone: String(c.clone_id) }); } }));
              if (c.locked) acts.appendChild(h("button", { class: "btn sm lock", title: "This bot is LOCKED. Tap to unlock it.", text: "🔒 LOCKED — tap to unlock", onclick: function () {
                post("owner_clone_unlock", { clone: String(c.clone_id) });
              } }));
              else acts.appendChild(h("button", { class: "btn sm unlock", title: "This bot is UNLOCKED. Tap to lock it.", text: "🔓 UNLOCKED — tap to lock", onclick: function () {
                post("owner_clone_lock", { clone: String(c.clone_id) });
              } }));
              if (c.park) acts.appendChild(h("button", { class: "btn sm park-on", title: "Parking is ON: this bot is switched off automatically while every server it is in is locked and unpaid. Tap to turn parking off.", text: "⏸ PARK: ON — tap to turn off", onclick: function () {
                post("owner_clone_unpark", { clone: String(c.clone_id) });
              } }));
              else acts.appendChild(h("button", { class: "btn sm park-off", title: "Parking is OFF. Tap to switch this bot off automatically while every server it is in is locked and unpaid (saves Railway cost).", text: "⏸ PARK: OFF — tap to turn on", onclick: function () {
                post("owner_clone_park", { clone: String(c.clone_id) });
              } }));
              if (r && r.status === "active") acts.appendChild(h("button", { class: "btn sm ghost", text: "Stop bot", onclick: function () {
                typedTakeover("STOP", "Stop clone #" + c.clone_id + ". Its servers lose the bot until it is relinked.").then(function (confirm) {
                  if (confirm !== null) post("owner_clone_stop", { clone: String(c.clone_id), confirm: confirm });
                });
              } }));
              if (c.eligible && !isNew && c.role !== "Retired" && j.selection) acts.appendChild(h("button", { class: "btn sm danger ghost", text: "Retire", onclick: function () {
                typedTakeover("RETIRE", "Final retirement of clone #" + c.clone_id + ". It is stopped for good. It is refused unless it is in no server, every transfer is verified and the replacement is online. Data and the clone record are kept.").then(function (confirm) {
                  if (confirm !== null) post("owner_clone_retire", { clone: String(c.clone_id), confirm: confirm });
                });
              } }));
              list.appendChild(h("article", { class: "cm-bot" + (isNew ? " is-new" : "") + (c.locked ? " is-locked" : "") },
                h("img", { src: c.avatar_url, alt: "", loading: "lazy", width: "44", height: "44" }),
                h("div", { class: "cm-bot-main" },
                  h("div", { class: "cm-bot-title" }, h("strong", { text: c.bot_username || "Unnamed bot" }), pill(c.state || "unknown", c.state === "online" ? "ok" : c.state === "offline" ? "bad" : "warn"), c.locked ? pill("LOCKED", "bad") : pill("UNLOCKED", "ok"), c.park ? pill("PARK ON", "warn") : null, isNew ? pill("New bot", "ok") : null),
                  h("small", { text: "Clone #" + c.clone_id + " · " + (c.servers == null ? "?" : c.servers) + " servers · " + (c.members == null ? "?" : c.members) + " members · seen " + (c.last_heartbeat ? fmt(c.last_heartbeat) : "never") }),
                  (c.warnings || []).map(function (w) { return h("p", { class: "cm-warn", text: w }); }),
                  h("details", null, h("summary", { text: "IDs" }), h("small", { text: "Bot user " + (c.bot_user_id || "?") + " · Application " + (c.application_id || "?") + (r ? " · Owner " + r.owner_id : "") })),
                  acts)));
            });
            if (!list.firstChild) list.appendChild(h("p", { class: "cm-empty", text: cards.length ? "No bot matches that search." : "No clones yet. Add one below." }));
          }
          q.oninput = draw;
          if (cards.length > 5) box.appendChild(q);
          box.appendChild(list);
          function tokenInput(label) { return h("input", { type: "password", autocomplete: "off", spellcheck: "false", placeholder: label, "aria-label": label }); }
          function register(action, word, text, body, verb) {
            var c = typed(word, text); if (c === null) return;
            body.confirm = c;
            api(action, {}, body).then(function (r) { toast(verb + " " + (r.bot_username || "") + ". " + r.note, "ok"); load(); }).catch(fail);
          }
          var tok = tokenInput("Bot token"), rid = h("input", { type: "text", inputmode: "numeric", placeholder: "Clone number", "aria-label": "Clone number" }), rtok = tokenInput("New bot token");
          box.appendChild(h("details", { class: "cm-box" }, h("summary", { text: "Add a bot or replace a token" }),
            h("p", { class: "muted", text: "Tokens are sent once, stored encrypted and never shown again. You need a fresh sign-in from the Security page." }),
            h("h4", { text: "Add a bot" }), h("div", { class: "cm-form" }, tok, h("button", { class: "btn sm", text: "Add bot", onclick: function () {
              var v = tok.value; tok.value = ""; register("owner_clone_register", "REGISTER", "Register a new clone for your account.", { token: v }, "Registered");
            } })),
            h("h4", { text: "Replace a bot's token" }), h("div", { class: "cm-form" }, rid, rtok, h("button", { class: "btn sm ghost", text: "Replace token", onclick: function () {
              var v = rtok.value; rtok.value = ""; register("owner_clone_relink", "RELINK", "Point clone " + rid.value + " at a new bot token. Its data stays.", { clone: rid.value.trim(), token: v }, "Relinked to");
            } }))));
          draw();
          api("owner_clones", {}).then(function (r) { r.rows.forEach(function (x) { rows[x.clone_id] = x; }); draw(); }).catch(fail);
        },
        history: function (box) { timelinePanel(box); },
        more: function (box) {
          box.appendChild(h("div", { class: "cm-box" }, h("h3", { text: "Stop or undo approvals" }), sw("final_retirement"),
            h("div", { class: "cm-actions" },
              h("button", { class: "btn sm ghost", text: "Cancel pending departures", onclick: function () { post("owner_clone_pending_cancel", {}); } }),
              h("button", { class: "btn sm danger ghost", text: "Switch everything off", onclick: function () { post("owner_clone_approvals_revoke", {}); } }))));
          backupsPanel(box);
          mainBotPanel(box);
        }
      };
      if (j.approved_transfers == null) root.appendChild(h("p", { class: "notice", text: "Existing transfer approvals are unavailable." }));
      else if (j.approved_transfers.length) root.appendChild(h("p", { class: "notice", text: "Legacy Discord approvals exist: " +
        j.approved_transfers.map(function (a) { return "clone #" + a.from_clone + " to #" + a.to_clone; }).join(", ") + ". Review and revoke these using /admin clonedata status." }));
      show(tab);
    }
    load();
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



  function dbUsagePage() {
    var out = h("div", null);
    shell("db-usage", out);
    function n(x) { return Math.round(x).toLocaleString(); }
    function mb(x) { return x.toFixed(x < 10 ? 2 : 0) + " MB"; }
    function card(title, head, rows) { out.appendChild(h("div", { class: "card" }, h("h3", { text: title }), table(head, rows))); }
    function queries(title, list) {
      card(title, ["Query", "Est. per day", "Calls per day", "Processes"], list.map(function (x) { return [x.sql, mb(x.mb_day), n(x.calls_day), n(x.procs)]; }));
    }
    loadInto(out, "owner_db_usage", {}, function (j) {
      if (!j.processes.length) { out.appendChild(h("p", { class: "muted", text: "No readings yet. Each process saves its first one 10 minutes after it starts." })); return; }
      out.appendChild(h("p", { class: "muted", text: "Estimates from the built-in query meter, projected to 24 hours. They leave out network overhead, so use Supabase Usage for the real total. Short uptimes give rough figures." }));
      card("Processes reporting", ["Process", "Est. per day", "Calls per day", "Measured", "Last report"], j.processes.map(function (p) {
        return [p.label, mb(p.mb_day), n(p.calls_day), p.hours + " h", p.age < 1800 ? n(p.age / 60) + " min ago" : "stopped (" + n(p.age / 3600) + " h ago)"];
      }));
      queries("Most data", j.by_data);
      queries("Most frequent", j.by_calls);
    });
  }

  function globalSettingsPage() {
    var out = h("div", null), query = "";
    shell("global-settings", out);
    function draw() {
      out.textContent = "";
      var search = h("input", { class: "field", type: "search", placeholder: "Filter setting keys…", "aria-label": "Filter global settings" });
      search.value = query;
      var refresh = h("button", { class: "btn sm", type: "button", text: "Refresh" });
      var body = h("div", null);
      out.appendChild(h("div", { class: "owner-bar" }, search, refresh)); out.appendChild(body);
      function load() {
        query = search.value;
        loadInto(body, "owner_global_settings", { q: query }, function (j) {
          body.appendChild(h("p", { class: "muted", text: j.total + " setting(s). Read-only view; credential-like values are masked." }));
          if (!j.entries.length) { body.appendChild(h("p", { class: "muted", text: "No global settings found." })); return; }
          body.appendChild(table(["Key", "Value", "Updated"], j.entries.map(function (e) { return [e.key, e.value, e.updated_at ? fmt(e.updated_at) : "—"]; })));
        });
      }
      var searchTimer;
      search.addEventListener("input", function () { query = search.value; clearTimeout(searchTimer); searchTimer = setTimeout(load, 300); });
      refresh.addEventListener("click", load); load();
    }
    draw();
  }

  /* ---------- Shared environment variables (same store as /admin envsetup) ---------- */
  function envPage() {
    var out = h("div", null), data = null, selectedGroup = "", selectedName = "", query = "";
    shell("env", out);

    function draw() {
      out.textContent = "";
      loadInto(out, "owner_env", {}, function (j) {
        data = j;
        var groups = j.groups || [];
        if (!groups.length) { out.appendChild(h("p", { class: "muted", text: "No shared variables are available." })); return; }
        if (!selectedGroup || !groups.some(function (g) { return g.name === selectedGroup; })) selectedGroup = groups[0].name;
        var groupSel = h("select", { class: "field", "aria-label": "Variable category" });
        groups.forEach(function (g) { groupSel.appendChild(h("option", { value: g.name, text: g.name + " (" + g.items.length + ")" })); });
        groupSel.value = selectedGroup;
        var search = h("input", { class: "field", type: "search", placeholder: "Search variable name or description…", "aria-label": "Search variables" });
        search.value = query;
        var list = h("div", { class: "owner-env-list" });
        var editor = h("div", { class: "card owner-env-editor" });
        var count = h("p", { class: "muted" });
        var backupInput = h("input", { type: "file", accept: ".json,application/json", hidden: true, "aria-label": "Choose variables backup file" });
        var exportBtn = h("button", { class: "btn sm", type: "button", text: "Export variables" });
        var importBtn = h("button", { class: "btn sm ghost", type: "button", text: "Import variables" });
        exportBtn.addEventListener("click", function () {
          exportBtn.disabled = true; exportBtn.textContent = "Preparing…";
          api("owner_env_export").then(function (backup) {
            var blob = new Blob([JSON.stringify(backup, null, 2)], { type: "application/json" });
            var url = URL.createObjectURL(blob), link = h("a", { href: url, download: "prime-bot-variables-backup.json" });
            document.body.appendChild(link); link.click(); link.remove();
            setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
            toast("Variables backup downloaded. Keep it private: it contains secrets.", "ok");
          }).catch(fail).then(function () { exportBtn.disabled = false; exportBtn.textContent = "Export variables"; });
        });
        importBtn.addEventListener("click", function () { backupInput.click(); });
        backupInput.addEventListener("change", function () {
          var file = backupInput.files && backupInput.files[0]; backupInput.value = "";
          if (!file) return;
          file.text().then(function (raw) {
            var backup;
            try { backup = JSON.parse(raw); } catch (e) { throw new Error("That file is not valid JSON."); }
            var variables = backup && backup.variables;
            var count = variables && typeof variables === "object" && !Array.isArray(variables) ? Object.keys(variables).length : 0;
            if (!count) throw new Error("The backup contains no variables.");
            if (!window.confirm("Import " + count + " variables? Matching saved values will be replaced. This cannot be undone.")) return;
            importBtn.disabled = true; importBtn.textContent = "Importing…";
            return api("owner_env_import", {}, { file: backup }).then(function (r) {
              toast(r.message || "Variables imported.", "ok"); draw();
            }).catch(fail).finally(function () { importBtn.disabled = false; importBtn.textContent = "Import variables"; });
          }).catch(fail);
        });
        var intro = h("div", { class: "card" },
          h("h2", { text: "Shared environment settings" }),
          h("p", { class: "muted", text: "Manage the same shared settings used by /admin envsetup. Changes are saved centrally and shared by the bot, API and clones. Railway-only infrastructure credentials stay protected." }),
          h("div", { class: "owner-bar" }, exportBtn, importBtn, backupInput),
          h("p", { class: "muted", text: "Backups include configured secret values. Store the downloaded file securely and never share it." }),
          h("div", { class: "form-grid" }, field("Category", groupSel), field("Find a variable", search)));
        out.appendChild(intro);
        out.appendChild(h("div", { class: "card" },
          h("div", { class: "owner-bar" }, h("h3", { text: "Choose a variable" }), count),
          list));
        out.appendChild(editor);

        function currentGroup() { return groups.filter(function (g) { return g.name === selectedGroup; })[0] || groups[0]; }
        function currentItem() {
          var g = currentGroup();
          return g && g.items.filter(function (x) { return x.name === selectedName; })[0];
        }
        function renderList() {
          list.textContent = "";
          var g = currentGroup(), q = query.trim().toLowerCase();
          var items = (g ? g.items : []).filter(function (x) {
            return !q || (x.name + " " + x.label).toLowerCase().indexOf(q) !== -1;
          });
          count.textContent = items.length + " of " + (g ? g.items.length : 0) + " variables";
          if (!items.length) {
            list.appendChild(h("p", { class: "muted", text: "No variables match that search in this category." }));
            editor.textContent = "";
            return;
          }
          if (!items.some(function (x) { return x.name === selectedName; })) selectedName = items[0].name;
          items.forEach(function (x) {
            var statusText = x.set ? (x.secret ? "Configured · hidden" : (x.state || "Configured")) : "Not configured";
            var b = h("button", { type: "button", class: "owner-env-item" + (x.name === selectedName ? " active" : ""),
              "aria-pressed": x.name === selectedName ? "true" : "false",
              onclick: function () { selectedName = x.name; renderList(); renderEditor(); } },
              h("span", { class: "owner-env-item-main" }, h("strong", { text: x.label }), h("small", { text: x.name })),
              h("span", { class: "owner-env-item-status" }, h("span", { class: "owner-env-dot" + (x.set ? " set" : "") }), statusText,
                x.restart ? h("small", { text: "Restart needed" }) : null));
            list.appendChild(b);
          });
          renderEditor();
        }
        function renderEditor() {
          var x = currentItem();
          editor.textContent = "";
          if (!x) return;
          var value = h("input", { class: "field", type: x.secret ? "password" : "text",
            placeholder: x.secret && x.set ? "Configured — enter a new value to replace" : "Enter value",
            autocomplete: "new-password", spellcheck: "false" });
          var note = x.secret
            ? "This is a secret. Its current value is never shown. Enter a new value only if you want to replace it."
            : "Enter the full value you want the bots to use.";
          var saveBtn = h("button", { class: "btn", type: "button", text: "Save changes" });
          var testBtn = h("button", { class: "btn sm ghost", type: "button", text: "Test variable", disabled: !x.set });
          var resetBtn = h("button", { class: "btn sm ghost", type: "button", text: "Reset to Railway value", disabled: !x.set });
          editor.appendChild(h("div", { class: "owner-bar" },
            h("div", null, h("h3", { text: x.label }), h("p", { class: "muted", text: x.name }))));
          editor.appendChild(h("p", { class: "muted", text: (x.state || (x.set ? "Configured" : "Not configured")) + (x.restart ? " · A restart is required for this change." : " · Changes apply to running processes where supported.") }));
          if (x.kind === "bool") {
            var yes = h("button", { class: "btn" + (x.on ? "" : " ghost"), type: "button", text: "Yes (on)", "aria-pressed": x.on ? "true" : "false" });
            var no = h("button", { class: "btn" + (x.on ? " ghost" : ""), type: "button", text: "No (off)", "aria-pressed": x.on ? "false" : "true" });
            function setBool(v) {
              yes.disabled = no.disabled = true;
              api("owner_env_save", {}, { name: x.name, value: v ? "1" : "0" }).then(function (r) {
                toast(r.message || "Saved.", "ok"); draw();
              }).catch(fail).then(function () { yes.disabled = no.disabled = false; });
            }
            yes.addEventListener("click", function () { if (!x.on) setBool(true); });
            no.addEventListener("click", function () { if (x.on) setBool(false); });
            editor.appendChild(h("p", { text: "Right now: " + (x.on ? "Yes (on)" : "No (off)") + (x.set ? "" : " (default)") + ". Default is " + (x.default_on ? "Yes" : "No") + "." }));
            editor.appendChild(h("div", { class: "owner-bar" }, yes, no, resetBtn));
            resetBtn.addEventListener("click", function () {
              resetBtn.disabled = true;
              api("owner_env_reset", {}, { name: x.name }).then(function (r) { toast(r.message || "Reset.", "ok"); draw(); }).catch(fail).then(function () { resetBtn.disabled = false; });
            });
            return;
          }
          editor.appendChild(h("label", null, "New value", value));
          editor.appendChild(h("p", { class: "muted", text: note }));
          var testResult = h("p", { class: "muted", text: "Test checks the currently saved value, not unsaved text." });
          editor.appendChild(h("div", { class: "owner-bar" }, saveBtn, testBtn, resetBtn));
          editor.appendChild(testResult);
          testBtn.addEventListener("click", function () {
            testBtn.disabled = true; testBtn.textContent = "Testing…";
            api("owner_env_test", { name: x.name }).then(function (r) {
              var label = r.result === "ok" ? "Test passed: " : r.result === "bad" ? "Test failed: " : "Test result unavailable: ";
              testResult.textContent = label + r.message;
              testResult.className = r.result === "ok" ? "good" : r.result === "bad" ? "bad" : "muted";
              toast(label + r.message, r.result === "ok" ? "ok" : r.result === "bad" ? "bad" : "info");
            }).catch(fail).then(function () { testBtn.disabled = false; testBtn.textContent = "Test variable"; });
          });
          saveBtn.addEventListener("click", function () {
            var raw = value.value.trim();
            if (!raw) { toast("Enter a value before saving.", "bad"); value.focus(); return; }
            saveBtn.disabled = true;
            api("owner_env_save", {}, { name: x.name, value: raw }).then(function (r) {
              toast(r.message || "Saved.", "ok"); draw();
            }).catch(fail).then(function () { saveBtn.disabled = false; });
          });
          resetBtn.addEventListener("click", function () {
            resetBtn.disabled = true;
            api("owner_env_reset", {}, { name: x.name }).then(function (r) {
              toast(r.message || "Reset.", "ok"); draw();
            }).catch(fail).then(function () { resetBtn.disabled = false; });
          });
        }
        groupSel.addEventListener("change", function () { selectedGroup = groupSel.value; selectedName = ""; renderList(); });
        search.addEventListener("input", function () { query = search.value; renderList(); });
        renderList();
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

  /* ---------- Customer Support: requests, consent, enter a customer's dashboard ---------- */
  var SUP_STATUS = { open: "Waiting", in_progress: "In progress", resolved: "Resolved", closed: "Closed" };
  var SUP_CONSENT = { none: "Not authorised", active: "Authorised", expired: "Expired", revoked: "Revoked", closed: "Closed" };
  var SUP_END = { exit: "left", expired: "expired", consent_ended: "consent ended", revoked_by_customer: "revoked by customer", revoked_by_owner: "ended by you", superseded: "replaced by a newer session", owner_lost_access: "owner access lost" };

  function supportPage() {
    var box = h("div", null), detail = h("div", null);
    var status = h("select", { "aria-label": "Filter by status" }, [["live", "Open requests"], ["all", "Everything"], ["open", "Waiting"], ["in_progress", "In progress"], ["resolved", "Resolved"], ["closed", "Closed"]].map(function (o) { return h("option", { value: o[0], text: o[1] }); }));
    var search = h("input", { type: "text", class: "search", placeholder: "Search customer, server, bot or text", "aria-label": "Search support requests", autocomplete: "off" });
    var timer = null;
    var testGuild = h("input", { type: "text", inputmode: "numeric", placeholder: "Test server ID", "aria-label": "Test server ID" });
    var testClone = h("input", { type: "text", inputmode: "numeric", placeholder: "Clone ID (optional)", "aria-label": "Clone ID (optional)" });
    var testStart = h("button", { class: "btn sm", type: "button", text: "Start 30-minute test session" });
    testStart.addEventListener("click", function () {
      var gid = testGuild.value.trim(), cid = testClone.value.trim();
      if (!/^\d{17,20}$/.test(gid)) { toast("Enter a valid Discord server ID.", "bad"); return; }
      if (cid && !/^\d{1,10}$/.test(cid)) { toast("Clone ID must be numeric, or leave it blank for the main bot.", "bad"); return; }
      testStart.disabled = true;
      api("owner_support_test_start", {}, { guild_id: gid, clone_id: cid }).then(function (j) {
        toast("Test support session started. It expires in 30 minutes.", "ok");
        return window.DashOwnerHost.enterSupport(j);
      }).catch(function (e) { testStart.disabled = false; fail(e); });
    });
    var testCard = h("div", { class: "card" },
      h("h3", { text: "Test your own server" }),
      h("p", { class: "muted", text: "Owner-only shortcut. Enter a server where the selected bot is already installed. Starts an audited 30-minute test session without customer consent. Normal customer requests still require explicit consent." }),
      h("div", { class: "owner-bar" }, testGuild, testClone, testStart));
    shell("support", h("div", null, testCard, h("div", { class: "owner-bar" }, status, search, rowBtn("Refresh", function () { load(); })), box, detail));

    function pill(text, cls) { return h("span", { class: "pill " + (cls || ""), text: text }); }
    function access(r) {
      var ok = r.consent === "active";
      var b = h("button", { class: "btn sm", type: "button", text: "Access Dashboard", disabled: !ok, title: ok ? "Open this customer's dashboard in support mode" : "The administrator has not authorised access (or it ended)." });
      b.addEventListener("click", function () {
        b.disabled = true;
        api("owner_support_start", {}, { request_id: r.id }).then(function (j) { return window.DashOwnerHost.enterSupport(j); })
          .catch(function (e) { b.disabled = !ok; if (e.payload && e.payload.code === "stepup_required") toast("Confirm it's you first: Security page, then try again.", "bad"); else fail(e); });
      });
      return b;
    }
    function load() {
      loadInto(box, "owner_support_requests", { status: status.value, q: search.value.trim() }, function (j) {
        if (!j.requests.length) { box.appendChild(h("div", { class: "card empty" }, h("h3", { text: "No requests" }), h("p", { class: "muted", text: "When a server administrator asks for setup help it appears here." }))); return; }
        box.appendChild(table(["Customer", "Server", "Bot", "Requested", "Request", "Status", "Consent", "Last activity", ""], j.requests.map(function (r) {
          return [r.customer_name + " (" + r.customer_id + ")", r.guild_name + " (" + r.guild_id + ")", r.bot_name + (r.clone_id ? " (clone #" + r.clone_id + ")" : ""), fmt(r.created_at),
            r.description.length > 90 ? r.description.slice(0, 90) + "\u2026" : r.description,
            pill(SUP_STATUS[r.status] || r.status, r.status === "in_progress" ? "ok" : r.status === "open" ? "warn" : ""),
            pill(SUP_CONSENT[r.consent] || r.consent, r.consent === "active" ? "ok" : r.consent === "none" ? "warn" : "bad"), fmt(r.last_activity_at),
            h("div", { class: "owner-bar" }, access(r), rowBtn("Details", function () { show(r.id); }))];
        })));
        if (j.next) box.appendChild(h("p", { class: "muted", text: "Showing the newest 50. Narrow the search to see older ones." }));
      });
    }
    function show(id) {
      loadInto(detail, "owner_support_request", { id: id }, function (j) {
        var r = j.request;
        detail.appendChild(h("div", { class: "card" }, h("h3", { text: "Request #" + r.id }),
          kv([["Customer", r.customer_name + " (" + r.customer_id + ")"], ["Server", r.guild_name + " (" + r.guild_id + ")"], ["Bot", r.bot_name + (r.clone_id ? " (clone #" + r.clone_id + ")" : "")],
            ["Status", SUP_STATUS[r.status] || r.status], ["Consent", SUP_CONSENT[r.consent] + (r.consent_expires_at ? " until " + fmt(r.consent_expires_at) : "")], ["Requested", fmt(r.created_at)]]),
          h("p", { text: r.description }),
          h("div", { class: "owner-bar" },
            rowBtn("End live sessions", function () { api("owner_support_end", {}, { request_id: r.id }).then(function (x) { toast("Ended " + x.ended + " session(s)."); show(id); load(); }).catch(fail); }),
            rowBtn("Mark resolved", function () { api("owner_support_status", {}, { request_id: r.id, status: "resolved" }).then(function () { toast("Marked resolved."); show(id); load(); }).catch(fail); }),
            rowBtn("Close", function () { api("owner_support_status", {}, { request_id: r.id, status: "closed" }).then(function () { toast("Closed."); show(id); load(); }).catch(fail); }))));
        if (j.sessions.length) detail.appendChild(h("div", { class: "card" }, h("h3", { text: "Sessions" }), table(["Started", "Expires", "Ended", "Why"], j.sessions.map(function (x) {
          return [fmt(x.started_at), fmt(x.expires_at), x.ended_at ? fmt(x.ended_at) : "still active", x.end_reason ? (SUP_END[x.end_reason] || x.end_reason) : ""];
        }))));
        detail.appendChild(h("div", { class: "card" }, h("h3", { text: "Audit trail" }), j.audit.length ? table(["When", "Event", "What", "Result", "Changes (before \u2192 after)"], j.audit.map(function (a) {
          var ch = Object.keys(a.changes || {}).map(function (k) { return k + ": " + JSON.stringify(a.changes[k].from) + " \u2192 " + JSON.stringify(a.changes[k].to); }).join("; ");
          return [fmt(a.created_at), a.event.replace(/_/g, " "), (a.action || (a.detail && a.detail.reason) || "") + (a.module ? " (" + a.module + ")" : ""), a.result, ch];
        })) : h("p", { class: "muted", text: "Nothing recorded yet." })));
        detail.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    }
    status.addEventListener("change", load);
    search.addEventListener("input", function () { clearTimeout(timer); timer = setTimeout(load, 300); });
    load();
  }

  window.DashOwner = {
    render: function (sub) {
      var page = PAGES.filter(function (p) { return p.id === (sub || "") && allowed(p); })[0];
      if (!page) { location.hash = "#/owner"; return; }
      ({ "": overview, health: health, servers: servers, recovery: recovery, users: users, payments: payments, audit: audit, security: security,
        controls: controls, blacklist: blacklist, premium: premium, announce: announce, feedback: feedback, logs: logs, config: config, env: envPage,
        ads: ads, bump: bump, watchlist: watchlist, reports: reports, msgreports: msgReports, status: statusPage, honeypot: honeypot, scamshield: scamshield,
        helpers: helpersPage, support: supportPage, visitors: visitorsPage, clones: clonesPage, builds: buildsPage, database: databasePage, "global-settings": globalSettingsPage, "db-usage": dbUsagePage })[page.id]();
    }
  };
})();
