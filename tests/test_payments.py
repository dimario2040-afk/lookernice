"""Тесты оплат MOG: сезонный пак, начисление крит-токена, идемпотентность."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from game import config, db, payments  # noqa: E402


@pytest.fixture()
def fresh_db(tmp_path):
    old = config.DB_PATH
    config.DB_PATH = str(tmp_path / "pay.db")

    async def _setup():
        await db.close_db()
        await db.init_db()

    asyncio.run(_setup())
    try:
        yield
    finally:
        asyncio.run(db.close_db())
        config.DB_PATH = old


def test_nye_pack_validation_gated_by_season(monkeypatch):
    payload = "mog:nye_pack:777:abc"
    monkeypatch.setenv("MOG_NYE_FORCE", "0")
    ok, err = payments.validate_payload(payload)
    assert ok is False and err
    monkeypatch.setenv("MOG_NYE_FORCE", "1")
    ok2, err2 = payments.validate_payload(payload)
    assert ok2 is True and err2 is None


def test_grant_nye_pack_grants_rolls_and_crit_once(fresh_db):
    payload = "mog:nye_pack:777:uniqnonce1"

    async def scenario():
        prod = await payments.grant(payload)
        assert prod and not prod.get("duplicate")
        user = await db.get_or_create_user(777)
        assert user["bonus_rolls"] == 25
        assert user["crit_tokens"] == 1
        # повторная доставка того же платежа не начисляет второй раз
        dup = await payments.grant(payload)
        assert dup and dup.get("duplicate") is True
        user2 = await db.get_or_create_user(777)
        assert user2["bonus_rolls"] == 25
        assert user2["crit_tokens"] == 1

    asyncio.run(scenario())


def test_grant_text_mentions_crit_autoapply():
    text = payments.grant_text({"rolls": 25, "crit": 1})
    assert "25" in text and "крит" in text.lower()
    assert "следующему новому фото" in text


def test_crit_token_title_explains_effect():
    title = config.STARS_CATALOG["crit_token"]["title"]
    assert "Mythic" in title


def test_owner_only_test_product(monkeypatch):
    monkeypatch.setenv("OWNER_IDS", "316151942")
    ok, err = payments.validate_payload("mog:test_1:316151942:abc")
    assert ok is True and err is None
    ok2, err2 = payments.validate_payload("mog:test_1:555:abc")
    assert ok2 is False and err2
    assert config.STARS_CATALOG["test_1"]["stars"] == 1
    assert config.STARS_CATALOG["test_1"]["test_only"] is True
