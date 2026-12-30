/**
 * SongBot webhook router (Cloudflare Worker, бесплатный план). v4
 *
 * Ключевая идея: Telegram НИКОГДА не ждёт спящий Render.
 *
 *  - POST /webhook/<secret>:
 *      * проверяем X-Telegram-Bot-Api-Secret-Token == WEBHOOK_SECRET;
 *      * кладём апдейт в KV (inbox:<update_id>, TTL 24ч; повтор по тому же
 *        update_id просто перезаписывает ключ — идемпотентно);
 *      * МГНОВЕННО отвечаем 200 Telegram (pending не растёт, ошибок нет);
 *      * в ctx.waitUntil параллельно пытаемся доставить на Render (тёплый —
 *        доставится сразу);
 *  - cron каждую минуту (если есть флаг inbox_flag):
 *      * забирает inbox:* и POSTит на Render /webhook/<secret> с ретраями,
 *        пока Render просыпается (cold start 40-90с); 2xx/4xx → удаляем;
 *        таймаут/5xx → повтор в следующий cron;
 *  - POST /defer + cron: отложенные задачи (квота ZeroGPU и т.п.) в KV
 *    deferred:<sid> → в срок будим Render и POST /internal/resume;
 *  - GET / /router-status — статус.
 *
 * Env:
 *   BACKEND_URL            — https://<songbot>.onrender.com
 *   WEBHOOK_SECRET         — secret, общий с ботом (и путь, и заголовок)
 *   STATE                  — KV binding
 *   INBOX_CRON_BUDGET_MS   — сколько cron-запуск ждёт холодный старт (85000)
 *   INBOX_FAST_BUDGET_MS   — быстрая попытка после ответа Telegram (25000)
 *   INBOX_RETRY_WAIT_MS    — пауза между ретраями доставки (8000)
 *   RESUME_WAIT_MS         — пауза между попытками доставки deferred (20000)
 */

const INBOX_PREFIX = "inbox:";
const INBOX_FLAG = "inbox_flag";
const INBOX_TTL_SECONDS = 24 * 3600;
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

/** Вызов Telegram Bot API (typing/заметка о холодном старте); без токена — no-op. */
async function tgCall(env, method, payload) {
  const token = String(env.TELEGRAM_TOKEN || "");
  if (!token) return;
  try {
    await fetch(`https://api.telegram.org/bot${token}/${method}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(payload),
    });
  } catch (e) {
    /* ignore */
  }
}

/** Одна попытка доставить апдейт на бэкенд. handled=true → больше не пробуем. */
async function forwardUpdate(env, base, item, timeoutMs) {
  const headers = new Headers();
  headers.set("content-type", item.ct || "application/json");
  headers.set("user-agent", "songbot-router/2.0");
  if (item.secret) headers.set("x-telegram-bot-api-secret-token", item.secret);
  try {
    const resp = await fetch(`${base}${item.path}`, {
      method: "POST",
      headers,
      body: item.body,
      signal: AbortSignal.timeout(Math.max(3000, timeoutMs)),
    });
    return { handled: resp.status < 500, status: resp.status };
  } catch (e) {
    return { handled: false, status: 0 };
  }
}

/** Доставить накопившиеся inbox:*-апдейты в пределах бюджета времени. */
async function drainInbox(env, base, budgetMs) {
  if (!env.STATE || !base) return;
  const retryWait = intEnv(env, "INBOX_RETRY_WAIT_MS", 8000);
  const deadline = Date.now() + budgetMs;
  const listing = await env.STATE.list({ prefix: INBOX_PREFIX });
  if (!listing.keys.length) {
    try {
      await env.STATE.delete(INBOX_FLAG);
    } catch (e) {
      /* ignore */
    }
    return;
  }
  for (const key of listing.keys) {
    const raw = await env.STATE.get(key.name);
    if (!raw) continue;
    let item = null;
    try {
      item = JSON.parse(raw);
    } catch (e) {
      item = null;
    }
    if (!item || !item.path || !item.body) {
      await env.STATE.delete(key.name);
      continue;
    }
    let notified = false;
    while (Date.now() < deadline) {
      const left = deadline - Date.now();
      const res = await forwardUpdate(
        env,
        base,
        item,
        Math.min(15000, Math.max(5000, left)),
      );
      if (res.handled) {
        await env.STATE.delete(key.name);
        break;
      }
      // Бэкенд спит/грузится: показываем пользователю статус «просыпаюсь».
      if (item.chat_id) {
        if (!notified) {
          notified = true;
          await tgCall(env, "sendMessage", {
            chat_id: item.chat_id,
            text: "⏳ Секунду, просыпаюсь после сна (~40–60 сек) — сейчас отвечу…",
          });
        }
        await tgCall(env, "sendChatAction", {
          chat_id: item.chat_id,
          action: "typing",
        });
      }
      const rest = deadline - Date.now();
      if (rest <= 0) break;
      await sleep(Math.min(retryWait, rest));
    }
    if (Date.now() >= deadline) return; // остальное — в следующий cron
  }
  const remain = await env.STATE.list({ prefix: INBOX_PREFIX });
  if (!remain.keys.length) {
    try {
      await env.STATE.delete(INBOX_FLAG);
    } catch (e) {
      /* ignore */
    }
  }
}

async function deliverDeferred(env, base, item) {
  // Возвращает "ok" | "drop" (4xx — повторять бессмысленно) | "retry".
  const headers = new Headers();
  headers.set("content-type", "application/json");
  headers.set("user-agent", "songbot-router/2.0");
  headers.set("x-songbot-secret", String(env.WEBHOOK_SECRET || ""));
  const payload = JSON.stringify({ sid: item.sid, task: item.task });
  const waitMs = intEnv(env, "RESUME_WAIT_MS", 20_000);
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
  async fetch(request, env, ctx) {
    const url = new URL(request.url);

    if (request.method === "GET" && (url.pathname === "/" || url.pathname === "/router-status")) {
      return jsonResponse({
        ok: true,
        service: "songbot-router",
        version: 4,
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
    const pathWithQuery = `${url.pathname}${url.search}`;
    const secret = request.headers.get("x-telegram-bot-api-secret-token") || "";
    const expected = String(env.WEBHOOK_SECRET || "");
    // Если секрет настроен — проверяем сразу здесь (Telegram шлёт его же).
    if (expected && secret !== expected) {
      return new Response("Unauthorized", { status: 401 });
    }
    const bodyText = await request.text();
    const ct = request.headers.get("content-type") || "application/json";

    if (!env.STATE) {
      // Фолбэк без KV: синхронный прокси (как в v2).
      const res = await forwardUpdate(
        env,
        base,
        { path: pathWithQuery, secret, ct, body: bodyText },
        55000,
      );
      if (res.handled) {
        return new Response("{}", {
          status: res.status,
          headers: { "content-type": "application/json" },
        });
      }
      return jsonResponse({ ok: false, error: "backend not reachable (cold start?)" }, 503);
    }

    let updateId = 0;
    let chatId = 0;
    try {
      const upd = JSON.parse(bodyText);
      updateId = Number(upd.update_id) || 0;
      chatId = Number(
        (upd.message && upd.message.chat && upd.message.chat.id) ||
          (upd.edited_message && upd.edited_message.chat && upd.edited_message.chat.id) ||
          (upd.callback_query &&
            upd.callback_query.message &&
            upd.callback_query.message.chat &&
            upd.callback_query.message.chat.id) ||
          0,
      );
    } catch (e) {
      updateId = 0;
    }
    const key = updateId
      ? `${INBOX_PREFIX}${updateId}`
      : `${INBOX_PREFIX}rnd_${crypto.randomUUID()}`;
    const item = { path: pathWithQuery, secret, ct, body: bodyText, chat_id: chatId };
    await env.STATE.put(key, JSON.stringify(item), { expirationTtl: INBOX_TTL_SECONDS });
    try {
      await env.STATE.put(INBOX_FLAG, "1");
    } catch (e) {
      /* ignore */
    }
    // Сразу отвечаем Telegram 200; доставку пробуем в фоне (тёплый бэкенд — мгновенно,
    // холодный — добьёт cron через минуту).
    if (ctx && typeof ctx.waitUntil === "function") {
      const fastBudget = intEnv(env, "INBOX_FAST_BUDGET_MS", 25000);
      ctx.waitUntil(drainInbox(env, base, fastBudget).catch(() => {}));
    } else {
      await drainInbox(env, base, intEnv(env, "INBOX_FAST_BUDGET_MS", 25000)).catch(() => {});
    }
    return jsonResponse({ ok: true });
  },

  async scheduled(event, env, ctx) {
    const base = backendUrl(env);
    if (!base || !env.STATE) return;

    // 1) Входящие апдейты (если есть флаг — значит что-то недоставлено).
    try {
      const flag = await env.STATE.get(INBOX_FLAG);
      if (flag) {
        await drainInbox(env, base, intEnv(env, "INBOX_CRON_BUDGET_MS", 85000));
      }
    } catch (e) {
      console.warn("songbot-router: inbox drain error", e);
    }

    // 2) Отложенные задачи (квота ZeroGPU и т.п.).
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
