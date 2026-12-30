"""Тесты вирусного роста MOG: deep-link, рефералы, награды, события, /stats."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from game import config, db, growth  # noqa: E402


# ------------------------------------------------------------------ growth.py


def test_parse_start_empty():
    assert growth.parse_start("") == {"kind": "none"}
    assert growth.parse_start("   ") == {"kind": "none"}


def test_parse_start_duel():
    assert growth.parse_start("duel_abc123") == {"kind": "duel", "code": "abc123"}


def test_parse_start_ref_with_src():
    assert growth.parse_start("r_12345_story") == {
        "kind": "ref",
        "ref_id": 12345,
        "src": "story",
    }
    assert growth.parse_start("r_777") == {"kind": "ref", "ref_id": 777, "src": ""}


def test_parse_start_ref_sanitizes_src():
    out = growth.parse_start("r_42_tik tok!@#_x")
    assert out == {"kind": "ref", "ref_id": 42, "src": "tiktok_x"}


def test_parse_start_bad_ref_ignored():
    assert growth.parse_start("r_abc") == {"kind": "none"}
    assert growth.parse_start("r_") == {"kind": "none"}


def test_parse_start_sources():
    assert growth.parse_start("s_tiktok1") == {"kind": "src", "src": "tiktok1"}
    assert growth.parse_start("src_friend") == {"kind": "src", "src": "friend"}
    assert growth.parse_start("m_story") == {"kind": "src", "src": "story"}
    assert growth.parse_start("plain_tag") == {"kind": "src", "src": "plain_tag"}


def test_ref_link_and_share_url():
    link = growth.ref_link("@lookernice_bot", 123, "friend")
    assert link == "https://t.me/lookernice_bot?start=r_123_friend"
    assert growth.ref_link("lookernice_bot", 123) == (
        "https://t.me/lookernice_bot?start=r_123"
    )
    share = growth.share_url(link, "Узнай свой МОГ")
    assert share.startswith("https://t.me/share/url?url=")
    assert "r_123_friend" in share
    assert "&text=" in share


# ------------------------------------------------------------------ db.py


@pytest.fixture()
def fresh_db(tmp_path):
    """Изолированная SQLite-база на тест."""
    cfg_old = config.DB_PATH
    config.DB_PATH = str(tmp_path / "mog_test.db")

    async def _setup():
        await db.close_db()
        await db.init_db()

    asyncio.run(_setup())
    try:
        yield
    finally:
        asyncio.run(db.close_db())
        config.DB_PATH = cfg_old


def _run(coro):
    return asyncio.run(coro)


def test_register_referral_happy_path_and_bonus(fresh_db):
    async def scenario():
        await db.get_or_create_user(100, "Inviter", "inviter")
        res = await db.register_referral(200, 100, "Invitee", "inv", "story")
        assert res == "ok"
        invitee = await db.get_or_create_user(200)
        assert invitee["bonus_rolls"] == 1
        # повторный заход по реф-ссылке не дублирует
        assert await db.register_referral(200, 100) == "existing"
        # сам себя пригласить нельзя
        assert await db.register_referral(300, 300) == "bad"
        # несуществующий пригласивший
        assert await db.register_referral(301, 999999) == "no_inviter"

    _run(scenario())


def test_award_referral_on_first_roll_and_not_twice(fresh_db):
    async def scenario():
        await db.get_or_create_user(100, "Inviter", "inviter")
        assert await db.register_referral(200, 100, "Invitee", "inv") == "ok"
        inviter_id, granted = await db.award_referral_on_roll(200)
        assert (inviter_id, granted) == (100, True)
        inviter = await db.get_or_create_user(100)
        assert inviter["rolls_left"] == config.FREE_ROLLS_PER_DAY + 1
        # второй ролл друга не даёт ещё один бонус
        assert await db.award_referral_on_roll(200) == (None, False)

    _run(scenario())


def test_referral_daily_cap_keeps_pending(fresh_db):
    async def scenario():
        await db.get_or_create_user(100, "Inviter", "inviter")
        for i in range(config.INVITE_ROLLS_CAP + 1):
            inv = 200 + i
            assert await db.register_referral(inv, 100) == "ok"
            inviter_id, granted = await db.award_referral_on_roll(inv)
            assert inviter_id == 100
            assert granted is (i < config.INVITE_ROLLS_CAP)

    _run(scenario())


def test_events_and_growth_stats(fresh_db):
    async def scenario():
        await db.get_or_create_user(1, "A", "a")
        await db.log_event(1, "start", "tiktok")
        await db.log_event(1, "roll", json.dumps({"tier": "Rare", "score": 4.2}))
        await db.log_event(1, "paid", json.dumps({"product": "reroll", "stars": 15}))
        await db.log_event(1, "paid", json.dumps({"product": "studio", "stars": 35}))
        st = await db.growth_stats()
        assert st["today"]["roll"] == 1
        assert st["today"]["paid"] == 2
        assert st["today"]["stars"] == 50
        assert st["today"]["payers"] == 1
        assert st["today"]["start"] == 1

    _run(scenario())


def test_forget_user_cleans_events_and_referrals(fresh_db):
    async def scenario():
        await db.get_or_create_user(100)
        await db.get_or_create_user(200)
        # 300 — новый, 200 уже существует → реферал для 200 не засчитается
        assert await db.register_referral(200, 100) == "existing"
        assert await db.register_referral(300, 100) == "ok"
        await db.log_event(200, "start", "x")
        await db.log_event(300, "start", "x")
        gone = await db.forget_user(300)
        assert gone["events"] >= 1
        assert gone["referrals"] >= 1
        assert gone["users"] >= 1
        assert await db.user_exists(300) is False
        assert await db.award_referral_on_roll(300) == (None, False)

    _run(scenario())
