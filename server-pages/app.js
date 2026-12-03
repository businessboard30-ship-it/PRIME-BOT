// My Server Site: renders one public server page. All server text goes in with textContent, never as HTML.
"use strict";

const page = document.getElementById("page");
const fx = document.getElementById("fx");
const NS = "http://www.w3.org/2000/svg";
const ICONS = {
  discord: "M20 5a17 17 0 0 0-4.200-1.300l-.5 1a15 15 0 0 0-4.600 0l-.5-1A17 17 0 0 0 6 5C3.300 9 2.600 13 3 17a17 17 0 0 0 5.200 2.600l1.100-1.800a11 11 0 0 1-1.700-.8l.4-.3a12 12 0 0 0 10 0l.4.300c-.5.300-1.100.6-1.700.8l1.100 1.800A17 17 0 0 0 21 17c.5-4.600-.8-8.600-1-12z",
  users: "M9 11a3.500 3.500 0 1 0 0-7 3.500 3.500 0 0 0 0 7zM2 20a7 7 0 0 1 14 0M16 4.500a3.500 3.500 0 0 1 0 7M18 14a7 7 0 0 1 4 6",
  mega: "M3 11v3l12 5V6zM15 9a4 4 0 0 1 0 6M6 14l1 6h3l-1-5",
  link: "M10 14a5 5 0 0 0 7 0l3-3a5 5 0 0 0-7-7l-1 1M14 10a5 5 0 0 0-7 0l-3 3a5 5 0 0 0 7 7l1-1",
  bars: "M5 20V10M12 20V4M19 20v-7",
  arrow: "M5 12h14M13 6l6 6-6 6",
  chev: "M9 6l6 6-6 6",
  info: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 8h.01M11 12h1v5h1",
  doc: "M6 3h9l4 4v14H6zM14 3v5h5M9 13h6M9 17h6",
  star: "M12 2l3 7 7 .6-5.300 4.700 1.600 7.200L12 17.800 5.700 21.500l1.600-7.200L2 9.600 9 9z",
  check: "M5 12l5 5 9-10",
  pad: "M6 7h12a4 4 0 0 1 4 4v1a4 4 0 0 1-4 4h-1l-2-2h-6l-2 2H6a4 4 0 0 1-4-4v-1a4 4 0 0 1 4-4zM7 10v4M5 12h4M16 11h.01M18 13h.01",
  shield: "M12 3l8 3v6c0 5-3.500 8-8 9-4.500-1-8-4-8-9V6z",
  bolt: "M13 2L4 14h7l-1 8 9-12h-7z",
  globe: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM3 12h18M12 3c3 3 3 15 0 18M12 3c-3 3-3 15 0 18",
};

function el(tag, text, cls) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (cls) node.className = cls;
  return node;
}

function icon(name, cls) {
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("class", (cls ? cls + " " : "") + (name === "discord" ? "fill" : ""));
  const p = document.createElementNS(NS, "path");
  p.setAttribute("d", ICONS[name]);
  svg.append(p);
  return svg;
}

function link(label, url, cls) {
  const a = el("a", label, cls);
  if (String(url).startsWith("https://")) a.href = url;
  a.rel = "noopener noreferrer nofollow";
  a.target = "_blank";
  return a;
}

function titled(name, title) {
  const h = el("h2", "", "h");
  h.append(icon(name, "chip"), el("span", title));
  return h;
}

function card(id, ...children) {
  const s = el("section", "", "card");
  if (id) s.id = id;
  s.append(...children);
  return s;
}

function state(message) {
  page.replaceChildren(el("p", message, "state"));
}

function mountains() {
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", "0 0 460 230");
  svg.setAttribute("class", "mtn");
  svg.setAttribute("aria-hidden", "true");
  const layers = [
    ["M0 230L40 176l38-26 34 18 52-70 30 24 46-84 40 62 34-30 56 74 40-20 50 56 40 20v50z", "ridge back"],
    ["M0 230L60 190l44-34 40 22 60-92 36 40 50-70 56 86 44-28 60 76 40 30v50z", "ridge mid"],
    ["M0 230L30 206l50-20 46 24 64-58 40 36 62-54 52 62 46-26 70 40v46z", "ridge front"],
  ];
  layers.forEach(([d, cls]) => {
    const p = document.createElementNS(NS, "path");
    p.setAttribute("d", d);
    p.setAttribute("class", cls);
    svg.append(p);
  });
  return svg;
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

function iconBox(d, cls) {
  const box = el("div", "", cls);
  if (d.icon) {
    const img = el("img");
    img.src = d.icon;
    img.alt = "";
    box.append(img);
  } else {
    box.append(el("b", (d.name || "?").trim().charAt(0).toUpperCase()));
  }
  return box;
}

function joinButton(d, label, cls) {
  const a = d.join_url ? link("", d.join_url, "btn " + cls) : el("span", "", "btn off " + cls);
  a.append(icon("discord"), el("span", d.join_url ? label : "Invite not set"));
  if (d.join_url) a.append(icon("arrow"));
  return a;
}

function render(d) {
  const root = document.documentElement.style;
  const t = d.theme;
  for (const [name, value] of Object.entries({ bg: t.bg, surface: t.surface, text: t.text, muted: t.muted, accent: t.accent, on: t.on_accent, font: t.font })) {
    root.setProperty("--" + name, value);
  }
  document.title = d.name + " · My Server Site";

  // Top bar
  const bar = el("header", "", "bar");
  const brand = el("a", "", "brand");
  brand.href = "#top";
  brand.append(iconBox(d, "mini"), el("span", d.name));
  const menu = el("nav", "", "menu");
  const items = [["Home", "top"]];
  if (d.about) items.push(["About", "about"]);
  if (d.posts.length) items.push(["Announcements", "news"]);
  if (d.links.length || (d.socials && d.socials.length)) items.push(["Links", "links"]);
  items.forEach(([label, id], i) => {
    const a = el("a", label, i === 0 ? "on" : "");
    a.href = "#" + id;
    menu.append(a);
  });
  bar.append(brand, menu);
  if (d.join_url) bar.append(joinButton(d, "Join Discord", "dark small"));

  // Hero
  const hero = el("section", "", "hero");
  hero.id = "top";
  const text = el("div", "", "hero-text");
  text.append(el("h1", d.name), el("p", d.tagline || "", "tag"));
  if (d.about) text.append(el("p", d.about.split("\n")[0].slice(0, 160), "lead"));
  const pills = el("div", "", "pills");
  const members = el("span", "", "pill");
  members.append(icon("users"), el("span", d.members.toLocaleString() + " Members"));
  const copy = el("button", "", "pill copy");
  copy.type = "button";
  copy.append(icon("link"), el("span", "Copy link"));
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(location.href);
      copy.lastChild.textContent = "Link copied";
    } catch (err) {
      copy.lastChild.textContent = location.href;
    }
    setTimeout(() => { copy.lastChild.textContent = "Copy link"; }, 2500);
  });
  pills.append(members, copy);
  text.append(pills);
  hero.append(el("div", "", "ring"), mountains(), iconBox(d, "badge"), text);

  // Main column
  const main = el("div", "", "col");
  main.append(hero);
  if (d.about) {
    const hl = el("div", "", "hl");
    [["pad", "Great Community", "Meet amazing people from all around the world."], ["shield", "Active Moderation", "A safe and respectful space for everyone."],
     ["bolt", "Regular Events", "Games, giveaways, and more."], ["star", "All Are Welcome", "New or experienced, there's a place for you."]].forEach(([ic, title, sub]) => {
      const item = el("div");
      const round = el("span", "", "round");
      round.append(icon(ic));
      item.append(round, el("b", title), el("small", sub));
      hl.append(item);
    });
    main.append(card("about", titled("users", "About Us"), el("p", d.about, "pre about"), hl));
  }
  const featured = () => {
    const box = el("div", "", "feat");
    d.links.forEach((l) => {
      const a = link("", l.url);
      a.append(icon("link"), el("span", l.label), icon("arrow"));
      box.append(a);
    });
    return [titled("link", "Featured Links"), box];
  };
  if (d.posts.length) {
    const grid = el("div", "", "ann");
    d.posts.forEach((post) => {
      const a = el("article", "", "card sub");
      if (post.at) a.append(el("time", new Date(post.at).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" })));
      a.append(el("h3", (post.pinned ? "📌 " : "") + post.title), el("p", post.body, "pre"));
      grid.append(a);
    });
    const parts = [titled("mega", "Latest Announcements"), grid];
    if (d.links.length) {
      const rule = el("div", "", "rule");
      rule.id = "links";
      parts.push(rule, ...featured());
    }
    main.append(card("news", ...parts));
  } else if (d.links.length) {
    main.append(card("links", ...featured()));
  }
  if (d.extra_body) main.append(card("", titled("info", d.extra_title || "More"), el("p", d.extra_body, "pre")));
  if (d.terms) {
    const box = el("details");
    box.append(el("summary", "Terms and rules"), el("p", d.terms, "pre"));
    main.append(card("", box));
  }

  // Side column
  const side = el("aside", "", "col");
  const join = el("section", "", "join");
  join.append(icon("discord", "big"), el("h2", "Join Our Discord"), el("p", "Connect with our community, get the latest updates and be part of the journey."), joinButton(d, "Join Now", "white"));
  side.append(join);
  const quick = [];
  if (d.join_url) quick.push(["Discord Invite", "Join our server", d.join_url, "discord", "s-discord"]);
  (d.socials || []).forEach((x) => quick.push([x.label, "Follow us for updates", x.url, x.label.charAt(0), "s-" + x.id]));
  if (quick.length) {
    const list = el("div", "", "ql");
    quick.forEach(([label, sub, url, mark, cls]) => {
      const a = link("", url);
      const dot = el("span", "", "dot " + cls);
      if (mark === "discord") dot.append(icon("discord")); else dot.textContent = mark;
      const words = el("span", "", "words");
      words.append(el("b", label), el("small", sub));
      a.append(dot, words, icon("chev"));
      list.append(a);
    });
    side.append(card("", titled("link", "Quick Links"), list));
  }
  const stats = el("div", "", "stats");
  [[d.members.toLocaleString(), "Total Members"], [String(d.posts.length), "Announcements"], [String(d.links.length), "Featured Links"], [String((d.socials || []).length), "Social Links"]].forEach(([n, l]) => {
    const s = el("div");
    s.append(el("strong", n), el("small", l));
    stats.append(s);
  });
  side.append(card("", titled("bars", "Server Stats"), stats));

  const body = el("main", "", "grid");
  body.append(main, side);
  const foot = el("footer");
  const left = el("div", "", "foot-brand");
  const words = el("span", "", "words");
  words.append(el("b", d.name), el("small", d.tagline || ""));
  left.append(iconBox(d, "mini"), words);
  const right = el("small", "© " + new Date().getFullYear() + " " + d.name + ". All rights reserved." + (d.branding !== false ? " · My Server Site, powered by PRIME-BOT" : ""));
  foot.append(left, right);
  page.replaceChildren(bar, body, foot);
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
    const api = config.api_base.replace(/\/$/, "") + "/api/server_page?slug=";
    let slug = match[1].toLowerCase();
    for (let hop = 0; hop < 2; hop++) {
      const res = await fetch(api + encodeURIComponent(slug));
      if (res.status === 404) return state("This page doesn't exist or isn't published.");
      if (!res.ok) throw new Error(res.status);
      const body = await res.json();
      if (body.status === "moved" && /^[a-z0-9-]{3,32}$/.test(body.slug || "")) {
        // The server changed its custom URL: follow the old address to the new one and fix the address bar.
        slug = body.slug;
        history.replaceState(null, "", "/s/" + slug);
        continue;
      }
      return render(body.page);
    }
    state("This page doesn't exist or isn't published.");
  } catch (err) {
    console.error(err);
    state("Couldn't load this page. Try again in a minute.");
  }
}

main();
