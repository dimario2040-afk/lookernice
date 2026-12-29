"""Генерация текста песни через бесплатный водопад OpenAI-совместимых LLM.

Провайдеры те же, что у основного бота (Groq, Gemini, z.ai, OpenRouter,
AIHubMix, DashScope). Если все молчат/упали — детерминированный шаблонный
автор, чтобы бот всё равно ответил песней.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import random
import re
import time
from dataclasses import dataclass
from typing import Any

import aiohttp

log = logging.getLogger("songbot.llm")

PRESETS = (
    "pop",
    "rap",
    "rock",
    "metal",
    "chanson",
    "electronic",
    "folk",
    "disco",
    "lofi",
)

GENRE_TO_PRESET = {
    "auto": "",
    "pop": "pop",
    "rap": "rap",
    "rock": "rock",
    "metal": "metal",
    "industrial": "metal",
    "chanson": "chanson",
    "chansonpop": "chanson",
    "electronic": "electronic",
    "folk": "folk",
    "disco": "disco",
    "lofi": "lofi",
}

MOOD_RU = {
    "auto": "на усмотрение автора",
    "fun": "весёлое, яркое",
    "sad": "грустное, меланхоличное",
    "angry": "злое, агрессивное",
    "epic": "эпичное, торжественное",
    "absurd": "абсурдное, комичное, трешовое",
}

GENRE_RU = {
    "auto": "на усмотрение автора",
    "pop": "поп",
    "rap": "рэп / хип-хоп",
    "rock": "рок",
    "metal": "метал",
    "industrial": "индастриал-метал (в духе Рамштайна: маршевый ритм, тяжёлые гитары, тёмная электроника, низкий драматичный вокал)",
    "chanson": "шансон",
    "chansonpop": "поп-шансон / эстрада (в духе Верки Сердючки: яркая эстрада, гармошка, синты, игривый артистичный вокал)",
    "electronic": "электроника / синтвейв",
    "folk": "фолк",
    "disco": "диско",
    "lofi": "lo-fi",
}

VOCAL_RU = {
    "auto": "на усмотрение автора",
    "male": "мужской вокал",
    "female": "женский вокал",
    "instrumental": "инструментал без вокала",
}

_STYLE_TO_PRESET = (
    ("рэп", "rap"), ("хип-хоп", "rap"), ("хип хоп", "rap"), ("rap", "rap"), ("trap", "rap"),
    ("рамштайн", "metal"), ("rammstein", "metal"), ("индастриал", "metal"), ("industrial", "metal"),
    ("метал", "metal"), ("metal", "metal"), ("рок", "rock"), ("rock", "rock"), ("панк", "rock"),
    ("сердючк", "chanson"), ("serduchka", "chanson"), ("поп-шансон", "chanson"), ("гоп-поп", "chanson"),
    ("шансон", "chanson"), ("chanson", "chanson"),
    ("электрон", "electronic"), ("синт", "electronic"), ("techno", "electronic"),
    ("house", "electronic"), ("electronic", "electronic"),
    ("фолк", "folk"), ("folk", "folk"), ("кантри", "folk"), ("баллад", "folk"),
    ("диско", "disco"), ("disco", "disco"), ("фанк", "disco"),
    ("lo-fi", "lofi"), ("lo fi", "lofi"), ("lofi", "lofi"),
    ("поп", "pop"), ("pop", "pop"),
)

_DISALLOWED = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"секс\w*\s+с\s+(малолет|несовершеннолет|детьми|реб[её]нком)",
        r"child\s*(porn|sex)",
        r"цп\s*\/?\s*педофил",
        r"как\s+сделать\s+(бомб|взрывчатк)",
        r"как\s+сделать\s+теракт",
        r"инструкци\w*\s+по\s+изготовлению\s+(оружия|наркотик)",
        r"призыв\w*\s+к\s+(убийству|терроризму|насилию)",
        r"свергнуть\s+власть",
        r"разж[её]г\w*\s+(межнац|межрелиг|розн)",
    )
]


class PlanRefusal(Exception):
    """Запрос отклонён (модерация/LLM отказался)."""


@dataclass
class SongPlan:
    title: str
    style: str
    lyrics: str
    preset: str
    bpm: int
    key: str
    instrumental: bool
    source: str = "llm"  # llm | fallback
    # Доп. поля для ACE-Step 1.5 («своё суно»); со старыми провайдерами совместимы.
    ace_caption: str = ""   # англ. описание звучания (жанр/инструменты/тембр/продакшн)
    language: str = "ru"    # ISO-код языка вокала
    duration: float = 0.0   # целевая длительность, сек (0 = авто)
    style_key: str = ""     # rammstein | serdyuchka | pop | rap | ...


def is_disallowed(topic: str) -> str | None:
    text = topic or ""
    for rx in _DISALLOWED:
        if rx.search(text):
            return "Такие темы я не берусь сочинять. Попробуй другую."
    return None


# ------------------------------------------------------------------ провайдеры


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def _targets() -> list[tuple[str, str, str]]:
    """Список (label, base_url, model) в порядке приоритета."""
    providers: list[tuple[str, str, str]] = [
        (
            "groq",
            _env("GROQ_BASE_URL", "https://api.groq.com/openai/v1"),
            "GROQ_API_KEY",
            _env("SONGBOT_GROQ_MODELS") or _env("GROQ_MODELS") or "qwen/qwen3.8-27b",
        ),
        (
            "gemini",
            _env("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/"),
            "GEMINI_API_KEY",
            _env("SONGBOT_GEMINI_MODELS")
            or _env("GEMINI_MODELS")
            or "gemini-3.8-flash,gemini-flash-latest",
        ),
        (
            "zhipu",
            _env("MODEL_BASE_URL", "https://open.bigmodel.cn/api/paas/v4"),
            "MODEL_API_KEY",
            ",".join(
                dict.fromkeys(
                    [_env("MODEL_NAME", "glm-4.6-flash")]
                    + [m.strip() for m in _env("MODEL_FALLBACKS").split(",") if m.strip()]
                )
            ),
        ),
        (
            "openrouter",
            _env("OPENROUTER_BASE_URL", "https://openrouter.ai/api/v1"),
            "OPENROUTER_API_KEY",
            _env("SONGBOT_OPENROUTER_MODELS")
            or _env("OPENROUTER_MODELS")
            or "google/gemma-4-31b-it:free,google/gemma-4-26b-a4b-it:free,thinkingmachines/inkling:free",
        ),
        (
            "aihubmix",
            _env("AIHUBMIX_BASE_URL", "https://aihubmix.com/v1"),
            "AIHUBMIX_API_KEY",
            _env("SONGBOT_AIHUBMIX_MODELS") or _env("AIHUBMIX_MODELS") or "gpt-4o-mini",
        ),
        (
            "dashscope",
            _env("DASHSCOPE_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
            "DASHSCOPE_API_KEY",
            _env("SONGBOT_DASHSCOPE_MODELS") or "qwen-plus,qwen-turbo",
        ),
    ]
    out: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str]] = set()
    for label, base, key_env, models_csv in providers:
        key = os.getenv(key_env, "").strip()
        base = base.strip()
        if not key or "://" not in base:
            continue
        for model in (m.strip() for m in models_csv.split(",")):
            if not model or (label, model) in seen:
                continue
            seen.add((label, model))
            out.append((label, base.rstrip("/"), model))
    return out


def _key_for(label: str) -> str:
    mapping = {
        "groq": "GROQ_API_KEY",
        "gemini": "GEMINI_API_KEY",
        "zhipu": "MODEL_API_KEY",
        "openrouter": "OPENROUTER_API_KEY",
        "aihubmix": "AIHUBMIX_API_KEY",
        "dashscope": "DASHSCOPE_API_KEY",
    }
    return os.getenv(mapping.get(label, ""), "").strip()


_SYSTEM_PROMPT = """Ты — автор песен, автор текста и музыкальный продюсер. По запросу пользователя придумай законченную песню.

Верни СТРОГО один JSON-объект без markdown-обёртки и без комментариев:
{
  "title": "название, до 60 символов",
  "style": "описание звучания на английском для генератора музыки: жанр, настроение, темп, инструменты, тип вокала; до 180 символов; без имён реальных артистов",
  "lyrics": "текст песни с АНГЛИЙСКИМИ метатегами секций в квадратных скобках: [Intro], [Verse 1], [Pre-Chorus], [Chorus], [Verse 2], [Chorus], [Bridge], [Outro]. 2 куплета по 4 строки, предприпев 2 строки, припев 4-6 строк, бридж 2-4 строки, outro 2 строки. В круглых скобках () — только короткие бэки/вокализации ((О-о-о), (эй!), (hey!)) или английские пометки продюсера ((guitar riff), (crowd chanting), (fade out)); никаких русских ремарок вроде (скандировать). Текст — строго на языке запроса (по умолчанию русский); до 2400 символов",
  "preset": "один из: pop, rap, rock, metal, chanson, electronic, folk, disco, lofi",
  "style_key": "один из: rammstein, serdyuchka, pop, rap, rock, metal, chanson, electronic, folk, disco, lofi",
  "ace_caption": "детальное описание звучания на английском для ACE-Step 1.5: жанр, инструменты, тембр и манера вокала, характер ритма/грува, динамика аранжировки, продакшн и микс (clear upfront lead vocal, polished mix, wide stereo, layered harmonies); 25-45 слов; без имён реальных артистов",
  "language": "ISO-код языка вокала: ru, en, de, ...",
  "duration": 120,
  "bpm": 110,
  "key": "A minor",
  "instrumental": false
}

Правила качества:
- Песня строго про запрос пользователя. Ситуация, герой и предметы из запроса должны быть узнаваемы в каждом куплете и в припеве. Не подменяй тему абстрактными образами и шаблонными песнями «про огонь и судьбу»: используй конкретные детали запроса (кто, где, что делает, что чувствует). Примеры в этом промпте — НЕ темы для песни.
- Избегай пустых клише, если они не следуют из запроса (абстрактные «пламя», «сталь», «судьба», «бездна»). Вместо них — конкретные бытовые детали: предметы, звуки, действия, имена, запахи, реплики.
- Пиши как живой автор: грамматически правильный русский, естественные рифмы и ровный слог (6–11 слогов в строке), законченные мысли. Никаких выдуманных слов, кривых рифм («расплав — тальк») и обрубленных строк. НЕ пиши в тексте счёт слогов, номера строк и служебные пометки вроде «(10)» — только сами слова песни, метатеги секций и бэки.
- Припев — короткий (2–4 строки), запоминающийся, с повторяющимся хуком и той же темой. Предприпев нагнетает. Куплеты двигают историю: завязка → развитие → развязка.
- Можно смешно, дерзко, иронично — но осмысленно и по теме.
- Для instrumental=true сделай lyrics пустой строкой "", а style опиши как инструментальную композицию.
- Стиль (style) пиши по-английски, даже если текст русский. Метатеги секций — только английские.
- Если в запросе просят «как Рамштайн / индастриал» — style_key=rammstein, тяжёлый маршевый индастриал-метал, низкий драматичный мужской вокал, рубленые императивы, тёмная театральная образность, скандируемый припев; если «как Сердючка / поп-шансон / весёлая эстрада» — style_key=serdyuchka, яркая эстрада с гармошкой и синтами, игривый артистичный вокал, бытовые сценки, ирония. В ace_caption описывай инструменты, тембр и продакшн, НЕ имена артистов.
- language — язык текста песни; duration — реалистичная длительность в секундах (60–180), обычно 100–150.
- Не упоминай реальных людей в оскорбительном/клеветническом ключе; не копируй тексты существующих песен.
- Если запрос запрещён (секс с несовершеннолетними, инструкции по оружию/взрывчатке/терроризму, призывы к насилию/ненависти), верни {"refusal": "короткая причина на русском"}.
- Никаких пояснений вокруг JSON."""


def _user_prompt(topic: str, mood: str, genre: str, vocal: str) -> str:
    hint = ""
    try:
        from . import styles as _styles

        hint = _styles.style_hint_for_llm(genre, topic)
    except Exception:  # noqa: BLE001
        hint = ""
    extra = f"Подсказка по стилю: {hint}\n" if hint else ""
    return (
        f"Запрос: {topic}\n"
        f"Настроение: {MOOD_RU.get(mood, mood or 'авто')}\n"
        f"Жанр: {GENRE_RU.get(genre, genre or 'авто')}\n"
        f"Вокал: {VOCAL_RU.get(vocal, vocal or 'авто')}\n"
        f"{extra}"
        "Придумай песню и верни JSON."
    )


def _extract_json(text: str) -> dict[str, Any] | None:
    if not text:
        return None
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        obj = json.loads(cleaned)
        if isinstance(obj, dict):
            return obj
    except ValueError:
        pass
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end > start:
        chunk = cleaned[start : end + 1]
        try:
            obj = json.loads(chunk)
            if isinstance(obj, dict):
                return obj
        except ValueError:
            # Иногда модель оставляет висячие запятые.
            chunk2 = re.sub(r",\s*([}\]])", r"\1", chunk)
            try:
                obj = json.loads(chunk2)
                if isinstance(obj, dict):
                    return obj
            except ValueError:
                return None
    return None


def _guess_preset(genre: str, style: str) -> str:
    p = GENRE_TO_PRESET.get(genre or "auto", "")
    if p:
        return p
    low = (style or "").lower()
    for marker, preset in _STYLE_TO_PRESET:
        if marker in low:
            return preset
    return "pop"


def _contains_cyrillic(text: str) -> bool:
    return bool(re.search(r"[а-яё]", text or "", re.IGNORECASE))


def _coerce_language(raw: Any, lyrics: str, topic: str) -> str:
    lang = str(raw or "").strip().lower().replace("_", "-")
    if re.fullmatch(r"[a-z]{2}", lang):
        return lang
    if _contains_cyrillic(lyrics) or _contains_cyrillic(topic):
        return "ru"
    return "en"


def _estimate_duration(lyrics: str, instrumental: bool) -> float:
    """Грубая оценка длительности по числу слов (русский вокал ~1.6 слов/сек)."""
    words = len(re.findall(r"\S+", lyrics or ""))
    if instrumental or words == 0:
        return 45.0
    return float(max(35, min(240, round(20 + words / 1.6))))


_SECTION_TAGS = (
    (r"куплет", "Verse"),
    (r"предприпев|пред-припев|пре-хорус|pre[- ]?chorus", "Pre-Chorus"),
    (r"припев|chorus", "Chorus"),
    (r"бридж|bridge", "Bridge"),
    (r"интро|intro", "Intro"),
    (r"аутро|outro", "Outro"),
    (r"соло|solo", "Solo"),
    (r"инструментал\w*|instrumental", "Instrumental"),
    (r"финал|концовка|ending", "Outro"),
)


def _strip_syllable_notes(lyrics: str) -> str:
    """Убирает служебные пометки числа слогов в конце строк: ``(10)``, ``(11)``."""
    return re.sub(r"[ \t]*\(\d{1,2}\)[ \t]*(?=\r?\n|$)", "", lyrics or "")


def _normalize_section_tags(lyrics: str) -> str:
    """Переводит русские метатеги секций ``[Куплет 1]`` в английские ``[Verse 1]``.

    ACE-Step обучен на английских тегах структуры; LLM иногда всё равно
    отвечает по-русски, поэтому чиним это перед генерацией.
    """
    def repl(match: re.Match[str]) -> str:
        inner = match.group(1).strip()
        low = inner.lower()
        num = re.search(r"\d+", inner)
        for pattern, en in _SECTION_TAGS:
            if re.search(pattern, low):
                return f"[{en}{' ' + num.group(0) if num else ''}]"
        return match.group(0)

    return re.sub(r"\[([^\[\]\n]{1,32})\]", repl, lyrics or "")


def _coerce_plan(raw: dict[str, Any], topic: str, mood: str, genre: str, vocal: str) -> SongPlan | None:
    if raw.get("refusal"):
        raise PlanRefusal(str(raw["refusal"])[:300])
    title = str(raw.get("title") or "").strip()
    style = str(raw.get("style") or "").strip()
    lyrics = str(raw.get("lyrics") or "").strip()
    if not title or not style:
        return None
    raw_instr = raw.get("instrumental")
    if isinstance(raw_instr, str):
        raw_instr = raw_instr.strip().lower() in ("1", "true", "yes", "да")
    instrumental = bool(raw_instr) or vocal == "instrumental"
    if instrumental:
        lyrics = lyrics if lyrics and lyrics != '""' else ""
    if not instrumental and len(lyrics) < 20:
        return None
    if lyrics:
        lyrics = _normalize_section_tags(_strip_syllable_notes(lyrics))
    title = title[:80]
    style = style[:200]
    lyrics = lyrics[:4000]
    try:
        bpm = int(float(raw.get("bpm", 110)))
    except (TypeError, ValueError):
        bpm = 110
    bpm = max(60, min(190, bpm))
    key = str(raw.get("key") or "").strip()[:20] or "A minor"
    preset = str(raw.get("preset") or "").strip().lower()
    if preset not in PRESETS:
        preset = _guess_preset(genre, style)

    style_key = ""
    ace_caption = ""
    try:
        from . import styles as _styles
    except Exception:  # noqa: BLE001
        _styles = None

    if _styles is not None:
        style_key = _styles.detect_style(
            topic=topic,
            genre=genre,
            mood=mood,
            vocal=vocal,
            llm_style=str(raw.get("style_key") or ""),
        )
    language = _coerce_language(raw.get("language"), lyrics, topic)
    try:
        dur = float(raw.get("duration") or 0)
    except (TypeError, ValueError):
        dur = 0.0
    if dur <= 0:
        dur = _estimate_duration(lyrics, instrumental)
    duration = float(max(15.0, min(300.0, dur)))

    raw_caption = str(raw.get("ace_caption") or "").strip()
    if raw_caption:
        ace_caption = (
            _styles.clamp_caption(raw_caption) if _styles is not None else raw_caption[:500]
        )
    elif _styles is not None:
        ace_caption = _styles.build_ace_caption(
            style_key=style_key or "pop",
            mood=mood,
            vocal=vocal,
            language=language,
            extra=style,
            bpm=bpm,
        )
    else:
        ace_caption = style[:500]

    return SongPlan(
        title=title,
        style=style,
        lyrics=lyrics,
        preset=preset,
        bpm=bpm,
        key=key,
        instrumental=instrumental,
        source="llm",
        ace_caption=ace_caption,
        language=language,
        duration=duration,
        style_key=style_key,
    )


async def _call_target(
    session: aiohttp.ClientSession,
    label: str,
    base: str,
    model: str,
    messages: list[dict[str, str]],
    timeout: float,
) -> dict[str, Any] | None:
    key = _key_for(label)
    if not key:
        return None
    url = f"{base}/chat/completions"
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": 0.9,
        "max_tokens": 1200,
        "stream": False,
    }
    if "gpt-oss" in model.lower():
        # Иначе reasoning съедает весь лимит токенов и content приходит пустым.
        payload["reasoning_effort"] = "low"
        payload["max_tokens"] = 4000
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/",
        "X-Title": "SongBot",
    }
    try:
        async with session.post(
            url, json=payload, headers=headers, timeout=aiohttp.ClientTimeout(total=timeout)
        ) as resp:
            if resp.status != 200:
                body = (await resp.text())[:300]
                log.info("LLM %s/%s -> HTTP %s: %s", label, model, resp.status, body.replace("\n", " "))
                return None
            data = await resp.json(content_type=None)
    except Exception as exc:  # noqa: BLE001
        log.info("LLM %s/%s ошибка: %s", label, model, exc)
        return None
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError):
        log.info("LLM %s/%s: неожиданный ответ", label, model)
        return None
    if isinstance(content, list):
        # Некоторые провайдеры отдают content частями.
        content = "".join(
            str(part.get("text", "")) for part in content if isinstance(part, dict)
        )
    return _extract_json(str(content or ""))


_EDITOR_PROMPT = """Ты — музыкальный редактор. Тебе дают песню (JSON с полями title, style, lyrics, preset, style_key, ace_caption, language, duration, bpm, key, instrumental) и тему заказа. Твоя работа — сделать её лучше перед генерацией музыки (ACE-Step), НЕ переписывая с нуля.

Что правим:
- lyrics: убери грамматические ошибки, выдуманные слова, кривые рифмы и обрубленные строки; замени абстрактные клише на конкретные детали из темы заказа. Ситуация и герой из темы заказа должны быть узнаваемы в куплетах и припеве. Если черновик уже хороший — только слегка отшлифуй, не переписывай его в другую песню.
- Язык лирики НЕ меняй (если тема и текст русские — текст остаётся русским).
- Структура лирики: АНГЛИЙСКИЕ метатеги секций [Intro], [Verse 1], [Pre-Chorus], [Chorus], [Verse 2], [Chorus], [Bridge], [Outro]. 2 куплета, предприпев, припев, бридж, outro. В круглых скобках () — только короткие бэки/вокализации ((О-о-о), (эй!), (hey!)) или английские пометки продюсера ((guitar riff), (fade out)); никаких русских ремарок вроде (скандировать).
- Рифма естественная, строки ровные (6–11 слогов), припев короткий и цепкий с повтором хука. Не добавляй в текст счёт слогов, номера строк и служебные пометки вроде «(10)». Исправляй опечатки и нелепые слова (например, «торкаю» → «трогаю»).
- ace_caption: по-английски, жанр, инструменты, тембр вокала, ритм/грув, динамика, продакшн и микс (clear upfront lead vocal, polished mix, wide stereo, layered harmonies). Без имён реальных артистов. 25-45 слов.
- Сохрани тему, язык, preset, style_key, bpm, key, instrumental, примерную duration. Название можно сделать цепче, но оно должно быть про тему.

Верни СТРОГО один JSON-объект с теми же полями, без комментариев. Если текст совсем неприемлем — верни {"refusal": "короткая причина"}.
"""


async def _refine_with_editor(
    session: aiohttp.ClientSession,
    label: str,
    base: str,
    model: str,
    plan: SongPlan,
    topic: str,
    mood: str,
    genre: str,
    vocal: str,
    timeout: float,
) -> SongPlan | None:
    """Второй проход LLM-редактора: лирика/капшен получше (writer → editor)."""
    if timeout < 2.0:
        return None
    draft = {
        "title": plan.title,
        "style": plan.style,
        "lyrics": plan.lyrics,
        "preset": plan.preset,
        "style_key": plan.style_key,
        "ace_caption": plan.ace_caption,
        "language": plan.language,
        "duration": plan.duration,
        "bpm": plan.bpm,
        "key": plan.key,
        "instrumental": plan.instrumental,
    }
    messages = [
        {"role": "system", "content": _EDITOR_PROMPT},
        {
            "role": "user",
            "content": (
                f"Тема заказа: {topic}\n"
                f"Настроение: {MOOD_RU.get(mood, mood or 'авто')}\n"
                f"Жанр: {GENRE_RU.get(genre, genre or 'авто')}\n"
                f"Вокал: {VOCAL_RU.get(vocal, vocal or 'авто')}\n\n"
                f"Исходный JSON:\n{json.dumps(draft, ensure_ascii=False)}"
            ),
        },
    ]
    raw = await _call_target(session, label, base, model, messages, timeout)
    if raw is None:
        return None
    refined = _coerce_plan(raw, topic, mood, genre, vocal)
    if refined is None:
        return None
    refined.source = f"{plan.source}+polish"
    return refined


def _apply_custom_lyrics(plan: SongPlan, custom_lyrics: str) -> SongPlan:
    """Подставить пользовательские стихи (как есть, с нормализацией тегов).

    LLM при этом всё равно оформляет название/стиль/caption; здесь мы
    фиксируем текст, язык вокала и оценку длительности под него.
    """
    text = _normalize_section_tags(_strip_syllable_notes(custom_lyrics or "")).strip()
    if not text:
        return plan
    text = text[:4000]
    plan.lyrics = text
    plan.language = _coerce_language(None, text, plan.title or "")
    if not plan.instrumental:
        plan.duration = _estimate_duration(text, False)
    return plan


async def generate_plan(
    topic: str, mood: str, genre: str, vocal: str, *, custom_lyrics: str = ""
) -> SongPlan:
    """Генерирует план песни. Бросает PlanRefusal на запрещённый запрос.

    custom_lyrics — готовые стихи пользователя: LLM оформляет только метаданные
    (название/стиль/ace_caption/...), а текст остаётся ровно пользовательским.
    """
    refusal = is_disallowed(topic)
    if refusal:
        raise PlanRefusal(refusal)
    custom = (custom_lyrics or "").strip()
    if custom:
        log.info("Текст песни: пользовательские стихи (%d симв.)", len(custom))

    targets = _targets()
    if targets:
        deadline = time.monotonic() + max(5.0, float(os.getenv("SONGBOT_LLM_DEADLINE", "45")))
        timeout = max(3.0, float(os.getenv("SONGBOT_LLM_TIMEOUT", "15")))
        plan_topic = topic
        if custom:
            # Даём LLM первую строку стихов как тему, чтобы название/стиль были в тему.
            first_line = next(
                (ln.strip() for ln in custom.splitlines() if ln.strip() and not ln.strip().startswith("[")),
                topic,
            )
            plan_topic = re.sub(r"\[[^\]]*\]", "", first_line).strip()[:120] or topic
        messages = [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": _user_prompt(plan_topic, mood, genre, vocal)},
        ]
        async with aiohttp.ClientSession() as session:
            for label, base, model in targets:
                left = deadline - time.monotonic()
                if left < 2.0:
                    break
                raw = await _call_target(
                    session, label, base, model, messages, min(timeout, left)
                )
                if raw is None:
                    continue
                try:
                    plan = _coerce_plan(raw, plan_topic, mood, genre, vocal)
                except PlanRefusal:
                    raise
                if plan is not None:
                    plan.source = f"llm:{label}/{model}"
                    # Второй проход: редактор улучшает лирику и caption.
                    try:
                        left = deadline - time.monotonic()
                        refined = await _refine_with_editor(
                            session,
                            label,
                            base,
                            model,
                            plan,
                            plan_topic,
                            mood,
                            genre,
                            vocal,
                            min(timeout, max(0.0, left)),
                        )
                    except PlanRefusal:
                        raise
                    except Exception as exc:  # noqa: BLE001
                        log.info("Редактор не смог (%s) — беру черновик", exc)
                        refined = None
                    if refined is not None:
                        plan = refined
                    if custom:
                        plan = _apply_custom_lyrics(plan, custom)
                    log.info("Текст песни: %s (%s)", plan.source, plan.title)
                    return plan
        log.warning("Все LLM недоступны — падаю на шаблонного автора")

    plan = fallback_plan(topic, mood, genre, vocal)
    return _apply_custom_lyrics(plan, custom) if custom else plan


# --------------------------------------------------------------- шаблонный автор


def _clean_topic(topic: str) -> str:
    t = re.sub(r"\s+", " ", (topic or "").strip())
    t = t[:120].rstrip(" .,!?:;-")
    return t or "эту жизнь"


def fallback_plan(topic: str, mood: str, genre: str, vocal: str) -> SongPlan:
    t = _clean_topic(topic)
    rng = random.Random(hash(t) & 0xFFFFFFFF)
    titles = [
        f"Песня про {t}",
        f"{t.capitalize()}",
        f"История про {t}",
        f"Всё про {t}",
    ]
    title = rng.choice(titles)[:80]
    preset = GENRE_TO_PRESET.get(genre or "auto", "") or "pop"
    mood_style = {
        "fun": "cheerful upbeat",
        "sad": "melancholic emotional",
        "angry": "aggressive angry",
        "epic": "epic cinematic",
        "absurd": "absurd comedic meme",
        "auto": "catchy",
    }.get(mood or "auto", "catchy")
    vocal_en = {
        "male": "male vocals",
        "female": "female vocals",
        "instrumental": "instrumental, no vocals",
        "auto": "vocals",
    }.get(vocal or "auto", "vocals")
    style = f"{preset} song, {mood_style}, {vocal_en}, russian lyrics"
    style = style[:200]
    instrumental = vocal == "instrumental"
    bpm = {"rap": 140, "metal": 150, "rock": 130, "electronic": 120, "disco": 122,
           "chanson": 100, "folk": 96, "lofi": 80, "pop": 112}.get(preset, 112)
    key = "A minor" if (mood or "") in ("sad", "angry", "epic", "") else "C major"
    if instrumental:
        lyrics = ""
    else:
        hook = t.upper() if len(t) <= 28 else t
        lyrics = (
            "[Intro]\n"
            "(soft piano intro)\n\n"
            "[Verse 1]\n"
            f"Начинается всё с простого: {t},\n"
            "И уже не свернуть с пути,\n"
            "Кто-то верит, кто-то смеётся,\n"
            "А попробуй-ка не уйти.\n\n"
            "[Pre-Chorus]\n"
            "(building drums)\n\n"
            "[Chorus]\n"
            f"{hook},\n"
            "Это громче, чем слова,\n"
            f"{hook},\n"
            "И кружится голова.\n\n"
            "[Verse 2]\n"
            "День закончится, как обычно,\n"
            "Но останется этот след,\n"
            "И над городом, как в открытке,\n"
            "Загорится неоном свет.\n\n"
            "[Chorus]\n"
            f"{hook},\n"
            "Это громче, чем слова,\n"
            f"{hook},\n"
            "И кружится голова.\n\n"
            "[Bridge]\n"
            "Пусть всё будет, как будет,\n"
            "А мы споём ещё раз.\n\n"
            "[Outro]\n"
            "(fade out with piano)\n"
        )
    language = "ru" if _contains_cyrillic(lyrics) or _contains_cyrillic(topic) else "en"
    style_key = ""
    ace_caption = style
    try:
        from . import styles as _styles

        style_key = _styles.detect_style(
            topic=topic, genre=genre, mood=mood, vocal=vocal
        )
        ace_caption = _styles.build_ace_caption(
            style_key=style_key or "pop",
            mood=mood,
            vocal=vocal,
            language=language,
            extra=style,
            bpm=bpm,
        )
    except Exception:  # noqa: BLE001
        pass
    return SongPlan(
        title=title,
        style=style,
        lyrics=lyrics,
        preset=preset,
        bpm=bpm,
        key=key,
        instrumental=instrumental,
        source="fallback",
        ace_caption=ace_caption,
        language=language,
        duration=_estimate_duration(lyrics, instrumental),
        style_key=style_key,
    )


def targets_summary() -> list[str]:
    return [f"{label}/{model}" for label, _base, model in _targets()]
