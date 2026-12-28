/**
 * SongBot failover router (Cloudflare Worker, бесплатный план).
 *
 * Схема:
 *   Telegram webhook  ->  Worker  ->  активный бэкенд (Fly.io primary / Render standby)
 *
 *  * Telegram шлёт апдейты на постоянный URL воркера: https://<worker>/webhook/<secret>
 *  * Worker проксирует POST на активный бэкенд (тот же путь /webhook/<secret> —
 *    секрет проверяет сам бэкенд через X-Telegram-Bot-Api-Secret-Token).
 *  * Если запрос к активному бэкенду не прошёл (сеть / 5xx) — пробует второй,
 *    а при успехе запоминает его активным в KV.
 *  * Cron Trigger раз в минуту проверяет /healthz primary: жив — active=primary;
 *    мёртв — active=standby и пингует standby, чтобы разбудить его (Render free).
 *
 * Переменные окружения (wrangler.toml [vars]):
 *   PRIMARY_URL  — https://<app>.fly.dev
 *   STANDBY_URL  — https://<songbot>.onrender.com
 * KV binding: STATE (ключ "active" = "primary" | "standby").
 */

const ACTIVE_KEY = "active";
const PRIMARY = "primary";
const STANDBY = "standby";
const HEALTHY_MAX_HB_AGE = 180; // секунд

function baseUrl(env, name) {
  const raw = name === PRIMARY ? env.PRIMARY_URL : env.STANDBY_URL;
  return String(raw || "").trim().replace(/\/+$/, "");
}

async function getActive(env) {
  try {
    const v = await env.STATE.get(ACTIVE_KEY);
    return v === STANDBY ? STANDBY : PRIMARY;
  } catch (e) {
    console.warn("songbot-router: STATE.get failed", e);
    return PRIMARY;
  }
}

async function setActive(env, name) {
  try {
    await env.STATE.put(ACTIVE_KEY, name);
  } catch (e) {
    console.warn("songbot-router: STATE.put failed", e);
  }
}

async function probe(env, name, timeoutMs) {
  const base = baseUrl(env, name);
  if (!base) return false;
  try {
    const resp = await fetch(`${base}/healthz`, {
      headers: { "user-agent": "songbot-router/1.0", accept: "application/json" },
      signal: AbortSignal.timeout(timeoutMs),
    });
    if (!resp.ok) return false;
    const data = await resp.json();
    if (!data || data.ok !== true) return false;
    if (typeof data.hb_age === "number" && data.hb_age > HEALTHY_MAX_HB_AGE) return false;
    return true;
  } catch (e) {
    return false;
  }
}

function jsonResponse(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "content-type": "application/json; charset=utf-8" },
  });
}

async function forwardTo(env, name, pathWithQuery, contentType, secretToken, body, timeoutMs) {
  const base = baseUrl(env, name);
  if (!base) return null;
  const headers = new Headers();
  headers.set("content-type", contentType || "application/json");
  headers.set("user-agent", "songbot-router/1.0");
  if (secretToken) headers.set("x-telegram-bot-api-secret-token", secretToken);
  try {
    return await fetch(`${base}${pathWithQuery}`, {
      method: "POST",
      headers,
      body,
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch (e) {
    return null;
  }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (request.method === "GET" && (url.pathname === "/" || url.pathname === "/router-status")) {
      return jsonResponse({
        ok: true,
        service: "songbot-router",
        active: await getActive(env),
        primary: baseUrl(env, PRIMARY),
        standby: baseUrl(env, STANDBY),
      });
    }

    if (request.method !== "POST" || !url.pathname.startsWith("/webhook/")) {
      return jsonResponse({ ok: false, error: "not found" }, 404);
    }

    const body = await request.arrayBuffer();
    const contentType = request.headers.get("content-type") || "application/json";
    const secretToken = request.headers.get("x-telegram-bot-api-secret-token") || "";
    const pathWithQuery = `${url.pathname}${url.search}`;
    const active = await getActive(env);
    const order = active === STANDBY ? [STANDBY, PRIMARY] : [PRIMARY, STANDBY];

    for (const name of order) {
      const timeoutMs = name === PRIMARY ? 20000 : 55000;
      const resp = await forwardTo(env, name, pathWithQuery, contentType, secretToken, body, timeoutMs);
      if (!resp) continue;
      if (resp.status >= 500) continue;
      if (name !== active) await setActive(env, name);
      return resp;
    }
    return jsonResponse({ ok: false, error: "no healthy backends" }, 503);
  },

  async scheduled(event, env, ctx) {
    const primaryOk = await probe(env, PRIMARY, 8000);
    if (primaryOk) {
      if ((await getActive(env)) !== PRIMARY) {
        await setActive(env, PRIMARY);
        console.log("songbot-router: primary healthy -> active=primary");
      }
      return;
    }
    // Primary мёртв: сначала переключаем трафик, потом будим/проверяем standby.
    if ((await getActive(env)) !== STANDBY) {
      await setActive(env, STANDBY);
      console.log("songbot-router: primary DOWN -> active=standby");
    }
    const standbyOk = await probe(env, STANDBY, 25000);
    if (!standbyOk) {
      console.warn("songbot-router: standby пока не отвечает (будится?) — попробуем в следующую минуту");
    }
  },
};
