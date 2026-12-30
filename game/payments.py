"""Telegram Stars платежи MOG (Bot API: XTR).

Поток:
  1. UI/бот → create_invoice_link / send_invoice (payload = mog:<product>:<uid>:<nonce>)
  2. Юзер платит → приходит pre_checkout_query → отвечаем ok=True
  3. Приходит message.successful_payment → начисляем товар по payload
"""
from __future__ import annotations

import logging
import os
import re
import uuid

from aiogram import Bot
from aiogram.types import LabeledPrice

from . import config, db, i18n, nye

log = logging.getLogger("mog-pay")


def _is_owner(user_id: int) -> bool:
    """Владелец ли это (для owner-only тестовых товаров)."""
    raw = (os.getenv("OWNER_IDS", "") or "") + "," + (os.getenv("ADMIN_IDS", "") or "")
    try:
        return int(user_id) in {int(x) for x in re.findall(r"\d+", raw)}
    except Exception:  # noqa: BLE001
        return False

CURRENCY = "XTR"  # Telegram Stars


async def _user_lang(user_id: int) -> str:
    try:
        l = await db.get_user_lang(user_id)
        if l in i18n.LANGS:
            return l
    except Exception:  # noqa: BLE001
        pass
    return "ru"


def _prices(product: dict, lang: str = "ru", key: str = "") -> list[LabeledPrice]:
    title = i18n.product_title(lang, key, product["title"]) if key else product["title"]
    return [LabeledPrice(label=title, amount=int(product["stars"]))]


def _payload(product_key: str, user_id: int, extra: tuple = ()) -> str:
    parts = ["mog", product_key, str(user_id), *[str(x) for x in extra]]
    parts.append(uuid.uuid4().hex[:10])
    return ":".join(parts)


def parse_payload(payload: str) -> tuple[str | None, int | None, list[str]]:
    """'mog:<product>:<uid>[:<extra>...]:<nonce>' → (product_key, user_id, extras)."""
    parts = (payload or "").split(":")
    if len(parts) >= 4 and parts[0] == "mog":
        try:
            return parts[1], int(parts[2]), parts[3:-1]
        except ValueError:
            return None, None, []
    return None, None, []


def validate_payload(payload: str, lang: str = "ru") -> tuple[bool, str | None]:
    """Проверка payload для pre_checkout (ok, error_message) на языке юзера."""
    product_key, user_id, extras = parse_payload(payload)
    if not product_key or not user_id:
        return False, i18n.t(lang, "pay_err_bad")
    if product_key == "artifact":
        if len(extras) < 2:
            return False, i18n.t(lang, "pay_err_artifact")
        return True, None
    if product_key not in config.STARS_CATALOG:
        return False, i18n.t(lang, "pay_err_not_found")
    product = config.STARS_CATALOG[product_key]
    if product.get("test_only") and not _is_owner(user_id):
        return False, i18n.t(lang, "pay_err_owner_only")
    if product.get("nye_only") and not nye.is_active():
        return False, i18n.t(lang, "pay_err_season")
    return True, None


async def create_link(bot: Bot, product_key: str, user_id: int) -> str:
    """Ссылка на оплату для Mini App (Telegram.WebApp.openInvoice)."""
    product = config.STARS_CATALOG[product_key]
    if product.get("test_only") and not _is_owner(user_id):
        raise ValueError("Тестовый товар доступен только владельцу")
    if product.get("nye_only") and not nye.is_active():
        raise ValueError("Сезонный товар недоступен")
    lang = await _user_lang(user_id)
    title = i18n.product_title(lang, product_key, product["title"])
    link = await bot.create_invoice_link(
        title=title,
        description=i18n.t(lang, "pay_desc"),
        payload=_payload(product_key, user_id),
        currency=CURRENCY,
        prices=_prices(product, lang, product_key),
    )
    try:
        await db.log_event(user_id, "invoice_sent", product_key)
    except Exception:  # noqa: BLE001 — аналитика не должна ломать оплату
        log.exception("invoice event failed")
    return link

async def send_invoice(bot: Bot, chat_id: int, product_key: str, user_id: int) -> None:
    """Счёт прямо в чат (для кнопки в боте)."""
    product = config.STARS_CATALOG[product_key]
    if product.get("test_only") and not _is_owner(user_id):
        raise ValueError("Тестовый товар доступен только владельцу")
    if product.get("nye_only") and not nye.is_active():
        raise ValueError("Сезонный товар недоступен")
    lang = await _user_lang(user_id)
    title = i18n.product_title(lang, product_key, product["title"])
    await bot.send_invoice(
        chat_id=chat_id,
        title=title,
        description=i18n.t(lang, "pay_desc"),
        payload=_payload(product_key, user_id),
        currency=CURRENCY,
        prices=_prices(product, lang, product_key),
    )
    try:
        await db.log_event(user_id, "invoice_sent", product_key)
    except Exception:  # noqa: BLE001 — аналитика не должна ломать оплату
        log.exception("invoice event failed")

async def send_artifact_invoice(
    bot: Bot, chat_id: int, user_id: int, battle_id: int, item: str
) -> None:
    """Счёт на артефакт для баттла (payload несёт battle_id и item), на языке юзера."""
    from . import artifacts

    a = artifacts.ARTIFACTS[item]
    lang = await _user_lang(user_id)
    name = artifacts.item_name(item, lang)
    await bot.send_invoice(
        chat_id=chat_id,
        title=f"{a['emoji']} {name}",
        description=i18n.t(
            lang,
            "artifact_pay_desc",
            id=battle_id,
            desc=artifacts.item_desc(item, lang),
        ),
        payload=_payload("artifact", user_id, (battle_id, item)),
        currency=CURRENCY,
        prices=[LabeledPrice(label=name, amount=int(a["stars"]))],
    )
    try:
        await db.log_event(user_id, "invoice_sent", f"artifact:{item}")
    except Exception:  # noqa: BLE001 — аналитика не должна ломать оплату
        log.exception("invoice event failed")


async def grant(payload: str) -> dict | None:
    """Начисляет товар после успешной оплаты. Возвращает товар или None."""
    product_key, user_id, extras = parse_payload(payload)
    if not product_key or not user_id:
        return None
    # Telegram может доставить successful_payment повторно — начисляем ровно раз.
    if not await db.claim_payment(payload):
        log.info("duplicate successful_payment, skip: %s", payload)
        return {"duplicate": True}
    await db.get_or_create_user(user_id)

    # 🎒 Артефакт для баттла: цепляем к бою сразу (без инвентаря).
    if product_key == "artifact":
        from . import artifacts

        try:
            battle_id, item = int(extras[0]), extras[1]
        except (IndexError, ValueError):
            return None
        if item not in artifacts.ARTIFACTS:
            return None
        await db.add_battle_artifact(battle_id, user_id, item, paid=True)
        a = artifacts.ARTIFACTS[item]
        log.info("grant artifact %s -> battle %s, user %s", item, battle_id, user_id)
        return {
            "title": f"{a['emoji']} {a['name']}",
            "artifact_key": item,
            "battle_id": battle_id,
        }

    product = config.STARS_CATALOG.get(product_key)
    if not product:
        return None

    # 🎁 Подарок: одноразовый токен, который юзер перешлёт другу.
    gift_kind = product.get("gift")
    if gift_kind:
        token = await db.create_gift_token(gift_kind, user_id)
        log.info("grant gift %s -> token (by %s)", gift_kind, user_id)
        return {**product, "gift_kind": gift_kind, "gift_token": token}

    await db.add_purchase(user_id, rolls=int(product.get("rolls", 0)), crit=int(product.get("crit", 0)))
    log.info("grant %s -> user %s (+%s rolls, +%s crit)", product_key, user_id, product.get("rolls", 0), product.get("crit", 0))
    return product


def grant_text(product: dict, lang: str = "ru") -> str:
    if product.get("gift_token"):
        return i18n.t(lang, "grant_gift")
    if product.get("artifact_key"):
        return i18n.t(lang, "grant_artifact", battle_id=product["battle_id"])
    bits = []
    if product.get("rolls"):
        bits.append(i18n.t(lang, "grant_rolls", n=product["rolls"]))
    if product.get("crit"):
        bits.append(i18n.t(lang, "grant_crit", n=product["crit"]))
    tail = ", ".join(bits) if bits else i18n.t(lang, "grant_none")
    msg = i18n.t(lang, "grant_paid", tail=tail)
    if product.get("crit"):
        msg += i18n.t(lang, "grant_crit_hint")
    return msg
