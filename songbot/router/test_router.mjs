// Оффлайн-тесты роутера v2.1 (прокси + холодный старт + отложенные задачи):
//   node songbot/router/test_router.mjs
import assert from "node:assert/strict";
import worker from "./worker.mjs";

class FakeKV {
  constructor() {
    this.map = new Map();
  }
  async get(k) {
    return this.map.has(k) ? this.map.get(k) : null;
  }
  async put(k, v) {
    this.map.set(k, v);
  }
  async delete(k) {
    this.map.delete(k);
  }
  async list({ prefix = "" } = {}) {
    const keys = [...this.map.keys()]
      .filter((k) => k.startsWith(prefix))
      .map((name) => ({ name }));
    return { keys, list_complete: true };
  }
}

// Быстрые задержки, чтобы тесты не ждали продакшн-бюджет 55с.
function makeEnv(extra = {}) {
  return {
    BACKEND_URL: "https://backend.test",
    WEBHOOK_SECRET: "s3cret",
    STATE: new FakeKV(),
    RETRY_BUDGET_MS: 400,
    RETRY_FIRST_DELAY_MS: 10,
    RETRY_MAX_DELAY_MS: 25,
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

function updateRequest() {
  return new Request("https://router.test/webhook/s3cret", {
    method: "POST",
    headers: {
      "content-type": "application/json",
      "x-telegram-bot-api-secret-token": "s3cret",
    },
    body: JSON.stringify({ update_id: 1, message: { text: "hi" } }),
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

function bodyToJson(body) {
  const text = body instanceof ArrayBuffer ? Buffer.from(body).toString() : String(body);
  return JSON.parse(text);
}

// 1. Бодрый бэкенд: один прокси-вызов, секрет и тело прокинуты как есть.
{
  const calls = installFetch(() => new Response("ok", { status: 200 }));
  const resp = await worker.fetch(updateRequest(), makeEnv());
  assert.equal(resp.status, 200);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "https://backend.test/webhook/s3cret");
  assert.equal(calls[0].method, "POST");
  assert.equal(calls[0].headers.get("x-telegram-bot-api-secret-token"), "s3cret");
  assert.equal(bodyToJson(calls[0].body).update_id, 1);
  console.log("ok: proxies to backend with secret + body");
}

// 2. Холодный старт: первые два ответа 502, третий 200 — ретраи внутри запроса.
{
  const calls = installFetch(
    (n) => (n < 3 ? new Response("bad gateway", { status: 502 }) : new Response("ok", { status: 200 })),
  );
  const resp = await worker.fetch(updateRequest(), makeEnv({ RETRY_BUDGET_MS: 4000 }));
  assert.equal(resp.status, 200);
  assert.equal(calls.length, 3);
  assert.ok(calls.every((c) => c.url === "https://backend.test/webhook/s3cret"));
  console.log("ok: retries through 502 cold start");
}

// 3. Сетевой отказ потом успех — тоже ретраится.
{
  const calls = installFetch((n) => {
    if (n === 1) throw new Error("connect refused");
    return new Response("ok", { status: 200 });
  });
  const resp = await worker.fetch(updateRequest(), makeEnv({ RETRY_BUDGET_MS: 4000 }));
  assert.equal(resp.status, 200);
  assert.equal(calls.length, 2);
  console.log("ok: retries network error");
}

// 4. Бэкенд стабильно 5xx → 503 с числом попыток (Telegram доставит повторно).
{
  const calls = installFetch(() => new Response("boom", { status: 503 }));
  const resp = await worker.fetch(updateRequest(), makeEnv());
  assert.equal(resp.status, 503);
  const data = await resp.json();
  assert.equal(data.ok, false);
  assert.equal(data.attempts, calls.length);
  assert.ok(data.attempts >= 2, `expected >=2 attempts, got ${data.attempts}`);
  assert.equal(data.last_status, 503);
  console.log(`ok: 503 after ${calls.length} attempts`);
}

// 5. 4xx от бэкенда — ответ по существу, без ретраев.
{
  const calls = installFetch(() => new Response("Unauthorized", { status: 401 }));
  const resp = await worker.fetch(updateRequest(), makeEnv());
  assert.equal(resp.status, 401);
  assert.equal(calls.length, 1);
  console.log("ok: 4xx passthrough without retry");
}

// 6. /router-status — JSON-статус воркера.
{
  installFetch(() => {
    throw new Error("unexpected");
  });
  const resp = await worker.fetch(new Request("https://router.test/router-status"), makeEnv());
  const data = await resp.json();
  assert.equal(data.ok, true);
  assert.equal(data.service, "songbot-router");
  assert.equal(data.version, 3);
  assert.equal(data.backend, "https://backend.test");
  console.log("ok: /router-status");
}

// 7. Чужой путь/метод → 404, бэкенд не дёргается.
{
  const calls = installFetch(() => {
    throw new Error("unexpected fetch");
  });
  const resp = await worker.fetch(new Request("https://router.test/other"), makeEnv());
  assert.equal(resp.status, 404);
  assert.equal(calls.length, 0);
  console.log("ok: 404 for non-webhook paths");
}

// 8. BACKEND_URL не задан → 500 с понятной ошибкой.
{
  const resp = await worker.fetch(updateRequest(), makeEnv({ BACKEND_URL: "" }));
  assert.equal(resp.status, 500);
  const data = await resp.json();
  assert.equal(data.error, "BACKEND_URL is not configured");
  console.log("ok: 500 when BACKEND_URL missing");
}

// 9. /defer: без правильного секрета 403, с секретом кладёт задачу в KV.
{
  const env = makeEnv();
  const bad = await worker.fetch(deferRequest({ sid: "s1", at: 100, task: { topic: "кот" } }, "nope"), env);
  assert.equal(bad.status, 403);

  const badBody = await worker.fetch(deferRequest({ sid: "s1", at: 100 }), env);
  assert.equal(badBody.status, 400);

  const at = Date.now() / 1000 + 3600;
  const ok = await worker.fetch(
    deferRequest({ sid: "s1", at, task: { topic: "кот", user_id: 1, chat_id: 1 } }),
    env,
  );
  assert.equal(ok.status, 200);
  const raw = await env.STATE.get("deferred:s1");
  assert.ok(raw, "deferred item stored in KV");
  const item = JSON.parse(raw);
  assert.equal(item.sid, "s1");
  assert.equal(item.task.topic, "кот");
  assert.ok(Math.abs(item.at - at) < 1);
  console.log("ok: /defer validates secret and stores task in KV");
}

// 10. Cron: созревшая задача будит бэкенд через /internal/resume и удаляется.
{
  const env = makeEnv();
  installFetch(() => {
    throw new Error("unexpected fetch");
  });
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
  assert.equal(calls[0].method, "POST");
  assert.equal(calls[0].headers.get("x-songbot-secret"), "s3cret");
  const sent = bodyToJson(calls[0].body);
  assert.equal(sent.sid, "due");
  assert.equal(sent.task.topic, "кот");
  assert.equal(await env.STATE.get("deferred:due"), null, "due task removed");
  assert.ok(await env.STATE.get("deferred:future"), "future task kept");
  console.log("ok: cron resumes due task and keeps future one");
}

// 11. Cron: бэкенд спит/5xx → задача остаётся в KV до следующего раза.
{
  const env = makeEnv();
  await env.STATE.put(
    "deferred:retry",
    JSON.stringify({ sid: "retry", at: Date.now() / 1000 - 5, task: { topic: "кот" } }),
  );
  const calls = installFetch(() => new Response("bad gateway", { status: 502 }));
  await worker.scheduled({}, env, {});
  assert.ok(calls.length >= 2, "retried several times");
  assert.ok(await env.STATE.get("deferred:retry"), "task kept for next cron");
  console.log(`ok: cron keeps task after ${calls.length} failed attempts`);
}

// 12. Cron: 4xx от бэкенда — повторять бессмысленно, запись удаляется.
{
  const env = makeEnv();
  await env.STATE.put(
    "deferred:bad",
    JSON.stringify({ sid: "bad", at: Date.now() / 1000 - 5, task: { topic: "кот" } }),
  );
  installFetch(() => new Response("bad request", { status: 400 }));
  await worker.scheduled({}, env, {});
  assert.equal(await env.STATE.get("deferred:bad"), null);
  console.log("ok: cron drops task rejected with 4xx");
}

console.log("ALL ROUTER TESTS PASSED");
