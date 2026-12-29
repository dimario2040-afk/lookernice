"""Деплой ACE-Step 1.5 на Modal как serverless CPU-приложение (scale-to-zero).

Файл содержит две функции Modal:
- ``download_models`` — одноразово скачивает веса ACE-Step 1.5 в Volume
  ``songbot-ace-models`` (запуск: ``modal run songbot/cloud/ace_modal.py::download_models``).
- ``api`` — поднимает официальный HTTP API ACE-Step на 16 CPU-ядрах (32 ГБ RAM)
  и отдаёт его через ``@modal.web_server`` (запуск: ``modal deploy songbot/cloud/ace_modal.py``).
  GPU без привязанной карты Modal запрещает, а CPU-функции покрываются $30/мес кредитов.

Особенности интеграции с ACE-Step 1.5 (проверено по исходникам upstream):
- ``acestep/model_downloader.py`` умеет скачивать в произвольный каталог
  (``download_main_model(Path("/models"))`` + ``download_submodel("acestep-5Hz-lm-0.6B", ...)``).
- ``acestep/api/server_cli.py`` читает ``ACESTEP_API_HOST``/``ACESTEP_API_PORT``
  как значения по умолчанию для ``--host``/``--port``; флаги передаём явно,
  чтобы гарантированно слушать ``0.0.0.0:8001`` (для Modal нужен не localhost).
- ``acestep/api/startup_model_init.py`` (и инвентарь ``/health``) смотрит
  модели в ``<project_root>/checkpoints``, а не в ``ACESTEP_CHECKPOINTS_DIR``,
  поэтому в образе создан симлинк ``/opt/ace/checkpoints -> /models``.
- ``ACESTEP_API_KEY`` читается из env в ``create_app()`` и включает Bearer-auth;
  значение приходит из Modal Secret ``songbot-ace``.
- По умолчанию ``ACESTEP_NO_INIT=true``: модели грузятся лениво при первом
  ``POST /release_task``, поэтому uvicorn открывает порт быстро и укладывается
  в ``startup_timeout`` веб-сервера.

Стоимость: CPU 16 ядер + 32 ГБ RAM ≈ $1.01/ч из $30/мес бесплатных кредитов,
scale-to-zero ($0 в простое). 60-секундная песня на XL ~4–5 мин.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import modal

# --- Имена ресурсов Modal ---------------------------------------------------
APP_NAME = "songbot-ace"
VOLUME_NAME = "songbot-ace-models"
SECRET_NAME = "songbot-ace"

# --- Пути внутри контейнера -------------------------------------------------
ACE_DIR = "/opt/ace"
ACE_PYTHON = f"{ACE_DIR}/.venv/bin/python"
ACE_REPO = "https://github.com/ACE-Step/ACE-Step-1.5.git"
MODELS_DIR = "/models"
CHECKPOINTS_LINK = f"{ACE_DIR}/checkpoints"

# API-сервер ACE-Step слушает этот порт (должен совпадать с @modal.web_server).
API_PORT = 8001

app = modal.App(APP_NAME)

# Volume с весами (~21.5 ГБ: DiT 2B turbo 4.8 ГБ, LM 1.7B 3.7 ГБ из main-репо,
# text encoder 1.2 ГБ, VAE 0.34 ГБ, LM 0.6B 1.33 ГБ, XL 4B turbo BF16 ~10 ГБ).
models_vol = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)

# Образ: Debian slim + Python 3.12 (Linux x86_64). Клонируем ACE-Step 1.5,
# ставим uv и синхронизируем зависимости по uv.lock: для linux x86_64 там
# зафиксирован torch==2.10.0+cu128 из индекса pytorch-cu128 (колёса несут
# CUDA-рантайм, отдельный nvidia/cuda-образ не нужен).
image = (
    modal.Image.debian_slim(python_version="3.12")
    .apt_install("git", "ffmpeg")
    .pip_install("uv")
    .run_commands(
        f"git clone --depth 1 {ACE_REPO} {ACE_DIR}",
        f"cd {ACE_DIR} && uv sync --frozen",
        # start_model_init/health смотрят в /opt/ace/checkpoints -> ведём на Volume.
        f"rm -rf {CHECKPOINTS_LINK} && ln -s {MODELS_DIR} {CHECKPOINTS_LINK}",
    )
    .env(
        {
            "ACESTEP_PROJECT_ROOT": ACE_DIR,
            "ACESTEP_CHECKPOINTS_DIR": MODELS_DIR,
            "PYTHONUNBUFFERED": "1",
        }
    )
)

# Переменные окружения API-контейнера. ACESTEP_API_KEY НЕ задаём здесь —
# он приходит из Modal Secret songbot-ace и наследуется subprocess'ом.
API_ENV = {
    "ACESTEP_API_HOST": "0.0.0.0",
    "ACESTEP_API_PORT": str(API_PORT),
    # Основная модель — XL 4B turbo BF16 (качество ближе к Suno). 2B-модель
    # acestep-v15-turbo остаётся в Volume как запасной вариант: чтобы её
    # включить, поменяйте ACESTEP_CONFIG_PATH и ACESTEP_MODEL на неё.
    # Второй слот не задаём: ленивая инициализация грузит оба handler'а в RAM
    # (10 ГБ + 4.8 ГБ), а 32 ГБ на CPU нужны целиком под XL.
    "ACESTEP_CONFIG_PATH": "acestep-v15-xl-turbo",
    "ACESTEP_LM_MODEL_PATH": "acestep-5Hz-lm-0.6B",
    "ACESTEP_LM_BACKEND": "pt",
    # CPU-режим: LM отключаем (DiT-only) — заметно быстрее и меньше RAM.
    # Все метаданные (caption, lyrics, bpm, key, duration, language) идут
    # от нашего LLM-планнера, поэтому CoT-генерация LM не нужна.
    "ACESTEP_INIT_LLM": "false",
    "ACESTEP_DEVICE": "cpu",
    "ACESTEP_CHECKPOINTS_DIR": MODELS_DIR,
    "ACESTEP_PROJECT_ROOT": ACE_DIR,
    "ACESTEP_OFFLOAD_TO_CPU": "false",
    "ACESTEP_USE_FLASH_ATTENTION": "false",
    # Ленивая загрузка моделей на первом /release_task: uvicorn стартует сразу.
    "ACESTEP_NO_INIT": "true",
    "PYTHONUNBUFFERED": "1",
}


def _add_ace_python_path() -> None:
    """Добавляет venv ACE-Step в ``sys.path``.

    Функции Modal выполняются системным Python образа, а зависимости
    ACE-Step установлены ``uv sync`` в ``/opt/ace/.venv``. Версия Python
    совпадает (3.12), поэтому достаточно добавить site-packages venv и
    исходники проекта.
    """
    candidates: list[str] = []
    venv_lib = Path(ACE_DIR) / ".venv" / "lib"
    if venv_lib.is_dir():
        candidates.extend(str(p) for p in sorted(venv_lib.glob("python*/site-packages")))
    candidates.append(ACE_DIR)
    for path in reversed(candidates):
        if os.path.isdir(path) and path not in sys.path:
            sys.path.insert(0, path)


def _ensure_checkpoints_link() -> None:
    """Гарантирует, что ``/opt/ace/checkpoints`` указывает на ``/models``."""
    if os.path.islink(CHECKPOINTS_LINK):
        return
    if os.path.isdir(CHECKPOINTS_LINK):
        try:
            os.rmdir(CHECKPOINTS_LINK)  # только если пустая
        except OSError:
            return
    try:
        os.symlink(MODELS_DIR, CHECKPOINTS_LINK)
    except FileExistsError:
        pass


@app.function(
    image=image,
    timeout=7200,  # 2 часа на скачивание ~21.5 ГБ (main + LM + XL BF16)
    cpu=4,
    memory=8192,
    volumes={MODELS_DIR: models_vol},
)
def download_models() -> None:
    """Скачивает основную модель ACE-Step 1.5 и LM 0.6B в Volume ``/models``.

    Запуск: ``modal run songbot/cloud/ace_modal.py::download_models``.
    Повторный запуск безопасен: уже скачанные модели пропускаются.
    """
    _add_ace_python_path()

    from acestep.model_downloader import download_main_model, download_submodel

    checkpoints = Path(MODELS_DIR)
    checkpoints.mkdir(parents=True, exist_ok=True)

    # Основной репозиторий: acestep-v15-turbo, vae, Qwen3-Embedding-0.6B,
    # acestep-5Hz-lm-1.7B (входит в единый snapshot ACE-Step/Ace-Step1.5).
    ok, msg = download_main_model(checkpoints)
    print(f"[download_models] main model: success={ok} msg={msg}", flush=True)
    if not ok:
        raise RuntimeError(f"Не удалось скачать основную модель ACE-Step: {msg}")

    # Лёгкая LM-модель 0.6B (в API_ENV прописана, но в CPU-режиме отключена
    # через ACESTEP_INIT_LLM=false; оставлена на случай GPU-режима).
    ok, msg = download_submodel("acestep-5Hz-lm-0.6B", checkpoints)
    print(f"[download_models] lm 0.6B: success={ok} msg={msg}", flush=True)
    if not ok:
        raise RuntimeError(f"Не удалось скачать acestep-5Hz-lm-0.6B: {msg}")

    # XL 4B turbo BF16 (~10 ГБ) — качественный рывок относительно 2B.
    # Официальные веса XL лежат в F32 (~20 ГБ), поэтому берём комьюнити-BF16
    # marcorez8/acestep-v15-xl-turbo-bf16 (те же 4.987B параметров в bf16).
    from huggingface_hub import snapshot_download

    xl_dir = checkpoints / "acestep-v15-xl-turbo"
    if not (xl_dir / "model.safetensors").exists():
        print("[download_models] качаю XL BF16 (~10 ГБ)...", flush=True)
        snapshot_download(
            repo_id="marcorez8/acestep-v15-xl-turbo-bf16",
            local_dir=str(xl_dir),
        )
    else:
        print("[download_models] XL BF16 уже есть, пропускаю", flush=True)
    # Код модели синхронизируем из репозитория (как это делает downloader).
    try:
        from acestep.model_downloader import _sync_model_code_files

        _sync_model_code_files("acestep-v15-xl-turbo", checkpoints)
    except Exception as exc:  # noqa: BLE001
        print(f"[download_models] sync XL code: {exc}", flush=True)

    # Явно фиксируем изменения Volume (контейнер может завершиться позже).
    models_vol.commit()
    print(
        f"[download_models] Готово. Модели в {MODELS_DIR}; содержимое: "
        f"{sorted(p.name for p in checkpoints.iterdir())}",
        flush=True,
    )


@app.function(
    image=image,
    # Без gpu: Modal Starter с бюджетом $0 не требует карту только для CPU.
    # 16 ядер / 32 ГБ RAM (~$1/час из $30 бесплатных кредитов в месяц).
    cpu=16.0,
    memory=32768,
    volumes={MODELS_DIR: models_vol},
    secrets=[modal.Secret.from_name(SECRET_NAME)],
    env=API_ENV,
    timeout=24 * 3600,  # функция блокируется на время жизни сервера
    startup_timeout=900,
    scaledown_window=120,  # контейнер засыпает через 2 мин простоя
    max_containers=1,  # один воркер, чтобы не жечь кредиты
    min_containers=0,  # scale-to-zero, без оплаты простоя
)
@modal.concurrent(max_inputs=64)  # асинхронный API + параллельные polling-запросы
@modal.web_server(API_PORT, startup_timeout=300)
def api() -> None:
    """Поднимает официальный API-сервер ACE-Step на ``0.0.0.0:8001``.

    Режим CPU (16 ядер / 32 ГБ RAM): Modal Starter без привязанной карты
    разрешает только CPU-функции (GPU требует платёжный метод). $30/мес
    кредитов хватает на десятки часов CPU; 2B turbo в DiT-only режиме
    (LM отключён, caption/lyrics/bpm/duration передаём явно) генерится
    за несколько минут. Тот же REST-контракт ACE-Step, провайдер не меняется.
    Запуск: ``modal deploy songbot/cloud/ace_modal.py``. Логи subprocess
    наследуются stdout/stderr контейнера Modal.
    """
    _ensure_checkpoints_link()

    # Флаги --host/--port дублируют env: server_cli.py использует env только
    # как default, а флаги гарантируют bind на внешний интерфейс для Modal.
    cmd = [
        ACE_PYTHON,
        "-m",
        "acestep.api_server",
        "--host",
        "0.0.0.0",
        "--port",
        str(API_PORT),
    ]
    print(f"[api] запуск: {' '.join(cmd)} (cwd={ACE_DIR})", flush=True)

    # stdout/stderr не перехватываем: логи уходят в лог контейнера Modal.
    # ВАЖНО: НЕ ждём proc.wait() — для @modal.web_server функция должна
    # запустить сервер и вернуться, тогда Modal ждёт открытия порта 8001 и
    # проксирует в него запросы. Если ждать здесь, контейнер навсегда
    # останется в Pending и HTTP-запросы будут висеть.
    subprocess.Popen(cmd, cwd=ACE_DIR)
