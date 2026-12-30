"""SongBot — бесплатный Telegram-бот, который сочиняет и присылает песни.

Поток: тема → настроение → жанр → вокал → подтверждение → очередь (SQLite) →
воркер: текст (бесплатный LLM-водопад) → звук (Suno cookie-пул → HF → локальный
синтез) → отправка MP3 + обложка + текст песни.

Пользователь никогда не платит. Админ платит только если сам захочет добавить
необязательные ключи (TWOCAPTCHA_KEY / HF_TOKEN / платный Suno-аккаунт).
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import re
import secrets
import time
import uuid
from typing import Any

from aiogram import Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    ErrorEvent,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from aiogram.webhook.aiohttp_server import SimpleRequestHandler

from . import audio_utils, banter, config, db, llm, mastering, pipeline, video_poly
from .providers.base import TaskCancelled

log = logging.getLogger("songbot.bot")

_START_TS = time.time()
_HB_TS = time.time()
_BOT_USERNAME = ""
router = Router()


async def _heartbeat_loop() -> None:
    """Тикает независимо от воркера — внешний роутер по hb_age понимает,
    что процесс жив (даже если прямо сейчас идёт долгая генерация)."""
    global _HB_TS
    while True:
        _HB_TS = time.time()
        await asyncio.sleep(5.0)


# Последний срез getWebhookInfo: pending/последняя ошибка доставки.
# Обновляет фоновая _tg_diag_loop; /healthz отдаёт как есть.
_TG_WEBHOOK: dict[str, Any] = {}


def _seconds_since(value: Any) -> int:
    """Возраст timestamp из Telegram: aiogram отдаёт datetime или int."""
    if not value:
        return 0
    try:
        ts = value.timestamp() if hasattr(value, "timestamp") else float(value)
        return int(max(0.0, time.time() - ts))
    except (TypeError, ValueError, OSError):
        return 0


async def _tg_diag_loop(bot: Bot) -> None:
    """Раз в 5 минут спрашивает Telegram о состоянии webhook (для /healthz)."""
    while True:
        try:
            info = await bot.get_webhook_info()
            _TG_WEBHOOK.clear()
            _TG_WEBHOOK.update(
                {
                    "url": info.url or "",
                    "pending": int(info.pending_update_count or 0),
                    "last_error": (info.last_error_message or "")[:120],
                    "last_error_age": _seconds_since(info.last_error_date),
                }
            )
        except Exception:  # noqa: BLE001
            log.warning("get_webhook_info не удался", exc_info=True)
        await asyncio.sleep(300.0)


@router.errors()
async def on_error(event: ErrorEvent) -> bool:
    log.error("Необработанная ошибка апдейта: %s", event.exception, exc_info=event.exception)
    return True

# --------------------------------------------------------------------- данные

MOODS = [
    ("fun", "😄 Весёлое"),
    ("sad", "😢 Грустное"),
    ("angry", "😠 Злое"),
    ("epic", "🔥 Эпичное"),
    ("absurd", "🤪 Абсурд / треш"),
    ("auto", "🎲 На выбор"),
]
GENRES = [
    ("pop", "🎤 Поп"),
    ("rap", "🎧 Рэп"),
    ("rock", "🎸 Рок"),
    ("metal", "🤘 Метал"),
    ("chanson", "🪗 Шансон"),
    ("electronic", "🎛 Электроника"),
    ("folk", "🪕 Фолк"),
    ("disco", "🕺 Диско"),
    ("lofi", "🌙 Lo-fi"),
    ("industrial", "🤘 Индастриал-метал"),
    ("chansonpop", "🪗 Поп-шансон"),
    ("auto", "🎲 Авто"),
]
VOCALS = [
    ("male", "👨 Мужской"),
    ("female", "👩 Женский"),
    ("instrumental", "🎹 Инструментал"),
    ("auto", "🎲 Авто"),
]

MOOD_LABEL = dict(MOODS)
GENRE_LABEL = dict(GENRES)
VOCAL_LABEL = dict(VOCALS)
PROVIDER_LABEL = {
    "ace-step": "ACE-Step 1.5 (своё суно)",
    "ace-hf": "ACE-Step 1.5 (HF ZeroGPU)",
    "suno": "Suno",
    "hf-musicgen": "HF MusicGen",
    "local-synth": "локальный синтез (демо)",
}

HELP_TEXT = (
    "🎵 <b>SongBot</b> — бесплатный генератор песен.\n\n"
    "Как это работает:\n"
    "• Нажми <b>🎵 Создать песню</b> в меню — напиши тему одним сообщением "
    "или пришли свои стихи.\n"
    "• Я покажу черновик с настроением, жанром и вокалом — можно поменять "
    "кнопками, а можно сразу нажать <b>🚀 Создать песню</b>.\n"
    "• <b>Свои стихи?</b> Пришли текст несколькими строками (или с тегами "
    "[Куплет]/[Припев]) — спою его как есть, без переписывания.\n"
    "• К каждой песне пришлю MP3, текст и полигональное видео 🎬\n"
    "• 🎁 Приглашай друзей: за каждого +2 песни тебе и +1 другу — кнопка «Пригласить друга» в меню.\n"
    "• В группах я иногда встреваю с комментарием, когда слышу что-то "
    "НЕУЮТНОЕ. Не обращай внимания 😬\n\n"
    "Команды:\n"
    "/song — создать песню (открыть мастер)\n"
    "/status — что с моей задачей\n"
    "/cancel — отменить текущую задачу\n"
    "/quota — сколько генераций осталось\n"
    "/ping — проверить, жив ли бот\n\n"
    f"Лимит: {config.DAILY_LIMIT} песен в сутки, одна задача одновременно.\n"
    "Всё бесплатно — платить не нужно."
)


class SongForm(StatesGroup):
    topic = State()
    mood = State()
    genre = State()
    vocal = State()
    confirm = State()


# ---------------------------------------------------------------------- клавиатуры


def _kb(rows: list[list[tuple[str, str]]]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=t, callback_data=d) for t, d in row] for row in rows
        ]
    )


def _main_kb() -> InlineKeyboardMarkup:
    return _kb(
        [
            [("🎵 Создать песню", "new")],
            [("📊 Статус", "status"), ("🎫 Квота", "quota")],
            [("🎁 Пригласить друга", "invite")],
            [("❓ Помощь", "help")],
        ]
    )


def _cancel_kb() -> InlineKeyboardMarkup:
    return _kb([[("❌ Отмена", "x:form")]])


def _choice_kb(items: list[tuple[str, str]], prefix: str) -> InlineKeyboardMarkup:
    rows: list[list[tuple[str, str]]] = []
    for i in range(0, len(items), 2):
        rows.append([(label, f"{prefix}:{value}") for value, label in items[i : i + 2]])
    rows.append([("❌ Отмена", "x:form")])
    return _kb(rows)


def _task_kb(task_id: int) -> InlineKeyboardMarkup:
    return _kb([[("📊 Статус", "status"), ("🛑 Отменить", f"abort:{task_id}")]])


# ---------------------------------------------------------------------- утилиты


def _esc(text: str) -> str:
    return html.escape(str(text or ""), quote=False)


# --------------------------------------------- авто-разбор темы (как MOG-бот)

_MOOD_HINTS: list[tuple[str, list[str]]] = [
    ("sad", ["груст", "печал", "тоск", "плак", "одинок", "дожд", "разлук", "потер", "слёз", "слез", "боль"]),
    ("angry", ["зл", "бес", "агресс", "ненавист", "ярост", "войн", "метал", "рамштайн", "rammstein", "протест", "злость"]),
    ("epic", ["эпик", "эпос", "геро", "подвиг", "побед", "битв", "космос", "легенд", "триумф", "сага"]),
    ("absurd", ["абсурд", "треш", "трэш", "угар", "мем", "говн", "смешн", "прикол", "кринж", "дичь", "бред", "шиз", "жоп", "попа", "какаш"]),
    ("fun", ["весёл", "весел", "радост", "солнц", "лето", "танц", "праздн", "любов", "смех", "хихи", "пляс"]),
]

_GENRE_HINTS: list[tuple[str, list[str]]] = [
    ("rap", ["рэп", "rap", "хип-хоп", "хип хоп", "hip-hop", "trap", "трэп", "фристайл", "баттл", "биток"]),
    ("industrial", ["рамштайн", "rammstein", "индастриал", "industrial", "neue deutsche"]),
    ("metal", ["метал", "metal", "металл", "дум", "deathcore", "metalcore"]),
    ("rock", ["рок", "rock", "панк", "punk", "гитар", "гранж", "grunge"]),
    ("chansonpop", ["сердючк", "serduchka", "поп-шансон", "поп шансон", "эстрад", "гармошк", "верка"]),
    ("chanson", ["шансон", "chanson", "блатн", "тюрьм", "зэк", "колым", "наколк"]),
    ("electronic", ["электрон", "electronic", "техно", "techno", "синтвейв", "synthwave", "фонк", "phonk", "хаус", "house", "edm", "транс", "trance"]),
    ("folk", ["фолк", "folk", "народн", "балалайк", "кантри", "country", "былин"]),
    ("disco", ["диско", "disco", "фанк", "funk", "ретро"]),
    ("lofi", ["lo-fi", "lofi", "lo fi", "чилл", "chill", "лоу-фай"]),
]


def _infer_song_params(text: str) -> dict[str, str]:
    """Быстро подбирает настроение/жанр/вокал из свободного текста темы."""
    low = (text or "").lower()
    mood = "auto"
    for value, markers in _MOOD_HINTS:
        if any(m in low for m in markers):
            mood = value
            break
    genre = "auto"
    for value, markers in _GENRE_HINTS:
        if any(m in low for m in markers):
            genre = value
            break
    vocal = "auto"
    if any(m in low for m in ("инструментал", "минус", "без вокал", "instrumental")):
        vocal = "instrumental"
    elif any(m in low for m in ("женск", "девушк", "девочк", "тёт", "тет", "баба", "певиц", "женщин")):
        vocal = "female"
    elif any(m in low for m in ("мужск", "пацан", "мужик", "мужчин", "баритон", "бас ")):
        vocal = "male"
    return {"mood": mood, "genre": genre, "vocal": vocal}


_LYRICS_TAG_RE = re.compile(
    r"\[(?:куплет|припев|предприпев|бридж|интро|аутро|финал|соло|"
    r"verse|chorus|bridge|intro|outro|hook|pre[- ]?chorus|post[- ]?chorus|solo)[^\]]*\]",
    re.IGNORECASE,
)


def _looks_like_lyrics(text: str) -> bool:
    """Свои стихи? Многострочный текст или текст с тегами секций."""
    t = (text or "").strip()
    if not t:
        return False
    if _LYRICS_TAG_RE.search(t):
        return True
    lines = [ln for ln in t.splitlines() if ln.strip()]
    return len(lines) >= 2 and len(t) >= 10


def _video_hook(plan: Any) -> str:
    """Короткая строка для титра на видео: первая строка припева или название."""
    lyrics = str(getattr(plan, "lyrics", "") or "")
    section = ""
    for raw_line in lyrics.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("[") and line.endswith("]"):
            section = line.lower()
            continue
        if any(tag in section for tag in ("chorus", "припев")):
            text = re.sub(r"\([^)]*\)", "", line)
            text = re.sub(r"\s+", " ", text).strip(" -—–.,!?:;\"'")
            if len(text) >= 3:
                return text[:90]
    title = str(getattr(plan, "title", "") or "").strip()
    return re.sub(r"\s+", " ", title)[:90]


_SMALLTALK_WORDS = {
    # приветствия/прощания
    "привет", "приветик", "прив", "здравствуй", "здравствуйте", "здарова", "здаров",
    "здорово", "хай", "хеллоу", "hello", "hi", "ку", "салют", "приветствую", "добрый",
    "доброе", "доброго", "день", "вечер", "утро", "утречка", "денечка", "времени",
    "суток", "ночи", "пока", "покеда", "до", "свидания", "встречи", "удачи", "чао",
    "бай", "давай",
    # вежливость/согласие
    "спасибо", "спасибочки", "спс", "благодарю", "благодарочка", "пожалуйста", "ок",
    "окей", "ладно", "хорошо", "нормально", "отлично", "класс", "круто", "супер",
    "огонь", "топ", "ага", "угу", "да", "нет", "понял", "понятно", "ясно",
    # smalltalk-вопросы про бота/себя
    "как", "дела", "делишки", "жизнь", "сам", "ты", "вы", "я", "мы", "у", "тебя",
    "меня", "твой", "твои", "ваш", "ваши", "кто", "что", "чем", "такой", "умеешь",
    "можешь", "расскажи", "про", "себя", "занимаешься", "помощь", "help", "бот",
    "ботик", "друг", "дружище", "брат", "бро", "чувак", "чел", "жив", "ли", "слышно",
    "видно", "работаешь", "работает", "происходит", "нового", "все", "это", "вот",
    # связки/повторы/проверки
    "еще", "раз", "разок", "снова", "опять", "тут", "здесь", "на", "связи", "ну",
    "эй", "ау", "алло", "отзовись", "слышишь", "тест", "проверка", "проверяю",
    "проверяем", "есть",
}


def _looks_like_smalltalk(text: str) -> bool:
    """Короткие приветствия/благодарности/«привет еще раз» — не тема для песни."""
    raw = (text or "").strip().lower()
    if not raw or "\n" in raw or len(raw) > 80:
        return False
    tokens = [t.replace("ё", "е") for t in re.findall(r"[a-zа-яё]+", raw)]
    if not tokens or len(tokens) > 8:
        return False
    return all(tok in _SMALLTALK_WORDS for tok in tokens)


async def _reply_smalltalk(message: Message) -> None:
    low = (message.text or "").lower()
    if any(w in low for w in ("спасибо", "спс", "благодар")):
        text = (
            "Пожалуйста! 💚 Чтобы сделать ещё одну песню — нажми "
            "<b>🎵 Создать песню</b> в меню."
        )
    elif any(w in low for w in ("пока", "свидания")):
        text = "До связи! 👋 Как захочешь новую песню — нажми <b>🎵 Создать песню</b> в меню."
    else:
        text = (
            "Привет! 👋 Я на связи и готов делать песни.\n\n"
            "Чтобы начать — нажми <b>🎵 Создать песню</b> в меню ниже.\n"
            "Дальше напиши тему (например, «кот на заводе») или пришли свои стихи — "
            "я покажу черновик, и только после кнопки <b>🚀 Создать песню</b> запущу генерацию.\n"
            "Через ~30–60 секунд пришлю MP3, текст и полигональный клип 🎬"
        )
    await _send(message.bot, message.chat.id, text, _main_kb())


async def _maybe_ambient_banter(message: Message) -> None:
    """Иногда встревает в групповой чат, когда слышит НЕУЮТНОЕ."""
    if not message.text or not message.from_user or message.from_user.is_bot:
        return
    text = message.text.strip()
    if not text or text.startswith("/"):
        return
    bot_username = (getattr(message.bot, "username", None) or "").lower()
    low = text.lower()
    directly = bool(bot_username and f"@{bot_username}" in low)
    if not directly and message.reply_to_message and message.reply_to_message.from_user:
        directly = message.reply_to_message.from_user.id == message.bot.id
    if not banter.should_react(text, chat_id=message.chat.id, directly_addressed=directly):
        return
    quip = banter.pick_quip()
    try:
        await message.reply(quip)
    except Exception:  # noqa: BLE001
        try:
            await _send(message.bot, message.chat.id, quip)
        except Exception:  # noqa: BLE001
            log.info("banter не удался в чате %s", message.chat.id)


async def _send(
    bot: Bot, chat_id: int, text: str, kb: InlineKeyboardMarkup | None = None
) -> Message | None:
    try:
        return await bot.send_message(
            chat_id, text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True
        )
    except TelegramAPIError as exc:
        log.warning("send_message в %s не удался: %s", chat_id, exc)
        return None


def _bot_username() -> str:
    return _BOT_USERNAME or "MelodyCreate_bot"


def _ref_link(user_id: int, source: str = "") -> str:
    """Реф-ссылка; source (например, rd/vk/tg) — метка площадки для /funnel."""
    payload = f"ref_{int(user_id)}"
    tag = re.sub(r"[^a-z0-9_-]+", "", (source or "").lower())[:16]
    if tag:
        payload += f"_{tag}"
    return f"https://t.me/{_bot_username()}?start={payload}"


def _parse_ref_payload(payload: str) -> tuple[int, str]:
    """payload /start: ref_<uid>[_<src>] → (uid, src)."""
    raw = (payload or "").strip()
    if not raw.startswith("ref_"):
        return 0, ""
    parts = raw[4:].split("_", 1)
    try:
        inviter_id = int(parts[0])
    except ValueError:
        inviter_id = 0
    source = re.sub(r"[^a-z0-9_-]+", "", parts[1].lower())[:16] if len(parts) > 1 else ""
    return inviter_id, source


def _share_kb(user_id: int, title: str = "") -> InlineKeyboardMarkup:
    """Кнопки виральности под треком/видео: поделиться с реф-ссылкой."""
    from urllib.parse import quote

    link = _ref_link(user_id)
    text = f"🎵 {title or 'Песня'} — сделано в @{_bot_username()}. Сделай свою!"
    share_url = (
        "https://t.me/share/url?url="
        + quote(link, safe="")
        + "&text="
        + quote(text, safe="")
    )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🎁 Поделиться", url=share_url),
                InlineKeyboardButton(text="🎵 Сделать свою", url=link),
            ]
        ]
    )


async def _daily_limit(user_id: int) -> int:
    """Дневной лимит с учётом бонусов за друзей."""
    try:
        bonus = await db.get_bonus(user_id)
    except Exception:  # noqa: BLE001
        bonus = 0
    return max(1, int(config.DAILY_LIMIT) + int(bonus))


def _quota_text(used: int, limit: int | None = None, user_id: int = 0) -> str:
    limit = int(limit if limit is not None else config.DAILY_LIMIT)
    left = max(0, limit - used)
    bonus = max(0, limit - int(config.DAILY_LIMIT))
    lines = [
        f"🎫 Сегодня использовано: <b>{used}</b> из {limit}",
        f"Осталось: <b>{left}</b>",
    ]
    if bonus:
        lines.append(f"🎁 Бонус за друзей: +{bonus}")
    lines.append("Лимит сбрасывается в полночь (МСК).")
    if user_id:
        lines.append(
            f'Приглашай друзей: +2 песни тебе и +1 другу → <a href="{_ref_link(user_id)}">моя ссылка</a>'
        )
    return "\n".join(lines)


def _fmt_wait(seconds: float) -> str:
    """«~5 мин», «~2 ч 10 мин», «~1 д 4 ч» — человеческая длительность."""
    seconds = max(0.0, float(seconds))
    if seconds < 90:
        return f"~{int(seconds)} с"
    minutes = seconds / 60.0
    if minutes < 60:
        return f"~{int(round(minutes))} мин"
    hours = minutes / 60.0
    if hours < 24:
        h = int(hours)
        m = int(round((hours - h) * 60))
        return f"~{h} ч {m} мин" if m else f"~{h} ч"
    days = hours / 24.0
    d = int(days)
    h = int(round((days - d) * 24))
    return f"~{d} д {h} ч" if h else f"~{d} д"


def _msk_clock(eta_seconds: float) -> str:
    """Когда наступит момент «через eta_seconds» по МСК: «сегодня в 12:31 МСК»."""
    import datetime

    now = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=3)
    target = now + datetime.timedelta(seconds=max(0.0, float(eta_seconds)))
    hm = target.strftime("%H:%M")
    days = (target.date() - now.date()).days
    if days == 0:
        return f"сегодня в {hm} МСК"
    if days == 1:
        return f"завтра в {hm} МСК"
    return f"{target.strftime('%d.%m в %H:%M')} МСК"


def _humanize_reason(reason: str) -> str:
    """Техническую причину отказа вокала → короткая человеческая строка."""
    text = (reason or "").strip()
    low = text.lower()
    if "квота zerogpu" in low or "zerogpu quota" in low:
        return "бесплатная квота GPU (ZeroGPU) исчерпана до сброса"
    if "suno" in low and ("auth" in low or "__client" in low):
        return "Suno-cookie недействителен (нужен свежий)"
    if "suno" in low:
        return "Suno временно недоступен"
    if "ace-hf" in low or "ace-step hf" in low:
        return "ACE-Step (HF Space) временно недоступен"
    if "ace-step" in low:
        return "ACE-Step API временно недоступен"
    return text[:200] or "вокальный генератор временно недоступен"


async def _eta_line() -> str:
    """Строка про ожидание для ответа «принял задачу»."""
    try:
        eta = await pipeline.vocal_wait_eta()
    except Exception:  # noqa: BLE001
        eta = 0.0
    if eta > 0:
        return (
            f"⏳ Вокал-генератор сейчас занят: следующая попытка через {_fmt_wait(eta)} "
            f"(≈ {_msk_clock(eta)}). Поставлю в очередь и попробую сам — /cancel отменит."
        )
    return "⏳ Ждать примерно 30–60 секунд до песни, потом ещё ~20–40 сек на клип 🎬"


def _status_text(task: dict[str, Any] | None) -> str:
    if not task:
        return "📊 Активных задач нет. Создать песню — /song"
    status = task["status"]
    title = f" «{_esc(task['title'])}»" if task.get("title") else ""
    if status == "pending":
        not_before = float(task.get("not_before") or 0.0)
        wait = not_before - time.time()
        if wait > 0:
            return (
                f"⏳ Задача #{task['id']}{title} ждёт вокал-генератор: "
                f"следующая попытка через {_fmt_wait(wait)} (≈ {_msk_clock(wait)})."
            )
        return f"⏳ Задача #{task['id']}{title} в очереди."
    if status == "processing":
        return f"🎛 Задача #{task['id']}{title} генерируется — скоро пришлю."
    if status == "done":
        return f"✅ Последняя задача #{task['id']}{title} готова — аудио выше."
    if status == "cancelled":
        return f"🛑 Задача #{task['id']} отменена."
    err = f"\nПричина: <code>{_esc(task.get('error', '')[:300])}</code>" if task.get("error") else ""
    return f"😔 Последняя задача #{task['id']} не удалась.{err}"


async def _start_form(
    bot: Bot,
    chat_id: int,
    user_id: int,
    state: FSMContext,
    edit_message: Message | None = None,
) -> None:
    await state.clear()
    await state.set_data({})
    active = await db.get_active_task(user_id)
    if active:
        text = (
            f"⏳ У тебя уже есть задача #{active['id']} в работе.\n"
            "Дождись её или отмени командой /cancel."
        )
        if edit_message is not None:
            await edit_message.edit_text(text, reply_markup=_task_kb(active["id"]))
        else:
            await _send(bot, chat_id, text, _task_kb(active["id"]))
        return
    limit = await _daily_limit(user_id)
    used = await db.count_user_tasks_today(user_id)
    if used >= limit:
        text = (
            f"🎫 Лимит на сегодня исчерпан ({used}/{limit}).\n"
            "Пригласи друга (+2 песни) или возвращайся после полуночи по МСК — снова будет бесплатно."
        )
        if edit_message is not None:
            await edit_message.edit_text(text)
        else:
            await _send(bot, chat_id, text)
        return
    await state.set_state(SongForm.topic)
    await state.set_data({})
    log.info("Мастер песни: старт (user=%s)", user_id)
    text = (
        "🎤 <b>О чём споём?</b>\n"
        "Напиши тему одним сообщением — можно абсурд, шутку, про кота, про работу, что угодно.\n"
        "Или пришли <b>свои стихи</b> несколькими строками (можно с тегами [Куплет]/[Припев]) — спою как есть.\n\n"
        "<i>Например: «кот съел пельмени и ушёл в закат».</i>"
    )
    if edit_message is not None:
        await edit_message.edit_text(text, reply_markup=_cancel_kb())
    else:
        await _send(bot, chat_id, text, _cancel_kb())


async def _guarded_edit(cb: CallbackQuery, text: str, kb: InlineKeyboardMarkup | None = None) -> None:
    if cb.message is None:
        return
    try:
        await cb.message.edit_text(text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc):
            log.info("edit_text: %s", exc)
            try:
                await cb.message.answer(text, reply_markup=kb, parse_mode="HTML")
            except TelegramError:
                pass


async def _draft(state: FSMContext) -> dict[str, Any]:
    try:
        return dict(await state.get_data())
    except Exception:  # noqa: BLE001
        return {}


def _draft_kb() -> InlineKeyboardMarkup:
    """Клавиатура карточки черновика: генерация — только по «Создать»."""
    return _kb(
        [
            [("🚀 Создать песню", "go"), ("❌ Отмена", "x:form")],
            [("🎭 Настроение", "edit:mood"), ("🎸 Жанр", "edit:genre")],
            [("🎤 Вокал", "edit:vocal"), ("✏️ Другая тема", "new")],
        ]
    )


def _edit_kb(items: list[tuple[str, str]], prefix: str) -> InlineKeyboardMarkup:
    rows: list[list[tuple[str, str]]] = []
    for i in range(0, len(items), 2):
        rows.append([(label, f"{prefix}:{value}") for value, label in items[i : i + 2]])
    rows.append([("⬅️ Назад", "back")])
    return _kb(rows)


def _draft_card(draft: dict[str, Any]) -> str:
    lines = [
        "🎼 <b>Черновик песни</b>",
        f"📝 Тема: <b>{_esc(str(draft.get('topic') or ''))}</b>",
    ]
    cl = str(draft.get("custom_lyrics") or "").strip()
    if cl:
        n_lines = len([ln for ln in cl.splitlines() if ln.strip()])
        lines.append(f"✍️ Стихи: твои ({n_lines} строк — спою как есть)")
    lines += [
        f"🎭 Настроение: {MOOD_LABEL.get(str(draft.get('mood') or 'auto'), 'авто')}",
        f"🎸 Жанр: {GENRE_LABEL.get(str(draft.get('genre') or 'auto'), 'авто')}",
        f"🎤 Вокал: {VOCAL_LABEL.get(str(draft.get('vocal') or 'auto'), 'авто')}",
        "",
        "Всё ок? Жми <b>🚀 Создать песню</b> — или поменяй параметры кнопками.",
    ]
    return "\n".join(lines)


def _parse_draft_input(raw_text: str) -> tuple[dict[str, Any] | None, str | None]:
    """Текст пользователя → черновик (тема или свои стихи) либо текст ошибки.

    Никакой генерации здесь нет: черновик показывается с кнопкой «Создать».
    """
    raw = (raw_text or "").strip()
    custom_lyrics = ""
    if _looks_like_lyrics(raw):
        if len(raw) > 3500:
            return None, (
                f"✂️ Стихи длинноваты ({len(raw)} симв.). Сократи до 3500 — и спою как есть."
            )
        custom_lyrics = raw
        first_line = next(
            (ln.strip() for ln in raw.splitlines() if ln.strip() and not ln.strip().startswith("[")),
            "",
        )
        first_line = re.sub(r"\[[^\]]*\]", "", first_line).strip().strip(".,!?:;-—")
        topic = (first_line or "свои стихи")[: config.MAX_TOPIC_LEN]
    else:
        topic = re.sub(r"\s+", " ", raw).strip()
        if len(topic) < 2:
            return None, "🤔 Слишком коротко. Напиши тему хотя бы пару слов."
        if len(topic) > config.MAX_TOPIC_LEN:
            return None, (
                f"✂️ Тема длинновата ({len(topic)} симв.). Сократи до {config.MAX_TOPIC_LEN} символов."
            )
    refusal = llm.is_disallowed(topic)
    if not refusal and custom_lyrics:
        refusal = llm.is_disallowed(custom_lyrics)
    if refusal:
        return None, f"🚫 {_esc(refusal)}"
    params = _infer_song_params(f"{topic} {custom_lyrics}".strip())
    return (
        {
            "topic": topic,
            "custom_lyrics": custom_lyrics,
            "mood": params["mood"],
            "genre": params["genre"],
            "vocal": params["vocal"],
        },
        None,
    )


async def _set_draft_from_text(
    bot: Bot,
    chat_id: int,
    user_id: int,
    state: FSMContext,
    raw_text: str,
    edit_message: Message | None = None,
) -> bool:
    """Разобрать тему/стихи, показать карточку черновика (без генерации)."""
    draft, err = _parse_draft_input(raw_text)
    if err or draft is None:
        if edit_message is not None:
            try:
                await edit_message.edit_text(err or "Не понял текст 🤔")
            except Exception:  # noqa: BLE001
                await _send(bot, chat_id, err or "Не понял текст 🤔")
        else:
            await _send(bot, chat_id, err or "Не понял текст 🤔")
        return False
    active = await db.get_active_task(user_id)
    if active:
        await state.clear()
        await _send(
            bot,
            chat_id,
            f"⏳ Уже есть задача #{active['id']} в работе. /status — подробнее, /cancel — отменить.",
            _task_kb(active["id"]),
        )
        return False
    limit = await _daily_limit(user_id)
    used = await db.count_user_tasks_today(user_id)
    if used >= limit:
        await state.clear()
        await _send(
            bot,
            chat_id,
            f"🎫 Лимит на сегодня исчерпан ({used}/{limit}). "
            "Пригласи друга — получишь +2 песни, или возвращайся после полуночи по МСК.",
            _share_kb(user_id),
        )
        return False
    await state.set_state(SongForm.confirm)
    await state.set_data(draft)
    log.info(
        "Черновик: user=%s тема=%r стихи=%s (жду кнопку «Создать песню»)",
        user_id,
        draft.get("topic"),
        "да" if draft.get("custom_lyrics") else "нет",
    )
    card = _draft_card(draft)
    if edit_message is not None:
        try:
            await edit_message.edit_text(
                card,
                parse_mode="HTML",
                reply_markup=_draft_kb(),
                disable_web_page_preview=True,
            )
            return True
        except Exception:  # noqa: BLE001
            pass
    await _send(bot, chat_id, card, _draft_kb())
    return True


# ---------------------------------------------------------------------- команды


@router.message(CommandStart())
async def on_start(message: Message, state: FSMContext) -> None:
    await state.clear()
    if not message.from_user:
        return
    user_id = message.from_user.id
    parts = (message.text or "").split(maxsplit=1)
    payload = parts[1].strip() if len(parts) > 1 else ""
    await db.log_event("start", user_id, payload[:40])
    bonus_note = ""
    if payload.startswith("ref_"):
        inviter_id, source_tag = _parse_ref_payload(payload)
        if (
            inviter_id
            and inviter_id != user_id
            and await db.register_referral(inviter_id, user_id)
        ):
            await db.add_bonus(inviter_id, 2)
            await db.add_bonus(user_id, 1)
            await db.log_event("referral", user_id, str(inviter_id))
            bonus_note = "🎁 Ты пришёл по приглашению — <b>+1 песня</b> к лимиту!\n\n"
            try:
                await message.bot.send_message(
                    inviter_id,
                    "🎉 По твоей ссылке пришёл друг — <b>+2 песни</b> к дневному лимиту!",
                    parse_mode="HTML",
                )
            except Exception:  # noqa: BLE001
                pass
    name = _esc(message.from_user.first_name or "друг")
    limit = await _daily_limit(user_id)
    await _send(
        message.bot,
        message.chat.id,
        f"Привет, <b>{name}</b>! 👋 Я <b>SongBot</b> — сделаю песню с вокалом и "
        "полигональным клипом. <b>Бесплатно.</b>\n\n"
        f"{bonus_note}"
        "<b>Как это работает:</b>\n"
        "1️⃣ Нажми <b>🎵 Создать песню</b> в меню ниже.\n"
        "2️⃣ Напиши тему (например, «кот на заводе») или пришли свои стихи — покажу черновик.\n"
        "3️⃣ Проверь и нажми <b>🚀 Создать песню</b> — через ~30–60 сек пришлю MP3, текст и видео 🎬\n\n"
        f"<i>Лимит: {limit} песен в день. Просто напиши что-нибудь — я открою меню и подскажу, с чего начать.</i>",
        _main_kb(),
    )


@router.message(Command("help"))
async def on_help(message: Message, state: FSMContext) -> None:
    await _send(message.bot, message.chat.id, HELP_TEXT, _main_kb())


@router.message(Command("ping"))
async def on_ping(message: Message) -> None:
    await _send(message.bot, message.chat.id, "🏓 pong — бот жив.")


@router.message(Command("song", "new", "create"))
async def on_song(message: Message, state: FSMContext) -> None:
    await _start_form(message.bot, message.chat.id, message.from_user.id, state)


@router.message(Command("status"))
async def on_status(message: Message) -> None:
    active = await db.get_active_task(message.from_user.id)
    if active is None:
        active = await db.get_last_task(message.from_user.id)
    extra = ""
    if active and active["status"] == "pending":
        pos = await db.queue_position(active["id"])
        extra = f"\nПозиция в очереди: {pos}"
    await _send(message.bot, message.chat.id, _status_text(active) + extra)


@router.message(Command("quota"))
async def on_quota(message: Message) -> None:
    if not message.from_user:
        return
    uid = message.from_user.id
    limit = await _daily_limit(uid)
    used = await db.count_user_tasks_today(uid)
    await _send(message.bot, message.chat.id, _quota_text(used, limit, uid), _main_kb())


@router.message(Command("cancel"))
async def on_cancel(message: Message, state: FSMContext) -> None:
    active = await db.get_active_task(message.from_user.id)
    if not active:
        await state.clear()
        await _send(message.bot, message.chat.id, "🛑 Активных задач нет — отменять нечего.")
        return
    result = await db.cancel_task(active["id"])
    await state.clear()
    if result == "cancelled":
        text = f"🛑 Задача #{active['id']} отменена."
    elif result == "cancel_requested":
        text = f"🛑 Задача #{active['id']} остановится при следующей проверке (обычно несколько секунд)."
    else:
        text = f"Задача #{active['id']}: статус «{result}», отменять уже нечего."
    await _send(message.bot, message.chat.id, text)


@router.message(Command("stats"))
async def on_stats(message: Message) -> None:
    uid = message.from_user.id
    if uid not in config.ADMIN_IDS:
        await _send(message.bot, message.chat.id, "Эта команда только для админа.")
        return
    stats = await db.today_stats()
    prov = await db.provider_counts()
    pool = await db.suno_pool_summary()
    llm_targets = llm.targets_summary()
    lines = [
        "📈 <b>Статистика SongBot за сегодня (МСК)</b>",
        f"✅ Готово: {stats['done']} | ⏳ В очереди: {stats['pending']} | 🎛 В работе: {stats['processing']}",
        f"🛑 Отменено: {stats['cancelled']} | 😔 Ошибок: {stats['failed']}",
        f"🤖 Провайдеры: {_esc(', '.join(f'{k}={v}' for k, v in prov.items()) or '—')}",
        f"🍪 Suno-пул: активно {pool['active']}, доступно {pool['available']}, кулдаун {pool['cooling']}",
        f"🧠 LLM: {_esc(', '.join(llm_targets[:6]) or 'шаблонный автор')}",
        f"🎵 HF: {'вкл' if config.HF_TOKEN else 'выкл'} | 2captcha: {'вкл' if config.TWOCAPTCHA_KEY else 'выкл'}",
        f"⏱ Аптайм: {int(time.time() - _START_TS)}с",
    ]
    await _send(message.bot, message.chat.id, "\n".join(lines))


@router.message(Command("funnel"))
async def on_funnel(message: Message) -> None:
    """Админская сводка воронки (рефералка/шаринг/генерации)."""
    if not message.from_user or message.from_user.id not in config.ADMIN_IDS:
        await _send(message.bot, message.chat.id, "Эта команда только для админа.")
        return
    c = await db.funnel_counts()
    starts = c.get("start", 0)
    done = c.get("song_done", 0)
    lines = [
        "🧲 <b>Воронка SongBot</b>",
        f"👋 Стартов бота: {starts}",
        f"🎵 Заказов песен: {c.get('song', 0)}",
        f"✅ Готово треков: {done}",
        f"🎬 Видео отправлено: {c.get('video', 0)}",
        f"⏳ Отложено: {c.get('deferred', 0)}",
        f"👥 Рефералов: {c.get('referrals', 0)}",
        f"🙋 Уникальных заказчиков: {c.get('unique_users', 0)}",
    ]
    if starts and done:
        lines.append(f"🔁 Конверсия старт→трек: {round(done / starts * 100)}%")
    sources = await db.start_source_counts()
    if sources:
        lines.append("")
        lines.append("📍 Старты по источникам:")
        for src, n in list(sources.items())[:8]:
            lines.append(f"• {_esc(src)}: {n}")
    await _send(message.bot, message.chat.id, "\n".join(lines))


# ------------------------------------------------------------------------ FSM


@router.message(StateFilter(SongForm.topic), F.text)
async def on_topic(message: Message, state: FSMContext) -> None:
    """Пользователь нажал «🎵 Создать песню» и присылает тему или свои стихи."""
    if not message.from_user:
        return
    text = message.text or ""
    if text.startswith("/"):
        await _send(message.bot, message.chat.id, "Не знаю такую команду 🤔 Список — /help")
        return
    if _looks_like_smalltalk(text):
        await _send(
            message.bot,
            message.chat.id,
            "🤔 Это похоже на приветствие, а не на тему. Напиши, о чём спеть — "
            "например, «кот на заводе». Или пришли свои стихи несколькими строками.",
            _cancel_kb(),
        )
        return
    await _set_draft_from_text(
        message.bot, message.chat.id, message.from_user.id, state, text
    )


async def _step_from(state: FSMContext, step: str) -> str:
    """Выставляет FSM-состояние под текущий шаг формы (в т.ч. после рестарта)."""
    mapping = {
        "mood": SongForm.mood,
        "genre": SongForm.genre,
        "vocal": SongForm.vocal,
        "confirm": SongForm.confirm,
    }
    if step in mapping:
        await state.set_state(mapping[step])
    return str(await state.get_state() or "")


_EDIT_FIELDS: dict[str, tuple[list[tuple[str, str]], str]] = {
    "mood": (MOODS, "настроение"),
    "genre": (GENRES, "жанр"),
    "vocal": (VOCALS, "вокал"),
}


@router.callback_query(F.data.startswith("edit:"))
async def cb_edit(cb: CallbackQuery, state: FSMContext) -> None:
    """Кнопка «Настроение/Жанр/Вокал» на карточке черновика."""
    field = (cb.data or "").split(":", 1)[1]
    draft = await _draft(state)
    if not draft.get("topic"):
        await cb.answer("Сессия истекла — нажми «🎵 Создать песню»", show_alert=True)
        return
    if field not in _EDIT_FIELDS:
        await cb.answer()
        return
    items, title = _EDIT_FIELDS[field]
    await cb.answer()
    await _guarded_edit(
        cb,
        f"📝 Тема: <b>{_esc(str(draft.get('topic') or ''))}</b>\n\nВыбери {title}:",
        _edit_kb(items, field),
    )


@router.callback_query(F.data.startswith("mood:"))
async def cb_mood(cb: CallbackQuery, state: FSMContext) -> None:
    value = (cb.data or "").split(":", 1)[1]
    draft = await _draft(state)
    if not draft.get("topic"):
        await cb.answer("Сессия истекла — нажми «🎵 Создать песню»", show_alert=True)
        return
    draft["mood"] = value
    await state.update_data(mood=value)
    await _step_from(state, "confirm")
    await cb.answer()
    await _guarded_edit(cb, _draft_card(draft), _draft_kb())


@router.callback_query(F.data.startswith("genre:"))
async def cb_genre(cb: CallbackQuery, state: FSMContext) -> None:
    value = (cb.data or "").split(":", 1)[1]
    draft = await _draft(state)
    if not draft.get("topic"):
        await cb.answer("Сессия истекла — нажми «🎵 Создать песню»", show_alert=True)
        return
    draft["genre"] = value
    await state.update_data(genre=value)
    await _step_from(state, "confirm")
    await cb.answer()
    await _guarded_edit(cb, _draft_card(draft), _draft_kb())


@router.callback_query(F.data.startswith("vocal:"))
async def cb_vocal(cb: CallbackQuery, state: FSMContext) -> None:
    value = (cb.data or "").split(":", 1)[1]
    draft = await _draft(state)
    if not draft.get("topic"):
        await cb.answer("Сессия истекла — нажми «🎵 Создать песню»", show_alert=True)
        return
    draft["vocal"] = value
    await state.update_data(vocal=value)
    await _step_from(state, "confirm")
    await cb.answer()
    await _guarded_edit(cb, _draft_card(draft), _draft_kb())


@router.callback_query(F.data == "back")
async def cb_back(cb: CallbackQuery, state: FSMContext) -> None:
    draft = await _draft(state)
    if not draft.get("topic"):
        await cb.answer("Сессия истекла — нажми «🎵 Создать песню»", show_alert=True)
        return
    await cb.answer()
    await _guarded_edit(cb, _draft_card(draft), _draft_kb())


@router.callback_query(F.data == "redo")
async def cb_redo(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer("Начинаем заново")
    if cb.from_user and cb.message:
        await _start_form(cb.bot, cb.message.chat.id, cb.from_user.id, state, edit_message=cb.message)


@router.callback_query(F.data == "x:form")
async def cb_cancel_form(cb: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await cb.answer("Отменено")
    await _guarded_edit(cb, "❌ Отменено. Когда захочешь — нажми «🎵 Создать песню».", _main_kb())


@router.callback_query(F.data == "go")
async def cb_go(cb: CallbackQuery, state: FSMContext) -> None:
    draft = await _draft(state)
    topic = draft.get("topic")
    if not topic or not cb.from_user or cb.message is None:
        await cb.answer("Сессия истекла — нажми «🎵 Создать песню»", show_alert=True)
        return
    user_id = cb.from_user.id
    active = await db.get_active_task(user_id)
    if active:
        await cb.answer()
        await _guarded_edit(
            cb,
            f"⏳ Уже есть задача #{active['id']} в работе. Дождись её или /cancel.",
            _task_kb(active["id"]),
        )
        await state.clear()
        return
    limit = await _daily_limit(user_id)
    used = await db.count_user_tasks_today(user_id)
    if used >= limit:
        await cb.answer()
        await state.clear()
        await _guarded_edit(
            cb,
            f"🎫 Лимит на сегодня исчерпан ({used}/{limit}). Пригласи друга (+2 песни) или возвращайся после полуночи по МСК.",
            _share_kb(user_id),
        )
        return
    custom_lyrics = str(draft.get("custom_lyrics") or "")
    task_id = await db.create_task(
        user_id=user_id,
        chat_id=cb.message.chat.id,
        topic=topic,
        mood=str(draft.get("mood") or "auto"),
        genre=str(draft.get("genre") or "auto"),
        vocal=str(draft.get("vocal") or "auto"),
        sid=uuid.uuid4().hex[:12],
        custom_lyrics=custom_lyrics,
    )
    await state.clear()
    await db.log_event("song", user_id, "lyrics" if custom_lyrics else "form")
    pos = await db.queue_position(task_id)
    await cb.answer("Принято!")
    eta_text = await _eta_line()
    await _guarded_edit(
        cb,
        "✅ <b>Принято!</b>\n"
        f"📝 Тема: <b>{_esc(topic)}</b>\n"
        + ("✍️ Стихи: твои (спою как есть)\n" if custom_lyrics else "")
        + f"Задача #{task_id} в очереди (позиция {pos}).\n"
        f"{eta_text}\n"
        "Пришлю сюда MP3, текст и полигональный клип 🎬\n\n"
        "Статус — /status, отмена — /cancel.",
        _task_kb(task_id),
    )


# -------------------------------------------------------------- кнопки-меню


@router.callback_query(F.data == "new")
async def cb_new(cb: CallbackQuery, state: FSMContext) -> None:
    await cb.answer()
    if cb.from_user and cb.message:
        await _start_form(cb.bot, cb.message.chat.id, cb.from_user.id, state, edit_message=cb.message)


@router.callback_query(F.data == "help")
async def cb_help(cb: CallbackQuery) -> None:
    await cb.answer()
    await _guarded_edit(cb, HELP_TEXT, _main_kb())


@router.callback_query(F.data == "status")
async def cb_status(cb: CallbackQuery) -> None:
    await cb.answer()
    if not cb.from_user or cb.message is None:
        return
    active = await db.get_active_task(cb.from_user.id) or await db.get_last_task(cb.from_user.id)
    text = _status_text(active)
    if active and active["status"] == "pending":
        text += f"\nПозиция в очереди: {await db.queue_position(active['id'])}"
    kb = _task_kb(active["id"]) if active and active["status"] in ("pending", "processing") else _main_kb()
    await _guarded_edit(cb, text, kb)


@router.callback_query(F.data == "quota")
async def cb_quota(cb: CallbackQuery) -> None:
    await cb.answer()
    if not cb.from_user:
        return
    limit = await _daily_limit(cb.from_user.id)
    used = await db.count_user_tasks_today(cb.from_user.id)
    await _guarded_edit(cb, _quota_text(used, limit, cb.from_user.id), _main_kb())


@router.callback_query(F.data == "invite")
async def cb_invite(cb: CallbackQuery) -> None:
    """Кнопка «Пригласить друга» — реф-ссылка + шаринг."""
    await cb.answer()
    if not cb.from_user:
        return
    uid = cb.from_user.id
    bonus = await db.get_bonus(uid)
    link = _ref_link(uid)
    try:
        await cb.message.answer(
            "🎁 <b>Приглашай друзей — получай бонусные песни!</b>\n\n"
            "За каждого друга, который запустит бота по твоей ссылке:\n"
            "• тебе <b>+2 песни</b> к дневному лимиту\n"
            "• другу <b>+1 песня</b>\n\n"
            f"Твоя ссылка:\n<code>{_esc(link)}</code>\n"
            f"Уже заработано бонусов: <b>+{bonus}</b>",
            reply_markup=_share_kb(uid, "SongBot"),
            parse_mode="HTML",
        )
    except Exception:  # noqa: BLE001
        log.warning("cb_invite: не удалось отправить", exc_info=True)


@router.callback_query(F.data.startswith("abort:"))
async def cb_abort(cb: CallbackQuery, state: FSMContext) -> None:
    if not cb.from_user or cb.message is None:
        await cb.answer()
        return
    try:
        task_id = int((cb.data or "").split(":", 1)[1])
    except ValueError:
        await cb.answer("Некорректная задача", show_alert=True)
        return
    task = await db.get_task(task_id)
    if not task or int(task["user_id"]) != int(cb.from_user.id):
        await cb.answer("Задача не найдена", show_alert=True)
        return
    result = await db.cancel_task(task_id)
    await state.clear()
    await cb.answer("Отменяю…")
    if result == "cancelled":
        text = f"🛑 Задача #{task_id} отменена."
    elif result == "cancel_requested":
        text = f"🛑 Задача #{task_id} остановится при следующей проверке."
    else:
        text = f"Задача #{task_id}: статус «{result}»."
    await _guarded_edit(cb, text, _main_kb())


# --------------------------------------------------- свободный текст (фолбэк)


@router.message(F.text)
async def on_free_text(message: Message, state: FSMContext) -> None:
    if not message.from_user:
        return
    if (message.text or "").startswith("/"):
        await _send(message.bot, message.chat.id, "Не знаю такую команду 🤔 Список — /help")
        return

    st = await state.get_state()
    is_group = message.chat.type in ("group", "supergroup")
    raw_text = message.text or ""

    # В группах бот не делает песни из каждого сообщения: он либо продолжает
    # мастер /song (если он открыт), либо «слышит НЕУЮТНОЕ» и иногда встревает.
    if is_group:
        if st is not None:
            draft = await _draft(state)
            if draft.get("topic"):
                await _send(
                    message.bot,
                    message.chat.id,
                    _draft_card(draft),
                    _draft_kb(),
                )
            elif st == SongForm.mood.state:
                await _send(message.bot, message.chat.id, "Выбери настроение кнопкой ниже 👇", _choice_kb(MOODS, "mood"))
            elif st == SongForm.genre.state:
                await _send(message.bot, message.chat.id, "Выбери жанр кнопкой ниже 👇", _choice_kb(GENRES, "genre"))
            elif st == SongForm.vocal.state:
                await _send(message.bot, message.chat.id, "Выбери вокал кнопкой ниже 👇", _choice_kb(VOCALS, "vocal"))
        else:
            await _maybe_ambient_banter(message)
        return

    # Личка: любое свободное сообщение — только повод для взаимодействия,
    # но НЕ запуск генерации. Генерация идёт строго через «🎵 Создать песню» →
    # тема/стихи → черновик → «🚀 Создать песню».
    active = await db.get_active_task(message.from_user.id)
    if active:
        text = _status_text(active)
        if active["status"] == "pending":
            text += f"\nПозиция в очереди: {await db.queue_position(active['id'])}"
        await _send(message.bot, message.chat.id, text, _task_kb(active["id"]))
        return
    if st is not None:
        draft = await _draft(state)
        if draft.get("topic"):
            await _send(message.bot, message.chat.id, _draft_card(draft), _draft_kb())
            return
        # Состояние без черновика (например, после рестарта) — сбрасываем и
        # показываем меню, чтобы пользователь прошёл путь заново.
        await state.clear()
    smalltalk = _looks_like_smalltalk(raw_text)
    log.info(
        "Личка: свободный текст (user=%s, %s) -> ответ с меню, генерация не запускается",
        message.from_user.id,
        "smalltalk" if smalltalk else "меню",
    )
    if smalltalk:
        await _reply_smalltalk(message)
        return
    await _send(
        message.bot,
        message.chat.id,
        "👋 Принял сообщение! Чтобы сделать песню — нажми <b>🎵 Создать песню</b> в меню.\n"
        "Дальше напиши тему или пришли свои стихи, проверь черновик и запусти генерацию кнопкой "
        "<b>🚀 Создать песню</b>.\n\n"
        "Через ~30–60 секунд пришлю MP3, текст и полигональный клип 🎬",
        _main_kb(),
    )


@router.message()
async def on_any_other(message: Message, state: FSMContext) -> None:
    """Любое сообщение без текста (стикер, фото, голос, видео…) — не молчим.

    В личке отвечаем подсказкой с главным меню; в группах — только если это
    ответ на сообщение бота (иначе не спамим на каждый стикер).
    """
    if not message.from_user or message.from_user.is_bot:
        return
    is_group = message.chat.type in ("group", "supergroup")
    if is_group:
        replied = message.reply_to_message
        replied_user = replied.from_user if replied else None
        bot_username = (getattr(message.bot, "username", None) or "").lower()
        replied_to_bot = bool(
            replied_user
            and (
                (getattr(message.bot, "id", None) and replied_user.id == message.bot.id)
                or (bot_username and (replied_user.username or "").lower() == bot_username)
            )
        )
        if not replied_to_bot:
            return
    await _send(
        message.bot,
        message.chat.id,
        "🙂 Я понимаю только текст. Нажми <b>🎵 Создать песню</b> в меню, "
        "чтобы выбрать тему или прислать свои стихи.\n"
        "Что я умею — /help.",
        _main_kb(),
    )


# ------------------------------------------------------------------- воркер


def _filename(title: str, ext: str) -> str:
    safe = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", title or "song").strip(" .")
    safe = re.sub(r"\s+", " ", safe)[:60] or "song"
    return f"{safe}.{ext or 'mp3'}"


async def _defer_remote(task: dict[str, Any], not_before: float) -> None:
    """Отдать отложенную задачу в Cloudflare Worker (KV).

    SQLite на Render Free эфемерный: пока Render спит, задача в нём пропадёт.
    Worker по cron разбудит Render в срок и пришлёт задачу обратно на
    /internal/resume — так отложенный вокал не теряется.
    """
    base = getattr(config, "ROUTER_URL", "") or ""
    if not base:
        return
    payload = {
        "sid": task.get("sid") or "",
        "at": float(not_before),
        "task": {
            "user_id": int(task["user_id"]),
            "chat_id": int(task["chat_id"]),
            "topic": task["topic"],
            "mood": task["mood"],
            "genre": task["genre"],
            "vocal": task["vocal"],
            "custom_lyrics": task.get("custom_lyrics") or "",
            "created_at": float(task.get("created_at") or time.time()),
        },
    }
    try:
        import aiohttp

        async with aiohttp.ClientSession() as s:
            async with s.post(
                f"{base.rstrip('/')}/defer",
                json=payload,
                headers={
                    "X-Songbot-Secret": config.WEBHOOK_SECRET_RAW,
                    "User-Agent": "songbot-bot/1.0",
                },
                timeout=aiohttp.ClientTimeout(total=15),
            ) as r:
                log.info(
                    "defer -> worker HTTP %s (sid=%s, at=%s)",
                    r.status,
                    payload["sid"],
                    int(not_before),
                )
    except Exception:  # noqa: BLE001
        log.warning("не удалось отдать отложенную задачу воркеру", exc_info=True)


async def process_task(bot: Bot, task: dict[str, Any]) -> None:
    task_id = int(task["id"])
    chat_id = int(task["chat_id"])
    user_id = int(task["user_id"])
    log.info("Задача #%s: старт (тема=%r)", task_id, task["topic"][:80])
    try:
        if await db.is_cancel_requested(task_id):
            raise TaskCancelled()
        custom_lyrics = str(task.get("custom_lyrics") or "").strip()
        try:
            if custom_lyrics:
                plan = await llm.generate_plan(
                    task["topic"],
                    task["mood"],
                    task["genre"],
                    task["vocal"],
                    custom_lyrics=custom_lyrics,
                )
            else:
                plan = await llm.generate_plan(task["topic"], task["mood"], task["genre"], task["vocal"])
        except llm.PlanRefusal as exc:
            await db.finish_task(task_id, "failed", error=f"refusal: {exc}")
            await _send(bot, chat_id, f"🚫 {_esc(exc)}")
            return
        except Exception as exc:  # noqa: BLE001
            log.exception("Задача #%s: LLM упал", task_id)
            await db.finish_task(task_id, "failed", error=f"plan: {exc}")
            await _send(bot, chat_id, "😔 Не смог придумать текст песни. Попробуй ещё раз позже.")
            return

        await db.save_plan(task_id, plan.title, plan.style, plan.lyrics)
        log.info("Задача #%s: план «%s» (%s, %s, %d bpm)", task_id, plan.title, plan.source, plan.preset, plan.bpm)

        await _send(
            bot,
            chat_id,
            f"🎼 <b>{_esc(plan.title)}</b>\n"
            f"🎸 {_esc(GENRE_LABEL.get(task['genre'], task['genre']))} · {_esc(MOOD_LABEL.get(task['mood'], task['mood']))}\n\n"
            "Генерирую звук… ⏳",
        )

        try:
            result = await pipeline.generate_song(plan, cancel_check=lambda: db.is_cancel_requested(task_id))
        except pipeline.VocalRetry as exc:
            elapsed = time.time() - float(task.get("created_at") or time.time())
            max_wait = float(getattr(config, "VOCAL_MAX_WAIT_HOURS", 36)) * 3600.0
            reason_human = _humanize_reason(exc.reason)
            if elapsed + exc.eta_seconds > max_wait:
                # Ждём уже дольше лимита — отдаём демо-версию с честным пояснением.
                await _send(
                    bot,
                    chat_id,
                    f"⏳ Вокал-генератор недоступен ({_esc(reason_human)}), "
                    f"ждать ещё {_fmt_wait(exc.eta_seconds)} — дольше положенного. "
                    "Отдаю демо-инструментал, чтобы не томить.",
                )
                result = await pipeline.generate_song(
                    plan,
                    cancel_check=lambda: db.is_cancel_requested(task_id),
                    force_fallback=True,
                )
            else:
                not_before = time.time() + exc.eta_seconds
                await db.defer_task(task_id, not_before, note=exc.reason)
                await _defer_remote(task, not_before)
                await db.log_event("deferred", user_id)
                await _send(
                    bot,
                    chat_id,
                    "⏳ <b>Вокал-генератор сейчас недоступен.</b>\n"
                    f"Причина: {_esc(reason_human)}\n"
                    f"Повторю попытку через {_fmt_wait(exc.eta_seconds)} "
                    f"(≈ {_msk_clock(exc.eta_seconds)}).\n"
                    "Задача остаётся в очереди — как только получится, пришлю песню.\n"
                    "Отменить — /cancel.",
                    _task_kb(task_id),
                )
                log.info(
                    "Задача #%s отложена на %dс (%s)",
                    task_id,
                    int(exc.eta_seconds),
                    exc.reason[:160],
                )
                return
        except TaskCancelled:
            await db.finish_task(task_id, "cancelled")
            await _send(bot, chat_id, "🛑 Генерация отменена.")
            return
        except Exception as exc:  # noqa: BLE001
            log.exception("Задача #%s: водопад упал", task_id)
            await db.finish_task(task_id, "failed", error=str(exc))
            await _send(bot, chat_id, "😔 Не получилось сгенерировать звук. Попробуй ещё раз чуть позже.")
            return

        if await db.is_cancel_requested(task_id):
            await db.finish_task(task_id, "cancelled")
            await _send(bot, chat_id, "🛑 Генерация отменена.")
            return

        ext, audio = await asyncio.to_thread(
            audio_utils.normalize_audio, result.audio_bytes, config.SONGBOT_MP3_BITRATE
        )
        if not audio:
            await db.finish_task(task_id, "failed", error="пустое аудио")
            await _send(bot, chat_id, "😔 Получился пустой файл. Попробуй ещё раз.")
            return

        provider = result.provider
        # Мастеринг на CPU Space (не на Render): громкость −14 LUFS, EQ/компрессор/
        # лимитер, MP3 256k. Если Space недоступен — просто оставляем исходный звук.
        if ext == "mp3" and provider != "local-synth":
            mastered = await mastering.master_audio(
                audio, bitrate=config.SONGBOT_MP3_BITRATE
            )
            if mastered:
                audio = mastered
        provider_label = PROVIDER_LABEL.get(provider, provider)
        thumb: bytes | None = None
        if result.thumbnail:
            thumb = await asyncio.to_thread(audio_utils.resize_cover, result.thumbnail)
        if not thumb:
            thumb = await asyncio.to_thread(audio_utils.make_thumbnail, plan.title, f"SongBot · {provider_label}")

        caption = (
            f"🎵 <b>{_esc(plan.title)}</b>\n"
            f"🎚 {_esc(plan.style)}\n"
            f"🤖 {_esc(provider_label)}\n"
            f"💚 @{_esc(_bot_username())}"
        )
        filename = _filename(plan.title, ext)
        audio_file = BufferedInputFile(audio, filename=filename)
        sent = False
        thumb_file = BufferedInputFile(thumb, filename="cover.jpg") if thumb else None
        share_kb = _share_kb(user_id, plan.title)
        try:
            await bot.send_audio(
                chat_id,
                audio=audio_file,
                title=plan.title[:64],
                performer="SongBot",
                caption=caption,
                parse_mode="HTML",
                thumbnail=thumb_file,
                reply_markup=share_kb,
            )
            sent = True
        except TelegramBadRequest as exc:
            log.warning("send_audio с обложкой не удался (%s) — пробую без обложки", exc)
            try:
                await bot.send_audio(
                    chat_id,
                    audio=BufferedInputFile(audio, filename=filename),
                    title=plan.title[:64],
                    performer="SongBot",
                    caption=caption,
                    parse_mode="HTML",
                    reply_markup=share_kb,
                )
                sent = True
            except TelegramAPIError as exc2:
                log.warning("send_audio не удался: %s", exc2)
        except TelegramAPIError as exc:
            log.warning("send_audio не удался: %s", exc)

        if not sent:
            await db.finish_task(task_id, "failed", error="не удалось отправить аудио в Telegram")
            await _send(bot, chat_id, "😔 Сгенерировал песню, но не смог отправить файл. Попробуй ещё раз.")
            return

        if plan.lyrics and not plan.instrumental:
            lyrics = plan.lyrics.strip()
            if len(lyrics) > 3800:
                lyrics = lyrics[:3800] + "…"
            await _send(bot, chat_id, f"📝 <b>Текст песни</b>\n\n<pre>{_esc(lyrics)}</pre>")

        # Полигональное видео под трек (рендер на HF Space, CPU — не тратит квоту).
        if bool(getattr(config, "POLY_VIDEO_ENABLED", True)):
            try:
                await _send(bot, chat_id, "🎬 Рисую полигональное видео под трек… ⏳")
                video_bytes = await video_poly.make_poly_video(
                    audio,
                    style=f"{plan.style_key} {plan.style}",
                    seed=task_id,
                    watermark=f"@{_bot_username()}",
                    hook=_video_hook(plan),
                )
                await bot.send_video(
                    chat_id,
                    video=BufferedInputFile(
                        video_bytes, filename=_filename(plan.title, "mp4")
                    ),
                    caption=(
                        f"🎬 <b>{_esc(plan.title)}</b>\n"
                        f"🟣 Полигональное видео · {_esc(plan.style)}\n"
                        f"💚 @{_esc(_bot_username())}"
                    ),
                    parse_mode="HTML",
                    supports_streaming=True,
                    reply_markup=_share_kb(user_id, plan.title),
                )
                await db.log_event("video", user_id, provider)
            except Exception:  # noqa: BLE001
                log.warning(
                    "Задача #%s: полигональное видео не получилось",
                    task_id,
                    exc_info=True,
                )

        await db.finish_task(task_id, "done", provider=provider)
        await db.log_event("song_done", user_id, provider)
        log.info("Задача #%s: готово (%s, %d КБ)", task_id, provider, len(audio) // 1024)
    except TaskCancelled:
        await db.finish_task(task_id, "cancelled")
        await _send(bot, chat_id, "🛑 Генерация отменена.")
    except Exception as exc:  # noqa: BLE001
        log.exception("Задача #%s: необработанная ошибка", task_id)
        try:
            await db.finish_task(task_id, "failed", error=str(exc))
        except Exception:  # noqa: BLE001
            pass
        await _send(bot, chat_id, "😔 Внутренняя ошибка при генерации. Попробуй ещё раз позже.")


async def worker_loop(bot: Bot, worker_id: int = 1) -> None:
    log.info("Воркер #%d запущен", worker_id)
    while True:
        try:
            task = await db.claim_next_task()
        except Exception:  # noqa: BLE001
            log.exception("Воркер #%d: claim_next_task упал", worker_id)
            await asyncio.sleep(3.0)
            continue
        if task is None:
            await asyncio.sleep(2.0)
            continue
        try:
            await process_task(bot, task)
        except Exception:  # noqa: BLE001
            log.exception("Воркер #%d: process_task упал", worker_id)


# ------------------------------------------------------------------- запуск


async def _keepalive() -> None:
    """Анти-сон Render free.

    При KEEPALIVE=1 — пингуем свой /healthz каждые 5 минут постоянно.
    При KEEPALIVE=0 (по умолчанию) — только пока в очереди есть задачи, чтобы
    сервис не заснул посреди генерации; в простое спит и не жжёт 750ч/мес.
    """
    import aiohttp

    url = f"{config.PUBLIC_BASE_URL}/healthz"
    await asyncio.sleep(120)
    while True:
        try:
            need_ping = config.KEEPALIVE or (await db.runnable_tasks_count()) > 0
        except Exception:  # noqa: BLE001
            need_ping = config.KEEPALIVE
        if need_ping:
            try:
                async with aiohttp.ClientSession() as s:
                    async with s.get(url, timeout=aiohttp.ClientTimeout(total=25)) as r:
                        log.info("keep-alive %s -> %s", url, r.status)
            except Exception:  # noqa: BLE001
                log.warning("keep-alive ping не удался", exc_info=True)
        await asyncio.sleep(300)


def _build_dispatcher() -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)
    return dp


class DedupeWebhookHandler(SimpleRequestHandler):
    """Webhook с дедупликацией update_id.

    Telegram (и роутер-воркер перед ним) ретраят доставку, когда бэкенд
    холодно стартует, поэтому один и тот же апдейт может прийти дважды.
    Виденные update_id помечаются в БД (processed_updates); дубликат
    молча ack'ается 200 без повторной обработки.
    """

    async def handle(self, request: object) -> object:
        from aiohttp import web as _web

        bot = await self.resolve_bot(request)
        if not self.verify_secret(
            request.headers.get("X-Telegram-Bot-Api-Secret-Token", ""), bot
        ):
            return _web.Response(body="Unauthorized", status=401)
        try:
            # aiogram 3.34+: session.json_loads по умолчанию None, поэтому
            # request.json(loads=None) падал бы TypeError (раньше было json.loads).
            loads = getattr(bot.session, "json_loads", None) or json.loads
            update = loads((await request.read()).decode("utf-8"))
        except Exception:  # noqa: BLE001
            log.warning("webhook: не смог разобрать JSON апдейта", exc_info=True)
            return _web.json_response({}, dumps=bot.session.json_dumps)

        update_id = 0
        if isinstance(update, dict):
            try:
                update_id = int(update.get("update_id") or 0)
            except (TypeError, ValueError):
                update_id = 0
        if update_id > 0:
            try:
                fresh = await db.mark_update_seen(update_id)
            except Exception:  # noqa: BLE001
                fresh = True  # при сбое БД лучше рискнуть повтором, чем потерять
            if not fresh:
                log.info("Дубликат апдейта %d — пропускаю", update_id)
                return _web.json_response({}, dumps=bot.session.json_dumps)

        feed_update_task = asyncio.create_task(
            self._background_feed_update(bot=bot, update=update)
        )
        self._background_feed_update_tasks.add(feed_update_task)
        feed_update_task.add_done_callback(self._background_feed_update_tasks.discard)
        return _web.json_response({}, dumps=bot.session.json_dumps)


async def _setup_bot(bot: Bot) -> None:
    global _BOT_USERNAME
    try:
        me = await bot.get_me()
        _BOT_USERNAME = getattr(me, "username", "") or ""
        log.info("Бот: @%s", _BOT_USERNAME)
    except Exception:  # noqa: BLE001
        log.warning("get_me не удался", exc_info=True)
    try:
        from aiogram.types import BotCommand

        await bot.set_my_commands(
            [
                BotCommand(command="song", description="🎵 Создать песню"),
                BotCommand(command="status", description="📊 Статус задачи"),
                BotCommand(command="quota", description="🎫 Остаток лимита"),
                BotCommand(command="cancel", description="🛑 Отменить задачу"),
                BotCommand(command="help", description="❓ Помощь"),
            ]
        )
    except Exception:  # noqa: BLE001
        log.warning("set_my_commands не удался", exc_info=True)


async def _run_webhook(bot: Bot, dp: Dispatcher) -> None:
    from aiohttp import web

    from aiogram.webhook.aiohttp_server import setup_application

    secret = config.WEBHOOK_SECRET_RAW
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}", secret or ""):
        secret = secrets.token_urlsafe(24)[:32]
        log.warning("WEBHOOK_SECRET пуст/невалиден — сгенерирован случайный, webhook пересоздастся")
    hook_path = f"/webhook/{secret}"
    app = web.Application(client_max_size=16 * 1024 * 1024)

    async def health(_request: object) -> object:
        try:
            q = await db.queue_size()
            active = await db.active_tasks_count()
        except Exception:  # noqa: BLE001
            q, active = -1, -1
        return web.json_response(
            {
                "ok": True,
                "app": "songbot",
                "ver": config.APP_VERSION,
                "boot": int(time.time() - _START_TS),
                "hb_age": round(time.time() - _HB_TS, 1),
                "queue": q,
                "active": active,
                "providers": pipeline.provider_health(),
                "tg": _TG_WEBHOOK,
            }
        )

    app.router.add_get("/", health)
    app.router.add_get("/healthz", health)

    async def resume_task(request: Any) -> Any:
        """Вернуть отложенную задачу из Worker'а (KV) после пробуждения Render.

        Защищено тем же секретом, что и webhook (заголовок X-Songbot-Secret).
        """
        given = request.headers.get("X-Songbot-Secret", "")
        if not secrets.compare_digest(given, secret):
            return web.Response(status=401)
        try:
            data = await request.json()
        except Exception:  # noqa: BLE001
            return web.json_response({"ok": False, "error": "bad json"}, status=400)
        t = data.get("task") if isinstance(data, dict) else None
        if not isinstance(t, dict):
            return web.json_response({"ok": False, "error": "no task"}, status=400)
        topic = str(t.get("topic") or "").strip()[: config.MAX_TOPIC_LEN]
        if not topic:
            return web.json_response({"ok": False, "error": "no topic"}, status=400)
        try:
            task_id = await db.add_resumed_task(
                sid=str(data.get("sid") or t.get("sid") or "")[:64],
                user_id=int(t.get("user_id") or 0),
                chat_id=int(t.get("chat_id") or 0),
                topic=topic,
                mood=str(t.get("mood") or "auto"),
                genre=str(t.get("genre") or "auto"),
                vocal=str(t.get("vocal") or "auto"),
                created_at=float(t.get("created_at") or 0.0),
                custom_lyrics=str(t.get("custom_lyrics") or ""),
            )
        except Exception:  # noqa: BLE001
            log.exception("resume: не удалось добавить задачу")
            return web.json_response({"ok": False}, status=500)
        log.info("resume: sid=%s -> %s", str(data.get("sid") or "-")[:24], task_id if task_id else "уже есть")
        return web.json_response({"ok": True, "task_id": task_id})

    app.router.add_post("/internal/resume", resume_task)
    DedupeWebhookHandler(dispatcher=dp, bot=bot, secret_token=secret).register(app, path=hook_path)
    setup_application(app, dp, bot=bot)

    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", config.PORT).start()
    log.info("webhook-режим: %s (порт %d)", config.PUBLIC_BASE_URL, config.PORT)

    webhook_url = config.WEBHOOK_URL or f"{config.PUBLIC_BASE_URL}{hook_path}"
    try:
        await bot.set_webhook(
            webhook_url, secret_token=secret, drop_pending_updates=False
        )
        log.info("webhook установлен: %s", webhook_url)
    except Exception:  # noqa: BLE001
        log.exception("set_webhook не удался — переключаюсь на polling")
        try:
            await bot.delete_webhook(drop_pending_updates=False)
        except Exception:  # noqa: BLE001
            pass
        await dp.start_polling(bot)
        return

    asyncio.create_task(_keepalive())
    asyncio.create_task(_tg_diag_loop(bot))
    await asyncio.Event().wait()


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    if not config.TELEGRAM_TOKEN:
        raise SystemExit(
            "Нет SONGBOT_TELEGRAM_TOKEN — создай отдельного бота у @BotFather и положи токен в .env"
        )
    await db.init_db()
    requeued = await db.requeue_stale_tasks()
    try:
        pruned = await db.prune_processed_updates()
    except Exception:  # noqa: BLE001
        pruned = -1
    synced = await db.sync_suno_accounts()
    log.info(
        "SongBot %s: лимит %d/день, LLM=%s, Suno-аккаунтов=%d, HF=%s, 2captcha=%s, "
        "ACE-HF=%s, переочередено=%d, дедуп-очищено=%s",
        config.APP_VERSION,
        config.DAILY_LIMIT,
        ", ".join(llm.targets_summary()[:6]) or "шаблон",
        synced,
        "вкл" if config.HF_TOKEN else "выкл",
        "вкл" if config.TWOCAPTCHA_KEY else "выкл",
        (", ".join(config.ACESTEP_HF_SPACES) + ("" if config.ACESTEP_HF_TOKEN else " (аноним)"))
        if (getattr(config, "ACESTEP_HF_ENABLED", False) and config.ACESTEP_HF_SPACES)
        else "выкл",
        requeued,
        pruned,
    )

    bot = Bot(token=config.TELEGRAM_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = _build_dispatcher()

    asyncio.create_task(_heartbeat_loop())
    workers = max(1, int(getattr(config, "WORKERS", 1)))
    for i in range(workers):
        asyncio.create_task(worker_loop(bot, i + 1))

    await _setup_bot(bot)

    if config.PUBLIC_BASE_URL:
        await _run_webhook(bot, dp)
    else:
        await bot.delete_webhook(drop_pending_updates=True)
        log.info("polling-режим (PUBLIC_URL/RENDER_EXTERNAL_URL не заданы)")
        await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
