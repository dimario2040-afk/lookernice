"""Водопад генерации: ACE-Step → ACE-Step HF (ZeroGPU) → Suno → HF MusicGen → локальный синтез.

Гарантия: если всё внешнее не настроено/упало, песня всё равно будет — её
отрисует локальный процедурный синтезатор. Пользователь никогда не платит.

Роутер «умный»: помнит cooldown упавших/недоступных провайдеров и не долбит
их каждую задачу; вокальные уровни — ACE-Step (свой Modal/локальный REST API,
если задан ACESTEP_API_URL) и его бесплатная версия на ZeroGPU Space'ах HF
(без карты), остальные — фолбэки.

Поллинг вокала: если вокальные генераторы настроены, но временно недоступны
(квота ZeroGPU, Space спит/лежит, cooldown), водопад НЕ сдаётся сразу в
local-synth — он бросает ``VocalRetry(eta, reason)``. Бот откладывает задачу
(pending + not_before), пишет человеку ETA и повторяет попытку позже, пока
не получит желаемый вокал (или не выйдет SONGBOT_VOCAL_MAX_WAIT_HOURS).
"""
from __future__ import annotations

import asyncio
import logging
import time
from typing import Awaitable, Callable

from . import config, db
from .llm import SongPlan
from .providers import ace, ace_hf, hf, local_synth, suno
from .providers.base import (
    ProviderError,
    ProviderUnavailable,
    SongResult,
    TaskCancelled,
)

log = logging.getLogger("songbot.pipeline")

# Cooldown провайдеров: имя -> monotonic-время, до которого не пробуем.
_cooldowns: dict[str, float] = {}

# Suno вернул auth-ошибку (протух/неполный cookie): до перезапуска процесса
# не считаем его реальным вариантом для ETA (иначе будили бы Render впустую).
_suno_dead = False


class VocalRetry(Exception):
    """Вокальный генератор временно недоступен — задачу нужно повторить позже.

    ``eta_seconds`` — через сколько секунд имеет смысл пробовать снова;
    ``reason`` — короткая причина для пользователя/логов.
    """

    def __init__(self, eta_seconds: float, reason: str = "") -> None:
        self.eta_seconds = max(1.0, float(eta_seconds))
        self.reason = reason
        super().__init__(reason or f"повтор через {int(self.eta_seconds)}с")


def _in_cooldown(name: str) -> bool:
    until = _cooldowns.get(name, 0.0)
    if until and until > time.monotonic():
        return True
    if until:
        _cooldowns.pop(name, None)
    return False


def _set_cooldown(name: str, seconds: float) -> None:
    if seconds > 0:
        _cooldowns[name] = time.monotonic() + seconds
    else:
        _cooldowns.pop(name, None)


def reset_cooldowns() -> None:
    """Сброс cooldown'ов (для тестов/диагностики)."""
    global _suno_dead
    _cooldowns.clear()
    _suno_dead = False


def _ace_cfg() -> bool:
    return bool(
        getattr(config, "ACESTEP_ENABLED", False)
        and getattr(config, "ACESTEP_API_URL", "")
    )


def _ace_hf_cfg() -> bool:
    return bool(
        getattr(config, "ACESTEP_HF_ENABLED", False)
        and getattr(config, "ACESTEP_HF_SPACES", None)
    )


def _suno_cfg() -> bool:
    return bool(
        getattr(config, "SUNO_COOKIE", "")
        or getattr(config, "SUNO_COOKIES_RAW", "")
    )


def vocal_configured() -> bool:
    """Настроен ли хоть один вокальный генератор (ACE-Step / ZeroGPU / Suno)."""
    return bool(_ace_cfg() or _ace_hf_cfg() or _suno_cfg())


async def vocal_wait_eta() -> float:
    """Сколько секунд до следующей возможной попытки вокала.

    0 — какой-то вокальный генератор готов прямо сейчас (можно запускать
    немедленно); иначе — ближайший срок освобождения квоты/Space/аккаунта.
    """
    now = time.monotonic()
    ready = False
    etas: list[float] = []
    if _ace_cfg():
        until = _cooldowns.get("ace-step", 0.0) - now
        if until > 0:
            etas.append(until)
        else:
            ready = True
    if _ace_hf_cfg():
        eta = ace_hf.next_attempt_in()
        if eta <= 0:
            ready = True
        else:
            etas.append(eta)
    if _suno_cfg() and not _suno_dead:
        until = _cooldowns.get("suno", 0.0) - now
        if until > 0:
            etas.append(until)
        else:
            try:
                nxt = await db.suno_next_available()
            except Exception:  # noqa: BLE001
                nxt = None
            if nxt is not None and nxt <= 0:
                ready = True
            elif nxt is not None:
                etas.append(nxt)
    if ready:
        return 0.0
    if not etas:
        return float(getattr(config, "VOCAL_POLL_SECONDS", 1800))
    return max(1.0, min(etas))


def provider_health() -> dict[str, str]:
    """Краткий срез для /healthz: какие провайдеры настроены и не в cooldown."""
    now = time.monotonic()
    ace_cfg = _ace_cfg()
    ace_hf_cfg = _ace_hf_cfg()
    suno_cfg = _suno_cfg()
    hf_cfg = bool(config.HF_TOKEN)
    out: dict[str, str] = {}
    for name, configured in (
        ("ace-step", ace_cfg),
        ("ace-hf", ace_hf_cfg),
        ("suno", suno_cfg),
        ("hf", hf_cfg),
        ("local-synth", True),
    ):
        if not configured:
            out[name] = "off"
        elif name == "ace-hf":
            out[name] = "cooldown" if ace_hf.next_attempt_in() > 0 else "ready"
        elif _cooldowns.get(name, 0.0) > now:
            out[name] = "cooldown"
        else:
            out[name] = "ready"
    return out


async def generate_song(
    plan: SongPlan,
    cancel_check: Callable[[], Awaitable[bool]] | None = None,
    *,
    force_fallback: bool = False,
) -> SongResult:
    """Сгенерировать песню по водопаду.

    force_fallback=True — не ждать вокал, сразу отдать HF MusicGen/local-synth
    (используется, когда срок ожидания вокала истёк).
    Если вокальные генераторы настроены, но недоступны — бросает VocalRetry.
    """
    errors: list[str] = []

    global _suno_dead

    async def cancelled() -> bool:
        return bool(cancel_check is not None and await cancel_check())

    if await cancelled():
        raise TaskCancelled()

    if not force_fallback:
        # 0) ACE-Step 1.5 — свой REST API (Modal/локальный сервер).
        if _ace_cfg():
            if _in_cooldown("ace-step"):
                log.info("ACE-Step пропущен: на cooldown")
            else:
                try:
                    result = await ace.generate_ace(plan, cancel_check=cancel_check)
                    _set_cooldown("ace-step", 0)
                    log.info("Задача закрыта ACE-Step")
                    return result
                except TaskCancelled:
                    raise
                except ProviderUnavailable as exc:
                    _set_cooldown("ace-step", config.ACESTEP_COOLDOWN)
                    errors.append(str(exc))
                    log.warning("ACE-Step недоступен: %s", exc)
                except ProviderError as exc:
                    _set_cooldown("ace-step", max(30, config.ACESTEP_COOLDOWN // 2))
                    errors.append(str(exc))
                    log.warning("ACE-Step не смог: %s", exc)
        else:
            log.info("ACE-Step пропущен: ACESTEP_API_URL не задан")

        if await cancelled():
            raise TaskCancelled()

        # 0.5) ACE-Step через ZeroGPU Space'ы HF — бесплатный вокальный уровень
        #      без карты. Cooldown'ы Space'ов и квоты ведёт сам провайдер.
        if _ace_hf_cfg():
            if ace_hf.next_attempt_in() > 0:
                log.info("ACE-Step HF пропущен: ждём освобождения Space/квоты")
            else:
                try:
                    result = await ace_hf.generate_ace_hf(plan, cancel_check=cancel_check)
                    log.info("Задача закрыта ACE-Step HF (ZeroGPU)")
                    return result
                except TaskCancelled:
                    raise
                except ProviderError as exc:
                    errors.append(str(exc))
                    log.warning("ACE-Step HF не смог: %s", exc)
        else:
            log.info("ACE-Step HF пропущен: выключен или список Space'ов пуст")

        if await cancelled():
            raise TaskCancelled()

        # 1) Suno — неофициальный web API, пул cookie.
        summary = await db.suno_pool_summary()
        if summary["available"] > 0 and not _in_cooldown("suno"):
            try:
                result = await suno.generate_via_pool(
                    title=plan.title,
                    lyrics=plan.lyrics,
                    style=plan.style,
                    instrumental=plan.instrumental,
                    cancel_check=cancel_check,
                )
                log.info("Задача закрыта Suno")
                return result
            except TaskCancelled:
                raise
            except ProviderError as exc:
                # Аккаунт уже получил kind-based cooldown в БД; общий cooldown
                # ставим по ближайшему освобождению пула (не долбить мёртвый cookie).
                err_text = str(exc)
                if "auth" in err_text.lower():
                    _suno_dead = True
                try:
                    remaining = await db.suno_next_available()
                except Exception:  # noqa: BLE001
                    remaining = None
                wait = remaining if (remaining is not None and remaining > 0) else 120.0
                wait = max(120.0, float(wait))
                if "auth" in err_text.lower():
                    wait = max(wait, float(getattr(config, "SUNO_COOLDOWN_AUTH", 6 * 3600)))
                _set_cooldown("suno", min(wait, 24 * 3600.0))
                errors.append(err_text)
                log.warning("Suno не смог: %s", exc)
        else:
            log.info("Suno пропущен: нет доступных аккаунтов (%s) или cooldown", summary)

        if await cancelled():
            raise TaskCancelled()

        # Политика поллинга: вокальные генераторы настроены, но сейчас ни один
        # не дал песню → не отдаём демо, а просим повторить позже.
        if vocal_configured() and bool(getattr(config, "VOCAL_WAIT_ENABLED", True)):
            eta = await vocal_wait_eta()
            if eta <= 0:
                eta = float(getattr(config, "VOCAL_POLL_SECONDS", 1800))
            reason = "; ".join(errors)[:300] or "вокальные генераторы временно недоступны"
            log.info(
                "Вокал недоступен, повтор через %.0fс (причина: %s)", eta, reason[:160]
            )
            raise VocalRetry(eta, reason)

    # 2) HF MusicGen — бесплатный облачный фолбэк (если есть HF_TOKEN).
    if config.HF_TOKEN and not _in_cooldown("hf"):
        try:
            result = await hf.generate_hf(
                style=plan.style,
                preset=plan.preset,
                instrumental=plan.instrumental,
                bpm=plan.bpm,
                cancel_check=cancel_check,
            )
            log.info("Задача закрыта HF MusicGen")
            return result
        except TaskCancelled:
            raise
        except ProviderError as exc:
            _set_cooldown("hf", 120)
            errors.append(str(exc))
            log.warning("HF не смог: %s", exc)
    else:
        log.info("HF пропущен: HF_TOKEN не задан или cooldown")

    if await cancelled():
        raise TaskCancelled()

    # 3) Локальный синтез — работает всегда и бесплатно.
    try:
        audio, ext = await asyncio.to_thread(local_synth.synthesize, plan)
    except Exception as exc:  # noqa: BLE001
        log.exception("Локальный синтез упал")
        raise ProviderError(f"local-synth: {exc}") from exc

    if await cancelled():
        raise TaskCancelled()

    meta = "; ".join(errors)
    if meta:
        log.info("Задача закрыта локальным синтезом (до этого: %s)", meta[:300])
    return SongResult(
        audio_bytes=audio,
        audio_ext=ext,
        provider="local-synth",
    )
