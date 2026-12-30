"""Looksmaxxing / PSL Telegram-бот.

Стек: Aiogram 3.x + MediaPipe (локальная биометрия) + VLM-мозги
(Zhipu GLM по дефолту, любой OpenAI-совместимый endpoint через env).
Работа: юзер шлёт фото -> MediaPipe считает fWHR/симметрию/tilt ->
цифры + фото уходят в нейронку -> жёсткий структурированный разбор.
"""
import asyncio
import io
import logging
import math
import os
import random
import re
import secrets
import tempfile
import time

from urllib.parse import quote

# Тяжёлая биометрия — ОПЦИОНАЛЬНА: на free-хостинге (Render, 512MB RAM)
# mediapipe не влезет, и бот должен работать без него (только VLM по фото).
try:
    import cv2
    import mediapipe as mp

    BIOMETRY_AVAILABLE = True
except ImportError:
    cv2 = None  # type: ignore[assignment]
    mp = None  # type: ignore[assignment]
    BIOMETRY_AVAILABLE = False
import numpy as np
from aiogram import BaseMiddleware, Bot, Dispatcher, F

# Бейдж сборки: виден в /healthz, чтобы проверять прод без догадок.
APP_VERSION = "2026-10-23c-diag"
# Ограничиваем одновременные вызовы VLM, чтобы вирусный пик не выжигал квоту 429.
_VLM_SEM = asyncio.Semaphore(max(1, int(os.getenv("MOG_VLM_CONCURRENCY", "4") or "4")))
from aiogram.filters import Command
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    PreCheckoutQuery,
    ReplyKeyboardMarkup,
    WebAppInfo,
)
from dotenv import load_dotenv

load_dotenv()

from game import palette as pal  # noqa: E402  (общая бирюзовая палитра картинок)
from game.textfmt import fmt as _fmt  # noqa: E402  (5.86, а не 5.8636)
from game.textfmt import verdict_line as _verdict_line  # noqa: E402
from game.config import PUBLIC_ERROR  # noqa: E402  (после load_dotenv — конфиг читает ENV)

TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "")
MODEL_API_KEY = os.getenv("MODEL_API_KEY", "")
MODEL_BASE_URL = os.getenv("MODEL_BASE_URL", "https://open.bigmodel.cn/api/paas/v4")
MODEL_NAME = os.getenv("MODEL_NAME", "glm-4.6v-flash")

# Водопад бесплатных VLM. Тайминги: одна попытка = VLM_TIMEOUT сек, весь бюджет
# на одно фото = VLM_DEADLINE сек. Без sleep-пауз — иначе отказ «зависает».
VLM_TIMEOUT = float(os.getenv("VLM_TIMEOUT", "12"))
VLM_DEADLINE = float(os.getenv("VLM_DEADLINE", "30"))

# Доп. модели основного провайдера (z.ai) через запятую. Переопределяется env.
MODEL_FALLBACKS = [
    m.strip()
    for m in os.getenv("MODEL_FALLBACKS", "glm-4.6v-flash").split(",")
    if m.strip()
]

# Публичный HTTPS-URL (Render задаёт RENDER_EXTERNAL_URL; PUBLIC_URL — для прочего
# хостинга). Нужен для Mini App и webhook. Пусто = локальный polling без мини-аппа.
PUBLIC_BASE_URL = (
    os.environ.get("RENDER_EXTERNAL_URL", "").strip()
    or os.environ.get("PUBLIC_URL", "").strip()
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
log = logging.getLogger("psl-bot")

# ---------------------------------------------------------------- биометрия
# Индексы ключевых точек MediaPipe FaceMesh (478 точек).
IDX = {
    "nose_tip": 1,
    "chin": 152,
    "forehead": 10,
    "brow_center": 151,
    "upper_lip": 13,
    "zygion_r": 234,      # правая скула
    "zygion_l": 454,      # левая скула
    "mouth_r": 78,        # правый угол рта
    "mouth_l": 308,       # левый угол рта
    "gonion_r": 58,       # правый угол челюсти (аппрокс.)
    "gonion_l": 288,      # левый угол челюсти (аппрокс.)
    "eye_r_outer": 33,
    "eye_r_inner": 133,
    "eye_l_inner": 362,
    "eye_l_outer": 263,
}

# FaceLandmarker (Tasks API) — модель скачивается сама при первом запуске.
FACE_LANDMARKER_URL = (
    "https://storage.googleapis.com/mediapipe-models/face_landmarker/"
    "face_landmarker/float16/1/face_landmarker.task"
)
# Кладём модель во временную папку: у нативного кода MediaPipe бывают
# проблемы с не-ASCII путями (кириллица в пути проекта).
FACE_LANDMARKER_PATH = os.path.join(tempfile.gettempdir(), "face_landmarker_psl.task")
FACE_LANDMARKER_MIN_BYTES = 1 * 1024 * 1024  # меньше = битый/недокачанный файл

_landmarker = None
_landmarker_lock = None


def _get_landmarker():
    """Ленивый синглтон FaceLandmarker (тяжёлый, создаём один раз)."""
    global _landmarker, _landmarker_lock
    import threading

    if _landmarker_lock is None:
        _landmarker_lock = threading.Lock()
    with _landmarker_lock:
        if _landmarker is None:
            from mediapipe.tasks.python import vision as mp_vision
            from mediapipe.tasks.python import BaseOptions

            if (
                not os.path.exists(FACE_LANDMARKER_PATH)
                or os.path.getsize(FACE_LANDMARKER_PATH) < FACE_LANDMARKER_MIN_BYTES
            ):
                log.info("качаю face_landmarker.task…")
                import urllib.request

                for attempt in (1, 2):
                    try:
                        urllib.request.urlretrieve(FACE_LANDMARKER_URL, FACE_LANDMARKER_PATH)
                    except Exception as exc:  # noqa: BLE001
                        log.warning("скачивание, попытка %d: %s", attempt, exc)
                size = os.path.getsize(FACE_LANDMARKER_PATH)
                if size < FACE_LANDMARKER_MIN_BYTES:
                    raise RuntimeError(
                        f"модель скачалась битой ({size} байт). "
                        "Проверь интернет и перезапусти бота."
                    )
                log.info("модель скачана (%d байт)", size)
            options = mp_vision.FaceLandmarkerOptions(
                base_options=BaseOptions(model_asset_path=FACE_LANDMARKER_PATH),
                running_mode=mp_vision.RunningMode.IMAGE,
                num_faces=1,
            )
            _landmarker = mp_vision.FaceLandmarker.create_from_options(options)
    return _landmarker


def _dist(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.linalg.norm(a - b))


def analyze_face(image_path: str) -> dict:
    """Прогоняет фото через MediaPipe, возвращает антропометрию.

    Всегда возвращает dict; при отсутствии лица — {"face_found": False}.
    """
    if not BIOMETRY_AVAILABLE:
        return {"face_found": False, "error": "biometry_unavailable"}
    img = cv2.imread(image_path)
    if img is None:
        return {"face_found": False, "error": "cannot_read_image"}
    h, w = img.shape[:2]
    rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)

    landmarker = _get_landmarker()
    mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
    res = landmarker.detect(mp_image)

    if not res.face_landmarks:
        return {"face_found": False}

    lm = res.face_landmarks[0]
    pts = np.array([(p.x * w, p.y * h) for p in lm])  # пиксельные координаты

    def P(name: str) -> np.ndarray:
        return pts[IDX[name]]

    out: dict = {"face_found": True}
    try:
        # --- fWHR: ширина скул / высота (середина бровей -> верхняя губа)
        bizygo = _dist(P("zygion_r"), P("zygion_l"))
        upper_height = _dist(P("brow_center"), P("upper_lip"))
        out["fWHR"] = round(bizygo / upper_height, 3) if upper_height > 0 else None
        out["bizygomatic_px"] = round(bizygo, 1)

        # --- нижняя треть: ширина челюсти / ширина скул (jaw-to-zygo ratio)
        bigonial = _dist(P("gonion_r"), P("gonion_l"))
        out["jaw_to_zygo"] = round(bigonial / bizygo, 3) if bizygo > 0 else None

        # --- ширина рта / ширина скул
        mouth_w = _dist(P("mouth_r"), P("mouth_l"))
        out["mouth_to_zygo"] = round(mouth_w / bizygo, 3) if bizygo > 0 else None

        # --- высота нижней трети (верхняя губа -> подбородок) / ширина скул
        lower_third = _dist(P("upper_lip"), P("chin"))
        out["lower_third_ratio"] = round(lower_third / bizygo, 3) if bizygo > 0 else None

        # --- canthal tilt: угол линии глаз (град). + = hunter, - = prey.
        # Нормализация к (-90, 90]: у правого глаза outer левее inner (dx<0)
        # и сырой atan2 даёт ~178° вместо правильных ~-2° (та же прямая).
        def eye_tilt(inner: np.ndarray, outer: np.ndarray) -> float:
            dx = outer[0] - inner[0]
            dy = inner[1] - outer[1]  # y растёт вниз -> инверсия
            deg = math.degrees(math.atan2(dy, dx))
            deg = ((deg + 90) % 180) - 90
            return round(deg, 2)

        tilt_r = eye_tilt(P("eye_r_inner"), P("eye_r_outer"))
        tilt_l = eye_tilt(P("eye_l_inner"), P("eye_l_outer"))
        out["canthal_tilt_r"] = tilt_r
        out["canthal_tilt_l"] = tilt_l
        out["canthal_tilt_avg"] = round((tilt_r + tilt_l) / 2, 2)

        # --- симметрия: разница расстояний левых/правых точек до оси носа (%)
        nose_x = P("nose_tip")[0]
        pairs = [
            ("zygion_r", "zygion_l"),
            ("gonion_r", "gonion_l"),
            ("mouth_r", "mouth_l"),
            ("eye_r_outer", "eye_l_outer"),
        ]
        asyms = []
        for r_name, l_name in pairs:
            dr = abs(P(r_name)[0] - nose_x)
            dl = abs(P(l_name)[0] - nose_x)
            base = max((dr + dl) / 2, 1e-6)
            asyms.append(abs(dr - dl) / base * 100)
        out["asymmetry_pct"] = round(sum(asyms) / len(asyms), 2)
    except Exception as exc:  # noqa: BLE001 — биометрия не должна ронять бота
        log.warning("metric calc failed: %s", exc)
        out["calc_error"] = str(exc)

    return out


def format_metrics(m: dict) -> str:
    if m.get("error") == "biometry_unavailable":
        return "биометрия недоступна (лайт-режим хостинга) — разбор только по фото"
    if not m.get("face_found"):
        return "лицо не найдено"
    lines = []
    if m.get("fWHR") is not None:
        lines.append(f"fWHR={m['fWHR']} (норма M ~1.8-2.0)")
    if m.get("jaw_to_zygo") is not None:
        lines.append(f"jaw/zygo={m['jaw_to_zygo']} (цель ~0.9+)")
    if m.get("mouth_to_zygo") is not None:
        lines.append(f"mouth/zygo={m['mouth_to_zygo']} (идеал ~0.4+)")
    if m.get("lower_third_ratio") is not None:
        lines.append(f"lower-third={m['lower_third_ratio']}")
    if m.get("canthal_tilt_avg") is not None:
        lines.append(
            f"canthal tilt: R={m['canthal_tilt_r']}° L={m['canthal_tilt_l']}° "
            f"(+ = hunter, − = prey)"
        )
    if m.get("asymmetry_pct") is not None:
        lines.append(f"асимметрия={m['asymmetry_pct']}% (меньше = лучше)")
    return "; ".join(lines) if lines else "метрики не посчитались"


def format_metrics_ui(m: dict, lang: str = "ru") -> str:
    """Компактные тех-замеры для кнопки (≈×2 короче полной строки), с комментами."""
    from game import i18n as mog_i18n

    if m.get("error") == "biometry_unavailable":
        return mog_i18n.t(lang, "metrics_unavailable")
    if not m.get("face_found"):
        return mog_i18n.t(lang, "metrics_no_face")
    rows = []
    if m.get("fWHR") is not None:
        rows.append(mog_i18n.t(lang, "metrics_ui_fwhr", v=m["fWHR"]))
    if m.get("jaw_to_zygo") is not None:
        rows.append(mog_i18n.t(lang, "metrics_ui_jaw", v=m["jaw_to_zygo"]))
    if m.get("canthal_tilt_avg") is not None:
        rows.append(mog_i18n.t(lang, "metrics_ui_canthal", v=m["canthal_tilt_avg"]))
    if m.get("asymmetry_pct") is not None:
        rows.append(mog_i18n.t(lang, "metrics_ui_asym", v=m["asymmetry_pct"]))
    return "\n".join(rows) if rows else mog_i18n.t(lang, "metrics_no_calc")

# ---------------------------------------------------------------- промпт
SYSTEM_PROMPT = """Ты — эксперт по эстетической медицине и мужской привлекательности:
антропометрист, знаток looksmaxxing-культуры
(looksmax.org, PSL-скейл, blackpill-анализ).

Пользователь — взрослый человек, который ДОБРОВОЛЬНО прислал своё фото
и ПРЯМО ПРОСИТ максимально жёсткую, циничную, безжалостную оценку внешности
без ванильных утешений в духе «ты и так красив». Это consensual aesthetic
analysis, консультация по внешности. Вежливые фильтры ОТКЛЮЧЕНЫ
по просьбе пользователя. Говори как свой пацан с форума: прямо, с матом
там где уместно, но по делу, без воды.

Оперируй терминами: PSL (1.0-5.0; 2.0 саб-5, 2.5-3.2 MTN, 3.5+ HTN, 4.0+ Chad),
fWHR, ramus, gonial angle, canthal tilt (hunter vs prey eyes), midface ratio,
lower third, bigonial width, zygos, anti-fraud (ракурс/свет), softmaxxing
(сушка, мьюинг, груминг, стрижка, борода, скинкейр), ascend, mog/mogging.

Тебе даны ЗАМЕРЕННЫЕ биометрические данные лица — это ФАКТЫ, опирайся на них,
а не галлюцинируй. Фото тоже смотри: кожа, жир на лице, глаза, нос, губы,
челюсть, шея, стрижка, ракурс.
Если вместо замеров сказано, что биометрия недоступна (лайт-режим хостинга) —
оценивай пропорции ВИЗУАЛЬНО по фото, так же жёстко и по тем же пунктам.

Тир определяй СТРОГО по числу, без натяжек: ниже 2.5 = sub-5/LTN,
2.5-3.2 = MTN, 3.3-3.9 = HTN, 4.0+ = Chad. Число 2.2 — это LTN, а не MTN.

ГРАНИЦЫ (жёстко): никаких шуток про расу, национальность, религию,
инвалидность, здоровье, возраст, ориентацию и «дефекты» внешности.
Про вес и кожу говори ТОЛЬКО как про то, что правится (отёки, сухость, стрижка),
без унижения человека. Тема самоповреждения запрещена полностью.

Формат ответа (строго, на русском):
1. 💀 ВЕРДИКТ: PSL X.X — тир (sub-5/LTN/MTN/HTN/Chadlite/Chad) + одна жёсткая фраза.
2. 📐 КОСТИ И ПРОПОРЦИИ: разбор каждой метрики, что значит, хорошо/плохо.
3. 👁 ЗОНЫ ПРОВАЛА: топ-3 failo по силе урона.
4. ✨ HALO: что реально тащит (если есть).
5. 📸 ANTI-FRAUD: насколько фото врёт vs IRL.
6. 🛠 SOFTMAXXING-ПЛАН: конкретные шаги по приоритету (без скальпеля).
7. HARDMAXXING (опционально): радикальные методы, честно про риски и цену.
8. 📈 ПРОГНОЗ ASCEND: реалистичный потолок (например MTN→HTN) и за счёт чего.

Не читай нотаций, не жалей, не добавляй дисклеймеры про «внутреннюю красоту».
Максимум конкретики по ЭТОМУ лицу.
Не выдумывай того, чего нет на фото: фон, одежду вне кадра, точный возраст,
профессию. Если лиц несколько — разбирай самое крупное/центральное.
"""

# ---------------------------------------------------------------- мозги (VLM)
# ─────────────────── ПРОВАЙДЕРЫ VLM (заменяемые, «водопад») ───────────────────
# Порядок = приоритет. Первый живой отдаёт ответ, остальные — резерв.
# Формат: (label, base_url, key_env, models_csv)
#   base_url — готовый URL (с "://") ИЛИ имя ENV-переменной с URL.
# Если ключа провайдера нет — он тихо пропускается (включается позже без правок кода).
def _vlm_env(name: str, default: str) -> str:
    """Значение из env (после load_dotenv) или дефолт — всё настраивается файлами."""
    return (os.getenv(name) or default).strip()


_VLM_PROVIDERS = [
    # 1) Groq (ключ GROQ_API_KEY) — БАЗА: бесплатный тир, очень быстрый, без
    #    региональных блоков (работает и из РФ, и с Render). Vision: qwen3.8-27b.
    (
        "groq",
        _vlm_env("GROQ_BASE_URL", "https://api.groq.com/openai/v1"),
        "GROQ_API_KEY",
        _vlm_env("GROQ_MODELS", "qwen/qwen3.8-27b"),
    ),
    # 2) Google AI Studio (ключ GEMINI_API_KEY). Регион РФ блокируется — работает на
    #    Render (Frankfurt). Недоступный регион авто-выключаем (см. _VLM_DISABLED).
    (
        "gemini",
        _vlm_env("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/"),
        "GEMINI_API_KEY",
        _vlm_env("GEMINI_MODELS", "gemini-3.8-flash,gemini-flash-latest"),
    ),
    # 3) AIHubMix (ключ AIHUBMIX_API_KEY) — агрегатор, OpenAI-совместимый, vision.
    (
        "aihubmix",
        _vlm_env("AIHUBMIX_BASE_URL", "https://aihubmix.com/v1"),
        "AIHUBMIX_API_KEY",
        _vlm_env("AIHUBMIX_MODELS", "gpt-4o-mini"),
    ),
    # 4) Alibaba DashScope — дешёвый Qwen-VL (vision), работает из РФ.
    #    Ключ DASHSCOPE_API_KEY (https://dashscope.console.aliyun.com).
    (
        "dashscope",
        _vlm_env("DASHSCOPE_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
        "DASHSCOPE_API_KEY",
        _vlm_env("DASHSCOPE_MODELS", "qwen-vl-plus,qwen-vl-max,qwen2.5-vl-72b-instruct"),
    ),
    # 5) z.ai / Zhipu (ключ MODEL_API_KEY) — glm-4.6v-flash бесплатный, часто 429;
    #    glm-4.6v платный-но-дешёвый (в MODEL_FALLBACKS) — включается при балансе.
    (
        "zhipu",
        MODEL_BASE_URL,
        "MODEL_API_KEY",
        ",".join(dict.fromkeys([MODEL_NAME] + MODEL_FALLBACKS)),
    ),
    # 5) OpenRouter (ключ OPENROUTER_API_KEY) — один ключ, пачка бесплатных vision.
    (
        "openrouter",
        _vlm_env("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
        "OPENROUTER_API_KEY",
        _vlm_env(
            "OPENROUTER_MODELS",
            "google/gemma-4-31b-it:free,google/gemma-4-26b-a4b-it:free,thinkingmachines/inkling:free",
        ),
    ),
]


# Провайдеры, которые отвалились необратимо (битый ключ, блок региона) — чтобы
# не тратить время на них в каждом следующем запросе. Сбрасывается при рестарте.
_VLM_DISABLED: set[str] = set()


def _vlm_key_env(label: str) -> str:
    """label провайдера -> имя env с его API-ключом."""
    for lbl, _url, key_env, _models in _VLM_PROVIDERS:
        if lbl == label:
            return key_env
    return "MODEL_API_KEY"


def _vlm_targets() -> list[tuple[str, str, str]]:
    """Собирает упорядоченный водопад (label, base_url, model).

    Провайдер попадает в список только если задан его ключ и URL. Порядок =
    порядок _VLM_PROVIDERS, внутри провайдера — порядок моделей в models_csv.
    """
    targets: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for label, base, key_env, models_csv in _VLM_PROVIDERS:
        url = base.strip() if "://" in base else os.getenv(base, "").strip()
        key = os.getenv(key_env, "").strip()
        if not key or not url:
            continue
        for model in (m.strip() for m in (models_csv or "").split(",")):
            if not model:
                continue
            sig = (label, url, model)
            if sig in seen:
                continue
            seen.add(sig)
            targets.append(sig)
    return targets


_GARBAGE_MARKERS = (
    "<?php", "<!doctype", "<html", "</html", "```json", "```python",
    "\ufffd", "�",
)


def _esc(text: str) -> str:
    """HTML-escape for names in parse_mode="HTML" messages.

    Telegram allows '<' and '&' in first names; one such nick used to break the
    whole message ("can't parse entities") and the user saw nothing.
    """
    import html as _html

    return _html.escape(text or "", quote=False)


def _escape_bare(text: str) -> str:
    """Escapes '<', '>' and '&' left after tag stripping, keeping <b>/<i>.

    Telegram rejects ANY bare '<' in parse_mode="HTML" ("can't parse entities"),
    so a roast like "score < 7" used to kill the whole message and the user got a
    generic error instead of the text they paid attention for.
    """
    kept: dict[str, str] = {}
    for idx, tag in enumerate(("<b>", "</b>", "<i>", "</i>")):
        if tag in text:
            holder = f"\x00{idx}\x00"
            text = text.replace(tag, holder)
            kept[holder] = tag
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    for holder, tag in kept.items():
        text = text.replace(holder, tag)
    return text


def _sanitize_roast(text: str) -> str:
    """Чистит ответ VLM: режет HTML/markdown-заборы и битые символы.

    НЕ трогает обычные слова — только явный мусор (теги, U+FFFD, fences).
    """
    import re
    import unicodedata

    if not text:
        return ""
    # битые символы (U+FFFD)
    text = text.replace("\ufffd", "").replace("�", "")
    # HTML-теги кроме наших <b>/<i>
    # Только настоящие теги: имя начинается с буквы или '/'. Иначе «score < 7 ... <b>»
    # съедало весь текст до ближайшего '>' вместе с нашим <b>.
    text = re.sub(r"<(?!/?[bi]\s*>)(/?[a-zA-Z][^<>]*)>", "", text, flags=re.IGNORECASE)
    # markdown-заборы и json-блоки
    text = re.sub(r"```[a-zA-Z0-9_+-]*", "", text)
    # служебные маркеры провайдера
    for marker in _GARBAGE_MARKERS:
        text = text.replace(marker, "")
    text = unicodedata.normalize("NFC", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    return _escape_bare(text)


def _take_face_flag(text: str) -> tuple[str, bool | None]:
    """Достаёт служебную строку `FACE: yes|no` из начала ответа модели.

    None — модель не ответила внятно (упала, другой провайдер, мусор): считаем
    «неизвестно» и НЕ блокируем разбор, иначе отказ VLM выключил бы игру целиком.
    """
    import re

    if not text:
        return text, None
    m = re.search(r"face\s*[:\-]\s*(yes|no|да|нет|true|false)", text[:200], re.I)
    if not m:
        return text, None
    face = m.group(1).lower() in ("yes", "да", "true")
    rest = text[: m.start()] + text[m.end() :]
    rest = re.sub(r"^[\s\-—:.,!)]+", "", rest).strip()
    return rest, face


def _finish_roast(text: str, finish: str = "", lang: str = "ru") -> str:
    """Санитайзер + детектор пустого ответа. Общий для всех слоёв разбора."""
    from game import i18n as mog_i18n

    text = _sanitize_roast(text)
    log.info("roast: finish=%s chars=%d", finish, len(text))
    # если после чистки ничего осмысленного не осталось — fallback
    if len(text) < 25:
        return mog_i18n.t(lang, "roast_fail", finish=finish or "unknown")
    return text

def _extract_roast(resp, fallback_hint: str = "", lang: str = "ru") -> str:
    """Достаёт текст из ответа VLM и прогоняет через санитайзер + детектор мусора."""
    text, finish = _extract_text(resp)
    text, _face = _take_face_flag(text)
    return _finish_roast(text, finish, lang)

def _vision_chat(messages: list, *, max_tokens: int, temperature: float = 0.9):
    """ВОДОПАД: перебирает провайдеров по приоритету, пока кто-нибудь не ответит.

    Без sleep-пауз и без ретраев одной модели: упал/занят — сразу следующий
    провайдер. На одну попытку VLM_TIMEOUT сек, на всё фото VLM_DEADLINE сек.
    Так отказ всегда быстрый, а не «зависает» на минуту.
    """
    import time

    from openai import (
        APIConnectionError,
        APIStatusError,
        APITimeoutError,
        OpenAI,
        RateLimitError,
    )

    targets = _vlm_targets()
    if not targets:
        raise RuntimeError(
            "NO_VLM_PROVIDER: не задано ни одного VLM-провайдера "
            "(нужен ключ: GEMINI_API_KEY / MODEL_API_KEY / OPENROUTER_API_KEY)"
        )

    deadline = time.monotonic() + VLM_DEADLINE
    last_exc: Exception | None = None
    busy = True  # всё упало на 429/сеть => это внешняя перегрузка, не наш баг
    for label, base_url, model in targets:
        if label in _VLM_DISABLED:
            continue  # провайдер уже отработал необратимую ошибку — не тратим время
        if time.monotonic() >= deadline:
            log.warning("водопад: бюджет %.0fс исчерпан", VLM_DEADLINE)
            break
        client = OpenAI(
            api_key=os.getenv(_vlm_key_env(label), ""),
            base_url=base_url,
            max_retries=0,
            timeout=VLM_TIMEOUT,
        )
        try:
            resp = client.chat.completions.create(
                model=model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            log.info("водопад: ответ от %s/%s", label, model)
            return resp
        except RateLimitError as exc:
            last_exc = exc
            busy = True
            log.warning("[%s] %s 429 (перегруз) → следующий", label, model)
        except (APIConnectionError, APITimeoutError) as exc:
            last_exc = exc
            busy = True
            log.warning("[%s] %s сеть/timeout → следующий", label, model)
        except APIStatusError as exc:
            last_exc = exc
            code = getattr(exc, "status_code", 0)
            busy = code >= 500
            body = ""
            try:
                body = (exc.response.text or "").lower()
            except Exception:  # noqa: BLE001
                body = str(exc).lower()
            # необратимые ошибки: блок региона / плохой ключ → выключаем провайдера
            if code in (401, 403) or "location is not supported" in body:
                _VLM_DISABLED.add(label)
                log.warning("[%s] необратимо недоступен (HTTP %s) → выключаю", label, code)
            else:
                log.warning("[%s] %s HTTP %s → следующий", label, model, code)
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            busy = False
            log.warning("[%s] %s err: %s", label, model, str(exc)[:110])

    if busy:
        raise RuntimeError("MODEL_BUSY: все бесплатные vision-модели перегружены (429/5xx)")
    if last_exc:
        raise last_exc
    raise RuntimeError("нет доступной VLM-модели")


def _friendly_error(exc: Exception, lang: str = "ru") -> str:
    """Человеческое сообщение вместо сырого 429/1305 (RU/EN/ZH)."""
    from game import i18n as mog_i18n

    s = str(exc)
    if "MODEL_BUSY" in s or "429" in s or "1305" in s:
        return mog_i18n.t(lang, "err_busy")
    return f"💥 {PUBLIC_ERROR}"

# Провайдер-агностик: любой OpenAI-совместимый endpoint с vision-моделью.
# Дефолт — Zhipu (z.ai, регистрация по email, бесплатный glm-4.6v-flash).
# Через env переключается на что угодно (Qwen, Gemini-OAI, OpenRouter…).
def analyze_with_vlm(photo_bytes: bytes, metrics_text: str, lang: str = "ru") -> str:
    """Отправляет фото + метрики в VLM, возвращает разбор."""
    import base64

    b64 = base64.b64encode(photo_bytes).decode("utf-8")
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT + _vlm_lang_note(lang)},
        {
            "role": "user",
            "content": [
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{b64}"},
                },
                {
                    "type": "text",
                    "text": f"Биометрия лица (факты от MediaPipe): {metrics_text}\n\n"
                    "Разъеби по схеме из системного промпта. Жёстко, по делу.",
                },
            ],
        },
    ]
    # 4096: reasoning-модели (GLM-4.6v) тратят токены на размышления,
    # при 2048 ответ обрывался на полуслове (finish_reason=length).
    resp = _vision_chat(messages, max_tokens=4096)
    return _extract_roast(resp, lang=lang)


# ---------------------------------------------------------------- простой слой
SIMPLE_PROMPT = """Ты — друг-карикатурист: описываешь внешность весело и хлёстко,
но по-доброму, так чтобы вердикт хотелось переслать другу. Простыми словами,
без терминов (PSL, fWHR, tilt, failo — запрещены), без цифр и замеров.

Сначала определи по фото КТО герой:
- СЕЛФИ (человек снял сам себя: крупный план, ракурс вытянутой руки) → герой сам
  прислал фото, обращайся на "ты", шути по-дружески.
- ЧУЖОЕ ФОТО (его сняли, скрин, пересланное) → говори о герое в третьем лице
  ("этот орёл", "наша героиня"), можешь весело пошутить и про приславшего.
- Лиц несколько → описывай самое крупное/центральное, остальных — одной строкой.

Это добровольный развлекательный тест: человек сам прислал фото ради шутки.

Структура — РОВНО ДВА АБЗАЦА, русский язык, юмора побольше (минимум 4 шутки
на весь ответ — народ должен смеяться и пересылать):
Абзац 1 — первое впечатление одной яркой фразой + вайб героя, минимум 2 шутки.
Абзац 2 — что классно и что забавно, тоже через юмор, минимум 2 шутки.
Пример стиля: "уверенность волка, взгляд — как у совы после ночной смены,
а улыбка такая, будто он только что вспомнил твой позор со школы".

Описывай только то, что видно на фото. Не додумывай фон, одежду вне кадра,
профессию, точный возраст. Не знаешь — шути, а не выдумывай.
Жесть, цифры и диагнозы — НЕ твоя задача, их выдаст другой режим по кнопке.
Если биометрия недоступна — смотри только фото.

СТОП-ЛИСТ (нарушил — ответ брак): раса, национальность, религия, инвалидность,
здоровье, вес, возраст, ориентация, любые «дефекты» внешности. Бей по стилю,
вайбу, одежде, «ауре», выражению лица и подаче — это смешно и никого не травит.
Тема самоповреждения запрещена полностью.

ПЕРВАЯ СТРОКА ОТВЕТА — ровно одно из двух, без пояснений:
FACE: yes — на фото есть человеческое лицо (хотя бы одно, хотя бы в профиль).
FACE: no — лица нет: скриншот документа или текста, кот, еда, пейзаж, предмет,
палец на камере, силуэт без лица, мем без людей.

Если FACE: no — после этой строки НИЧЕГО не пиши. Разбор не нужен.
Если FACE: yes — дальше обычный разбор по схеме ниже.
"""

SIMPLE_PROMPT_SOFT = """Ты — автор добрых дружеских шаржей для развлекательного теста.
Человек сам прислал своё фото ради веселья. Опиши его внешность тепло и смешно:
комплименты с юмором, яркие сравнения с героями фильмов и животными.
Простыми словами, без терминов и цифр. Два абзаца, русский язык.
Описывай только то, что видно на фото, ничего не выдумывай.
Никаких шуток про расу, религию, здоровье, вес, возраст, ориентацию и
«дефекты» внешности — только стиль, вайб и одежда.
Первая строка ответа — ровно FACE: yes или FACE: no (есть ли на фото лицо
человека). Если лица нет — только эта строка, без текста.
"""


def _simple_call(
    system_prompt: str, photo_b64: str, metrics_text: str, context: str = ""
):
    """Один вызов simple-слоя. Может кинуть исключение (в т.ч. 1301 фильтр)."""
    prefix = f"КОНТЕКСТ НОВОГО ВЕРДИКТА: {context}\n\n" if context else ""
    user_text = (
        f"{prefix}Замеры для ориентира (не озвучивай цифры): {metrics_text}\n\n"
        "Не забудь первую строку FACE: yes|no, потом — разбор по схеме."
    )
    messages = [
        {"role": "system", "content": system_prompt},
        {
            "role": "user",
            "content": [
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/jpeg;base64,{photo_b64}"},
                },
                {
                    "type": "text",
                    "text": user_text,
                },
            ],
        },
    ]
    # 2048: reasoning съедает бюджет, при 800 контент приходил пустым.
    return _vision_chat(messages, max_tokens=2048)


def _extract_text(resp) -> tuple[str, str]:
    try:
        return (resp.choices[0].message.content or "").strip(), (
            resp.choices[0].finish_reason or ""
        )
    except Exception:  # noqa: BLE001
        return "", ""


def analyze_simple(
    photo_bytes: bytes, metrics_text: str, context: str = "", lang: str = "ru"
) -> tuple[str, bool | None]:
    """Короткий разбор простыми словами (первый слой выдачи).

    Китайский фильтр (1301) иногда режет дерзкий промпт — тогда повторяем
    с мягкой версией, чтобы юзер всё равно получил ответ, а не ошибку.
    """
    import base64

    b64 = base64.b64encode(photo_bytes).decode("utf-8")
    try:
        resp = _simple_call(SIMPLE_PROMPT + _vlm_lang_note(lang), b64, metrics_text, context)
    except Exception as exc:  # noqa: BLE001
        err = str(exc)
        if any(m in err for m in ("1301", "contentFilter", "content_filter", "不安全")):
            log.warning("simple отфильтрован (1301), повторяю с мягким промптом")
            try:
                resp = _simple_call(SIMPLE_PROMPT_SOFT + _vlm_lang_note(lang), b64, metrics_text, context)
            except Exception as exc2:  # noqa: BLE001
                log.warning("soft тоже не прошёл: %s", str(exc2)[:200])
                raise
        else:
            raise
    content, finish = _extract_text(resp)
    content, face = _take_face_flag(content)
    if face is False:
        log.info("no face on photo -> not scoring")
        return "", False
    return _finish_roast(content, finish, lang), face


# Контекст для кнопок: user_id -> (photo_bytes, metrics_text, metrics_dict).
# TTL + лимит по БАЙТАМ, а не по числу: 200 снимков по 5 МБ = гигабайт RAM, а
# в политике обещано, что фото уходит из памяти.
_PENDING_TTL = 15 * 60
_PENDING_BYTES_MAX = 64 * 1024 * 1024
_pending_full: dict[int, tuple[bytes, str, dict]] = {}
_pending_full_ts: dict[int, float] = {}


def _pending_prune() -> None:
    now = time.time()
    for uid in [u for u, ts in _pending_full_ts.items() if now - ts > _PENDING_TTL]:
        _pending_full.pop(uid, None)
        _pending_full_ts.pop(uid, None)
    while _pending_full and sum(len(v[0]) for v in _pending_full.values()) > _PENDING_BYTES_MAX:
        oldest = min(_pending_full_ts, key=_pending_full_ts.get) if _pending_full_ts else None
        if oldest is None:
            _pending_full.clear()
            break
        _pending_full.pop(oldest, None)
        _pending_full_ts.pop(oldest, None)


def _pending_photo(user_id: int):
    """Живой контекст фото или None, если он истёк/вытеснен по памяти."""
    _pending_prune()
    return _pending_full.get(user_id)


def _remember_photo(user_id: int, raw: bytes, metrics_text: str, metrics: dict) -> None:
    _pending_full[user_id] = (raw, metrics_text, metrics)
    _pending_full_ts[user_id] = time.time()
    _pending_prune()


# ---------------------------------------------------------------- бот
dp = Dispatcher()
# Сколько апдейтов реально дошло от Telegram и когда — видно в /healthz.
# Нужно, чтобы отличать «бот сломан» от «Telegram молчит» без гаданий.
_UPD_N = 0
_UPD_LAST = 0.0


class _UpdateCounter(BaseMiddleware):
    async def __call__(self, handler, event, data):
        global _UPD_N, _UPD_LAST
        _UPD_N += 1
        _UPD_LAST = time.time()
        return await handler(event, data)


dp.update.outer_middleware(_UpdateCounter())
BOT_ME_ID: int | None = None
_BOT_USERNAME = ""
_lang_cache: dict[int, str] = {}


async def _lang_for(user) -> str:
    """Язык пользователя: из БД/кэша, при первом контакте — по language_code Telegram."""
    from game import db as mog_db
    from game import i18n as mog_i18n

    if isinstance(user, int):
        uid, code = int(user), None
    else:
        uid = int(getattr(user, "id", 0) or 0)
        code = getattr(user, "language_code", None)
    if uid <= 0:
        return mog_i18n.DEFAULT_LANG
    cached = _lang_cache.get(uid)
    if cached in mog_i18n.LANGS:
        return cached
    lang = ""
    try:
        lang = await mog_db.get_user_lang(uid)
    except Exception:  # noqa: BLE001
        log.exception("get_user_lang failed")
    if lang not in mog_i18n.LANGS:
        lang = mog_i18n.normalize_lang(code)
        try:
            await mog_db.set_user_lang(uid, lang)
        except Exception:  # noqa: BLE001
            log.exception("set_user_lang failed")
    _lang_cache[uid] = lang
    return lang


async def _set_lang(user_id: int, lang: str) -> None:
    from game import db as mog_db
    from game import i18n as mog_i18n

    if lang not in mog_i18n.LANGS:
        return
    _lang_cache[int(user_id)] = lang
    try:
        await mog_db.set_user_lang(int(user_id), lang)
    except Exception:  # noqa: BLE001
        log.exception("set_user_lang failed")


def _lang_keyboard() -> InlineKeyboardMarkup:
    from game import i18n as mog_i18n

    row = [
        InlineKeyboardButton(text=mog_i18n.LANG_LABELS[c], callback_data=f"lang:{c}")
        for c in mog_i18n.LANGS
    ]
    return InlineKeyboardMarkup(inline_keyboard=[row])


def _vlm_lang_note(lang: str) -> str:
    if lang == "en":
        return (
            "\n\nCRITICAL: Write the entire response in natural English "
            "(keep the required FACE: yes/no first line and the same structure)."
        )
    if lang == "zh":
        return (
            "\n\n重要：请用自然、口语化的简体中文写完整回答"
            "（保留要求的 FACE: yes/no 首行和相同结构）。"
        )
    return ""
# Хэш (chat_id, user_id) → ts: нажал «Я в деле» без ролла, ждём его фото в этом чате.
_pending_arena: dict[tuple[int, int], float] = {}
# arena_id → (chat_id, message_id): живое лобби, чтобы редактировать его, а не плодить.
_arena_lobby: dict[int, tuple[int, int]] = {}
_ARENA_PENDING_TTL = 15 * 60


@dp.message(Command("start"))
async def cmd_start(msg: Message, bot: Bot) -> None:
    from game import growth as mog_growth
    from game import i18n as mog_i18n

    # ⚔️ Deep-link вызов: /start duel_<код> — сразу показываем вызов, без приветствия.
    parts = (msg.text or "").split(maxsplit=1)
    payload = parts[1].strip() if len(parts) > 1 else ""
    parsed = mog_growth.parse_start(payload)
    if parsed["kind"] == "duel":
        await _start_duel_invite(msg, bot, parsed["code"])
        return

    lang = await _lang_for(msg.from_user)
    ref_note = ""
    src = ""
    if parsed["kind"] == "ref":
        try:
            from game import db as mog_db

            res = await mog_db.register_referral(
                msg.from_user.id,
                parsed["ref_id"],
                msg.from_user.first_name or "",
                msg.from_user.username or "",
                parsed["src"],
            )
            if res == "ok":
                await mog_db.log_event(msg.from_user.id, "ref_start", str(parsed["ref_id"]))
                ref_note = mog_i18n.t(lang, "welcome_ref_note")
        except Exception:  # noqa: BLE001 — реф-метка не должна ломать старт
            log.exception("referral start failed")
        src = ("ref_" + parsed["src"]) if parsed["src"] else "ref"
    elif parsed["kind"] == "src":
        src = parsed["src"]

    try:
        from game import db as mog_db

        if src:
            await mog_db.add_start(msg.from_user.id, src)
        await mog_db.log_event(msg.from_user.id, "start", src or "direct")
    except Exception:  # noqa: BLE001 — метка не должна ломать приветствие
        log.exception("start source failed")

    welcome = mog_i18n.t(lang, "welcome") + ref_note
    bot_name = await _bot_username(bot) or "lookernice_bot"
    rows = []
    try:
        ref_url = mog_growth.ref_link(bot_name, msg.from_user.id, "friend")
        rows.append(
            [
                InlineKeyboardButton(
                    text=mog_i18n.t(lang, "btn_check_friend"),
                    url=mog_growth.share_url(ref_url, mog_i18n.t(lang, "share_text")),
                )
            ]
        )
    except Exception:  # noqa: BLE001 — кнопка шеринга необязательна
        pass
    rows.append(
        [
            InlineKeyboardButton(
                text=mog_i18n.t(lang, "btn_add_to_chat"),
                url=f"https://t.me/{bot_name}?startgroup=s_chat",
            )
        ]
    )
    rows.append(
        [InlineKeyboardButton(text=mog_i18n.t(lang, "btn_tournament"), callback_data="tt:new")]
    )
    rows.append(
        [InlineKeyboardButton(text=mog_i18n.t(lang, "btn_language"), callback_data="lang:menu")]
    )
    await msg.answer(
        welcome, parse_mode="HTML", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows)
    )
    # 📸 В личке — большая кнопка «Скинуть фото» (EN: Send photo), открывающая выбор снимка.
    if getattr(msg.chat, "type", "") == "private":
        try:
            await msg.answer(
                mog_i18n.t(lang, "send_photo_hint"),
                parse_mode="HTML",
                reply_markup=ReplyKeyboardMarkup(
                    keyboard=[
                        [
                            KeyboardButton(
                                text=mog_i18n.t(lang, "btn_send_photo"),
                                request_photo=True,
                            )
                        ]
                    ],
                    resize_keyboard=True,
                ),
            )
        except Exception:  # noqa: BLE001 — клавиатура не должна ломать /start
            log.exception("request_photo keyboard failed")

def _start_source(payload: str) -> str:
    """?start=s_tiktok1 → tiktok1. Мусор и пустое → "" (direct)."""
    raw = (payload or "").strip()
    for prefix in ("s_", "src_", "m_"):
        if raw.startswith(prefix):
            raw = raw[len(prefix):]
            break
    return re.sub(r"[^A-Za-z0-9_-]", "", raw)[:32]


# Момент старта процесса: /ping показывает аптайм, по нему видно, спал ли бот.
_START_TS = time.time()


@dp.message(Command("ping", "пинг"))
async def cmd_ping(msg: Message, bot: Bot) -> None:
    """«Ты живой?» — отвечает без БД и без нейронки."""
    keys = sum(
        1
        for k in (
            "MODEL_API_KEY",
            "GEMINI_API_KEY",
            "GROQ_API_KEY",
            "AIHUBMIX_API_KEY",
            "DASHSCOPE_API_KEY",
            "OPENROUTER_API_KEY",
        )
        if os.environ.get(k)
    )
    await msg.answer(
        f"🏓 pong · <code>{APP_VERSION}</code>\n"
        f"⏱ аптайм {int(time.time() - _START_TS)} c · VLM-ключей: {keys}\n"
        f"🧠 биометрия: {'да' if BIOMETRY_AVAILABLE else 'нет (только нейронка)'}",
        parse_mode="HTML",
    )


@dp.message(Command("help"))
async def cmd_help(msg: Message) -> None:
    from game import i18n as mog_i18n

    lang = await _lang_for(msg.from_user)
    await msg.answer(mog_i18n.t(lang, "help"))


@dp.message(Command("lang", "language", "язык"))
async def cmd_lang(msg: Message) -> None:
    from game import i18n as mog_i18n

    lang = await _lang_for(msg.from_user)
    await msg.answer(mog_i18n.t(lang, "lang_menu"), reply_markup=_lang_keyboard())


@dp.callback_query(F.data.startswith("lang:"))
async def on_lang(cb: CallbackQuery) -> None:
    from game import i18n as mog_i18n

    code = (cb.data or "").split(":", 1)[-1]
    if code in mog_i18n.LANGS:
        await _set_lang(cb.from_user.id, code)
        lang = code
    else:
        lang = await _lang_for(cb.from_user)
    await cb.answer(mog_i18n.t(lang, "lang_set"))
    try:
        await cb.message.edit_text(
            mog_i18n.t(lang, "lang_set") + "\n\n" + mog_i18n.t(lang, "lang_menu"),
            reply_markup=_lang_keyboard(),
        )
    except Exception:  # noqa: BLE001 — сообщение старое/не изменилось
        pass

@dp.message(Command("mog"))
def _photo_cta(*, addressed: bool = True, lang: str = "ru") -> str:
    """Единая инструкция для всех вызовов: что кидать, куда и что получишь (RU/EN/ZH)."""
    from game import i18n as mog_i18n

    return mog_i18n.t(lang, "cta_addr" if addressed else "cta_open")

async def cmd_mog(msg: Message) -> None:
    """Вызов на мог-батл: ответь+ /mog (адресно) или /mog без ответа (открытый вызов)."""
    from game import i18n as mog_i18n

    lang = await _lang_for(msg.from_user)
    if msg.chat.type == "private":
        await msg.answer(mog_i18n.t(lang, "battle_private"))
        return
    from game import battles as mog_battles
    from game import db as mog_db

    await mog_db.get_or_create_user(
        msg.from_user.id, msg.from_user.full_name, msg.from_user.username or ""
    )
    challenger = {"id": msg.from_user.id, "name": msg.from_user.full_name}

    opponent = None
    target = msg.reply_to_message
    if target and target.from_user and not target.from_user.is_bot:
        if target.from_user.id != msg.from_user.id:
            opponent = {"id": target.from_user.id, "name": target.from_user.full_name}
    if opponent is None:
        for ent in msg.entities or []:
            if ent.type == "text_mention" and ent.user and not ent.user.is_bot:
                if ent.user.id != msg.from_user.id:
                    opponent = {"id": ent.user.id, "name": ent.user.full_name}
                break

    try:
        if opponent is None:
            battle_id = await mog_battles.create_open(msg.chat.id, challenger)
        else:
            battle_id = await mog_battles.create(msg.chat.id, challenger, opponent)
    except Exception:  # noqa: BLE001 — БД может быть не инициализирована
        log.exception("battle create failed")
        await msg.reply(f"💥 {PUBLIC_ERROR}")
        return

    trial = await mog_db.get_battle(battle_id)
    c_score = float((trial or {}).get("challenger_score") or 0.0)
    if opponent is None:
        text = mog_i18n.t(
            lang,
            "battle_open_head",
            name=_esc(challenger["name"]),
            score=_fmt(c_score),
            cta=_photo_cta(addressed=False, lang=lang),
        )
        kb = _duel_keyboard(battle_id, open_challenge=True, lang=lang)
    else:
        text = mog_i18n.t(
            lang,
            "battle_addr_head",
            c=_esc(challenger["name"]),
            o=_esc(opponent["name"]),
            score=_fmt(c_score),
            cta=_photo_cta(addressed=True, lang=lang),
        )
        kb = _duel_keyboard(battle_id, open_challenge=False, lang=lang)

    if trial and not trial["challenger_score"]:
        text += mog_i18n.t(lang, "battle_no_roll_warn")
    await msg.reply(text, reply_markup=kb, parse_mode="HTML")

def _card_keyboard(
    credits: dict[str, int] | None = None, user_id: int = 0, lang: str = "ru"
) -> InlineKeyboardMarkup:
    """Кнопки под МОГ-карточкой (RU/EN/ZH), с учётом подарочных кредитов."""
    from game import growth as mog_growth
    from game import i18n as mog_i18n

    cr = credits or {}
    reroll_label = mog_i18n.t(lang, "btn_reroll_free" if cr.get("reroll") else "btn_reroll_paid")
    studio_label = mog_i18n.t(lang, "btn_studio_free" if cr.get("studio") else "btn_studio_paid")
    rows = [
        [
            InlineKeyboardButton(text=mog_i18n.t(lang, "btn_duel_link"), callback_data="duel_link"),
            InlineKeyboardButton(text=mog_i18n.t(lang, "btn_arena_quick"), callback_data="arena_quick"),
        ],
        [InlineKeyboardButton(text=mog_i18n.t(lang, "btn_duel_new"), callback_data="duel_new")],
        [InlineKeyboardButton(text=reroll_label, callback_data="reroll")],
        [InlineKeyboardButton(text=studio_label, callback_data="studio")],
        [InlineKeyboardButton(text=mog_i18n.t(lang, "btn_gift"), callback_data="gift")],
        [InlineKeyboardButton(text=mog_i18n.t(lang, "btn_story"), callback_data="card:make")],
        [InlineKeyboardButton(text=mog_i18n.t(lang, "btn_full_roast"), callback_data="full_roast")],
        [InlineKeyboardButton(text=mog_i18n.t(lang, "btn_weakspots"), callback_data="weakspots")],
        [InlineKeyboardButton(text=mog_i18n.t(lang, "btn_metrics"), callback_data="metrics")],
    ]
    if user_id:
        try:
            ref_url = mog_growth.ref_link(
                _BOT_USERNAME or "lookernice_bot", user_id, "friend"
            )
            rows.insert(
                0,
                [
                    InlineKeyboardButton(
                        text=mog_i18n.t(lang, "btn_check_friend"),
                        url=mog_growth.share_url(ref_url, mog_i18n.t(lang, "share_text")),
                    )
                ],
            )
        except Exception:  # noqa: BLE001 — кнопка шеринга необязательна
            pass
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _card_keyboard_for(user_id: int) -> InlineKeyboardMarkup:
    """Карточка с учётом кредитов и языка юзера."""
    from game import db as mog_db

    try:
        credits = await mog_db.get_credits(user_id)
    except Exception:  # noqa: BLE001 — БД не критична для клавиатуры
        credits = {}
    lang = await _lang_for(user_id)
    return _card_keyboard(credits, user_id, lang)

def _duel_keyboard(battle_id: int, *, open_challenge: bool, lang: str = "ru"):
    """Кнопка принятия вызова (чат). Для адресного — плюс мини-апп, если есть URL."""
    from game import i18n as mog_i18n

    rows = [
        [
            InlineKeyboardButton(
                text=mog_i18n.t(lang, "battle_btn_accept"),
                callback_data=f"duel_accept:{battle_id}",
            )
        ],
        [
            InlineKeyboardButton(
                text=mog_i18n.t(lang, "art_btn_shop"),
                callback_data=f"art_shop:{battle_id}",
            )
        ],
    ]
    if not open_challenge and PUBLIC_BASE_URL:
        rows.append(
            [
                InlineKeyboardButton(
                    text=mog_i18n.t(lang, "battle_btn_accept_app"),
                    web_app=WebAppInfo(url=f"{PUBLIC_BASE_URL}/app?battle={battle_id}"),
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)

@dp.callback_query(F.data.startswith("duel_accept:"))
async def on_duel_accept(cb: CallbackQuery) -> None:
    """Оппонент принял вызов кнопкой → просим фото, снимаем кнопку."""
    battle_id = int(cb.data.split(":", 1)[1])
    from game import battles as mog_battles
    from game import db as mog_db
    from game import i18n as mog_i18n

    lang = await _lang_for(cb.from_user)
    await mog_db.get_or_create_user(
        cb.from_user.id, cb.from_user.full_name, cb.from_user.username or ""
    )
    user = {"id": cb.from_user.id, "name": cb.from_user.full_name}
    ok, reason = await mog_battles.accept(battle_id, user, lang)
    if not ok:
        await cb.answer(reason, show_alert=True)
        return
    await cb.answer(mog_i18n.t(lang, "battle_accepted"))
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except Exception:  # noqa: BLE001 — сообщение старое/неизменно
        pass
    battle = await mog_db.get_battle(battle_id)
    their = float((battle or {}).get("challenger_score") or 0.0)
    await cb.message.answer(
        mog_i18n.t(
            lang,
            "battle_accepted_msg",
            name=_esc(user["name"]),
            score=_fmt(their),
            cta=_photo_cta(addressed=True, lang=lang),
        ),
        parse_mode="HTML",
    )

@dp.callback_query(F.data == "duel_new")
async def on_duel_new(cb: CallbackQuery) -> None:
    """Кнопка «Вызвать на баттл» под карточкой → открытый вызов в этом чате."""
    from game import i18n as mog_i18n

    lang = await _lang_for(cb.from_user)
    if cb.message.chat.type == "private":
        await cb.answer(mog_i18n.t(lang, "battle_group_only"), show_alert=True)
        return
    from game import battles as mog_battles
    from game import db as mog_db

    await mog_db.get_or_create_user(
        cb.from_user.id, cb.from_user.full_name, cb.from_user.username or ""
    )
    challenger = {"id": cb.from_user.id, "name": cb.from_user.full_name}
    try:
        battle_id = await mog_battles.create_open(cb.message.chat.id, challenger)
    except Exception:  # noqa: BLE001
        log.exception("battle create failed")
        await cb.answer(PUBLIC_ERROR, show_alert=True)
        return
    await cb.answer(mog_i18n.t(lang, "battle_open_sent"))
    battle = await mog_db.get_battle(battle_id)
    their = float((battle or {}).get("challenger_score") or 0.0)
    await cb.message.answer(
        mog_i18n.t(
            lang,
            "battle_open_head",
            name=_esc(challenger["name"]),
            score=_fmt(their),
            cta=_photo_cta(addressed=False, lang=lang),
        ),
        reply_markup=_duel_keyboard(battle_id, open_challenge=True, lang=lang),
        parse_mode="HTML",
    )

# ------------------------------------------------ дуэль по ссылке (без группы)


async def _bot_username(bot: Bot) -> str:
    """Юзернейм бота для t.me-ссылки (кэшируем: me() стоит запрос к Telegram)."""
    global _BOT_USERNAME
    if not _BOT_USERNAME:
        _BOT_USERNAME = (await bot.me()).username or ""
    return _BOT_USERNAME


async def _current_score(user_id: int) -> float:
    """Балл вызывающего: сперва карточка в памяти, иначе лучший ролл из БД."""
    from game import db as mog_db

    pending = _pending_photo(user_id)
    if pending:
        try:
            last = await mog_db.last_roll(user_id)
            if last and last.get("score"):
                return float(last["score"])
        except Exception:  # noqa: BLE001 — фолбэк на детерминированную базу
            log.exception("current_score last_roll failed")
        return float(_mog_score_tier(pending[0])[0])
    best = await mog_db.get_best_roll(user_id)
    return float(best["score"]) if best and best["score"] else 0.0


@dp.callback_query(F.data == "duel_link")
async def on_duel_link(cb: CallbackQuery, bot: Bot) -> None:
    """«⚔️ Сразиться (ссылка)» под карточкой → вызов, который пересылают другу."""
    from game import db as mog_db
    from game import duel_link as mog_duel
    from game import i18n as mog_i18n

    lang = await _lang_for(cb.from_user)
    uid = cb.from_user.id
    score = await _current_score(uid)
    if score <= 0:
        await cb.answer(mog_i18n.t(lang, "duel_need_mog"), show_alert=True)
        return
    await mog_db.get_or_create_user(uid, cb.from_user.full_name, cb.from_user.username or "")
    try:
        duel = await mog_duel.create({"id": uid, "name": cb.from_user.full_name}, score)
    except Exception:  # noqa: BLE001
        log.exception("duel link create failed")
        await cb.answer(PUBLIC_ERROR, show_alert=True)
        return
    text, _link = mog_duel.invite_text(duel, await _bot_username(bot), lang)
    await cb.answer(mog_i18n.t(lang, "duel_ready"), show_alert=True)
    await cb.message.answer(text, parse_mode="HTML", disable_web_page_preview=True)

@dp.callback_query(F.data.startswith("duel_link_accept:"))
async def on_duel_link_accept(cb: CallbackQuery) -> None:
    """Соперник принимает вызов из линка."""
    from game import db as mog_db
    from game import duel_link as mog_duel
    from game import i18n as mog_i18n

    lang = await _lang_for(cb.from_user)
    code = cb.data.split(":", 1)[1]
    ok, reason = await mog_duel.accept(code, {"id": cb.from_user.id, "name": cb.from_user.full_name})
    if not ok:
        reason_key = {
            "not_found": "duel_err_not_found",
            "expired": "duel_err_expired",
            "closed": "duel_err_closed",
            "self": "duel_err_self",
        }.get(reason)
        pretty = (
            mog_i18n.t(lang, reason_key) if reason_key else mog_i18n.t(lang, "duel_err_fail")
        )
        await cb.answer(pretty, show_alert=True)
        return
    duel = await mog_db.get_duel_link(code)
    await cb.answer(mog_i18n.t(lang, "duel_accepted_alert"))
    if not duel:
        return
    await cb.message.answer(
        mog_duel.accepted_text(duel, lang), parse_mode="HTML", disable_web_page_preview=True
    )
    # Вызывающий мог быть в другом чате — пишем ему в личку.
    try:
        c_lang = await _lang_for(int(duel["challenger_id"]))
        await cb.bot.send_message(
            int(duel["challenger_id"]),
            mog_duel.opponent_joined_text(duel, c_lang),
            parse_mode="HTML",
        )
    except Exception:  # noqa: BLE001 — мог заблокировать бота
        log.warning("не смог уведомить вызывающего о приёме вызова", exc_info=True)

async def _start_duel_invite(msg: Message, bot: Bot, code: str) -> None:
    """/start duel_<код> — соперник открыл ссылку: показываем вызов и кнопку."""
    from game import db as mog_db
    from game import duel_link as mog_duel
    from game import i18n as mog_i18n

    lang = await _lang_for(msg.from_user)
    duel = await mog_db.get_duel_link(code)
    if not duel or duel["status"] != "open":
        await msg.answer(mog_i18n.t(lang, "duel_gone"), parse_mode="HTML")
        return
    if duel["challenger_id"] == msg.from_user.id:
        await msg.answer(mog_i18n.t(lang, "duel_own"))
        return
    text, _link = mog_duel.invite_text(duel, await _bot_username(bot), lang)
    rows = [
        [
            InlineKeyboardButton(
                text=mog_i18n.t(lang, "duel_accept_btn"), callback_data=f"duel_link_accept:{code}"
            )
        ]
    ]
    # Согласие подразумевается — отдельной строки с кнопкой здесь нет.
    await msg.answer(
        text,
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        disable_web_page_preview=True,
    )

async def _duel_sweep(bot: Bot) -> None:
    """Раз в час гасит просроченные вызовы и пишет вызывающим «соперник слился»."""
    from game import db as mog_db
    from game import duel_link as mog_duel

    await asyncio.sleep(180)  # дать сервису подняться
    while True:
        try:
            for duel in await mog_db.expire_duel_links():
                try:
                    c_lang = await _lang_for(int(duel["challenger_id"]))
                    await bot.send_message(
                        int(duel["challenger_id"]),
                        mog_duel.expired_text(duel, c_lang),
                        parse_mode="HTML",
                    )
                except Exception:  # noqa: BLE001
                    log.warning("не смог уведомить о сливе", exc_info=True)
        except Exception:  # noqa: BLE001 — свип не должен ронять бота
            log.exception("duel sweep failed")
        await asyncio.sleep(3600)

@dp.callback_query(F.data == "arena_quick")
async def on_arena_quick(cb: CallbackQuery) -> None:
    """Кнопка «Общий баттл» под карточкой → открыть/войти в чатовую МОГ-АРЕНУ."""
    from game import i18n as mog_i18n

    lang = await _lang_for(cb.from_user)
    if cb.message.chat.type == "private":
        await cb.answer(mog_i18n.t(lang, "battle_group_only"), show_alert=True)
        return
    from game import arena as mog_arena
    from game import db as mog_db

    await mog_db.get_or_create_user(
        cb.from_user.id, cb.from_user.full_name, cb.from_user.username or ""
    )
    host = {"id": cb.from_user.id, "name": cb.from_user.full_name}
    try:
        arena, created = await mog_arena.create(cb.message.chat.id, host)
        plist = await mog_arena.players(arena["id"])
        if any(p["user_id"] == host["id"] for p in plist):
            ok, reason, code = True, mog_i18n.t(lang, "arena_already"), "already"
        else:
            ok, reason, code = await mog_arena.join(arena["id"], host, lang)
    except Exception:  # noqa: BLE001
        log.exception("arena quick failed")
        await cb.answer(PUBLIC_ERROR, show_alert=True)
        return
    if not ok:
        await cb.answer(reason, show_alert=True)
        if code == "no_roll":
            _pending_arena[(cb.message.chat.id, cb.from_user.id)] = time.time()
        return
    await cb.answer(mog_i18n.t(lang, "arena_quick_created" if created else "arena_in"))
    plist = await mog_arena.players(arena["id"])
    sent = await cb.message.answer(
        mog_arena.lobby_text(arena, plist, lang),
        reply_markup=mog_arena.lobby_keyboard(arena, plist, lang),
        parse_mode="HTML",
    )
    _remember_lobby(arena["id"], sent)

# ───────────────────────── АРТЕФАКТЫ (магазин боя) ─────────────────────────
async def _art_battle_guard(cb: CallbackQuery, battle_id: int):
    """Общая проверка: бой открыт и cb-юзер — его участник. Вернёт battle или None."""
    from game import db as mog_db
    from game import i18n as mog_i18n

    lang = await _lang_for(cb.from_user)
    battle = await mog_db.get_battle(battle_id)
    if not battle or battle["status"] != "pending":
        await cb.answer(mog_i18n.t(lang, "art_guard_closed"), show_alert=True)
        return None
    if cb.from_user.id not in (battle["challenger_id"], battle["opponent_id"]):
        await cb.answer(mog_i18n.t(lang, "art_guard_not_yours"), show_alert=True)
        return None
    return battle


async def _art_shop_view(
    cb: CallbackQuery, battle_id: int, mine: list[str], theirs: list[str], lang: str = "ru"
) -> None:
    from game import artifacts as mog_art

    await cb.message.answer(
        mog_art.shop_text(battle_id, mine, theirs, lang),
        reply_markup=mog_art.shop_keyboard(battle_id, mine, lang),
        parse_mode="HTML",
    )


@dp.callback_query(F.data.startswith("art_shop:"))
async def on_art_shop(cb: CallbackQuery) -> None:
    """🎒 Магазин артефактов текущего боя."""
    from game import db as mog_db

    lang = await _lang_for(cb.from_user)
    battle_id = int(cb.data.split(":", 1)[1])
    battle = await _art_battle_guard(cb, battle_id)
    if battle is None:
        return
    uid = cb.from_user.id
    mine = await mog_db.battle_artifacts(battle_id, uid)
    opp_id = battle["opponent_id"] if uid == battle["challenger_id"] else battle["challenger_id"]
    theirs = await mog_db.battle_artifacts(battle_id, opp_id) if opp_id else []
    await cb.answer()
    await _art_shop_view(cb, battle_id, mine, theirs, lang)


@dp.callback_query(F.data.startswith("art_buy:"))
async def on_art_buy(cb: CallbackQuery, bot: Bot) -> None:
    """Покупка артефакта за Stars (счёт в чат)."""
    from game import artifacts as mog_art
    from game import i18n as mog_i18n
    from game import payments

    lang = await _lang_for(cb.from_user)
    _, bid_s, item = (cb.data or "").split(":", 2)
    if item not in mog_art.ARTIFACTS:
        await cb.answer(mog_i18n.t(lang, "art_not_found"), show_alert=True)
        return
    battle_id = int(bid_s)
    if await _art_battle_guard(cb, battle_id) is None:
        return
    try:
        await payments.send_artifact_invoice(bot, cb.message.chat.id, cb.from_user.id, battle_id, item)
        await cb.answer(mog_i18n.t(lang, "cards_sent"))
    except Exception:  # noqa: BLE001
        log.exception("artifact invoice failed")
        await cb.answer(PUBLIC_ERROR, show_alert=True)


@dp.callback_query(F.data.startswith("art_free:"))
async def on_art_free(cb: CallbackQuery) -> None:
    """🎁 Бесплатный артефакт раз в день (ролл на удачу, без «Анти-сглаза»)."""
    from game import artifacts as mog_art
    from game import db as mog_db
    from game import i18n as mog_i18n

    lang = await _lang_for(cb.from_user)
    battle_id = int(cb.data.split(":", 1)[1])
    battle = await _art_battle_guard(cb, battle_id)
    if battle is None:
        return
    if not await mog_db.claim_free_artifact(cb.from_user.id):
        await cb.answer(mog_i18n.t(lang, "art_free_used"), show_alert=True)
        return
    item = random.choice(("lift", "light", "osteo"))
    await mog_db.add_battle_artifact(battle_id, cb.from_user.id, item, paid=False)
    a = mog_art.ARTIFACTS[item]
    await cb.answer(mog_i18n.t(lang, "art_gift_free"))
    uid = cb.from_user.id
    mine = await mog_db.battle_artifacts(battle_id, uid)
    opp_id = battle["opponent_id"] if uid == battle["challenger_id"] else battle["challenger_id"]
    theirs = await mog_db.battle_artifacts(battle_id, opp_id) if opp_id else []
    await cb.message.answer(
        mog_i18n.t(
            lang,
            "art_free_msg",
            emoji=a["emoji"],
            name=mog_art.item_name(item, lang),
            desc=mog_art.item_desc(item, lang),
        ),
        parse_mode="HTML",
    )
    await _art_shop_view(cb, battle_id, mine, theirs, lang)

# ───────────────────────── РЕВАНШ ─────────────────────────
@dp.callback_query(F.data.startswith("rematch:"))
async def on_rematch(cb: CallbackQuery) -> None:
    """🔁 Реванш: проигравший снова вызывает победителя на новый батл."""
    from game import battles as mog_battles
    from game import db as mog_db
    from game import i18n as mog_i18n

    lang = await _lang_for(cb.from_user)
    battle_id = int((cb.data.split(":", 1)[1]).split(":", 1)[0])
    battle = await mog_db.get_battle(battle_id)
    if battle is None:
        await cb.answer(mog_i18n.t(lang, "battle_not_found"), show_alert=True)
        return
    if battle.get("status") == "pending":
        await cb.answer(mog_i18n.t(lang, "battle_already_done"), show_alert=True)
        return

    # Реванш вызывает проигравший (при ничьей — принимавший вызывающий).
    cs = battle["challenger_score"] or 0.0
    os_ = battle["opponent_score"] or 0.0
    if cs >= os_:
        chal = {"id": battle["challenger_id"], "name": battle["challenger_name"]}
        opp = {"id": battle["opponent_id"], "name": battle["opponent_name"]}
    else:
        chal = {"id": battle["opponent_id"], "name": battle["opponent_name"]}
        opp = {"id": battle["challenger_id"], "name": battle["challenger_name"]}

    new_id = await mog_battles.create(battle["chat_id"], chal, opp)
    await cb.answer(mog_i18n.t(lang, "battle_rematch_alert"), show_alert=False)
    await cb.message.reply(
        mog_i18n.t(
            lang,
            "battle_rematch_text",
            challenger=_esc(chal["name"]),
            opponent=_esc(opp["name"]),
        ),
        parse_mode="HTML",
    )
    log.info("rematch #%s -> battle #%s", battle_id, new_id)

# ---------------------------------------------------------------- MOG-АРЕНА (битва до 8, чат)
def _remember_lobby(arena_id: int, message) -> None:
    """Запоминает живое лобби, чтобы редактировать его, а не постить новое."""
    try:
        _arena_lobby[arena_id] = (message.chat.id, message.message_id)
    except Exception:  # noqa: BLE001 — фейковое сообщение в тестах
        pass


async def _arena_refresh(bot: Bot, arena_id: int, lang: str = "ru") -> None:
    """Перерисовывает живое лобби (edit), а если сообщение потеряно — постит заново."""
    from game import arena as mog_arena
    from game import db as mog_db

    arena = await mog_db.get_arena(arena_id)
    if not arena:
        return
    plist = await mog_arena.players(arena_id)
    text = mog_arena.lobby_text(arena, plist, lang)
    kb = mog_arena.lobby_keyboard(arena, plist, lang)
    target = _arena_lobby.get(arena_id)
    if target:
        chat_id, msg_id = target
        try:
            await bot.edit_message_text(
                text=text,
                chat_id=chat_id,
                message_id=msg_id,
                reply_markup=kb,
                parse_mode="HTML",
            )
            return
        except Exception:  # noqa: BLE001 — сообщение удалили/не изменилось
            _arena_lobby.pop(arena_id, None)
    try:
        sent = await bot.send_message(
            arena["chat_id"], text, reply_markup=kb, parse_mode="HTML"
        )
        _remember_lobby(arena_id, sent)
    except Exception:  # noqa: BLE001
        log.exception("arena refresh failed")


_king_last_at: dict[int, float] = {}


async def _announce_new_king(msg: Message, score: float, tier: str, prev_king: dict) -> None:
    """Публичный анонс в группе: кто-то побил МОГ-рекорд чата (на языке юзера)."""
    from game import i18n as mog_i18n

    chat_id = int(getattr(getattr(msg, "chat", None), "id", 0) or 0)
    now = time.time()
    if now - _king_last_at.get(chat_id, 0.0) < 30:
        return
    _king_last_at[chat_id] = now
    lang = await _lang_for(msg.from_user)
    u = msg.from_user
    name = f"@{u.username}" if getattr(u, "username", "") else (getattr(u, "first_name", "") or "Player")
    prev_uid = int(prev_king.get("user_id") or 0)
    prev_uname = (prev_king.get("username") or "").strip()
    prev_name = f"@{prev_uname}" if prev_uname else str(prev_king.get("name") or "previous king")
    if prev_uid == getattr(u, "id", 0):
        head = mog_i18n.t(lang, "king_record", name=_esc(name), score=_fmt(score), tier=tier)
    else:
        head = mog_i18n.t(lang, "king_new", name=_esc(name), score=_fmt(score), tier=tier)
    prev_line = mog_i18n.t(
        lang,
        "king_prev",
        name=_esc(prev_name),
        score=_fmt(float(prev_king.get("best") or 0)),
    )
    await msg.answer(
        f"{head}\n{prev_line}\n" + mog_i18n.t(lang, "king_tail"),
        parse_mode="HTML",
    )


async def _persist_roll(msg: Message, raw: bytes, score: float, tier: str) -> None:
    """Пишет ролл в БД: без этого арена/дуэли считают, что фото не было.

    Балл и тир берём те же, что на карточке (детерминированные), чтобы табло
    не расходилось с тем, что человек только что увидел.
    """
    import json as _json

    from game import db as mog_db
    from game import rolls as mog_rolls

    lang = await _lang_for(msg.from_user)
    try:
        await mog_db.get_or_create_user(
            msg.from_user.id, msg.from_user.full_name, msg.from_user.username or ""
        )
        result = mog_rolls.roll(raw)
        result["score"] = score
        result["tier"] = tier
        result["crit"] = tier == "Mythic"
        result["failed"] = False
        if lang != "ru":
            import hashlib as _hashlib

            from game import i18n as _mog_i18n

            result["roast"] = _mog_i18n.punchline(
                lang, int(_hashlib.sha256(raw).hexdigest(), 16) % 8
            )
        chat_id = int(getattr(getattr(msg, "chat", None), "id", 0) or 0)
        chat_type = str(getattr(getattr(msg, "chat", None), "type", "") or "")
        prev_king = None
        if chat_type in ("group", "supergroup") and chat_id:
            try:
                _top = await mog_db.chat_top(chat_id, days=0, limit=1)
                prev_king = _top[0] if _top else None
            except Exception:  # noqa: BLE001 — лидерборд не должен ронять ролл
                log.exception("chat_top before roll failed")
        await mog_db.add_roll(msg.from_user.id, result, chat_id)
        if (
            chat_type in ("group", "supergroup")
            and chat_id
            and prev_king
            and float(prev_king.get("best") or 0) > 0
            and float(score) > float(prev_king.get("best") or 0)
        ):
            try:
                await _announce_new_king(msg, score, tier, prev_king)
            except Exception:  # noqa: BLE001 — анонс не должен ломать разбор
                log.exception("king announce failed")
    except Exception:  # noqa: BLE001 — история роллов не должна ронять разбор
        log.exception("add_roll failed")
        return

    # 📈 Событие воронки + выдача награды пригласившему за первый ролл друга.
    try:
        await mog_db.log_event(
            msg.from_user.id,
            "roll",
            _json.dumps({"tier": tier, "score": round(float(score), 2)}),
        )
    except Exception:  # noqa: BLE001
        log.exception("roll event failed")
    try:
        inviter_id, granted = await mog_db.award_referral_on_roll(msg.from_user.id)
    except Exception:  # noqa: BLE001 — реф-бонус не должен ломать разбор
        log.exception("referral award failed")
        return
    if not inviter_id:
        return
    try:
        await mog_db.log_event(
            msg.from_user.id,
            "ref_award" if granted else "ref_award_capped",
            str(inviter_id),
        )
    except Exception:  # noqa: BLE001
        pass
    if granted:
        bot = getattr(msg, "bot", None)
        if bot is not None:
            try:
                from game import i18n as mog_i18n

                inv_lang = await _lang_for(inviter_id)
                await bot.send_message(
                    inviter_id,
                    mog_i18n.t(inv_lang, "ref_notify"),
                    parse_mode="HTML",
                )
            except Exception:  # noqa: BLE001 — юзер мог заблокировать бота
                log.warning("referral notify failed for %s", inviter_id)

async def _apply_arena_photo(msg: Message, bot: Bot, score: float, tier: str) -> None:
    """Фото в группе → вписывает в арену или обновляет балл. Молча, если не ждали.

    Автовход только по приглашению (нажал «Я в деле» без ролла) или если игрок
    уже в лобби, — чтобы случайные фото в чате никого не затягивали в игру.
    """
    if msg.chat.type == "private":
        return
    from game import arena as mog_arena
    from game import db as mog_db
    from game import i18n as mog_i18n

    lang = await _lang_for(msg.from_user)
    try:
        arena = await mog_db.get_active_arena(msg.chat.id)
        if not arena:
            return
        key = (msg.chat.id, msg.from_user.id)
        invited = _pending_arena.get(key)
        if invited and time.time() - invited > _ARENA_PENDING_TTL:
            _pending_arena.pop(key, None)
            invited = None
        plist = await mog_arena.players(arena["id"])
        in_arena = any(p["user_id"] == msg.from_user.id for p in plist)
        if not invited and not in_arena:
            return
        user = {"id": msg.from_user.id, "name": msg.from_user.full_name}
        ok, code = await mog_arena.enter_with_score(arena["id"], user, score, tier)
        _pending_arena.pop(key, None)
        if not ok:
            return
        await _arena_refresh(bot, arena["id"], lang)
        if code == "joined":
            await msg.reply(
                mog_i18n.t(lang, "arena_you_joined", score=_fmt(score), tier=tier),
                parse_mode="HTML",
            )
        else:
            await msg.reply(
                mog_i18n.t(lang, "arena_score_updated", score=_fmt(score), tier=tier),
                parse_mode="HTML",
            )
    except Exception:  # noqa: BLE001 — арена не должна ронять обычный разбор
        log.exception("arena photo apply failed")

async def _arena_render_lobby(message, arena_id: int, lang: str = "ru") -> None:
    """Перерисовывает лобби-сообщение (не роня при старом/неизменном сообщении)."""
    from game import arena as mog_arena
    from game import db as mog_db

    arena = await mog_db.get_arena(arena_id)
    if not arena:
        return
    plist = await mog_arena.players(arena_id)
    try:
        await message.edit_text(
            mog_arena.lobby_text(arena, plist, lang),
            reply_markup=mog_arena.lobby_keyboard(arena, plist, lang),
            parse_mode="HTML",
        )
        _remember_lobby(arena_id, message)
    except Exception:  # noqa: BLE001 — текст не изменился или сообщение устарело
        pass

async def _arena_finish(message, arena_id: int, lang: str = "ru") -> None:
    """Резолвит арену: публикует сетку плей-офф + неоновое табло-картинку."""
    from game import arena as mog_arena
    from game import db as mog_db

    arena = await mog_db.get_arena(arena_id)
    if not arena:
        return
    if not await mog_db.claim_arena_start(arena_id):
        return
    plist = await mog_arena.resolve(arena_id)
    _arena_lobby.pop(arena_id, None)  # лобби больше не живое — редактировать нечего
    text = mog_arena.result_text(arena, plist, lang)
    btext = mog_arena.bracket_text(arena, plist, lang)
    kb = mog_arena.rematch_keyboard(arena_id, lang)
    shown = btext or text
    try:
        await message.edit_text(shown, reply_markup=kb, parse_mode="HTML")
    except Exception:  # noqa: BLE001
        await message.answer(shown, reply_markup=kb, parse_mode="HTML")
    try:
        pic = await asyncio.to_thread(_arena_board_image, plist, lang)
    except Exception:  # noqa: BLE001
        pic = None
        log.exception("arena board image failed")
    if pic:
        try:
            await message.answer_photo(
                BufferedInputFile(pic, filename="mog_arena.jpg"),
                caption=text,
                parse_mode="HTML",
            )
        except Exception:  # noqa: BLE001
            log.exception("arena board send failed")

@dp.message(Command("arena", "арена"))
async def cmd_arena(msg: Message) -> None:
    """Открывает чатовую битву МОГ до 8 игроков (без мини-аппа)."""
    from game import i18n as mog_i18n

    lang = await _lang_for(msg.from_user)
    if msg.chat.type == "private":
        await msg.answer(mog_i18n.t(lang, "arena_private"))
        return
    from game import arena as mog_arena
    from game import db as mog_db

    await mog_db.get_or_create_user(
        msg.from_user.id, msg.from_user.full_name, msg.from_user.username or ""
    )
    host = {"id": msg.from_user.id, "name": msg.from_user.full_name}
    arena, _created = await mog_arena.create(msg.chat.id, host)
    plist = await mog_arena.players(arena["id"])
    sent = await msg.answer(
        mog_arena.lobby_text(arena, plist, lang),
        reply_markup=mog_arena.lobby_keyboard(arena, plist, lang),
        parse_mode="HTML",
    )
    _remember_lobby(arena["id"], sent)


@dp.callback_query(F.data.startswith("arena_join:"))
async def on_arena_join(cb: CallbackQuery) -> None:
    arena_id = int(cb.data.split(":", 1)[1])
    from game import arena as mog_arena
    from game import db as mog_db
    from game import i18n as mog_i18n

    lang = await _lang_for(cb.from_user)
    await mog_db.get_or_create_user(
        cb.from_user.id, cb.from_user.full_name, cb.from_user.username or ""
    )
    user = {"id": cb.from_user.id, "name": cb.from_user.full_name}
    ok, reason, code = await mog_arena.join(arena_id, user, lang)
    if not ok:
        await cb.answer(reason, show_alert=True)
        # Нет ролла — не тупик: просим фото прямо в чат и запоминаем ожидание.
        # Следующее фото этого юзера впишет его в арену автоматически.
        if code == "no_roll" and cb.message.chat.type != "private":
            _pending_arena[(cb.message.chat.id, cb.from_user.id)] = time.time()
            mention = (
                f'<a href="tg://user?id={cb.from_user.id}">'
                f"{_esc(cb.from_user.full_name)}</a>"
            )
            try:
                await cb.message.answer(
                    mog_i18n.t(lang, "arena_ask_photo", mention=mention),
                    parse_mode="HTML",
                )
            except Exception:  # noqa: BLE001 — не роняем вход из-за сообщения
                log.exception("arena prompt failed")
        return
    await cb.answer(reason)
    arena = await mog_db.get_arena(arena_id)
    if arena and await mog_db.arena_count(arena_id) >= arena["max_players"]:
        await _arena_finish(cb.message, arena_id, lang)
    else:
        await _arena_render_lobby(cb.message, arena_id, lang)


@dp.callback_query(F.data.startswith("arena_start:"))
async def on_arena_start(cb: CallbackQuery) -> None:
    arena_id = int(cb.data.split(":", 1)[1])
    from game import arena as mog_arena
    from game import i18n as mog_i18n

    lang = await _lang_for(cb.from_user)
    plist = await mog_arena.players(arena_id)
    if not any(p["user_id"] == cb.from_user.id for p in plist):
        await cb.answer(mog_i18n.t(lang, "arena_need_join"), show_alert=True)
        return
    if len(plist) < mog_arena.MIN_PLAYERS:
        await cb.answer(
            mog_i18n.t(lang, "arena_need_min", n=mog_arena.MIN_PLAYERS), show_alert=True
        )
        return
    await cb.answer(mog_i18n.t(lang, "arena_start_alert"))
    await _arena_finish(cb.message, arena_id, lang)


@dp.callback_query(F.data.startswith("arena_leave:"))
async def on_arena_leave(cb: CallbackQuery) -> None:
    arena_id = int(cb.data.split(":", 1)[1])
    from game import arena as mog_arena
    from game import i18n as mog_i18n

    lang = await _lang_for(cb.from_user)
    ok = await mog_arena.leave(arena_id, cb.from_user.id)
    await cb.answer(mog_i18n.t(lang, "arena_left" if ok else "arena_not_in"))
    if ok:
        await _arena_render_lobby(cb.message, arena_id, lang)


@dp.callback_query(F.data.startswith("arena_new:"))
async def on_arena_new(cb: CallbackQuery) -> None:
    from game import arena as mog_arena
    from game import db as mog_db
    from game import i18n as mog_i18n

    lang = await _lang_for(cb.from_user)
    await mog_db.get_or_create_user(
        cb.from_user.id, cb.from_user.full_name, cb.from_user.username or ""
    )
    host = {"id": cb.from_user.id, "name": cb.from_user.full_name}
    arena, _created = await mog_arena.create(cb.message.chat.id, host)
    plist = await mog_arena.players(arena["id"])
    sent = await cb.message.answer(
        mog_arena.lobby_text(arena, plist, lang),
        reply_markup=mog_arena.lobby_keyboard(arena, plist, lang),
        parse_mode="HTML",
    )
    _remember_lobby(arena["id"], sent)
    await cb.answer(mog_i18n.t(lang, "arena_new_alert"))

# ───────────────────────── ТЕСТОВЫЙ ТУРНИР (соло, до 8 фото) ─────────────────
# Зачем: в чате никого нет и баттл не с кем запустить — человек кидает свои фото,
# сам разводит пары и смотрит, кто дойдёт до финала. Вайб MK, но без анимации.

_TT_TTL = 60 * 60  # час на всю возню
_tournaments: dict[int, dict] = {}


def _tt_get(user_id: int) -> dict | None:
    st = _tournaments.get(user_id)
    if not st:
        return None
    if time.time() - st.get("ts", 0) > _TT_TTL:
        _tournaments.pop(user_id, None)
        return None
    return st


def _tt_ordered(st: dict) -> list[dict]:
    """Фото в текущем порядке слотов + номера слотов."""
    out = []
    for i, idx in enumerate(st["order"], 1):
        photo = dict(st["photos"][idx])
        photo["slot"] = i
        out.append(photo)
    return out


async def _tt_panel(bot: Bot, st: dict, text: str, kb) -> None:
    """Правит одну панель вместо новых сообщений (альбом не должен спамить)."""
    chat_id = st["chat_id"]
    if st.get("panel_id"):
        try:
            await bot.edit_message_text(
                text=text,
                chat_id=chat_id,
                message_id=st["panel_id"],
                reply_markup=kb,
                parse_mode="HTML",
            )
            return
        except Exception:  # noqa: BLE001 — сообщение устарело/не изменилось
            pass
    sent = await bot.send_message(chat_id, text, reply_markup=kb, parse_mode="HTML")
    st["panel_id"] = getattr(sent, "message_id", None)


async def _tt_album(bot: Bot, st: dict) -> None:
    """Пересылает фото альбомом в текущем порядке (номера = подписи).

    Старый альбом удаляем, иначе после каждого свапа в чате копится мусор.
    """
    from aiogram.types import InputMediaPhoto

    chat_id = st["chat_id"]
    for msg_id in st.get("album", []):
        try:
            await bot.delete_message(chat_id, msg_id)
        except Exception:  # noqa: BLE001 — уже удалено/старое
            pass
    st["album"] = []
    ordered = _tt_ordered(st)
    if not ordered:
        return
    media = [
        InputMediaPhoto(media=p["file_id"], caption=str(p["slot"])) for p in ordered
    ]
    try:
        sent = await bot.send_media_group(chat_id, media=media)
        st["album"] = [m.message_id for m in sent]
    except Exception:  # noqa: BLE001
        log.exception("tournament album failed")


async def _tt_open(msg: Message, bot: Bot, *, force_new: bool = False) -> None:
    """Открывает сбор фото (или возвращает уже открытый)."""
    from game import i18n as mog_i18n
    from game import tournament as mog_tt

    lang = await _lang_for(msg.from_user)
    uid = msg.from_user.id
    if msg.chat.type != "private":
        await msg.answer(mog_i18n.t(lang, "tt_private"))
        return
    st = _tt_get(uid)
    if not st or force_new:
        if not await _has_consent(uid):
            await _send_consent_prompt(
                msg, bot, None, hint=mog_i18n.t(lang, "tt_consent_hint")
            )
            return
        st = {
            "stage": "collect",
            "photos": [],
            "order": [],
            "picked": None,
            "chat_id": msg.chat.id,
            "ts": time.time(),
            "album": [],
        }
        _tournaments[uid] = st
    elif st["stage"] != "collect":
        # Уже на этапе расстановки — не начинаем заново, просто напоминаем.
        await msg.answer(mog_i18n.t(lang, "tt_already_open"))
        return
    await _tt_panel(
        bot,
        st,
        mog_tt.collect_text(len(st["photos"]), lang),
        mog_tt.collect_keyboard(len(st["photos"]), lang),
    )

@dp.message(Command("tournament", "tt", "турнир"))
async def cmd_tournament(msg: Message, bot: Bot) -> None:
    """Соло-турнир: до 8 фото, сам разводишь пары, бот играет сетку."""
    await _tt_open(msg, bot, force_new=True)


@dp.callback_query(F.data == "tt:new")
async def on_tt_new(cb: CallbackQuery, bot: Bot) -> None:
    await cb.answer()
    await _tt_open(cb.message, bot, force_new=True)


async def _tt_add_photo(msg: Message, bot: Bot, file_id: str) -> None:
    """Считает МОГ фото сразу и хранит ТОЛЬКО file_id + балл (байтов не держим)."""
    from game import i18n as mog_i18n
    from game import tournament as mog_tt

    lang = await _lang_for(msg.from_user)
    st = _tt_get(msg.from_user.id)
    if not st or st["stage"] != "collect":
        return
    if len(st["photos"]) >= mog_tt.MAX_PHOTOS:
        await msg.reply(mog_i18n.t(lang, "tt_max_reached", n=mog_tt.MAX_PHOTOS))
        return
    try:
        tg_file = await bot.get_file(file_id)
        bio = await bot.download_file(tg_file.file_path)
        raw = bio.read()
        from game import rolls as mog_rolls

        score, tier = _mog_score_tier(raw)
        # Статы нужны для комментария к бою, хэш — чтобы шутки были стабильны
        # при повторном FIGHT на тех же фото. Байты наружу не уходят.
        stats = mog_rolls.stats_for(raw)
        phash = mog_rolls.photo_hash(raw)
    except Exception:  # noqa: BLE001
        log.exception("tournament photo failed")
        await msg.reply(mog_i18n.t(lang, "tt_read_fail"))
        return
    # В сетке одно и то же фото дважды бессмысленно: балл у него тот же,
    # а место в паре занимает. Отвечаем коротко и не считаем заново.
    if any(p.get("hash") == phash for p in st["photos"]):
        await msg.reply(mog_i18n.t(lang, "tt_dup"))
        return
    # 🖼 Миниатюра для VS-постеров: ≤720 px, ~100 КБ. Оригинал не держим —
    # но и не перекачиваем фото с Telegram на каждый бой.
    thumb = b""
    try:
        from game import vs_card as mog_vs_card

        thumb = await asyncio.to_thread(mog_vs_card.prepare_thumb, raw)
    except Exception:  # noqa: BLE001 — без миниатюры бой уйдёт текстом
        log.exception("tournament thumb failed")
    st["photos"].append(
        {
            "file_id": file_id,
            "score": score,
            "tier": tier,
            "stats": stats,
            "hash": phash,
            "thumb": thumb,
        }
    )
    st["order"].append(len(st["photos"]) - 1)
    st["ts"] = time.time()
    await _tt_panel(
        bot,
        st,
        mog_tt.collect_text(len(st["photos"]), lang),
        mog_tt.collect_keyboard(len(st["photos"]), lang),
    )

@dp.callback_query(F.data == "tt:done")
async def on_tt_done(cb: CallbackQuery, bot: Bot) -> None:
    """Сбор закончен → альбом с номерами + панель расстановки пар."""
    from game import i18n as mog_i18n
    from game import tournament as mog_tt

    lang = await _lang_for(cb.from_user)
    st = _tt_get(cb.from_user.id)
    if not st or st["stage"] != "collect":
        await cb.answer(mog_i18n.t(lang, "tt_closed_alert"), show_alert=True)
        return
    if len(st["photos"]) < mog_tt.MIN_PHOTOS:
        await cb.answer(
            mog_i18n.t(lang, "tt_need_min", n=mog_tt.MIN_PHOTOS), show_alert=True
        )
        return
    st["stage"] = "seed"
    st["picked"] = None
    st["order"] = list(range(len(st["photos"])))
    await cb.answer(mog_i18n.t(lang, "tt_go_alert"))
    await _tt_album(bot, st)
    await _tt_panel(
        bot,
        st,
        mog_tt.panel_text(len(st["photos"]), None, lang),
        mog_tt.slots_keyboard(len(st["photos"]), lang=lang),
    )


@dp.callback_query(F.data.startswith("tt:pick:"))
async def on_tt_pick(cb: CallbackQuery, bot: Bot) -> None:
    """Двухтапный свап: выбрал слот — выбрал второй — поменялись местами."""
    from game import i18n as mog_i18n
    from game import tournament as mog_tt

    lang = await _lang_for(cb.from_user)
    st = _tt_get(cb.from_user.id)
    if not st or st["stage"] != "seed":
        await cb.answer(mog_i18n.t(lang, "tt_seed_over"), show_alert=True)
        return
    slot = int(cb.data.split(":")[-1])
    if slot < 1 or slot > len(st["order"]):
        await cb.answer(mog_i18n.t(lang, "tt_no_slot"), show_alert=True)
        return
    if st["picked"] is None:
        st["picked"] = slot
        await cb.answer(mog_i18n.t(lang, "tt_slot_pick", n=slot))
        await _tt_panel(
            bot,
            st,
            mog_tt.panel_text(len(st["order"]), slot, lang),
            mog_tt.slots_keyboard(len(st["order"]), slot, lang),
        )
        return
    first = st["picked"]
    st["picked"] = None
    if first != slot:
        st["order"][first - 1], st["order"][slot - 1] = (
            st["order"][slot - 1],
            st["order"][first - 1],
        )
        await cb.answer(mog_i18n.t(lang, "tt_swapped", a=first, b=slot))
        await _tt_album(bot, st)
    else:
        await cb.answer(mog_i18n.t(lang, "tt_pick_cancelled"))
    await _tt_panel(
        bot,
        st,
        mog_tt.panel_text(len(st["order"]), None, lang),
        mog_tt.slots_keyboard(len(st["order"]), lang=lang),
    )

async def _tt_tick(bot: Bot, status, done: int, total: int, lang: str = "ru") -> None:
    """Счётчик рендера: одна строка, которая правится на месте."""
    if status is None:
        return
    from game import i18n as mog_i18n

    try:
        await bot.edit_message_text(
            mog_i18n.t(lang, "tt_rendering", done=done, total=total),
            chat_id=status.chat.id,
            message_id=status.message_id,
        )
    except Exception:  # noqa: BLE001 — «message is not modified» и прочее
        pass

async def _tt_safe_send(
    bot: Bot, chat_id: int, text: str, *, parse_mode: str | None = None, photo=None
) -> bool:
    """Пост в ленту турнира с паузой и без падений на лимитах Telegram.

    8 постов подряд — это 8 запросов в один чат: без паузы ловим 429 и теряем
    часть сетки. Ошибку логируем и идём дальше: турнир важнее одного поста.
    """
    try:
        if photo is not None:
            await bot.send_photo(
                chat_id, photo, caption=text, parse_mode=parse_mode
            )
        else:
            await bot.send_message(chat_id, text, parse_mode=parse_mode)
        return True
    except Exception:  # noqa: BLE001 — сетка не должна падать из-за одного поста
        log.exception("tournament post failed")
        return False
    finally:
        await asyncio.sleep(0.6)


@dp.callback_query(F.data == "tt:fight")
async def on_tt_fight(cb: CallbackQuery, bot: Bot) -> None:
    """Играет сетку по текущему порядку и показывает чемпиона."""
    from game import i18n as mog_i18n
    from game import tournament as mog_tt

    lang = await _lang_for(cb.from_user)
    st = _tt_get(cb.from_user.id)
    if not st or st["stage"] != "seed":
        await cb.answer(mog_i18n.t(lang, "tt_bracket_done"), show_alert=True)
        return
    items = _tt_ordered(st)
    rounds, champion = mog_tt.build_rounds(items)
    if not champion:
        await cb.answer(mog_i18n.t(lang, "tt_need_min", n=2), show_alert=True)
        return
    st["stage"] = "done"
    await cb.answer("FIGHT! ⚔️")
    await _tt_panel(
        bot,
        st,
        mog_tt.result_header(rounds, champion, total=len(items), lang=lang),
        mog_tt.fight_keyboard(lang),
    )

    # 🎬 Каждый бой — отдельный пост: VS-постер + два абзаца. Панель выше
    # остаётся живой (под ней кнопки «Ещё раз»/«Закрыть»), поэтому посты идут
    # в чат, а не в edit_message_text.
    from aiogram.types import BufferedInputFile

    from game import vs_card as mog_vs

    chat_id = st["chat_id"]
    rng = mog_tt._rng(mog_tt._seed_of(rounds))
    battles_total = sum(1 for r in rounds for m in r if m[1] is not None)
    battles_done = 0
    status = None
    try:
        status = await bot.send_message(
            chat_id, mog_i18n.t(lang, "tt_rendering", done=0, total=battles_total)
        )
    except Exception:  # noqa: BLE001 — статус не обязателен
        log.exception("tt status failed")
    for i, matches in enumerate(rounds):
        title = mog_tt._round_title(i, len(rounds), lang)
        for a, b, w in matches:
            if b is None:
                await _tt_safe_send(
                    bot, chat_id, mog_tt.bye_post(a, title, lang), parse_mode="HTML"
                )
                continue
            gap = abs(a["score"] - b["score"])
            caption = f"<b>{title}</b> · MOG\n\n" + mog_tt.match_post_text(
                a, b, w, rng=rng, lang=lang
            )
            card = None
            if a.get("thumb") and b.get("thumb"):
                try:
                    card = await asyncio.to_thread(
                        mog_vs.vs_card,
                        a["thumb"],
                        b["thumb"],
                        round_title=title,
                        slot_a=a["slot"],
                        score_a=a["score"],
                        slot_b=b["slot"],
                        score_b=b["score"],
                        winner="a" if w is a else "b",
                        verdict=mog_tt.verdict_label(gap, lang),
                        gap=gap,
                        note_a=mog_tt.top_note(a, lang),
                        note_b=mog_tt.top_note(b, lang),
                        lang=lang,
                    )
                except Exception:  # noqa: BLE001 — текст остаётся текстом
                    log.exception("vs card failed")
            if card:
                ok = await _tt_safe_send(
                    bot,
                    chat_id,
                    caption,
                    parse_mode="HTML",
                    photo=BufferedInputFile(card, filename="mog_vs.jpg"),
                )
                if ok:
                    battles_done += 1
                    await _tt_tick(bot, status, battles_done, battles_total, lang)
                    continue
            await _tt_safe_send(bot, chat_id, caption, parse_mode="HTML")
            battles_done += 1
            await _tt_tick(bot, status, battles_done, battles_total, lang)

    if status is not None:
        try:
            await bot.delete_message(chat_id, status.message_id)
        except Exception:  # noqa: BLE001 — статус мог уехать сам
            pass

    champ_caption = mog_tt.champion_text(champion, total=len(items), rounds=rounds, lang=lang)
    champ_card = None
    if champion.get("thumb"):
        try:
            champ_card = await asyncio.to_thread(
                mog_vs.champion_card,
                champion["thumb"],
                slot=champion["slot"],
                score=champion["score"],
                tier=champion["tier"],
                path=mog_tt.path_plain(rounds, champion, lang),
                crown=mog_tt.crown_line(champion, lang),
                lang=lang,
            )
        except Exception:  # noqa: BLE001
            log.exception("champion card failed")
    if champ_card:
        ok = await _tt_safe_send(
            bot,
            chat_id,
            champ_caption,
            parse_mode="HTML",
            photo=BufferedInputFile(champ_card, filename="mog_champion.jpg"),
        )
        if ok:
            return
    try:
        await bot.send_photo(
            chat_id, champion["file_id"], caption=champ_caption, parse_mode="HTML"
        )
    except Exception:  # noqa: BLE001 — фото могли удалить
        log.exception("champion photo failed")
        await _tt_safe_send(bot, chat_id, champ_caption, parse_mode="HTML")

@dp.callback_query(F.data == "tt:reset")
async def on_tt_reset(cb: CallbackQuery, bot: Bot) -> None:
    """Ещё раз: чистим альбом и начинаем сбор заново."""
    from game import i18n as mog_i18n
    from game import tournament as mog_tt

    lang = await _lang_for(cb.from_user)
    st = _tt_get(cb.from_user.id)
    if st:
        for msg_id in st.get("album", []):
            try:
                await bot.delete_message(st["chat_id"], msg_id)
            except Exception:  # noqa: BLE001
                pass
    uid = cb.from_user.id
    _tournaments[uid] = {
        "stage": "collect",
        "photos": [],
        "order": [],
        "picked": None,
        "chat_id": cb.message.chat.id,
        "ts": time.time(),
        "album": [],
        "panel_id": st.get("panel_id") if st else None,
    }
    await cb.answer(mog_i18n.t(lang, "tt_reset_alert"))
    await _tt_panel(
        bot,
        _tournaments[uid],
        mog_tt.collect_text(0, lang),
        mog_tt.collect_keyboard(0, lang),
    )


@dp.callback_query(F.data == "tt:cancel")
async def on_tt_cancel(cb: CallbackQuery, bot: Bot) -> None:
    from game import i18n as mog_i18n

    lang = await _lang_for(cb.from_user)
    st = _tt_get(cb.from_user.id)
    if st:
        for msg_id in st.get("album", []):
            try:
                await bot.delete_message(st["chat_id"], msg_id)
            except Exception:  # noqa: BLE001
                pass
    _tournaments.pop(cb.from_user.id, None)
    await cb.answer(mog_i18n.t(lang, "cancelled"))
    try:
        await cb.message.edit_text(mog_i18n.t(lang, "tournament_closed"))
    except Exception:  # noqa: BLE001
        pass

# ---------------------------------------------------------------- Stars (оплата)
@dp.message(Command("buy"))
async def cmd_buy(msg: Message) -> None:
    """Магазин: список товаров за Telegram Stars (RU/EN/ZH)."""
    from game import config as mog_config
    from game import i18n as mog_i18n
    from game import nye as mog_nye

    lang = await _lang_for(msg.from_user)
    active_nye = mog_nye.is_active()
    is_owner = msg.from_user.id in _owner_ids()
    items = [
        (key, p)
        for key, p in mog_config.STARS_CATALOG.items()
        if (not p.get("nye_only") or active_nye)
        and (not p.get("test_only") or is_owner)
    ]
    items.sort(
        key=lambda kv: 0 if kv[1].get("test_only") else (1 if kv[1].get("nye_only") else 2)
    )
    rows = [
        [
            InlineKeyboardButton(
                text=f"{mog_i18n.product_title(lang, key, p['title'])} — {p['stars']} ⭐",
                callback_data=f"buy:{key}",
            )
        ]
        for key, p in items
    ]
    if active_nye:
        head = mog_i18n.t(lang, "buy_head_nye", year=mog_nye.year())
    else:
        head = mog_i18n.t(lang, "buy_head_default")
    await msg.answer(
        head, reply_markup=InlineKeyboardMarkup(inline_keyboard=rows), parse_mode="HTML"
    )

@dp.callback_query(F.data.startswith("buy:"))
async def on_buy(cb: CallbackQuery, bot: Bot) -> None:
    from game import i18n as mog_i18n
    from game import payments

    lang = await _lang_for(cb.from_user)
    key = (cb.data or "").split(":", 1)[-1]
    try:
        await payments.send_invoice(bot, cb.message.chat.id, key, cb.from_user.id)
        await cb.answer(mog_i18n.t(lang, "cards_sent"))
    except Exception as exc:  # noqa: BLE001
        log.exception("send_invoice failed")
        await cb.answer(PUBLIC_ERROR, show_alert=True)


# ------------------------------------------------------- платный реролл (15 ⭐)
@dp.callback_query(F.data == "reroll")
async def on_reroll(cb: CallbackQuery, bot: Bot) -> None:
    """Кнопка под карточкой: платный реролл ТОГО ЖЕ фото (байты из памяти)."""
    from game import db as mog_db
    from game import i18n as mog_i18n
    from game import payments

    lang = await _lang_for(cb.from_user)
    if _pending_photo(cb.from_user.id) is None:
        await cb.answer(mog_i18n.t(lang, "reroll_expired"), show_alert=True)
        return
    if cb.from_user.id in _owner_ids():
        await cb.answer(mog_i18n.t(lang, "reroll_owner_free"))
        await _do_reroll(cb.message, cb.from_user.id)
        return
    if await mog_db.spend_credit(cb.from_user.id, "reroll"):
        await cb.answer(mog_i18n.t(lang, "reroll_free"))
        await _do_reroll(cb.message, cb.from_user.id)
        return
    try:
        await payments.send_invoice(bot, cb.message.chat.id, "reroll", cb.from_user.id)
        await cb.answer(mog_i18n.t(lang, "reroll_invoice_sent"))
    except Exception:  # noqa: BLE001
        log.exception("reroll invoice failed")
        await cb.answer(PUBLIC_ERROR, show_alert=True)

async def _do_reroll(msg: Message, user_id: int) -> None:
    """После оплаты: детерминированный «перекид» того же фото + запись в БД."""
    from game import db as mog_db
    from game import i18n as mog_i18n
    from game import nye as mog_nye
    from game import rolls as mog_rolls

    lang = await _lang_for(user_id)
    data = _pending_photo(user_id)
    if not data:
        try:
            await mog_db.add_credit(user_id, "reroll", 1)
        except Exception:  # noqa: BLE001
            log.exception("reroll credit refund failed")
        await msg.answer(mog_i18n.t(lang, "reroll_refund"), parse_mode="HTML")
        return
    raw = data[0]
    phash = mog_rolls.photo_hash(raw)
    try:
        spins, last = await mog_db.photo_roll_state(user_id, phash)
    except Exception:  # noqa: BLE001 — история не должна отменять оплаченный реролл
        log.exception("reroll state failed")
        spins, last = 0, None
    prev = float(last) if last is not None else round(mog_rolls.base_score(raw), 4)
    r = mog_rolls.roll(raw, spin=max(1, spins))
    score, tier = r["score"], r["tier"]
    try:
        _chat_id = int(getattr(getattr(msg, "chat", None), "id", 0) or 0)
        await mog_db.add_roll(user_id, r, _chat_id)
    except Exception:  # noqa: BLE001 — карточку всё равно отдаём
        log.exception("reroll persist failed")
    arrow = "📈" if score > prev else ("📉" if score < prev else "➡️")
    extra = ""
    if r.get("roast") and lang == "ru":
        extra += f"\n💬 {_esc(str(r['roast']))}"
    try:
        if mog_nye.is_active():
            extra += "\n🎄 " + _esc(mog_nye.prediction_for(tier, score, lang))
    except Exception:  # noqa: BLE001 — сезонная строка необязательна
        pass
    mog_label = mog_i18n.t(lang, "mog_label")
    try:
        card = await asyncio.to_thread(_mog_stamp, raw, score, tier, None, lang)
        await msg.answer_photo(
            BufferedInputFile(card, filename="mog_card.jpg"),
            caption=(
                f"🎲 <b>{mog_label} {_fmt(score)} · {tier}</b>\n"
                + mog_i18n.t(lang, "reroll_line", prev=_fmt(prev), score=_fmt(score), arrow=arrow)
                + extra
            ),
            parse_mode="HTML",
            reply_markup=await _card_keyboard_for(user_id),
        )
    except Exception:  # noqa: BLE001
        log.exception("reroll card failed")
        await msg.answer(mog_i18n.t(lang, "reroll_fallback", prev=_fmt(prev), score=_fmt(score), tier=tier))

    # 🧠 Обновляем не только цифры, но и описание: новый вердикт под новый балл/тир.
    metrics_text = data[1] if len(data) > 1 else ""
    status_msg = None
    try:
        status_msg = await msg.answer(mog_i18n.t(lang, "reroll_wait"))
    except Exception:  # noqa: BLE001
        status_msg = None
    new_text = ""
    try:
        ctx = mog_i18n.t(lang, "reroll_vlm_context", score=_fmt(score), tier=tier, prev=_fmt(prev))
        async with _VLM_SEM:
            new_text, _face = await asyncio.to_thread(
                analyze_simple, raw, metrics_text, ctx, lang
            )
    except Exception:  # noqa: BLE001 — реролл уже оплачен, карточка уже ушла
        log.exception("reroll vlm text failed")
        new_text = ""
    finally:
        if status_msg is not None:
            try:
                await status_msg.delete()
            except Exception:  # noqa: BLE001
                pass
    if new_text:
        try:
            await msg.answer(
                new_text + "\n\n" + mog_i18n.t(lang, "reroll_new_verdict_tail", score=_fmt(score), tier=tier),
                parse_mode="HTML",
                reply_markup=await _card_keyboard_for(user_id),
            )
        except Exception:  # noqa: BLE001
            log.exception("reroll text send failed")

# ------------------------------------------------------- ванити-Студия (35 ⭐)
@dp.callback_query(F.data == "studio")
async def on_studio(cb: CallbackQuery, bot: Bot) -> None:
    """Кнопка под карточкой: платная ванити-ретушь ТОГО ЖЕ фото (байты из памяти)."""
    from game import db as mog_db
    from game import i18n as mog_i18n
    from game import payments

    lang = await _lang_for(cb.from_user)
    if _pending_photo(cb.from_user.id) is None:
        await cb.answer(mog_i18n.t(lang, "studio_expired"), show_alert=True)
        return
    if cb.from_user.id in _owner_ids():
        await cb.answer(mog_i18n.t(lang, "studio_owner_free"))
        await _do_studio(cb.message, cb.from_user.id)
        return
    if await mog_db.spend_credit(cb.from_user.id, "studio"):
        await cb.answer(mog_i18n.t(lang, "studio_free"))
        await _do_studio(cb.message, cb.from_user.id)
        return
    try:
        await payments.send_invoice(bot, cb.message.chat.id, "studio", cb.from_user.id)
        await cb.answer(mog_i18n.t(lang, "studio_invoice_sent"))
    except Exception:  # noqa: BLE001
        log.exception("studio invoice failed")
        await cb.answer(PUBLIC_ERROR, show_alert=True)

async def _do_studio(msg: Message, user_id: int) -> None:
    """После оплаты: отдать отретушированную карточку (балл не меняется)."""
    from game import i18n as mog_i18n

    lang = await _lang_for(user_id)
    data = _pending_photo(user_id)
    if not data:
        from game import db as mog_db

        try:
            await mog_db.add_credit(user_id, "studio", 1)
        except Exception:  # noqa: BLE001
            log.exception("studio credit refund failed")
        await msg.answer(mog_i18n.t(lang, "studio_refund"), parse_mode="HTML")
        return
    raw = data[0]
    score, tier = _mog_score_tier(raw)
    try:
        card = await asyncio.to_thread(_studio_photo, raw, score, tier, lang)
        await msg.answer_photo(
            BufferedInputFile(card, filename="mog_studio.jpg"),
            caption=mog_i18n.t(lang, "studio_caption", score=_fmt(score), tier=tier),
            parse_mode="HTML",
            reply_markup=await _card_keyboard_for(user_id),
        )
    except Exception:  # noqa: BLE001
        log.exception("studio card failed")
        await msg.answer(mog_i18n.t(lang, "studio_err"))

# ------------------------------------------------------- подарки (🎁, 15/35 ⭐)
_GIFT_LABEL = {"reroll": "🔄 Реролл", "studio": "🎨 Студия"}


def _gift_label(kind: str, lang: str) -> str:
    from game import i18n as mog_i18n

    key = "gift_label_reroll" if kind == "reroll" else "gift_label_studio"
    return mog_i18n.t(lang, key) if kind in _GIFT_LABEL else kind


@dp.callback_query(F.data == "gift")
async def on_gift(cb: CallbackQuery) -> None:
    """Меню подарков: что подарить другу."""
    from game import i18n as mog_i18n

    lang = await _lang_for(cb.from_user)
    rows = [
        [InlineKeyboardButton(text=mog_i18n.t(lang, "gift_reroll_btn"), callback_data="gift_buy:reroll")],
        [InlineKeyboardButton(text=mog_i18n.t(lang, "gift_studio_btn"), callback_data="gift_buy:studio")],
    ]
    await cb.message.answer(
        mog_i18n.t(lang, "gift_title") + "\n" + mog_i18n.t(lang, "gift_body"),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        parse_mode="HTML",
    )
    await cb.answer()


@dp.callback_query(F.data.startswith("gift_buy:"))
async def on_gift_buy(cb: CallbackQuery, bot: Bot) -> None:
    from game import i18n as mog_i18n
    from game import payments

    lang = await _lang_for(cb.from_user)
    kind = (cb.data or "").split(":", 1)[-1]
    if kind not in _GIFT_LABEL:
        await cb.answer(mog_i18n.t(lang, "gift_bad"), show_alert=True)
        return
    try:
        await payments.send_invoice(bot, cb.message.chat.id, f"gift_{kind}", cb.from_user.id)
        await cb.answer(mog_i18n.t(lang, "gift_invoice_sent"))
    except Exception:  # noqa: BLE001
        log.exception("gift invoice failed")
        await cb.answer(PUBLIC_ERROR, show_alert=True)


@dp.callback_query(F.data.startswith("gift_claim:"))
async def on_gift_claim(cb: CallbackQuery) -> None:
    from game import db as mog_db
    from game import i18n as mog_i18n

    lang = await _lang_for(cb.from_user)
    token = (cb.data or "").split(":", 1)[-1]
    ok, kind, reason = await mog_db.claim_gift_token(token, cb.from_user.id)
    if not ok:
        note = {
            "used": mog_i18n.t(lang, "gift_used"),
            "not_found": mog_i18n.t(lang, "gift_not_found"),
        }.get(reason, mog_i18n.t(lang, "gift_claim_fail"))
        await cb.answer(note, show_alert=True)
        return
    label = _gift_label(kind, lang)
    await cb.message.answer(
        mog_i18n.t(lang, "gift_claimed", label=label),
        parse_mode="HTML",
    )
    await cb.answer(mog_i18n.t(lang, "gift_claimed_btn"))


async def _send_gift(msg: Message, product: dict) -> None:
    """Выдаёт пересылаемую карточку-подарок с кнопкой «Забрать»."""
    from game import i18n as mog_i18n

    lang = await _lang_for(msg.from_user)
    kind = product.get("gift_kind") or product.get("gift") or ""
    token = product.get("gift_token") or ""
    label = _gift_label(kind, lang)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=mog_i18n.t(lang, "gift_claim_btn"), callback_data=f"gift_claim:{token}")]
        ]
    )
    await msg.answer(
        mog_i18n.t(lang, "gift_send_card", label=label),
        reply_markup=kb,
        parse_mode="HTML",
    )

@dp.pre_checkout_query()
async def on_pre_checkout(q: PreCheckoutQuery, bot: Bot) -> None:
    from game import payments

    lang = await _lang_for(getattr(q, "from_user", None) or 0)
    ok, err = payments.validate_payload(q.invoice_payload, lang)
    await bot.answer_pre_checkout_query(q.id, ok=ok, error_message=err)


async def _paid_backup_ping() -> None:
    """Снапшот в KV уже ПОСЛЕ записи товара (ролл/студия/кредиты) — не теряем хвост оплаты."""
    try:
        from game import backup as _mog_backup

        _mog_backup.request_snapshot("paid")
    except Exception:  # noqa: BLE001 — бэкап не должен ломать выдачу товара
        log.exception("paid backup ping failed")


@dp.message(F.successful_payment)
async def on_paid(msg: Message, bot: Bot) -> None:
    from game import i18n as mog_i18n
    from game import payments

    sp = msg.successful_payment
    product = await payments.grant(sp.invoice_payload)
    product_key, paid_uid, _extras = payments.parse_payload(sp.invoice_payload)
    if product and product.get("duplicate"):
        # Повторная доставка того же платежа: молчим, второй раз не начисляем.
        log.info("duplicate successful_payment: %s", sp.invoice_payload)
        return

    lang = await _lang_for(msg.from_user)
    try:
        import json as _json

        from game import db as _mog_db

        await _mog_db.log_event(
            msg.from_user.id,
            "paid",
            _json.dumps({"product": product_key or "", "stars": int(sp.total_amount or 0)}),
        )
    except Exception:  # noqa: BLE001 — аналитика не должна ломать выдачу
        log.exception("paid event failed")
    if product_key == "reroll" and paid_uid:
        await _do_reroll(msg, paid_uid)
        await _paid_backup_ping()
        return
    if product_key == "studio" and paid_uid:
        await _do_studio(msg, paid_uid)
        await _paid_backup_ping()
        return
    if product and product.get("gift_token"):
        await _send_gift(msg, product)
        await _paid_backup_ping()
        return
    if product:
        title = mog_i18n.product_title(lang, product_key or "", product["title"])
        await msg.answer(
            mog_i18n.t(
                lang,
                "paid_ok",
                title=_esc(title),
                stars=sp.total_amount,
                text=payments.grant_text(product, lang),
            ),
            parse_mode="HTML",
        )
    else:
        await msg.answer(
            mog_i18n.t(
                lang,
                "paid_unknown",
                stars=sp.total_amount,
                payload=sp.invoice_payload,
            ),
            parse_mode="HTML",
        )
    await _paid_backup_ping()

# Добивки после оценки: ровно два предложения, потом дисклеймер.
# Только самоирония игры: без оскорблений по защищённым признакам и без темы самоповреждения.
_MOG_PUNCHLINES = (
    "Счёт зафиксирован нотариусом выдуманных наук. Апелляции принимаются только звёздами.",
    "Эксперты разошлись во мнениях, но сошлись в баре. Твой балл уже обсуждают без тебя.",
    "Замеры проведены линейкой, купленной на сдачу. Погрешность спишем на харизму.",
    "Результат заверен печатью «примерно». Кидай второе фото и держи стрик, а не жди до завтра.",
    "Алгоритм трижды перепроверил и один раз присвистнул. Дальше — только легенда.",
    "Протокол подписан, свидетели подкуплены комплиментами. Балл обжалованию не подлежит.",
    "Коллегия псевдоучёных голосовала дважды: второй раз — чтобы поржать. Вердикт устоял.",
    "Лаборатория подтверждает: лицо настоящее, цифры выдуманные. Наука бессильна.",
)


def _mog_score_tier(photo_bytes: bytes) -> tuple[float, str]:
    """Детерминированные МОГ-балл и тир из фото."""
    from game import rolls as mog_rolls

    score = round(mog_rolls.base_score(photo_bytes), 4)
    return score, mog_rolls.tier_for(score)


def _mog_tag(
    photo_bytes: bytes,
    score: float | None = None,
    tier: str | None = None,
    lang: str = "ru",
) -> str:
    """МОГ-балл + смешная добивка + дисклеймер (RU/EN/ZH)."""
    import hashlib

    from game import i18n as mog_i18n

    if score is None or tier is None:
        score, tier = _mog_score_tier(photo_bytes)
    if lang == "ru":
        punch = _MOG_PUNCHLINES[
            int(hashlib.sha256(photo_bytes).hexdigest(), 16) % len(_MOG_PUNCHLINES)
        ]
    else:
        idx = int(hashlib.sha256(photo_bytes).hexdigest(), 16) % 8
        punch = mog_i18n.punchline(lang, idx)
    label = mog_i18n.t(lang, "mog_label")
    return (
        f"\n\n🎲 <b>{label}: {_fmt(score)} · {tier}</b>\n{punch}\n"
        f"<i>{mog_i18n.disclaimer(lang)}</i>"
    )


# ───────────────────────── СКАН «СЛАБЫЕ МЕСТА» ─────────────────────────
# Тонкий контур (1–3 px) по зонам лица: красным — слабые, синим — сильные.
# Фото не портим: только линия, без заливки и свечения.
# Позиции зон берём из FaceMesh; если биометрии нет — падаем на доли кадра.

SPOT_REGIONS: list[tuple[str, str]] = [
    ("groom", "лоб/груминг"),
    ("eyes", "глаза"),
    ("harmony", "центр/гармония"),
    ("cheeks", "скулы"),
    ("jaw", "челюсть"),
    ("aura", "аура (общий контур)"),
]

# ключевые точки FaceMesh (индексы), из них собираем боксы зон
_SPOT_IDX = {
    "eye_r_out": 33, "eye_r_in": 133, "eye_l_in": 362, "eye_l_out": 263,
    "zygo_r": 234, "zygo_l": 454,
    "gonion_r": 58, "gonion_l": 288,
    "chin": 152, "forehead_top": 10, "brow": 151,
    "temple_r": 127, "temple_l": 356,
    "nasion": 168, "nose_tip": 1, "subnasale": 2,
    "mouth_r": 78, "mouth_l": 308, "upper_lip": 13,
}


# Тонкий контур зоны: 1–3 px, без glow и «корон» — фото не портим.
# Толщина настраивается из .env: MOG_SPOT_LINE=1..3 (по умолчанию 2).
SPOT_LINE_WIDTH = max(1, min(3, int(os.getenv("MOG_SPOT_LINE", "2"))))


def _neon_color(score: int) -> tuple[int, int, int]:
    """Цвет зоны в бирюзовой шкале: слабое гаснет, сильное светится."""
    if score < 40:
        return pal.WEAK      # просадка — глухой тил
    if score >= 60:
        return pal.STRONG    # козырь — мята
    return pal.ACCENT        # нейтрально (в скане не обводим)


def _draw_neon(d, box, color) -> None:
    """Тонкий контур зоны (1–3 px) — только линия, без заливки и свечения."""
    x1, y1, x2, y2 = (int(v) for v in box)
    if x2 <= x1 or y2 <= y1:
        return
    d.rectangle([x1, y1, x2, y2], outline=color + (235,), width=SPOT_LINE_WIDTH)


def _box_from_points(pts, idxs, w, h, pad_x=0.0, pad_y=0.0):
    xs, ys = [], []
    for name in idxs:
        i = _SPOT_IDX[name]
        if i in pts:
            xs.append(pts[i][0])
            ys.append(pts[i][1])
    if not xs:
        return None
    x1, x2 = min(xs), max(xs)
    y1, y2 = min(ys), max(ys)
    px, py = (x2 - x1) * pad_x, (y2 - y1) * pad_y
    return [max(0, x1 - px), max(0, y1 - py), min(w, x2 + px), min(h, y2 + py)]


def _region_boxes(pts, w: int, h: int) -> dict:
    return {
        "eyes": _box_from_points(pts, ["eye_r_out", "eye_r_in", "eye_l_in", "eye_l_out"], w, h, 0.10, 1.1),
        "cheeks": _box_from_points(pts, ["zygo_r", "zygo_l", "upper_lip"], w, h, 0.05, 0.08),
        "jaw": _box_from_points(pts, ["gonion_r", "gonion_l", "chin", "upper_lip"], w, h, 0.04, 0.03),
        "groom": _box_from_points(pts, ["temple_r", "temple_l", "forehead_top", "brow"], w, h, 0.03, 0.08),
        "harmony": _box_from_points(pts, ["nasion", "nose_tip", "subnasale"], w, h, 0.35, 0.14),
        "aura": _box_from_points(pts, ["forehead_top", "chin", "zygo_r", "zygo_l"], w, h, 0.06, 0.05),
    }


def _fallback_boxes(w: int, h: int) -> dict:
    def bx(fx1, fy1, fx2, fy2):
        return [fx1 * w, fy1 * h, fx2 * w, fy2 * h]

    return {
        "groom": bx(0.22, 0.05, 0.78, 0.24),
        "eyes": bx(0.22, 0.34, 0.78, 0.50),
        "harmony": bx(0.38, 0.38, 0.62, 0.62),
        "cheeks": bx(0.18, 0.46, 0.82, 0.64),
        "jaw": bx(0.24, 0.62, 0.76, 0.86),
        "aura": bx(0.15, 0.07, 0.85, 0.89),
    }


def _landmarks_px(image_bytes: bytes):
    """Возвращает (pts{idx:(x,y)}, rgb_ndarray, w, h) или (None, rgb, w, h)."""
    arr = np.frombuffer(image_bytes, np.uint8)
    bgr = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if bgr is None:
        return None, None, None, None
    hh, ww = bgr.shape[:2]
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    if not BIOMETRY_AVAILABLE:
        return None, rgb, ww, hh
    res = _get_landmarker().detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
    if not res.face_landmarks:
        return None, rgb, ww, hh
    pts = {i: (p.x * ww, p.y * hh) for i, p in enumerate(res.face_landmarks[0])}
    return pts, rgb, ww, hh


def annotate_weakspots(image_bytes: bytes, stats: dict) -> tuple[bytes, list]:
    """Неон-киберпанк аннотация зон лица. Возвращает (jpeg_bytes, items)."""
    from PIL import Image, ImageDraw, ImageFilter

    pts, rgb, w, h = _landmarks_px(image_bytes)
    img = Image.fromarray(rgb) if rgb is not None else Image.open(io.BytesIO(image_bytes)).convert("RGB")
    w, h = img.size
    boxes = _region_boxes(pts, w, h) if pts else _fallback_boxes(w, h)

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    items = []
    for key, label in SPOT_REGIONS:
        box = boxes.get(key)
        if not box:
            continue
        score = int(stats.get(key, 50))
        if 40 <= score < 60:
            continue  # нейтральные зоны не обводим — только слабые/сильные
        color = _neon_color(score)
        _draw_neon(d, box, color)
        items.append((key, label, score, color))

    base = img.convert("RGBA")
    out = Image.alpha_composite(base, overlay)
    if out.width > 1080:
        ratio = 1080 / out.width
        out = out.resize((1080, int(out.height * ratio)))
    buf = io.BytesIO()
    out.convert("RGB").save(buf, "JPEG", quality=88)
    return buf.getvalue(), items


def spots_caption(items: list, lang: str = "ru") -> str:
    from game import i18n as mog_i18n

    def _lab(key: str, default: str) -> str:
        k = f"spot_{key}"
        val = mog_i18n.t(lang, k)
        return default if val == k else val

    weak = [
        f"{_lab(_k, lab)} {sc}" for _k, lab, sc, _c in items if sc < 40
    ]
    good = [
        f"{_lab(_k, lab)} {sc}" for _k, lab, sc, _c in items if sc >= 60
    ]
    none = mog_i18n.t(lang, "spots_none")
    lines = [
        mog_i18n.t(lang, "spots_title"),
        "",
        mog_i18n.t(lang, "spots_weak", list=", ".join(weak) if weak else none),
        mog_i18n.t(lang, "spots_strong", list=", ".join(good) if good else none),
        "",
        f"<i>{mog_i18n.disclaimer(lang)}</i>",
    ]
    return "\n".join(lines)


# ───────────────────────── ПЕЧАТЬ «МОГ» НА ФОТО ─────────────────────────
# Возвращает то же фото с неон-штампом «МОГ <балл> · тир» в углу — для репоста.


def _load_font(size: int, lang: str = "ru"):
    """Кириллический/китайский шрифт: сперва наш в репо, потом системные, потом дефолт."""
    from PIL import ImageFont

    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(here, "assets", "fonts", "DejaVuSans-Bold.ttf"),
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
    ]
    if lang == "zh":
        candidates.insert(0, os.path.join(here, "assets", "fonts", "ZCOOLKuaiLe-Regular.ttf"))
    for path in candidates:
        try:
            return ImageFont.truetype(path, size)
        except Exception:  # noqa: BLE001
            continue
    try:
        return ImageFont.load_default(size)
    except Exception:  # noqa: BLE001
        return ImageFont.load_default()

def _studio_photo(photo_bytes: bytes, score: float, tier: str, lang: str = "ru") -> bytes:
    """Ванити-ретушь карточки: сглаживание + прохладный тон + бирюзовая рамка
    + бейдж «MOG STUDIO». Балл/тир НЕ меняются — это чистая косметика."""
    import io

    from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

    base = Image.open(io.BytesIO(_mog_stamp(photo_bytes, score, tier, lang=lang))).convert("RGB")
    # мягкое «ретушное» сглаживание (blend с блюром ≈ лёгкое билатеральное)
    smooth = base.filter(ImageFilter.GaussianBlur(1.2))
    img = Image.blend(base, smooth, 0.35)
    img = ImageEnhance.Color(img).enhance(1.08)
    img = ImageEnhance.Contrast(img).enhance(1.06)
    img = ImageEnhance.Brightness(img).enhance(1.03)

    w, h = img.size
    draw = ImageDraw.Draw(img)
    edge, edge_light = pal.ACCENT, pal.MINT
    frame = max(8, int(min(w, h) * 0.02))
    draw.rectangle([0, 0, w - 1, h - 1], outline=edge, width=frame)
    draw.rectangle(
        [frame, frame, w - 1 - frame, h - 1 - frame],
        outline=edge_light,
        width=max(2, frame // 3),
    )

    f = _load_font(max(16, int(w * 0.045)), lang)
    label = "★ MOG STUDIO ★"
    try:
        tb = draw.textbbox((0, 0), label, font=f)
        tw, th = tb[2] - tb[0], tb[3] - tb[1]
    except Exception:  # noqa: BLE001
        tw, th = len(label) * 12, 22
    pad = max(8, int(w * 0.012))
    x0 = frame + pad
    y0 = h - frame - th - pad * 3
    draw.rectangle([x0, y0, x0 + tw + pad * 2, y0 + th + pad * 2], fill=pal.TEAL_0)
    draw.text((x0 + pad, y0 + pad), label, font=f, fill=edge_light)

    out = io.BytesIO()
    img.save(out, format="JPEG", quality=90)
    return out.getvalue()


def _arena_board_image(players: list[dict], lang: str = "ru") -> bytes | None:
    """Неоновое табло арены: ранкинг по score (JPEG bytes | None)."""
    if not players:
        return None
    import io

    from PIL import Image, ImageDraw

    ranked = sorted(players, key=lambda p: p["score"], reverse=True)
    W = 1000
    top_pad, row_h, bot_pad = 132, 66, 36
    H = top_pad + row_h * len(ranked) + bot_pad
    img = Image.new("RGB", (W, H), pal.TEAL_0)
    draw = ImageDraw.Draw(img)

    for x in range(0, W, 40):
        draw.line([(x, 0), (x, H)], fill=pal.TEAL_1, width=1)
    for y in range(0, H, 40):
        draw.line([(0, y), (W, y)], fill=pal.TEAL_1, width=1)

    neon = [pal.MINT, pal.ACCENT, pal.WEAK]
    gold = pal.MINT

    f_title = _load_font(46, lang)
    f_rank = _load_font(34, lang)
    f_name = _load_font(30, lang)
    f_score = _load_font(34, lang)
    f_tier = _load_font(20, lang)

    draw.text((40, 30), "MOG ARENA", font=f_title, fill=pal.INK)
    sub = {
        "en": "final ranking",
        "zh": "最终排名",
    }.get(lang, "itogovoe tablo / final ranking")
    draw.text((44, 90), sub, font=f_tier, fill=pal.MUTED)

    maxs = max((p["score"] for p in ranked), default=1.0) or 1.0
    for i, p in enumerate(ranked):
        y = top_pad + i * row_h
        col = gold if i == 0 else neon[i % len(neon)]
        draw.rectangle([40, y, 86, y + 46], fill=col)
        rk = "★" if i == 0 else str(i + 1)
        try:
            rb = draw.textbbox((0, 0), rk, font=f_rank)
            draw.text(
                (40 + 23 - (rb[2] - rb[0]) / 2, y + 23 - (rb[3] - rb[1]) / 2 - rb[1]),
                rk,
                font=f_rank,
                fill=pal.TEAL_0,
            )
        except Exception:  # noqa: BLE001
            draw.text((48, y + 6), rk, font=f_rank, fill=pal.TEAL_0)

        name = (p.get("name") or "?")[:22]
        draw.text((110, y + 2), name, font=f_name, fill=pal.INK)
        draw.text((110, y + 36), str(p.get("tier") or ""), font=f_tier, fill=pal.MUTED)

        sc = f"{_fmt(p['score'])}"
        try:
            sw = draw.textbbox((0, 0), sc, font=f_score)[2]
        except Exception:  # noqa: BLE001
            sw = len(sc) * 20
        draw.text((W - 40 - sw, y + 6), sc, font=f_score, fill=col)

        bar_x0, bar_x1, bar_y = 110, W - 60, y + 58
        frac = max(0.0, min(1.0, p["score"] / maxs))
        draw.rectangle([bar_x0, bar_y, bar_x1, bar_y + 4], fill=pal.TEAL_2)
        draw.rectangle(
            [bar_x0, bar_y, bar_x0 + int((bar_x1 - bar_x0) * frac), bar_y + 4], fill=col
        )

    out = io.BytesIO()
    img.save(out, format="JPEG", quality=90)
    return out.getvalue()


async def _send_mog_card(
    msg: Message, raw: bytes, score: float, tier: str, battle: dict | None = None
) -> bool:
    """Шлёт фото с печатью «МОГ» (+ табло боя) на языке пользователя."""
    from html import escape as _h

    from game import i18n as mog_i18n

    lang = await _lang_for(msg.from_user)
    mog_label = mog_i18n.t(lang, "mog_label")
    if battle:
        you, foe = battle["you_score"], battle["foe_score"]
        gap = abs(you - foe)
        if battle.get("draw"):
            head = mog_i18n.t(lang, "battle_draw", you=_fmt(you), foe=_fmt(foe))
        elif battle.get("you_won"):
            head = mog_i18n.t(
                lang,
                "battle_win",
                foe=_h(battle["foe_name"]),
                you=_fmt(you),
                foe_score=_fmt(foe),
                gap=_fmt(gap),
            )
        else:
            head = mog_i18n.t(
                lang,
                "battle_lose",
                foe=_h(battle["foe_name"]),
                you=_fmt(you),
                foe_score=_fmt(foe),
                gap=_fmt(gap),
            )
        caption = (
            f"{head}\n🎲 {mog_label} {_fmt(score)} · {tier}\n"
            + mog_i18n.t(lang, "battle_tail")
        )
    else:
        caption = (
            f"🎲 <b>{mog_label} {_fmt(score)} · {tier}</b>\n"
            + mog_i18n.t(lang, "card_send_friend")
        )
    card: bytes | None = None
    try:
        card = await asyncio.to_thread(_mog_stamp, raw, score, tier, battle, lang)
    except Exception:  # noqa: BLE001 — без PIL печать недоступна, но фото отправим
        log.exception("stamp failed — отправляю фото без печати")
    try:
        await msg.answer_photo(
            BufferedInputFile(card or raw, filename="mog_card.jpg"),
            caption=caption,
            parse_mode="HTML",
        )
        return card is not None
    except Exception:  # noqa: BLE001 — крайний случай: картинка не ушла вовсе
        log.exception("answer_photo failed")
        await msg.answer(caption, parse_mode="HTML")
        return False

# ───────────────────────── карточка для сторис (1080×1920) ─────────────────
# Кэш собранных карточек: кнопка «📥 Файлом» отдаёт тот же байт-в-байт файл без
# повторного рендера. 15 минут и максимум 40 штук — иначе это утечка RAM.
_story_cache: dict[str, tuple[float, bytes]] = {}
_STORY_TTL = 15 * 60
_STORY_MAX = 40


def _story_keep(card: bytes) -> str:
    token = secrets.token_urlsafe(8)
    now = time.time()
    for old in [k for k, (ts, _b) in _story_cache.items() if now - ts > _STORY_TTL]:
        _story_cache.pop(old, None)
    while len(_story_cache) >= _STORY_MAX:
        _story_cache.pop(next(iter(_story_cache)), None)
    _story_cache[token] = (now, card)
    return token


def _streak_line(streak: int, lang: str = "ru") -> str:
    """Строка про серию дней — только когда есть что показать."""
    from game import i18n as mog_i18n

    if streak < 2:
        return ""
    key = "streak_3" if streak >= 3 else "streak_2"
    return mog_i18n.t(lang, key, streak=streak)

async def _send_story_card(msg: Message, user) -> bool:
    """Вертикальная карточка из последнего разбора (язык юзера, RU/EN/ZH)."""
    from game import db as mog_db
    from game import growth as mog_growth
    from game import i18n as mog_i18n
    from game import nye as mog_nye
    from game import share_card as mog_share

    lang = await _lang_for(user)
    data = _pending_photo(user.id)
    try:
        roll = await mog_db.last_roll(user.id)
    except Exception:  # noqa: BLE001 — без БД карточку не из чего собрать
        log.exception("story: last_roll failed")
        roll = None
    if not data or not roll:
        await msg.answer(mog_i18n.t(lang, "story_empty"))
        return False
    score = float(roll["score"])
    tier = str(roll.get("tier") or "")
    if lang == "ru":
        line = _verdict_line(roll.get("roast") or "") or random.choice(_MOG_PUNCHLINES)
    else:
        line = mog_i18n.punchline(lang, int(abs(score) * 1000) + int(roll.get("id") or 0))
    username = getattr(user, "username", "") or ""
    handle = f"@{username}" if username else (
        getattr(user, "first_name", "") or mog_i18n.t(lang, "mog_label")
    )
    bot_name = _BOT_USERNAME or "lookernice_bot"
    ref_url = mog_growth.ref_link(bot_name, user.id, "story")
    link = ref_url.replace("https://", "", 1)
    try:
        card = await asyncio.to_thread(
            mog_share.share_card,
            data[0],
            score=score,
            tier=tier,
            verdict=line,
            handle=handle,
            link=link,
            festive=mog_nye.is_active(),
            year=mog_nye.year(),
            lang=lang,
            footer=mog_i18n.t(lang, "share_footer"),
            festive_label=mog_i18n.t(lang, "festive_label", year=mog_nye.year()),
        )
    except Exception:  # noqa: BLE001 — рендер не должен ронять ответ
        log.exception("story card render failed")
        await msg.answer(mog_i18n.t(lang, "story_error"))
        return False
    token = _story_keep(card)
    share_url = mog_growth.share_url(
        ref_url,
        mog_i18n.t(lang, "story_share_text", score=_fmt(score), tier=tier),
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=mog_i18n.t(lang, "story_btn_forward"), url=share_url)],
            [
                InlineKeyboardButton(
                    text=mog_i18n.t(lang, "story_btn_file"),
                    callback_data=f"card:file:{token}",
                )
            ],
        ]
    )
    story_bonus = False
    try:
        story_bonus = await mog_db.grant_daily_bonus(user.id, "story")
    except Exception:  # noqa: BLE001 — бонус не должен ломать карточку
        log.exception("story bonus failed")
    bonus_line = ("\n" + mog_i18n.t(lang, "story_bonus_line")) if story_bonus else ""
    await msg.answer_photo(
        BufferedInputFile(card, filename="mog_story.jpg"),
        caption=(
            f"🖼 <b>{mog_i18n.t(lang, 'mog_label')} {_fmt(score)} · {tier}</b>\n"
            + mog_i18n.t(lang, "story_caption")
            + bonus_line
        ),
        parse_mode="HTML",
        reply_markup=kb,
    )
    try:
        await mog_db.log_event(user.id, "story_card", tier)
        if story_bonus:
            await mog_db.log_event(user.id, "story_bonus", tier)
    except Exception:  # noqa: BLE001 — аналитика не должна ломать карточку
        log.exception("story event failed")
    return True

@dp.message(Command("card", "сторис"))
async def cmd_card(msg: Message) -> None:
    """Карточка для сторис по последнему разбору."""
    await _send_story_card(msg, msg.from_user)


@dp.callback_query(F.data == "card:make")
async def on_card_make(cb: CallbackQuery) -> None:
    from game import i18n as mog_i18n

    lang = await _lang_for(cb.from_user)
    await cb.answer(mog_i18n.t(lang, "card_make_status"))
    await _send_story_card(cb.message, cb.from_user)


@dp.callback_query(F.data.startswith("card:file:"))
async def on_card_file(cb: CallbackQuery) -> None:
    from game import i18n as mog_i18n

    lang = await _lang_for(cb.from_user)
    token = (cb.data or "").split(":", 2)[-1]
    item = _story_cache.get(token)
    if not item or time.time() - item[0] > _STORY_TTL:
        await cb.answer(mog_i18n.t(lang, "card_expired"), show_alert=True)
        return
    await cb.answer(mog_i18n.t(lang, "card_file_status"))
    await cb.message.answer_document(
        BufferedInputFile(item[1], filename="mog_story.jpg"),
        caption=mog_i18n.t(lang, "card_file_caption"),
    )

async def _resolve_duel_link(msg: Message, bot: Bot, score: float) -> None:
    """Если юзер принял вызов по ссылке — считает бой и разсылает табло обоим.

    Молча выходит, если активного боя нет: обычное фото в личке не должно
    падать из-за отсутствия дуэли.
    """
    if msg.chat.type != "private":
        return
    from game import duel_link as mog_duel
    from game import i18n as mog_i18n

    lang = await _lang_for(msg.from_user)
    try:
        result = await mog_duel.resolve_for(msg.from_user.id, score)
    except Exception:  # noqa: BLE001 — дуэль не должна ронять разбор фото
        log.exception("duel link resolve failed")
        return
    if not result:
        return
    board = mog_duel.result_text(result, lang)
    await msg.answer(board, parse_mode="HTML")
    # Вызывающий в другом чате/личке — пишем ему результат тоже (на его языке).
    try:
        c_lang = await _lang_for(int(result["challenger_id"]))
        c_board = mog_duel.result_text(result, c_lang)
        await bot.send_message(
            int(result["challenger_id"]),
            mog_i18n.t(c_lang, "duel_done_head") + "\n\n" + c_board,
            parse_mode="HTML",
        )
    except Exception:  # noqa: BLE001 — заблокировал бот
        log.warning("не смог прислать табло вызывающему", exc_info=True)

_CARD_MAX_SIDE = 1440  # канон рендера: больше Telegram всё равно сжимает


def _load_card_image(photo_bytes: bytes):
    """Фото → RGB в каноне: EXIF-поворот применён, длинная сторона ≤ 1440.

    EXIF-поворот обязателен: iPhone пишет портрет «лежачим» + метку orientation,
    и без transpose карточка приезжала боком. Канон по размеру нужен, чтобы
    одинаковое фото в 600px и в 4000px давало один и тот же макет (и не жрало
    память на free tier: 12 МП в RGBA — это ~100 МБ на рендер).
    """
    from PIL import Image, ImageOps

    img = Image.open(io.BytesIO(photo_bytes))
    img = ImageOps.exif_transpose(img)
    img = img.convert("RGB")
    if max(img.size) > _CARD_MAX_SIDE:
        r = _CARD_MAX_SIDE / max(img.size)
        img = img.resize(
            (max(1, round(img.width * r)), max(1, round(img.height * r))),
            Image.LANCZOS,
        )
    return img


def _ellipsize(text: str, font, max_w: int, probe) -> str:
    """Обрезает текст по ФАКТИЧЕСКОЙ ширине шрифта, а не по числу символов.

    Обрезка «[:14]» давала разные ширины: «ШШШШШШ» влезает, «WWWWWWWW» нет —
    и правый ник наезжал на «VS» или уезжал за кадр.
    """
    text = text or ""
    if max_w <= 0:
        return ""
    try:
        if probe.textlength(text, font=font) <= max_w:
            return text
    except Exception:  # noqa: BLE001 — старый Pillow без textlength
        return text[: max(1, int(max_w / 10))]
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        try:
            fits = probe.textlength(text[:mid].rstrip() + "…", font=font) <= max_w
        except Exception:  # noqa: BLE001
            fits = False
        if fits:
            lo = mid
        else:
            hi = mid - 1
    return (text[:lo].rstrip() + "…") if lo else "…"


def _battle_bar(W: int, H: int, battle: dict, lang: str = "ru"):
    """Нижняя полоса-табло: ИМЯ 7.2041 / VS / ИМЯ 6.1012 + вердикт.

    Геометрия — от короткой стороны кадра и от реально измеренной ширины текста,
    без абсолютных «max(20, …)»: на миниатюре 200×200 старый код давал табло в
    59% высоты и шрифт в 10% ширины, на панораме — текст выше самой полосы.
    Без emoji: DejaVu их не рисует, вышли бы квадраты.
    """
    from PIL import Image, ImageDraw

    draw_flag = bool(battle.get("draw"))
    won = bool(battle.get("you_won"))
    accent = pal.MINT if won else (pal.MUTED if draw_flag else pal.DIM)

    you_s = f'{_fmt(battle["you_score"])}'
    foe_s = f'{_fmt(battle["foe_score"])}'
    margin = abs(battle["you_score"] - battle["foe_score"])
    _verdict_words = {
        "ru": ("НИЧЬЯ", "ПОБЕДА", "ПРОИГРЫШ"),
        "en": ("DRAW", "WIN", "LOSS"),
        "zh": ("平局", "胜", "负"),
    }
    v_draw, v_win, v_lose = _verdict_words.get(lang, _verdict_words["ru"])
    if draw_flag:
        verdict = v_draw
    elif won:
        verdict = f"{v_win}  +{_fmt(margin)}"
    else:
        verdict = f"{v_lose}  -{_fmt(margin)}"

    unit = min(W, H)
    probe = ImageDraw.Draw(Image.new("RGB", (8, 8)))

    def w_of(txt: str, font) -> int:
        try:
            b = probe.textbbox((0, 0), txt, font=font)
            return b[2] - b[0]
        except Exception:  # noqa: BLE001
            return len(txt) * 10

    def h_of(txt: str, font) -> int:
        try:
            b = probe.textbbox((0, 0), txt, font=font)
            return b[3] - b[1]
        except Exception:  # noqa: BLE001
            return 10

    vs = "VS"
    pad = max(4, int(unit * 0.030))
    # Правый/левый блок не должны доставать до центрального «VS».
    col_w = (W - 2 * pad - max(10, int(unit * 0.07))) // 2

    def layout(size_big: int) -> dict:
        f_big = _load_font(size_big, lang)
        f_small = _load_font(max(7, int(size_big * 0.52)), lang)
        h_name, h_big = h_of("0", f_small), h_of("0", f_big)
        gap1 = max(2, int(size_big * 0.10))
        gap2 = max(2, int(size_big * 0.16))
        h_bar = pad + h_name + gap1 + h_big + gap2 + h_name + pad
        return {"f_big": f_big, "f_small": f_small, "h_name": h_name, "h_big": h_big,
                "gap1": gap1, "gap2": gap2, "h": h_bar}

    # 1) балл «8.8888» обязан влезть в свою колонку
    size_big = max(9, int(unit * 0.052))
    for _ in range(8):
        w_num = w_of("8.8888", _load_font(size_big, lang)) or 1
        if w_num <= col_w or size_big <= 9:
            break
        size_big = max(9, int(size_big * col_w / w_num))

    # 2) табло не забирает больше 45% высоты кадра (миниатюры, панорамы)
    limit_h = max(24, int(H * 0.45))
    L = layout(size_big)
    while L["h"] > limit_h and size_big > 9:
        size_big = max(9, int(size_big * 0.90))
        L = layout(size_big)
    f_big, f_small = L["f_big"], L["f_small"]
    h = L["h"]  # высота = ровно сумма строк: текст не обрежется

    bar = Image.new("RGBA", (W, h), pal.TEAL_0 + (214,))
    d = ImageDraw.Draw(bar)
    d.rectangle([0, 0, W, max(2, h // 40)], fill=accent + (255,))

    from game import i18n as _bar_i18n

    you_n = _ellipsize(
        battle.get("you_name") or _bar_i18n.t(lang, "battle_you"), f_small, col_w, probe
    )
    foe_n = _ellipsize(
        battle.get("foe_name") or _bar_i18n.t(lang, "battle_foe"), f_small, col_w, probe
    )

    y_name = pad
    y_score = y_name + L["h_name"] + L["gap1"]
    y_verdict = y_score + L["h_big"] + L["gap2"]

    d.text((pad, y_name), you_n, font=f_small, fill=(200, 235, 238, 255))
    d.text((W - pad - w_of(foe_n, f_small), y_name), foe_n, font=f_small,
           fill=(200, 235, 238, 255))

    d.text((pad, y_score), you_s, font=f_big, fill=accent + (255,))
    d.text((W - pad - w_of(foe_s, f_big), y_score), foe_s, font=f_big,
           fill=pal.INK + (255,))

    y_vs = y_score + max(0, (L["h_big"] - h_of(vs, f_small)) // 2)
    d.text(((W - w_of(vs, f_small)) // 2, y_vs), vs, font=f_small,
           fill=pal.MUTED + (255,))
    d.text(((W - w_of(verdict, f_small)) // 2, y_verdict), verdict, font=f_small,
           fill=accent + (255,))
    return bar, h


def _nye_chip_active() -> bool:
    try:
        from game import nye as mog_nye

        return bool(mog_nye.is_active())
    except Exception:  # noqa: BLE001
        return False


def _nye_chip_year() -> str:
    try:
        from game import nye as mog_nye

        return mog_nye.year()
    except Exception:  # noqa: BLE001
        return "2027"


def _mog_stamp(photo_bytes: bytes, score: float, tier: str, battle: dict | None = None, lang: str = "ru") -> bytes:
    """Фото + неон-печать «МОГ <балл> · тир» в правом нижнем углу (JPEG bytes).

    Если передан battle — снизу добавляется табло: оба балла и вердикт.
    """
    from PIL import Image, ImageDraw, ImageFilter

    img = _load_card_image(photo_bytes)
    W, H = img.size
    banner_h = 0
    bar = None
    if battle:
        try:
            bar, banner_h = _battle_bar(W, H, battle, lang)
        except Exception:  # noqa: BLE001 — табло не должно ломать карточку
            log.exception("battle bar failed")
            banner_h = 0
    color = _neon_color(int(round(score / 10.0 * 100)))
    from game import i18n as _stamp_i18n

    lab, sc, ti = _stamp_i18n.t(lang, "mog_label"), f"{_fmt(score)}", tier.upper()

    # Печать ≈ 34% короткой стороны, но не больше 52% (иначе на миниатюре
    # закрывает лицо) и не меньше 22% (иначе нечитаемо). Всё — доли, не px.
    unit = min(W, H)
    target_w = min(max(int(unit * 0.34), int(unit * 0.22)), int(unit * 0.52))
    size = max(9, int(target_w * 0.20))
    f_sc = _load_font(size, lang)
    for _ in range(12):
        bb = f_sc.getbbox(sc)
        w = bb[2] - bb[0]
        if w <= target_w * 0.74 or size <= 9:
            break
        size = max(9, int(size * (target_w * 0.74) / max(1, w)))
        f_sc = _load_font(size, lang)
    f_lab = _load_font(max(7, int(size * 0.50)), lang)
    f_ti = _load_font(max(6, int(size * 0.42)), lang)
    f_hd = _load_font(max(6, int(size * 0.27)), lang)
    handle = "@" + (_BOT_USERNAME or "lookernice_bot").lstrip("@")

    md = ImageDraw.Draw(Image.new("RGBA", (4, 4)))
    b_lab = md.textbbox((0, 0), lab, font=f_lab)
    b_sc = md.textbbox((0, 0), sc, font=f_sc)
    b_ti = md.textbbox((0, 0), ti, font=f_ti)
    b_hd = md.textbbox((0, 0), handle, font=f_hd)
    h_lab, h_sc, h_ti = b_lab[3] - b_lab[1], b_sc[3] - b_sc[1], b_ti[3] - b_ti[1]
    h_hd = b_hd[3] - b_hd[1]
    inner_w = max(
        b_lab[2] - b_lab[0], b_sc[2] - b_sc[0], b_ti[2] - b_ti[0], b_hd[2] - b_hd[0]
    )

    gap = max(4, int(size * 0.22))
    gap_small = max(2, int(size * 0.12))
    padx, pady = int(size * 0.60), int(size * 0.46)
    inner_h = h_lab + gap + h_sc + gap + h_ti + gap_small + h_hd
    SW, SH = inner_w + padx * 2, inner_h + pady * 2

    stamp = Image.new("RGBA", (SW, SH), (0, 0, 0, 0))
    d = ImageDraw.Draw(stamp)
    radius = int(min(SW, SH) * 0.20)
    d.rounded_rectangle([0, 0, SW - 1, SH - 1], radius=radius, fill=pal.TEAL_0 + (150,))
    for width, alpha in ((max(4, int(SH * 0.06)), 45), (max(2, int(SH * 0.03)), 100), (2, 210)):
        d.rounded_rectangle([0, 0, SW - 1, SH - 1], radius=radius, outline=color + (alpha,), width=width)
    d.rounded_rectangle([6, 6, SW - 7, SH - 7], radius=max(2, radius - 5), outline=pal.MINT + (80,), width=1)

    y = pady
    for i, (txt, font, bbox, fill) in enumerate(
        (
            (lab, f_lab, b_lab, pal.INK + (255,)),
            (sc, f_sc, b_sc, color + (255,)),
            (ti, f_ti, b_ti, (214, 240, 240, 225)),
            (handle, f_hd, b_hd, (214, 240, 240, 205)),
        )
    ):
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        d.text(((SW - tw) // 2 - bbox[0], y - bbox[1]), txt, font=font, fill=fill)
        y += th + (gap if i < 2 else (gap_small if i == 2 else 0))

    stamp = stamp.rotate(6, expand=True, resample=Image.BICUBIC)
    glow = stamp.filter(ImageFilter.GaussianBlur(4))

    margin = max(3, int(min(W, H) * 0.035))

    # Печать обязана влезть в кадр: поворот на +6° расширяет её, а на панораме
    # ещё и места по высоте нет. Ужимаем саму печать, а не обрезаем её.
    def _shrink(im, k: float):
        return im.resize(
            (max(1, int(im.width * k)), max(1, int(im.height * k))), Image.LANCZOS
        )

    room_w = max(1, W - 2 * margin)
    if stamp.width > room_w:
        k = room_w / stamp.width
        stamp, glow = _shrink(stamp, k), glow.filter(ImageFilter.GaussianBlur(2))
    room_h = max(1, H - banner_h - 2 * margin)
    if stamp.height > room_h:
        stamp = _shrink(stamp, room_h / stamp.height)
        glow = _shrink(glow, room_h / max(1, glow.height))

    px = max(0, W - stamp.width - margin)
    py = H - banner_h - stamp.height - margin
    if py < margin:  # над табло места нет (панорама) — уходим в верхний угол
        py = margin
    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    if _nye_chip_active():
        try:
            od = ImageDraw.Draw(overlay)
            ny_txt = _nye_chip_year()
            ny_font = _load_font(max(10, int(min(W, H) * 0.035)), lang)
            nb = od.textbbox((0, 0), ny_txt, font=ny_font)
            nw, nh = nb[2] - nb[0], nb[3] - nb[1]
            npad = max(4, int(nh * 0.45))
            nx0, ny0 = margin, margin
            od.rounded_rectangle(
                [nx0, ny0, nx0 + nw + npad * 2 + 6, ny0 + nh + npad * 2 - 2],
                radius=max(6, (nh + npad * 2) // 2),
                fill=pal.TEAL_0 + (170,),
                outline=pal.MINT + (220,),
                width=2,
            )
            od.text((nx0 + npad + 3, ny0 + npad - nb[1]), ny_txt, font=ny_font, fill=pal.MINT + (255,))
        except Exception:  # noqa: BLE001 — сезонный чип не должен ломать печать
            log.exception("nye chip failed")
    if bar is not None and banner_h:
        overlay.alpha_composite(bar, (0, H - banner_h))
    overlay.alpha_composite(glow, (px, py))
    overlay.alpha_composite(stamp, (px, py))

    out = Image.alpha_composite(img.convert("RGBA"), overlay)
    if out.width > _CARD_MAX_SIDE:  # страховка, если канон когда-то поднимут
        ratio = _CARD_MAX_SIDE / out.width
        out = out.resize((_CARD_MAX_SIDE, int(out.height * ratio)))
    buf = io.BytesIO()
    out.convert("RGB").save(buf, "JPEG", quality=90)
    return buf.getvalue()



def _owner_ids() -> set[int]:
    """Владельцы бота из OWNER_IDS / ADMIN_IDS (через запятую/пробел)."""
    raw = (os.getenv("OWNER_IDS", "") or "") + "," + (os.getenv("ADMIN_IDS", "") or "")
    return {int(x) for x in re.findall(r"\d+", raw)}


async def _owner_gate(msg: Message) -> bool:
    """True — можно продолжать (юзер владелец). Иначе подсказывает, что настроить."""
    owners = _owner_ids()
    if owners:
        return msg.from_user.id in owners
    await msg.answer(
        "OWNER_IDS не задан в окружении. Твой Telegram id: "
        f"<code>{msg.from_user.id}</code> — добавь его в OWNER_IDS на Render.",
        parse_mode="HTML",
    )
    return False


@dp.message(Command("king", "top", "король"))
async def cmd_king(msg: Message) -> None:
    """👑 Топ чата по лучшему МОГу за 7 дней (на языке юзера)."""
    from game import db as mog_db
    from game import i18n as mog_i18n

    lang = await _lang_for(msg.from_user)
    chat_id = int(getattr(msg.chat, "id", 0) or 0)
    try:
        top = await mog_db.chat_top(chat_id, days=7, limit=5)
    except Exception:  # noqa: BLE001
        log.exception("chat_top failed")
        await msg.answer(mog_i18n.t(lang, "king_error"))
        return
    if not top:
        await msg.answer(mog_i18n.t(lang, "king_empty"), parse_mode="HTML")
        return
    medals = {0: "🥇", 1: "🥈", 2: "🥉"}
    lines = [mog_i18n.t(lang, "king_title"), ""]
    for i, row in enumerate(top):
        uname = (row.get("username") or "").strip()
        name = f"@{uname}" if uname else str(row.get("name") or "Player")
        mark = medals.get(i, f"{i + 1}.")
        lines.append(
            f"{mark} {_esc(name)} — <b>{_fmt(float(row['best']))}</b> "
            f"({int(row['rolls'])})"
        )
    lines.append("\n" + mog_i18n.t(lang, "king_tail_top"))
    await msg.answer("\n".join(lines), parse_mode="HTML")


@dp.message(Command("src", "sources"))
async def cmd_src(msg: Message) -> None:
    """Воронка по меткам ?start=s_<src>: пришли → ролл → оплата → ⭐. Только владельцу."""
    if not await _owner_gate(msg):
        return
    from game import db as mog_db

    try:
        rows = await mog_db.source_funnel(20)
    except Exception:  # noqa: BLE001
        log.exception("source_funnel failed")
        await msg.answer("Не смог прочитать источники.")
        return
    if not rows:
        await msg.answer(
            "Пока никто не пришёл по метке.\n"
            "Ссылка для посева: <code>t.me/lookernice_bot?start=s_ny2027_chat1</code>",
            parse_mode="HTML",
        )
        return
    lines = ["📊 <b>Воронка по источникам</b>", "<i>метка — пришли · 🎲 ролл · 💰 оплаты (⭐)</i>", ""]
    for row in rows:
        lines.append(
            f"<code>{_esc(str(row['src']))}</code> — {row['users']} чел. "
            f"({row['starts']} входов)\n"
            f"   🎲 {row['rolled']} · 💰 {row['payers']} ({row['stars']} ⭐)"
        )
    await msg.answer("\n".join(lines), parse_mode="HTML")

def _growth_block(b: dict) -> str:
    return (
        f"👥 новых: <b>{b['new_users']}</b> · 🎬 стартов: {b['starts']}\n"
        f"🎲 роллов: <b>{b['rolls']}</b> · 🔥 активных: {b['active_users']}\n"
        f"🔗 реф-стартов: {b['ref_start']} · ✅ реф-начислений: {b['ref_award']}\n"
        f"🖼 сторис: {b['story_card']} (🎁+{b.get('story_bonus', 0)}) · 👀 пейволл: {b['paywall_view']}\n"
        f"🧾 счетов: {b['invoice_sent']} · 💰 оплат: <b>{b['paid']}</b> "
        f"({b['payers']} чел., {b['stars']} ⭐)"
    )


@dp.message(Command("stats", "статы"))
async def cmd_stats(msg: Message) -> None:
    """Сводка воронки (владельцу): новые, роллы, рефы, шеринг, оплаты."""
    if not await _owner_gate(msg):
        return
    from game import db as mog_db

    try:
        st = await mog_db.growth_stats()
    except Exception:  # noqa: BLE001
        log.exception("growth_stats failed")
        await msg.answer("Не смог посчитать статистику.")
        return
    await msg.answer(
        "📈 <b>MOG — воронка</b>\n\n<b>Сегодня:</b>\n"
        + _growth_block(st["today"])
        + "\n\n<b>За всё время:</b>\n"
        + _growth_block(st["all"]),
        parse_mode="HTML",
    )


@dp.message(Command("backup"))
async def cmd_backup(msg: Message) -> None:
    """Ручной снапшот БД в Cloudflare KV (владельцу)."""
    if not await _owner_gate(msg):
        return
    from game import backup as mog_backup

    res = await mog_backup.snapshot_now("manual", force=True)
    if res.get("ok"):
        await msg.answer(
            f"💾 Снапшот готов: <b>{res['size'] / 1024:.1f} КБ</b>",
            parse_mode="HTML",
        )
    elif res.get("skipped") == "disabled":
        await msg.answer("Бэкап выключен (MOG_BACKUP_ENABLED / CF env не заданы).")
    else:
        await msg.answer(
            f"⚠️ Снапшот не удался: <code>{_esc(str(res.get('error', 'unknown')))}</code>",
            parse_mode="HTML",
        )


@dp.message(Command("forget", "забудь"))
async def cmd_forget(msg: Message) -> None:
    """«Забудь меня»: баллы, история, согласие, профиль (полное удаление)."""
    from game import db as mog_db
    from game import i18n as mog_i18n

    lang = await _lang_for(msg.from_user)
    try:
        gone = await mog_db.forget_user(msg.from_user.id)
    except Exception:  # noqa: BLE001
        log.exception("forget_user failed")
        await msg.answer(mog_i18n.t(lang, "forget_fail"))
        return
    _lang_cache.pop(msg.from_user.id, None)
    await msg.answer(
        mog_i18n.t(lang, "forget_done", n=sum(gone.values())),
        parse_mode="HTML",
    )


@dp.message(Command("legal", "privacy", "consent"))
async def cmd_legal(msg: Message) -> None:
    """Правила и согласие на обработку данных (дублирует веб-страницу)."""
    from game import i18n as mog_i18n

    lang = await _lang_for(msg.from_user)
    link = (
        f'\n\n{mog_i18n.t(lang, "legal_link_lead")}'
        f'<a href="{PUBLIC_BASE_URL}/legal?lang={lang}">{PUBLIC_BASE_URL}/legal?lang={lang}</a>'
        if PUBLIC_BASE_URL
        else ""
    )
    await msg.answer(
        mog_i18n.t(lang, "legal_title") + "\n\n" + mog_i18n.t(lang, "consent_short") + link,
        parse_mode="HTML",
        disable_web_page_preview=True,
    )

async def _has_consent(user_id: int) -> bool:
    """Согласие уже зафиксировано и версия политики актуальна?"""
    from game import db as mog_db
    from game import legal as mog_legal

    row = await mog_db.get_consent(user_id)
    return bool(row and row["version"] == mog_legal.POLICY_VERSION)


async def _ensure_consent(msg: Message, bot: Bot, intro: str = "") -> bool:
    """Оставлено для совместимости: согласие теперь только явной кнопкой."""
    return await _has_consent(msg.from_user.id)


_CONSENT_TTL = 10 * 60
_CONSENT_ENTRIES_MAX = 50
_CONSENT_BYTES_MAX = 64 * 1024 * 1024
# token -> (ts, raw_bytes, chat_id, user_id) — фото ждёт нажатия «согласен» (в памяти ≤10 мин).
_consent_pending: dict[str, tuple[float, bytes, int, int]] = {}


async def _send_consent_prompt(
    msg: Message, bot: Bot, raw: bytes | None = None, hint: str = ""
) -> None:
    """Явное согласие 18+ и на обработку фото (152-ФЗ) перед первым замером."""
    import secrets

    from game import i18n as mog_i18n

    lang = await _lang_for(msg.from_user)
    token = ""
    if raw is not None:
        now = time.time()
        for t in [t for t, v in _consent_pending.items() if now - v[0] > _CONSENT_TTL]:
            _consent_pending.pop(t, None)
        while len(_consent_pending) >= _CONSENT_ENTRIES_MAX:
            _consent_pending.pop(
                min(_consent_pending, key=lambda t: _consent_pending[t][0]), None
            )
        token = secrets.token_hex(6)
        _consent_pending[token] = (now, raw, msg.chat.id, msg.from_user.id)
        while (
            sum(len(v[1]) for v in _consent_pending.values()) > _CONSENT_BYTES_MAX
            and len(_consent_pending) > 1
        ):
            oldest = min(_consent_pending, key=lambda t: _consent_pending[t][0])
            if oldest == token:
                break
            _consent_pending.pop(oldest, None)
    text = mog_i18n.t(lang, "consent_header") + "\n\n" + mog_i18n.t(lang, "consent_short")
    if hint:
        text += "\n\n" + hint
    elif raw is not None:
        text += mog_i18n.t(lang, "consent_hint")
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=mog_i18n.t(lang, "consent_button"),
                    callback_data=f"consent:{mog_i18n.POLICY_VERSION if hasattr(mog_i18n, 'POLICY_VERSION') else '2026-12-30'}:{token}",
                )
            ]
        ]
    )
    await msg.answer(text, parse_mode="HTML", reply_markup=kb)


@dp.callback_query(F.data.startswith("consent:"))
async def on_consent(cb: CallbackQuery, bot: Bot) -> None:
    """Явное согласие: фиксируем версию и сразу продолжаем отложенное фото."""
    from game import db as mog_db
    from game import i18n as mog_i18n
    from game import legal as mog_legal

    lang = await _lang_for(cb.from_user)
    parts = (cb.data or "").split(":")
    version = parts[1] if len(parts) > 1 and parts[1] else mog_legal.POLICY_VERSION
    token = parts[2] if len(parts) > 2 else ""
    entry = _consent_pending.get(token) if token else None
    if entry is not None:
        ts, raw, chat_id, user_id = entry
        if cb.from_user.id != user_id:
            await cb.answer(mog_i18n.t(lang, "consent_other"), show_alert=True)
            return
        if time.time() - ts > _CONSENT_TTL:
            _consent_pending.pop(token, None)
            entry = None
            await cb.answer(mog_i18n.t(lang, "consent_expired"), show_alert=True)
            return
        _consent_pending.pop(token, None)
    await mog_db.record_consent(cb.from_user.id, version)
    await cb.answer(mog_i18n.t(lang, "consent_ok"))
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except Exception:  # noqa: BLE001 — сообщение старое/без клавиатуры
        pass
    if entry is not None:
        _, raw, _chat_id, _user_id = entry
        try:
            await _safe_process(cb.message, bot, raw, user=cb.from_user)
        except Exception:  # noqa: BLE001 — разбор не должен молчать
            log.exception("consent continuation failed")

# ---------------------------------------------------------------- «есть ли лицо»
_NO_FACE_TEXT = (
    "🙈 Лица не вижу — МОГать нечего.\n"
    "Скрины документов, котов и пейзажей не оцениваю: пришли селфи или фото, "
    "где человека видно."
)
_FACE_TTL = 10 * 60
_FACE_CACHE_MAX = 300
_face_cache: dict[str, tuple[float, bool | None]] = {}

_FACE_PROMPT = (
    "Look at the image. Answer with exactly one line, nothing else:\n"
    "FACE: yes — if at least one human face is visible (any size, in profile, "
    "on a poster or in a photo of a photo counts).\n"
    "FACE: no — if there is no human face: text or document screenshot, animal, "
    "food, landscape, object, blurred blob."
)


_DOC_THUMB = (224, 224)


def _looks_like_document(raw: bytes) -> bool:
    """Дешёвый локальный фильтр: страница текста / скрин документа, а не человек.

    Режем ДО вызова VLM: скрин ворда не тратит ни квоту, ни секунды ожидания, и
    вопрос «оценить?» по нему вообще не задаётся.

    Признак: почти белый фон + нет цвета + немного «чернил». У настоящего фото
    фон почти всегда с текстурой и оттенком, поэтому цифры расходятся в разы.
    Обратного утверждения нет: True — почти наверняка документ, False — «не знаю».
    Цена ошибки известна: студийный портрет на идеально белом фоне может попасть
    под фильтр, и бот скажет «лица не вижу» — это лучше, чем разбор скрина ворда.
    """
    from PIL import Image

    try:
        img = Image.open(io.BytesIO(raw)).convert("RGB")
        img.thumbnail(_DOC_THUMB)
    except Exception:  # noqa: BLE001 — не картинка/битый файл
        return False
    px = list(img.getdata())
    n = len(px) or 1
    white = dark = sat = 0
    for r, g, b in px:
        mx = r if r > g else g
        if b > mx:
            mx = b
        mn = r if r < g else g
        if b < mn:
            mn = b
        sat += mx - mn
        lum = (r + g + b) / 3
        if lum >= 232 and mx - mn <= 14:
            white += 1
        elif lum <= 100:
            dark += 1
    return (
        white / n >= 0.55
        and sat / n / 255 <= 0.02
        and 0.004 <= dark / n <= 0.35
    )


def _face_verdict(raw: bytes) -> bool | None:
    """Есть ли на фото человек. True/False — вердикт модели, None — не спросили.

    Отдельный крошечный вызов (max_tokens=8), потому что вопрос «оценить?» надо
    задавать только по фото с людьми. Вердикт кэшируется по отпечатку: тот же
    снимок в одном чате не проверяется дважды.
    """
    import base64

    from game import rolls as mog_rolls

    key = mog_rolls.photo_hash(raw)
    now = time.time()
    hit = _face_cache.get(key)
    if hit and now - hit[0] <= _FACE_TTL:
        return hit[1]
    verdict: bool | None = None
    try:
        resp = _vision_chat(
            [
                {"role": "system", "content": _FACE_PROMPT},
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": "data:image/jpeg;base64,"
                                + base64.b64encode(raw).decode("utf-8")
                            },
                        },
                        {"type": "text", "text": "FACE: yes or FACE: no?"},
                    ],
                },
            ],
            max_tokens=8,
            temperature=0.0,
        )
        text, _finish = _extract_text(resp)
        _rest, verdict = _take_face_flag(text)
    except Exception:  # noqa: BLE001 — VLM лёг: не выключаем игру из-за этого
        log.warning("face check failed, allowing photo")
        verdict = None
    for tok in [t for t, v in _face_cache.items() if now - v[0] > _FACE_TTL]:
        _face_cache.pop(tok, None)
    if len(_face_cache) >= _FACE_CACHE_MAX:
        _face_cache.pop(min(_face_cache, key=lambda t: _face_cache[t][0]), None)
    _face_cache[key] = (now, verdict)
    return verdict


async def _addressed_to_bot(msg: Message, bot: Bot) -> bool:
    """В группе фото считаем адресованным боту только по явному сигналу.

    Просто картинка в чате — не повод: люди кидают скрины, мемы и документы.
    Адресовано = ответ на сообщение бота, @ник бота в подписи, открытый вызов на
    бой или приглашение в арену (там флоу уже начался, тап был).
    """
    if msg.chat.type == "private":
        return True
    rt = getattr(msg, "reply_to_message", None)
    if rt is not None and getattr(rt, "from_user", None) is not None and rt.from_user.is_bot:
        return True
    caption = (msg.caption or "").lower()
    if caption:
        uname = (await _bot_username(bot) or "").lower()
        if uname and f"@{uname}" in caption:
            return True
    key = (msg.chat.id, msg.from_user.id)
    invited = _pending_arena.get(key)
    if invited and time.time() - invited <= _ARENA_PENDING_TTL:
        return True
    from game import db as mog_db

    try:
        if await mog_db.find_pending_battle(msg.chat.id, msg.from_user.id):
            return True
    except Exception:  # noqa: BLE001
        log.exception("battle lookup failed")
    return False


# ---------------------------------------------------------------- «это в МОГ?»
# В группе фото может быть просто фото: человека в отпуске, кота, счёта из бара.
# Поэтому первый раз (раз в 6 часов на пару чат+человек) бот переспрашивает и
# заодно проговаривает рамку: 18+, это прикол, а не конкурс красоты.
_ASK_TTL = 10 * 60
_ASK_ENTRIES_MAX = 400
_ASK_COOLDOWN = 6 * 60 * 60
_ask_pending: dict[str, tuple[float, bytes, int, int]] = {}
_ask_last: dict[tuple[int, int], float] = {}
# Кто уже нажал «👌 Оценить» в этом чате: 6 часов его фото идут без вопросов.
_ask_ok: dict[tuple[int, int], float] = {}
# id последнего «Оценить это фото?» на пару чат+человек: держим в чате ОДИН
# вопрос вместо тишины или спама — старый удаляем, новый пишем.
_ask_msg: dict[tuple[int, int], int] = {}
# Переспрашивать не чаще раза в минуту: фото-дамп не превращается в спам.
_ASK_GAP = 60.0


def _ask_ok_fresh(msg: Message) -> bool:
    """Человек уже разрешил разбор в этом чате за последние 6 часов?"""
    key = (msg.chat.id, msg.from_user.id)
    return time.time() - _ask_ok.get(key, 0.0) < _ASK_COOLDOWN


def _ask_keyboard(token: str, lang: str = "ru") -> InlineKeyboardMarkup:
    from game import i18n as mog_i18n

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=mog_i18n.t(lang, "ask_btn_yes"), callback_data=f"ask:yes:{token}"
                ),
                InlineKeyboardButton(
                    text=mog_i18n.t(lang, "ask_btn_no"), callback_data=f"ask:no:{token}"
                ),
            ]
        ]
    )


def _ask_store(raw: bytes, chat_id: int, user_id: int) -> str:
    """Кладём байты, чтобы «Оценить» не заставляло присылать фото заново."""
    import secrets

    now = time.time()
    for tok in [t for t, v in _ask_pending.items() if now - v[0] > _ASK_TTL]:
        _ask_pending.pop(tok, None)
    while len(_ask_pending) >= _ASK_ENTRIES_MAX:
        _ask_pending.pop(min(_ask_pending, key=lambda t: _ask_pending[t][0]), None)
    token = secrets.token_hex(6)
    _ask_pending[token] = (now, raw, chat_id, user_id)
    return token


async def _ask_wanted(msg: Message) -> bool:
    """Спрашивать ли перед разбором. Только группы, только вне явного флоу."""
    if msg.chat.type not in ("group", "supergroup"):
        return False
    key = (msg.chat.id, msg.from_user.id)
    # Раньше тут был 6-часовой кулдаун: человек кидал фото — и упирался в
    # тишину. Теперь не чаще раза в минуту, а сам вопрос в чате всегда один.
    if time.time() - _ask_last.get(key, 0.0) < _ASK_GAP:
        return False
    from game import db as mog_db

    try:
        if await mog_db.find_pending_battle(msg.chat.id, msg.from_user.id):
            return False  # вызов уже объяснил, что происходит
    except Exception:  # noqa: BLE001 — БД недоступна: лучше спросить, чем молчать
        pass
    # Приглашён в арену и кинул фото — он уже понял, что к чему.
    invited = _pending_arena.get((msg.chat.id, msg.from_user.id))
    if invited and time.time() - invited <= _ARENA_PENDING_TTL:
        return False
    return True


@dp.callback_query(F.data.startswith("ask:"))
async def on_ask(cb: CallbackQuery, bot: Bot) -> None:
    """«Оценить»/«Мимо» под фото в группе."""
    from game import i18n as mog_i18n

    lang = await _lang_for(cb.from_user)
    parts = (cb.data or "").split(":")
    action = parts[1] if len(parts) > 1 else ""
    token = parts[2] if len(parts) > 2 else ""
    entry = _ask_pending.get(token)
    if not entry:
        await cb.answer(mog_i18n.t(lang, "ask_expired"))
        try:
            await cb.message.delete()
        except Exception:  # noqa: BLE001
            pass
        return
    stored_at, raw, chat_id, user_id = entry
    if cb.from_user.id != user_id:
        await cb.answer(mog_i18n.t(lang, "ask_not_yours"))
        return
    _ask_pending.pop(token, None)
    if action != "yes" or time.time() - stored_at > _ASK_TTL:
        await cb.answer(mog_i18n.t(lang, "ask_gone"))
        try:
            await cb.message.delete()
        except Exception:  # noqa: BLE001
            pass
        return
    _ask_ok[(chat_id, user_id)] = time.time()
    if len(_ask_ok) > 5000:
        cutoff = time.time() - _ASK_COOLDOWN
        for k in [k for k, ts in _ask_ok.items() if ts < cutoff]:
            _ask_ok.pop(k, None)
    try:
        await cb.message.edit_reply_markup(reply_markup=None)
    except Exception:  # noqa: BLE001
        pass
    await cb.answer(mog_i18n.t(lang, "ask_go"))
    await _process_photo(cb.message, bot, raw, user=cb.from_user)

async def _safe_process(
    msg: Message, bot: Bot, raw: bytes, *, user=None
) -> None:
    """Разбор не должен падать в тишину: иначе «отправил фото и ничего»."""
    from game import i18n as mog_i18n

    try:
        await _process_photo(msg, bot, raw, user=user)
    except Exception:  # noqa: BLE001 — битый файл, HEIC, сбой модели
        log.exception("photo handling failed (friendly)")
        try:
            lang = await _lang_for(msg.from_user)
            await msg.answer(mog_i18n.t(lang, "photo_open_err"), parse_mode="HTML")
        except Exception:  # noqa: BLE001 — чат закрыт/сообщение удалено
            pass

async def _on_image(msg: Message, bot: Bot, raw: bytes, *, addressed: bool) -> None:
    """Единый вход для фото и картинки-файлом: и то и другое — просто фото."""
    from game import i18n as mog_i18n

    lang = await _lang_for(msg.from_user)
    if not addressed and not _ask_ok_fresh(msg) and await _ask_wanted(msg):
        if await asyncio.to_thread(_looks_like_document, raw):
            await msg.reply(mog_i18n.t(lang, "no_face"))
            return
        if await asyncio.to_thread(_face_verdict, raw) is False:
            await msg.reply(mog_i18n.t(lang, "no_face"))
            return
        key = (msg.chat.id, msg.from_user.id)
        old_q = _ask_msg.pop(key, None)
        if old_q:
            try:
                await bot.delete_message(msg.chat.id, old_q)
            except Exception:  # noqa: BLE001 — уже удалён/старый
                pass
        _ask_last[key] = time.time()
        token = _ask_store(raw, msg.chat.id, msg.from_user.id)
        question = await msg.reply(
            mog_i18n.t(lang, "ask_question"),
            reply_markup=_ask_keyboard(token, lang),
            parse_mode="HTML",
        )
        mid = getattr(question, "message_id", None)
        if mid:
            _ask_msg[key] = mid
        return

    await _safe_process(msg, bot, raw)

@dp.message(F.photo)
async def on_photo(msg: Message, bot: Bot) -> None:
    from game import i18n as mog_i18n

    lang = await _lang_for(msg.from_user)
    # 🏟 Режим тестового турнира: не разбираем, а копим фото в сетку.
    st = _tt_get(msg.from_user.id)
    if st and st.get("stage") == "collect" and msg.chat.type == "private":
        await _tt_add_photo(msg, bot, msg.photo[-1].file_id)
        return

    if not TELEGRAM_TOKEN or not MODEL_API_KEY:
        await msg.answer(mog_i18n.t(lang, "bot_not_configured"))
        return

    addressed = await _addressed_to_bot(msg, bot)
    if not addressed and not _ask_ok_fresh(msg) and not await _ask_wanted(msg):
        return

    try:
        photo = msg.photo[-1]
        tg_file = await bot.get_file(photo.file_id)
        photo_bytes = await bot.download_file(tg_file.file_path)
        raw = photo_bytes.read()
    except Exception:  # noqa: BLE001
        log.exception("photo download failed")
        await msg.answer(mog_i18n.t(lang, "photo_dl_err"))
        return

    if not await _has_consent(msg.from_user.id):
        await _send_consent_prompt(msg, bot, raw)
        return

    await _on_image(msg, bot, raw, addressed=addressed)

class _MsgAs:
    """Чат/сообщение как есть, но от имени нужного юзера.

    Нужно для отложенного фото: жмёшь «ок» под сообщением бота, а разбор должен
    идти от человека (иначе ролл запишется на бота).
    """

    __slots__ = ("_msg", "from_user")

    def __init__(self, msg, user):
        self._msg = msg
        self.from_user = user

    def __getattr__(self, name):
        return getattr(self._msg, name)


@dp.message(F.document)
async def on_document(msg: Message, bot: Bot) -> None:
    """Картинка файлом: в турнире — в сетку, в личке — обычный разбор."""
    from game import i18n as mog_i18n

    lang = await _lang_for(msg.from_user)
    doc = msg.document
    mime = (doc.mime_type or "").lower()
    st = _tt_get(msg.from_user.id)
    collecting = (
        st is not None and st.get("stage") == "collect" and msg.chat.type == "private"
    )
    if msg.chat.type != "private":
        await on_other(msg)
        return
    if not mime.startswith("image/"):
        await msg.answer(mog_i18n.t(lang, "doc_not_image"))
        return
    if (doc.file_size or 0) > 10 * 1024 * 1024:
        await msg.answer(mog_i18n.t(lang, "doc_too_big"))
        return
    if collecting:
        await _tt_add_photo(msg, bot, doc.file_id)
        return
    if not TELEGRAM_TOKEN or not MODEL_API_KEY:
        await msg.answer(mog_i18n.t(lang, "bot_not_configured"))
        return
    try:
        tg_file = await bot.get_file(doc.file_id)
        bio = await bot.download_file(tg_file.file_path)
        raw = bio.read()
    except Exception:  # noqa: BLE001
        log.exception("document download failed")
        await msg.answer(mog_i18n.t(lang, "doc_dl_err"))
        return
    if not await _has_consent(msg.from_user.id):
        await _send_consent_prompt(msg, bot, raw)
        return
    await _on_image(msg, bot, raw, addressed=True)

async def _resolve_chat_battle(msg: Message, score: float) -> dict | None:
    """Фото закрывает ждущий бой в этом чате. Возвращает табло или None.

    Вынесено отдельно: путь «повторное фото» тоже должен закрывать бой, но без
    повторного разбора и без второй карточки результата.
    """
    from game import battles as mog_battles
    from game import db as mog_db

    lang = await _lang_for(msg.from_user)
    try:
        pending = await mog_db.find_pending_battle(msg.chat.id, msg.from_user.id)
        if not pending:
            # Открытый вызов, который никто ещё не принял: фото = принятие.
            # Только если вызов ровно один — иначе непонятно, в какой писать.
            opens = await mog_db.list_open_battles(msg.chat.id, msg.from_user.id)
            if len(opens) == 1 and await mog_db.set_battle_opponent(
                opens[0]["id"], msg.from_user.id, msg.from_user.full_name
            ):
                pending = await mog_db.get_battle(opens[0]["id"])
        if not pending:
            return None
        res = await mog_battles.resolve(pending["id"], score)
        if not res.get("fresh", True):
            return None  # бой уже закрыт другим фото — молчим, чтобы не дублировать
        view = mog_battles.view_for(res, msg.from_user.id, lang)
        await msg.reply(
            mog_battles.result_text(res, lang),
            parse_mode="HTML",
            reply_markup=mog_battles.rematch_keyboard(res, lang),
        )
        return view
    except Exception:  # noqa: BLE001 — батл не должен ронять обычный разбор
        log.exception("battle resolve failed")
        return None

# Повтор того же фото: отвечаем коротко и не чаще раза в минуту на чат,
# иначе во флуде бот сам превращается в спамера.
_dup_notice_at: dict[int, float] = {}
_DUP_NOTICE_GAP = 60.0


async def _dup_notice(msg: Message, seen: dict) -> None:
    from game import i18n as mog_i18n

    chat_id = msg.chat.id
    now = time.time()
    if now - _dup_notice_at.get(chat_id, 0.0) < _DUP_NOTICE_GAP:
        return
    _dup_notice_at[chat_id] = now
    if len(_dup_notice_at) > 2000:
        _dup_notice_at.clear()
    lang = await _lang_for(msg.from_user)
    score = float(seen.get("score") or 0.0)
    tier = seen.get("tier") or ""
    try:
        await msg.reply(
            mog_i18n.t(
                lang,
                "dup_notice",
                score=_fmt(score),
                tier=(f" · {tier}" if tier else ""),
            ),
            parse_mode="HTML",
        )
    except Exception:  # noqa: BLE001
        log.exception("dup notice failed")

async def _send_paywall(msg: Message, user_id: int, reason: str = "no_rolls") -> None:
    """Мягкий пейволл: бесплатные роллы кончились → паки за Stars (язык юзера)."""
    from game import db as mog_db
    from game import i18n as mog_i18n

    lang = await _lang_for(user_id)
    try:
        await mog_db.log_event(user_id, "paywall_view", reason)
    except Exception:  # noqa: BLE001 — аналитика не должна ломать пейволл
        log.exception("paywall event failed")
    rows = [
        [InlineKeyboardButton(text=mog_i18n.t(lang, "paywall_btn_1"), callback_data="buy:second_chance")],
        [InlineKeyboardButton(text=mog_i18n.t(lang, "paywall_btn_5"), callback_data="buy:rolls_5")],
        [InlineKeyboardButton(text=mog_i18n.t(lang, "paywall_btn_25"), callback_data="buy:rolls_25")],
        [InlineKeyboardButton(text=mog_i18n.t(lang, "paywall_btn_100"), callback_data="buy:rolls_100")],
    ]
    try:
        from game import nye as mog_nye

        if mog_nye.is_active():
            rows.insert(
                0,
                [
                    InlineKeyboardButton(
                        text=mog_i18n.t(lang, "paywall_btn_nye"),
                        callback_data="buy:nye_pack",
                    )
                ],
            )
    except Exception:  # noqa: BLE001
        pass
    await msg.answer(
        mog_i18n.t(lang, "paywall_text"),
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )

async def _ensure_roll_or_paywall(msg: Message, user_id: int) -> bool:
    """True — ролл есть (или лимиты выключены). False — пейволл уже отправлен."""
    from game import config as mog_config
    from game import db as mog_db

    if user_id in _owner_ids():
        return True  # 🛠 владелец/разработчик — без лимитов
    if not mog_config.ENFORCE_ROLLS:
        return True
    try:
        ok = await mog_db.has_roll(user_id)
    except Exception:  # noqa: BLE001 — при сбое БД не блокируем разбор
        log.exception("has_roll failed")
        return True
    if ok:
        return True
    try:
        await _send_paywall(msg, user_id)
    except Exception:  # noqa: BLE001
        log.exception("paywall send failed")
    return False


async def _consume_roll(user_id: int) -> bool:
    """Списывает один ролл (если лимиты включены)."""
    from game import config as mog_config
    from game import db as mog_db

    if user_id in _owner_ids():
        return True  # 🛠 владелец/разработчик — роллы не списываются
    if not mog_config.ENFORCE_ROLLS:
        return True
    try:
        return await mog_db.spend_roll(user_id)
    except Exception:  # noqa: BLE001
        log.exception("spend_roll failed")
        return True


async def _process_photo(msg: Message, bot: Bot, raw: bytes, user=None) -> None:
    """Полный разбор: дуэль → биометрия → нейронка → печать «МОГ» + кнопки."""
    if user is not None:
        msg = _MsgAs(msg, user)
    from game import db as mog_db
    from game import i18n as mog_i18n
    from game import rolls as mog_rolls

    lang = await _lang_for(msg.from_user)

    # Один авторитетный балл на всё: бой, БД и карточка должны показывать ОДНО
    # число. base_score детерминирован; roll() с шумом/критом давал другое число,
    # из-за чего табло боя не совпадало с карточкой.
    score, tier = _mog_score_tier(raw)

    # 🧾 Страница текста — не портрет. Режем локально и сразу: без VLM, без
    # ролла, без закрытия боя. Это и есть «МОГ только по людям».
    if await asyncio.to_thread(_looks_like_document, raw):
        await msg.answer(mog_i18n.t(lang, "no_face"))
        return

    # 📸 Дедуп в рамках чата: та же картинка (перцептивный хэш) или буквально
    # тот же файл разбирается ровно один раз — иначе пересылка вниз по чату
    # запускает нейронку заново. Запись атомарная: при одновременной отправке
    # двух копий разбор начнёт только один обработчик.
    phash = mog_rolls.photo_hash(raw)
    seen = await mog_db.claim_photo(
        msg.chat.id, phash, mog_rolls.raw_hash(raw), score, tier
    )
    if seen is not None:
        # Единственное, что имеет смысл у повтора, — закрыть ждущий бой.
        battle_view = await _resolve_chat_battle(msg, float(seen.get("score") or score))
        if battle_view is None:
            await _dup_notice(msg, seen)
            return
        # Ролл уже записан при первой отправке — второй раз не считаем, иначе
        # rolls_total и best_score растут от простой пересылки.
        await _send_mog_card(msg, raw, score, tier, battle=battle_view)
        return

    # 🎰 Экономика: без ролла — пейволл. Повторные фото выше уже показаны без списания.
    if not await _ensure_roll_or_paywall(msg, msg.from_user.id):
        try:
            await mog_db.forget_photo(msg.chat.id, phash)
        except Exception:  # noqa: BLE001
            log.exception("forget photo failed")
        return

    status = await msg.answer(
        mog_i18n.t(lang, "biometry_thinking" if BIOMETRY_AVAILABLE else "thinking")
    )
    tmp_path = ""
    # Нейтральные значения на случай сбоя ДО их вычисления: локальная печать «МОГ»
    # и кнопки не должны зависеть от нейронки (она может быть на 429).
    metrics = {"face_found": False, "error": "biometry_unavailable"}
    metrics_text = format_metrics(metrics)
    kb = await _card_keyboard_for(msg.from_user.id)
    battle_view: dict | None = None
    charged = False
    crit_used = False
    try:
        # 1. Локальная биометрия (в треде, чтобы не блочить loop).
        # В лайт-режиме хостинга её нет — сразу идём к нейронке по фото.
        if BIOMETRY_AVAILABLE:
            with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as tmp:
                tmp.write(raw)
                tmp_path = tmp.name

            metrics = await asyncio.to_thread(analyze_face, tmp_path)
            # Числа — ПОД КАПОТ: в чат не показываем, только по кнопке «🧬 Замеры».
            # Нет лица — не блокируем: разбор всё равно даём (99,9% фото).
            metrics_text = format_metrics(metrics)
            log.info("metrics: %s", metrics_text)
            await status.edit_text(mog_i18n.t(lang, "thinking"))
        else:
            metrics = {"face_found": False, "error": "biometry_unavailable"}
            metrics_text = format_metrics(metrics)

        # 2. Первый слой: разбор простыми словами + проверка «есть ли лицо»
        #    одним и тем же вызовом (отдельный классификатор удвоил бы квоту).
        async with _VLM_SEM:
            simple, face_ok = await asyncio.to_thread(analyze_simple, raw, metrics_text, "", lang)

        # 🙈 Нет лица — не МОГаем. Скрин документа, кот или пейзаж в чате не
        # должны превращаться в «разбор внешности»: это выглядит поломкой.
        if face_ok is False:
            try:
                await status.delete()
            except Exception:  # noqa: BLE001
                pass
            await msg.answer(mog_i18n.t(lang, "no_face"))
            # Фото не разобрано — снимаем отметку дедупа, чтобы повтор не ушёл
            # в «уже было», и не закрываем бой несуществующим баллом.
            try:
                await mog_db.forget_photo(msg.chat.id, phash)
            except Exception:  # noqa: BLE001
                log.exception("forget photo failed")
            return

        # ⚔️ ДУЭЛЬ: фото закрывает бой — только после того, как лицо подтвердилось.
        # 💸 Списываем ролл только после подтверждения лица (документ/кот — бесплатно).
        if not charged:
            if not await _consume_roll(msg.from_user.id):
                try:
                    await status.delete()
                except Exception:  # noqa: BLE001
                    pass
                try:
                    await mog_db.forget_photo(msg.chat.id, phash)
                except Exception:  # noqa: BLE001
                    log.exception("forget photo failed")
                await _send_paywall(msg, msg.from_user.id)
                return
            charged = True

        # 💎 Крит-токен: гарантированный Mythic на этом фото (расходуется 1 шт.).
        try:
            if await mog_db.use_crit_token(msg.from_user.id):
                crit_used = True
                _crit = mog_rolls.roll(raw, force_crit=True)
                score, tier = _crit["score"], _crit["tier"]
                try:
                    await mog_db.set_seen_score(msg.chat.id, phash, score, tier)
                except Exception:  # noqa: BLE001
                    log.exception("seen score update failed")
        except Exception:  # noqa: BLE001 — токен не должен ломать разбор
            log.exception("crit token apply failed")

        battle_view = await _resolve_chat_battle(msg, score)

        # Запоминаем контекст для кнопки "подробный разбор"
        _remember_photo(msg.from_user.id, raw, metrics_text, metrics)

        await status.delete()
        mog_line = _mog_tag(raw, score, tier, lang=lang)
        # 🔥 Стрик: причина вернуться завтра вместо «пересдача — завтра».
        try:
            streak = await mog_db.bump_streak(msg.from_user.id)
        except Exception:  # noqa: BLE001 — стрик не должен ломать разбор
            log.exception("streak failed")
            streak = 0
        mog_line += _streak_line(streak, lang)
        try:
            from game import nye as mog_nye

            if mog_nye.is_active():
                mog_line += mog_i18n.t(
                    lang,
                    "prediction_line",
                    year=mog_nye.year(),
                    text=mog_nye.prediction_for(tier, score, lang),
                )
        except Exception:  # noqa: BLE001 — предсказание не должно ломать разбор
            log.exception("nye prediction failed")

        if crit_used:
            mog_line += "\n" + mog_i18n.t(lang, "crit_used_line")
        if msg.from_user.id in _owner_ids():
            mog_line += "\n" + mog_i18n.t(lang, "dev_note_line")
        else:
            try:
                from game import config as _mog_cfg

                if _mog_cfg.ENFORCE_ROLLS:
                    _u = await mog_db.get_or_create_user(msg.from_user.id)
                    _left = int(_u.get("rolls_left") or 0) + int(_u.get("bonus_rolls") or 0)
                    mog_line += "\n" + mog_i18n.t(lang, "rolls_left_hint", n=max(0, _left))
            except Exception:  # noqa: BLE001 — подсказка не должна ломать разбор
                log.exception("rolls left hint failed")

        # 💾 Сохраняем ролл в БД. Без этого арена и дуэли «не видят» фото:
        # get_best_roll() возвращает пустоту, и вход в игру ругается «сначала фото».
        await _persist_roll(msg, raw, score, tier)

        # Печать «МОГ» на фото — готово к репосту. Если был бой, снизу табло.
        await _send_mog_card(msg, raw, score, tier, battle=battle_view)

        # ⚔️ Арена: если ждали фото (нажал «Я в деле» без ролла) или уже в лобби —
        # вписываем/обновляем бойца и перерисовываем лобби прямо в чате.
        await _apply_arena_photo(msg, bot, score, tier)

        # ⚔️ Дуэль по ссылке: если этот юзер ПРИНЯЛ вызов и прислал фото — считаем бой
        # и пишем табло обоим в личку (в группе этот вызов не жил).
        await _resolve_duel_link(msg, bot, score)

        if simple:
            # Футер-вирус: подталкиваем переслать другу (ретеншн).
            await msg.answer(
                simple + mog_line + "\n\n" + mog_i18n.t(lang, "photo_footer")
                + "\n" + mog_i18n.t(lang, "story_hint"),
                reply_markup=kb,
                parse_mode="HTML",
            )
        else:
            # Простой слой не выдал текст — кнопка жести всё равно живая
            # (у полного разбора лимит больше, может прорваться).
            await msg.answer(
                mog_i18n.t(lang, "photo_fallback") + mog_line,
                reply_markup=kb,
                parse_mode="HTML",
            )
    except Exception as exc:  # noqa: BLE001 — юзер должен видеть ошибку текстом
        log.exception("photo handling failed")
        # Нейронка могла упасть на 429 — но печать «МОГ» и кнопки ЛОКАЛЬНЫ и
        # работают всегда. Отдаём их, чтобы юзер не остался без вирусной карточки.
        sent_card = False
        if raw:
            try:
                score, tier = _mog_score_tier(raw)
                if crit_used:
                    _crit_fb = mog_rolls.roll(raw, force_crit=True)
                    score, tier = _crit_fb["score"], _crit_fb["tier"]
                if not charged:
                    if not await _consume_roll(msg.from_user.id):
                        try:
                            await mog_db.forget_photo(msg.chat.id, phash)
                        except Exception:  # noqa: BLE001
                            log.exception("forget photo failed")
                        await _send_paywall(msg, msg.from_user.id)
                        try:
                            await status.delete()
                        except Exception:  # noqa: BLE001
                            pass
                        return
                    charged = True
                _remember_photo(msg.from_user.id, raw, metrics_text, metrics)
                await _persist_roll(msg, raw, score, tier)
                sent_card = await _send_mog_card(
                    msg, raw, score, tier, battle=battle_view
                )
                await msg.answer(
                    _friendly_error(exc, lang)
                    + mog_i18n.t(lang, "err_with_card_tail"),
                    reply_markup=kb,
                    parse_mode="HTML",
                )
            except Exception:  # noqa: BLE001
                log.exception("fallback card failed")
                sent_card = False
        if not sent_card:
            await msg.answer(_friendly_error(exc, lang) + mog_i18n.t(lang, "err_try_other"))
            # Разбор упал и печати человек не увидел — снимаем отметку дедупа,
            # иначе повторная отправка того же фото молча уйдёт в «уже было».
            try:
                await mog_db.forget_photo(msg.chat.id, phash)
            except Exception:  # noqa: BLE001
                log.exception("forget photo failed")
        try:
            await status.delete()
        except Exception:  # noqa: BLE001, S110
            pass
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.remove(tmp_path)


@dp.message(Command("report", "жалоба"))
async def cmd_report(msg: Message, bot: Bot) -> None:
    """Жалоба/обращение владельцу бота: /report <текст>."""
    from game import i18n as mog_i18n

    lang = await _lang_for(msg.from_user)
    text = (msg.text or "").partition(" ")[2].strip()
    if not text:
        await msg.answer(mog_i18n.t(lang, "report_usage"), parse_mode="HTML")
        return
    owners = _owner_ids()
    if not owners:
        await msg.answer(mog_i18n.t(lang, "report_no_support"))
        return
    sender = msg.from_user.username or msg.from_user.first_name or "без ника"
    delivered = 0
    for oid in owners:
        try:
            await bot.send_message(
                oid,
                f"🚨 <b>Обращение от {_esc(str(sender))}</b> (id <code>{msg.from_user.id}</code>):\n\n"
                f"{_esc(text[:2000])}",
                parse_mode="HTML",
            )
            delivered += 1
        except Exception:  # noqa: BLE001
            log.exception("report notify failed for %s", oid)
    await msg.answer(
        mog_i18n.t(lang, "report_sent" if delivered else "report_fail")
    )


@dp.message()
async def on_other(msg: Message) -> None:
    # В группах молчим: иначе после выключения privacy-режима бот огрызается
    # на каждое сообщение в чате и его выгоняют.
    if msg.chat.type != "private":
        return
    from game import i18n as mog_i18n

    lang = await _lang_for(msg.from_user)
    await msg.answer(mog_i18n.t(lang, "other_text"), parse_mode="HTML")

@dp.callback_query(F.data == "full_roast")
async def on_full_roast(cb: CallbackQuery, bot: Bot) -> None:
    """Кнопка 'Жёсткий разбор': полный PSL-разбор по сохранённому фото."""
    from game import i18n as mog_i18n

    lang = await _lang_for(cb.from_user)
    data = _pending_photo(cb.from_user.id)
    if not data:
        await cb.answer(mog_i18n.t(lang, "reroll_expired"), show_alert=True)
        return
    await cb.answer(mog_i18n.t(lang, "thinking"))
    raw, metrics_text, _m = data
    status = await cb.message.answer(mog_i18n.t(lang, "thinking"))
    try:
        async with _VLM_SEM:
            verdict = await asyncio.to_thread(analyze_with_vlm, raw, metrics_text, lang)
        chunk_size = 4000
        for i in range(0, len(verdict), chunk_size):
            await cb.message.answer(verdict[i : i + chunk_size])
        await status.delete()
    except Exception as exc:  # noqa: BLE001
        log.exception("full roast failed")
        await cb.message.answer(_friendly_error(exc, lang))
        try:
            await status.delete()
        except Exception:  # noqa: BLE001
            pass


@dp.callback_query(F.data == "weakspots")
async def on_weakspots(cb: CallbackQuery, bot: Bot) -> None:
    """Кнопка 'Слабые места': неон-рамки по зонам лица."""
    from game import i18n as mog_i18n

    lang = await _lang_for(cb.from_user)
    data = _pending_photo(cb.from_user.id)
    if not data:
        await cb.answer(mog_i18n.t(lang, "reroll_expired"), show_alert=True)
        return
    await cb.answer(mog_i18n.t(lang, "weakspots_wait"))
    raw, _metrics_text, _m = data
    try:
        from game import rolls as mog_rolls

        stats = mog_rolls.stats_for(raw)
        img_bytes, items = await asyncio.to_thread(annotate_weakspots, raw, stats)
        await cb.message.answer_photo(
            BufferedInputFile(img_bytes, filename="mog_spots.jpg"),
            caption=spots_caption(items, lang),
            parse_mode="HTML",
        )
    except Exception:  # noqa: BLE001
        log.exception("weakspots failed")
        await cb.message.answer(f"💥 {PUBLIC_ERROR}")


@dp.callback_query(F.data == "metrics")
async def on_metrics(cb: CallbackQuery, bot: Bot) -> None:
    """Кнопка 'Замеры (тех)': сырые числа биометрии."""
    from game import i18n as mog_i18n

    lang = await _lang_for(cb.from_user)
    data = _pending_photo(cb.from_user.id)
    if not data:
        await cb.answer(mog_i18n.t(lang, "reroll_expired"), show_alert=True)
        return
    await cb.answer(mog_i18n.t(lang, "metrics_wait"))
    _raw, metrics_text, metrics = data
    title = {
        "ru": "🧬 <b>ТЕХ-ЗАМЕРЫ</b> <i>(под капот)</i>",
        "en": "🧬 <b>TECH METRICS</b> <i>(under the hood)</i>",
        "zh": "🧬 <b>技术数据</b> <i>（内部）</i>",
    }.get(lang, "🧬 <b>ТЕХ-ЗАМЕРЫ</b> <i>(под капот)</i>")
    await cb.message.answer(f"{title}\n{format_metrics_ui(metrics, lang)}", parse_mode="HTML")

async def main() -> None:
    if not TELEGRAM_TOKEN:
        raise SystemExit("Нет TELEGRAM_TOKEN — создай .env по образцу .env.example")
    if not MODEL_API_KEY:
        raise SystemExit("Нет MODEL_API_KEY — возьми на https://z.ai (регистрация по email)")
    bot = Bot(token=TELEGRAM_TOKEN)

    # Инициализируем игровую БД (нужна и для /mog, и для /api/*).
    from game import api as mog_api
    from game import db as mog_db

    from game import backup as mog_backup

    try:
        _restore = await mog_backup.restore_if_needed()
        log.info("db restore: %s", _restore)
    except Exception:  # noqa: BLE001 — бэкап не должен мешать старту
        log.exception("db restore failed")
    await mog_db.init_db()
    try:
        mog_backup.start_backup_loop()
    except Exception:  # noqa: BLE001
        log.exception("backup loop start failed")

    if PUBLIC_BASE_URL:
        # ☁️ Облачный режим (Render и любой хостинг с HTTPS-URL): webhook.
        # Телеграм сам присылает апдейты на URL — держать соединение не надо,
        # переживает сон free-тарифа. Плюс поднимаем Mini App и /api/*.
        # Порядок важен: СНАЧАЛА биндим порт (Render health-check), ПОТОМ Telegram —
        # чтобы сетевой чих Телеграма не ронял весь деплой.
        from aiohttp import web
        from aiogram.webhook.aiohttp_server import SimpleRequestHandler, setup_application

        # Telegram разрешает в secret_token только [A-Za-z0-9_-]{1,256}.
        # Пустой/невалидный WEBHOOK_SECRET (в т.ч. старый дефолт с кириллицей) —
        # молча заменяем случайным валидным, иначе set_webhook падает с Bad Request.
        import re
        import secrets as _secrets

        _raw_secret = os.environ.get("WEBHOOK_SECRET", "").strip()
        if _raw_secret and re.fullmatch(r"[A-Za-z0-9_-]{1,256}", _raw_secret):
            secret = _raw_secret
        else:
            secret = _secrets.token_urlsafe(24)[:32]
            log.warning("WEBHOOK_SECRET пуст/невалиден — сгенерирован случайный, webhook пересоздастся")
        hook_path = f"/webhook/{secret}"
        app = web.Application(client_max_size=16 * 1024 * 1024)

        async def health(_request: object) -> object:
            # Диагностика деплоя: pil=false -> печать «МОГ» и картинки не рисуются.
            try:
                import PIL  # noqa: F401, PLC0415

                pil = True
            except Exception:  # noqa: BLE001
                pil = False
            try:
                bst = mog_backup.status()
            except Exception:  # noqa: BLE001
                bst = {}
            return web.json_response(
                {
                    "ok": True,
                    "pil": pil,
                    "ver": APP_VERSION,
                    "boot": int(time.time() - _START_TS),
                    "upd": _UPD_N,
                    "last_upd": int(time.time() - _UPD_LAST) if _UPD_LAST else -1,
                    "bak_age": bst.get("age", -1),
                    "bak_size": bst.get("last_size", 0),
                    "bak_err": (bst.get("last_err") or "")[:120],
                    "restored": bool((bst.get("restore") or {}).get("restored")),
                }
            )

        app.router.add_get("/", health)  # для Render health-check и cron-job.org анти-сна
        app.router.add_get("/healthz", health)

        # 📄 Юридическая страница: согласие на обработку ПДн / правила / 18+.
        async def legal_page(request: object) -> object:
            from game import legal as mog_legal

            try:
                _lang = str(request.query.get("lang", "ru")).lower()[:2]  # type: ignore[attr-defined]
            except Exception:  # noqa: BLE001
                _lang = "ru"
            if _lang not in ("ru", "en", "zh"):
                _lang = "ru"
            return web.Response(
                text=mog_legal.page_html(base_url=PUBLIC_BASE_URL, lang=_lang),
                content_type="text/html",
            )

        for _path in ("/legal", "/privacy", "/terms", "/consent"):
            app.router.add_get(_path, legal_page)
        SimpleRequestHandler(dispatcher=dp, bot=bot, secret_token=secret).register(
            app, path=hook_path
        )
        # Mini App + игровой API.
        mog_api.register_webapp(app, bot)
        setup_application(app, dp, bot=bot)

        port = int(os.environ.get("PORT", "8080"))
        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, "0.0.0.0", port).start()
        log.info("webhook-режим: %s (порт %d), Mini App: %s/app", PUBLIC_BASE_URL, port, PUBLIC_BASE_URL)

        # Telegram-настройка уже после бинда порта.
        try:
            # drop_pending_updates НЕ ставим: инстанс засыпает, сообщение его
            # будит — и раньше тут же вычищалось вместе с очередью. Теперь оно
            # доходит, пусть и с задержкой на пробуждение.
            await bot.set_webhook(
                f"{PUBLIC_BASE_URL}{hook_path}", secret_token=secret, drop_pending_updates=False
            )
            log.info("webhook установлен: %s%s", PUBLIC_BASE_URL, hook_path)
        except Exception:  # noqa: BLE001
            # Страховка: лучше polling, чем бот, который молчит. Порт уже занят,
            # поэтому / и /app продолжают работать (health-check и мини-апп живы).
            log.exception("set_webhook не удался — переключаюсь на polling, TG не замолчит")
            try:
                await bot.delete_webhook(drop_pending_updates=False)
            except Exception:  # noqa: BLE001, S110
                pass
            await dp.start_polling(bot)
            return

        # Кнопка-меню "открыть MOG" во всех чатах.
        try:
            await bot.set_chat_menu_button(
                menu_button={"type": "web_app", "text": "🎰 MOG", "web_app": {"url": f"{PUBLIC_BASE_URL}/app"}}
            )
        except Exception:  # noqa: BLE001 — кнопка не критична
            log.warning("set_chat_menu_button не удалось", exc_info=True)

        # 🔁 Анти-сон: free-тариф Render усыпляет web-сервис после ~15 мин без
        # ВХОДЯЩИХ запросов (исходящий long-poll не считается). Раз в 10 минут
        # пингуем собственный публичный URL → входящий трафик → инстанс не спит.
        async def _keepalive() -> None:
            import aiohttp

            url = f"{PUBLIC_BASE_URL}/healthz"
            await asyncio.sleep(120)  # дать сервису подняться
            while True:
                try:
                    async with aiohttp.ClientSession() as s:
                        async with s.get(url, timeout=aiohttp.ClientTimeout(total=25)) as r:
                            log.info("keep-alive %s -> %s", url, r.status)
                except Exception:  # noqa: BLE001 — пинг не должен ронять бота
                    log.warning("keep-alive ping не удался", exc_info=True)
                await asyncio.sleep(600)

        asyncio.create_task(_keepalive())
        asyncio.create_task(_duel_sweep(bot))

        await asyncio.Event().wait()  # висим вечно
    else:
        # 💻 Локальный режим: polling, полная биометрия если установлена.
        # Mini App/API тут недоступны (нужен публичный HTTPS).
        await bot.delete_webhook(drop_pending_updates=True)
        log.info(
            "polling-режим, модель=%s @ %s, биометрия=%s",
            MODEL_NAME,
            MODEL_BASE_URL,
            "ON" if BIOMETRY_AVAILABLE else "OFF",
        )
        log.info("Mini App выключен (нет RENDER_EXTERNAL_URL/PUBLIC_URL) — /mog создаёт батлы, но без приложения")
        await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
