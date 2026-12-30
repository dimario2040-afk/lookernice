"""Мастеринг трека на CPU HF Space (`/master_audio`) — без ZeroGPU и без нагрузки на Render.

Space делает ffmpeg-цепочку: highpass → компрессор → loudnorm −14 LUFS →
лимитер, затем кодирует MP3 256k. Вызов синхронного gradio_client уходит в
поток; если Space недоступен/таймаут — просто возвращаем None, и бот отправит
исходный (уже сгенерированный) звук, не блокируя вебхуки и кнопки.
"""
from __future__ import annotations

import asyncio
import base64
import logging
from typing import Any

from . import config
from .providers.ace_hf import _GradioClient, _token
from .video_poly import _video_space

log = logging.getLogger("songbot.mastering")


def _extract_mp3(result: Any) -> bytes:
    """Достать MP3 из ответа Space (`data:audio/mpeg;base64,...`)."""
    if not isinstance(result, str) or not result.startswith("data:audio/"):
        raise ValueError(f"master: неожиданный ответ Space: {str(result)[:160]}")
    _, _, payload = result.partition(",")
    data = base64.b64decode(payload)
    if not data:
        raise ValueError("master: пустой MP3 в ответе Space")
    return data


def _master_sync(space: str, token: str, audio_b64: str, bitrate: int) -> bytes:
    if _GradioClient is None:
        raise RuntimeError("master: gradio_client не установлен")
    kwargs: dict[str, Any] = {"verbose": False}
    if token:
        kwargs["token"] = token
    client = _GradioClient(space, **kwargs)
    result = client.predict(
        audio_b64=audio_b64,
        bitrate=int(bitrate),
        api_name="/master_audio",
    )
    return _extract_mp3(result)


async def master_audio(
    audio_bytes: bytes,
    *,
    bitrate: int = 256,
    timeout: float | None = None,
) -> bytes | None:
    """Прогнать готовый трек через мастеринг на Space CPU. None при сбое/выключено."""
    if not audio_bytes:
        return None
    if not bool(getattr(config, "MASTERING_ENABLED", True)):
        return None
    space = _video_space()
    if not space:
        log.info("Мастеринг пропущен: не настроен Space")
        return None
    token = _token()
    wait = float(
        timeout
        if timeout is not None
        else getattr(config, "MASTER_TIMEOUT", 120.0) or 120.0
    )
    audio_b64 = base64.b64encode(audio_bytes).decode()
    try:
        data = await asyncio.wait_for(
            asyncio.to_thread(_master_sync, space, token, audio_b64, int(bitrate)),
            timeout=wait,
        )
    except Exception as exc:  # noqa: BLE001
        log.warning("Мастеринг на %s не удался (%s) — оставляю исходный звук", space, exc)
        return None
    if data:
        log.info(
            "Мастеринг: %s, %d КБ → %d КБ (%d kbps)",
            space,
            len(audio_bytes) // 1024,
            len(data) // 1024,
            int(bitrate),
        )
        return data
    return None
