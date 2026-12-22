/* Dashboard theme: Auto / Light / Dark plus complete dashboard-wide colour palettes. Loaded in <head> (before first paint) so there is no dark flash.
   The only things stored in the browser are display preferences under "primebot.dash.theme" and "primebot.dash.look" (never a secret). */
(function () {
  "use strict";
  var KEY = "primebot.dash.theme", MODES = ["auto", "light", "dark"], LABEL = { auto: "Auto", light: "Light", dark: "Dark" };
  var LOOK_KEY = "primebot.dash.look";
  var LOOKS = [
    { id: "classic", label: "Classic", group: "Full dashboard" },
    { id: "ocean", label: "Ocean", group: "Full dashboard" },
    { id: "forest", label: "Forest", group: "Full dashboard" },
    { id: "sunset", label: "Sunset", group: "Full dashboard" },
    { id: "rose", label: "Rose", group: "Full dashboard" },
    { id: "violet", label: "Violet", group: "Full dashboard" },
    { id: "mix-midnight", label: "Midnight", group: "Full dashboard" },
    { id: "mix-ocean", label: "Ocean Night", group: "Full dashboard" },
    { id: "mix-forest", label: "Forest Night", group: "Full dashboard" },
    { id: "mix-sunset", label: "Sunset Night", group: "Full dashboard" },
    { id: "mix-daylight", label: "Daylight", group: "Full dashboard" }
  ];
  function lookById(id) { for (var i = 0; i < LOOKS.length; i++) if (LOOKS[i].id === id) return LOOKS[i]; return LOOKS[0]; }
  function readLook() { try { return lookById(localStorage.getItem(LOOK_KEY)); } catch (e) { return LOOKS[0]; } }
  var root = document.documentElement;
  var mq = window.matchMedia ? window.matchMedia("(prefers-color-scheme: light)") : null;

  function read() {
    try { var v = localStorage.getItem(KEY); return MODES.indexOf(v) >= 0 ? v : "light"; } catch (e) { return "light"; }
  }
  function resolve(mode) { return mode === "auto" ? (mq && mq.matches ? "light" : "dark") : mode; }

  function paint() {
    var mode = read(), look = readLook();
    var eff = resolve(mode);
    root.setAttribute("data-theme", eff);
    root.setAttribute("data-look", look.id);
    root.setAttribute("data-theme-mode", mode);
    var scheme = document.getElementById("metaScheme"), tc = document.getElementById("metaTheme");
    if (scheme) scheme.setAttribute("content", eff);
    if (tc) tc.setAttribute("content", eff === "light" ? "#ffffff" : "#121212");
    var b = document.getElementById("themeBtn");
    if (b) {
      b.disabled = false;
      b.setAttribute("aria-label", "Theme. Display mode: " + LABEL[mode] + ", colour style: " + look.label);
    }
    document.querySelectorAll("#themePanel [data-mode]").forEach(function (m) { m.setAttribute("aria-pressed", String(m.getAttribute("data-mode") === mode)); });
    var sel = document.getElementById("lookSel");
    if (sel && sel.value !== look.id) sel.value = look.id;
    try { window.dispatchEvent(new Event("pb-theme")); } catch (e) { /* old browsers */ }
  }
  function set(mode) {
    if (MODES.indexOf(mode) < 0) return;
    try { localStorage.setItem(KEY, mode); } catch (e) { /* storage blocked: still applies for this page view */ }
    paint();
  }
  function setLook(id) {
    var look = lookById(id);
    try { localStorage.setItem(LOOK_KEY, look.id); } catch (e) { /* storage blocked: still applies for this page view */ }
    paint();
  }
  function buildPicker() {
    var sel = document.getElementById("lookSel");
    if (!sel || sel.options.length) return;
    var groups = {};
    LOOKS.forEach(function (l) {
      var g = groups[l.group];
      if (!g) { g = document.createElement("optgroup"); g.label = l.group; groups[l.group] = g; sel.appendChild(g); }
      var o = document.createElement("option"); o.value = l.id; o.textContent = l.label; g.appendChild(o);
    });
    sel.value = readLook().id;
    sel.addEventListener("change", function () { setLook(sel.value); });
  }
  function next() { var m = read(); set(MODES[(MODES.indexOf(m) + 1) % MODES.length]); }

  window.PBTheme = { get: read, set: set, next: next, looks: LOOKS, getLook: function () { return readLook().id; }, setLook: setLook, resolved: function () { return resolve(read()); } };
  paint();
  if (mq) { var on = function () { if (read() === "auto") paint(); }; if (mq.addEventListener) mq.addEventListener("change", on); else if (mq.addListener) mq.addListener(on); }
  document.addEventListener("DOMContentLoaded", function () {
    var b = document.getElementById("themeBtn"), panel = document.getElementById("themePanel"), menu = document.getElementById("themeMenu");
    function open(on) { panel.hidden = !on; b.setAttribute("aria-expanded", String(on)); }
    if (b && panel && menu) {
      b.addEventListener("click", function () { open(panel.hidden); });
      panel.addEventListener("click", function (e) { var m = e.target.getAttribute("data-mode"); if (m) set(m); });
      document.addEventListener("click", function (e) { if (!menu.contains(e.target)) open(false); });
      document.addEventListener("keydown", function (e) { if (e.key === "Escape" && !panel.hidden) { open(false); b.focus(); } });
    }
    buildPicker(); paint();
  });
})();
