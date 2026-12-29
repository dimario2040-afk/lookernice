# SongBot Router — Cloudflare Worker (бесплатно, без карты)

Постоянный URL вебхука, который переживает переезды бэкенда, сглаживает
холодный старт Render Free и **будит Render к сроку отложенных задач**.

```
Telegram ──POST /webhook/<secret>──▶ Worker ──ретраи внутри запроса──▶ Render
                                       │
                                       ├─ 5xx дольше ~55с → 503, Telegram повторит сам
                                       │
Бот ──POST /defer (X-Songbot-Secret)──▶ Worker KV `deferred:<sid>` (до 7 дней)
                                       │
cron */5 ── есть созревшая задача? ────┴── POST Render /internal/resume ──▶ Render
                                           (повтор до успеха; пусто = спит)
```

## Зачем

- **Холодный старт Render.** Render Free спит через ~15 мин без трафика, первые
  десятки секунд edge отдаёт 502. Worker ретраит доставку внутри одного запроса
  Telegram (~55 с); не вышло — 503, Telegram повторит позже.
- **Отложенные задачи.** Если вокальный генератор временно недоступен (квота
  ZeroGPU, Space лежит), бот откладывает задачу и шлёт её сюда (`/defer`).
  SQLite на Render эфемерный и теряется при засыпании — поэтому копия задачи
  живёт в KV. Cron раз в 5 минут проверяет KV; **только если задача созрела**,
  будит Render и возвращает задачу на `/internal/resume`.
- **Экономия 750ч/мес.** Cron не пингует бэкенд «просто так» — пустой KV
  означает, что Render спит. Пинг только под созревшую задачу.

## Деплой

```powershell
# 1. Логин и KV-неймспейс (один раз):
npx wrangler login
npx wrangler kv namespace create songbot-router-state
#    → id вставить в wrangler.toml ([[kv_namespaces]] binding = "STATE")

# 2. Секрет = SONGBOT_WEBHOOK_SECRET бота (тот же, что в URL webhook):
npx wrangler secret put WEBHOOK_SECRET

# 3. Деплой:
npx wrangler deploy
```

Проверка: `GET https://<worker>/router-status` →
`{"ok":true,"service":"songbot-router","version":3,"backend":"https://songbot-sne5.onrender.com"}`

## Подключение бота (Render env)

- `SONGBOT_WEBHOOK_URL=https://<worker>/webhook/<SONGBOT_WEBHOOK_SECRET>`
- `SONGBOT_ROUTER_URL=https://<worker>` — для `/defer`
- `SONGBOT_WEBHOOK_SECRET` — тот же, что в секрете воркера `WEBHOOK_SECRET`

## Эндпоинты

| Метод/путь | Назначение |
|---|---|
| `POST /webhook/<secret>` | Прокси на Render с ретраями (2xx/4xx — как есть; 5xx — ретрай ~55с) |
| `POST /defer` | Принять отложенную задачу `{sid, at, task}` (нужен `X-Songbot-Secret`) |
| `POST /internal/resume` (на Render) | Принимает задачу от cron-обработчика воркера |
| `GET /router-status` | JSON-статус воркера |
| cron `*/5` | Возврат созревших отложенных задач; без задач Render не трогает |
