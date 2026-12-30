"""SQLite-слой SongBot: очередь задач, квоты, пул Suno-аккаунтов."""
from __future__ import annotations

import hashlib
import json
import time
from typing import Any

import aiosqlite

from . import config

_db: aiosqlite.Connection | None = None

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL,
    chat_id INTEGER NOT NULL,
    topic TEXT NOT NULL DEFAULT '',
    mood TEXT NOT NULL DEFAULT '',
    genre TEXT NOT NULL DEFAULT '',
    vocal TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    style TEXT NOT NULL DEFAULT '',
    lyrics TEXT NOT NULL DEFAULT '',
    custom_lyrics TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    provider TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    cancel_requested INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL,
    started_at REAL NOT NULL DEFAULT 0,
    finished_at REAL NOT NULL DEFAULT 0,
    not_before REAL NOT NULL DEFAULT 0,
    attempts INTEGER NOT NULL DEFAULT 0,
    sid TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, id);
CREATE INDEX IF NOT EXISTS idx_tasks_user ON tasks(user_id, created_at);

CREATE TABLE IF NOT EXISTS suno_accounts (
    id TEXT PRIMARY KEY,
    label TEXT NOT NULL DEFAULT '',
    cookie TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1,
    cooldown_until REAL NOT NULL DEFAULT 0,
    last_used REAL NOT NULL DEFAULT 0,
    last_error TEXT NOT NULL DEFAULT '',
    added_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS processed_updates (
    update_id INTEGER PRIMARY KEY,
    seen_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_processed_seen ON processed_updates(seen_at);

CREATE TABLE IF NOT EXISTS referrals (
    invitee_id INTEGER PRIMARY KEY,
    inviter_id INTEGER NOT NULL,
    created_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS user_bonus (
    user_id INTEGER PRIMARY KEY,
    bonus INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    user_id INTEGER NOT NULL DEFAULT 0,
    meta TEXT NOT NULL DEFAULT '',
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_name ON events(name, created_at);
"""


async def init_db(path: str | None = None) -> None:
    global _db
    if _db is not None:
        return
    _db = await aiosqlite.connect(path or config.DB_PATH)
    _db.row_factory = aiosqlite.Row
    await _db.executescript(_SCHEMA)
    await _migrate(_db)
    await _db.commit()


async def _migrate(conn: aiosqlite.Connection) -> None:
    """Догоняющие миграции для старых БД (эффективный Render-диск)."""
    async with conn.execute("PRAGMA table_info(tasks)") as cur:
        cols = {row[1] for row in await cur.fetchall()}
    for name, ddl in (
        ("not_before", "REAL NOT NULL DEFAULT 0"),
        ("attempts", "INTEGER NOT NULL DEFAULT 0"),
        ("sid", "TEXT NOT NULL DEFAULT ''"),
        ("custom_lyrics", "TEXT NOT NULL DEFAULT ''"),
    ):
        if name not in cols:
            await conn.execute(f"ALTER TABLE tasks ADD COLUMN {name} {ddl}")
    await conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_tasks_due ON tasks(status, not_before, id)"
    )


async def close_db() -> None:
    global _db
    if _db is not None:
        await _db.close()
        _db = None


def _conn() -> aiosqlite.Connection:
    if _db is None:
        raise RuntimeError("db.init_db() не вызван")
    return _db


# --------------------------------------------------------------------- задачи


def msk_day_start(now: float | None = None) -> float:
    """Начало текущих суток в часовом поясе квоты (МСК = UTC+3)."""
    now = time.time() if now is None else now
    off = config.QUOTA_TZ_OFFSET_HOURS * 3600
    return now - ((now + off) % 86400)


async def count_user_tasks_today(user_id: int, now: float | None = None) -> int:
    """Сколько генераций пользователь уже потратил сегодня (без отменённых и упавших)."""
    now = time.time() if now is None else now
    start = msk_day_start(now)
    rows = await _fetchall(
        "SELECT COUNT(*) AS n FROM tasks WHERE user_id=? AND created_at>=? "
        "AND status IN ('pending','processing','done')",
        (user_id, start),
    )
    return int(rows[0]["n"]) if rows else 0


async def get_active_task(user_id: int) -> dict[str, Any] | None:
    rows = await _fetchall(
        "SELECT * FROM tasks WHERE user_id=? AND status IN ('pending','processing') "
        "ORDER BY id DESC LIMIT 1",
        (user_id,),
    )
    return dict(rows[0]) if rows else None


async def get_last_task(user_id: int) -> dict[str, Any] | None:
    rows = await _fetchall(
        "SELECT * FROM tasks WHERE user_id=? ORDER BY id DESC LIMIT 1", (user_id,)
    )
    return dict(rows[0]) if rows else None


async def get_task(task_id: int) -> dict[str, Any] | None:
    rows = await _fetchall("SELECT * FROM tasks WHERE id=?", (task_id,))
    return dict(rows[0]) if rows else None


async def queue_size() -> int:
    rows = await _fetchall("SELECT COUNT(*) AS n FROM tasks WHERE status='pending'")
    return int(rows[0]["n"]) if rows else 0


async def active_tasks_count() -> int:
    """Сколько задач в очереди или в работе (pending + processing)."""
    rows = await _fetchall(
        "SELECT COUNT(*) AS n FROM tasks WHERE status IN ('pending','processing')"
    )
    return int(rows[0]["n"]) if rows else 0


async def runnable_tasks_count(now: float | None = None) -> int:
    """Задачи, ради которых стоит не давать Render заснуть: в работе или
    готовые стартовать прямо сейчас (отложенные pending с not_before в будущем
    не считаются — их разбудит Worker по расписанию)."""
    now = time.time() if now is None else now
    rows = await _fetchall(
        "SELECT COUNT(*) AS n FROM tasks WHERE status='processing' "
        "OR (status='pending' AND not_before<=?)",
        (now,),
    )
    return int(rows[0]["n"]) if rows else 0


async def queue_position(task_id: int, now: float | None = None) -> int:
    now = time.time() if now is None else now
    rows = await _fetchall(
        "SELECT COUNT(*) AS n FROM tasks WHERE status='pending' AND not_before<=? AND id<=?",
        (now, task_id),
    )
    return int(rows[0]["n"]) if rows else 0


async def create_task(
    user_id: int,
    chat_id: int,
    topic: str,
    mood: str,
    genre: str,
    vocal: str,
    *,
    sid: str = "",
    custom_lyrics: str = "",
) -> int:
    cur = await _conn().execute(
        "INSERT INTO tasks (user_id, chat_id, topic, mood, genre, vocal, created_at, sid, custom_lyrics) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            user_id,
            chat_id,
            topic,
            mood,
            genre,
            vocal,
            time.time(),
            sid[:64],
            (custom_lyrics or "")[:4000],
        ),
    )
    await _conn().commit()
    return int(cur.lastrowid)


async def defer_task(task_id: int, not_before: float, note: str = "") -> int:
    """Отложить задачу: pending с not_before (эпоха) + счётчик попыток."""
    cur = await _conn().execute(
        "UPDATE tasks SET status='pending', started_at=0, not_before=?, "
        "attempts=attempts+1, error=? WHERE id=?",
        (float(not_before), note[:500], task_id),
    )
    await _conn().commit()
    return int(cur.rowcount or 0)


async def add_resumed_task(
    *,
    sid: str,
    user_id: int,
    chat_id: int,
    topic: str,
    mood: str,
    genre: str,
    vocal: str,
    created_at: float = 0.0,
    custom_lyrics: str = "",
) -> int | None:
    """Вернуть отложенную задачу из Worker'а в локальную БД (после пробуждения).

    Если задача с тем же sid уже есть — не дублируем (None).
    """
    sid = (sid or "")[:64]
    if sid:
        rows = await _fetchall("SELECT id FROM tasks WHERE sid=? LIMIT 1", (sid,))
        if rows:
            return None
    cur = await _conn().execute(
        "INSERT INTO tasks (user_id, chat_id, topic, mood, genre, vocal, created_at, sid, custom_lyrics) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            int(user_id),
            int(chat_id),
            str(topic)[: config.MAX_TOPIC_LEN],
            str(mood or "auto"),
            str(genre or "auto"),
            str(vocal or "auto"),
            float(created_at or time.time()),
            sid,
            str(custom_lyrics or "")[:4000],
        ),
    )
    await _conn().commit()
    return int(cur.lastrowid)


async def cancel_task(task_id: int) -> str:
    """Отменяет pending сразу; processing помечает флагом. Возвращает итог."""
    row = await get_task(task_id)
    if not row:
        return "missing"
    if row["status"] == "pending":
        await _conn().execute(
            "UPDATE tasks SET status='cancelled', finished_at=? WHERE id=?",
            (time.time(), task_id),
        )
        await _conn().commit()
        return "cancelled"
    if row["status"] == "processing":
        await _conn().execute(
            "UPDATE tasks SET cancel_requested=1 WHERE id=?", (task_id,)
        )
        await _conn().commit()
        return "cancel_requested"
    return row["status"]


async def is_cancel_requested(task_id: int) -> bool:
    row = await get_task(task_id)
    return bool(row and (row["cancel_requested"] or row["status"] == "cancelled"))


async def claim_next_task() -> dict[str, Any] | None:
    """Атомарно берёт старейшую готовую pending-задачу (not_before <= now)."""
    now = time.time()
    row = await _fetchone(
        "SELECT * FROM tasks WHERE status='pending' AND not_before<=? ORDER BY id ASC LIMIT 1",
        (now,),
    )
    if not row:
        return None
    cur = await _conn().execute(
        "UPDATE tasks SET status='processing', started_at=? WHERE id=? AND status='pending'",
        (time.time(), row["id"]),
    )
    await _conn().commit()
    if cur.rowcount != 1:
        return None
    return await get_task(row["id"])


async def requeue_stale_tasks() -> int:
    """После рестарта процесса задачи, зависшие в processing, возвращаем в очередь."""
    cur = await _conn().execute(
        "UPDATE tasks SET status='pending', started_at=0, not_before=0 "
        "WHERE status='processing'"
    )
    await _conn().commit()
    return int(cur.rowcount or 0)


# ------------------------------------------------------------- дедупликация


async def mark_update_seen(update_id: int) -> bool:
    """Отметить Telegram-апдейт обработанным.

    True — видим впервые; False — дубликат (Telegram и роутер-воркер
    доставляют один апдейт повторно при ретраях холодного старта).
    """
    cur = await _conn().execute(
        "INSERT OR IGNORE INTO processed_updates (update_id, seen_at) VALUES (?, ?)",
        (int(update_id), time.time()),
    )
    await _conn().commit()
    return cur.rowcount == 1


async def prune_processed_updates(older_than: float = 7 * 86400) -> int:
    """Удалить записи о старых апдейтах (таблица не должна расти бесконечно)."""
    cur = await _conn().execute(
        "DELETE FROM processed_updates WHERE seen_at < ?",
        (time.time() - float(older_than),),
    )
    await _conn().commit()
    return int(cur.rowcount or 0)


# ------------------------------------------------------- воронка: рефералы, бонусы


async def register_referral(inviter_id: int, invitee_id: int) -> bool:
    """Зарегистрировать приглашение. True — новый реферал (invitee ещё не был)."""
    inviter_id, invitee_id = int(inviter_id), int(invitee_id)
    if inviter_id <= 0 or invitee_id <= 0 or inviter_id == invitee_id:
        return False
    cur = await _conn().execute(
        "INSERT OR IGNORE INTO referrals (invitee_id, inviter_id, created_at) VALUES (?, ?, ?)",
        (invitee_id, inviter_id, time.time()),
    )
    await _conn().commit()
    return cur.rowcount == 1


async def get_bonus(user_id: int) -> int:
    """Бонусные песни к дневному лимиту (за приглашения друзей)."""
    rows = await _fetchall("SELECT bonus FROM user_bonus WHERE user_id=?", (int(user_id),))
    return int(rows[0]["bonus"]) if rows else 0


async def add_bonus(user_id: int, delta: int) -> int:
    await _conn().execute(
        "INSERT INTO user_bonus (user_id, bonus) VALUES (?, ?) "
        "ON CONFLICT(user_id) DO UPDATE SET bonus = bonus + excluded.bonus",
        (int(user_id), int(delta)),
    )
    await _conn().commit()
    return await get_bonus(user_id)


async def log_event(name: str, user_id: int = 0, meta: str = "") -> None:
    """Событие воронки (start/song/song_done/video/deferred/referral/...)."""
    try:
        await _conn().execute(
            "INSERT INTO events (name, user_id, meta, created_at) VALUES (?, ?, ?, ?)",
            (str(name)[:40], int(user_id or 0), str(meta or "")[:300], time.time()),
        )
        await _conn().commit()
    except Exception:  # noqa: BLE001
        pass


async def funnel_counts() -> dict[str, int]:
    """Сводка воронки для админского /funnel."""
    out: dict[str, int] = {}
    for r in await _fetchall("SELECT name, COUNT(*) AS n FROM events GROUP BY name"):
        out[str(r["name"])] = int(r["n"])
    rows = await _fetchall("SELECT COUNT(*) AS n FROM referrals")
    out["referrals"] = int(rows[0]["n"]) if rows else 0
    rows = await _fetchall("SELECT COUNT(DISTINCT user_id) AS n FROM tasks")
    out["unique_users"] = int(rows[0]["n"]) if rows else 0
    return out


async def start_source_counts() -> dict[str, int]:
    """Старты бота в разрезе метки источника: ref_<uid>_<src> / голый payload / прямо.

    Никаких внешних метрик: источник берётся из deep-link payload, который
    Telegram кладёт в /start <payload> и который мы пишем в events.meta.
    """
    out: dict[str, int] = {}
    for r in await _fetchall("SELECT meta FROM events WHERE name='start'"):
        payload = str(r["meta"] or "").strip()
        if payload.startswith("ref_"):
            parts = payload[4:].split("_", 1)
            src = parts[1].strip()[:24] if len(parts) > 1 else ""
            key = src or "(реф-ссылка)"
        elif payload:
            key = payload[:24]
        else:
            key = "(напрямую)"
        out[key] = out.get(key, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: (-kv[1], kv[0])))


async def save_plan(task_id: int, title: str, style: str, lyrics: str) -> None:
    await _conn().execute(
        "UPDATE tasks SET title=?, style=?, lyrics=? WHERE id=?",
        (title[:200], style[:400], lyrics, task_id),
    )
    await _conn().commit()


async def finish_task(
    task_id: int,
    status: str,
    *,
    provider: str = "",
    error: str = "",
) -> None:
    await _conn().execute(
        "UPDATE tasks SET status=?, provider=?, error=?, finished_at=? WHERE id=?",
        (status, provider, error[:1000], time.time(), task_id),
    )
    await _conn().commit()


async def today_stats(now: float | None = None) -> dict[str, int]:
    now = time.time() if now is None else now
    start = msk_day_start(now)
    rows = await _fetchall(
        "SELECT status, COUNT(*) AS n FROM tasks WHERE created_at>=? GROUP BY status",
        (start,),
    )
    out = {"pending": 0, "processing": 0, "done": 0, "failed": 0, "cancelled": 0}
    for r in rows:
        if r["status"] in out:
            out[r["status"]] = int(r["n"])
    return out


async def provider_counts(now: float | None = None) -> dict[str, int]:
    now = time.time() if now is None else now
    start = msk_day_start(now)
    rows = await _fetchall(
        "SELECT provider, COUNT(*) AS n FROM tasks WHERE created_at>=? "
        "AND status='done' AND provider!='' GROUP BY provider",
        (start,),
    )
    return {str(r["provider"]): int(r["n"]) for r in rows}


# ------------------------------------------------------------ пул Suno cookie


def cookie_id(cookie: str) -> str:
    return hashlib.sha256(cookie.encode("utf-8")).hexdigest()[:16]


def parse_env_cookies() -> list[tuple[str, str]]:
    """Возвращает [(label, cookie), ...] из SUNO_COOKIE / SUNO_COOKIES."""
    out: list[tuple[str, str]] = []
    seen: set[str] = set()

    def add(label: str, cookie: str) -> None:
        cookie = cookie.strip()
        if not cookie or cookie in seen:
            return
        seen.add(cookie)
        out.append((label, cookie))

    if config.SUNO_COOKIE:
        add("env:suno_cookie", config.SUNO_COOKIE)
    raw = config.SUNO_COOKIES_RAW
    if raw:
        items: list[str] = []
        if raw.lstrip().startswith("["):
            try:
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    items = [str(x) for x in parsed]
            except (ValueError, TypeError):
                items = []
        if not items:
            # По строке на cookie; также допускаем разделитель "|||".
            items = [x for x in raw.replace("|||", "\n").splitlines() if x.strip()]
        for i, cookie in enumerate(items, 1):
            add(f"env:pool#{i}", cookie)
    return out


async def sync_suno_accounts() -> int:
    """Импортирует cookie из env в БД. Env — источник правды, если он задан."""
    env_accounts = parse_env_cookies()
    now = time.time()
    if env_accounts:
        ids = [cookie_id(c) for _, c in env_accounts]
        await _conn().execute("UPDATE suno_accounts SET active=0")
        for label, cookie in env_accounts:
            cid = cookie_id(cookie)
            await _conn().execute(
                "INSERT INTO suno_accounts (id, label, cookie, active, added_at) "
                "VALUES (?, ?, ?, 1, ?) "
                "ON CONFLICT(id) DO UPDATE SET label=excluded.label, active=1",
                (cid, label, cookie, now),
            )
        placeholders = ",".join("?" for _ in ids)
        await _conn().execute(
            f"UPDATE suno_accounts SET active=1 WHERE id IN ({placeholders})", ids
        )
    await _conn().commit()
    rows = await _fetchall("SELECT COUNT(*) AS n FROM suno_accounts WHERE active=1")
    return int(rows[0]["n"]) if rows else 0


async def get_available_suno_accounts(
    now: float | None = None, limit: int = 3
) -> list[dict[str, Any]]:
    now = time.time() if now is None else now
    rows = await _fetchall(
        "SELECT * FROM suno_accounts WHERE active=1 AND cooldown_until<=? "
        "ORDER BY last_used ASC, added_at ASC LIMIT ?",
        (now, limit),
    )
    return [dict(r) for r in rows]


async def touch_suno_account(account_id: str) -> None:
    await _conn().execute(
        "UPDATE suno_accounts SET last_used=?, last_error='' WHERE id=?",
        (time.time(), account_id),
    )
    await _conn().commit()


async def cooldown_suno_account(
    account_id: str, seconds: float, error: str, now: float | None = None
) -> None:
    now = time.time() if now is None else now
    until = now + max(1.0, seconds)
    await _conn().execute(
        "UPDATE suno_accounts SET cooldown_until=?, last_used=?, last_error=? WHERE id=?",
        (until, now, error[:500], account_id),
    )
    await _conn().commit()


async def suno_pool_summary(now: float | None = None) -> dict[str, Any]:
    now = time.time() if now is None else now
    rows = await _fetchall("SELECT active, cooldown_until FROM suno_accounts")
    total = len(rows)
    active = sum(1 for r in rows if r["active"])
    available = sum(
        1 for r in rows if r["active"] and float(r["cooldown_until"] or 0) <= now
    )
    return {
        "total": total,
        "active": active,
        "available": available,
        "cooling": max(0, active - available),
    }


async def suno_next_available(now: float | None = None) -> float | None:
    """Секунд до ближайшего освобождения активного Suno-аккаунта.

    None — активных аккаунтов нет вовсе; 0 — есть готовый прямо сейчас.
    """
    now = time.time() if now is None else now
    rows = await _fetchall(
        "SELECT MIN(cooldown_until) AS ts FROM suno_accounts WHERE active=1"
    )
    if not rows or rows[0]["ts"] is None:
        return None
    return max(0.0, float(rows[0]["ts"]) - now)


# ------------------------------------------------------------------ helpers


async def _fetchall(sql: str, params: tuple = ()) -> list[aiosqlite.Row]:
    async with _conn().execute(sql, params) as cur:
        return list(await cur.fetchall())


async def _fetchone(sql: str, params: tuple = ()) -> aiosqlite.Row | None:
    async with _conn().execute(sql, params) as cur:
        return await cur.fetchone()
