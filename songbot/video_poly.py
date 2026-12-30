"""Полигональное видео под трек (низкополигональная визуализация, MP4).

Рендерит наш же HF Space (CPU, без GPU-квоты ZeroGPU): `/render_video`
принимает mp3 base64 + стиль и возвращает `data:video/mp4;base64`. Здесь —
тонкий клиент: gradio_client синхронный, поэтому вызов уходит в поток
(asyncio.to_thread).
"""
from __future__ import annotations

import asyncio
import base64
import logging
from typing import Any

from . import config
from .providers.ace_hf import _GradioClient, _split_space, _token

log = logging.getLogger("songbot.video_poly")


def _video_space() -> str:
    """Space для рендера видео: явный config или первый jam-Space из списка."""
    explicit = str(getattr(config, "POLY_VIDEO_SPACE", "") or "").strip()
    if explicit:
        return _split_space(explicit)[0]
    for entry in getattr(config, "ACESTEP_HF_SPACES", []) or []:
        sid, proto = _split_space(entry)
        if proto == "jam":
            return sid
    return ""


def _extract_mp4(result: Any) -> bytes:
    """Достать MP4 из ответа Space (/render_video → data:video/mp4;base64,...)."""
    if not isinstance(result, str) or not result.startswith("data:video/"):
        raise ValueError(f"video: неожиданный ответ Space: {str(result)[:160]}")
    _, _, payload = result.partition(",")
    data = base64.b64decode(payload)
    if not data:
        raise ValueError("video: пустой MP4 в ответе Space")
    return data


def _render_sync(
    space: str,
    token: str,
    audio_b64: str,
    style: str,
    seed: int,
    max_seconds: float,
    vertical: bool,
    watermark: str,
    hook: str = "",
) -> bytes:
    if _GradioClient is None:
        raise RuntimeError("video: gradio_client не установлен")
    kwargs: dict[str, Any] = {"verbose": False}
    if token:
        kwargs["token"] = token
    client = _GradioClient(space, **kwargs)
    result = client.predict(
        audio_b64=audio_b64,
        style=style,
        seed=int(seed),
        max_seconds=float(max_seconds),
        vertical=bool(vertical),
        watermark=str(watermark or ""),
        hook=str(hook or ""),
        api_name="/render_video",
    )
    return _extract_mp4(result)


async def make_poly_video(
    audio_bytes: bytes,
    *,
    style: str = "",
    seed: int = 0,
    max_seconds: float | None = None,
    timeout: float | None = None,
    vertical: bool | None = None,
    watermark: str = "",
    hook: str = "",
) -> bytes:
    """Отрисовать низкополигональный MP4 под трек (mp3 bytes → mp4 bytes)."""
    if not audio_bytes:
        raise ValueError("video: нет аудио для рендера")
    space = _video_space()
    if not space:
        raise RuntimeError("video: не настроен Space для полигонального видео")
    token = _token()
    if vertical is None:
        vertical = bool(getattr(config, "POLY_VIDEO_VERTICAL", True))
    if max_seconds is None:
        max_seconds = float(getattr(config, "POLY_VIDEO_MAX_SECONDS", 90.0) or 90.0)
    if timeout is None:
        timeout = float(getattr(config, "POLY_VIDEO_TIMEOUT", 300.0) or 300.0)
    audio_b64 = base64.b64encode(audio_bytes).decode()
    log.info(
        "Полигональное видео: рендер на %s (%.0fс, %s, стиль=%r)",
        space,
        max_seconds,
        "вертикальное 9:16" if vertical else "квадрат 1:1",
        (style or "")[:40],
    )
    return await asyncio.wait_for(
        asyncio.to_thread(
            _render_sync,
            space,
            token,
            audio_b64,
            style,
            seed,
            max_seconds,
            vertical,
            watermark,
            str(hook or "")[:90],
        ),
        timeout=timeout,
    )
