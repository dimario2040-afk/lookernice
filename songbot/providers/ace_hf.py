"""ACE-Step 1.5 через публичные ZeroGPU Space'ы Hugging Face (бесплатно, без карты).

Замена Modal-бэкенду, которому нужна привязанная карта: готовые gradio-приложения
ACE-Step 1.5 (XL 4B turbo) на ZeroGPU-тарифе HF. Протокол — gradio_client,
эндпоинт ``/generation_wrapper`` (49 аргументов, одинаковый у флагмана и форков).
gradio_client синхронный, поэтому вызов уходит в отдельный поток
(``asyncio.to_thread``); отмена на середине не рвёт поток — задача на Space
может доработать вхолостую.

Квота ZeroGPU считается на вызывающего (IP анонимно / токен HF), а не на Space:
- анонимно ~2 мин GPU/день, бесплатный HF-аккаунт ~5 мин/день, PRO 40 мин;
- сброс через 24 часа после первого использования;
- хендлер плейграунда запрашивает 180с GPU: при остатке меньше генерация
  отклоняется с «Try again in HH:MM:SS» — это не ошибка Space, это квота.

Плейс (title/lyrics/bpm/...) делает наш LLM-планировщик, поэтому встроенный
LM-планировщик Space (параметр thinking) всегда выключен.

Клиент gradio_client импортируется мягко: если пакет не установлен, уровень
честно отвечает ProviderUnavailable. Тесты подменяют ``ace_hf._GradioClient``.
"""
from __future__ import annotations

import asyncio
import base64
import logging
import os
import re
import time
from typing import Any, Awaitable, Callable

from .. import config
from .base import ProviderError, ProviderUnavailable, SongResult, TaskCancelled

log = logging.getLogger("songbot.ace_hf")

try:  # тяжёлая зависимость — если её нет, уровень просто выключен
    from gradio_client import Client as _GradioClient
except Exception:  # noqa: BLE001
    _GradioClient = None  # type: ignore[assignment]

# cooldown отдельных Space'ов (имя -> monotonic-время, до которого не трогаем).
_space_cooldowns: dict[str, float] = {}

# «Try again in 23:41:34» из сообщения об исчерпании квоты ZeroGPU.
_QUOTA_RE = re.compile(r"Try again in (\d{1,2}):(\d{2}):(\d{2})", re.IGNORECASE)

# «Model not fully initialized» — Space поднялся, но модели не загрузились
# (наблюдается на публичном флагмане). Лечится только перезапуском Space
# со стороны владельца, поэтому длинный cooldown.
_BROKEN_MARKS = ("not fully initialized", "missing components", "model not loaded")

_AUDIO_SLOTS = 8  # первые 8 выходов generation_wrapper — аудио-семплы
_STATUS_SLOT = 10  # текст статуса генерации


def _reset_space_cooldowns() -> None:
    """Сброс cooldown'ов Space'ов (тесты/диагностика)."""
    _space_cooldowns.clear()


def _cooldown_space(name: str, seconds: float) -> None:
    if seconds > 0:
        _space_cooldowns[name] = time.monotonic() + seconds
        log.info("ACE-HF: Space %s на cooldown %.0fс", name, seconds)


def _cooldown_left(name: str, now: float | None = None) -> float:
    now = time.monotonic() if now is None else now
    return max(0.0, _space_cooldowns.get(name, 0.0) - now)


def _token() -> str:
    """ACESTEP_HF_TOKEN, иначе общий HF_TOKEN (он же включает MusicGen-фолбэк)."""
    return (
        str(getattr(config, "ACESTEP_HF_TOKEN", "") or "").strip()
        or str(getattr(config, "HF_TOKEN", "") or "").strip()
    )


def _caption(plan: Any) -> str:
    raw = str(getattr(plan, "ace_caption", "") or "").strip()
    if raw:
        return raw[:2000]
    style = str(getattr(plan, "style", "") or "").strip() or "pop song"
    return style[:2000]


def _split_space(entry: str) -> tuple[str, str]:
    """Запись списка Space'ов: ``space/id`` (playground) или ``space/id#jam``.

    Возвращает (id_space, протокол). Протокол:
      * ``playground`` — /generation_wrapper (49 аргументов, плейграунд v1.5);
      * ``jam`` — /generate (prompt, lyrics, duration, ...), возвращает WAV
        data-URL (наш форк MoleHistory/ace-step-jam-ru).
    """
    raw = str(entry or "").strip()
    sid, _, proto = raw.partition("#")
    return sid.strip(), (proto.strip().lower() or "playground")


def _lyrics(plan: Any) -> str:
    if bool(getattr(plan, "instrumental", False)):
        return "[Instrumental]"
    return str(getattr(plan, "lyrics", "") or "")


def _jam_duration(plan: Any) -> float:
    """Длительность для jam-протокола: 10..240с (time_limit Space'а = 240с)."""
    try:
        duration = float(getattr(plan, "duration", 0.0) or 0.0)
    except (TypeError, ValueError):
        duration = 0.0
    if duration <= 0:
        return 90.0
    return float(max(10.0, min(240.0, duration)))


def _build_args(plan: Any) -> list[Any]:
    """49 аргументов /generation_wrapper (порядок как в UI плейграунда v1.5)."""
    lyrics = _lyrics(plan)
    language = str(getattr(plan, "language", "") or "").strip().lower() or "ru"
    try:
        bpm = int(getattr(plan, "bpm", 0) or 0)
    except (TypeError, ValueError):
        bpm = 0
    key = str(getattr(plan, "key", "") or "").strip()[:20]
    try:
        duration = float(getattr(plan, "duration", 0.0) or 0.0)
    except (TypeError, ValueError):
        duration = 0.0
    if not (10.0 <= duration <= 600.0):
        duration = -1.0  # -1 = авто-длительность на стороне Space
    return [
        str(getattr(config, "ACESTEP_HF_MODEL", "acestep-v15-xl-turbo") or "acestep-v15-xl-turbo"),
        "custom",  # режим: свой caption+lyrics, LM-планировщик Space не нужен
        None,  # simple_query_input
        "unknown",  # simple_vocal_language
        _caption(plan),  # 4: Prompt (англ. описание звучания)
        lyrics[:6000],  # 5: Lyrics
        bpm,  # 6
        key,  # 7
        "4",  # 8: time signature
        language,  # 9: vocal language
        max(1, int(getattr(config, "ACESTEP_STEPS", 8) or 8)),  # 10: DiT steps
        7.0,  # 11: guidance
        True,  # 12: random seed
        "-1",  # 13: seed
        None,  # 14: reference audio
        duration,  # 15: audio duration (сек)
        1,  # 16: batch size
        None,  # 17: source audio
        None,  # 18: audio codes
        0.0,  # 19: repaint start
        -1,  # 20: repaint end
        "Fill the audio semantic mask based on the given conditions:",
        1.0,  # 22: cover strength
        "text2music",  # 23: task type
        False,  # 24: use ADG
        0.0,  # 25: cfg interval start
        1.0,  # 26: cfg interval end
        3.0,  # 27: shift
        "ode",  # 28: inference method
        "",  # 29: custom timesteps
        "mp3",  # 30: audio format
        0.85,  # 31: LM temperature (не используется при thinking=False)
        False,  # 32: thinking (LM-планировщик Space) — план делает наш LLM
        2.0,  # 33: LM cfg
        0.0,  # 34: LM top-k
        0.9,  # 35: LM top-p
        "NO USER INPUT",  # 36: LM negative prompt
        True,  # 37: use_cot_metas
        True,  # 38: use_cot_caption
        True,  # 39: use_cot_language
        False,  # 40*: constrained decoding debug
        True,  # 41*: allow LM batch
        False,  # 42*: auto score
        False,  # 43*: auto LRC
        0.5,  # 44*: score scale
        8,  # 45*: LM batch chunk
        None,  # 46*: track name (completeness)
        [],  # 47*: complete track classes
        False,  # 48*: autogen
    ]


def _parse_quota_seconds(message: str) -> int | None:
    """«Try again in 23:41:34» → секунды до сброса квоты."""
    m = _QUOTA_RE.search(message)
    if not m:
        return None
    h, mi, s = int(m.group(1)), int(m.group(2)), int(m.group(3))
    return h * 3600 + mi * 60 + s


def _extract_status(result: Any) -> str:
    if isinstance(result, (list, tuple)) and len(result) > _STATUS_SLOT:
        return str(result[_STATUS_SLOT] or "").strip()
    return ""


def _read_audio_file(path: str) -> tuple[bytes, str]:
    with open(path, "rb") as f:
        data = f.read()
    if not data:
        raise ProviderError("ace-hf: пустой аудиофайл")
    ext = os.path.splitext(path)[1].lstrip(".").lower() or "mp3"
    return data, ext


def _extract_audio(result: Any, proto: str = "playground") -> tuple[bytes, str]:
    """Достать аудио из ответа Space'а.

    * jam — строка-данные ``data:audio/wav;base64,...`` (наш форк JAM);
    * playground — 38-элементный tuple, аудио в слотах 0..7 (пути к файлам).
    """
    if proto == "jam":
        if isinstance(result, str) and result.startswith("data:audio"):
            head, _, payload = result.partition(",")
            try:
                data = base64.b64decode(payload)
            except Exception as exc:  # noqa: BLE001
                raise ProviderError(f"ace-hf: битый base64 от Space: {exc}") from exc
            if not data:
                raise ProviderError("ace-hf: пустое аудио в data-URL")
            ext = "wav" if "wav" in head.lower() else "mp3"
            return data, ext
        text = str(result or "").strip().replace("\n", " ")
        raise ProviderError(f"ace-hf: неожиданный ответ Space: {text[:200] or 'пусто'}")
    if not isinstance(result, (list, tuple)):
        raise ProviderError(f"ace-hf: неожиданный результат: {str(result)[:200]}")
    for idx in range(min(_AUDIO_SLOTS, len(result))):
        item = result[idx]
        path = ""
        if isinstance(item, str) and item.strip():
            path = item.strip()
        elif isinstance(item, dict):
            raw = item.get("path") or item.get("url") or ""
            path = str(raw or "").strip()
        if not path:
            continue
        if path.startswith(("http://", "https://")):
            continue  # gradio_client скачивает файлы сам; URL не ждём
        if os.path.exists(path):
            return _read_audio_file(path)
    status = _extract_status(result)
    raise ProviderError(f"ace-hf: без аудио ({status or 'пустой результат'})")


def _predict_space(entry: str, plan: Any, token: str) -> Any:
    """Синхронный вызов Space через gradio_client (работает в потоке).

    В gradio_client 2.x параметр токена называется ``token`` (в 1.x был
    ``hf_token``) — передаём только когда он есть.
    """
    if _GradioClient is None:
        raise ProviderUnavailable("ace-hf: gradio_client не установлен")
    sid, proto = _split_space(entry)
    kwargs: dict[str, Any] = {"verbose": False}
    if token:
        kwargs["token"] = token
    client = _GradioClient(sid, **kwargs)
    if proto == "jam":
        return client.predict(
            prompt=_caption(plan),
            lyrics=_lyrics(plan)[:6000],
            audio_duration=_jam_duration(plan),
            infer_step=max(1, int(getattr(config, "ACESTEP_STEPS", 8) or 8)),
            guidance_scale=7.0,
            seed=-1,
            lora_name_or_path="",
            lora_weight=0.8,
            api_name="/generate",
        )
    return client.predict(*_build_args(plan), api_name="/generation_wrapper")


async def _is_cancelled(cancel_check: Callable[[], Awaitable[bool]] | None) -> bool:
    if cancel_check is None:
        return False
    return bool(await cancel_check())


async def generate_ace_hf(
    plan: Any,
    *,
    cancel_check: Callable[[], Awaitable[bool]] | None = None,
) -> SongResult:
    """Сгенерировать песню через ZeroGPU Space'ы ACE-Step 1.5.

    Пробует Space'ы из ``config.ACESTEP_HF_SPACES`` по очереди, помня cooldown
    упавших. Квота ZeroGPU общая для всех Space'ов, поэтому её исчерпание
    ставит на cooldown весь список до времени сброса.
    """
    if not bool(getattr(config, "ACESTEP_HF_ENABLED", False)):
        raise ProviderUnavailable("ace-hf: ACESTEP_HF_ENABLED выключен")
    spaces = list(getattr(config, "ACESTEP_HF_SPACES", []) or [])
    if not spaces:
        raise ProviderUnavailable("ace-hf: ACESTEP_HF_SPACES пуст")
    if _GradioClient is None:
        raise ProviderUnavailable("ace-hf: gradio_client не установлен")

    token = _token()
    timeout = float(getattr(config, "ACESTEP_HF_TIMEOUT", 900.0) or 900.0)
    if timeout <= 0:
        timeout = 900.0

    now = time.monotonic()
    alive = [s for s in spaces if _cooldown_left(s, now) <= 0]
    if not alive:
        soonest = min(_cooldown_left(s, now) for s in spaces)
        raise ProviderUnavailable(
            f"ace-hf: все Space'ы на cooldown (ещё {int(soonest)}с)"
        )

    if await _is_cancelled(cancel_check):
        raise TaskCancelled()

    errors: list[str] = []
    for space in alive:
        if await _is_cancelled(cancel_check):
            raise TaskCancelled()
        try:
            result = await asyncio.wait_for(
                asyncio.to_thread(_predict_space, space, plan, token),
                timeout=timeout,
            )
        except asyncio.TimeoutError:
            # Поток gradio_client продолжит жить вхолостую — TaskCancelled не рвёт его.
            _cooldown_space(space, float(getattr(config, "ACESTEP_HF_COOLDOWN", 1800)))
            errors.append(f"{space}: таймаут {timeout:.0f}с")
            continue
        except Exception as exc:  # noqa: BLE001
            message = str(exc)
            low = message.lower()
            if "quota" in low or _QUOTA_RE.search(message):
                # Квота общая на всех — гасим весь список до сброса.
                reset_in = _parse_quota_seconds(message)
                cooldown = float(
                    reset_in
                    if reset_in is not None
                    else float(getattr(config, "ACESTEP_HF_QUOTA_COOLDOWN", 3600))
                )
                cooldown = min(cooldown + 60.0, 24 * 3600.0)
                for s in spaces:
                    _cooldown_space(s, cooldown)
                raise ProviderUnavailable(
                    f"ace-hf: квота ZeroGPU исчерпана ({message[:200]})"
                ) from exc
            if "401" in message or "unauthorized" in low or "invalid token" in low:
                raise ProviderUnavailable(
                    f"ace-hf: проблема HF-токена ({message[:180]})"
                ) from exc
            _cooldown_space(space, float(getattr(config, "ACESTEP_HF_COOLDOWN", 1800)))
            errors.append(f"{space}: {message[:180]}")
            continue

        # Успешный predict ещё не значит готовое аудио: Space-плейграунд может
        # вернуть статус «Model not fully initialized» без семплов.
        proto = _split_space(space)[1]
        if proto == "playground":
            status = _extract_status(result)
            if any(mark in status.lower() for mark in _BROKEN_MARKS):
                _cooldown_space(space, 6 * 3600.0)
                errors.append(f"{space}: Space без модели ({status[:150]})")
                continue
        try:
            audio, ext = _extract_audio(result, proto)
        except ProviderError as exc:
            message = str(exc)
            if any(mark in message.lower() for mark in _BROKEN_MARKS):
                _cooldown_space(space, 6 * 3600.0)
                errors.append(f"{space}: Space без модели ({message[:150]})")
            else:
                _cooldown_space(space, float(getattr(config, "ACESTEP_HF_COOLDOWN", 1800)))
                errors.append(message)
            continue
        log.info("ACE-HF: %s готов (%s, %d байт)", space, ext, len(audio))
        return SongResult(audio_bytes=audio, audio_ext=ext, provider="ace-hf")

    raise ProviderError("ace-hf: " + "; ".join(errors)[:400])


def next_attempt_in() -> float:
    """Секунд до ближайшей возможной попытки (0 — есть живой Space)."""
    spaces = list(getattr(config, "ACESTEP_HF_SPACES", []) or [])
    if not spaces:
        return 0.0
    now = time.monotonic()
    lefts = [_cooldown_left(s, now) for s in spaces]
    if any(left <= 0 for left in lefts):
        return 0.0
    return max(1.0, min(lefts))


def spaces_health() -> dict[str, int]:
    """Остаток cooldown по Space'ам (секунды) — для /healthz и диагностики."""
    now = time.monotonic()
    return {s: int(_cooldown_left(s, now)) for s in config.ACESTEP_HF_SPACES}
