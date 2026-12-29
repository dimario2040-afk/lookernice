# SongBot — бесплатный Telegram-генератор песен

Отдельный бот в папке `songbot/` (не трогает MOG-бота). Пользователь пишет тему →
отвечает на 2–3 кнопки (настроение, жанр, вокал) → задача встаёт в очередь SQLite →
воркер сочиняет текст и генерирует звук → бот присылает MP3 + обложку + текст песни.

**Для конечного пользователя всё всегда бесплатно.**

## Как получается звук (водопад)

0. **ACE-Step 1.5** («своё суно», облачный Modal serverless GPU или локальный
   REST API) — основной вокальный уровень: русский вокал, сложные стили
   (индастриал-метал в духе Рамштайна, поп-шансон в духе Сердючки и др. —
   см. `songbot/styles.py`). Включается переменной `ACESTEP_API_URL`
   (например, HTTPS-эндпоинт Modal). Бесплатно в пределах $30/мес кредитов
   Modal Starter; при недоступности уходит в cooldown и пропускается.
1. **Suno** (неофициальный web API, пул cookie) — фолбэк, если ACE-Step не
   настроен/упал. Если пул пуст или Suno требует капчу/кончились кредиты —
   уровень пропускается, аккаунт уходит в cooldown.
2. **Hugging Face MusicGen** (если задан `HF_TOKEN`) — бесплатный облачный
   инструментал по описанию стиля.
3. **Локальный синтезатор** (чистый numpy, всегда работает, 1–6 секунд на CPU) —
   аранжировка под жанр/настроение/BPM/тональность, MP3 через `lameenc`.
   Это **инструментал**: текст песни приходит отдельным сообщением, вокала нет.

Текст песни сочиняет бесплатный водопад LLM (те же ключи, что у MOG-бота):
Groq → Gemini → z.ai → OpenRouter → AIHubMix → DashScope. Если все молчат —
детерминированный шаблонный автор (песня всё равно будет).

## Архитектура надёжности (анти-отказыватель)

```
Telegram
   │  webhook (постоянный URL)
   ▼
[ Cloudflare Worker router ]  ← cron раз в минуту проверяет /healthz
   │  PRIMARY (всегда онлайн)            │  STANDBY (спит, будится запросом)
   ▼                                     ▼
Fly.io: melodycreate-bot.fly.dev     Render Free: <songbot>.onrender.com
512 МБ + диск 1 ГБ (SQLite)          0.1 CPU / 512 МБ, без диска
   │                                     │
   └────────── оба умеют /webhook/<secret>, /healthz, /stats ─────────┘
```

- **Primary — Fly.io** (рекомендуется). Машина `shared-cpu-1x/512MB` всегда включена,
  постоянный том `/data` (SQLite переживает перезапуски), нет сна и лимита 750 часов.
  На Free-плане Fly с привязанной картой дают **$5 usage/мес**, а 512 МБ + том 1 ГБ
  стоят ~$3.84/мес → **фактически $0**. Деплоить нужно **одну** машину
  (`--ha=false`), иначе Fly создаст две и выйдет за $5 (тогда Free-план
  автоматически станет Developer и спишет весь месяц с первого цента).
  Если 512 МБ мало — `memory = "1gb"` в `fly.toml` (≈$1.9/мес сверх $5).
- **Standby — Render Free** (опционально). Обычно спит и не тратит 750 общих
  инстанс-часов аккаунта (их почти все занимает MOG-бот). Просыпается, когда роутер
  переключает на него трафик.
- **Роутер — Cloudflare Worker** (`songbot/router/`). Бесплатный план, без карты.
  Telegram шлёт апдейты на постоянный URL воркера; воркер проксирует на активный
  бэкенд, при ошибке/5xx автоматически пробует второй и запоминает его в KV.
  Cron-триггер раз в минуту проверяет `/healthz` primary (в т.ч. `hb_age` —
  свежесть heartbeat процесса): жив → `active=primary`, мёртв → `active=standby`
  и пинг standby, чтобы разбудить Render.
- **Вариант без Cloudflare** — `.github/workflows/songbot-failover.yml` +
  `songbot/scripts/failover.py`: раз в 10 минут проверяет бэкенды и сам
  переставляет webhook через Telegram Bot API (`getWebhookInfo`/`setWebhook`).
  Работает без новых аккаунтов, но cron GitHub неточный (может опаздывать на
  часы), поэтому это запасной вариант. Если задан `SONGBOT_WEBHOOK_URL` (роутер),
  workflow видит его и ничего не делает.
- **Почему не round-robin между хостами?** У бота локальная SQLite (задачи, квоты,
  /status). Round-robin размазал бы состояние по инстансам и сломал бы /status и
  лимиты. Поэтому active-passive: весь трафик идёт на один живой бэкенд, второй
  подхватывает только при отказе.

Проверка вживую: `GET https://<worker>/router-status` → `{"ok":true,"active":"primary",...}`.

## Быстрый старт: Fly.io (primary)

Один раз на компьютере (PowerShell, из корня репозитория):

```powershell
# 1. Установить flyctl (если ещё нет) и войти/зарегистрироваться (нужна карта для $5/мес credit)
iwr https://fly.io/install.ps1 -useb | iex
# перезапустить терминал
fly auth signup    # или fly auth login

# 2. Токен @MelodyCreate_bot из @BotFather положить в переменную и запустить скрипт:
$env:SONGBOT_TELEGRAM_TOKEN = "123456:ABC..."
powershell -ExecutionPolicy Bypass -File songbot\scripts\fly_setup.ps1
```

`fly_setup.ps1` сам:
- создаст приложение `melodycreate-bot` (имя из `songbot/fly.toml`) и том `songbot_data` 1 ГБ;
- импортирует секреты: токен бота, сгенерированный `SONGBOT_WEBHOOK_SECRET`, и
  LLM-ключи из корневого `.env` (`GROQ_API_KEY`, `GEMINI_API_KEY`, `MODEL_API_KEY`,
  `AIHUBMIX_API_KEY` и т.д.), плюс `SUNO_COOKIE`/`TWOCAPTCHA_KEY`/`HF_TOKEN`, если они есть;
- создаст deploy-токен Fly и положит в GitHub secrets/vars: `FLY_API_TOKEN`,
  `SONGBOT_TELEGRAM_TOKEN`, `SONGBOT_WEBHOOK_SECRET`, `SONGBOT_PRIMARY_URL`.

Дальше `git push` в `main` → workflow `songbot-keepalive.yml` (job `deploy_fly`)
собирает Docker-образ из `songbot/` и выкатывает **одну** машину
(`flyctl deploy --remote-only --ha=false`). Вручную: `cd songbot; fly deploy --ha=false`.

Проверка: `https://melodycreate-bot.fly.dev/healthz` →
`{"ok":true,"app":"songbot","hb_age":0.4,"queue":0,...}` и в логах Fly
(`fly logs -a melodycreate-bot`) — `webhook установлен: ...`.

## Standby на Render Free (опционально)

Dashboard → New → Web Service из этого же репозитория:
- Root Directory: **пусто** (репо-рут)
- Build Command: `pip install --upgrade pip && pip install -r songbot/requirements.txt`
- Start Command: `python -m songbot`
- Health Check Path: `/healthz`, Plan: Free
- Env: `SONGBOT_TELEGRAM_TOKEN`, `SONGBOT_WEBHOOK_SECRET` (**тот же, что на Fly**),
  LLM-ключи, `PYTHON_VERSION=3.12.16` (не 3.12.1 — там баг typing Union), `SONGBOT_KEEPALIVE=0`;
  если используется роутер — ещё `SONGBOT_WEBHOOK_URL` (URL воркера, одинаковый на
  обоих хостах). Без роутера Render сам поставит webhook на себя при старте — но
  тогда после переключения роутером обратно на Fly его нужно разбудить/переключить
  (этим занимается failover-workflow/роутер).
- В GitHub secrets добавить `SONGBOT_DEPLOY_HOOK` (Deploy Hook из Render → Settings),
  в vars — `SONGBOT_STANDBY_URL=https://<songbot>.onrender.com`.

## Роутер на Cloudflare Worker (рекомендуется)

Бесплатный аккаунт Cloudflare (карта не нужна), один раз:

```powershell
cd songbot\router
npx wrangler login
npx wrangler kv namespace create SONG_BOT_STATE
# вставь id из вывода в wrangler.toml вместо PASTE_KV_NAMESPACE_ID_HERE
# проверь PRIMARY_URL/STANDBY_URL в [vars] wrangler.toml
npx wrangler deploy
```

Затем:
1. Узнай URL воркера: `https://songbot-router.<твой-субдомен>.workers.dev`.
2. Задай на **обоих** бэкендах (Fly: `fly secrets set -a melodycreate-bot ...`,
   Render: Env) одинаковые `SONGBOT_WEBHOOK_SECRET` и
   `SONGBOT_WEBHOOK_URL=https://songbot-router.<субдомен>.workers.dev/webhook/<secret>`.
   Токен воркеру не нужен: он просто проксирует путь `/webhook/<secret>` и заголовок
   `X-Telegram-Bot-Api-Secret-Token`, который проверяет сам бэкенд.
3. Перезапусти бэкенды (или передеплой) — бот сам вызовет `setWebhook` на URL воркера.
   Проверка: `curl https://<worker>/router-status` → `{"ok":true,"active":"primary",...}`.
4. Чтобы GitHub-failover не конфликтовал с роутером, задай в GitHub vars
   `SONGBOT_WEBHOOK_URL` тем же URL — workflow увидит его и пропустит переключение.

## Своё суно: ACE-Step 1.5 в облаке Modal (бюджет 0 ₽)

Полностью серверная генерация с вокалом — ПК может быть выключен.

1. Зарегистрируйся на modal.com (Starter: $30 compute-кредитов каждый месяц,
   карта не нужна) и один раз войди: `modal token new` (или
   `uv tool install modal`, затем `modal token new`).
2. Из корня репозитория:
   ```powershell
   python songbot/scripts/orchestrate.py --all
   ```
   Скрипт сам: создаст секрет `songbot-ace` (случайный `ACESTEP_API_KEY`),
   скачает веса ACE-Step 1.5 (XL 4B turbo BF16 + 2B turbo + LM 0.6B) на Modal
   Volume, задеплоит `songbot/cloud/ace_modal.py` (CPU 16 ядер, scale-to-zero,
   `max_containers=1`),
   пропишет `ACESTEP_API_URL` / `ACESTEP_API_KEY` в Render и запустит деплой
   бота, затем проверит `/healthz`.
3. Отдельные шаги: `--modal-download`, `--modal-deploy`, `--render-push`,
   `--check`.

Стили: `songbot/styles.py` — 11 пресетов, включая `rammstein` (индастриал-метал:
маршевый ритм, тяжёлые гитары, тёмная электроника, низкий драматичный вокал) и
`serdyuchka` (поп-шансон/эстрада: гармошка, синты, игривый артистичный вокал).
В форме `/song` это кнопки «🤘 Индастриал-метал» и «🪗 Поп-шансон».

## Переменные окружения

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `SONGBOT_TELEGRAM_TOKEN` (или `SONG_TELEGRAM_TOKEN`) | — | **обязательно**, токен отдельного бота |
| `RENDER_EXTERNAL_URL` / `PUBLIC_URL` / `FLY_APP_NAME` / `HF_SPACE_HOST` | — | из чего вычисляется публичный HTTPS-URL (Fly и Render подставляют сами) |
| `SONGBOT_WEBHOOK_URL` | — | полный URL webhook для Telegram (URL роутера + `/webhook/<secret>`); пусто = `PUBLIC_BASE_URL/webhook/<secret>` |
| `SONGBOT_WEBHOOK_SECRET` | случайный | secret_token webhook + часть пути; **одинаковый** на всех бэкендах и в GitHub secrets |
| `PORT` | `8080` | порт (Render/Fly задают сами; в `fly.toml` = 8080) |
| `SONGBOT_DB_PATH` | `songbot/songbot.db` | путь к SQLite (в Docker/Fly = `/data/songbot.db`) |
| `SONGBOT_DAILY_LIMIT` | `10` | генераций на пользователя в сутки (МСК) |
| `SONGBOT_QUOTA_TZ_OFFSET` | `3` | часовой пояс сброса лимита |
| `SONGBOT_MAX_TOPIC_LEN` | `400` | максимальная длина темы |
| `SONGBOT_WORKERS` | `1` | воркеров параллельно |
| `SONGBOT_ADMIN_IDS` / `ADMIN_IDS` | — | Telegram ID админов для `/stats` |
| `SONGBOT_KEEPALIVE` | `0` | `1` = пинговать себя 24/7 (на Fly не нужно; на Render жжёт 750ч) |
| `SUNO_COOKIE` | — | Cookie с `suno.com` (одна строка) |
| `SUNO_COOKIES` | — | JSON-массив cookie или по строке / через `|||` |
| `SUNO_MODEL` | `chirp-v3-5` | модель Suno |
| `SUNO_WAIT_SECONDS` / `SUNO_POLL_SECONDS` | `180` / `12` | ожидание и период опроса Suno |
| `TWOCAPTCHA_KEY` / `RUCAPTCHA_KEY` | — | решение hCaptcha (платно, необязательно) |
| `SUNO_HCAPTCHA_SITEKEY` | — | если автоопределение sitekey не сработает |
| `ACESTEP_API_URL` | — | HTTPS-эндпоинт ACE-Step 1.5 (Modal) или `http://127.0.0.1:8001`; пусто = уровень выключен |
| `ACESTEP_API_KEY` | — | Bearer-ключ ACE-Step API (секрет `songbot-ace` в Modal) |
| `ACESTEP_MODEL` | `acestep-v15-xl-turbo` | DiT-модель ACE-Step (должна совпадать с `ACESTEP_CONFIG_PATH` на Modal) |
| `ACESTEP_ENABLED` / `ACESTEP_COOLDOWN` | `1` / `120` | вкл/выкл и cooldown после ошибки (сек) |
| `ACESTEP_TIMEOUT` / `ACESTEP_POLL_SECONDS` | `1200` / `5` | ожидание и период опроса задачи |
| `ACESTEP_BATCH_SIZE` / `ACESTEP_THINKING` / `ACESTEP_STEPS` | `1` / `0` / `8` | параметры генерации |
| `HF_TOKEN` | — | бесплатный токен Hugging Face для MusicGen |
| `HF_MUSIC_MODELS` / `HF_TIMEOUT` | `facebook/musicgen-small,facebook/musicgen-medium` / `150` | HF MusicGen |
| `GROQ_API_KEY`, `GEMINI_API_KEY`, `MODEL_API_KEY`, `AIHUBMIX_API_KEY`, `DASHSCOPE_API_KEY`, `OPENROUTER_API_KEY` | — | ключи LLM (общие с MOG) |
| `SONGBOT_LLM_TIMEOUT` / `SONGBOT_LLM_DEADLINE` | `15` / `45` | таймауты LLM |
| `SONGBOT_SR` / `SONGBOT_MP3_BITRATE` | `32000` / `128` | локальный синтез |

## Suno cookie и капча

- Cookie берётся из браузера: зайди на `suno.com`, DevTools → Network → любой запрос →
  заголовок `Cookie` целиком (нужен как минимум `__client`, лучше весь).
- Несколько аккаунтов: `SUNO_COOKIES='["cookie1","cookie2"]'` — пул. При 429/капче/
  истечении cookie аккаунт уходит в cooldown (429 — 30 мин, капча — 5 мин,
  auth — 6 ч, кредиты — до полуночи UTC), задача идёт на следующий аккаунт.
- Если Suno просит hCaptcha, а `TWOCAPTCHA_KEY` не задан — аккаунт получает
  cooldown 5 минут и задача сразу уходит на HF/локальный синтез.
- С `TWOCAPTCHA_KEY` бот попробует решить hCaptcha (sitekey ищется в `suno.com/create`
  или задаётся `SUNO_HCAPTCHA_SITEKEY`). Стоит ~$1–3 за 1000 решений, но Suno может
  менять API/защиту в любой момент — это неофициальная интеграция.

## Бесплатные хостинги: что реально работает (декабрь 2026)

| Хостинг | Что даёт | Нюансы |
|---|---|---|
| **Fly.io Free** ($5 credit/мес с картой) | always-on 256MB — $2.19/мес, 512MB — $3.69/мес, 1GB — $6.70/мес; тома $0.15/ГБ; без сна | нужна карта; 512MB+1ГБ том ≈ $3.84 < $5 → $0; превысишь $5 — автоматически Developer и счёт за весь месяц; деплоить `--ha=false` |
| **Render Free** | 750 инстанс-часов/мес на весь workspace, 0.1 CPU/512MB | сон через 15 мин, эфемерный диск, при исчерпании 750ч **все** free-сервисы аккаунта приостанавливаются до конца месяца; MOG уже занимает почти все часы → годится только как спящий standby |
| **Oracle Cloud Always Free** | ARM VM 4 ядра/24 ГБ RAM, 200 ГБ диска, навсегда | самая щедрая бесплатная VM, но регистрация с картой и частыми отказами |
| **Google Cloud Free** | e2-micro VM (1 ГБ, 30 ГБ диск) в US-регионах или Cloud Run 180k vCPU-с/мес | нужен billing-аккаунт с картой; Cloud Run любит засыпать (scale-to-zero) |
| **Hugging Face Spaces** | Docker Space: 2 vCPU/16 ГБ/RAM 50 ГБ диск | с 2026 Docker/Gradio Space требуют PRO (~$9/мес); бесплатно только 2 Gradio ZeroGPU Space — не для 24/7 бота |
| **Koyeb** | — | бесплатный тариф убран (Pro $29/мес + compute) |
| **GitHub Actions** (репо публичный) | минуты бесплатно/без лимита | cron-расписания сильно опаздывают/пропускаются (наблюдали ~5 запусков/сутки вместо 144) → только как вспомогательный watchdog/деплой, не как хостинг |
| **VPS** (Hetzner ~€4, Timeweb/Aeza ~200–300₽/мес) | 1–2 ГБ RAM, 24/7, Docker | платно, но самый предсказуемый вариант; можно держать и MOG, и SongBot на одной машине |

## Лимиты и деньги (честно)

- **Suno**: бесплатный аккаунт ~50 кредитов/день (10 на генерацию = ~5 песен/день);
  Pro $10/мес: 2500 кредитов/мес = ~250 песен/мес. На 100 пользователей × 10
  песен/день = 30 000 песен/мес Suno физически не покроет. Поэтому водопад:
  Suno даёт «настоящие» вокальные песни, пока есть кредиты, остальное закрывают
  HF MusicGen (инструментал) и локальный синтез (инструментал + текст).
- **SQLite**: на Fly том `/data` постоянный — очередь/квоты переживают рестарты.
  На Render Free диск эфемерный (сбрасывается при каждом пробуждении/деплое).
- **Деплой на Fly** пересоздаёт машину с тем же томом — SQLite сохраняется.

## Локальный запуск и тесты

```powershell
pip install -r songbot/requirements.txt
$env:SONGBOT_TELEGRAM_TOKEN="123456:ABC..."   # или в .env
python -m songbot                              # без PUBLIC_URL → polling
python -m unittest discover -s songbot/tests -t . -v        # Python-тесты (без сети)
node songbot/router/test_router.mjs                         # тесты роутера (без сети)
python songbot/scripts/failover.py                          # dry-run логики без секретов — skip
```

Тесты покрывают: локальный синтез (MP3/WAV), обложки, шаблонные тексты,
Suno-клиент против мок-сервера, SQLite (очередь, квоты, отмена, пул аккаунтов),
водопад с отменой, полный цикл `process_task` с фейковым ботом, логику
failover-скрипта и роутера (Node, с мок-fetch).

## Структура

```
songbot/
  __main__.py        python -m songbot
  bot.py             aiogram: команды, FSM, клавиатуры, воркер, webhook/healthz, heartbeat
  config.py          env-конфиг (корневой .env и songbot/.env; Fly/Render авто-URL)
  db.py              SQLite: tasks, suno_accounts, квоты
  llm.py             LLM-водопад текста + шаблонный автор + модерация
  pipeline.py        водопад: Suno → HF → локальный синтез
  audio_utils.py     MP3/WAV нормализация, обложка
  providers/
    suno.py          неофициальный Suno web API, пул cookie, 2captcha
    hf.py            HF Inference MusicGen
    local_synth.py   процедурный синтезатор на numpy
    base.py          типы провайдеров
  Dockerfile         образ для Fly.io / Docker (контекст сборки — songbot/)
  .dockerignore
  fly.toml           Fly.io: 1 машина 512MB + том /data, всегда онлайн
  render.yaml        пример Render-сервиса (standby)
  router/
    worker.mjs       Cloudflare Worker: прокси + фейловер + cron health-check
    wrangler.toml    конфиг воркера (KV, vars, cron)
    test_router.mjs  оффлайн-тесты роутера (node)
  scripts/
    fly_setup.ps1    one-time настройка Fly + GitHub secrets/vars
    failover.py      альтернативный анти-отказыватель через Telegram setWebhook
  tests/
    test_core.py
    test_failover.py
  requirements.txt
  README.md
```
