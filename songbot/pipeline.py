"""Водопад генерации: ACE-Step → ACE-Step HF (ZeroGPU) → Suno → HF MusicGen → локальный синтез.

Гарантия: если всё внешнее не настроено/упало, песня всё равно будет — её
отрисует локальный процедурный синтезатор. Пользователь никогда не платит.

Роутер «умный»: помнит cooldown упавших/недоступных провайдеров и не долбит
их каждую задачу; вокальные уровни — ACE-Step (свой Modal/локальный REST API,
если задан ACESTEP_API_URL) и его бесплатная версия на ZeroGPU Space'ах HF
(без карты), остальные — фолбэки.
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
    _cooldowns.clear()


def provider_health() -> dict[str, str]:
    """Краткий срез для /healthz: какие провайдеры настроены и не в cooldown."""
    now = time.monotonic()
    ace_cfg = bool(config.ACESTEP_ENABLED and config.ACESTEP_API_URL)
    ace_hf_cfg = bool(getattr(config, "ACESTEP_HF_ENABLED", False) and config.ACESTEP_HF_SPACES)
    suno_cfg = bool(config.SUNO_COOKIE or config.SUNO_COOKIES_RAW)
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
        elif _cooldowns.get(name, 0.0) > now:
            out[name] = "cooldown"
        else:
            out[name] = "ready"
    return out


async def generate_song(
    plan: SongPlan,
    cancel_check: Callable[[], Awaitable[bool]] | None = None,
) -> SongResult:
    errors: list[str] = []

    async def cancelled() -> bool:
        return bool(cancel_check is not None and await cancel_check())

    if await cancelled():
        raise TaskCancelled()

    # 0) ACE-Step 1.5 — своё суно (облачный Modal / локальный REST API).
    #    Основной вокальный уровень: русский вокал, любые стили (индастриал,
    #    поп-шансон, ...), кредиты Modal $30/мес бесплатно.
    if config.ACESTEP_ENABLED and config.ACESTEP_API_URL:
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
    #      без карты (квота на вызывающего: ~2 мин GPU/день анонимно, ~5 мин
    #      с бесплатным HF-токеном). Плейс делает наш LLM, thinking на Space
    #      выключен. Квота/поломка Space → cooldown, ниже по водопаду.
    if getattr(config, "ACESTEP_HF_ENABLED", False) and config.ACESTEP_HF_SPACES:
        if _in_cooldown("ace-hf"):
            log.info("ACE-Step HF пропущен: на cooldown")
        else:
            try:
                result = await ace_hf.generate_ace_hf(plan, cancel_check=cancel_check)
                _set_cooldown("ace-hf", 0)
                log.info("Задача закрыта ACE-Step HF (ZeroGPU)")
                return result
            except TaskCancelled:
                raise
            except ProviderUnavailable as exc:
                # Квота ZeroGPU / токен / все Space'ы на cooldown — не долбим.
                _set_cooldown("ace-hf", config.ACESTEP_HF_QUOTA_COOLDOWN)
                errors.append(str(exc))
                log.warning("ACE-Step HF недоступен: %s", exc)
            except ProviderError as exc:
                _set_cooldown("ace-hf", max(30, config.ACESTEP_HF_COOLDOWN // 2))
                errors.append(str(exc))
                log.warning("ACE-Step HF не смог: %s", exc)
    else:
        log.info("ACE-Step HF пропущен: выключен или список Space'ов пуст")

    if await cancelled():
        raise TaskCancelled()

    # 1) Suno — лучшее качество, но капризный и ограниченный по кредитам.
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
            _set_cooldown("suno", 120)
            errors.append(str(exc))
            log.warning("Suno не смог: %s", exc)
    else:
        log.info("Suno пропущен: нет доступных аккаунтов (%s) или cooldown", summary)

    if await cancelled():
        raise TaskCancelled()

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
