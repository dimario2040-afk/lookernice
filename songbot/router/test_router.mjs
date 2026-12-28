// Оффлайн-тесты роутера: node songbot/router/test_router.mjs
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
}

function makeEnv() {
  return {
    PRIMARY_URL: "https://primary.test",
    STANDBY_URL: "https://standby.test",
    STATE: new FakeKV(),
  };
}

function installFetch(routes) {
  const calls = [];
  globalThis.fetch = async (url, init = {}) => {
    const u = String(url);
    calls.push({ url: u, method: init.method || "GET", headers: init.headers, body: init.body });
    for (const [pattern, handler] of routes) {
      if (u.startsWith(pattern)) return handler(u, init);
    }
    throw new Error(`unexpected fetch ${u}`);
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
    body: JSON.stringify({ update_id: 1, message: { text: "hi" } }),
  });
}

// 1. Активен primary → апдейт уходит на primary, заголовок-секрет и тело прокинуты.
{
  const env = makeEnv();
  const calls = installFetch([
    ["https://primary.test/", async () => new Response("ok", { status: 200 })],
  ]);
  const resp = await worker.fetch(updateRequest(), env);
  assert.equal(resp.status, 200);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, "https://primary.test/webhook/s3cret");
  assert.equal(calls[0].method, "POST");
  assert.equal(calls[0].headers.get("x-telegram-bot-api-secret-token"), "s3cret");
  assert.equal(JSON.parse(calls[0].body instanceof ArrayBuffer ? Buffer.from(calls[0].body).toString() : String(calls[0].body)).update_id, 1);
  console.log("ok: routes to primary");
}

// 2. Primary упал (сеть) → запрос уходит на standby, active становится standby.
{
  const env = makeEnv();
  const calls = installFetch([
    ["https://primary.test/", async () => { throw new Error("connect refused"); }],
    ["https://standby.test/", async () => new Response("ok", { status: 200 })],
  ]);
  const resp = await worker.fetch(updateRequest(), env);
  assert.equal(resp.status, 200);
  assert.deepEqual(calls.map((c) => c.url), [
    "https://primary.test/webhook/s3cret",
    "https://standby.test/webhook/s3cret",
  ]);
  assert.equal(await env.STATE.get("active"), "standby");
  console.log("ok: falls back to standby and remembers it");
}

// 3. Primary отвечает 502 → тоже фолбэк на standby.
{
  const env = makeEnv();
  installFetch([
    ["https://primary.test/", async () => new Response("bad gateway", { status: 502 })],
    ["https://standby.test/", async () => new Response("ok", { status: 200 })],
  ]);
  const resp = await worker.fetch(updateRequest(), env);
  assert.equal(resp.status, 200);
  assert.equal(await env.STATE.get("active"), "standby");
  console.log("ok: 5xx also triggers fallback");
}

// 4. Оба мертвы → 503 (Telegram повторит доставку позже).
{
  const env = makeEnv();
  installFetch([
    ["https://primary.test/", async () => { throw new Error("down"); }],
    ["https://standby.test/", async () => { throw new Error("down"); }],
  ]);
  const resp = await worker.fetch(updateRequest(), env);
  assert.equal(resp.status, 503);
  console.log("ok: 503 when both down");
}

// 5. Cron: primary жив → active=primary (даже если раньше был standby).
{
  const env = makeEnv();
  await env.STATE.put("active", "standby");
  const calls = installFetch([
    ["https://primary.test/healthz", async () => Response.json({ ok: true, hb_age: 1.5 })],
  ]);
  await worker.scheduled({ cron: "* * * * *" }, env, {});
  assert.equal(await env.STATE.get("active"), "primary");
  assert.equal(calls.length, 1);
  console.log("ok: cron switches back to healthy primary");
}

// 6. Cron: primary мёртв → active=standby + пинг standby для пробуждения.
{
  const env = makeEnv();
  const calls = installFetch([
    ["https://primary.test/healthz", async () => { throw new Error("down"); }],
    ["https://standby.test/healthz", async () => Response.json({ ok: true, hb_age: 0.5 })],
  ]);
  await worker.scheduled({ cron: "* * * * *" }, env, {});
  assert.equal(await env.STATE.get("active"), "standby");
  assert.deepEqual(calls.map((c) => c.url), [
    "https://primary.test/healthz",
    "https://standby.test/healthz",
  ]);
  console.log("ok: cron fails over to standby and wakes it");
}

// 7. Cron: протухший heartbeat (hb_age > 180) считается мёртвым.
{
  const env = makeEnv();
  installFetch([
    ["https://primary.test/healthz", async () => Response.json({ ok: true, hb_age: 999 })],
    ["https://standby.test/healthz", async () => Response.json({ ok: true, hb_age: 1 })],
  ]);
  await worker.scheduled({ cron: "* * * * *" }, env, {});
  assert.equal(await env.STATE.get("active"), "standby");
  console.log("ok: stale heartbeat triggers failover");
}

// 8. /router-status отдаёт активный бэкенд.
{
  const env = makeEnv();
  await env.STATE.put("active", "standby");
  const resp = await worker.fetch(new Request("https://router.test/router-status"), env);
  const data = await resp.json();
  assert.equal(data.ok, true);
  assert.equal(data.active, "standby");
  console.log("ok: /router-status");
}

console.log("ALL ROUTER TESTS PASSED");
