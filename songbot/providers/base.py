"""Общие типы провайдеров водопада."""
from __future__ import annotations

from dataclasses import dataclass


class ProviderError(Exception):
    """Провайдер не смог выдать трек — водопад идёт на следующий уровень."""


class ProviderUnavailable(ProviderError):
    """Провайдер не настроен (нет ключей/cookie)."""


class TaskCancelled(Exception):
    """Пользователь отменил задачу во время генерации."""


@dataclass
class SongResult:
    audio_bytes: bytes
    audio_ext: str  # mp3 | wav | flac | ogg | bin
    provider: str  # ace-step | suno | hf-musicgen | local-synth
    thumbnail: bytes | None = None  # исходная обложка (будет сжата) или None
    audio_url: str = ""
