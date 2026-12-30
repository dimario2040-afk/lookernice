"""Тесты соц-петель MOG: бонус за сторис и топ чата."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from game import config, db  # noqa: E402


@pytest.fixture()
def fresh_db(tmp_path):
    old = config.DB_PATH
    config.DB_PATH = str(tmp_path / "social.db")

    async def _setup():
        await db.close_db()
        await db.init_db()

    asyncio.run(_setup())
    try:
        yield
    finally:
        asyncio.run(db.close_db())
        config.DB_PATH = old


def _res(score: float, tier: str = "Rare") -> dict:
    return {
        "score": score,
        "tier": tier,
        "crit": False,
        "failed": False,
        "stats": {},
        "roast": "test",
        "photo_hash": "h",
    }


def test_daily_story_bonus_once(fresh_db):
    async def scenario():
        await db.get_or_create_user(10, "A", "a")
        assert await db.grant_daily_bonus(10, "story") is True
        user = await db.get_or_create_user(10)
        assert user["bonus_rolls"] == 1
        assert await db.grant_daily_bonus(10, "story") is False
        user = await db.get_or_create_user(10)
        assert user["bonus_rolls"] == 1

    asyncio.run(scenario())


def test_chat_top_orders_by_best_and_isolates_chats(fresh_db):
    async def scenario():
        await db.get_or_create_user(1, "Ann", "ann")
        await db.get_or_create_user(2, "Bob", "bob")
        await db.add_roll(1, _res(4.1), chat_id=-100)
        await db.add_roll(2, _res(6.2), chat_id=-100)
        await db.add_roll(2, _res(3.0), chat_id=-100)
        await db.add_roll(1, _res(9.0), chat_id=-200)
        top = await db.chat_top(-100, days=0, limit=5)
        assert [r["user_id"] for r in top] == [2, 1]
        assert top[0]["best"] == 6.2 and top[0]["rolls"] == 2
        assert top[0]["username"] == "bob"
        assert len(await db.chat_top(-200, days=0, limit=5)) == 1
        assert await db.chat_top(-300, days=0, limit=5) == []

    asyncio.run(scenario())


def test_forget_clears_daily_bonus(fresh_db):
    async def scenario():
        await db.get_or_create_user(5)
        assert await db.grant_daily_bonus(5, "story") is True
        gone = await db.forget_user(5)
        assert gone["daily_bonus"] >= 1

    asyncio.run(scenario())
