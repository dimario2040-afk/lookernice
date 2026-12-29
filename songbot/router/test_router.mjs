// Оффлайн-тесты роутера v2 (один бэкенд + ретраи холодного старта):
//   node songbot/router/test_router.mjs
import assert from "node:assert/strict";
import worker from "./worker.mjs";

// Быстрые задержки, чтобы тесты не ждали продакшн-бюджет 55с.
function makeEnv(extra = {}) {
  return {
    BACKEND_URL: "https://backend.test",
    RETRY_BUDGET_MS: 400,
    RETRY_FIRST_DELAY_MS: 10,
    RETRY_MAX_DELAY_MS: 25,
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
  assert.equal(data.version, 2);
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

console.log("ALL ROUTER TESTS PASSED");
