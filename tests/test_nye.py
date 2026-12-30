"""Тесты новогоднего сезона MOG: даты, предсказания, пакет, праздничная карточка."""
from __future__ import annotations

import io
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import Image  # noqa: E402

from game import config, nye, share_card  # noqa: E402


def test_season_window():
    assert nye.is_active(datetime(2026, 12, 19, 12, tzinfo=timezone.utc)) is False
    assert nye.is_active(datetime(2026, 12, 20, 0, tzinfo=timezone.utc)) is True
    assert nye.is_active(datetime(2026, 12, 31, 23, tzinfo=timezone.utc)) is True
    assert nye.is_active(datetime(2027, 1, 1, 0, tzinfo=timezone.utc)) is True
    assert nye.is_active(datetime(2027, 1, 8, 23, tzinfo=timezone.utc)) is True
    assert nye.is_active(datetime(2027, 1, 9, 0, tzinfo=timezone.utc)) is False
    assert nye.is_active(datetime(2027, 7, 1, tzinfo=timezone.utc)) is False


def test_force_env(monkeypatch):
    monkeypatch.setenv("MOG_NYE_FORCE", "1")
    assert nye.is_active(datetime(2027, 7, 1, tzinfo=timezone.utc)) is True
    monkeypatch.setenv("MOG_NYE_FORCE", "0")
    assert nye.is_active(datetime(2026, 12, 31, tzinfo=timezone.utc)) is False
    monkeypatch.delenv("MOG_NYE_FORCE", raising=False)


def test_year():
    assert nye.year(datetime(2026, 12, 30, tzinfo=timezone.utc)) == "2027"
    assert nye.year(datetime(2027, 1, 3, tzinfo=timezone.utc)) == "2027"
    assert nye.year(datetime(2026, 11, 1, tzinfo=timezone.utc)) == "2026"


def test_prediction_deterministic_and_safe():
    for tier in ("Common", "Rare", "Epic", "Legendary", "Mythic", "Unknown"):
        a = nye.prediction_for(tier, 4.25)
        b = nye.prediction_for(tier, 4.25)
        assert a == b
        assert isinstance(a, str) and len(a) > 10


def test_nye_pack_in_catalog():
    pack = config.STARS_CATALOG["nye_pack"]
    assert pack["nye_only"] is True
    assert pack["stars"] == 99
    assert pack["rolls"] == 25
    assert pack["crit"] == 1


def test_nye_pack_sale_guard(monkeypatch):
    from game import payments

    payload = "mog:nye_pack:123:abc123"
    monkeypatch.setenv("MOG_NYE_FORCE", "0")
    ok, err = payments.validate_payload(payload)
    assert ok is False and err
    monkeypatch.setenv("MOG_NYE_FORCE", "1")
    ok2, err2 = payments.validate_payload(payload)
    assert ok2 is True and err2 is None


def _photo_bytes() -> bytes:
    img = Image.new("RGB", (600, 800), (40, 90, 100))
    buf = io.BytesIO()
    img.save(buf, "JPEG")
    return buf.getvalue()


def test_share_card_festive_renders():
    data = share_card.share_card(
        _photo_bytes(),
        score=4.93,
        tier="Rare",
        verdict="Тестовый новогодний вердикт",
        handle="@test",
        link="t.me/lookernice_bot?start=r_1_story",
        festive=True,
        year="2027",
    )
    assert data[:2] == b"\xff\xd8"  # JPEG
    im = Image.open(io.BytesIO(data))
    assert im.size == (1080, 1920)
