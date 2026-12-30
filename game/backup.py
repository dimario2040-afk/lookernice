"""Бесплатная персистентность MOG: снапшоты SQLite (gzip) в Cloudflare KV.

Зачем: Render free не даёт постоянный диск — `mog.db` живёт в контейнере и
исчезает при каждом деплое/рестарте. Здесь периодический онлайн-бэкап через
`sqlite3.Connection.backup()` уезжает в KV, а на старте бота, если локальной
базы нет или она пустая, восстанавливается из последнего снапшота.

Лимиты Cloudflare KV free: ~1000 записей/сутки, 100k чтений/сутки, значение
до 25 МБ. Поэтому интервал по умолчанию 180с (~480 записей/сутки) + событийный
снапшот после оплат с минимальным зазором. Чтение — только на старте.
"""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import json
import logging
import os
import sqlite3
import tempfile
import time
from pathlib import Path
from urllib.parse import quote

import aiohttp

from . import config

log = logging.getLogger("mog-backup")

DEFAULT_NAMESPACE = "22c0fd4bc0a24b20a4b2f98b3bf1a578"  # KV namespace "mog-backup"
DEFAULT_KEY = "mog_db_snapshot_v1.gz"

_state: dict = {
    "last_ok": 0.0,
    "last_size": 0,
    "last_err": "",
    "last_duration": 0.0,
    "busy": False,
    "restore": None,
    "started": False,
    "last_hash": "",
    "skipped": 0,
}
_trigger: asyncio.Event | None = None
_task: asyncio.Task | None = None


# ------------------------------------------------------------------ настройки


def _env(name: str, default: str = "") -> str:
    return (os.getenv(name) or default).strip()


def _truthy(raw: str) -> bool:
    return raw.strip().lower() in ("1", "true", "yes", "on")


def enabled() -> bool:
    """Бэкап включён? Явно через MOG_BACKUP_ENABLED или авто на хостинге с URL.

    Локальный запуск (polling) по умолчанию НЕ трогает облачный снапшот, чтобы
    не перезаписать прод своей локальной базой.
    """
    raw = os.getenv("MOG_BACKUP_ENABLED")
    if raw is not None:
        on = _truthy(raw)
    else:
        on = bool(_env("PUBLIC_URL") or _env("RENDER_EXTERNAL_URL"))
    return on and bool(_token()) and bool(_account())


def _token() -> str:
    return _env("MOG_BACKUP_CF_TOKEN") or _env("CLOUDFLARE_API_TOKEN")


def _account() -> str:
    return _env("MOG_BACKUP_CF_ACCOUNT") or _env("CLOUDFLARE_ACCOUNT_ID")


def _namespace() -> str:
    return _env("MOG_BACKUP_CF_NAMESPACE") or DEFAULT_NAMESPACE


def _key() -> str:
    return _env("MOG_BACKUP_CF_KEY") or DEFAULT_KEY


def _base() -> str:
    return _env("MOG_BACKUP_CF_BASE", "https://api.cloudflare.com/client/v4").rstrip("/")


def _interval() -> int:
    try:
        return max(20, int(_env("MOG_BACKUP_INTERVAL_SEC") or "180"))
    except ValueError:
        return 180


def _min_gap() -> int:
    try:
        return max(0, int(_env("MOG_BACKUP_MIN_GAP_SEC") or "45"))
    except ValueError:
        return 45


def _value_url(key: str | None = None) -> str:
    k = key or _key()
    return (
        f"{_base()}/accounts/{_account()}/storage/kv/namespaces/"
        f"{_namespace()}/values/{quote(k, safe='')}"
    )


# ------------------------------------------------------------------ HTTP KV


async def kv_put(data: bytes, key: str | None = None) -> None:
    """Кладёт байты в Cloudflare KV (PUT значения)."""
    headers = {
        "Authorization": f"Bearer {_token()}",
        "Content-Type": "application/octet-stream",
    }
    timeout = aiohttp.ClientTimeout(total=40)
    async with aiohttp.ClientSession(timeout=timeout) as sess:
        async with sess.put(_value_url(key), data=data, headers=headers) as resp:
            body = await resp.text()
            if resp.status >= 400:
                raise RuntimeError(f"KV PUT {resp.status}: {body[:200]}")
            try:
                parsed = json.loads(body)
                if isinstance(parsed, dict) and parsed.get("success") is False:
                    raise RuntimeError(f"KV PUT error: {body[:200]}")
            except json.JSONDecodeError:
                pass


async def kv_get(key: str | None = None) -> bytes | None:
    """Читает значение из KV. None — снапшота ещё нет (404)."""
    headers = {"Authorization": f"Bearer {_token()}"}
    timeout = aiohttp.ClientTimeout(total=40)
    async with aiohttp.ClientSession(timeout=timeout) as sess:
        async with sess.get(_value_url(key), headers=headers) as resp:
            if resp.status == 404:
                return None
            if resp.status >= 400:
                body = await resp.text()
                raise RuntimeError(f"KV GET {resp.status}: {body[:200]}")
            return await resp.read()


# ------------------------------------------------------------------ SQLite


def _make_snapshot_bytes(db_path: str) -> bytes:
    """Консистентный онлайн-снапшот SQLite через backup API + gzip."""
    src = sqlite3.connect(db_path, timeout=15)
    tmp_path = ""
    try:
        try:
            src.execute("PRAGMA busy_timeout=15000")
        except Exception:  # noqa: BLE001
            pass
        with tempfile.NamedTemporaryFile(prefix="mog_snap_", suffix=".db", delete=False) as f:
            tmp_path = f.name
        dst = sqlite3.connect(tmp_path, timeout=15)
        try:
            src.backup(dst)
        finally:
            dst.close()
        raw = Path(tmp_path).read_bytes()
    finally:
        try:
            src.close()
        except Exception:  # noqa: BLE001
            pass
        if tmp_path:
            try:
                os.remove(tmp_path)
            except OSError:
                pass
    return gzip.compress(raw, compresslevel=6)


def local_has_data(db_path: str) -> bool:
    """Есть ли в локальной базе реальные данные (users/rolls)."""
    p = Path(db_path)
    if not p.exists() or p.stat().st_size == 0:
        return False
    try:
        con = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)
        try:
            cur = con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='users'")
            if cur.fetchone() is None:
                return False
            users = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            if users:
                return True
            cur = con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='rolls'")
            if cur.fetchone() is not None:
                rolls = con.execute("SELECT COUNT(*) FROM rolls").fetchone()[0]
                if rolls:
                    return True
            return False
        finally:
            con.close()
    except Exception:  # noqa: BLE001 — если не смогли прочитать, не перезаписываем
        return True


def _restore_atomic(db_path: str, raw: bytes) -> None:
    """Атомарно кладёт байты SQLite на место, убирая старые WAL/SHM."""
    if not raw.startswith(b"SQLite format 3\x00"):
        raise ValueError("snapshot is not a SQLite database")
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("-wal", "-shm", "-journal"):
        try:
            os.remove(str(path) + suffix)
        except FileNotFoundError:
            pass
    tmp = str(path) + ".restore.tmp"
    Path(tmp).write_bytes(raw)
    os.replace(tmp, path)


# ------------------------------------------------------------------ публичное


async def snapshot_now(reason: str = "auto", force: bool = False) -> dict:
    """Сделать снапшот текущей БД и отправить в KV (unchanged не пишем, экономим лимит)."""
    if not enabled():
        return {"ok": False, "skipped": "disabled"}
    if _state["busy"]:
        return {"ok": False, "skipped": "busy"}
    db_path = config.DB_PATH
    if not db_path or not os.path.exists(db_path):
        return {"ok": False, "error": "db_not_found"}
    _state["busy"] = True
    started = time.time()
    try:
        data = await asyncio.to_thread(_make_snapshot_bytes, db_path)
        digest = hashlib.sha256(data).hexdigest()
        if not force and _state.get("last_hash") == digest:
            _state["last_ok"] = time.time()
            _state["last_size"] = len(data)
            _state["last_duration"] = round(time.time() - started, 2)
            _state["last_err"] = ""
            _state["skipped"] = int(_state.get("skipped") or 0) + 1
            log.debug("snapshot unchanged (%s) — KV не пишем", reason)
            return {"ok": True, "unchanged": True, "size": len(data), "ts": _state["last_ok"]}
        await kv_put(data, _key())
        _state["last_hash"] = digest
        _state["last_ok"] = time.time()
        _state["last_size"] = len(data)
        _state["last_duration"] = round(time.time() - started, 2)
        _state["last_err"] = ""
        log.info(
            "snapshot ok (%s): %.1f KB in %.2fs",
            reason,
            len(data) / 1024,
            _state["last_duration"],
        )
        return {"ok": True, "size": len(data), "ts": _state["last_ok"]}
    except Exception as exc:  # noqa: BLE001 — бэкап не должен ронять бота
        _state["last_err"] = f"{type(exc).__name__}: {exc}"[:300]
        log.exception("snapshot failed (%s): %s", reason, exc)
        return {"ok": False, "error": _state["last_err"]}
    finally:
        _state["busy"] = False


async def restore_if_needed(db_path: str | None = None, force: bool = False) -> dict:
    """На старте: если локальной базы нет/она пустая — поднять снапшот из KV."""
    if not enabled():
        return {"restored": False, "reason": "disabled"}
    path = db_path or config.DB_PATH
    if not force and await asyncio.to_thread(local_has_data, path):
        result = {"restored": False, "reason": "local_has_data"}
        _state["restore"] = result
        return result
    try:
        data = await kv_get(_key())
    except Exception as exc:  # noqa: BLE001 — сеть/KV упали: стартуем с локальной
        result = {"restored": False, "reason": f"kv_error: {exc}"[:200]}
        _state["restore"] = result
        log.warning("restore skipped: %s", result["reason"])
        return result
    if not data:
        result = {"restored": False, "reason": "no_snapshot"}
        _state["restore"] = result
        return result
    try:
        raw = gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data
        await asyncio.to_thread(_restore_atomic, path, raw)
        result = {"restored": True, "size": len(raw), "ts": time.time()}
        _state["restore"] = result
        log.info("restored DB from KV snapshot: %d bytes -> %s", len(raw), path)
        return result
    except Exception as exc:  # noqa: BLE001
        result = {"restored": False, "reason": f"bad_snapshot: {exc}"[:200]}
        _state["restore"] = result
        log.exception("restore failed: %s", exc)
        return result


async def _snapshot_loop() -> None:
    global _trigger
    _trigger = asyncio.Event()
    interval = _interval()
    _state["started"] = True
    log.info("backup loop started: interval=%ss min_gap=%ss key=%s", interval, _min_gap(), _key())
    while True:
        reason = "interval"
        try:
            await asyncio.wait_for(_trigger.wait(), timeout=interval)
            reason = "event"
        except asyncio.TimeoutError:
            pass
        if _trigger is not None:
            _trigger.clear()
        # Событийный снапшот (оплата) уходит сразу, интервал — с учётом min_gap.
        if reason != "event":
            last = float(_state.get("last_ok") or 0.0)
            gap = _min_gap() - (time.time() - last) if last else 0
            if gap > 0:
                await asyncio.sleep(gap)
        await snapshot_now(reason)


def start_backup_loop() -> asyncio.Task | None:
    """Запускает фоновый цикл снапшотов (на бесплатном Render — авто)."""
    global _task
    if not enabled():
        log.info("backup disabled (MOG_BACKUP_ENABLED/CF env не заданы)")
        return None
    if _task is not None and not _task.done():
        return _task
    _task = asyncio.create_task(_snapshot_loop(), name="mog-backup")
    return _task


def request_snapshot(reason: str = "event") -> None:
    """Попросить внеочередной снапшот (например, после успешной оплаты)."""
    if _trigger is not None and not _trigger.is_set():
        _trigger.set()


def status() -> dict:
    last = float(_state.get("last_ok") or 0.0)
    return {
        "enabled": enabled(),
        "busy": bool(_state.get("busy")),
        "last_ok": last,
        "age": int(time.time() - last) if last else -1,
        "last_size": int(_state.get("last_size") or 0),
        "last_err": _state.get("last_err") or "",
        "restore": _state.get("restore"),
        "loop": bool(_state.get("started")),
        "interval": _interval(),
        "skipped": int(_state.get("skipped") or 0),
    }
