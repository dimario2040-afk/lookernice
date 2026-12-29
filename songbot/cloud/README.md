# ACE-Step 1.5 на Modal (serverless CPU, scale-to-zero)

> **⚠️ Проверено 2026-12-29:** без привязанной карты Modal Starter даёт лишь разовые
> **$1 кредитов** (не $30/мес); по их исчерпании workspace отключается. Путь рабочий
> **только с картой** (можно поставить budget $30 и spend limit $0, чтобы ничего не
> списывалось). Бесплатная альтернатива без карты — ACE-Step на ZeroGPU Space'ах HF
> (см. `songbot/providers/ace_hf.py` и README).

Деплой ACE-Step 1.5 как serverless-приложения на [Modal](https://modal.com).
(тариф Starter: $30/мес бесплатных compute-кредитов, бюджет 0).

- `ace_modal.py` — приложение Modal `songbot-ace` с функциями `download_models` и `api`.
- **CPU-режим** 16 ядер / 32 ГБ RAM (≈$1.01/ч из $30 бесплатных кредитов):
  Modal без привязанной карты **не разрешает GPU** (`Please add a payment method
  to use L4/T4 GPU functions`), а CPU-функции работают без карты. `max_containers=1`,
  `min_containers=0`, `scaledown_window=120` (контейнер засыпает через 2 минуты простоя).
  ACE-Step 1.5 в DiT-only режиме (`ACESTEP_INIT_LLM=false`, XL 4B turbo BF16)
  генерит 60-секундную песню ~4–5 минут с учётом ленивой загрузки модели
  (2B turbo — ~3–4.5 минуты); при желании и наличии карты можно вернуть `gpu="L4"`.
- Модели лежат в Modal Volume `songbot-ace-models` (монтируется в `/models`),
  внутри контейнера `/opt/ace/checkpoints` — симлинк на `/models`.
- API-сервер: официальный `python -m acestep.api_server` на `0.0.0.0:8001`.
  Основная DiT-модель — `acestep-v15-xl-turbo` (BF16, ~10 ГБ, качество ближе к
  Suno). 2B `acestep-v15-turbo` остаётся в Volume как запасная (переключение —
  `ACESTEP_CONFIG_PATH` в `API_ENV` и `ACESTEP_MODEL` в окружении бота). LM
  `acestep-5Hz-lm-0.6B` лежит на Volume, но в CPU-режиме отключён —
  метаданные (caption/lyrics/bpm/key/duration) передаёт наш LLM-планнер.

## 0. Подготовка (один раз)

1. Аккаунт Modal (Starter) и авторизация CLI:

   ```powershell
   uv tool install modal   # или: pip install modal
   modal setup             # откроет браузер для входа
   ```

2. Создайте секрет с API-ключом (он попадёт в контейнер как `ACESTEP_API_KEY`,
   `api_server` сам включит Bearer-аутентификацию):

   ```powershell
   modal secret create songbot-ace ACESTEP_API_KEY=<ваш-секретный-ключ>
   ```

   Ключ лучше сгенерировать длинным случайным (например, `openssl rand -hex 32`).

## 1. Скачать модели в Volume (один раз)

```powershell
modal run songbot/cloud/ace_modal.py::download_models
```

- Качает ~21.5 ГБ в Volume `songbot-ace-models` (`/models`): main-репозиторий
  `ACE-Step/Ace-Step1.5` (turbo DiT 2B, VAE, Qwen3-Embedding-0.6B, LM 1.7B)
  + `acestep-5Hz-lm-0.6B` + XL 4B turbo BF16
  (`marcorez8/acestep-v15-xl-turbo-bf16`, ~10 ГБ). Занимает ~10–40 минут,
  таймаут функции 2 часа.
- Повторный запуск безопасен: существующие модели пропускаются.
- Первая сборка образа (git clone + `uv sync` с torch cu128) занимает
  несколько минут и кешируется Modal.

## 2. Задеплоить API

```powershell
modal deploy songbot/cloud/ace_modal.py
```

В выводе будет URL эндпоинта вида:

```text
https://<workspace>--songbot-ace-api.modal.run
```

(`<workspace>` — имя вашего workspace в Modal; точный URL всегда печатает
`modal deploy`, также он виден в дашборде Modal.)

## 3. Проверка

```powershell
curl.exe -H "Authorization: Bearer <ваш-секретный-ключ>" https://<workspace>--songbot-ace-api.modal.run/health
```

Ожидаемый ответ — JSON-обёртка вида
`{"data": {"status": "ok", "service": "ACE-Step API", "models_initialized": false, ...}, "code": 200, "error": null, ...}`.

Примечания:
- `/health` в ACE-Step 1.5 публичный (ключ не обязателен), но с заголовком
  `Authorization: Bearer <key>` тоже работает.
- `models_initialized: false` до первого запроса — это нормально:
  `ACESTEP_NO_INIT=true` (ленивая загрузка), модели грузятся при первом
  `POST /release_task`, поэтому первый запрос после холодного старта дольше.

Пример генерации (асинхронный API: `release_task` → polling `query_result` → аудио):

```powershell
curl.exe -X POST https://<workspace>--songbot-ace-api.modal.run/release_task ^
  -H "Authorization: Bearer <key>" ^
  -H "Content-Type: application/json" ^
  -d "{\"prompt\": \"upbeat pop song\", \"lyrics\": \"\", \"thinking\": false}"
# -> data.task_id

curl.exe -X POST https://<workspace>--songbot-ace-api.modal.run/query_result ^
  -H "Authorization: Bearer <key>" ^
  -H "Content-Type: application/json" ^
  -d "{\"task_id_list\": [\"<task_id>\"]}"
# status: 0 = в очереди/в работе, 1 = готово (в результате ссылки /v1/audio?path=...), 2 = ошибка
```

## Переменные окружения

| Переменная | Значение | Где задаётся |
|---|---|---|
| `ACESTEP_API_KEY` | ваш ключ | Modal Secret `songbot-ace` |
| `ACESTEP_API_HOST` | `0.0.0.0` | `API_ENV` + флаг `--host 0.0.0.0` |
| `ACESTEP_API_PORT` | `8001` | `API_ENV` + флаг `--port 8001` |
| `ACESTEP_CONFIG_PATH` | `acestep-v15-xl-turbo` | `API_ENV` |
| `ACESTEP_LM_MODEL_PATH` | `acestep-5Hz-lm-0.6B` | `API_ENV` |
| `ACESTEP_LM_BACKEND` | `pt` | `API_ENV` |
| `ACESTEP_INIT_LLM` | `false` (DiT-only, LM не грузим) | `API_ENV` |
| `ACESTEP_DEVICE` | `cpu` | `API_ENV` |
| `ACESTEP_OFFLOAD_TO_CPU` | `false` | `API_ENV` |
| `ACESTEP_USE_FLASH_ATTENTION` | `false` | `API_ENV` |
| `ACESTEP_NO_INIT` | `true` (ленивая загрузка) | `API_ENV` |
| `ACESTEP_CHECKPOINTS_DIR` | `/models` | образ + `API_ENV` |
| `ACESTEP_PROJECT_ROOT` | `/opt/ace` | образ + `API_ENV` |

- `ACESTEP_MODEL` на стороне бота должен совпадать с `ACESTEP_CONFIG_PATH`
  (сейчас `acestep-v15-xl-turbo`). Второй слот `ACESTEP_CONFIG_PATH2` не
  задаём: ленивая инициализация грузит все слоты в RAM, а XL (10 ГБ) + 2B
  (4.8 ГБ) на 32 ГБ CPU-контейнере не нужны одновременно.
- `ACESTEP_NO_INIT=false` включает загрузку моделей на старте контейнера
  (тогда стоит увеличить `startup_timeout` у `@modal.web_server`).
- `ACESTEP_LM_BACKEND=pt` выбран вместо `vllm`, чтобы не тянуть nano-vllm и
  не ловить проблемы сборки/памяти на serverless-контейнере.

## Кредиты $30/мес и экономия

- CPU-режим: 16 ядер × $0.0000131/ядро/с + 32 GiB × $0.00000222/GiB/с
  ≈ **$1.01/ч** (по тарифу Modal Functions). Одна 60-секундная песня на XL
  занимает ~5 минут → ≈ **$0.08–0.12** с учётом холодного старта и хвоста
  `scaledown_window=120`; $30/мес хватает примерно на **250–300 песен**.
- Простой бесплатен: `min_containers=0` и `scaledown_window=120` — после
  2 минут без запросов контейнер останавливается (scale-to-zero).
  Каждый холодный старт + хвост 120 с тарифицируются, поэтому при редких
  запросах `scaledown_window` можно уменьшить (например, до 30–60 с).
- `max_containers=1` не даёт Modal поднять второй контейнер и жечь кредиты;
  запросы при занятом контейнере ждут в очереди.
- Не ставьте `min_containers>0` — это оплата простоя 24/7.
- Если появится карта: L4 стоит $0.000206/с ≈ $0.74/ч + CPU/RAM контейнера;
  `gpu="L4"` в `ace_modal.py` ускоряет ту же XL-модель в разы (тот же $30/мес
  покрывает ~28–40 GPU-часов).
- Хранилище Volume ~21.5 ГБ тарифицируется отдельно ($0.09/GiB/мес, в Starter
  включён бесплатный объём 1 ТиБ/мес — фактически $0).
- Расход и лимиты видны в дашборде Modal (Usage / Apps); логи контейнера —
  там же (в Starter хранятся 1 день). Остановить приложение можно в дашборде.
