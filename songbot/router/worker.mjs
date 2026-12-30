/**
 * SongBot webhook router (Cloudflare Worker, бесплатный план). v5
 *
 * Ключевая идея: Telegram НИКОГДА не ждёт спящий Render, а тёплый Render
 * получает апдейт мгновенно.
 *
 *  - POST /webhook/<secret>:
 *      * проверяем X-Telegram-Bot-Api-Secret-Token == WEBHOOK_SECRET;
 *      * кладём апдейт в KV (inbox:<update_id>, TTL 24ч; повтор по тому же
 *        update_id просто перезаписывает ключ — идемпотентно);
 *      * МГНОВЕННО отвечаем 200 Telegram (pending не растёт, ошибок нет);
 *      * в ctx.waitUntil доставляем ИМЕННО ЭТОТ апдейт напрямую на Render
 *        (без KV.list!): тёплый Render отвечает за ~0.2с → ключ удаляется;
 *        флаг inbox_flag при успехе не трогаем вообще;
 *      * если Render спит/5xx/таймаут: ставим inbox_flag = timestamp (чтобы
 *        cron подхватил), показываем «просыпаюсь»/typing и ретраим в рамках
 *        быстрого бюджета; не успели — апдейт остаётся в KV до cron;
 *  - cron каждую минуту:
 *      * читает inbox_flag (дешёвое чтение; нет флага — KV.list не вызываем,
 *        чтобы не жечь лимит 1000 list/сутки и не зависеть от кеша списка);
 *      * если флаг есть — list inbox:* и доставляет с ретраями до ~85с,
 *        пока Render просыпается; 2xx/4xx → ключ удаляется;
 *      * флаг снимается только если список пуст И флаг старше 3 минут —
 *        запас на eventual consistency KV list (иначе можно потерять ключ);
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
 *   INBOX_FLAG_HOLD_MS     — сколько держать флаг после последней попытки (180000)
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

/** Пометить, что есть недоставленный inbox (значение — timestamp для очистки). */
async function markInboxPending(env) {
  if (!env.STATE) return;
  try {
    await env.STATE.put(INBOX_FLAG, String(Date.now()), {
      expirationTtl: INBOX_TTL_SECONDS,
    });
  } catch (e) {
    /* ignore */
  }
}

/**
 * Доставить один апдейт в пределах дедлайна. Успех → удалить KV-ключ.
 * Неудача → inbox остаётся в KV + ставится флаг для cron.
 */
async function deliverItem(env, base, key, item, deadline, retryWait) {
  let marked = false;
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
      try {
        await env.STATE.delete(key);
      } catch (e) {
        /* ignore */
      }
      return true;
    }
    // Бэкенд спит/грузится: сохраняем флаг для cron и показываем статус.
    if (!marked) {
      marked = true;
      await markInboxPending(env);
    }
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
  if (!marked) await markInboxPending(env);
  return false;
}

/** Cron: доставить накопившиеся inbox:*-апдейты в пределах бюджета времени. */
async function drainInbox(env, base, budgetMs) {
  if (!env.STATE || !base) return;
  const retryWait = intEnv(env, "INBOX_RETRY_WAIT_MS", 8000);
  const deadline = Date.now() + budgetMs;
  const listing = await env.STATE.list({ prefix: INBOX_PREFIX });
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
      try {
        await env.STATE.delete(key.name);
      } catch (e) {
        /* ignore */
      }
      continue;
    }
    if (Date.now() >= deadline) return; // остальное — в следующий cron
    await deliverItem(env, base, key.name, item, deadline, retryWait);
    if (Date.now() >= deadline) return;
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
        version: 5,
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

    // Сразу отвечаем Telegram 200; доставку делаем в фоне НАПРЯМУЮ (без KV.list,
    // чтобы не зависеть от eventual consistency списка KV).
    const fastBudget = intEnv(env, "INBOX_FAST_BUDGET_MS", 25000);
    const retryWait = intEnv(env, "INBOX_RETRY_WAIT_MS", 8000);
    const fastDeliver = async () => {
      try {
        await deliverItem(env, base, key, item, Date.now() + fastBudget, retryWait);
      } catch (e) {
        await markInboxPending(env);
      }
    };
    if (ctx && typeof ctx.waitUntil === "function") {
      ctx.waitUntil(fastDeliver());
    } else {
      await fastDeliver();
    }
    return jsonResponse({ ok: true });
  },

  async scheduled(event, env, ctx) {
    const base = backendUrl(env);
    if (!base || !env.STATE) return;

    // 1) Входящие апдейты (только если есть флаг — иначе KV.list не трогаем).
    try {
      const flag = await env.STATE.get(INBOX_FLAG);
      if (flag) {
        await drainInbox(env, base, intEnv(env, "INBOX_CRON_BUDGET_MS", 85000));
        // Снимаем флаг с запасом: KV.list кешируется, только что записанный
        // ключ может быть ещё не виден. Пустой список + старый флаг → чистим.
        const remain = await env.STATE.list({ prefix: INBOX_PREFIX });
        const age = Date.now() - Number(flag);
        const holdMs = intEnv(env, "INBOX_FLAG_HOLD_MS", 180000);
        if (!remain.keys.length && (!Number.isFinite(age) || age > holdMs)) {
          try {
            await env.STATE.delete(INBOX_FLAG);
          } catch (e) {
            /* ignore */
          }
        }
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
