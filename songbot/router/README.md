# SongBot Router — Cloudflare Worker (бесплатно, без карты) v5

Постоянный URL вебхука, который **никогда не заставляет Telegram ждать спящий
Render**, а тёплый Render получает апдейт мгновенно.

```
Telegram ──POST /webhook/<secret>──▶ Worker ──▶ KV inbox:<update_id> (24ч)
                                       │              │
                                       │ мгновенно 200 Telegram
                                       │              │
                                       │  waitUntil: доставить НАПРЯМУЮ из памяти
                                       │  (без KV.list!) → тёплый Render ~0.2с
                                       │  успех → ключ удалён, флаг не нужен
                                       │
                                       │  Render спит (5xx/таймаут):
                                       │  inbox_flag = timestamp + «просыпаюсь…»
                                       ▼  + cron */1: list inbox:* → ретраи ~85с
                                    Render /webhook/<secret>  (dedupe update_id в SQLite)

Бот ──POST /defer──▶ Worker KV deferred:<sid> ──▶ cron: в срок POST /internal/resume
```

## Зачем v5

В v4 быстрый путь после записи в KV вызывал `drainInbox()` → `KV.list()`.
Список ключей Cloudflare KV **eventually consistent** (кешируется до ~60с):
новый `inbox:<update_id>` мог не появиться в списке, флаг `inbox_flag` тут же
удалялся, и апдейт застревал в KV, а кнопки в Telegram отвечали через 30–50
секунд (или не отвечали вовсе). В v5:

- **тёплый путь** доставляет апдейт напрямую из памяти (тот самый `item`),
  без `KV.list`; на успехе удаляет ключ и **не трогает флаг**;
- **флаг** `inbox_flag = <timestamp>` ставится только если Render не ответил
  (спит/5xx/таймаут); в `waitUntil` при этом показывается
  `⏳ Секунду, просыпаюсь после сна…` + `typing`;
- **cron** раз в минуту читает флаг (дешёвое чтение), и только при флаге
  вызывает `KV.list(inbox:*)` и доставляет с ретраями до ~85с (пока Render
  поднимается); 2xx/4xx → ключ удаляется; 5xx/таймаут → остаётся до следующего
  cron;
- **очистка флага** — только если список пуст И флагу больше 3 минут
  (`INBOX_FLAG_HOLD_MS`): запас на кеш `KV.list`, чтобы не потерять только что
  записанный ключ. Пока флага нет, cron не делает `list` (лимит free KV
  1000 list/сутки не расходуется);
- TTL ключа 24ч — апдейт не теряется; повторный `update_id` перезаписывает тот
  же ключ; бот дополнительно дедуплицирует `update_id` в SQLite.

## Деплой

```powershell
cd songbot/router
npx wrangler deploy        # KV namespace songbot-router-state уже создан
# секреты (один раз):
#   npx wrangler secret put WEBHOOK_SECRET   (= SONGBOT_WEBHOOK_SECRET)
#   npx wrangler secret put TELEGRAM_TOKEN   (для typing/заметки о холодном старте)
```

Проверка: `GET https://<worker>/router-status` →
`{"ok":true,"service":"songbot-router","version":5,"backend":"https://songbot-sne5.onrender.com"}`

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
| `INBOX_FLAG_HOLD_MS` | `180000` | сколько держать флаг для запаса на кеш KV list |
| `RESUME_WAIT_MS` | `20000` | пауза между попытками `/internal/resume` |

Cron: `* * * * *` (раз в минуту). В простое — только чтение флага (100k
reads/сутки free) и списка `deferred:`; `inbox:*` list делается только при
наличии флага.
