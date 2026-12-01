// Cloudflare Worker replacing .github/workflows/cron.yml.
// Needs Worker secrets CRON_SECRET, DISCORD_BOT_TOKEN and DISCORD_OWNER_ID.
// BACKEND_URL is a plain var in wrangler.toml.

const GROUPS = {
  frequent: ["cron_discord_announcements", "cron_discord_owner_broadcast", "cron_dash_dropbox_dm", "cron_dev_scheduled"],
  hourly: ["cron_ad_placement"],
  daily: ["cron_expire_monetization", "cron_renew_yandex_search", "cron_cleanup_pending_payments"],
};

const SCHEDULES = {
  "*/5 * * * *": "frequent",
  "17 * * * *": "hourly",
  "23 3 * * *": "daily",
};

const lastOwnerAlert = new Map();
const ALERT_COOLDOWN_MS = 15 * 60 * 1000;

function safeErrorText(value, env) {
  let text = String(value || "");
  for (const secret of [env.CRON_SECRET, env.DISCORD_BOT_TOKEN]) {
    if (secret) text = text.split(secret).join("[REDACTED]");
  }
  return text
    .replace(/(authorization\s*[:=]\s*bearer\s+)\S+/ig, "$1[REDACTED]")
    .replace(/([A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{20,})/g, "[REDACTED_DISCORD_TOKEN]");
}

async function notifyOwner(env, source, detail) {
  const token = env.DISCORD_BOT_TOKEN;
  const ownerId = env.DISCORD_OWNER_ID;
  if (!token || !ownerId) {
    console.error("Owner error DM unavailable: set DISCORD_BOT_TOKEN and DISCORD_OWNER_ID Worker secrets");
    return;
  }
  const key = String(source);
  const now = Date.now();
  if (now - (lastOwnerAlert.get(key) || 0) < ALERT_COOLDOWN_MS) return;
  lastOwnerAlert.set(key, now);

  const content = safeErrorText(
    "🚨 PRIME-BOT cron failure\nTask: " + source +
    "\nTime: " + new Date().toISOString() + "\nExact error:\n" + detail,
    env,
  ).slice(0, 1900);

  try {
    const headers = { Authorization: "Bot " + token, "Content-Type": "application/json" };
    const channelResponse = await fetch("https://discord.com/api/v10/users/@me/channels", {
      method: "POST", headers, body: JSON.stringify({ recipient_id: String(ownerId) }),
    });
    if (!channelResponse.ok) {
      console.error("Owner error DM channel creation failed: HTTP " + channelResponse.status +
        " " + (await channelResponse.text()).slice(0, 300));
      return;
    }
    const channel = await channelResponse.json();
    const messageResponse = await fetch("https://discord.com/api/v10/channels/" + channel.id + "/messages", {
      method: "POST", headers, body: JSON.stringify({ content }),
    });
    if (!messageResponse.ok) {
      console.error("Owner error DM send failed: HTTP " + messageResponse.status +
        " " + (await messageResponse.text()).slice(0, 300));
    }
  } catch (error) {
    console.error("Owner error DM request failed:", safeErrorText(error && (error.stack || error.message) || error, env));
  }
}

async function callEndpoint(env, ep) {
  const base = String(env.BACKEND_URL || "").replace(/\/+$/, "");
  const url = base + "/api/" + ep;
  const started = Date.now();
  let lastDetail = "No response received";
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      const res = await fetch(url, {
        method: "POST",
        headers: { Authorization: "Bearer " + env.CRON_SECRET },
        signal: AbortSignal.timeout(90000),
      });
      const ms = Date.now() - started;
      if (res.ok) {
        console.log(ep + " -> HTTP " + res.status + " (" + ms + "ms)");
        return true;
      }
      const body = (await res.text()).slice(0, 700);
      lastDetail = "HTTP " + res.status + " on " + url + " (attempt " + (attempt + 1) +
        "): " + (body || "(empty response body)");
      console.error(ep + " -> " + lastDetail);
      if (res.status < 500 && res.status !== 429 && res.status !== 408) {
        await notifyOwner(env, ep, lastDetail);
        return false;
      }
    } catch (err) {
      lastDetail = (err && err.name || "Error") + ": " + (err && err.message || String(err)) +
        "\n" + (err && err.stack || "");
      console.error(ep + " -> ERROR (attempt " + (attempt + 1) + "): " + lastDetail);
    }
    if (attempt < 2) await new Promise((resolve) => setTimeout(resolve, 5000));
  }
  await notifyOwner(env, ep, lastDetail);
  return false;
}

async function runGroup(env, group) {
  if (!env.CRON_SECRET) {
    const detail = "CRON_SECRET is not set on this Worker";
    console.error(detail);
    await notifyOwner(env, "cron-worker", detail);
    return { group, ok: false, results: {} };
  }
  const endpoints = GROUPS[group] || [];
  const results = {};
  await Promise.all(endpoints.map(async (ep) => { results[ep] = await callEndpoint(env, ep); }));
  return { group, ok: Object.values(results).every(Boolean), results };
}

export default {
  async scheduled(event, env, ctx) {
    const group = SCHEDULES[event.cron];
    if (!group) {
      const detail = "Unknown cron expression: " + event.cron;
      console.error(detail);
      ctx.waitUntil(notifyOwner(env, "cron-worker schedule", detail));
      return;
    }
    ctx.waitUntil(runGroup(env, group).catch(async (error) => {
      const detail = (error && error.name || "Error") + ": " + (error && error.message || String(error)) +
        "\n" + (error && error.stack || "");
      console.error("Cron group crashed:", detail);
      await notifyOwner(env, "cron-worker group " + group, detail);
    }));
  },

  // Manual trigger: GET /?group=frequent|hourly|daily with Authorization: Bearer <CRON_SECRET>
  async fetch(request, env) {
    const auth = request.headers.get("Authorization") || "";
    if (!env.CRON_SECRET || auth !== "Bearer " + env.CRON_SECRET) {
      return new Response("cron-pinger: ok", { status: 200 });
    }
    const group = new URL(request.url).searchParams.get("group") || "frequent";
    if (!GROUPS[group]) return new Response("unknown group", { status: 400 });
    const out = await runGroup(env, group);
    return Response.json(out, { status: out.ok ? 200 : 502 });
  },
};
