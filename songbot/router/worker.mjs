/**
 * SongBot webhook router (Cloudflare Worker, бесплатный план).
 *
 * Схема: Telegram → Worker (постоянный URL) → Render /webhook/<secret>.
 *
 * Render free засыпает через ~15 минут без трафика, а при пробуждении его
 * edge первые десятки секунд отдаёт 502. Worker в течение ОДНОГО запроса
 * Telegram (Telegram ждёт ~60с) повторяет попытки с нарастающей паузой —
 * этого обычно хватает на холодный старт Render. Если не вышло, Worker
 * отвечает 503, и Telegram сам доставит апдейт повторно по своему
 * расписанию (drop_pending_updates=false на стороне бота).
 *
 * Cron-пинга НЕТ сознательно: непрерывный /healthz-пинг держал бы Render
 * бодрым 24/7 и сжигал бы общие 750 инстанс-часов Render free в месяц
 * (их уже почти целиком ест MOG-бот). Бот просыпается от самого webhook.
 *
 * Env (wrangler.toml [vars]):
 *   BACKEND_URL          — https://<songbot>.onrender.com (обязательный)
 *   RETRY_BUDGET_MS      — бюджет ретраев на один запрос, по умолчанию 55000
 *   RETRY_FIRST_DELAY_MS — пауза после 1-й попытки (по умолчанию 1500)
 *   RETRY_MAX_DELAY_MS   — потолок паузы между попытками (по умолчанию 15000)
 */

const DEFAULT_RETRY_BUDGET_MS = 55_000;
const MAX_ATTEMPT_DELAY_MS = 15_000;
const FIRST_ATTEMPT_DELAY_MS = 1_500;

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

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (request.method === "GET" && (url.pathname === "/" || url.pathname === "/router-status")) {
      return jsonResponse({
        ok: true,
        service: "songbot-router",
        version: 2,
        backend: backendUrl(env),
      });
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
};
