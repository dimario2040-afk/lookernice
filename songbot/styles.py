"""Движок стилей для ACE-Step 1.5 (text-to-music с вокалом).

Содержит пресеты жанров с английскими описательными caption'ами (инструменты,
тембр вокала, ритм, продакшн), негативными тегами и русскими подсказками для
LLM-планнера. Имена реальных артистов не используются как единственный промпт:
стиль раскладывается на понятные генератору музыкальные признаки.
"""
from __future__ import annotations

import re

# ------------------------------------------------------------------- пресеты

STYLE_PRESETS: dict[str, dict] = {
    "rammstein": {
        "label": "🤘 Индастриал-метал (Рамштайн-вайб)",
        "ace_caption": (
            "German industrial metal, Neue Deutsche Härte, downtuned distorted guitars, "
            "marching mechanical drums, dark analog synth bass, deep dramatic male baritone "
            "vocals, 130 bpm, dark epic production"
        ),
        "negative": (
            "pop, cheerful disco, bright acoustic guitar, high-pitched female vocals, "
            "EDM festival, rap, lo-fi, comedic children choir"
        ),
        "bpm_min": 110,
        "bpm_max": 150,
        "bpm_default": 130,
        "key_default": "D minor",
        "vocal_default": "male",
        "instructions_ru": (
            "Рубленые императивные фразы, тёмная театральная образность, индустриальные "
            "и металлургические метафоры, короткие строки с жёстким ритмом, повторяющийся "
            "скандируемый припев; можно редкие немецкие вкрапления."
        ),
    },
    "serdyuchka": {
        "label": "💃 Поп-шансон / гоп-поп (Сердючка-вайб)",
        "ace_caption": (
            "Russian pop-chanson, bright brass and accordion, pumping synth bass, dance beat, "
            "expressive theatrical male/female vocals with comic swagger, 125 bpm, "
            "festive 2000s production"
        ),
        "negative": (
            "heavy metal, dark doom, depressive lo-fi, harsh screaming, EDM techno, "
            "sad ballad, acoustic folk"
        ),
        "bpm_min": 115,
        "bpm_max": 140,
        "bpm_default": 125,
        "key_default": "A minor",
        "vocal_default": "auto",
        "instructions_ru": (
            "Куплеты-перечисления, яркий игривый или ироничный припев, бытовые сценки, "
            "простые складные рифмы, можно вставки-выкрики, шутки и обращения к публике; "
            "танцевальный ритм и праздничное настроение."
        ),
    },
    "pop": {
        "label": "✨ Поп",
        "ace_caption": (
            "modern Russian pop song, bright polished synths, punchy drums, catchy chorus hooks, "
            "warm male/female lead vocals, 112 bpm, glossy radio production, uplifting feel"
        ),
        "negative": (
            "harsh screaming, heavy distorted guitars, raw lo-fi noise, dark doom metal, "
            "off-key vocals, long instrumental jam"
        ),
        "bpm_min": 95,
        "bpm_max": 128,
        "bpm_default": 112,
        "key_default": "C major",
        "vocal_default": "auto",
        "instructions_ru": (
            "Простой цепляющий припев, понятные бытовые образы, лёгкий юмор, "
            "повторяющийся хук и светлое настроение."
        ),
    },
    "rap": {
        "label": "🎤 Рэп / хип-хоп",
        "ace_caption": (
            "Russian hip-hop, hard 808 bass, crisp trap hi-hats, punchy snare, dark minor keys, "
            "confident rhythmic male rap vocals, 140 bpm, modern club production, gritty urban energy"
        ),
        "negative": (
            "operatic singing, acoustic folk, bright brass, slow ballad, lo-fi tape hiss, "
            "children choir, country twang"
        ),
        "bpm_min": 120,
        "bpm_max": 160,
        "bpm_default": 140,
        "key_default": "A minor",
        "vocal_default": "male",
        "instructions_ru": (
            "Плотный речитатив, внутренние рифмы, конкретные детали и панчлайны, "
            "уверенный тон, короткий цепляющий хук в припеве."
        ),
    },
    "rock": {
        "label": "🎸 Рок",
        "ace_caption": (
            "Russian rock anthem, driving electric guitars, live bass and drums, gritty "
            "overdriven tone, raw energetic male vocals, 130 bpm, stadium-ready production, "
            "rebellious spirit"
        ),
        "negative": (
            "electronic dance beat, auto-tuned pop vocals, accordion, disco strings, "
            "lo-fi hip-hop, orchestral waltz"
        ),
        "bpm_min": 110,
        "bpm_max": 155,
        "bpm_default": 130,
        "key_default": "E minor",
        "vocal_default": "male",
        "instructions_ru": (
            "Энергичные образы свободы и бунта, сильный припев-клич, живые метафоры, "
            "можно короткие выкрики и повторы в духе стадионного хора."
        ),
    },
    "metal": {
        "label": "🔥 Метал",
        "ace_caption": (
            "heavy metal, sharp riffing electric guitars, double-bass drums, aggressive bass, "
            "powerful screaming male vocals, 150 bpm, loud dense production, intense dark energy"
        ),
        "negative": (
            "pop, acoustic ballad, bright brass, accordion, dance beat, soft whispered vocals, "
            "lo-fi hip-hop, cheerful ukulele"
        ),
        "bpm_min": 130,
        "bpm_max": 180,
        "bpm_default": 150,
        "key_default": "D minor",
        "vocal_default": "male",
        "instructions_ru": (
            "Мрачная эпичная образность, агрессивные метафоры, мощный повторяющийся "
            "припев, короткие рубленые строки и нарастание к финалу."
        ),
    },
    "chanson": {
        "label": "🪗 Шансон",
        "ace_caption": (
            "Russian chanson, acoustic guitar strumming, warm accordion and bayan, simple "
            "walking bass, heartfelt rough male vocals, 100 bpm, nostalgic courtyard production, "
            "bittersweet storytelling mood"
        ),
        "negative": (
            "heavy metal, electronic dance beat, auto-tuned pop vocals, trap hi-hats, "
            "harsh screaming, glossy EDM festival"
        ),
        "bpm_min": 85,
        "bpm_max": 115,
        "bpm_default": 100,
        "key_default": "A minor",
        "vocal_default": "male",
        "instructions_ru": (
            "Простые душевные истории, бытовые детали и диалоги, грустная ирония, "
            "повторяющийся припев-поговорка."
        ),
    },
    "electronic": {
        "label": "🎛 Электроника / синтвейв",
        "ace_caption": (
            "modern electronic dance track, pulsing analog synth bass, bright arpeggios, "
            "four-on-the-floor drums, airy processed vocals, 122 bpm, clean club production, "
            "neon night energy"
        ),
        "negative": (
            "acoustic folk, accordion, raw distorted guitars, country twang, lo-fi tape hiss, "
            "slow acoustic ballad, brass section"
        ),
        "bpm_min": 110,
        "bpm_max": 135,
        "bpm_default": 122,
        "key_default": "F minor",
        "vocal_default": "auto",
        "instructions_ru": (
            "Короткие ритмичные фразы, образы ночного города и неона, "
            "повторяющийся танцевальный хук."
        ),
    },
    "folk": {
        "label": "🪕 Фолк",
        "ace_caption": (
            "Russian folk song, balalaika, acoustic guitar, accordion, tambourine, lively "
            "handclaps, warm expressive male/female vocals, 98 bpm, organic festive production, "
            "village celebration mood"
        ),
        "negative": (
            "heavy metal, electronic dance beat, trap hi-hats, auto-tuned pop vocals, "
            "dark industrial synths, harsh screaming"
        ),
        "bpm_min": 85,
        "bpm_max": 115,
        "bpm_default": 98,
        "key_default": "G major",
        "vocal_default": "auto",
        "instructions_ru": (
            "Образы природы, праздника и деревни, повторы, хоровые подхваты, "
            "простые складные рифмы."
        ),
    },
    "disco": {
        "label": "🪩 Диско",
        "ace_caption": (
            "funky disco groove, slap bass, bright string section, wah-wah guitar, "
            "four-on-the-floor kick, lush male/female vocals, 122 bpm, sparkling retro 1970s "
            "production, dancefloor party energy"
        ),
        "negative": (
            "heavy metal, dark industrial noise, depressive lo-fi, acoustic folk, slow ballad, "
            "harsh screaming, raw garage punk"
        ),
        "bpm_min": 110,
        "bpm_max": 130,
        "bpm_default": 122,
        "key_default": "A minor",
        "vocal_default": "auto",
        "instructions_ru": (
            "Танцевальный ритм, радостные образы вечеринки и танцпола, "
            "повторяющийся припев-хук, лёгкая игривость."
        ),
    },
    "lofi": {
        "label": "🌙 Lo-fi",
        "ace_caption": (
            "chill lo-fi hip-hop beat, dusty vinyl crackle, soft Rhodes piano chords, warm "
            "muted bass, gentle boom-bap drums, hazy sampled vocals, 80 bpm, cozy late-night "
            "study production"
        ),
        "negative": (
            "loud distorted guitars, heavy metal, EDM festival drop, bright brass, "
            "aggressive screaming, fast tempo, harsh digital clipping"
        ),
        "bpm_min": 70,
        "bpm_max": 90,
        "bpm_default": 80,
        "key_default": "D major",
        "vocal_default": "auto",
        "instructions_ru": (
            "Спокойные уютные образы, ночь, дождь, чай, простые искренние мысли, "
            "медленный ритм, минимум пафоса."
        ),
    },
}

# ------------------------------------------------------- словари для caption'ов

# Настроение → английские прилагательные. Для "auto" подсказка не добавляется.
mood_to_en: dict[str, str] = {
    "fun": "cheerful upbeat",
    "sad": "melancholic emotional",
    "angry": "aggressive angry",
    "epic": "epic cinematic",
    "absurd": "absurd comedic",
    "auto": "expressive",
}

# Вокал → английская пометка для caption'а.
vocal_to_en: dict[str, str] = {
    "male": "male vocals",
    "female": "female vocals",
    "instrumental": "instrumental, no vocals",
    "auto": "vocals",
}

# Коды жанров бота → ключ пресета.
GENRE_TO_STYLE: dict[str, str] = {
    "auto": "",
    "pop": "pop",
    "rap": "rap",
    "rock": "rock",
    "metal": "metal",
    "chanson": "chanson",
    "electronic": "electronic",
    "folk": "folk",
    "disco": "disco",
    "lofi": "lofi",
    "industrial": "rammstein",
    "chansonpop": "serdyuchka",
}

# Языки текста → английское название для тега "<language> lyrics".
_LANG_TO_EN: dict[str, str] = {
    "ru": "russian",
    "en": "english",
    "uk": "ukrainian",
    "ua": "ukrainian",
    "de": "german",
    "fr": "french",
    "es": "spanish",
    "it": "italian",
    "pl": "polish",
    "kk": "kazakh",
    "tr": "turkish",
    "ja": "japanese",
    "ko": "korean",
    "zh": "chinese",
}

# Ключевые слова в теме запроса → стиль. Проверяются по порядку.
_TOPIC_KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "rammstein",
        (
            "рамштайн",
            "rammstein",
            "индастриал",
            "industrial",
            "neue deutsche",
            "металл-марш",
            "металл марш",
            "метал-марш",
            "метал марш",
            "новой немецкой",
        ),
    ),
    (
        "serdyuchka",
        (
            "сердючк",
            "serduchka",
            "serdyuchka",
            "верка",
            "верку",
            "верки",
            "гоп-поп",
            "гоп поп",
            "гоп-шансон",
            "поп-шансон",
            "поп шансон",
            "шансон-поп",
            "шансон поп",
            "гопник",
        ),
    ),
    ("rap", ("хип-хоп", "хип хоп", "hip-hop", "hip hop", "рэп", "трэп", "trap")),
    ("metal", ("метал", "metal", "thrash", "трэш", "дэт-метал", "death metal", "heavy metal")),
    ("rock", ("rock", "панк", "punk", "рок-н-ролл", "рокер")),
    ("chanson", ("шансон", "chanson", "блатн", "блатняк")),
    (
        "electronic",
        (
            "электрон",
            "electronic",
            "синтвейв",
            "synthwave",
            "техно",
            "techno",
            "хаус",
            "house",
            "edm",
            "транс",
            "trance",
            "клубн",
        ),
    ),
    ("folk", ("фолк", "folk", "народн", "балалайк", "кантри", "country", "частушк")),
    ("disco", ("диско", "disco", "фанк", "funk", "дискотек")),
    ("lofi", ("lo-fi", "lo fi", "lofi", "лоу-фай", "лоу фай", "лоуфай", "лофай", "чилл", "chill")),
    ("pop", ("поп-музык", "попса", "попсов", "эстрад", "pop")),
)

# Отдельные короткие слова, для которых нужны границы слова.
_TOPIC_REGEX: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("rap", re.compile(r"\brap\b")),
    ("rock", re.compile(r"(?<![а-яa-z])рок(?![а-яa-z])")),
    ("rock", re.compile(r"(?<![а-яa-z])рок-")),
    ("pop", re.compile(r"(?<![а-яa-z])поп(?![а-яa-z])")),
    ("pop", re.compile(r"(?<![а-яa-z])поп-")),
)


def _normalize_topic(topic: str) -> str:
    """Приводит тему к нижнему регистру и убирает лишние пробелы."""
    text = (topic or "").lower().replace("ё", "е")
    return re.sub(r"\s+", " ", text).strip()


def _match_topic(style: str, text: str) -> bool:
    """Проверяет, упоминается ли стиль в нормализованном тексте темы."""
    for key, markers in _TOPIC_KEYWORDS:
        if key != style:
            continue
        if any(marker in text for marker in markers):
            return True
    for key, rx in _TOPIC_REGEX:
        if key == style and rx.search(text):
            return True
    return False


def detect_style(
    topic: str = "",
    genre: str = "",
    mood: str = "",
    vocal: str = "",
    llm_style: str = "",
) -> str:
    """Определяет ключ стиля: llm_style → genre → ключевые слова темы → pop.

    mood и vocal принимаются для совместимости сигнатуры и на выбор стиля
    не влияют.
    """
    # 1) Явный выбор LLM-планнера (ключ пресета или genre-код).
    candidate = (llm_style or "").strip().lower()
    if candidate in STYLE_PRESETS:
        return candidate
    mapped = GENRE_TO_STYLE.get(candidate, "")
    if mapped:
        return mapped

    # 2) Жанр из меню бота.
    genre_key = (genre or "").strip().lower()
    mapped = GENRE_TO_STYLE.get(genre_key, "")
    if mapped:
        return mapped

    # 3) Ключевые слова в теме запроса.
    text = _normalize_topic(topic)
    if text:
        for key, _markers in _TOPIC_KEYWORDS:
            if _match_topic(key, text):
                return key

    # 4) Значение по умолчанию.
    return "pop"


def _resolve_preset(style_key: str) -> tuple[str, dict]:
    """Возвращает (ключ, пресет) с фолбэками на genre-код и pop."""
    key = (style_key or "").strip().lower()
    if key in STYLE_PRESETS:
        return key, STYLE_PRESETS[key]
    mapped = GENRE_TO_STYLE.get(key, "")
    if mapped in STYLE_PRESETS:
        return mapped, STYLE_PRESETS[mapped]
    return "pop", STYLE_PRESETS["pop"]


def _tokens(text: str) -> list[str]:
    """Слова текста в нижнем регистре без краевой пунктуации."""
    return [part.lower() for part in re.findall(r"[A-Za-zА-Яа-яЁё0-9]+(?:[/'’\-][A-Za-zА-Яа-яЁё0-9]+)*", text)]


def _add_phrase(
    clauses: list[str],
    seen: set[str],
    caption_lower: list[str],
    phrase: str,
) -> None:
    """Добавляет фразу-тег, если она ещё не встречалась в caption'е.

    Полностью совпадающие (по словам) фразы пропускаются, а частично
    совпадающие добавляются целиком, чтобы не рвать осмысленные теги
    вроде "russian lyrics" или "no vocals".
    """
    cleaned = re.sub(r"\s+", " ", phrase.strip(" ,;:")).strip()
    if not cleaned:
        return
    low = cleaned.lower()
    if low in caption_lower[0]:
        return
    tokens = _tokens(cleaned)
    if not tokens or all(tok in seen for tok in tokens):
        return
    clauses.append(cleaned)
    seen.update(tokens)
    caption_lower[0] = f"{caption_lower[0]}, {low}"


def build_ace_caption(
    *,
    style_key: str,
    mood: str = "auto",
    vocal: str = "auto",
    language: str = "ru",
    extra: str = "",
    bpm: int | None = None,
) -> str:
    """Собирает английский caption для ACE-Step (≤ 480 символов).

    Берёт ace_caption пресета, подставляет bpm, добавляет настроение, вокал,
    язык текста и extra, не повторяя уже добавленные фразы-теги.
    """
    _key, preset = _resolve_preset(style_key)
    base = str(preset.get("ace_caption") or "").strip()

    # Темп: если передан явно — заменяем существующий "<N> bpm" в пресете.
    if bpm is not None:
        bpm_int = int(max(40, min(220, int(bpm))))
        if re.search(r"\b\d{2,3}\s*bpm\b", base):
            base = re.sub(r"\b\d{2,3}\s*bpm\b", f"{bpm_int} bpm", base, count=1)
        else:
            base = f"{base}, {bpm_int} bpm"

    clauses: list[str] = [part.strip() for part in base.split(",") if part.strip()]
    seen: set[str] = set(_tokens(base))
    caption_lower: list[str] = [base.lower()]

    # Настроение (auto — не навязываем).
    mood_key = (mood or "auto").strip().lower()
    if mood_key not in ("", "auto"):
        mood_en = mood_to_en.get(mood_key, "")
        if mood_en:
            _add_phrase(clauses, seen, caption_lower, mood_en)

    # Вокал (auto — оставляем описание из пресета).
    vocal_key = (vocal or "auto").strip().lower()
    if vocal_key and vocal_key != "auto":
        vocal_en = vocal_to_en.get(vocal_key, "")
        if vocal_en:
            for part in vocal_en.split(","):
                _add_phrase(clauses, seen, caption_lower, part)

    # Язык текста: для инструментала вокальных тегов не добавляем.
    lang_key = (language or "").strip().lower()
    if lang_key and lang_key != "auto" and vocal_key != "instrumental":
        lang_en = _LANG_TO_EN.get(lang_key, lang_key)
        _add_phrase(clauses, seen, caption_lower, f"{lang_en} lyrics")

    # Продакшн/микс: то, что Suno обычно делает «из коробки» — читаемый
    # вокал на переднем плане, полированный микс и динамический припев.
    if vocal_key == "instrumental":
        boost = ("polished radio-ready instrumental mix", "layered textures", "dynamic crescendo")
    else:
        boost = (
            "clear intelligible lead vocal upfront",
            "polished radio-ready mix",
            "layered harmonies",
            "crescendo into big chorus",
        )
    for part in boost:
        _add_phrase(clauses, seen, caption_lower, part)

    # Дополнительные пожелания пользователя/планнера.
    extra_text = re.sub(r"\s+", " ", str(extra or "").strip())
    if extra_text:
        for part in extra_text.split(","):
            _add_phrase(clauses, seen, caption_lower, part)

    caption = ", ".join(clauses)
    return clamp_caption(caption, 480)


def style_hint_for_llm(genre: str = "", topic: str = "") -> str:
    """Краткая русская подсказка по тексту для LLM-планнера.

    Использует instructions_ru найденного стиля; для pop/авто возвращает "".
    """
    key = detect_style(topic=topic, genre=genre)
    if key == "pop":
        return ""
    return str(STYLE_PRESETS[key].get("instructions_ru") or "")


def bpm_for_style(style_key: str, rng_value: float | None = None) -> int:
    """Темп для стиля: дефолт или детерминированный разброс по rng_value 0..1."""
    _key, preset = _resolve_preset(style_key)
    bpm_min = int(preset["bpm_min"])
    bpm_max = int(preset["bpm_max"])
    default = int(preset["bpm_default"])
    if rng_value is None:
        return max(bpm_min, min(bpm_max, default))
    try:
        value = float(rng_value)
    except (TypeError, ValueError):
        value = 0.5
    value = max(0.0, min(1.0, value))
    bpm = int(round(bpm_min + (bpm_max - bpm_min) * value))
    return max(bpm_min, min(bpm_max, bpm))


def clamp_caption(text: str, limit: int = 512) -> str:
    """Нормализует пробелы и обрезает caption до limit символов.

    Старается резать по запятой или пробелу, чтобы не оставлять рваный тег.
    """
    cleaned = re.sub(r"\s+", " ", str(text or "").strip())
    if limit <= 0:
        return ""
    if len(cleaned) <= limit:
        return cleaned
    cut = cleaned[:limit]
    comma = cut.rfind(",")
    if comma >= int(limit * 0.5):
        return cut[:comma].rstrip(" ,;:")
    space = cut.rfind(" ")
    if space > 0:
        return cut[:space].rstrip(" ,;:")
    return cut.rstrip(" ,;:")
