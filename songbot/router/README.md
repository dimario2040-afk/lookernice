# SongBot Router — Cloudflare Worker (бесплатно, без карты)

Постоянный URL вебхука, который переживает переезды бэкенда и сглаживает
холодный старт Render Free. Схема:

```
Telegram ──POST /webhook/<secret>──▶ Worker ──ретраи внутри запроса──▶ Render
                                        │
                                        └─ 5xx дольше ~55с → 503,
                                           Telegram доставит апдейт повторно сам
```

## Почему без cron-пинга

Render Free даёт **750 инстанс-часов в месяц на весь workspace** — их уже почти
целиком тратит MOG-бот (`lookernice-bot`). Ежеминутный `/healthz` держал бы
SongBot бодрым 24/7 и исчерпал бы лимит к середине месяца — тогда Render
приостановил бы **все** free-сервисы аккаунта до 1 числа. Поэтому:

- Worker **не** пингует бэкенд по расписанию.
- SongBot спит в простое; любое сообщение Telegram будит его само.
- Дедупликация `update_id` на стороне бота (таблица `processed_updates`)
  защищает от повторной обработки при ретраях Telegram/Worker.

## Деплой (один раз)

```powershell
# 1. Логин Cloudflare (откроет браузер, нажать Allow):
npx wrangler login

# 2. Деплой воркера из папки router:
cd songbot/router
npx wrangler deploy
# URL воркера будет вида https://songbot-router.<субдомен>.workers.dev
```

KV-неймспейс больше не нужен (один бэкенд, состояние не храним).

## Подключение бота

1. Узнай URL воркера: `https://songbot-router.<твой-субдомен>.workers.dev`.
2. Пропиши на Render (Env) `SONGBOT_WEBHOOK_URL`:
   `https://songbot-router.<субдомен>.workers.dev/webhook/<SONGBOT_WEBHOOK_SECRET>`
   — тот же секрет, что уже используется ботом.
3. Перезапусти/передеплой бэкенд: при старте бот сам вызовет `setWebhook`
   на URL воркера. Проверка:
   `curl https://songbot-router.<субдомен>.workers.dev/router-status`
   → `{"ok":true,"service":"songbot-router","version":2,"backend":"https://songbot-sne5.onrender.com"}`

`/healthz` бота теперь показывает и Telegram-диагностику (`tg`: pending,
последняя ошибка доставки) — удобно ловить «wrong response 502» и потерянные
апдейты.

## Поведение

| Ситуация | Что делает Worker |
|---|---|
| Бэкенд бодрый | Проксирует как есть (2xx/4xx — ответ по существу) |
| Бэкенд просыпается (5xx) | Ретраит с нарастающей паузой до ~55с внутри одного запроса |
| Не разбудили за бюджет | 503 → Telegram повторит доставку позже; апдейт не теряется |
| GET `/` или `/router-status` | JSON-статус воркера |

Если появится второй Always-On бэкенд — расширить `worker.mjs` списком
`BACKEND_URL`/`BACKUP_URL` и вернуть фейловер (история: в v1 был KV + cron).
