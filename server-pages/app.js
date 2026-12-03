// My Server Site: renders one public server page. All server text goes in with textContent, never as HTML.
"use strict";

const page = document.getElementById("page");
const fx = document.getElementById("fx");

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}

function link(label, url, cls) {
  const a = el("a", label, cls);
  if (String(url).startsWith("https://")) a.href = url;
  a.rel = "noopener noreferrer nofollow";
  a.target = "_blank";
  return a;
}

function section(title, ...children) {
  const s = el("section");
  s.append(el("h2", title), ...children);
  return s;
}

function state(message) {
  page.replaceChildren(el("p", message, "state"));
}

function animate(a) {
  document.body.className = "enter-" + a.entrance;
  const motion = { stars: "twinkle", snow: "fall", rain: "fall", bubbles: "rise", confetti: "spin", aurora: "aurora", custom: a.motion }[a.effect];
  fx.replaceChildren();
  if (!motion) return;
  fx.className = "p-" + a.effect;
  const count = a.effect === "aurora" ? 3 : a.amount * (a.effect === "rain" ? 24 : 12);
  const base = { rain: 3, aurora: 40, twinkle: 12 }[a.effect] || 22;
  for (let n = 0; n < count; n++) {
    const p = el("i", a.effect === "custom" ? a.symbol : "");
    const duration = (base / a.speed) * (0.7 + Math.random() * 0.8);
    p.style.left = (a.effect === "drift" ? 0 : Math.random() * 100) + "%";
    // Falling, rising and drifting particles are moved by the animation; the rest stay where they are placed.
    p.style.top = ["twinkle", "drift", "aurora"].includes(motion) ? Math.random() * 90 + "%" : "0";
    p.style.setProperty("--motion", motion);
    p.style.setProperty("--dur", duration.toFixed(2) + "s");
    p.style.setProperty("--delay", (-Math.random() * duration).toFixed(2) + "s");
    p.style.setProperty("--size", (3 + Math.random() * 4).toFixed(1) + "px");
    fx.append(p);
  }
}

function render(d) {
  const root = document.documentElement.style;
  const t = d.theme;
  for (const [name, value] of Object.entries({ bg: t.bg, surface: t.surface, text: t.text, muted: t.muted, accent: t.accent, on: t.on_accent, font: t.font })) {
    root.setProperty("--" + name, value);
  }
  document.title = d.name + " · My Server Site";

  const header = el("header");
  if (d.icon) {
    const img = el("img", "", "icon");
    img.src = d.icon;
    img.alt = "";
    header.append(img);
  }
  header.append(el("h1", d.name));
  if (d.tagline) header.append(el("p", d.tagline));
  header.append(el("div", d.members.toLocaleString() + " members", "muted"));
  if (d.join_url) header.append(link("Join server", d.join_url, "btn"));
  if (d.socials && d.socials.length) {
    const row = el("nav", "", "socials");
    row.append(...d.socials.map((s) => link(s.label, s.url, "social s-" + s.id)));
    header.append(row);
  }
  const parts = [header];

  if (d.about) parts.push(section("About", el("p", d.about, "pre")));
  if (d.posts.length) {
    parts.push(section("Announcements", ...d.posts.map((post) => {
      const a = el("article");
      a.append(el("h3", (post.pinned ? "📌 " : "") + post.title));
      if (post.at) a.append(el("time", new Date(post.at).toLocaleDateString()));
      a.append(el("p", post.body, "pre"));
      return a;
    })));
  }
  if (d.links.length) {
    const box = el("div", "", "links");
    box.append(...d.links.map((l) => link(l.label, l.url)));
    parts.push(section("Links", box));
  }
  if (d.extra_body) parts.push(section(d.extra_title || "More", el("p", d.extra_body, "pre")));
  if (d.terms) {
    const box = el("details");
    box.append(el("summary", "Terms and rules"), el("p", d.terms, "pre"));
    const s = el("section");
    s.append(box);
    parts.push(s);
  }
  parts.push(el("footer", "My Server Site · powered by PRIME-BOT"));
  page.replaceChildren(...parts);
  animate(d.animation);
}

async function main() {
  const match = location.pathname.match(/^\/s\/([a-z0-9-]{3,32})\/?$/i);
  if (!match) {
    document.title = "My Server Site";
    return state("My Server Site: open a server's link to see its page.");
  }
  try {
    const config = await (await fetch("/config.json")).json();
    const res = await fetch(config.api_base.replace(/\/$/, "") + "/api/server_page?slug=" + encodeURIComponent(match[1].toLowerCase()));
    if (res.status === 404) return state("This page doesn't exist or isn't published.");
    if (!res.ok) throw new Error(res.status);
    render((await res.json()).page);
  } catch (err) {
    console.error(err);
    state("Couldn't load this page. Try again in a minute.");
  }
}

main();
