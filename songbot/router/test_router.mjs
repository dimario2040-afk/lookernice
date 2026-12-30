// Оффлайн-тесты роутера v4 (KV-очередь апдейтов + deferred + cron):
//   node songbot/router/test_router.mjs
import assert from "node:assert/strict";
import worker from "./worker.mjs";

class FakeKV {
  constructor() {
    this.map = new Map();
    this.listCalls = 0;
    this.putCalls = 0;
  }
  async get(k) {
    return this.map.has(k) ? this.map.get(k) : null;
  }
  async put(k, v) {
    this.putCalls += 1;
    this.map.set(k, v);
  }
  async delete(k) {
    this.map.delete(k);
  }
  async list({ prefix = "" } = {}) {
    this.listCalls += 1;
    const keys = [...this.map.keys()]
      .filter((k) => k.startsWith(prefix))
      .map((name) => ({ name }));
    return { keys, list_complete: true };
  }
}

function makeEnv(extra = {}) {
  return {
    BACKEND_URL: "https://backend.test",
    WEBHOOK_SECRET: "s3cret",
    STATE: new FakeKV(),
    INBOX_CRON_BUDGET_MS: 300,
    INBOX_FAST_BUDGET_MS: 300,
    INBOX_RETRY_WAIT_MS: 20,
    RESUME_WAIT_MS: 5,
    ...extra,
  };
}

function installFetch(handler) {
  const calls = [];
  globalThis.fetch = async (url, init = {}) => {
    const u = String(url);
    calls.push({
      url: u,
      method: init.method || "GET",
      headers: init.headers,
      body: init.body,
    });
    return handler(calls.length, u, init);
  };
  return calls;
}

function updateRequest(secret = "s3cret") {
  return new Request("https://router.test/webhook/s3cret", {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-telegram-bot-api-secret-token": secret,
    },
    body: JSON.stringify({
      update_id: 1,
      message: { text: "hi", chat: { id: 1, type: "private" } },
    }),
  });
}

function deferRequest(body, secret = "s3cret") {
  return new Request("https://router.test/defer", {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-songbot-secret": secret,
    },
    body: JSON.stringify(body),
  });
}

function bodyToText(body) {
  return body instanceof ArrayBuffer ? Buffer.from(body).toString() : String(body);
}

// 1. Webhook: мгновенный 200 + апдейт в KV + фоновая доставка через waitUntil.
{
  const env = makeEnv();
  let release;
  const gate = new Promise((resolve) => {
    release = resolve;
  });
  const calls = installFetch(async () => {
    await gate;
    return new Response("{}", { status: 200 });
  });
  const pending = [];
  const ctx = { waitUntil: (p) => pending.push(p) };
  const resp = await worker.fetch(updateRequest(), env, ctx);
  assert.equal(resp.status, 200);
  assert.ok(calls.length >= 1, "доставка уже стартовала в фоне");
  const raw = await env.STATE.get("inbox:1");
  assert.ok(raw, "апдейт сохранён в KV");
  const item = JSON.parse(raw);
  assert.equal(item.path, "/webhook/s3cret");
  assert.equal(item.secret, "s3cret");
  assert.equal(JSON.parse(item.body).update_id, 1);
  // Тёплый путь: флаг не ставим, KV.list не вызываем вообще.
  assert.equal(await env.STATE.get("inbox_flag"), null);
  assert.equal(env.STATE.listCalls, 0);
  assert.ok(pending.length >= 1, "доставка идёт в waitUntil, не блокируя ответ");
  release();
  await Promise.all(pending);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "https://backend.test/webhook/s3cret");
  assert.equal(calls[0].method, "POST");
  assert.equal(calls[0].headers.get("x-telegram-bot-api-secret-token"), "s3cret");
  assert.equal(JSON.parse(bodyToText(calls[0].body)).update_id, 1);
  assert.equal(await env.STATE.get("inbox:1"), null, "после доставки ключ удалён");
  assert.equal(await env.STATE.get("inbox_flag"), null, "на тёплом пути флаг не нужен");
  assert.equal(env.STATE.listCalls, 0, "быстрая доставка не зависит от KV.list");
  console.log("ok: webhook -> instant 200, KV inbox, direct background delivery (no list)");
}

// 2. Неверный секрет → 401, в KV ничего не пишем.
{
  const env = makeEnv();
  installFetch(() => {
    throw new Error("unexpected fetch");
  });
  const resp = await worker.fetch(updateRequest("wrong"), env, { waitUntil() {} });
  assert.equal(resp.status, 401);
  assert.equal((await env.STATE.list({ prefix: "inbox:" })).keys.length, 0);
  console.log("ok: wrong secret rejected with 401");
}

// 3. Дубликат update_id (ретрай Telegram) — тот же ключ, без дублей.
{
  const env = makeEnv();
  installFetch(() => new Response("{}", { status: 200 }));
  const ctx = { waitUntil() {} }; // намеренно не ждём доставку
  await worker.fetch(updateRequest(), env, ctx);
  await worker.fetch(updateRequest(), env, ctx);
  const keys = (await env.STATE.list({ prefix: "inbox:" })).keys.map((k) => k.name);
  assert.deepEqual(keys, ["inbox:1"]);
  console.log("ok: duplicate update_id overwrites same KV key");
}

// 4. Холодный старт (5xx) → апдейт остаётся в KV, потом cron доставляет.
{
  const env = makeEnv();
  const failCalls = installFetch(() => new Response("bad gateway", { status: 502 }));
  const pending = [];
  await worker.fetch(updateRequest(), env, { waitUntil: (p) => pending.push(p) });
  await Promise.all(pending);
  assert.ok(failCalls.length >= 2, `retried (${failCalls.length})`);
  assert.ok(await env.STATE.get("inbox:1"), "апдейт сохранён до следующего cron");
  const flag = await env.STATE.get("inbox_flag");
  assert.ok(flag, "на холодном пути флаг выставлен");
  assert.ok(Number.isFinite(Number(flag)), "флаг — timestamp для очистки");
  assert.equal(env.STATE.listCalls, 0, "быстрая попытка не вызывает KV.list");

  // Имитируем, что флаг уже старый (пережил eventual consistency KV list).
  await env.STATE.put("inbox_flag", String(Date.now() - 200000));
  const okCalls = installFetch(() => new Response("{}", { status: 200 }));
  await worker.scheduled({}, env, {});
  assert.equal(okCalls.length, 1);
  assert.equal(okCalls[0].url, "https://backend.test/webhook/s3cret");
  assert.equal(await env.STATE.get("inbox:1"), null);
  assert.equal(await env.STATE.get("inbox_flag"), null);
  console.log("ok: 5xx keeps update in KV; cron delivers later");
}

// 5. Фолбэк без KV: синхронный прокси (2xx → 200, 5xx → 503).
{
  const env = makeEnv({ STATE: undefined });
  installFetch(() => new Response("{}", { status: 200 }));
  const ok = await worker.fetch(updateRequest(), env, { waitUntil() {} });
  assert.equal(ok.status, 200);
  installFetch(() => new Response("boom", { status: 502 }));
  const bad = await worker.fetch(updateRequest(), env, { waitUntil() {} });
  assert.equal(bad.status, 503);
  console.log("ok: no-KV fallback sync proxy");
}

// 6. 4xx от бэкенда (например, 401) считается доставленным — не ретраим вечно.
{
  const env = makeEnv();
  const calls = installFetch(() => new Response("Unauthorized", { status: 401 }));
  const pending = [];
  await worker.fetch(updateRequest(), env, { waitUntil: (p) => pending.push(p) });
  await Promise.all(pending);
  assert.equal(calls.length, 1);
  assert.equal(await env.STATE.get("inbox:1"), null);
  console.log("ok: 4xx response drops update (no infinite retry)");
}

// 7. /router-status — JSON-статус воркера v5.
{
  installFetch(() => {
    throw new Error("unexpected");
  });
  const resp = await worker.fetch(new Request("https://router.test/router-status"), makeEnv());
  const data = await resp.json();
  assert.equal(data.ok, true);
  assert.equal(data.service, "songbot-router");
  assert.equal(data.version, 5);
  assert.equal(data.backend, "https://backend.test");
  console.log("ok: /router-status");
}

// 8. Чужой путь → 404, бэкенд не дёргается; BACKEND_URL пуст → 500.
{
  const calls = installFetch(() => {
    throw new Error("unexpected fetch");
  });
  const resp = await worker.fetch(new Request("https://router.test/other"), makeEnv());
  assert.equal(resp.status, 404);
  assert.equal(calls.length, 0);
  const resp2 = await worker.fetch(updateRequest(), makeEnv({ BACKEND_URL: "" }));
  assert.equal(resp2.status, 500);
  console.log("ok: 404 for non-webhook paths, 500 when BACKEND_URL missing");
}

// 9. /defer: без правильного секрета 403, с секретом кладёт задачу в KV.
{
  const env = makeEnv();
  const bad = await worker.fetch(deferRequest({ sid: "s1", at: 100, task: { topic: "кот" } }, "nope"), env);
  assert.equal(bad.status, 403);
  const badBody = await worker.fetch(deferRequest({ sid: "s1", at: 100 }), env);
  assert.equal(badBody.status, 400);
  const at = Date.now() / 1000 + 3600;
  const ok = await worker.fetch(deferRequest({ sid: "s1", at, task: { topic: "кот", user_id: 1, chat_id: 1 } }), env);
  assert.equal(ok.status, 200);
  const item = JSON.parse(await env.STATE.get("deferred:s1"));
  assert.equal(item.sid, "s1");
  assert.equal(item.task.topic, "кот");
  console.log("ok: /defer validates secret and stores task in KV");
}

// 10. Cron: созревшая deferred-задача будит бэкенд через /internal/resume.
{
  const env = makeEnv();
  await env.STATE.put(
    "deferred:due",
    JSON.stringify({ sid: "due", at: Date.now() / 1000 - 10, task: { topic: "кот" } }),
  );
  await env.STATE.put(
    "deferred:future",
    JSON.stringify({ sid: "future", at: Date.now() / 1000 + 3600, task: { topic: "пёс" } }),
  );
  const calls = installFetch(() => new Response('{"ok":true}', { status: 200 }));
  await worker.scheduled({}, env, {});
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "https://backend.test/internal/resume");
  assert.equal(calls[0].headers.get("x-songbot-secret"), "s3cret");
  const sent = JSON.parse(bodyToText(calls[0].body));
  assert.equal(sent.sid, "due");
  assert.equal(await env.STATE.get("deferred:due"), null);
  assert.ok(await env.STATE.get("deferred:future"));
  console.log("ok: cron resumes due deferred task and keeps future one");
}

// 11. Cron: бэкенд спит/5xx → deferred-задача остаётся в KV; 4xx → удаляется.
{
  const env = makeEnv();
  await env.STATE.put(
    "deferred:retry",
    JSON.stringify({ sid: "retry", at: Date.now() / 1000 - 5, task: { topic: "кот" } }),
  );
  const calls = installFetch(() => new Response("bad gateway", { status: 502 }));
  await worker.scheduled({}, env, {});
  assert.ok(calls.length >= 2);
  assert.ok(await env.STATE.get("deferred:retry"));

  await env.STATE.put(
    "deferred:bad",
    JSON.stringify({ sid: "bad", at: Date.now() / 1000 - 5, task: { topic: "кот" } }),
  );
  installFetch(() => new Response("bad request", { status: 400 }));
  await worker.scheduled({}, env, {});
  assert.equal(await env.STATE.get("deferred:bad"), null);
  console.log("ok: deferred retry on 5xx, drop on 4xx");
}

// 12. Холодный старт: typing + одноразовая заметка «просыпаюсь» в чат.
{
  const env = makeEnv({ TELEGRAM_TOKEN: "123:abc" });
  const tgCalls = [];
  installFetch((n, url, init) => {
    if (url.startsWith("https://api.telegram.org/")) {
      tgCalls.push({ url, body: JSON.parse(String(init.body)) });
      return new Response('{"ok":true}', { status: 200 });
    }
    return new Response("bad gateway", { status: 502 });
  });
  const pending = [];
  await worker.fetch(updateRequest(), env, { waitUntil: (p) => pending.push(p) });
  await Promise.all(pending);
  const notices = tgCalls.filter((c) => c.url.includes("/sendMessage"));
  assert.equal(notices.length, 1, "уведомление о пробуждении отправляется один раз");
  assert.equal(notices[0].body.chat_id, 1);
  assert.match(notices[0].body.text, /просыпаюсь/);
  assert.ok(tgCalls.some((c) => c.url.includes("/sendChatAction")));
  console.log("ok: cold start sends one-time wake notice + typing");
}

// 13. Регресс: KV.list «врёт» (eventual consistency) — тёплый путь всё равно
//     доставляет апдейт напрямую и не зависит от списка KV.
{
  const env = makeEnv();
  env.STATE.list = async () => {
    env.STATE.listCalls += 1;
    return { keys: [], list_complete: true }; // как будто новый ключ ещё не виден
  };
  const calls = installFetch(() => new Response("{}", { status: 200 }));
  const pending = [];
  await worker.fetch(updateRequest(), env, { waitUntil: (p) => pending.push(p) });
  await Promise.all(pending);
  assert.equal(calls.length, 1, "доставлено напрямую, несмотря на пустой list");
  assert.equal(env.STATE.listCalls, 0, "list вообще не вызывался на тёплом пути");
  assert.equal(await env.STATE.get("inbox:1"), null);
  assert.equal(await env.STATE.get("inbox_flag"), null);
  console.log("ok: direct delivery ignores stale/empty KV list");
}

// 14. Cron держит свежий флаг (запас на кеш списка) и снимает старый при пустом inbox.
{
  const env = makeEnv();
  installFetch(() => {
    throw new Error("unexpected fetch");
  });
  await env.STATE.put("inbox_flag", String(Date.now()));
  await worker.scheduled({}, env, {});
  assert.ok(await env.STATE.get("inbox_flag"), "свежий флаг не снимается");
  await env.STATE.put("inbox_flag", String(Date.now() - 200000));
  await worker.scheduled({}, env, {});
  assert.equal(await env.STATE.get("inbox_flag"), null, "старый флаг снят при пустом inbox");
  console.log("ok: cron holds fresh inbox flag and clears old empty one");
}

console.log("ALL ROUTER TESTS PASSED");
