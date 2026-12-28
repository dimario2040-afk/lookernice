"""Suno-провайдер: неофициальный web API через пул cookie + опциональная капча.

Логика повторяет открытый проект gcui-art/suno-api (актуальные на момент
написания эндпоинты Suno):
  * auth.suno.com (Clerk) — сессия из cookie __client → JWT;
  * studio-api.prod.suno.com — /api/c/check, /api/generate/v2/, /api/feed/v2.

Suno регулярно меняет API и часто требует hCaptcha. При любой проблеме
провайдер помечает аккаунт cooldown'ом и водопад уходит на HF/локальный синтез.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import uuid
from typing import Any, Awaitable, Callable
from urllib.parse import quote, urlencode

import aiohttp

from .. import config, db
from .base import ProviderError, ProviderUnavailable, SongResult, TaskCancelled

log = logging.getLogger("songbot.suno")


class SunoError(ProviderError):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


def parse_cookie_header(raw: str) -> dict[str, str]:
    cookies: dict[str, str] = {}
    for part in (raw or "").split(";"):
        if "=" not in part:
            continue
        name, value = part.split("=", 1)
        name = name.strip()
        if name:
            cookies[name] = value.strip()
    return cookies


def _classify_http(status: int, text: str, *, phase: str) -> SunoError:
    low = (text or "").lower()
    if status == 402 or any(k in low for k in ("credit", "insufficient", "daily limit", "limit reached", "no more")):
        return SunoError("credits", f"Suno: кредиты/дневной лимит ({phase}, HTTP {status}): {text[:180]}")
    if "captcha" in low or "hcaptcha" in low:
        return SunoError("captcha", f"Suno требует капчу ({phase}): {text[:180]}")
    if status == 429 or "rate limit" in low or "too many" in low:
        return SunoError("rate", f"Suno rate limit ({phase}, HTTP {status}): {text[:180]}")
    if status in (401, 403):
        return SunoError("auth", f"Suno auth/доступ ({phase}, HTTP {status}): {text[:180]}")
    if status >= 500:
        return SunoError("transient", f"Suno HTTP {status} ({phase}): {text[:180]}")
    return SunoError("payload", f"Suno HTTP {status} ({phase}): {text[:180]}")


def _seconds_to_utc_midnight(now: float | None = None) -> float:
    now = time.time() if now is None else now
    return max(1.0, 86400.0 - (now % 86400.0) + 300.0)


class SunoClient:
    def __init__(
        self,
        cookie: str,
        *,
        session: aiohttp.ClientSession | None = None,
        studio_base: str | None = None,
        auth_base: str | None = None,
        model: str | None = None,
        two_captcha_key: str | None = None,
    ) -> None:
        self.raw_cookie = (cookie or "").strip()
        self.cookies = parse_cookie_header(self.raw_cookie)
        self.cookies.setdefault("__client", "")
        self.device_id = self.cookies.get("ajs_anonymous_id") or str(uuid.uuid4())
        self.studio = (studio_base or config.SUNO_STUDIO_BASE).rstrip("/")
        self.auth = (auth_base or config.SUNO_AUTH_BASE).rstrip("/")
        self.model = model or config.SUNO_MODEL
        self.two_captcha_key = two_captcha_key if two_captcha_key is not None else config.TWOCAPTCHA_KEY
        self.sid: str | None = None
        self.jwt: str | None = None
        self._session = session
        self._own_session = session is None
        self._captcha_sitekey = config.SUNO_HCAPTCHA_SITEKEY

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None:
            self._session = aiohttp.ClientSession()
            self._own_session = True
        return self._session

    async def close(self) -> None:
        if self._own_session and self._session is not None:
            await self._session.close()
            self._session = None
            self._own_session = False

    # ------------------------------------------------------------- headers/io

    def _cookie_header(self) -> str:
        return "; ".join(f"{k}={v}" for k, v in self.cookies.items() if k and v is not None)

    def _headers(self) -> dict[str, str]:
        return {
            "Affiliate-Id": "undefined",
            "Device-Id": f'"{self.device_id}"',
            "x-suno-client": "Android prerelease-4nt180t 1.0.42",
            "X-Requested-With": "com.suno.android",
            "sec-ch-ua": '"Chromium";v="130", "Android WebView";v="130", "Not?A_Brand";v="99"',
            "sec-ch-ua-mobile": "?1",
            "sec-ch-ua-platform": '"Android"',
            "User-Agent": config.SUNO_USER_AGENT,
            "Accept": "application/json, text/plain, */*",
            "Cookie": self._cookie_header(),
        }

    async def _raw(
        self,
        method: str,
        url: str,
        *,
        json_body: Any = None,
        headers: dict[str, str] | None = None,
        timeout: float = 20.0,
    ) -> tuple[int, Any, str]:
        session = await self._get_session()
        hdrs = self._headers()
        if headers:
            hdrs.update(headers)
        try:
            async with session.request(
                method,
                url,
                json=json_body,
                headers=hdrs,
                timeout=aiohttp.ClientTimeout(total=timeout),
                allow_redirects=True,
            ) as resp:
                text = await resp.text(errors="replace")
                # Мержим Set-Cookie, как это делает браузер/suno-api.
                try:
                    for name, morsel in resp.cookies.items():
                        self.cookies[name] = morsel.value
                except Exception:  # noqa: BLE001
                    pass
                try:
                    data = json.loads(text) if text else None
                except ValueError:
                    data = None
                return resp.status, data, text
        except asyncio.TimeoutError as exc:
            raise SunoError("transient", f"Suno таймаут: {url}") from exc
        except aiohttp.ClientError as exc:
            raise SunoError("transient", f"Suno сеть: {exc}") from exc

    # ------------------------------------------------------------------- auth

    async def _auth_header(self, bearer: bool = False) -> dict[str, str]:
        client = self.cookies.get("__client", "")
        if not client:
            raise SunoError("auth", "в cookie нет __client (нужен полный Cookie из браузера)")
        value = f"Bearer {self.jwt}" if bearer and self.jwt else client
        return {"Authorization": value}

    async def ensure_auth(self) -> None:
        if self.sid and self.jwt:
            return
        if not self.cookies.get("__client"):
            raise SunoError("auth", "в cookie нет __client — скопируй Cookie целиком с suno.com")
        if not self.sid:
            qs = urlencode(
                {
                    "__clerk_api_version": config.SUNO_CLERK_API_VERSION,
                    "_clerk_js_version": config.SUNO_CLERK_VERSION,
                }
            )
            status, data, text = await self._raw(
                "GET",
                f"{self.auth}/v1/client?{qs}",
                headers=await self._auth_header(),
            )
            if status != 200:
                raise _classify_http(status, text, phase="clerk.session")
            try:
                sid = data["response"]["last_active_session_id"]
            except (KeyError, TypeError):
                sid = None
            if not sid:
                raise SunoError(
                    "auth",
                    "Suno не отдал session_id — cookie протух; обнови SUNO_COOKIE",
                )
            self.sid = str(sid)
        await self.renew_token()

    async def renew_token(self) -> None:
        if not self.sid:
            self.jwt = None
            await self.ensure_auth()
            return
        qs = urlencode(
            {
                "__clerk_api_version": config.SUNO_CLERK_API_VERSION,
                "_clerk_js_version": config.SUNO_CLERK_VERSION,
            }
        )
        status, data, text = await self._raw(
            "POST",
            f"{self.auth}/v1/client/sessions/{self.sid}/tokens?{qs}",
            json_body={},
            headers=await self._auth_header(),
        )
        if status != 200:
            self.jwt = None
            raise _classify_http(status, text, phase="clerk.token")
        try:
            self.jwt = str(data["jwt"])
        except (KeyError, TypeError):
            raise SunoError("auth", "Clerk не вернул jwt — cookie протух") from None

    async def _refresh(self) -> None:
        if not self.sid:
            await self.ensure_auth()
        else:
            await self.renew_token()

    async def _api(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        timeout: float = 20.0,
    ) -> tuple[int, Any, str]:
        await self._refresh()
        url = f"{self.studio}{path}"
        status, data, text = await self._raw(
            method, url, json_body=json_body, headers=await self._auth_header(bearer=True), timeout=timeout
        )
        if status == 401:
            # JWT мог истечь между refresh и запросом — один повтор.
            self.jwt = None
            await self._refresh()
            status, data, text = await self._raw(
                method, url, json_body=json_body, headers=await self._auth_header(bearer=True), timeout=timeout
            )
        return status, data, text

    # ---------------------------------------------------------------- captcha

    async def captcha_required(self) -> bool:
        status, data, text = await self._api("POST", "/api/c/check", json_body={"ctype": "generation"})
        if status == 200 and isinstance(data, dict):
            return bool(data.get("required"))
        if status == 404:
            return False
        # 403/5xx на проверке не повод падать до генерации — пусть решает generate.
        log.info("Suno /api/c/check -> HTTP %s: %s", status, text[:160])
        return False

    async def _detect_sitekey(self) -> str | None:
        if self._captcha_sitekey:
            return self._captcha_sitekey
        session = await self._get_session()
        try:
            async with session.get(
                "https://suno.com/create",
                headers={"User-Agent": config.SUNO_USER_AGENT, "Accept": "text/html"},
                timeout=aiohttp.ClientTimeout(total=20),
            ) as resp:
                html = await resp.text(errors="replace")
        except Exception:  # noqa: BLE001
            return None
        for rx in (
            r'sitekey["\']?\s*[:=]\s*["\']([0-9a-fA-F-]{36})["\']',
            r'data-sitekey=["\']([0-9a-fA-F-]{36})["\']',
        ):
            m = re.search(rx, html)
            if m:
                self._captcha_sitekey = m.group(1)
                return self._captcha_sitekey
        return None

    async def solve_hcaptcha(self) -> str:
        """Токен hCaptcha через 2captcha/rucaptcha (если задан ключ)."""
        if not self.two_captcha_key:
            raise SunoError("captcha", "Suno требует капчу, а TWOCAPTCHA_KEY не задан")
        sitekey = await self._detect_sitekey()
        if not sitekey:
            raise SunoError(
                "captcha",
                "Suno требует капчу: не найден hCaptcha sitekey (задай SUNO_HCAPTCHA_SITEKEY)",
            )
        session = await self._get_session()
        base = config.TWOCAPTCHA_BASE_URL
        try:
            async with session.post(
                f"{base}/in.php",
                data={
                    "key": self.two_captcha_key,
                    "method": "hcaptcha",
                    "sitekey": sitekey,
                    "pageurl": "https://suno.com/create",
                    "json": "1",
                },
                timeout=aiohttp.ClientTimeout(total=30),
            ) as resp:
                info = await resp.json(content_type=None)
        except Exception as exc:  # noqa: BLE001
            raise SunoError("captcha", f"2captcha in.php: {exc}") from exc
        if not isinstance(info, dict) or int(info.get("status", 0)) != 1:
            raise SunoError("captcha", f"2captcha отклонил задачу: {str(info)[:160]}")
        task_id = info.get("request")
        deadline = time.monotonic() + 130.0
        while time.monotonic() < deadline:
            await asyncio.sleep(5.0)
            try:
                async with session.get(
                    f"{base}/res.php",
                    params={"key": self.two_captcha_key, "action": "get", "id": task_id, "json": "1"},
                    timeout=aiohttp.ClientTimeout(total=30),
                ) as resp:
                    res = await resp.json(content_type=None)
            except Exception:  # noqa: BLE001
                continue
            if isinstance(res, dict) and int(res.get("status", 0)) == 1 and res.get("request"):
                return str(res["request"])
            if isinstance(res, dict) and str(res.get("request", "")).startswith("ERROR_"):
                raise SunoError("captcha", f"2captcha: {res.get('request')}")
        raise SunoError("captcha", "2captcha не успел решить капчу за 130с")

    # -------------------------------------------------------------- generate

    async def generate_custom(
        self,
        *,
        title: str,
        lyrics: str,
        style: str,
        instrumental: bool = False,
    ) -> list[str]:
        token: str | None = None
        if await self.captcha_required():
            token = await self.solve_hcaptcha()
        payload: dict[str, Any] = {
            "make_instrumental": bool(instrumental),
            "mv": self.model,
            "prompt": "" if instrumental else (lyrics or ""),
            "generation_type": "TEXT",
            "continue_at": None,
            "continue_clip_id": None,
            "task": None,
            "token": token,
            "tags": (style or "")[:200],
            "title": (title or "")[:80],
            "negative_tags": "",
        }
        status, data, text = await self._api(
            "POST", "/api/generate/v2/", json_body=payload, timeout=25.0
        )
        if status != 200:
            raise _classify_http(status, text, phase="generate")
        clips = data.get("clips") if isinstance(data, dict) else None
        if not clips:
            msg = str(data)[:200] if data else text[:200]
            low = msg.lower()
            if "captcha" in low or "token" in low and "required" in low:
                raise SunoError("captcha", f"Suno просит капчу: {msg}")
            raise SunoError("payload", f"Suno не вернул clips: {msg}")
        ids = [str(c["id"]) for c in clips if isinstance(c, dict) and c.get("id")]
        if not ids:
            raise SunoError("payload", "Suno вернул clips без id")
        return ids

    async def get_clips(self, ids: list[str]) -> list[dict[str, Any]]:
        q = quote(",".join(ids), safe=",")
        status, data, text = await self._api("GET", f"/api/feed/v2?ids={q}")
        if status != 200:
            raise _classify_http(status, text, phase="feed")
        clips = data.get("clips") if isinstance(data, dict) else None
        if not isinstance(clips, list):
            # Иногда feed отдаёт просто список.
            clips = data if isinstance(data, list) else []
        out: list[dict[str, Any]] = []
        for c in clips:
            if not isinstance(c, dict):
                continue
            meta = c.get("metadata") if isinstance(c.get("metadata"), dict) else {}
            out.append(
                {
                    "id": str(c.get("id", "")),
                    "status": str(c.get("status", "")).lower(),
                    "audio_url": c.get("audio_url") or "",
                    "image_url": c.get("image_url") or "",
                    "title": c.get("title") or "",
                    "lyric": meta.get("prompt") or "",
                    "error_message": meta.get("error_message") or "",
                    "duration": meta.get("duration"),
                }
            )
        return out

    async def wait_for_audio(
        self,
        ids: list[str],
        *,
        timeout: float | None = None,
        poll: float | None = None,
        cancel_check: Callable[[], Awaitable[bool]] | None = None,
    ) -> dict[str, Any]:
        timeout = config.SUNO_WAIT_SECONDS if timeout is None else timeout
        poll = config.SUNO_POLL_SECONDS if poll is None else poll
        deadline = time.monotonic() + timeout
        streaming_since: float | None = None
        last_clips: list[dict[str, Any]] = []
        while True:
            if cancel_check is not None and await cancel_check():
                raise TaskCancelled()
            try:
                clips = await self.get_clips(ids)
            except SunoError as exc:
                if exc.kind in ("auth", "rate", "credits", "captcha"):
                    raise
                log.info("Suno feed временная ошибка: %s", exc)
                clips = last_clips
            last_clips = clips or last_clips
            complete = [c for c in clips if c["status"] == "complete" and c["audio_url"]]
            streaming = [c for c in clips if c["status"] in ("streaming", "complete") and c["audio_url"]]
            if complete:
                return complete[0]
            if streaming:
                if streaming_since is None:
                    streaming_since = time.monotonic()
                # Дадим Complete шанс ~24с, потом берём streaming-ссылку.
                if time.monotonic() - streaming_since >= max(24.0, poll * 2):
                    return streaming[0]
            errors = [c for c in clips if c["status"] == "error"]
            if clips and len(errors) == len(clips):
                detail = "; ".join((c.get("error_message") or "error") for c in errors)[:200]
                raise SunoError("payload", f"Suno вернул error: {detail}")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                if streaming:
                    return streaming[0]
                raise SunoError("transient", f"Suno не успел за {int(timeout)}с")
            await asyncio.sleep(min(poll, remaining))

    async def download(self, url: str, *, timeout: float = 90.0) -> bytes:
        if not url:
            raise SunoError("payload", "пустой audio_url")
        session = await self._get_session()
        headers = {"User-Agent": config.SUNO_USER_AGENT, "Accept": "*/*"}
        try:
            async with session.get(
                url, headers=headers, timeout=aiohttp.ClientTimeout(total=timeout), allow_redirects=True
            ) as resp:
                if resp.status != 200:
                    text = (await resp.text(errors="replace"))[:160]
                    raise _classify_http(resp.status, text, phase="download")
                data = await resp.read()
        except SunoError:
            raise
        except asyncio.TimeoutError as exc:
            raise SunoError("transient", "таймаут скачивания аудио Suno") from exc
        except aiohttp.ClientError as exc:
            raise SunoError("transient", f"сеть при скачивании Suno: {exc}") from exc
        if not data:
            raise SunoError("transient", "Suno вернул пустой аудиофайл")
        return data

    async def billing_info(self) -> dict[str, Any]:
        status, data, text = await self._api("GET", "/api/billing/info/")
        if status != 200 or not isinstance(data, dict):
            raise _classify_http(status, text, phase="billing")
        return {
            "credits_left": data.get("total_credits_left"),
            "period": data.get("period"),
            "monthly_limit": data.get("monthly_limit"),
            "monthly_usage": data.get("monthly_usage"),
        }


def _cooldown_for(kind: str) -> float:
    if kind == "credits":
        return _seconds_to_utc_midnight()
    if kind == "rate":
        return float(config.SUNO_COOLDOWN_RATE)
    if kind == "captcha":
        return float(config.SUNO_COOLDOWN_BLOCK)
    if kind == "auth":
        return float(config.SUNO_COOLDOWN_AUTH)
    return float(config.SUNO_COOLDOWN_TRANSIENT)


async def generate_via_pool(
    *,
    title: str,
    lyrics: str,
    style: str,
    instrumental: bool,
    cancel_check: Callable[[], Awaitable[bool]] | None = None,
) -> SongResult:
    """Пробует аккаунты Suno по очереди (свежие/давно не использованные — первыми)."""
    accounts = await db.get_available_suno_accounts(
        limit=config.SUNO_MAX_ACCOUNTS_PER_TASK
    )
    if not accounts:
        summary = await db.suno_pool_summary()
        raise ProviderUnavailable(f"suno: нет доступных аккаунтов ({summary})")

    errors: list[str] = []
    for acc in accounts:
        if cancel_check is not None and await cancel_check():
            raise TaskCancelled()
        client = SunoClient(acc["cookie"])
        try:
            ids = await client.generate_custom(
                title=title, lyrics=lyrics, style=style, instrumental=instrumental
            )
            clip = await client.wait_for_audio(ids, cancel_check=cancel_check)
            audio = await client.download(clip["audio_url"])
            image = None
            if clip.get("image_url"):
                try:
                    image = await client.download(clip["image_url"], timeout=20.0)
                except SunoError:
                    image = None
            await db.touch_suno_account(acc["id"])
            log.info("Suno OK: аккаунт %s, клип %s (%s)", acc["id"], clip.get("id"), clip.get("status"))
            return SongResult(
                audio_bytes=audio,
                audio_ext="mp3",
                provider="suno",
                thumbnail=image,
                audio_url=clip.get("audio_url", ""),
            )
        except TaskCancelled:
            raise
        except SunoError as exc:
            cooldown = _cooldown_for(exc.kind)
            await db.cooldown_suno_account(acc["id"], cooldown, f"{exc.kind}: {exc}")
            log.warning(
                "Suno аккаунт %s: %s — cooldown %ds (%s)",
                acc["id"], exc.kind, int(cooldown), exc,
            )
            errors.append(f"{acc['id']}:{exc.kind}")
        except Exception as exc:  # noqa: BLE001
            await db.cooldown_suno_account(acc["id"], config.SUNO_COOLDOWN_TRANSIENT, f"error: {exc}")
            log.exception("Suno аккаунт %s: неожиданная ошибка", acc["id"])
            errors.append(f"{acc['id']}:error")
        finally:
            await client.close()
    raise ProviderError(f"suno: все попытки не удались ({', '.join(errors)})")
