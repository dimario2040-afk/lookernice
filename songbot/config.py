"""Конфигурация SongBot (только env, без обязательных платных сервисов)."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

_ROOT = Path(__file__).resolve().parent.parent
_PKG = Path(__file__).resolve().parent
# Сначала корневой .env (там уже лежат бесплатные LLM-ключи проекта), потом songbot/.env.
load_dotenv(_ROOT / ".env")
load_dotenv(_PKG / ".env")


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def _int(name: str, default: int) -> int:
    try:
        return int(_env(name, str(default)))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(_env(name, str(default)))
    except ValueError:
        return default


# --- Telegram ---------------------------------------------------------------
# Свой токен от @BotFather для отдельного бота. НЕ используем TELEGRAM_TOKEN
# (это токен MOG-бота — иначе два сервиса подерутся за webhook).
TELEGRAM_TOKEN = _env("SONGBOT_TELEGRAM_TOKEN") or _env("SONG_TELEGRAM_TOKEN")
PUBLIC_BASE_URL = _env("RENDER_EXTERNAL_URL") or _env("PUBLIC_URL")
if not PUBLIC_BASE_URL and _env("FLY_APP_NAME"):
    # Fly.io сам подставляет FLY_APP_NAME → публичный HTTPS-URL приложения.
    PUBLIC_BASE_URL = f"https://{_env('FLY_APP_NAME')}.fly.dev"
if not PUBLIC_BASE_URL and (_env("HF_SPACE_HOST") or _env("SPACE_HOST")):
    # Hugging Face Space (на случай платного Docker Space / PRO).
    _hf_host = (_env("HF_SPACE_HOST") or _env("SPACE_HOST")).split(",")[0].strip()
    PUBLIC_BASE_URL = f"https://{_hf_host}"
# Полный URL webhook, который ставим в Telegram. Обычно пусто → берётся
# PUBLIC_BASE_URL + /webhook/<secret>. Если перед нами роутер-фейловер
# (Cloudflare Worker), сюда кладут его URL — один и тот же на всех бэкендах.
WEBHOOK_URL = _env("SONGBOT_WEBHOOK_URL")
WEBHOOK_SECRET_RAW = _env("SONGBOT_WEBHOOK_SECRET") or _env("WEBHOOK_SECRET")
PORT = _int("PORT", 8080)

# --- База -------------------------------------------------------------------
DB_PATH = _env("SONGBOT_DB_PATH", str(_PKG / "songbot.db"))

# --- Лимиты -----------------------------------------------------------------
DAILY_LIMIT = max(1, _int("SONGBOT_DAILY_LIMIT", 10))
QUOTA_TZ_OFFSET_HOURS = _int("SONGBOT_QUOTA_TZ_OFFSET", 3)  # МСК по умолчанию
MAX_QUEUE = max(1, _int("SONGBOT_MAX_QUEUE", 100))
MAX_TOPIC_LEN = _int("SONGBOT_MAX_TOPIC_LEN", 400)
WORKERS = max(1, _int("SONGBOT_WORKERS", 1))
# Круглосуточный анти-сон. ПО УМОЛЧАНИЮ ВЫКЛ: на Render free 750 инстанс-часов
# в месяц на ВСЕ сервисы аккаунта, а MOG-бот уже занимает почти все. Если
# songbot держать бодрым 24/7 — часы кончатся и оба сервиса уснут до конца
# месяца. При KEEPALIVE=0 бот спит между запросами (Telegram/webhook его
# будит), а пока в очереди есть задачи — пингует себя сам.
KEEPALIVE = _env("SONGBOT_KEEPALIVE", "0").lower() in ("1", "true", "yes", "on")
ADMIN_IDS = {
    int(x)
    for x in (_env("SONGBOT_ADMIN_IDS") or _env("ADMIN_IDS")).replace(" ", ",").split(",")
    if x.strip().isdigit()
}

# --- Suno (неофициальный web API) -------------------------------------------
# Один cookie: SUNO_COOKIE. Несколько: SUNO_COOKIES (JSON-массив строк) или
# несколько строк в SUNO_COOKIES (по строке на cookie).
SUNO_COOKIE = _env("SUNO_COOKIE")
SUNO_COOKIES_RAW = _env("SUNO_COOKIES")
SUNO_MODEL = _env("SUNO_MODEL", "chirp-v3-5")
SUNO_STUDIO_BASE = _env("SUNO_STUDIO_BASE", "https://studio-api.prod.suno.com").rstrip("/")
SUNO_AUTH_BASE = _env("SUNO_AUTH_BASE", "https://auth.suno.com").rstrip("/")
SUNO_CLERK_VERSION = _env("SUNO_CLERK_VERSION", "5.117.0")
SUNO_CLERK_API_VERSION = _env("SUNO_CLERK_API_VERSION", "2025-11-10")
SUNO_USER_AGENT = _env(
    "SUNO_USER_AGENT",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36",
)
SUNO_WAIT_SECONDS = _float("SUNO_WAIT_SECONDS", 180.0)
SUNO_POLL_SECONDS = _float("SUNO_POLL_SECONDS", 12.0)
SUNO_MAX_ACCOUNTS_PER_TASK = max(1, _int("SUNO_MAX_ACCOUNTS_PER_TASK", 3))
SUNO_COOLDOWN_RATE = _int("SUNO_COOLDOWN_RATE", 1800)       # 429
SUNO_COOLDOWN_BLOCK = _int("SUNO_COOLDOWN_BLOCK", 300)      # капча/Cloudflare без решения
SUNO_COOLDOWN_AUTH = _int("SUNO_COOLDOWN_AUTH", 6 * 3600)   # протухший cookie
SUNO_COOLDOWN_TRANSIENT = _int("SUNO_COOLDOWN_TRANSIENT", 300)

# 2Captcha / ruCaptcha (необязательно, платно). Если ключа нет — при капче
# Suno-провайдер просто уступает следующему уровню водопада.
TWOCAPTCHA_KEY = _env("TWOCAPTCHA_KEY") or _env("RUCAPTCHA_KEY")
TWOCAPTCHA_BASE_URL = _env("TWOCAPTCHA_BASE_URL", "https://2captcha.com").rstrip("/")
SUNO_HCAPTCHA_SITEKEY = _env("SUNO_HCAPTCHA_SITEKEY")

# --- Hugging Face MusicGen (необязательно, бесплатный токен) -----------------
HF_TOKEN = _env("HF_TOKEN") or _env("HUGGINGFACE_API_KEY")
HF_MUSIC_MODELS = [
    m.strip()
    for m in _env("HF_MUSIC_MODELS", "facebook/musicgen-small,facebook/musicgen-medium").split(",")
    if m.strip()
]
HF_TIMEOUT = _float("HF_TIMEOUT", 150.0)

# --- ACE-Step 1.5 (своё суно: облачный Modal / локальный REST API) -----------
# Включается, если задан ACESTEP_API_URL (например, HTTPS-эндпоинт Modal или
# http://127.0.0.1:8001). Без URL уровень пропускается.
ACESTEP_ENABLED = _env("ACESTEP_ENABLED", "1").lower() in ("1", "true", "yes", "on")
ACESTEP_API_URL = _env("ACESTEP_API_URL").rstrip("/")
ACESTEP_API_KEY = _env("ACESTEP_API_KEY")
ACESTEP_MODEL = _env("ACESTEP_MODEL", "acestep-v15-xl-turbo")
ACESTEP_TIMEOUT = _float("ACESTEP_TIMEOUT", 1200.0)
ACESTEP_POLL_SECONDS = _float("ACESTEP_POLL_SECONDS", 5.0)
ACESTEP_BATCH_SIZE = max(1, _int("ACESTEP_BATCH_SIZE", 1))
ACESTEP_THINKING = _env("ACESTEP_THINKING", "0").lower() in ("1", "true", "yes", "on")
ACESTEP_STEPS = max(1, _int("ACESTEP_STEPS", 12))
ACESTEP_COOLDOWN = max(5, _int("ACESTEP_COOLDOWN", 120))

# --- ACE-Step 1.5 через ZeroGPU Space'ы Hugging Face (бесплатно, без карты) ---
# Готовые gradio-приложения ACE-Step 1.5 (XL 4B turbo) на ZeroGPU. Квота
# ZeroGPU считается на вызывающего (IP/токен), не на Space: анонимно ~2 мин
# GPU/день, с бесплатным HF-токеном ~5 мин/день (сброс через 24ч после первого
# запроса). Хендлер плейграунда запрашивает 180с GPU, поэтому при остатке
# меньше генерация отклоняется до сброса. Токен также включает HF MusicGen.
# Плейс-план делает наш LLM, поэтому LM-планировщик Space (thinking) выключен.
# Формат записи ACESTEP_HF_SPACES через запятую:
#   space/id        — плейграунд-протокол /generation_wrapper (49 аргументов);
#   space/id#jam    — упрощённый /generate (prompt+lyrics → WAV data-URL),
#                     так работает наш форк MoleHistory/ace-step-jam-ru
#                     (русский вокал, XL turbo, ZeroGPU).
ACESTEP_HF_ENABLED = _env("ACESTEP_HF_ENABLED", "1").lower() in ("1", "true", "yes", "on")
ACESTEP_HF_SPACES = [
    s.strip()
    for s in _env(
        "ACESTEP_HF_SPACES",
        "MoleHistory/ace-step-jam-ru#jam,ACE-Music/Ace-Step-v1.5,Kansasfan/ace-step-music-studio",
    ).split(",")
    if s.strip()
]
ACESTEP_HF_TOKEN = _env("ACESTEP_HF_TOKEN")  # пусто → берётся HF_TOKEN
ACESTEP_HF_MODEL = _env("ACESTEP_HF_MODEL", "acestep-v15-xl-turbo")
ACESTEP_HF_TIMEOUT = _float("ACESTEP_HF_TIMEOUT", 900.0)
ACESTEP_HF_COOLDOWN = max(60, _int("ACESTEP_HF_COOLDOWN", 1800))
ACESTEP_HF_QUOTA_COOLDOWN = max(60, _int("ACESTEP_HF_QUOTA_COOLDOWN", 3600))

# --- Поллинг вокальных генераторов (ждать вокал, а не молча отдавать демо) ---
# Если вокальные провайдеры (ACE-Step / ZeroGPU / Suno) настроены, но временно
# недоступны (квота ZeroGPU, Space спит, cooldown) — задача не падает в
# local-synth, а ставится в ожидание (pending + not_before) и повторяется,
# пока не получится вокал или не выйдет срок ожидания. Пользователю пишем ETA.
VOCAL_WAIT_ENABLED = _env("SONGBOT_VOCAL_WAIT", "1").lower() in ("1", "true", "yes", "on")
VOCAL_POLL_SECONDS = max(60, _int("SONGBOT_VOCAL_POLL_SECONDS", 1800))
# ZeroGPU-квота сбрасывается через 24ч после первого запроса — берём запас,
# чтобы полные сутки ожидания откладывались, а не сразу уходили в демо.
VOCAL_MAX_WAIT_HOURS = max(1, _int("SONGBOT_VOCAL_MAX_WAIT_HOURS", 36))
# URL Cloudflare-воркера: через него отложенные задачи (/defer) хранятся в KV,
# а cron воркера будит Render в срок (SQLite на Render эфемерный и теряется во сне).
ROUTER_URL = (_env("SONGBOT_ROUTER_URL") or _env("CLOUDFLARE_WORKER_URL")).rstrip("/")

# --- Полигональное видео под трек (рендер на нашем HF Space, CPU) ------------
# После отправки MP3 бот просит Space отрисовать низкополигональное MP4 под
# трек (энергия аудио → пульс фона и 3D-икосаэдра) и присылает видео отдельно.
# Рендер на CPU Space'а, GPU-квоту ZeroGPU не тратит.
POLY_VIDEO_ENABLED = _env("SONGBOT_POLY_VIDEO", "1").lower() in ("1", "true", "yes", "on")
POLY_VIDEO_SPACE = _env("SONGBOT_POLY_VIDEO_SPACE")  # пусто → первый #jam-Space
POLY_VIDEO_MAX_SECONDS = _float("SONGBOT_POLY_VIDEO_MAX_SECONDS", 90.0)
POLY_VIDEO_TIMEOUT = _float("SONGBOT_POLY_VIDEO_TIMEOUT", 300.0)
# 1 = вертикальное 9:16 (Shorts/Reels/Stories), 0 = квадрат 1:1
POLY_VIDEO_VERTICAL = _env("SONGBOT_POLY_VIDEO_VERTICAL", "1").lower() in ("1", "true", "yes", "on")

# --- Мастеринг на CPU HF Space (без ZeroGPU, Render не грузим) ---------------
# /master_audio: highpass + компрессор + loudnorm -14 LUFS + лимитер → MP3 256k.
# Тяжёлый ffmpeg крутится на Space в фоновом потоке, вебхуки/кнопки бота не ждут.
MASTERING_ENABLED = _env("SONGBOT_MASTERING", "1").lower() in ("1", "true", "yes", "on")
MASTER_TIMEOUT = _float("SONGBOT_MASTER_TIMEOUT", 120.0)

# --- LLM для текста песни ---------------------------------------------------
# Порядок: Groq → Gemini → z.ai → OpenRouter → AIHubMix → DashScope.
# Ключи те же, что у основного бота (см. корневой .env.example).
SONGBOT_LLM_TIMEOUT = _float("SONGBOT_LLM_TIMEOUT", 15.0)
SONGBOT_LLM_DEADLINE = _float("SONGBOT_LLM_DEADLINE", 45.0)

# --- Локальный синтез -------------------------------------------------------
SONGBOT_SR = _int("SONGBOT_SR", 32000)
SONGBOT_MP3_BITRATE = _int("SONGBOT_MP3_BITRATE", 256)

# --- Прочее -----------------------------------------------------------------
APP_VERSION = "0.1.0"
