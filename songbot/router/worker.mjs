/**
 * SongBot webhook router (Cloudflare Worker, бесплатный план). v2.1
 *
 * Возможности:
 *  - POST /webhook/<secret> — прокси на Render с ретраями холодного старта
 *    внутри одного запроса Telegram (~55с); не разбудили → 503, Telegram
 *    повторит доставку сам.
 *  - POST /defer            — принять отложенную задачу (KV `deferred:<sid>`),
 *    которую бот не смог выполнить сейчас (например, квота ZeroGPU кончилась).
 *  - Cron (каждые 5 минут)  — если отложенная задача созрела, разбудить Render
 *    и вернуть задачу POST /internal/resume (повтор до успеха; KV живёт 7 дней).
 *    Пока задач нет, cron НЕ трогает бэкенд — Render спит и не жжёт 750ч/мес.
 *  - GET / /router-status   — статус воркера.
 *
 * Env (wrangler.toml [vars] / secrets):
 *   BACKEND_URL          — https://<songbot>.onrender.com (обязательный)
 *   WEBHOOK_SECRET       — secret, общий с ботом (заголовок X-Songbot-Secret)
 *   STATE                — KV binding для отложенных задач
 *   RETRY_BUDGET_MS      — бюджет ретраев вебхука, по умолчанию 55000
 *   RETRY_FIRST_DELAY_MS — пауза после 1-й попытки (по умолчанию 1500)
 *   RETRY_MAX_DELAY_MS   — потолок паузы между попытками (по умолчанию 15000)
 *   RESUME_WAIT_MS       — пауза между попытками доставки отложенной задачи
 *                          (по умолчанию 20000)
 */

const DEFAULT_RETRY_BUDGET_MS = 55_000;
const MAX_ATTEMPT_DELAY_MS = 15_000;
const FIRST_ATTEMPT_DELAY_MS = 1_500;
const DEFAULT_RESUME_WAIT_MS = 20_000;
const DEFERRED_TTL_SECONDS = 7 * 86_400;
const DUE_TOLERANCE_SECONDS = 15;

function backendUrl(env) {
  return String(env.BACKEND_URL || "").trim().replace(/\/+$/, "");
}

function intEnv(env, name, fallback) {
  const raw = Number(env[name]);
  return Number.isFinite(raw) && raw > 0 ? raw : fallback;
}

function jsonResponse(data, status = 200) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { "content-type": "application/json; charset=utf-8" },
  });
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function deliverDeferred(env, base, item) {
  // Возвращает "ok" | "drop" (4xx — повторять бессмысленно) | "retry".
  const headers = new Headers();
  headers.set("content-type", "application/json");
  headers.set("user-agent", "songbot-router/2.0");
  headers.set("x-songbot-secret", String(env.WEBHOOK_SECRET || ""));
  const payload = JSON.stringify({ sid: item.sid, task: item.task });
  const waitMs = intEnv(env, "RESUME_WAIT_MS", DEFAULT_RESUME_WAIT_MS);
  for (let attempt = 0; attempt < 4; attempt += 1) {
    try {
      const resp = await fetch(`${base}/internal/resume`, {
        method: "POST",
        headers,
        body: payload,
      });
      if (resp.status < 400) return "ok";
      if (resp.status < 500) return "drop";
    } catch (e) {
      // Render просыпается после сна — пробуем ещё раз.
    }
    if (attempt < 3) await sleep(waitMs);
  }
  return "retry";
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (request.method === "GET" && (url.pathname === "/" || url.pathname === "/router-status")) {
      return jsonResponse({
        ok: true,
        service: "songbot-router",
        version: 3,
        backend: backendUrl(env),
      });
    }

    if (request.method === "POST" && url.pathname === "/defer") {
      const expected = String(env.WEBHOOK_SECRET || "");
      const given = String(request.headers.get("x-songbot-secret") || "");
      if (!expected || given !== expected) {
        return jsonResponse({ ok: false, error: "forbidden" }, 403);
      }
      if (!env.STATE) {
        return jsonResponse({ ok: false, error: "STATE KV is not bound" }, 500);
      }
      let body = null;
      try {
        body = await request.json();
      } catch (e) {
        body = null;
      }
      const sid = String((body && body.sid) || "").slice(0, 64);
      const at = Number((body && body.at) || 0);
      const task = body && body.task;
      if (!sid || !Number.isFinite(at) || !task || !task.topic) {
        return jsonResponse({ ok: false, error: "bad request" }, 400);
      }
      await env.STATE.put(
        `deferred:${sid}`,
        JSON.stringify({ sid, at, task }),
        { expirationTtl: DEFERRED_TTL_SECONDS },
      );
      return jsonResponse({ ok: true, sid, at: Math.floor(at) });
    }

    if (request.method !== "POST" || !url.pathname.startsWith("/webhook/")) {
      return jsonResponse({ ok: false, error: "not found" }, 404);
    }

    const base = backendUrl(env);
    if (!base) {
      return jsonResponse({ ok: false, error: "BACKEND_URL is not configured" }, 500);
    }

    const body = await request.arrayBuffer();
    const pathWithQuery = `${url.pathname}${url.search}`;
    const budget = intEnv(env, "RETRY_BUDGET_MS", DEFAULT_RETRY_BUDGET_MS);
    const firstDelay = intEnv(env, "RETRY_FIRST_DELAY_MS", FIRST_ATTEMPT_DELAY_MS);
    const maxDelay = intEnv(env, "RETRY_MAX_DELAY_MS", MAX_ATTEMPT_DELAY_MS);
    const start = Date.now();
    let attempt = 0;
    let lastStatus = 0;
    let lastError = "";

    while (Date.now() - start < budget) {
      attempt += 1;
      const headers = new Headers();
      headers.set("content-type", request.headers.get("content-type") || "application/json");
      headers.set("user-agent", "songbot-router/2.0");
      const secret = request.headers.get("x-telegram-bot-api-secret-token");
      if (secret) headers.set("x-telegram-bot-api-secret-token", secret);
      try {
        const resp = await fetch(`${base}${pathWithQuery}`, {
          method: "POST",
          headers,
          body,
        });
        lastStatus = resp.status;
        // 2xx/3xx/4xx от бэкенда — ответ по существу, ретраить нечего.
        // 5xx (Render просыпается) — пробуем ещё в рамках бюджета.
        if (resp.status < 500) return resp;
        lastError = `backend ${resp.status}`;
      } catch (e) {
        lastStatus = 0;
        lastError = String(e && e.message ? e.message : e).slice(0, 160);
      }
      const elapsed = Date.now() - start;
      if (elapsed >= budget) break;
      const delay = Math.min(
        Math.max(firstDelay * attempt, firstDelay),
        maxDelay,
      );
      await sleep(Math.min(delay, budget - elapsed));
    }

    // Не разбудили за бюджет → 503: Telegram повторит доставку сам,
    // а бэкенд к тому времени уже стартует от наших попыток.
    return jsonResponse(
      {
        ok: false,
        error: "backend not reachable (cold start?)",
        attempts: attempt,
        last_status: lastStatus,
        last_error: lastError,
      },
      503,
    );
  },

  async scheduled(event, env, ctx) {
    const base = backendUrl(env);
    if (!base || !env.STATE) return;
    const listing = await env.STATE.list({ prefix: "deferred:" });
    const now = Date.now() / 1000;
    for (const key of listing.keys) {
      const raw = await env.STATE.get(key.name);
      if (!raw) continue;
      let item = null;
      try {
        item = JSON.parse(raw);
      } catch (e) {
        item = null;
      }
      if (!item || !item.task) {
        await env.STATE.delete(key.name);
        continue;
      }
      if (Number(item.at || 0) > now + DUE_TOLERANCE_SECONDS) continue;
      const result = await deliverDeferred(env, base, item);
      if (result === "ok") {
        await env.STATE.delete(key.name);
        console.log("songbot-router: отложенная задача возвращена", item.sid);
      } else if (result === "drop") {
        await env.STATE.delete(key.name);
        console.warn("songbot-router: бэкенд отверг задачу (4xx), удаляю", item.sid);
      } else {
        console.warn("songbot-router: не смог вернуть задачу, попробую в следующий cron", item.sid);
      }
    }
  },
};
