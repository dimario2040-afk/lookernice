# SongBot — бесплатный Telegram-генератор песен

Отдельный бот в папке `songbot/` (не трогает MOG-бота). Любое сообщение в личке —
только повод открыть меню (генерация с текста не стартует). Путь пользователя:
**🎵 Создать песню** → тема или свои стихи → карточка черновика (настроение,
жанр, вокал можно поменять кнопками) → **🚀 Создать песню** → задача встаёт в
очередь SQLite → воркер сочиняет текст и генерирует звук → бот присылает MP3,
текст и полигональный клип.

**Для конечного пользователя всё всегда бесплатно.**

## Как получается звук (водопад)

0. **ACE-Step 1.5 — свой REST API** (опционально: Modal/локальный сервер).
   Включается переменной `ACESTEP_API_URL`. Modal Starter даёт $30/мес кредитов,
   **но требует привязанную карту** — поэтому сейчас этот уровень обычно
   выключен (см. следующий пункт).
1. **ACE-Step 1.5 через ZeroGPU Space'ы HF** («своё суно» без карты) — основной
   вокальный уровень по умолчанию: готовые gradio-приложения ACE-Step 1.5
   (XL 4B turbo) на Hugging Face, вызываются списком `ACESTEP_HF_SPACES`.
   Русский вокал, сложные стили (индастриал-метал в духе Рамштайна,
   поп-шансон в духе Сердючки — см. `songbot/styles.py`). Квота ZeroGPU
   считается на вызывающего: ~2 мин GPU/день анонимно, ~5 мин/день с
   бесплатным HF-токеном; при исчерпании — cooldown до сброса.
2. **Suno** (неофициальный web API, пул cookie) — фолбэк, если нужен «настоящий»
   Suno-звук. Если пул пуст или Suno требует капчу/кончились кредиты —
   уровень пропускается, аккаунт уходит в cooldown.
3. **Hugging Face MusicGen** (если задан `HF_TOKEN`) — бесплатный облачный
   инструментал по описанию стиля.
4. **Локальный синтезатор** (чистый numpy, всегда работает, 1–6 секунд на CPU) —
   аранжировка под жанр/настроение/BPM/тональность, MP3 через `lameenc`.
   Это **инструментал**: текст песни приходит отдельным сообщением, вокала нет.

Текст песни сочиняет бесплатный водопад LLM (те же ключи, что у MOG-бота):
Groq → Gemini → z.ai → OpenRouter → AIHubMix → DashScope. Если все молчат —
детерминированный шаблонный автор (песня всё равно будет).

**Поллинг вокала.** Если вокальные генераторы настроены, но временно недоступны
(квота ZeroGPU, Space спит/лежит, cooldown), водопад НЕ сдаётся сразу в
local-synth: задача откладывается (`pending` + `not_before`), пользователь
получает ETA («повторю через ~N ч, ≈ завтра в 12:31 МСК»), а копия задачи
уходит в Cloudflare Worker (KV) — cron воркера будит Render в срок и
возвращает задачу на `/internal/resume`. Продолжаем, пока не получим вокал
или не выйдет `SONGBOT_VOCAL_MAX_WAIT_HOURS` (36 ч) — тогда отдаём демо.

**Мастеринг.** После генерации (кроме `local-synth`) MP3 прогоняется на CPU
нашего HF Space (`/master_audio`, без ZeroGPU): highpass → компрессор →
`loudnorm` −14 LUFS → лимитер, затем MP3 **256 kbps / 44.1 kHz stereo**.
Тяжёлый ffmpeg не грузит Render (вебхуки и кнопки остаются отзывчивыми);
если Space недоступен/таймаут — бот просто отправляет исходный звук.
Отключается `SONGBOT_MASTERING=0`.

**Полигональное видео.** После каждого трека бот рисует низкополигональное
MP4 под музыку (энергия аудио → пульс фона и вращающегося 3D-икосаэдра) и
присылает видео отдельным сообщением. Рендер идёт на CPU нашего HF Space
(`/render_video`) — GPU-квоту ZeroGPU не тратит; отключается
`SONGBOT_POLY_VIDEO=0`. Видео **720×1280 (20 fps)** с титром-хуком (первая
строка припева, шрифт DejaVuSans-Bold с кириллицей), водяным знаком
`@username` бота и аудио AAC 192k — готово для Shorts/Reels/Stories
(`SONGBOT_POLY_VIDEO_VERTICAL=0` — квадрат 720×720).

**Свои стихи.** В мастере «🎵 Создать песню» многострочное сообщение (или текст
с тегами `[Куплет]/[Припев]/[Verse]`) считается готовыми стихами: LLM оформляет
только название/стиль/caption, а текст уходит в ACE-Step как есть (русские теги
секций нормализуются в английские). Одиночная фраза — тема для LLM. Свободный
текст вне мастера не запускает генерацию: бот показывает меню и подсказку.

**Воронка (виральность).** Каждый трек и видео несут `@username` бота и кнопки
«🎁 Поделиться» / «🎵 Сделать свою» с реф-ссылкой `t.me/<bot>?start=ref_<uid>`.
За нового друга по ссылке: **+2 песни** пригласившему и **+1** другу к дневному
лимиту (`user_bonus`); дубли не считаются (`referrals`). События
`start/song/song_done/video/deferred/referral` пишутся в `events`; сводка
воронки — админская команда `/funnel`. Для замера площадок без внешних метрик
ссылка может нести метку источника `t.me/<bot>?start=ref_<uid>_<src>` (например
`_tg`, `_vk`, `_rd`, `_rutube`): `/start` пишет payload в `events.meta`, а
`/funnel` показывает разбивку «Старты по источникам». Кнопка «🎁 Пригласить
друга» есть в меню и в сообщениях об исчерпанном лимите.

## Архитектура надёжности (анти-отказыватель)

Текущая схема — бюджет 0 ₽, без карт, один бэкенд:

```
Telegram ──POST──▶ Cloudflare Worker (постоянный URL, бесплатно)
                     │ мгновенно 200 Telegram + апдейт в KV (inbox:<update_id>)
                     │ сразу будит/доставляет на Render (waitUntil)
                     │ cron */1: добивает недоставленное (пока Render просыпается)
                     ▼
                  Render Free: <songbot>.onrender.com
                  (спит в простое; любое сообщение будит его)
```

- **Render Free** — единственный бэкенд. Спит через ~15 мин без трафика и
  почти не тратит общие 750 инстанс-часов/мес (их почти целиком занимает
  MOG-бот). Холодный старт ~40–60с: первые секунды edge отдаёт 502.
- **Роутер — Cloudflare Worker v5** (`songbot/router/`, бесплатный план, без
  карты). Telegram шлёт апдейты на постоянный URL воркера; воркер проверяет
  секрет, кладёт апдейт в KV (`inbox:<update_id>`, TTL 24ч, дубли
  перезаписывают тот же ключ) и **мгновенно отвечает 200** — никаких pending
  и 502. Доставку на Render воркер делает в `waitUntil` **напрямую из памяти,
  без `KV.list`** (тёплый Render получает апдейт за ~0.2с, ключ удаляется) —
  поэтому кнопки не тормозят из-за eventual consistency KV. Если Render спит
  (5xx/таймаут) — ставится флаг `inbox_flag`, и cron раз в минуту добивает
  из KV с ретраями, пока Render просыпается; флаг снимается только когда
  список пуст и флаг старше 3 минут (запас на кеш KV list). Пока флага нет,
  cron не вызывает `KV.list` и Render не трогает. Сообщение всегда доезжает,
  а Telegram никогда не ждёт спящий Render.
- **Cron-пинга нет сознательно**: воркер не пингует Render просто так —
  только при наличии апдейта/отложенной задачи. Непрерывный `/healthz`
  держал бы Render бодрым 24/7 и сжигал бы 750 общих часов.
- **Дедупликация `update_id`** (таблица `processed_updates` в SQLite): при
  ретраях Telegram/воркера один апдейт не обрабатывается дважды.
- **Диагностика**: `/healthz` показывает очередь, провайдеров и Telegram-срез
  (`tg`: pending, последняя ошибка доставки webhook).
- **Вариант без Cloudflare** — `.github/workflows/songbot-failover.yml` +
  `songbot/scripts/failover.py`: cron GitHub неточный (опаздывает на часы),
  поэтому это запасной вариант. Если задан `SONGBOT_WEBHOOK_URL` (роутер),
  workflow видит его и ничего не делает.
- **Будущее**: если появится always-on хостинг (карта Fly.io $5/мес credit,
  VPS, Oracle) — воркер легко расширяется до active/passive с KV, как в v1.

Проверка вживую: `GET https://<worker>/router-status` →
`{"ok":true,"service":"songbot-router","version":2,"backend":"https://<songbot>.onrender.com"}`.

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
npx wrangler deploy
# URL воркера будет вида https://songbot-router.<твой-субдомен>.workers.dev
```

KV-неймспейс и cron больше не нужны (один бэкенд, состояние не храним).
Проверь `BACKEND_URL` в `wrangler.toml` — там адрес SongBot на Render.

Затем:
1. Узнай URL воркера: `https://songbot-router.<твой-субдомен>.workers.dev`.
2. Задай на Render (Env) `SONGBOT_WEBHOOK_URL`:
   `https://songbot-router.<субдомен>.workers.dev/webhook/<SONGBOT_WEBHOOK_SECRET>`
   — тот же секрет, что уже у бота. Токен воркеру не нужен: он просто
   проксирует путь `/webhook/<secret>` и заголовок
   `X-Telegram-Bot-Api-Secret-Token`, который проверяет сам бэкенд.
3. Перезапусти/передеплой бэкенд — бот сам вызовет `setWebhook` на URL воркера.
   Проверка: `curl https://<worker>/router-status` →
   `{"ok":true,"service":"songbot-router","version":2,...}`.
4. Чтобы GitHub-failover не конфликтовал с роутером, задай в GitHub vars
   `SONGBOT_WEBHOOK_URL` тем же URL — workflow увидит его и пропустит
   переключение.

## Своё суно бесплатно: ACE-Step 1.5 на ZeroGPU Space'ах HF

Вокальные песни без карты и без своего GPU: бот ходит в публичные
gradio-приложения ACE-Step 1.5 (XL 4B turbo) на Hugging Face.

- **Список Space'ов** — `ACESTEP_HF_SPACES` (через запятую, пробуются по
  очереди). Формат: `space/id` — плейграунд `/generation_wrapper`, либо
  `space/id#jam` — упрощённый `/generate` (prompt+lyrics → WAV).
  По умолчанию первым стоит **наш форк** `MoleHistory/ace-step-jam-ru#jam`
  (ZeroGPU, XL turbo, язык вокала определяется по тексту: кириллица → ru,
  иначе en; API: `/generate`), за ним публичные `ACE-Music/Ace-Step-v1.5` и
  `Kansasfan/ace-step-music-studio` как фолбэки. Плейс (текст/BPM/тональность)
  делает наш LLM-планировщик, встроенный LM-планировщик Space выключен.
- **Квоты ZeroGPU** (считаются на вызывающего, сброс через 24ч после первого
  использования): анонимно ~2 мин GPU/день (примерно одна песня),
  бесплатный HF-аккаунт ~5 мин/день (2–4 песни), PRO 40 мин. Хендлер
  запрашивает 180с GPU — при остатке меньше генерация отклоняется до
  сброса, бот честно уходит в cooldown и водопад едет дальше.
- **Поднять квоту бесплатно**: создай HF-аккаунт (email-верификация) →
  https://huggingface.co/settings/tokens → токен «Read» → положи в
  `ACESTEP_HF_TOKEN` (или общий `HF_TOKEN` — он же включает MusicGen).
  Квота считается по токену бота, а не по твоему домашнему IP.
- **Бонус на будущее**: бесплатный HF-аккаунт старше 30 дней может хостить
  до 2 своих ZeroGPU Space'ов — туда можно задеплоить собственный
  минималистичный ACE-Step Space (без очереди чужих пользователей).
- Публичный флагман периодически лежит («Model not fully initialized» после
  рестарта) — тогда бот автоматически пробует следующий Space из списка.

## Своё суно: ACE-Step 1.5 в облаке Modal (опционально, нужна карта)

Полностью серверная генерация с вокалом — ПК может быть выключен.
**Важно**: Modal Starter требует привязанную карту; без карты даёт лишь
разовые $1 кредитов (на 2026-12-29 воркспейс был отключён по исчерпании).
Путь рабочий, если карта есть: одна 130-секундная песня на CPU 16 ядер
обходится ~$0.08–0.12 из $30/мес.

1. Зарегистрируйся на modal.com (Starter: $30 compute-кредитов каждый месяц,
   **карта обязательна**) и один раз войди: `modal token new` (или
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
| `ACESTEP_API_URL` | — | HTTPS-эндпоинт своего ACE-Step API (Modal/локальный `http://127.0.0.1:8001`); пусто = уровень выключен |
| `ACESTEP_API_KEY` | — | Bearer-ключ ACE-Step API (секрет `songbot-ace` в Modal) |
| `ACESTEP_MODEL` | `acestep-v15-xl-turbo` | DiT-модель ACE-Step (должна совпадать с `ACESTEP_CONFIG_PATH` на Modal) |
| `ACESTEP_ENABLED` / `ACESTEP_COOLDOWN` | `1` / `120` | вкл/выкл и cooldown после ошибки (сек) |
| `ACESTEP_TIMEOUT` / `ACESTEP_POLL_SECONDS` | `1200` / `5` | ожидание и период опроса задачи |
| `ACESTEP_BATCH_SIZE` / `ACESTEP_THINKING` / `ACESTEP_STEPS` | `1` / `0` / `8` | параметры генерации |
| `ACESTEP_HF_ENABLED` | `1` | уровень ACE-Step на ZeroGPU Space'ах HF |
| `ACESTEP_HF_SPACES` | `MoleHistory/ace-step-jam-ru#jam,ACE-Music/Ace-Step-v1.5,Kansasfan/ace-step-music-studio` | список Space'ов через запятую, пробуются по очереди (`#jam` = протокол /generate) |
| `ACESTEP_HF_TOKEN` | — | HF-токен для ZeroGPU-квоты (пусто = `HF_TOKEN`, иначе анонимно ~2 мин GPU/день) |
| `ACESTEP_HF_MODEL` | `acestep-v15-xl-turbo` | DiT-модель в Space (XL 4B turbo) |
| `ACESTEP_STEPS` | `12` | шагов инференса ACE-Step (8 = быстрее, 12–16 = детальнее) |
| `ACESTEP_HF_TIMEOUT` | `900` | таймаут генерации на Space (сек, с учётом очереди) |
| `ACESTEP_HF_COOLDOWN` / `ACESTEP_HF_QUOTA_COOLDOWN` | `1800` / `3600` | cooldown Space после ошибки / всей квоты ZeroGPU (сек) |
| `SONGBOT_VOCAL_WAIT` | `1` | `1` = ждать вокал (повторять попытки позже), а не сразу отдавать демо |
| `SONGBOT_VOCAL_POLL_SECONDS` | `1800` | период повтора, если точный срок освобождения неизвестен |
| `SONGBOT_VOCAL_MAX_WAIT_HOURS` | `36` | максимум ожидания вокала; после — демо-фолбэк с пояснением |
| `SONGBOT_ROUTER_URL` | — | URL Cloudflare Worker для отложенных задач (`/defer` + cron-пробуждение) |
| `SONGBOT_POLY_VIDEO` | `1` | `1` = после MP3 рисовать полигональное MP4 под трек (рендер на HF Space, CPU) |
| `SONGBOT_POLY_VIDEO_SPACE` | — | Space для видео (по умолчанию первый `#jam`-Space из `ACESTEP_HF_SPACES`) |
| `SONGBOT_POLY_VIDEO_MAX_SECONDS` / `SONGBOT_POLY_VIDEO_TIMEOUT` | `90` / `300` | макс. длина видео (сек) и таймаут рендера |
| `SONGBOT_POLY_VIDEO_VERTICAL` | `1` | `1` = вертикальное 9:16 (720×1280, Shorts/Stories), `0` = квадрат 720×720 |
| `SONGBOT_MASTERING` / `SONGBOT_MASTER_TIMEOUT` | `1` / `120` | мастеринг на CPU Space (`/master_audio`, −14 LUFS, 256k MP3) и его таймаут |
| `HF_TOKEN` | — | бесплатный токен Hugging Face для MusicGen |
| `HF_MUSIC_MODELS` / `HF_TIMEOUT` | `facebook/musicgen-small,facebook/musicgen-medium` / `150` | HF MusicGen |
| `GROQ_API_KEY`, `GEMINI_API_KEY`, `MODEL_API_KEY`, `AIHUBMIX_API_KEY`, `DASHSCOPE_API_KEY`, `OPENROUTER_API_KEY` | — | ключи LLM (общие с MOG) |
| `SONGBOT_LLM_TIMEOUT` / `SONGBOT_LLM_DEADLINE` | `15` / `45` | таймауты LLM |
| `SONGBOT_SR` / `SONGBOT_MP3_BITRATE` | `32000` / `256` | локальный синтез и битрейт MP3 |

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
| **Hugging Face Spaces** | ZeroGPU: публичные Space'ы бесплатно (квота на вызывающего: ~2 мин GPU/день анонимно, ~5 мин с бесплатным аккаунтом) | не хостинг бота, а **бесплатный GPU-бэкенд** — им и пользуемся для ACE-Step; свой ZeroGPU Space можно хостить бесплатно (до 2 шт., аккаунт >30 дней) |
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
  db.py              SQLite: tasks, suno_accounts, processed_updates, квоты
  llm.py             LLM-водопад текста + шаблонный автор + модерация
  pipeline.py        водопад: ACE-Step → ACE-HF (ZeroGPU) → Suno → HF → локальный синтез
  audio_utils.py     MP3/WAV нормализация, обложка
  mastering.py       мастеринг на CPU HF Space (/master_audio): −14 LUFS, 256k MP3
  video_poly.py      клиент полигонального видео (/render_video: 720×1280 + хук)
  providers/
    ace.py           свой ACE-Step REST API (Modal/локальный)
    ace_hf.py        ACE-Step на ZeroGPU Space'ах HF (gradio_client)
    suno.py          неофициальный Suno web API, пул cookie, 2captcha
    hf.py            HF Inference MusicGen
    local_synth.py   процедурный синтезатор на numpy
    base.py          типы провайдеров
  Dockerfile         образ для Fly.io / Docker (контекст сборки — songbot/)
  .dockerignore
  fly.toml           Fly.io: 1 машина 512MB + том /data (опционально, с картой)
  render.yaml        пример Render-сервиса (standby)
  router/
    worker.mjs       Cloudflare Worker v5: KV-очередь + прямая доставка + /defer + cron
    wrangler.toml    конфиг воркера (BACKEND_URL, KV STATE, cron * * * * *)
    test_router.mjs  оффлайн-тесты роутера (node)
    README.md        деплой воркера и подключение webhook
  scripts/
    fly_setup.ps1    one-time настройка Fly + GitHub secrets/vars
    failover.py      альтернативный анти-отказыватель через Telegram setWebhook
  tests/
    test_core.py
    test_failover.py
    test_routing.py
    test_ace_provider.py
    test_ace_hf_provider.py
  requirements.txt
  README.md
```
