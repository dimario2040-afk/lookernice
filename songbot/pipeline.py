"""Водопад генерации: Suno (cookie-пул) → HF MusicGen → локальный синтез.

Гарантия: если Suno и HF не настроены/упали, песня всё равно будет — её
отрисует локальный процедурный синтезатор. Пользователь никогда не платит.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable

from . import config, db
from .llm import SongPlan
from .providers import hf, local_synth, suno
from .providers.base import ProviderError, SongResult, TaskCancelled

log = logging.getLogger("songbot.pipeline")


async def generate_song(
    plan: SongPlan,
    cancel_check: Callable[[], Awaitable[bool]] | None = None,
) -> SongResult:
    errors: list[str] = []

    async def cancelled() -> bool:
        return bool(cancel_check is not None and await cancel_check())

    if await cancelled():
        raise TaskCancelled()

    # 1) Suno — лучшее качество, но капризный и ограниченный по кредитам.
    summary = await db.suno_pool_summary()
    if summary["available"] > 0:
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
            errors.append(str(exc))
            log.warning("Suno не смог: %s", exc)
    else:
        log.info("Suno пропущен: нет доступных аккаунтов (%s)", summary)

    if await cancelled():
        raise TaskCancelled()

    # 2) HF MusicGen — бесплатный облачный фолбэк (если есть HF_TOKEN).
    if config.HF_TOKEN:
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
            errors.append(str(exc))
            log.warning("HF не смог: %s", exc)
    else:
        log.info("HF пропущен: HF_TOKEN не задан")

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
