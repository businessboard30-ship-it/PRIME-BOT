/* Dashboard theme: Auto / Light / Dark, plus a colour style (single-colour palettes and "mix" styles that keep the top bar and
   sidebar in one scheme and the page in the other). Loaded in <head> (before first paint) so there is no dark flash.
   The only things stored in the browser are display preferences under "primebot.dash.theme" and "primebot.dash.look" (never a secret). */
(function () {
  "use strict";
  var KEY = "primebot.dash.theme", MODES = ["auto", "light", "dark"], LABEL = { auto: "Auto", light: "Light", dark: "Dark" };
  var LOOK_KEY = "primebot.dash.look";
  // content = the scheme the page is locked to; chrome = the scheme of the top bar and sidebar; bar = browser toolbar colour
  var LOOKS = [
    { id: "classic", label: "Classic", group: "Single colour" },
    { id: "ocean", label: "Ocean", group: "Single colour" },
    { id: "forest", label: "Forest", group: "Single colour" },
    { id: "sunset", label: "Sunset", group: "Single colour" },
    { id: "rose", label: "Rose", group: "Single colour" },
    { id: "violet", label: "Violet", group: "Single colour" },
    { id: "mix-midnight", label: "Midnight mix", group: "Mixed (bars and page differ)", content: "light", chrome: "dark", bar: "#14161c" },
    { id: "mix-ocean", label: "Ocean mix", group: "Mixed (bars and page differ)", content: "light", chrome: "dark", bar: "#0e1a2b" },
    { id: "mix-forest", label: "Forest mix", group: "Mixed (bars and page differ)", content: "light", chrome: "dark", bar: "#0f2119" },
    { id: "mix-sunset", label: "Sunset mix", group: "Mixed (bars and page differ)", content: "light", chrome: "dark", bar: "#231611" },
    { id: "mix-daylight", label: "Daylight mix", group: "Mixed (bars and page differ)", content: "dark", chrome: "light", bar: "#ffffff" }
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
    var mode = read(), look = readLook(), mixed = !!look.content;
    var eff = mixed ? look.content : resolve(mode);
    root.setAttribute("data-theme", eff);
    root.setAttribute("data-look", look.id);
    if (mixed) root.setAttribute("data-chrome", look.chrome); else root.removeAttribute("data-chrome");
    root.setAttribute("data-theme-mode", mode);
    var scheme = document.getElementById("metaScheme"), tc = document.getElementById("metaTheme");
    if (scheme) scheme.setAttribute("content", eff);
    if (tc) tc.setAttribute("content", mixed ? look.bar : (eff === "light" ? "#ffffff" : "#121212"));
    var b = document.getElementById("themeBtn");
    if (b) {
      b.disabled = mixed;
      b.textContent = mixed ? "Theme: Mixed" : "Theme: " + LABEL[mode];
      b.setAttribute("aria-label", mixed ? "Light and dark are set by the mixed style. Pick another style to change them."
                                         : "Colour theme: " + LABEL[mode] + ". Activate to change.");
    }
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
    var b = document.getElementById("themeBtn");
    if (b) b.addEventListener("click", next);
    buildPicker(); paint();
  });
})();
