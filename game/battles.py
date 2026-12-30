"""Баты MOG: создание, фиксация ролла оппонента, разрешение исхода."""
from __future__ import annotations

from . import db
from . import i18n
from .textfmt import fmt


async def create(chat_id: int, challenger: dict, opponent: dict) -> int:
    """Создаёт батл. challenger/opponent — dict с id и name.

    challenger_score берём из лучшего ролла челленджера (0, если ещё не крутил).
    """
    best = await db.get_best_roll(challenger["id"])
    challenger_score = best["score"] if best else 0.0
    return await db.create_battle(
        chat_id=chat_id,
        challenger_id=challenger["id"],
        challenger_name=challenger["name"],
        challenger_score=challenger_score,
        opponent_id=opponent["id"],
        opponent_name=opponent["name"],
    )


async def create_open(chat_id: int, challenger: dict) -> int:
    """Открытый вызов: оппонента нет (opponent_id=0) — кто первый примет, тот и бой."""
    best = await db.get_best_roll(challenger["id"])
    challenger_score = best["score"] if best else 0.0
    return await db.create_battle(
        chat_id=chat_id,
        challenger_id=challenger["id"],
        challenger_name=challenger["name"],
        challenger_score=challenger_score,
        opponent_id=0,
        opponent_name="",
    )


async def accept(battle_id: int, user: dict, lang: str = "ru") -> tuple[bool, str]:
    """Принять вызов кнопкой. Работает и для открытого (0), и для адресного вызова."""
    battle = await db.get_battle(battle_id)
    if not battle or battle["status"] != "pending":
        return False, i18n.t(lang, "battle_closed")
    if battle["challenger_id"] == user["id"]:
        return False, i18n.t(lang, "battle_self")
    opp = battle["opponent_id"] or 0
    if opp and opp != user["id"]:
        return False, i18n.t(lang, "battle_taken")
    if not opp:
        await db.set_battle_opponent(battle_id, user["id"], user["name"])
    return True, i18n.t(lang, "battle_accepted")


async def resolve(battle_id: int, opponent_score: float) -> dict:
    """Фиксирует ролл оппонента и определяет победителя (draw при равенстве).

    Учитывает купленные артефакты (модель B: capped-буст + контры «Анти-сглаз»).
    """
    from . import artifacts as mog_art

    await db.set_opponent_roll(battle_id, opponent_score)
    battle = await db.get_battle(battle_id)
    assert battle is not None

    cid = battle["challenger_id"]
    oid = battle["opponent_id"]

    # Соперник мог не принять вызов (opponent_id=0) — тогда бой без второй стороны.
    if not oid:
        cid_score = float(battle["challenger_score"] or 0.0)
        fresh = await db.claim_battle(battle_id, cid)
        return {
            "fresh": fresh,
            "battle_id": battle_id,
            "chat_id": battle["chat_id"],
            "challenger_id": cid,
            "challenger_name": battle["challenger_name"],
            "challenger_score": cid_score,
            "opponent_id": 0,
            "opponent_name": "",
            "opponent_score": float(opponent_score or 0.0),
            "winner_id": cid,
            "challenger_comp": {},
            "opponent_comp": {},
        }

    c_items = await db.battle_artifacts(battle_id, cid)
    o_items = await db.battle_artifacts(battle_id, oid)
    comp = mog_art.compute(
        [
            {"id": cid, "score": battle["challenger_score"] or 0.0, "items": c_items},
            {"id": oid, "score": opponent_score or 0.0, "items": o_items},
        ]
    )
    cs = comp[cid]["eff"]
    os_ = comp[oid]["eff"]

    if cs > os_:
        winner_id = cid
    elif os_ > cs:
        winner_id = oid
    else:
        winner_id = None  # ничья

    fresh = await db.claim_battle(battle_id, winner_id)
    return {
        "fresh": fresh,
        "battle_id": battle_id,
        "chat_id": battle["chat_id"],
        "challenger_id": cid,
        "challenger_name": battle["challenger_name"],
        "challenger_score": cs,
        "opponent_id": oid,
        "opponent_name": battle["opponent_name"],
        "opponent_score": os_,
        "winner_id": winner_id,
        "challenger_comp": comp[cid],
        "opponent_comp": comp[oid],
    }


def view_for(r: dict, user_id: int, lang: str = "ru") -> dict:
    """Сводит результат батла к «ты / соперник» — для картинки и подписи.

    Нужен, потому что фото может прислать и вызывающий, и принимающий: смотрим
    на user_id, а не на роль в записи боя.
    """
    is_ch = r["challenger_id"] == user_id
    you = r["challenger_score"] if is_ch else r["opponent_score"]
    foe = r["opponent_score"] if is_ch else r["challenger_score"]
    you_n = r["challenger_name"] if is_ch else r["opponent_name"]
    foe_n = r["opponent_name"] if is_ch else r["challenger_name"]
    you_word = i18n.t(lang, "battle_you")
    foe_word = i18n.t(lang, "battle_foe")
    return {
        "you_name": (you_n or you_word).split()[0][:14] if you_n else you_word,
        "foe_name": (foe_n or foe_word).split()[0][:14] if foe_n else foe_word,
        "you_score": float(you or 0.0),
        "foe_score": float(foe or 0.0),
        "draw": r["winner_id"] is None,
        "you_won": r["winner_id"] == user_id,
    }


def result_text(r: dict, lang: str = "ru") -> str:
    """Табло результата батла: два балла, разрыв, победитель и что дальше."""
    from html import escape

    # Имена приходят из Telegram как есть — экранируем, иначе «<» в нике
    # роняет отправку с parse_mode=HTML.
    c_name, o_name = escape(r["challenger_name"]), escape(r["opponent_name"])
    c = f'<a href="tg://user?id={r["challenger_id"]}">{c_name}</a>'
    o = f'<a href="tg://user?id={r["opponent_id"]}">{o_name}</a>'
    cs, os_ = r["challenger_score"], r["opponent_score"]
    margin = abs(cs - os_)

    if r["winner_id"] is None:
        verdict = i18n.t(lang, "battle_draw", score=fmt(cs))
        first, second = f"{c} — {fmt(cs)}", f"{o} — {fmt(os_)}"
    elif r["winner_id"] == r["challenger_id"]:
        verdict = i18n.t(lang, "battle_win", name=c, margin=fmt(margin))
        first, second = f"🥇 {c} — <b>{fmt(cs)}</b>", f"🥈 {o} — {fmt(os_)}"
    else:
        verdict = i18n.t(lang, "battle_win", name=o, margin=fmt(margin))
        first, second = f"🥇 {o} — <b>{fmt(os_)}</b>", f"🥈 {c} — {fmt(cs)}"

    boost_block = ""
    c_comp = r.get("challenger_comp") or {}
    o_comp = r.get("opponent_comp") or {}
    if c_comp or o_comp:
        from . import artifacts as mog_art

        blines = [
            mog_art.result_line(r["challenger_name"], c_comp, lang),
            mog_art.result_line(r["opponent_name"], o_comp, lang),
        ]
        blines = [b for b in blines if b]
        if blines:
            boost_block = "\n".join(blines) + "\n\n"

    return (
        i18n.t(lang, "battle_result_title", id=r["battle_id"]) + "\n\n"
        + f"{first}\n{second}\n\n"
        + f"{boost_block}"
        + f"{verdict}\n\n"
        + i18n.t(lang, "battle_tail") + "\n"
        + i18n.t(lang, "battle_note")
    )


def rematch_keyboard(r: dict, lang: str = "ru"):
    """Кнопка реванша под результатом батла (ленивый импорт aiogram)."""
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=i18n.t(lang, "battle_btn_rematch"),
                    callback_data=f"rematch:{r['battle_id']}",
                )
            ]
        ]
    )
