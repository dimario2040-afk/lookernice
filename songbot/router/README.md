# SongBot Router — Cloudflare Worker (бесплатно, без карты) v4

Постоянный URL вебхука, который **никогда не заставляет Telegram ждать спящий
Render** и будит бэкенд по сообщению.

```
Telegram ──POST /webhook/<secret>──▶ Worker ──▶ KV inbox:<update_id> (24ч)
                                       │              │
                                       │ мгновенно 200 Telegram
                                       │              │
                                       │  waitUntil: доставить на Render (тёплый — сразу)
                                       │  cron */1: если есть inbox_flag — доставить
                                       │            с ретраями ~85с (пока Render просыпается)
                                       ▼
                                    Render /webhook/<secret>  (dedupe update_id в SQLite)

Бот ──POST /defer──▶ Worker KV deferred:<sid> ──▶ cron: в срок POST /internal/resume
```

## Зачем

- **Мгновенный 200 Telegram.** Апдейт кладётся в KV (`inbox:<update_id>`) и
  Telegram сразу получает `200 {}` — никаких `pending`, 502 и «Wrong response».
  Повторная доставка того же `update_id` перезаписывает тот же ключ.
- **Пробуждение по сообщению.** Получив апдейт, воркер сразу пытается
  доставить его на Render (в т.ч. разбудить cold start) в `ctx.waitUntil`.
  Не успел за ~25с — **cron каждую минуту** добивает: флаг `inbox_flag` →
  list `inbox:*` → POST на Render с ретраями до ~85с, пока Render встаёт.
  2xx/4xx → ключ удаляется; таймаут/5xx → остаётся до следующего cron.
  TTL ключа 24ч — апдейт не теряется.
- **Отложенные задачи.** Если вокальный генератор временно недоступен (квота
  ZeroGPU), бот шлёт задачу `/defer` → KV `deferred:<sid>` (7 дней). Cron в
  срок будит Render и возвращает её на `/internal/resume`.
- **Экономия 750ч/мес.** Cron сам Render не пингует: читает KV-флаг/список и
  трогает бэкенд, только когда есть что доставить.

## Деплой

```powershell
cd songbot/router
npx wrangler deploy        # KV namespace songbot-router-state уже создан
# секрет (один раз): npx wrangler secret put WEBHOOK_SECRET  (= SONGBOT_WEBHOOK_SECRET)
```

Проверка: `GET https://<worker>/router-status` →
`{"ok":true,"service":"songbot-router","version":4,"backend":"https://songbot-sne5.onrender.com"}`

## Подключение бота (Render env)

- `SONGBOT_WEBHOOK_URL=https://<worker>/webhook/<SONGBOT_WEBHOOK_SECRET>`
- `SONGBOT_ROUTER_URL=https://<worker>` — для `/defer`
- В воркере секрет `WEBHOOK_SECRET` = тот же `SONGBOT_WEBHOOK_SECRET`
  (воркер сам проверяет заголовок `X-Telegram-Bot-Api-Secret-Token`).

## Настройки воркера (`[vars]`/env)

| Переменная | По умолчанию | Смысл |
|---|---|---|
| `BACKEND_URL` | — | `https://songbot-sne5.onrender.com` |
| `INBOX_CRON_BUDGET_MS` | `85000` | сколько cron ждёт холодный старт на доставку inbox |
| `INBOX_FAST_BUDGET_MS` | `25000` | быстрая фоновая попытка после ответа Telegram |
| `INBOX_RETRY_WAIT_MS` | `8000` | пауза между ретраями доставки |
| `RESUME_WAIT_MS` | `20000` | пауза между попытками `/internal/resume` |

Cron: `* * * * *` (раз в минуту; KV-лимиты free: 1 чтение флага/мин = 1440/сутки
из 100k, list только когда есть недоставленное).
