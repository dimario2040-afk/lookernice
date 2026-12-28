"""HF Inference API (MusicGen) — бесплатный облачный фолбэк среднего уровня.

Нужен бесплатный токен Hugging Face (HF_TOKEN). Без токена уровень пропускается.
Возвращает FLAC/WAV/MP3 — нормализацию делает audio_utils.normalize_audio.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable

import aiohttp

from .. import config
from .base import ProviderError, ProviderUnavailable, SongResult, TaskCancelled

log = logging.getLogger("songbot.hf")

HF_BASES = (
    "https://router.huggingface.co/hf-inference/models",
    "https://api-inference.huggingface.co/models",
)


def _prompt(style: str, preset: str, instrumental: bool, bpm: int) -> str:
    parts = [style or "pop song"]
    if preset:
        parts.append(preset)
    if bpm:
        parts.append(f"{bpm} bpm")
    parts.append("instrumental" if instrumental else "with vocals")
    return ", ".join(parts)[:300]


async def generate_hf(
    *,
    style: str,
    preset: str = "",
    instrumental: bool,
    bpm: int,
    cancel_check: Callable[[], Awaitable[bool]] | None = None,
) -> SongResult:
    token = config.HF_TOKEN
    if not token:
        raise ProviderUnavailable("hf: HF_TOKEN не задан")
    if not config.HF_MUSIC_MODELS:
        raise ProviderUnavailable("hf: HF_MUSIC_MODELS пуст")

    prompt = _prompt(style, preset, instrumental, bpm)
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "audio/mpeg,audio/flac,audio/wav,*/*",
    }
    errors: list[str] = []
    async with aiohttp.ClientSession() as session:
        for model in config.HF_MUSIC_MODELS:
            for base in HF_BASES:
                if cancel_check is not None and await cancel_check():
                    raise TaskCancelled()
                url = f"{base}/{model}"
                try:
                    async with session.post(
                        url,
                        json={"inputs": prompt},
                        headers=headers,
                        timeout=aiohttp.ClientTimeout(total=config.HF_TIMEOUT),
                    ) as resp:
                        ctype = resp.headers.get("Content-Type", "")
                        body = await resp.read()
                        if resp.status == 200 and body and "json" not in ctype and "text" not in ctype:
                            log.info("HF OK: %s (%d байт, %s)", model, len(body), ctype)
                            return SongResult(
                                audio_bytes=body,
                                audio_ext="bin",
                                provider="hf-musicgen",
                            )
                        text = body[:200].decode("utf-8", "replace")
                        errors.append(f"{model}@{base.split('//')[1].split('/')[0]}: HTTP {resp.status} {text[:90]}")
                        log.info(
                            "HF %s -> HTTP %s %s: %s", model, resp.status, ctype, text[:160].replace("\n", " ")
                        )
                        if resp.status in (401, 403):
                            # Токен неверный/нет доступа — остальные модели не помогут.
                            raise ProviderUnavailable(f"hf: доступ запрещён ({resp.status})")
                        if resp.status == 503:
                            # Модель грузится — попробуем следующую.
                            continue
                except (ProviderUnavailable, TaskCancelled):
                    raise
                except asyncio.TimeoutError:
                    errors.append(f"{model}: timeout")
                    log.info("HF %s: таймаут %.0fс", model, config.HF_TIMEOUT)
                except aiohttp.ClientError as exc:
                    errors.append(f"{model}: {exc}")
                    log.info("HF %s: сеть %s", model, exc)
    raise ProviderError(f"hf: не удалось ({'; '.join(errors)[:400]})")
