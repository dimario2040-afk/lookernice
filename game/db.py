"""SQLite-слой MOG (aiosqlite): users / rolls / battles."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import aiosqlite

from . import config

_db: aiosqlite.Connection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY,
    first_name    TEXT    NOT NULL DEFAULT '',
    username      TEXT    NOT NULL DEFAULT '',
    rolls_left    INTEGER NOT NULL DEFAULT 0,
    rolls_day     TEXT    NOT NULL DEFAULT '',
    bonus_rolls   INTEGER NOT NULL DEFAULT 0,
    crit_tokens   INTEGER NOT NULL DEFAULT 0,
    rolls_total   INTEGER NOT NULL DEFAULT 0,
    crits         INTEGER NOT NULL DEFAULT 0,
    invites_today INTEGER NOT NULL DEFAULT 0,
    invites_day   TEXT    NOT NULL DEFAULT '',
    best_score    REAL    NOT NULL DEFAULT 0,
    lang          TEXT    NOT NULL DEFAULT '',
    created_at    TEXT    NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS rolls (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    chat_id    INTEGER NOT NULL DEFAULT 0,
    score      REAL    NOT NULL,
    tier       TEXT    NOT NULL,
    crit       INTEGER NOT NULL DEFAULT 0,
    failed     INTEGER NOT NULL DEFAULT 0,
    stats_json TEXT    NOT NULL DEFAULT '{}',
    roast      TEXT    NOT NULL DEFAULT '',
    photo_hash TEXT    NOT NULL DEFAULT '',
    created_at TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_rolls_user ON rolls(user_id);
CREATE INDEX IF NOT EXISTS idx_rolls_score ON rolls(score DESC);

CREATE TABLE IF NOT EXISTS battles (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id          INTEGER NOT NULL,
    challenger_id    INTEGER NOT NULL,
    challenger_name  TEXT    NOT NULL DEFAULT '',
    challenger_score REAL    NOT NULL DEFAULT 0,
    opponent_id      INTEGER NOT NULL,
    opponent_name    TEXT    NOT NULL DEFAULT '',
    opponent_score   REAL    NOT NULL DEFAULT 0,
    status           TEXT    NOT NULL DEFAULT 'pending',
    winner_id        INTEGER,
    created_at       TEXT    NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS arenas (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id     INTEGER NOT NULL,
    host_id     INTEGER NOT NULL,
    host_name   TEXT    NOT NULL DEFAULT '',
    max_players INTEGER NOT NULL DEFAULT 8,
    status      TEXT    NOT NULL DEFAULT 'lobby',
    created_at  TEXT    NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS arena_players (
    arena_id  INTEGER NOT NULL,
    user_id   INTEGER NOT NULL,
    name      TEXT    NOT NULL DEFAULT '',
    score     REAL    NOT NULL DEFAULT 0,
    tier      TEXT    NOT NULL DEFAULT 'Common',
    joined_at TEXT    NOT NULL DEFAULT '',
    UNIQUE(arena_id, user_id)
);

CREATE TABLE IF NOT EXISTS battle_artifacts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    battle_id  INTEGER NOT NULL,
    user_id    INTEGER NOT NULL,
    item       TEXT    NOT NULL,
    paid       INTEGER NOT NULL DEFAULT 0,
    created_at TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_bart_battle ON battle_artifacts(battle_id);

CREATE TABLE IF NOT EXISTS artifact_free (
    user_id INTEGER NOT NULL,
    day     TEXT    NOT NULL,
    UNIQUE(user_id, day)
);

CREATE TABLE IF NOT EXISTS consents (
    user_id    INTEGER PRIMARY KEY,
    version    TEXT    NOT NULL DEFAULT '',
    created_at TEXT    NOT NULL DEFAULT ''
);

-- 🎁 Кредиты подарочных фич (реролл/студия), начисляются за подарок.
CREATE TABLE IF NOT EXISTS credits (
    user_id INTEGER NOT NULL,
    kind    TEXT    NOT NULL,
    qty     INTEGER NOT NULL DEFAULT 0,
    UNIQUE(user_id, kind)
);

-- 🎁 Одноразовые подарочные токены: создал — подарил — кто-то забрал.
CREATE TABLE IF NOT EXISTS gift_tokens (
    token      TEXT PRIMARY KEY,
    kind       TEXT NOT NULL,
    created_by INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT '',
    claimed_by INTEGER
);

-- ⚔️ Дуэли по ссылке (без группы): вызывающий шлёт t.me-ссылку, соперник жмёт
-- и попадает в личку к боту. Живут отдельно от battles, т.к. чата у них нет —
-- итог бот пишет обоим в личку.
CREATE TABLE IF NOT EXISTS duel_links (
    code            TEXT PRIMARY KEY,
    challenger_id   INTEGER NOT NULL,
    challenger_name TEXT    NOT NULL DEFAULT '',
    challenger_score REAL   NOT NULL DEFAULT 0,
    status          TEXT    NOT NULL DEFAULT 'open',  -- open|accepted|done|expired
    opponent_id     INTEGER,
    opponent_name   TEXT    NOT NULL DEFAULT '',
    opponent_score  REAL    NOT NULL DEFAULT 0,
    winner_id       INTEGER,
    created_at      TEXT    NOT NULL DEFAULT '',
    expires_at      TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_duel_links_status ON duel_links(status, expires_at);

-- 💳 Обработанные платежи. Telegram доставляет successful_payment повторно, а
-- раньше каждый повтор начислял товар заново (двойные роллы, два подарка,
-- два артефакта за одну оплату). Ключ — nonce из payload.
CREATE TABLE IF NOT EXISTS payments_seen (
    nonce      TEXT PRIMARY KEY,
    payload    TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT ''
);

-- 📸 Дедуп в рамках ОДНОГО чата: перцептивный хэш + хэш байтов. Одна и та же
-- картинка разбирается один раз — пересылка/повтор не должны заново гонять
-- нейронку и плодить карточки. Байтов фото тут нет, только числа.
CREATE TABLE IF NOT EXISTS seen_photos (
    chat_id    INTEGER NOT NULL,
    phash      TEXT    NOT NULL,
    raw_hash   TEXT    NOT NULL DEFAULT '',
    score      REAL    NOT NULL DEFAULT 0,
    tier       TEXT    NOT NULL DEFAULT '',
    created_at TEXT    NOT NULL DEFAULT '',
    PRIMARY KEY (chat_id, phash)
);
CREATE INDEX IF NOT EXISTS idx_seen_raw ON seen_photos(chat_id, raw_hash);
CREATE INDEX IF NOT EXISTS idx_rolls_user_hash ON rolls(user_id, photo_hash);
CREATE INDEX IF NOT EXISTS idx_battles_pending ON battles(chat_id, opponent_id, status);
CREATE INDEX IF NOT EXISTS idx_arenas_chat ON arenas(chat_id, status);

CREATE TABLE IF NOT EXISTS streaks (
    user_id INTEGER PRIMARY KEY,
    day     TEXT    NOT NULL DEFAULT '',
    streak  INTEGER NOT NULL DEFAULT 0
);

-- Откуда пришёл человек: ?start=s_<src>. Без этого посевы не посчитать.
CREATE TABLE IF NOT EXISTS starts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL,
    src        TEXT    NOT NULL DEFAULT '',
    created_at TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_starts_src ON starts(src);

-- 🔗 Рефералы: кто кого привёл. Награда пригласившему — после ПЕРВОГО ролла друга.
CREATE TABLE IF NOT EXISTS referrals (
    invitee_id  INTEGER PRIMARY KEY,
    inviter_id  INTEGER NOT NULL,
    src         TEXT    NOT NULL DEFAULT '',
    created_at  TEXT    NOT NULL DEFAULT '',
    credited_at TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_referrals_inviter ON referrals(inviter_id, credited_at);

-- 📈 События воронки (старт, ролл, шеринг, пейволл, оплата) — для /stats.
CREATE TABLE IF NOT EXISTS events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id    INTEGER NOT NULL DEFAULT 0,
    name       TEXT    NOT NULL,
    meta       TEXT    NOT NULL DEFAULT '',
    created_at TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_events_name ON events(name, created_at);
CREATE INDEX IF NOT EXISTS idx_events_user ON events(user_id);

-- 🎁 Ежедневные бонусы за действия (например, сторис-карточка +1 ролл).
CREATE TABLE IF NOT EXISTS daily_bonus (
    user_id    INTEGER NOT NULL,
    kind       TEXT    NOT NULL,
    day        TEXT    NOT NULL,
    created_at TEXT    NOT NULL DEFAULT '',
    PRIMARY KEY (user_id, kind, day)
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _today() -> str:
    return date.today().isoformat()


async def init_db() -> None:
    global _db
    if _db is not None:
        return
    _db = await aiosqlite.connect(config.DB_PATH)
    _db.row_factory = aiosqlite.Row
    # WAL + busy_timeout: ??? ??? ?????? ? ?????? ? ????? ????? ????????? ????
    # ????? ("database is locked") ??? ????????? ???? ? ?????????? ?????.
    await _db.execute("PRAGMA journal_mode=WAL")
    await _db.execute("PRAGMA synchronous=NORMAL")
    await _db.execute("PRAGMA busy_timeout=5000")
    await _db.executescript(SCHEMA)
    # Мягкая миграция: добавляем колонки, если база создана старой версией.
    for col, ddl in (
        ("bonus_rolls", "INTEGER NOT NULL DEFAULT 0"),
        ("crit_tokens", "INTEGER NOT NULL DEFAULT 0"),
        ("lang", "TEXT NOT NULL DEFAULT ''"),
    ):
        try:
            await _db.execute(f"ALTER TABLE users ADD COLUMN {col} {ddl}")
        except Exception:  # noqa: BLE001 — колонка уже есть
            pass
    try:
        await _db.execute("ALTER TABLE rolls ADD COLUMN chat_id INTEGER NOT NULL DEFAULT 0")
    except Exception:  # noqa: BLE001 — колонка уже есть
        pass
    try:
        await _db.execute("CREATE INDEX IF NOT EXISTS idx_rolls_chat ON rolls(chat_id, score DESC)")
    except Exception:  # noqa: BLE001
        pass
    await _db.commit()


async def close_db() -> None:
    global _db
    if _db is not None:
        await _db.close()
        _db = None


# ---------------------------------------------------------------- users


async def _refresh_daily(user_id: int) -> None:
    """Сброс дневных счётчиков, если наступил новый день."""
    assert _db is not None
    today = _today()
    await _db.execute(
        "UPDATE users SET rolls_left=?, rolls_day=? WHERE id=? AND rolls_day!=?",
        (config.FREE_ROLLS_PER_DAY, today, user_id, today),
    )
    await _db.execute(
        "UPDATE users SET invites_today=0, invites_day=? WHERE id=? AND invites_day!=?",
        (today, user_id, today),
    )
    await _db.commit()


async def get_or_create_user(
    user_id: int, first_name: str = "", username: str = ""
) -> dict:
    assert _db is not None
    today = _today()
    # INSERT OR IGNORE ?????? SELECT-?????-INSERT: ??? ????????????? ??????? ??
    # ?????? ????? ?????? ? IntegrityError, ? ??????? ?? ??????? ?????? ??????.
    await _db.execute(
        "INSERT OR IGNORE INTO users (id, first_name, username, rolls_left, rolls_day,"
        " rolls_total, crits, invites_today, invites_day, best_score, created_at)"
        " VALUES (?,?,?,?,?,0,0,0,?,0,?)",
        (user_id, first_name, username, config.FREE_ROLLS_PER_DAY, today, today, _now()),
    )
    if first_name or username:
        await _db.execute(
            "UPDATE users SET first_name=COALESCE(NULLIF(?,''), first_name),"
            " username=COALESCE(NULLIF(?,''), username) WHERE id=?",
            (first_name, username, user_id),
        )
    await _db.commit()

    await _refresh_daily(user_id)
    cur = await _db.execute("SELECT * FROM users WHERE id=?", (user_id,))
    return dict(await cur.fetchone())


async def get_user_lang(user_id: int) -> str:
    """Сохранённый язык интерфейса ('' если ещё не выбран)."""
    assert _db is not None
    cur = await _db.execute("SELECT lang FROM users WHERE id=?", (int(user_id),))
    row = await cur.fetchone()
    return str(row["lang"] or "") if row else ""


async def set_user_lang(user_id: int, lang: str) -> None:
    """Сохраняет язык интерфейса пользователя."""
    assert _db is not None
    await get_or_create_user(int(user_id))
    await _db.execute(
        "UPDATE users SET lang=? WHERE id=?", (str(lang or "")[:8], int(user_id))
    )
    await _db.commit()


async def has_roll(user_id: int) -> bool:
    """Есть ли уже запись юзера в БД (нужно, чтобы не засчитать реферал старожилу)."""
    user = await get_or_create_user(user_id)
    return (int(user.get("rolls_left") or 0) + int(user.get("bonus_rolls") or 0)) > 0


async def spend_roll(user_id: int) -> bool:
    """Списывает один ролл. Сначала бесплатные, потом купленные. False — если нет."""
    assert _db is not None
    await _refresh_daily(user_id)
    cur = await _db.execute(
        "UPDATE users SET rolls_left=rolls_left-1 WHERE id=? AND rolls_left>0",
        (user_id,),
    )
    if cur.rowcount > 0:
        await _db.commit()
        return True
    cur = await _db.execute(
        "UPDATE users SET bonus_rolls=bonus_rolls-1 WHERE id=? AND bonus_rolls>0",
        (user_id,),
    )
    await _db.commit()
    return cur.rowcount > 0


async def add_purchase(user_id: int, rolls: int = 0, crit: int = 0) -> None:
    """Начисляет купленное за Stars (постоянные роллы и крит-токены)."""
    assert _db is not None
    await _db.execute(
        "UPDATE users SET bonus_rolls=bonus_rolls+?, crit_tokens=crit_tokens+? WHERE id=?",
        (rolls, crit, user_id),
    )
    await _db.commit()


async def use_crit_token(user_id: int) -> bool:
    """Тратит крит-токен (гарант Mythic). False — если токенов нет."""
    assert _db is not None
    cur = await _db.execute(
        "UPDATE users SET crit_tokens=crit_tokens-1 WHERE id=? AND crit_tokens>0",
        (user_id,),
    )
    await _db.commit()
    return cur.rowcount > 0


async def grant_invite_roll(user_id: int) -> bool:
    """+1 ролл за приглашённого друга (в пределах дневного капа)."""
    assert _db is not None
    await _refresh_daily(user_id)
    user = await get_or_create_user(user_id)
    if user["invites_today"] >= config.INVITE_ROLLS_CAP:
        return False
    await _db.execute(
        "UPDATE users SET rolls_left=rolls_left+1, invites_today=invites_today+1 WHERE id=?",
        (user_id,),
    )
    await _db.commit()
    return True


async def user_exists(user_id: int) -> bool:
    """Есть ли у юзера хотя бы один ролл (бесплатный или бонусный)."""
    assert _db is not None
    cur = await _db.execute("SELECT 1 FROM users WHERE id=?", (int(user_id),))
    return await cur.fetchone() is not None


async def register_referral(
    invitee_id: int,
    inviter_id: int,
    first_name: str = "",
    username: str = "",
    src: str = "",
) -> str:
    """Регистрирует реферал при первом /start приглашённого.

    Возвращает:
      "ok"         — реферал записан, приглашённому начислен +1 ролл;
      "existing"   — юзер уже был в боте (реферал не засчитываем);
      "bad"        — некорректная пара id;
      "no_inviter" — пригласившего нет в БД;
      "duplicate"  — этот юзер уже привязан к кому-то.
    """
    assert _db is not None
    invitee_id, inviter_id = int(invitee_id), int(inviter_id)
    if invitee_id <= 0 or inviter_id <= 0 or invitee_id == inviter_id:
        return "bad"
    cur = await _db.execute("SELECT 1 FROM users WHERE id=?", (invitee_id,))
    if await cur.fetchone() is not None:
        return "existing"
    cur = await _db.execute("SELECT 1 FROM users WHERE id=?", (inviter_id,))
    if await cur.fetchone() is None:
        return "no_inviter"
    today = _today()
    await _db.execute(
        "INSERT OR IGNORE INTO users (id, first_name, username, rolls_left, rolls_day,"
        " rolls_total, crits, invites_today, invites_day, best_score, created_at)"
        " VALUES (?,?,?,?,?,0,0,0,?,0,?)",
        (
            invitee_id,
            first_name or "",
            username or "",
            config.FREE_ROLLS_PER_DAY,
            today,
            today,
            _now(),
        ),
    )
    cur = await _db.execute(
        "INSERT OR IGNORE INTO referrals (invitee_id, inviter_id, src, created_at, credited_at)"
        " VALUES (?,?,?,?,'')",
        (invitee_id, inviter_id, (src or "")[:32], _now()),
    )
    if cur.rowcount <= 0:
        await _db.commit()
        return "duplicate"
    # Приглашённому — бонусный ролл сразу (сверх дневных бесплатных).
    await _db.execute(
        "UPDATE users SET bonus_rolls=bonus_rolls+1 WHERE id=?", (invitee_id,)
    )
    await _db.commit()
    return "ok"


async def award_referral_on_roll(invitee_id: int) -> tuple[int | None, bool]:
    """Первый ролл приглашённого → +1 ролл пригласившему (в пределах дневного капа).

    Возвращает (inviter_id | None, granted). Если дневной кап пригласившего
    исчерпан — запись остаётся неоплаченной и попробуется на следующем ролле.
    """
    assert _db is not None
    cur = await _db.execute(
        "SELECT inviter_id FROM referrals WHERE invitee_id=? AND credited_at=''",
        (int(invitee_id),),
    )
    row = await cur.fetchone()
    if row is None:
        return None, False
    inviter_id = int(row["inviter_id"])
    granted = await grant_invite_roll(inviter_id)
    if granted:
        await _db.execute(
            "UPDATE referrals SET credited_at=? WHERE invitee_id=? AND credited_at=''",
            (_now(), int(invitee_id)),
        )
        await _db.commit()
    return inviter_id, granted


async def log_event(user_id: int, name: str, meta: str = "") -> None:
    """Пишет событие воронки. Ошибки аналитики не должны ломать основной флоу."""
    assert _db is not None
    await _db.execute(
        "INSERT INTO events (user_id, name, meta, created_at) VALUES (?,?,?,?)",
        (int(user_id or 0), str(name)[:64], str(meta or "")[:500], _now()),
    )
    await _db.commit()


_EVENT_NAMES = (
    "start",
    "ref_start",
    "ref_award",
    "ref_award_capped",
    "roll",
    "story_card",
    "story_bonus",
    "paywall_view",
    "invoice_sent",
    "paid",
)


async def _event_counts(since: str | None = None) -> dict[str, int]:
    assert _db is not None
    out: dict[str, int] = {n: 0 for n in _EVENT_NAMES}
    for n in _EVENT_NAMES:
        if since:
            cur = await _db.execute(
                "SELECT COUNT(*) AS c FROM events WHERE name=? AND created_at>=?",
                (n, since),
            )
        else:
            cur = await _db.execute(
                "SELECT COUNT(*) AS c FROM events WHERE name=?", (n,)
            )
        row = await cur.fetchone()
        out[n] = int(row["c"]) if row else 0
    return out


async def growth_stats() -> dict:
    """Сводка воронки за сегодня (UTC) и за всё время — для /stats."""
    assert _db is not None
    day_start = datetime.now(timezone.utc).replace(
        hour=0, minute=0, second=0, microsecond=0
    ).isoformat(timespec="seconds")

    async def _block(since: str | None) -> dict:
        out: dict = {}
        if since:
            cur = await _db.execute(
                "SELECT COUNT(*) AS c FROM users WHERE created_at>=?", (since,)
            )
        else:
            cur = await _db.execute("SELECT COUNT(*) AS c FROM users")
        out["new_users"] = int((await cur.fetchone())["c"])
        if since:
            cur = await _db.execute(
                "SELECT COUNT(*) AS c FROM rolls WHERE created_at>=?", (since,)
            )
        else:
            cur = await _db.execute("SELECT COUNT(*) AS c FROM rolls")
        out["rolls"] = int((await cur.fetchone())["c"])
        if since:
            cur = await _db.execute(
                "SELECT COUNT(DISTINCT user_id) AS c FROM rolls WHERE created_at>=?",
                (since,),
            )
            cur_st = await _db.execute(
                "SELECT COUNT(*) AS c FROM starts WHERE created_at>=?", (since,)
            )
        else:
            cur = await _db.execute("SELECT COUNT(DISTINCT user_id) AS c FROM rolls")
            cur_st = await _db.execute("SELECT COUNT(*) AS c FROM starts")
        out["active_users"] = int((await cur.fetchone())["c"])
        out["starts"] = int((await cur_st.fetchone())["c"])
        out.update(await _event_counts(since))

        q = "SELECT user_id, meta FROM events WHERE name='paid'"
        qp: tuple = ()
        if since:
            q += " AND created_at>=?"
            qp = (since,)
        cur2 = await _db.execute(q, qp)
        stars = 0
        payers: set[int] = set()
        for r in await cur2.fetchall():
            try:
                meta = json.loads(r["meta"] or "{}")
                stars += int(meta.get("stars") or 0)
            except Exception:  # noqa: BLE001 — битый meta не должен ломать /stats
                pass
            payers.add(int(r["user_id"]))
        out["stars"] = stars
        out["payers"] = len(payers)
        return out

    today = await _block(day_start)
    total = await _block(None)
    return {"today": today, "all": total}


async def add_roll(user_id: int, result: dict, chat_id: int = 0) -> int:
    assert _db is not None
    cur = await _db.execute(
        "INSERT INTO rolls (user_id, chat_id, score, tier, crit, failed, stats_json, roast,"
        " photo_hash, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            user_id,
            int(chat_id or 0),
            result["score"],
            result["tier"],
            int(bool(result["crit"])),
            int(bool(result["failed"])),
            json.dumps(result["stats"]),
            result["roast"],
            result["photo_hash"],
            _now(),
        ),
    )
    roll_id = cur.lastrowid
    await _db.execute(
        "UPDATE users SET rolls_total=rolls_total+1, crits=crits+? WHERE id=?",
        (int(bool(result["crit"])), user_id),
    )
    await _db.execute(
        "UPDATE users SET best_score=? WHERE id=? AND ? > best_score",
        (result["score"], user_id, result["score"]),
    )
    await _db.commit()
    return int(roll_id)


async def get_best_roll(user_id: int) -> dict | None:
    assert _db is not None
    cur = await _db.execute(
        "SELECT * FROM rolls WHERE user_id=? ORDER BY score DESC LIMIT 1", (user_id,)
    )
    row = await cur.fetchone()
    return _roll_row(row) if row else None


async def photo_roll_state(user_id: int, photo_hash: str) -> tuple[int, float | None]:
    """Сколько раз это фото уже роллили и какой балл был последним.

    Нужно платному рероллу: номер спина задаёт детерминированный новый балл, а
    «было X» в сообщении — ровно то, что человек видел в прошлый раз.
    """
    assert _db is not None
    cur = await _db.execute(
        "SELECT (SELECT COUNT(*) FROM rolls WHERE user_id=? AND photo_hash=?) AS n,"
        " (SELECT score FROM rolls WHERE user_id=? AND photo_hash=?"
        "  ORDER BY id DESC LIMIT 1) AS last_score",
        (user_id, photo_hash, user_id, photo_hash),
    )
    row = await cur.fetchone()
    if not row:
        return 0, None
    return int(row["n"]), row["last_score"]


async def claim_battle(battle_id: int, winner_id: int | None) -> bool:
    """Атомарно закрывает бой. False — его уже закрыли (двойное фото/двойной тап).

    Без условия `status='pending'` два одновременных фото с двух телефонов давали
    два разных вердикта на один бой.
    """
    assert _db is not None
    cur = await _db.execute(
        "UPDATE battles SET status='done', winner_id=? WHERE id=? AND status='pending'",
        (winner_id, battle_id),
    )
    await _db.commit()
    return cur.rowcount > 0


async def claim_photo(
    chat_id: int, phash: str, raw_hash: str, score: float, tier: str
) -> dict | None:
    """«Занимает» картинку в чате. None — мы первые, иначе отдаёт прежнюю запись.

    Проверяем два признака: перцептивный хэш (та же картинка после пережатия и
    ресайза) и sha256 байтов (буквально тот же файл). Атомарно: при гонке двух
    одновременных отправок разбор начнёт ровно один обработчик.
    """
    assert _db is not None
    cur = await _db.execute(
        "SELECT * FROM seen_photos WHERE chat_id=? AND (phash=? OR raw_hash=?) LIMIT 1",
        (chat_id, phash, raw_hash or phash),
    )
    row = await cur.fetchone()
    if row:
        return dict(row)
    cur = await _db.execute(
        "INSERT OR IGNORE INTO seen_photos (chat_id, phash, raw_hash, score, tier, created_at)"
        " VALUES (?,?,?,?,?,?)",
        (chat_id, phash, raw_hash, score, tier, _now()),
    )
    await _db.commit()
    if cur.rowcount:
        return None
    cur = await _db.execute(
        "SELECT * FROM seen_photos WHERE chat_id=? AND phash=?", (chat_id, phash)
    )
    row = await cur.fetchone()
    return dict(row) if row else {"phash": phash, "score": score, "tier": tier}


async def forget_photo(chat_id: int, phash: str) -> None:
    """Снимает отметку, если разбор упал и карточку человек так и не увидел."""
    assert _db is not None
    await _db.execute(
        "DELETE FROM seen_photos WHERE chat_id=? AND phash=?", (chat_id, phash)
    )
    await _db.commit()


async def set_seen_score(chat_id: int, phash: str, score: float, tier: str) -> None:
    """Обновляет балл/тир в дедупе (например, после применения крит-токена)."""
    assert _db is not None
    await _db.execute(
        "UPDATE seen_photos SET score=?, tier=? WHERE chat_id=? AND phash=?",
        (score, tier, chat_id, phash),
    )
    await _db.commit()


async def claim_payment(payload: str) -> bool:
    """True — платёж видим впервые. False — это повторная доставка того же платежа.

    Bot API прямо предупреждает, что `successful_payment` может прийти несколько
    раз. Без этой отметки человек получал товар за каждый повтор: двойные роллы,
    два подарка, два артефакта с одной оплаты.
    """
    assert _db is not None
    parts = (payload or "").split(":")
    nonce = parts[-1] if len(parts) >= 4 else (payload or "")[:64]
    if not nonce:
        return True
    cur = await _db.execute(
        "INSERT OR IGNORE INTO payments_seen (nonce, payload, created_at) VALUES (?,?,?)",
        (nonce, (payload or "")[:200], _now()),
    )
    await _db.commit()
    return cur.rowcount > 0


async def get_history(user_id: int, limit: int = 10) -> list[dict]:
    assert _db is not None
    cur = await _db.execute(
        "SELECT * FROM rolls WHERE user_id=? ORDER BY id DESC LIMIT ?", (user_id, limit)
    )
    return [_roll_row(r) for r in await cur.fetchall()]


async def bump_streak(user_id: int) -> int:
    """Стрик по дням: вчера было N → N+1, сегодня уже считали → N, иначе 1.

    Зачем: «пересдача завтра» разрывала цикл — человек уходил и не возвращался.
    Стрик, наоборот, даёт причину прийти завтра и не потерять серию.
    """
    assert _db is not None
    today = _today()
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    cur = await _db.execute("SELECT day, streak FROM streaks WHERE user_id=?", (user_id,))
    row = await cur.fetchone()
    if row is None:
        streak = 1
    elif row["day"] == today:
        return int(row["streak"])
    elif row["day"] == yesterday:
        streak = int(row["streak"]) + 1
    else:
        streak = 1
    await _db.execute(
        "INSERT INTO streaks (user_id, day, streak) VALUES (?,?,?)"
        " ON CONFLICT(user_id) DO UPDATE SET day=excluded.day, streak=excluded.streak",
        (user_id, today, streak),
    )
    await _db.commit()
    return streak


async def get_streak(user_id: int) -> int:
    assert _db is not None
    cur = await _db.execute("SELECT streak FROM streaks WHERE user_id=?", (user_id,))
    row = await cur.fetchone()
    return int(row["streak"]) if row else 0


async def last_roll(user_id: int) -> dict | None:
    """Последний ролл юзера — из него собирается карточка для сторис."""
    assert _db is not None
    cur = await _db.execute(
        "SELECT * FROM rolls WHERE user_id=? ORDER BY id DESC LIMIT 1", (user_id,)
    )
    row = await cur.fetchone()
    return _roll_row(row) if row else None


async def add_start(user_id: int, src: str) -> None:
    """Записывает источник первого входа (?start=s_<src>). Дубли не страшны."""
    assert _db is not None
    await _db.execute(
        "INSERT INTO starts (user_id, src, created_at) VALUES (?,?,?)",
        (user_id, (src or "direct")[:32], _now()),
    )
    await _db.commit()


async def start_counts(limit: int = 30) -> list[dict]:
    """Сколько РАЗНЫХ людей пришло с каждого источника."""
    assert _db is not None
    cur = await _db.execute(
        "SELECT src, COUNT(DISTINCT user_id) AS users, COUNT(*) AS starts"
        " FROM starts GROUP BY src ORDER BY users DESC LIMIT ?",
        (limit,),
    )
    return [dict(r) for r in await cur.fetchall()]


async def source_funnel(limit: int = 30) -> list[dict]:
    """Воронка по меткам ?start=s_<src>: пришли → сделали ролл → оплатили → ⭐."""
    assert _db is not None
    cur = await _db.execute(
        "SELECT src, COUNT(DISTINCT user_id) AS users, COUNT(*) AS starts"
        " FROM starts GROUP BY src"
    )
    rows = [dict(r) for r in await cur.fetchall()]
    if not rows:
        return []
    cur = await _db.execute("SELECT src, user_id FROM starts GROUP BY src, user_id")
    src_users: dict[str, set[int]] = {}
    for r in await cur.fetchall():
        src_users.setdefault(str(r["src"]), set()).add(int(r["user_id"]))
    cur = await _db.execute("SELECT DISTINCT user_id FROM rolls")
    rolled = {int(r["user_id"]) for r in await cur.fetchall()}
    cur = await _db.execute("SELECT user_id, meta FROM events WHERE name='paid'")
    payers: dict[int, int] = {}
    stars: dict[int, int] = {}
    for r in await cur.fetchall():
        uid = int(r["user_id"])
        payers[uid] = payers.get(uid, 0) + 1
        try:
            meta = json.loads(r["meta"] or "{}")
            stars[uid] = stars.get(uid, 0) + int(meta.get("stars") or 0)
        except Exception:  # noqa: BLE001
            pass
    out = []
    for row in rows:
        src = str(row["src"])
        us = src_users.get(src, set())
        out.append(
            {
                "src": src,
                "users": int(row["users"]),
                "starts": int(row["starts"]),
                "rolled": len(us & rolled),
                "payers": len(us & set(payers)),
                "stars": sum(stars.get(u, 0) for u in us),
            }
        )
    out.sort(key=lambda x: (x["users"], x["rolled"], x["payers"]), reverse=True)
    return out[:limit]


async def grant_daily_bonus(user_id: int, kind: str = "story") -> bool:
    """+1 бонусный ролл раз в день за действие (например, сторис-карточку)."""
    assert _db is not None
    await get_or_create_user(user_id)
    today = _today()
    cur = await _db.execute(
        "INSERT OR IGNORE INTO daily_bonus (user_id, kind, day, created_at) VALUES (?,?,?,?)",
        (int(user_id), str(kind)[:32], today, _now()),
    )
    if cur.rowcount <= 0:
        await _db.commit()
        return False
    await _db.execute(
        "UPDATE users SET bonus_rolls=bonus_rolls+1 WHERE id=?", (int(user_id),)
    )
    await _db.commit()
    return True


async def chat_top(chat_id: int, days: int = 7, limit: int = 5) -> list[dict]:
    """Топ участников чата по лучшему МОГ-роллу (за days дней; days=0 — всё время)."""
    assert _db is not None
    where = "r.chat_id=?"
    params: list = [int(chat_id)]
    if days and int(days) > 0:
        since = (
            datetime.now(timezone.utc) - timedelta(days=int(days))
        ).isoformat(timespec="seconds")
        where += " AND r.created_at>=?"
        params.append(since)
    params.append(int(limit))
    cur = await _db.execute(
        "SELECT r.user_id AS user_id, MAX(r.score) AS best, COUNT(*) AS rolls,"
        " COALESCE(NULLIF(u.username,''), NULLIF(u.first_name,''), 'Игрок') AS name,"
        " u.username AS username"
        " FROM rolls r LEFT JOIN users u ON u.id = r.user_id"
        f" WHERE {where} GROUP BY r.user_id ORDER BY best DESC, rolls DESC LIMIT ?",
        tuple(params),
    )
    out: list[dict] = []
    for r in await cur.fetchall():
        row = dict(r)
        row["user_id"] = int(row["user_id"])
        row["best"] = float(row["best"] or 0)
        row["rolls"] = int(row["rolls"] or 0)
        out.append(row)
    return out


async def forget_user(user_id: int) -> dict[str, int]:
    """«Забудь меня»: удаляет профиль, согласие, роллы, события и связанные записи.

    Фото на диске и в БД не хранятся (только хеши/ID), поэтому стираем всё, что
    может связать данные с человеком: users, consents, rolls, events, платежи,
    рефералы, подарки, бои/дуэли, хеши фото в личке.
    """
    assert _db is not None
    out: dict[str, int] = {}

    async def _del(name: str, sql: str, params: tuple) -> None:
        try:
            cur = await _db.execute(sql, params)
            out[name] = max(0, cur.rowcount)
        except Exception:  # noqa: BLE001 — таблицы может не быть в старой базе
            out[name] = 0

    await _del("rolls", "DELETE FROM rolls WHERE user_id=?", (user_id,))
    await _del("streaks", "DELETE FROM streaks WHERE user_id=?", (user_id,))
    await _del("consents", "DELETE FROM consents WHERE user_id=?", (user_id,))
    await _del("credits", "DELETE FROM credits WHERE user_id=?", (user_id,))
    await _del("starts", "DELETE FROM starts WHERE user_id=?", (user_id,))
    await _del("events", "DELETE FROM events WHERE user_id=?", (user_id,))
    await _del("referrals",
               "DELETE FROM referrals WHERE invitee_id=? OR inviter_id=?",
               (user_id, user_id))
    await _del("artifact_free", "DELETE FROM artifact_free WHERE user_id=?", (user_id,))
    await _del("seen_photos", "DELETE FROM seen_photos WHERE chat_id=?", (user_id,))
    await _del("daily_bonus", "DELETE FROM daily_bonus WHERE user_id=?", (user_id,))
    await _del("arena_players", "DELETE FROM arena_players WHERE user_id=?", (user_id,))
    await _del("arenas", "DELETE FROM arenas WHERE host_id=?", (user_id,))
    await _del("battle_artifacts",
               "DELETE FROM battle_artifacts WHERE user_id=? OR battle_id IN"
               " (SELECT id FROM battles WHERE challenger_id=? OR opponent_id=?)",
               (user_id, user_id, user_id))
    await _del("battles",
               "DELETE FROM battles WHERE challenger_id=? OR opponent_id=?",
               (user_id, user_id))
    await _del("duel_links",
               "DELETE FROM duel_links WHERE challenger_id=? OR opponent_id=?",
               (user_id, user_id))
    await _del("gift_tokens",
               "DELETE FROM gift_tokens WHERE created_by=? OR claimed_by=?",
               (user_id, user_id))
    await _del("payments_seen",
               "DELETE FROM payments_seen WHERE payload LIKE ?",
               (f"%:{user_id}:%",))
    await _del("users", "DELETE FROM users WHERE id=?", (user_id,))
    await _db.commit()
    return out


def _roll_row(row: aiosqlite.Row) -> dict:
    try:
        stats = json.loads(row["stats_json"])
    except (json.JSONDecodeError, TypeError):
        stats = {}
    return {
        "id": row["id"],
        "score": row["score"],
        "tier": row["tier"],
        "crit": bool(row["crit"]),
        "failed": bool(row["failed"]),
        "stats": stats,
        "roast": row["roast"],
        "created_at": row["created_at"],
    }


async def leaderboard(limit: int = 20) -> list[dict]:
    assert _db is not None
    cur = await _db.execute(
        "SELECT u.first_name, u.username, MAX(r.score) AS score, r.tier"
        " FROM rolls r JOIN users u ON u.id=r.user_id"
        " GROUP BY r.user_id ORDER BY score DESC LIMIT ?",
        (limit,),
    )
    rows = await cur.fetchall()
    out = []
    for i, row in enumerate(rows, start=1):
        name = row["first_name"] or row["username"] or f"id{row['first_name']}"
        out.append(
            {"rank": i, "name": name, "score": row["score"], "tier": row["tier"]}
        )
    return out


# ---------------------------------------------------------------- battles


async def create_battle(
    chat_id: int,
    challenger_id: int,
    challenger_name: str,
    challenger_score: float,
    opponent_id: int,
    opponent_name: str,
) -> int:
    assert _db is not None
    cur = await _db.execute(
        "INSERT INTO battles (chat_id, challenger_id, challenger_name, challenger_score,"
        " opponent_id, opponent_name, status, created_at) VALUES (?,?,?,?,?,?,'pending',?)",
        (
            chat_id,
            challenger_id,
            challenger_name,
            challenger_score,
            opponent_id,
            opponent_name,
            _now(),
        ),
    )
    await _db.commit()
    return int(cur.lastrowid)


async def get_battle(battle_id: int) -> dict | None:
    assert _db is not None
    cur = await _db.execute("SELECT * FROM battles WHERE id=?", (battle_id,))
    row = await cur.fetchone()
    return dict(row) if row else None


async def set_opponent_roll(battle_id: int, score: float) -> None:
    assert _db is not None
    await _db.execute(
        "UPDATE battles SET opponent_score=? WHERE id=?", (score, battle_id)
    )
    await _db.commit()


async def finish_battle(battle_id: int, winner_id: int | None) -> None:
    assert _db is not None
    await _db.execute(
        "UPDATE battles SET status='done', winner_id=? WHERE id=?", (winner_id, battle_id)
    )
    await _db.commit()


async def set_battle_opponent(
    battle_id: int, opponent_id: int, opponent_name: str
) -> bool:
    """Назначает оппонента открытому вызову. False — его уже забрал другой."""
    assert _db is not None
    cur = await _db.execute(
        "UPDATE battles SET opponent_id=?, opponent_name=?"
        " WHERE id=? AND opponent_id=0 AND status='pending'",
        (opponent_id, opponent_name, battle_id),
    )
    await _db.commit()
    return cur.rowcount > 0


async def find_pending_battle(chat_id: int, opponent_id: int) -> dict | None:
    """Свежий незакрытый батл в этом чате, где юзер — оппонент (ждёт его фото)."""
    assert _db is not None
    cur = await _db.execute(
        "SELECT * FROM battles WHERE chat_id=? AND opponent_id=? AND status='pending'"
        " ORDER BY id DESC LIMIT 1",
        (chat_id, opponent_id),
    )
    row = await cur.fetchone()
    return dict(row) if row else None


async def list_open_battles(chat_id: int, exclude_id: int = 0) -> list[dict]:
    """Открытые вызовы в чате (никто ещё не принял), кроме вызовов самого юзера.

    Нужно, чтобы фото в чате могло закрыть открытый вызов без нажатия кнопки:
    «просто кинь фото» должно работать буквально, а не только на словах.
    """
    assert _db is not None
    cur = await _db.execute(
        "SELECT * FROM battles WHERE chat_id=? AND opponent_id=0 AND status='pending'"
        " AND challenger_id<>? ORDER BY id DESC",
        (chat_id, exclude_id),
    )
    rows = await cur.fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------- arena


async def create_arena(
    chat_id: int, host_id: int, host_name: str, max_players: int
) -> int:
    assert _db is not None
    cur = await _db.execute(
        "INSERT INTO arenas (chat_id, host_id, host_name, max_players, status, created_at)"
        " VALUES (?,?,?,?,'lobby',?)",
        (chat_id, host_id, host_name, max_players, _now()),
    )
    await _db.commit()
    return int(cur.lastrowid)


async def get_arena(arena_id: int) -> dict | None:
    assert _db is not None
    cur = await _db.execute("SELECT * FROM arenas WHERE id=?", (arena_id,))
    row = await cur.fetchone()
    return dict(row) if row else None


async def get_active_arena(chat_id: int) -> dict | None:
    """Свежайшее лобби в чате (status='lobby'), если есть."""
    assert _db is not None
    cur = await _db.execute(
        "SELECT * FROM arenas WHERE chat_id=? AND status='lobby' ORDER BY id DESC LIMIT 1",
        (chat_id,),
    )
    row = await cur.fetchone()
    return dict(row) if row else None


async def claim_arena_start(arena_id: int) -> bool:
    """True -- ?? ??????, ??? ????????? ?????. False -- ????? ??? ????????????.

    ??? ????? ??????? ? ?????????? ??? 8-? ?????? ??????????? ???????????? ?
    ??????????? ??? ????? ?? ???? ?????.
    """
    assert _db is not None
    cur = await _db.execute(
        "UPDATE arenas SET status='done' WHERE id=? AND status='lobby'", (arena_id,)
    )
    await _db.commit()
    return cur.rowcount > 0


async def set_arena_status(arena_id: int, status: str) -> None:
    assert _db is not None
    await _db.execute("UPDATE arenas SET status=? WHERE id=?", (status, arena_id))
    await _db.commit()


async def add_arena_player(
    arena_id: int, user_id: int, name: str, score: float, tier: str
) -> bool:
    """True — добавили; False — уже был в игре (UNIQUE)."""
    assert _db is not None
    try:
        await _db.execute(
            "INSERT INTO arena_players (arena_id, user_id, name, score, tier, joined_at)"
            " VALUES (?,?,?,?,?,?)",
            (arena_id, user_id, name, score, tier, _now()),
        )
        await _db.commit()
        return True
    except Exception:  # noqa: BLE001 — UNIQUE(arena_id,user_id): уже в списке
        return False


async def update_arena_player_score(
    arena_id: int, user_id: int, score: float, tier: str
) -> bool:
    """Обновляет снапшот балла в арене (кинул новое фото — пересчитали)."""
    assert _db is not None
    cur = await _db.execute(
        "UPDATE arena_players SET score=?, tier=? WHERE arena_id=? AND user_id=?",
        (score, tier, arena_id, user_id),
    )
    await _db.commit()
    return cur.rowcount > 0


async def remove_arena_player(arena_id: int, user_id: int) -> bool:
    assert _db is not None
    cur = await _db.execute(
        "DELETE FROM arena_players WHERE arena_id=? AND user_id=?", (arena_id, user_id)
    )
    await _db.commit()
    return cur.rowcount > 0


async def arena_players(arena_id: int) -> list[dict]:
    assert _db is not None
    cur = await _db.execute(
        "SELECT * FROM arena_players WHERE arena_id=? ORDER BY score DESC", (arena_id,)
    )
    return [dict(r) for r in await cur.fetchall()]


async def arena_count(arena_id: int) -> int:
    assert _db is not None
    cur = await _db.execute(
        "SELECT COUNT(*) AS n FROM arena_players WHERE arena_id=?", (arena_id,)
    )
    row = await cur.fetchone()
    return int(row["n"]) if row else 0


# ---------------------------------------------------------------- артефакты (баттлы)


async def add_battle_artifact(
    battle_id: int, user_id: int, item: str, paid: bool = False
) -> int:
    """Прикрепляет артефакт к баттлу за конкретного игрока (моментально)."""
    assert _db is not None
    cur = await _db.execute(
        "INSERT INTO battle_artifacts (battle_id, user_id, item, paid, created_at)"
        " VALUES (?,?,?,?,?)",
        (battle_id, user_id, item, int(bool(paid)), _now()),
    )
    await _db.commit()
    return int(cur.lastrowid)


async def battle_artifacts(battle_id: int, user_id: int) -> list[str]:
    """Список ключей артефактов игрока в баттле (в порядке покупки)."""
    assert _db is not None
    cur = await _db.execute(
        "SELECT item FROM battle_artifacts WHERE battle_id=? AND user_id=? ORDER BY id",
        (battle_id, user_id),
    )
    return [r["item"] for r in await cur.fetchall()]


async def claim_free_artifact(user_id: int) -> bool:
    """True — если бесплатный артефакт сегодня ещё не брали (и теперь заняли)."""
    assert _db is not None
    try:
        await _db.execute(
            "INSERT INTO artifact_free (user_id, day) VALUES (?,?)", (user_id, _today())
        )
        await _db.commit()
        return True
    except Exception:  # noqa: BLE001 — UNIQUE(user_id, day): уже брали сегодня
        return False


# ---------------------------------------------------------------- согласия (ПДн)


async def get_consent(user_id: int) -> dict | None:
    """Текущая зафиксированная версия согласия юзера (или None)."""
    assert _db is not None
    cur = await _db.execute("SELECT * FROM consents WHERE user_id=?", (user_id,))
    row = await cur.fetchone()
    return dict(row) if row else None


async def record_consent(user_id: int, version: str) -> str:
    """Фиксирует согласие юзера на версию политики. Возвращает ISO-таймстамп."""
    assert _db is not None
    ts = _now()
    await _db.execute(
        "INSERT INTO consents (user_id, version, created_at) VALUES (?,?,?)"
        " ON CONFLICT(user_id) DO UPDATE SET version=excluded.version,"
        " created_at=excluded.created_at",
        (user_id, version, ts),
    )
    await _db.commit()
    return ts


# ---------------------------------------------------------------- кредиты/подарки


async def add_credit(user_id: int, kind: str, n: int = 1) -> int:
    """Начисляет кредит (реролл/студия). Возвращает новый остаток."""
    assert _db is not None
    await _db.execute(
        "INSERT INTO credits (user_id, kind, qty) VALUES (?,?,?)"
        " ON CONFLICT(user_id, kind) DO UPDATE SET qty = qty + excluded.qty",
        (user_id, kind, int(n)),
    )
    await _db.commit()
    cur = await _db.execute(
        "SELECT qty FROM credits WHERE user_id=? AND kind=?", (user_id, kind)
    )
    row = await cur.fetchone()
    return int(row["qty"]) if row else 0


async def get_credits(user_id: int) -> dict[str, int]:
    """Все ненулевые кредиты юзера: {kind: qty}."""
    assert _db is not None
    cur = await _db.execute("SELECT kind, qty FROM credits WHERE user_id=?", (user_id,))
    return {r["kind"]: int(r["qty"]) for r in await cur.fetchall() if int(r["qty"]) > 0}


async def spend_credit(user_id: int, kind: str) -> bool:
    """Списывает 1 кредит. True — если списание прошло (был остаток)."""
    assert _db is not None
    cur = await _db.execute(
        "UPDATE credits SET qty = qty - 1 WHERE user_id=? AND kind=? AND qty > 0",
        (user_id, kind),
    )
    await _db.commit()
    return cur.rowcount > 0


async def create_gift_token(kind: str, created_by: int) -> str:
    """Создаёт одноразовый подарочный токен. Возвращает token."""
    import secrets

    assert _db is not None
    token = secrets.token_urlsafe(9)
    await _db.execute(
        "INSERT INTO gift_tokens (token, kind, created_by, created_at) VALUES (?,?,?,?)",
        (token, kind, created_by, _now()),
    )
    await _db.commit()
    return token


async def claim_gift_token(token: str, user_id: int) -> tuple[bool, str, str]:
    """Атомарно забирает подарок. Возвращает (ok, kind, reason)."""
    assert _db is not None
    cur = await _db.execute(
        "SELECT kind, created_by, claimed_by FROM gift_tokens WHERE token=?", (token,)
    )
    row = await cur.fetchone()
    if not row:
        return False, "", "not_found"
    if row["claimed_by"] is not None:
        return False, row["kind"], "used"
    upd = await _db.execute(
        "UPDATE gift_tokens SET claimed_by=? WHERE token=? AND claimed_by IS NULL",
        (user_id, token),
    )
    await _db.commit()
    if upd.rowcount == 0:
        return False, row["kind"], "used"
    await add_credit(user_id, row["kind"], 1)
    return True, row["kind"], "ok"


# ------------------------------------------------- ????? ?? ?????? (duel_links)


async def create_duel_link(
    code: str, challenger_id: int, challenger_name: str, challenger_score: float, ttl_hours: int
) -> None:
    """??????? ????? ?? ??????. ???? ??????????? ??????????? ?? ?????? ??????."""
    assert _db is not None
    expires = (
        datetime.now(timezone.utc) + timedelta(hours=ttl_hours)
    ).isoformat(timespec="seconds")
    await _db.execute(
        "INSERT INTO duel_links (code, challenger_id, challenger_name, challenger_score,"
        " status, created_at, expires_at) VALUES (?,?,?,?,'open',?,?)",
        (code, challenger_id, challenger_name, challenger_score, _now(), expires),
    )
    await _db.commit()


async def get_duel_link(code: str) -> dict | None:
    assert _db is not None
    cur = await _db.execute("SELECT * FROM duel_links WHERE code=?", (code,))
    row = await cur.fetchone()
    return dict(row) if row else None


async def accept_duel_link(code: str, user_id: int, user_name: str) -> tuple[bool, str]:
    """???????? ????????? ?????. ?????????? (ok, reason)."""
    assert _db is not None
    cur = await _db.execute(
        "UPDATE duel_links SET status='accepted', opponent_id=?, opponent_name=?"
        " WHERE code=? AND status='open' AND opponent_id IS NULL",
        (user_id, user_name, code),
    )
    await _db.commit()
    return (cur.rowcount > 0), ("ok" if cur.rowcount > 0 else "closed")


async def resolve_duel_link(code: str, opponent_score: float, winner_id: int | None) -> None:
    assert _db is not None
    await _db.execute(
        "UPDATE duel_links SET status='done', opponent_score=?, winner_id=? WHERE code=?",
        (opponent_score, winner_id, code),
    )
    await _db.commit()


async def pending_duel_link_for(user_id: int) -> dict | None:
    """????????, ?? ?? ??????????? ????? ????? ????? ? ???? ??? ????."""
    assert _db is not None
    cur = await _db.execute(
        "SELECT * FROM duel_links WHERE opponent_id=? AND status='accepted'"
        " ORDER BY created_at DESC LIMIT 1",
        (user_id,),
    )
    row = await cur.fetchone()
    return dict(row) if row else None


async def expire_duel_links() -> list[dict]:
    """????? ???????????? ??????. ?????????? ?????????? ??? ???????????."""
    assert _db is not None
    now = _now()
    cur = await _db.execute(
        "SELECT * FROM duel_links WHERE status='open' AND expires_at<?", (now,)
    )
    rows = [dict(r) for r in await cur.fetchall()]
    if not rows:
        return []
    await _db.execute(
        "UPDATE duel_links SET status='expired' WHERE status='open' AND expires_at<?", (now,)
    )
    await _db.commit()
    return rows
