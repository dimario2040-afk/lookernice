"""Дуэли по ссылке: вызов без группы, бой в личке, итог обоим в личку.

Схема: вызывающий жмёт «⚔️ Сразиться» под карточкой → бот выдаёт ссылку
t.me/бот?start=duel_<код> → соперник жмёт, попадает в бота, принимает вызов,
кидает фото → бот считает баллы и пишет табло обоим.

Отличие от battles: там бой живёт в чате (duel решается по фото в том же чате),
здесь чата нет — всё происходит в личке с ботом, поэтому своя таблица.
"""
from __future__ import annotations

import secrets

from . import config
from . import i18n
from .textfmt import fmt
from . import db


def new_code() -> str:
    """Короткий URL-безопасный код вызова (8 симв. — 48 бит энтропии)."""
    return secrets.token_urlsafe(6)[:8]


async def create(user: dict, score: float) -> dict:
    """Создаёт вызов от user на его текущий балл. Возвращает строку duel_links."""
    code = new_code()
    await db.create_duel_link(
        code=code,
        challenger_id=user["id"],
        challenger_name=user["name"],
        challenger_score=score,
        ttl_hours=config.DUEL_LINK_TTL_HOURS,
    )
    assert await db.get_duel_link(code) is not None
    return await db.get_duel_link(code)  # type: ignore[return-value]


async def accept(code: str, user: dict) -> tuple[bool, str]:
    """Соперник принимает вызов. Возвращает (ok, reason)."""
    duel = await db.get_duel_link(code)
    if not duel:
        return False, "not_found"
    if duel["status"] == "expired":
        return False, "expired"
    if duel["status"] != "open":
        return False, "closed"
    if duel["challenger_id"] == user["id"]:
        return False, "self"
    return await db.accept_duel_link(code, user["id"], user["name"])


async def resolve_for(user_id: int, opponent_score: float) -> dict | None:
    """Если у юзера есть принятый вызов — считает бой и возвращает табло.

    Возвращает None, если боя нет (обычное фото в личке).
    """
    duel = await db.pending_duel_link_for(user_id)
    if not duel:
        return None

    cid = int(duel["challenger_id"])
    cs = float(duel["challenger_score"] or 0.0)
    os_ = float(opponent_score or 0.0)
    if cs > os_:
        winner = cid
    elif os_ > cs:
        winner = user_id
    else:
        winner = None
    await db.resolve_duel_link(duel["code"], os_, winner)
    return {
        "code": duel["code"],
        "challenger_id": cid,
        "challenger_name": duel["challenger_name"],
        "challenger_score": cs,
        "opponent_id": user_id,
        "opponent_name": duel["opponent_name"],
        "opponent_score": os_,
        "winner_id": winner,
    }


def _mention(user_id: int, name: str) -> str:
    import html as _html

    # Telegram allows '<' and '&' in names: unescaped they killed the whole
    # invite/result message ("can't parse entities") and nobody saw the duel.
    safe = _html.escape(name or "", quote=False)
    return f'<a href="tg://user?id={user_id}">{safe}</a>'


def invite_text(duel: dict, bot_username: str, lang: str = "ru") -> tuple[str, str]:
    """Текст приглашения для пересылки. Возвращает (текст, ссылка)."""
    link = f"https://t.me/{bot_username}?start=duel_{duel['code']}"
    hours = config.DUEL_LINK_TTL_HOURS
    text = (
        i18n.t(
            lang,
            "duel_invite_head",
            challenger=_mention(duel["challenger_id"], duel["challenger_name"]),
        )
        + "\n\n"
        + i18n.t(lang, "duel_his_mog", score=fmt(duel["challenger_score"]))
        + "\n\n"
        + i18n.t(lang, "duel_invite_body")
        + "\n\n"
        + f"{link}\n\n"
        + i18n.t(lang, "duel_invite_ttl", hours=hours)
    )
    return text, link


def accepted_text(duel: dict, lang: str = "ru") -> str:
    return (
        i18n.t(
            lang,
            "duel_accepted_head",
            challenger=_mention(duel["challenger_id"], duel["challenger_name"]),
        )
        + "\n"
        + i18n.t(lang, "duel_his_mog", score=fmt(duel["challenger_score"]))
        + "\n\n"
        + i18n.t(lang, "duel_accepted_body")
    )


def result_text(r: dict, lang: str = "ru") -> str:
    """Табло боя + поздравление победителя. Одинаково для обоих."""
    c = _mention(r["challenger_id"], r["challenger_name"])
    o = _mention(r["opponent_id"], r["opponent_name"])
    cs, os_ = r["challenger_score"], r["opponent_score"]
    if r["winner_id"] is None:
        verdict = i18n.t(lang, "duel_draw")
    elif r["winner_id"] == r["challenger_id"]:
        verdict = i18n.t(lang, "duel_win", name=c)
    else:
        verdict = i18n.t(lang, "duel_win", name=o)
    return (
        i18n.t(lang, "duel_result_title") + "\n"
        f"┌───────── ⚔️ ─────────┐\n"
        f"│  {fmt(cs)}  │  {fmt(os_)}  │\n"
        f"└────────────────────────┘\n"
        + i18n.t(lang, "duel_result_roles", c=c, o=o)
        + "\n\n"
        + verdict
        + "\n\n"
        + i18n.t(lang, "battle_note")
    )


def opponent_joined_text(duel: dict, lang: str = "ru") -> str:
    """Уведомление ВЫЗЫВАЮЩЕМУ, что соперник принял и ждёт фото."""
    return (
        i18n.t(
            lang,
            "duel_opponent_joined_head",
            opponent=_mention(duel["opponent_id"], duel["opponent_name"]),
        )
        + "\n\n"
        + i18n.t(
            lang,
            "duel_opponent_joined_body",
            score=fmt(duel["challenger_score"]),
        )
    )


def expired_text(duel: dict, lang: str = "ru") -> str:
    """Уведомление ВЫЗЫВАЮЩЕМУ, что никто не пришёл."""
    return (
        i18n.t(lang, "duel_expired_head")
        + "\n\n"
        + i18n.t(
            lang,
            "duel_expired_body",
            score=fmt(duel["challenger_score"]),
            hours=config.DUEL_LINK_TTL_HOURS,
        )
    )
