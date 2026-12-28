"""ACE-Step 1.5 — клиент официального асинхронного REST API.

Протокол: POST {base}/release_task (отправка) → POST {base}/query_result
(опрос до готовности) → GET {base}{file} (скачивание mp3). Сервер может
крутиться на Modal или локально; список параметров берётся из config.*
в момент вызова (не на import-time), чтобы тесты могли их подменять.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Awaitable, Callable
from urllib.parse import urlparse

import aiohttp

from .. import config
from .base import ProviderError, ProviderUnavailable, SongResult, TaskCancelled

log = logging.getLogger("songbot.ace")

POLL_LOG_STATUSES = {0: "в работе", 1: "готово", 2: "ошибка"}


def _base_url() -> str:
    """Базовый URL API без завершающего слэша (пустая строка, если не задан)."""
    raw = getattr(config, "ACESTEP_API_URL", "") or ""
    return str(raw).strip().rstrip("/")


def _api_key() -> str:
    return str(getattr(config, "ACESTEP_API_KEY", "") or "").strip()


def _headers(key: str, *, json_body: bool = True) -> dict[str, str]:
    """Заголовки запроса; Authorization добавляется только если задан ключ."""
    headers: dict[str, str] = {"Accept": "application/json, */*"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    if json_body:
        headers["Content-Type"] = "application/json"
    return headers


def _json_or_none(text: str) -> Any:
    """Разобрать JSON, вернуть None при ошибке."""
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def _error_message(data: Any, text: str) -> str:
    """Достать человекочитаемый текст ошибки из ответа сервера."""
    if isinstance(data, dict):
        for field in ("error", "detail", "message", "msg"):
            val = data.get(field)
            if val:
                return str(val)[:240]
        inner = data.get("data")
        if isinstance(inner, dict):
            for field in ("error", "detail", "message", "msg"):
                val = inner.get(field)
                if val:
                    return str(val)[:240]
    return (text or "").strip().replace("\n", " ")[:240] or "пустой ответ"


async def _is_cancelled(cancel_check: Callable[[], Awaitable[bool]] | None) -> bool:
    if cancel_check is None:
        return False
    return bool(await cancel_check())


def _caption(plan: Any) -> str:
    """Prompt для ACE-Step: ace_caption, иначе сборка из style/preset/bpm."""
    raw = str(getattr(plan, "ace_caption", "") or "").strip()
    if raw:
        return raw[:512]
    parts: list[str] = [str(getattr(plan, "style", "") or "").strip() or "pop song"]
    preset = str(getattr(plan, "preset", "") or "").strip()
    if preset:
        parts.append(preset)
    parts.append("instrumental" if getattr(plan, "instrumental", False) else "with vocals")
    bpm = getattr(plan, "bpm", 0)
    if bpm:
        parts.append(f"{bpm} bpm")
    return ", ".join(parts)[:512]


def _build_payload(plan: Any) -> dict[str, Any]:
    """Тело запроса /release_task."""
    instrumental = bool(getattr(plan, "instrumental", False))
    lyrics = "[Instrumental]" if instrumental else str(getattr(plan, "lyrics", "") or "")
    language = str(getattr(plan, "language", "") or "").strip() or "ru"
    payload: dict[str, Any] = {
        "prompt": _caption(plan),
        "lyrics": lyrics,
        "thinking": bool(getattr(config, "ACESTEP_THINKING", False)),
        "vocal_language": language,
        "audio_format": "mp3",
        "bpm": getattr(plan, "bpm", 0),
        "key_scale": str(getattr(plan, "key", "") or ""),
        "time_signature": "4",
        "model": str(getattr(config, "ACESTEP_MODEL", "") or "acestep-v15-turbo"),
        "inference_steps": int(getattr(config, "ACESTEP_STEPS", 8) or 8),
        "batch_size": max(1, int(getattr(config, "ACESTEP_BATCH_SIZE", 1) or 1)),
        "use_random_seed": True,
    }
    try:
        duration = float(getattr(plan, "duration", 0.0) or 0.0)
    except (TypeError, ValueError):
        duration = 0.0
    if duration > 0:
        payload["audio_duration"] = duration
    return payload


async def _submit(
    session: aiohttp.ClientSession,
    base: str,
    key: str,
    payload: dict[str, Any],
    timeout: float,
) -> str:
    """POST /release_task — отправить задачу и вернуть task_id."""
    url = f"{base}/release_task"
    # Холодный старт Modal-контейнера может занять до 2-3 минут — не рвём
    # соединение раньше времени (общий таймаут задачи всё равно ограничен).
    request_timeout = max(5.0, min(180.0, timeout))
    try:
        async with session.post(
            url,
            json=payload,
            headers=_headers(key),
            timeout=aiohttp.ClientTimeout(total=request_timeout),
        ) as resp:
            status = resp.status
            text = await resp.text(errors="replace")
    except asyncio.TimeoutError as exc:
        raise ProviderError(f"ace: таймаут отправки release_task ({int(request_timeout)}с)") from exc
    except aiohttp.ClientError as exc:
        raise ProviderError(f"ace: сеть при release_task: {exc}") from exc

    data = _json_or_none(text)
    err = _error_message(data, text)
    if status in (401, 403):
        raise ProviderUnavailable(f"ace: доступ запрещён (HTTP {status}): {err}")
    if status == 429:
        raise ProviderError(f"ace: слишком много запросов / очередь переполнена (HTTP 429): {err}")
    if status >= 500:
        raise ProviderError(f"ace: сервер недоступен (HTTP {status}): {err}")
    if status != 200:
        raise ProviderError(f"ace: release_task HTTP {status}: {err}")

    if isinstance(data, dict):
        if data.get("error"):
            raise ProviderError(f"ace: release_task отклонил задачу: {str(data.get('error'))[:240]}")
        code = data.get("code")
        if code is not None and code not in (200, 201, 0):
            raise ProviderError(f"ace: release_task код {code}: {err}")
        inner = data.get("data")
        task_id = ""
        if isinstance(inner, dict):
            task_id = str(inner.get("task_id") or inner.get("id") or "").strip()
        if not task_id:
            task_id = str(data.get("task_id") or "").strip()
        if task_id:
            return task_id
    raise ProviderError(f"ace: release_task не вернул task_id: {text[:200]}")


def _parse_result(item: dict[str, Any]) -> tuple[list[str], int, list[str]]:
    """Разобрать поле result элемента query_result.

    Возвращает (список file-ссылок готовых аудио, число ещё не готовых
    элементов, список ошибок).
    """
    raw = item.get("result")
    if isinstance(raw, str):
        raw = raw.strip()
        if not raw:
            return [], 0, ["пустой result"]
        try:
            parsed = json.loads(raw)
        except ValueError:
            return [], 0, [f"некорректный result: {raw[:160]}"]
    else:
        parsed = raw
    if parsed is None or parsed == "" or parsed == []:
        return [], 0, ["пустой result"]
    if isinstance(parsed, dict):
        entries: list[Any] = [parsed]
    elif isinstance(parsed, list):
        entries = parsed
    else:
        return [], 0, [f"неожиданный result: {str(parsed)[:160]}"]

    files: list[str] = []
    pending = 0
    errors: list[str] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        estatus_raw = entry.get("status")
        try:
            estatus = int(estatus_raw) if estatus_raw is not None else 1
        except (TypeError, ValueError):
            estatus = 1
        if estatus == 2:
            errors.append(str(entry.get("error") or entry.get("msg") or "ошибка аудио")[:160])
            continue
        if estatus != 1:
            pending += 1
            continue
        file_ref = str(entry.get("file") or entry.get("audio_url") or entry.get("url") or "").strip()
        if file_ref:
            files.append(file_ref)
        else:
            errors.append(str(entry.get("error") or entry.get("msg") or "нет поля file")[:160])
    return files, pending, errors


async def _poll(
    session: aiohttp.ClientSession,
    base: str,
    key: str,
    task_id: str,
    *,
    timeout: float,
    poll_seconds: float,
    cancel_check: Callable[[], Awaitable[bool]] | None,
) -> list[str]:
    """Опрашивать /query_result до готовности; вернуть список ссылок на аудио."""
    deadline = time.monotonic() + timeout
    last_problem = ""
    last_status: int | None = None
    log.info("ACE: ожидание task_id=%s (таймаут %.0fс, опрос %.2fс)", task_id, timeout, poll_seconds)

    while True:
        if await _is_cancelled(cancel_check):
            raise TaskCancelled()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            extra = f" ({last_problem})" if last_problem else ""
            raise ProviderError(f"ace: таймаут ожидания задачи {task_id} за {int(timeout)}с{extra}")

        try:
            req_timeout = max(1.0, min(30.0, remaining))
            async with session.post(
                f"{base}/query_result",
                json={"task_id_list": [task_id]},
                headers=_headers(key),
                timeout=aiohttp.ClientTimeout(total=req_timeout),
            ) as resp:
                http_status = resp.status
                text = await resp.text(errors="replace")
        except asyncio.TimeoutError:
            last_problem = "таймаут опроса"
            log.info("ACE: task_id=%s таймаут запроса query_result, повтор", task_id)
            await _sleep_until_next(deadline, poll_seconds)
            continue
        except aiohttp.ClientError as exc:
            last_problem = f"сеть: {exc}"
            log.info("ACE: task_id=%s сеть при опросе: %s", task_id, exc)
            await _sleep_until_next(deadline, poll_seconds)
            continue

        data = _json_or_none(text)
        err = _error_message(data, text)
        if http_status in (401, 403):
            raise ProviderUnavailable(f"ace: доступ запрещён при опросе (HTTP {http_status}): {err}")
        if http_status == 429:
            raise ProviderError(f"ace: rate limit при опросе (HTTP 429): {err}")
        if http_status >= 500:
            raise ProviderError(f"ace: сервер недоступен при опросе (HTTP {http_status}): {err}")
        if http_status != 200:
            raise ProviderError(f"ace: query_result HTTP {http_status}: {err}")

        if isinstance(data, dict) and data.get("error"):
            raise ProviderError(f"ace: query_result вернул ошибку: {str(data.get('error'))[:240]}")

        if isinstance(data, dict):
            items: Any = data.get("data")
            if items is None:
                items = data.get("results")
        elif isinstance(data, list):
            items = data
        else:
            items = None
        if isinstance(items, dict):
            items = [items]
        if not isinstance(items, list) or not items:
            last_problem = "пустой ответ query_result"
            log.info("ACE: task_id=%s пустой ответ query_result", task_id)
            await _sleep_until_next(deadline, poll_seconds)
            continue

        item = next(
            (x for x in items if isinstance(x, dict) and str(x.get("task_id", "")) == task_id),
            None,
        )
        if item is None:
            item = next((x for x in items if isinstance(x, dict)), None)
        if item is None:
            raise ProviderError(f"ace: query_result без объекта задачи: {text[:200]}")

        try:
            status = int(item.get("status", 0))
        except (TypeError, ValueError):
            status = 0

        if status != last_status:
            log.info(
                "ACE: task_id=%s статус %s (%s)",
                task_id,
                status,
                POLL_LOG_STATUSES.get(status, "неизвестно"),
            )
            last_status = status

        if status == 0:
            await _sleep_until_next(deadline, poll_seconds)
            continue

        if status == 2:
            detail = _error_message(item, str(item.get("result") or "ошибка генерации"))
            log.info("ACE: task_id=%s завершилась ошибкой: %s", task_id, detail)
            raise ProviderError(f"ace: генерация не удалась (task_id={task_id}): {detail}")

        if status != 1:
            raise ProviderError(f"ace: неизвестный статус задачи {task_id}: {status}")

        files, pending, errors = _parse_result(item)
        if files:
            log.info("ACE: task_id=%s готов, аудиофайлов: %d", task_id, len(files))
            return files
        if errors:
            detail = "; ".join(errors)[:300]
            log.info("ACE: task_id=%s результат с ошибкой: %s", task_id, detail)
            raise ProviderError(f"ace: ошибка результата (task_id={task_id}): {detail}")
        if pending:
            log.info("ACE: task_id=%s status=1, но аудио ещё не готово", task_id)
            await _sleep_until_next(deadline, poll_seconds)
            continue
        raise ProviderError(f"ace: задача {task_id} завершилась без аудио")


async def _sleep_until_next(deadline: float, poll_seconds: float) -> None:
    """Поспать до следующего опроса, не выходя за общий дедлайн."""
    delay = min(poll_seconds, max(0.0, deadline - time.monotonic()))
    if delay > 0:
        await asyncio.sleep(delay)


def _resolve_file_url(base: str, file_ref: str) -> str:
    """Собрать URL скачивания из base и file (query string сохраняется)."""
    if file_ref.startswith(("http://", "https://")):
        return file_ref
    if file_ref.startswith("//"):
        scheme = urlparse(base).scheme or "https"
        return f"{scheme}:{file_ref}"
    if file_ref.startswith("/"):
        return f"{base}{file_ref}"
    return f"{base}/{file_ref}"


def _looks_like_audio(data: bytes) -> bool:
    """Отсечь HTML/JSON-заглушки вместо аудио."""
    if not data:
        return False
    head = data.lstrip()[:1]
    if head in (b"{", b"<"):
        return False
    return True


async def _download(
    session: aiohttp.ClientSession,
    base: str,
    key: str,
    file_ref: str,
    *,
    timeout: float,
) -> bytes:
    """Скачать один аудиофайл по ссылке file из result."""
    url = _resolve_file_url(base, file_ref)
    headers: dict[str, str] = {"Accept": "*/*"}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    log.info("ACE: скачивание %s", url[:240])
    try:
        async with session.get(
            url,
            headers=headers,
            timeout=aiohttp.ClientTimeout(total=max(10.0, min(120.0, timeout))),
            allow_redirects=True,
        ) as resp:
            status = resp.status
            ctype = resp.headers.get("Content-Type", "")
            body = await resp.read()
    except asyncio.TimeoutError as exc:
        raise ProviderError("ace: таймаут скачивания аудио") from exc
    except aiohttp.ClientError as exc:
        raise ProviderError(f"ace: сеть при скачивании: {exc}") from exc
    if status != 200:
        snippet = body[:200].decode("utf-8", "replace").replace("\n", " ")
        raise ProviderError(f"ace: скачивание HTTP {status}: {snippet}")
    if not _looks_like_audio(body):
        snippet = body[:120].decode("utf-8", "replace").replace("\n", " ")
        raise ProviderError(f"ace: вместо аудио пришёл {ctype or 'текст'}: {snippet}")
    log.info("ACE: скачано %d байт (%s)", len(body), ctype or "audio/mpeg")
    return body


async def generate_ace(
    plan: Any,
    *,
    cancel_check: Callable[[], Awaitable[bool]] | None = None,
) -> SongResult:
    """Сгенерировать песню через REST API ACE-Step 1.5.

    Отправляет задачу на /release_task, опрашивает /query_result и
    скачивает первый доступный mp3. Бросает ProviderUnavailable, если
    провайдер не настроен, ProviderError при ошибках сервера/таймауте и
    TaskCancelled при отмене пользователем.
    """
    if not bool(getattr(config, "ACESTEP_ENABLED", False)):
        raise ProviderUnavailable("ace: ACESTEP_ENABLED выключен")
    base = _base_url()
    if not base:
        raise ProviderUnavailable("ace: ACESTEP_API_URL не задан")
    key = _api_key()
    timeout = float(getattr(config, "ACESTEP_TIMEOUT", 300.0) or 300.0)
    if timeout <= 0:
        timeout = 300.0
    poll_seconds = float(getattr(config, "ACESTEP_POLL_SECONDS", 5.0) or 5.0)
    poll_seconds = max(0.01, poll_seconds)

    if await _is_cancelled(cancel_check):
        raise TaskCancelled()

    payload = _build_payload(plan)
    log.info(
        "ACE: отправка задачи в %s (model=%s, batch=%s, prompt=%d симв.)",
        base,
        payload["model"],
        payload["batch_size"],
        len(payload["prompt"]),
    )

    async with aiohttp.ClientSession() as session:
        task_id = await _submit(session, base, key, payload, timeout)
        log.info("ACE: задача принята, task_id=%s", task_id)

        files = await _poll(
            session,
            base,
            key,
            task_id,
            timeout=timeout,
            poll_seconds=poll_seconds,
            cancel_check=cancel_check,
        )

        last_error = ""
        for file_ref in files:
            if await _is_cancelled(cancel_check):
                raise TaskCancelled()
            try:
                audio = await _download(session, base, key, file_ref, timeout=timeout)
                return SongResult(audio_bytes=audio, audio_ext="mp3", provider="ace-step")
            except TaskCancelled:
                raise
            except ProviderError as exc:
                last_error = str(exc)
                log.info("ACE: не удалось скачать %s: %s", file_ref[:160], exc)

    raise ProviderError(f"ace: не удалось скачать аудио ({last_error or 'файлы не найдены'})")


def _health_ok(data: dict[str, Any]) -> bool:
    """Считаем health-ответ успешным по ok/status/коду."""
    if data.get("ok") is True:
        return True
    status = data.get("status")
    if isinstance(status, str):
        if status.strip().lower() in ("ok", "healthy", "up", "ready", "running", "success"):
            return True
    elif status in (200, True):
        return True
    if data.get("code") == 200 and data.get("error") in (None, ""):
        return True
    inner = data.get("data")
    if isinstance(inner, dict):
        if inner.get("ok") is True:
            return True
        inner_status = inner.get("status")
        if isinstance(inner_status, str) and inner_status.strip().lower() in (
            "ok",
            "healthy",
            "up",
            "ready",
            "running",
            "success",
        ):
            return True
    return False


async def ace_health(*, timeout: float = 5.0) -> bool:
    """Проверить доступность сервера ACE-Step (для диагностики, без исключений)."""
    base = _base_url()
    if not base:
        return False
    key = _api_key()
    headers = _headers(key, json_body=False)
    try:
        async with aiohttp.ClientSession() as session:
            for path in ("/health", "/"):
                try:
                    async with session.get(
                        f"{base}{path}",
                        headers=headers,
                        timeout=aiohttp.ClientTimeout(total=timeout),
                    ) as resp:
                        if resp.status != 200:
                            continue
                        text = await resp.text(errors="replace")
                except (asyncio.TimeoutError, aiohttp.ClientError):
                    continue
                data = _json_or_none(text)
                if isinstance(data, dict) and _health_ok(data):
                    return True
        return False
    except Exception:  # noqa: BLE001
        return False
