// Run: npm i jsdom (anywhere) then NODE_PATH=<that node_modules> node tests/frontend/support_mode_smoke.js
const { JSDOM } = require("jsdom"); const fs = require("fs");
const root = require("path").join(__dirname, "..", "..", "dashboard") + "/";
const html = fs.readFileSync(root + "index.html", "utf8").replace(/<script[^>]*src=[^>]*><\/script>/g, "");
const results = [];
function ok(c, m) { results.push((c ? "PASS " : "FAIL ") + m); if (!c) process.exitCode = 1; }
const SCHEMA = { ok: true, categories: ["Onboarding"], modules: [] };
const SUP = { id: "sess1", request_id: "4", guild_id: "111", guild_name: "Guild111", clone_id: 7, bot_name: "Cloney", customer_id: "6", customer_name: "alice", owner_name: "boss", seconds_left: 3000 };
async function run(name, sessionSup, localSid, handler, check) {
  const dom = new JSDOM(html, { url: "https://dash.test/#/", runScripts: "outside-only", pretendToBeVisual: true });
  const w = dom.window; const calls = [];
  w.matchMedia = w.matchMedia || (() => ({ matches: false, addEventListener() {}, addListener() {} }));
  if (sessionSup) w.sessionStorage.setItem("primebot.dash.support", sessionSup);
  if (localSid) w.localStorage.setItem("primebot.dash.session", localSid);
  w.scrollTo = () => {}; w.Element.prototype.scrollIntoView = () => {};
  w.fetch = async (url, opts = {}) => {
    const u = new URL(url); const action = u.searchParams.get("action"); const auth = (opts.headers || {}).Authorization;
    calls.push({ action, auth, method: opts.method || "GET", url: String(url) });
    const r = handler(action, auth, opts); return { status: r.status, ok: r.status < 400, json: async () => r.body };
  };
  w.eval(fs.readFileSync(root + "assets/config.js", "utf8")); w.eval(fs.readFileSync(root + "assets/dash.js", "utf8"));
  await new Promise(r => setTimeout(r, 400));
  await check(w, calls); w.close();
}
(async () => {
  const ME_SUP = { ok: true, user: { id: "77", username: "boss (owner support)", avatar_url: "" }, servers: [{ id: "111", name: "Guild111", icon_url: null, bot_present: true, clones: [] }], is_owner: false, owner_sections: [], support: SUP };
  const ME_OWN = { ok: true, user: { id: "77", username: "boss", avatar_url: "" }, servers: [], is_owner: true, owner_sections: ["access"], unread: 0 };
  // 1. reload inside support mode: banner shows, uses the SUPPORT bearer, never the owner's
  await run("banner", "SUPSID", "OWNERSID", (a, auth) => a === "schema" ? { status: 200, body: SCHEMA } : a === "me" ? { status: 200, body: auth === "Bearer SUPSID" ? ME_SUP : ME_OWN }
      : { status: 200, body: { ok: true, guild: { id: "111", name: "Guild111", modules: [], premium: false }, channels: {}, roles: [] } }, async (w, calls) => {
    const b = w.document.getElementById("support-banner");
    ok(!!b, "banner is rendered"); const t = b ? b.textContent : "";
    ok(/OWNER SUPPORT MODE ACTIVE/.test(t), "banner says OWNER SUPPORT MODE ACTIVE");
    ok(/Guild111 \(111\)/.test(t) && /Cloney \(clone #7\)/.test(t) && /alice \(6\)/.test(t), "banner shows server, bot/clone and customer identity");
    ok(/Exit Support Mode/.test(t) && /left/.test(t), "banner has Exit button and countdown");
    ok(w.document.body.classList.contains("in-support"), "body marked in-support");
    await new Promise(r => setTimeout(r, 300));
    const navHrefs = [...w.document.querySelectorAll(".nav a")].map(a => a.getAttribute("href") || "");
    ok(["members", "bans", "timeouts", "roles", "channels", "cleanup"].every(m => navHrefs.some(h => h.endsWith("/" + m))), "support mode: server administration pages are in the nav");
    ok(!navHrefs.some(h => /\/(billing|xp|warns|tickethistory|audit)$/.test(h)), "support mode: billing/xp/warns/tickets/audit stay hidden");
    ok(/Server management/.test(w.document.body.textContent) && /Member manager/.test(w.document.body.textContent), "support mode: overview shows the Server management buttons");
    ok(calls.filter(c => c.action !== "schema").every(c => c.auth === "Bearer SUPSID"), "every API call used the support session, never the owner's");
    ok(!/Owner|My account|Developer/.test(w.document.getElementById("hdrRight").textContent.replace("Owner support mode", "")), "owner/account links hidden in support mode");
  });
  // 2. the server ends the session (revoked): owner returns to THEIR OWN session, is not signed out
  await run("revoked", "SUPSID", "OWNERSID", (a, auth) => a === "schema" ? { status: 200, body: SCHEMA }
      : a === "me" && auth === "Bearer SUPSID" && !globalThis.__ended ? (globalThis.__ended = 1, { status: 200, body: ME_SUP })
      : auth === "Bearer SUPSID" ? { status: 401, body: { ok: false, code: "support_ended", message: "The administrator revoked support access." } }
      : a === "me" ? { status: 200, body: ME_OWN } : { status: 200, body: { ok: true } }, async (w, calls) => {
    ok(calls.some(c => c.auth === "Bearer SUPSID"), "revoked: started in support mode");
    await w.eval(`(function(){ var x = new XMLHttpRequest(); })()`);
    // trigger any call: the banner's own timer or a navigation; use Exit-less path by dispatching hashchange
    ok(!w.document.getElementById("support-banner"), "revoked: banner removed after 401 support_ended");
    ok(w.sessionStorage.getItem("primebot.dash.support") === null, "revoked: support session id dropped from sessionStorage");
    ok(w.localStorage.getItem("primebot.dash.session") === "OWNERSID", "revoked: owner's own session NOT signed out");
    ok(/owner\/support/.test(w.location.hash), "revoked: owner sent back to Customer Support");
  });
  // 3. Exit button
  globalThis.__ended = 0; let exited = false;
  await run("exit", "SUPSID", "OWNERSID", (a, auth, opts) => { if (a === "schema") return { status: 200, body: SCHEMA };
      if (a === "support_exit") { exited = true; return { status: 200, body: { ok: true } }; }
      if (a === "me") return { status: 200, body: auth === "Bearer SUPSID" && !exited ? ME_SUP : ME_OWN };
      return { status: 200, body: { ok: true, guild: { id: "111", name: "Guild111", modules: [] } } }; }, async (w, calls) => {
    w.document.querySelector(".sb-exit").click(); await new Promise(r => setTimeout(r, 500));
    ok(calls.some(c => c.action === "support_exit" && c.auth === "Bearer SUPSID" && c.method === "POST"), "exit: POST support_exit sent with the support session");
    ok(!w.document.getElementById("support-banner"), "exit: banner removed");
    ok(w.localStorage.getItem("primebot.dash.session") === "OWNERSID" && w.sessionStorage.getItem("primebot.dash.support") === null, "exit: back on the owner's own session");
  });
  // 4. support mode refuses to show another server
  await run("fence", "SUPSID", "OWNERSID", (a, auth) => a === "schema" ? { status: 200, body: SCHEMA } : a === "me" ? { status: 200, body: ME_SUP } : { status: 200, body: { ok: true, guild: { id: "111", name: "Guild111", modules: [] }, channels: {}, roles: [] } }, async (w) => {
    w.location.hash = "#/g/222"; await new Promise(r => setTimeout(r, 300));
    ok(/g\/111/.test(w.location.hash) && /c\/7\//.test(w.location.hash), "fence: other server bounced back to the support server (on its clone path)");
    w.location.hash = "#/owner"; await new Promise(r => setTimeout(r, 300));
    ok(!/owner/.test(w.location.hash), "fence: #/owner not reachable in support mode");
    w.location.hash = "#/me"; await new Promise(r => setTimeout(r, 300));
    ok(!/#\/me/.test(w.location.hash), "fence: #/me not reachable in support mode");
  });
  // 5. a normal admin sees no banner and the Setup help page renders
  await run("normal", null, "CUSTSID", (a) => a === "schema" ? { status: 200, body: SCHEMA } : a === "me" ? { status: 200, body: { ok: true, user: { id: "6", username: "alice", avatar_url: "" }, servers: [{ id: "111", name: "Guild111", bot_present: true, clones: [] }], owner_sections: [] } }
      : a === "support_status" ? { status: 200, body: { ok: true, request: null, limits: { description_max: 1500, consent_default_hours: 24, consent_max_hours: 72, session_minutes: 60 }, sessions: [], activity: [] } }
      : { status: 200, body: { ok: true, guild: { id: "111", name: "Guild111", modules: [], premium: false }, channels: {}, roles: [] } }, async (w) => {
    ok(!w.document.getElementById("support-banner"), "normal: no banner for a normal administrator");
    w.location.hash = "#/g/111/support"; await new Promise(r => setTimeout(r, 500));
    ok(/Setup help/.test(w.document.body.textContent) && !!w.document.querySelector("textarea"), "normal: Setup help page renders with the request form");
    ok(!!w.document.querySelector('a[href="#/g/111/support"]'), "normal: Setup help is in the server nav");
  });
  console.log(results.join("\n"));
})();
