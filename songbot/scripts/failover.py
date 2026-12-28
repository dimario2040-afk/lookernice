"""Логический анти-отказыватель для SongBot (запускается из GitHub Actions).

Раз в запуск:
  1. Спрашивает у Telegram текущий webhook (getWebhookInfo).
  2. Проверяет здоровье PRIMARY (например, Fly.io) через /healthz.
  3. Если PRIMARY мёртв — будит и проверяет STANDBY (Render free).
  4. Если целевой URL отличается от текущего — переставляет webhook (setWebhook).

Если включён роутер (Cloudflare Worker, переменная SONGBOT_WEBHOOK_URL),
скрипт ничего не делает: роутер сам переключает бэкенды.

Зависимости — только стандартная библиотека Python 3.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

TELEGRAM_API = "https://api.telegram.org"
HEALTHY_MAX_HB_AGE = 180.0


@dataclass
class Health:
    ok: bool
    detail: str


def normalize_base(url: str) -> str:
    return (url or "").strip().rstrip("/")


def webhook_url_for(base_url: str, secret: str) -> str:
    return f"{normalize_base(base_url)}/webhook/{secret}"


def decide_target(
    *,
    primary_ok: bool,
    standby_ok: bool,
    primary_url: str,
    standby_url: str,
    force: str = "",
) -> tuple[str, str]:
    """Возвращает (имя, базовый URL) куда должен смотреть webhook. ('', '') — не трогать."""
    force = (force or "").strip().lower()
    if force == "standby" and standby_url:
        return ("standby", normalize_base(standby_url))
    if force == "primary" and primary_url:
        return ("primary", normalize_base(primary_url))
    if primary_ok and primary_url:
        return ("primary", normalize_base(primary_url))
    if standby_ok and standby_url:
        return ("standby", normalize_base(standby_url))
    return ("", "")


def check_health(base_url: str, timeout: float = 10.0, max_hb_age: float = HEALTHY_MAX_HB_AGE) -> Health:
    url = f"{normalize_base(base_url)}/healthz"
    req = urllib.request.Request(url, headers={"User-Agent": "songbot-failover/1.0"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200)
            body = resp.read(65536)
    except urllib.error.HTTPError as exc:
        return Health(False, f"HTTP {exc.code}")
    except Exception as exc:  # noqa: BLE001
        return Health(False, f"unreachable: {exc}")
    if status != 200:
        return Health(False, f"HTTP {status}")
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return Health(False, "bad json")
    if not isinstance(data, dict) or data.get("ok") is not True:
        return Health(False, f"ok!=true: {str(data)[:120]}")
    hb = data.get("hb_age")
    if isinstance(hb, (int, float)) and hb > max_hb_age:
        return Health(False, f"stale heartbeat {hb}s")
    return Health(True, f"ok (queue={data.get('queue')}, hb_age={hb})")


def _tg_call(token: str, method: str, params: dict | None = None, timeout: float = 20.0) -> dict:
    url = f"{TELEGRAM_API}/bot{token}/{method}"
    data = urllib.parse.urlencode(params or {}).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"Telegram {method} HTTP {exc.code}: {body}") from exc
    if not isinstance(payload, dict) or payload.get("ok") is not True:
        raise RuntimeError(f"Telegram {method} error: {str(payload)[:300]}")
    return payload.get("result") or {}


def run(env: dict[str, str] | None = None) -> int:
    env = os.environ if env is None else env
    token = (env.get("SONGBOT_TELEGRAM_TOKEN") or "").strip()
    secret = (env.get("SONGBOT_WEBHOOK_SECRET") or "").strip()
    primary = normalize_base(env.get("SONGBOT_PRIMARY_URL", ""))
    standby = normalize_base(env.get("SONGBOT_STANDBY_URL", ""))
    force = (env.get("SONGBOT_FORCE_TARGET") or "").strip()
    router_on = bool((env.get("SONGBOT_WEBHOOK_URL") or "").strip())
    dry_run = (env.get("DRY_RUN") or "").strip().lower() in ("1", "true", "yes")
    primary_timeout = float(env.get("SONGBOT_PRIMARY_TIMEOUT", "12"))
    standby_timeout = float(env.get("SONGBOT_STANDBY_TIMEOUT", "75"))

    if router_on:
        print("SONGBOT_WEBHOOK_URL задан (роутер) — GitHub-failover не вмешивается, skip.")
        return 0
    if not token or not secret or not primary:
        print("Не заданы SONGBOT_TELEGRAM_TOKEN / SONGBOT_WEBHOOK_SECRET / SONGBOT_PRIMARY_URL — skip.")
        return 0

    info = _tg_call(token, "getWebhookInfo")
    current_url = str(info.get("url") or "")
    print(
        f"webhook сейчас: {current_url or '(пусто)'} | pending={info.get('pending_update_count')} "
        f"| last_error={info.get('last_error_message') or '-'}"
    )

    ph = check_health(primary, timeout=primary_timeout)
    print(f"PRIMARY {primary}: {'OK' if ph.ok else 'FAIL'} — {ph.detail}")

    sh = Health(False, "not configured")
    if standby:
        # Проверяем/будим standby даже если primary жив? Нет: если primary жив, standby
        # не трогаем — иначе разбудим Render и потратим его 750 бесплатных часов.
        if not ph.ok or force == "standby":
            sh = check_health(standby, timeout=standby_timeout)
            print(f"STANDBY {standby}: {'OK' if sh.ok else 'FAIL'} — {sh.detail}")

    name, base_url = decide_target(
        primary_ok=ph.ok,
        standby_ok=sh.ok,
        primary_url=primary,
        standby_url=standby,
        force=force,
    )
    if not name:
        print("Ни один бэкенд не здоров — webhook не трогаю (Telegram будет ретраить).")
        return 0

    desired = webhook_url_for(base_url, secret)
    if desired == current_url:
        print(f"Webhook уже указывает на {name}: {desired} — ок.")
        return 0
    if dry_run:
        print(f"[DRY_RUN] Переставил бы webhook: {current_url or '(пусто)'} -> {desired}")
        return 0
    _tg_call(
        token,
        "setWebhook",
        {
            "url": desired,
            "secret_token": secret,
            "drop_pending_updates": "false",
        },
    )
    print(f"Webhook переключён на {name}: {desired}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(run())
    except Exception as exc:  # noqa: BLE001
        print(f"FAILOVER ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
