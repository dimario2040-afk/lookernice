"""Новогодний сезон MOG: даты, предсказания и праздничные элементы."""
from __future__ import annotations

import os
from datetime import datetime, timezone

# Дефолтное окно: 20 декабря — 8 января (по UTC).
_START_MONTH, _START_DAY = 12, 20
_END_MONTH, _END_DAY = 1, 8


def is_active(now: datetime | None = None) -> bool:
    """Активен ли новогодний сезон (с возможностью форса через MOG_NYE_FORCE)."""
    raw = (os.getenv("MOG_NYE_FORCE") or "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return (now.month == 12 and now.day >= _START_DAY) or (
        now.month == 1 and now.day <= _END_DAY
    )


def year(now: datetime | None = None) -> str:
    """Год, который встречаем: в декабре — следующий, в январе — текущий."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return str(now.year + 1 if now.month == 12 else now.year)


_PREDICTIONS: dict[str, tuple[str, ...]] = {
    "Common": (
        "2027-й — твой год тихого катка: меньше слов, больше дел.",
        "Дед Мороз поставил тебя в черновик списка, но подарок уже в пути.",
        "В новом году твой вайб качнётся вверх — главное не мешать себе.",
        "Оливье съедено, план созрел: в 2027-м всё сложится проще, чем кажется.",
        "Твой МОГ ещё вырастет: сон, зал и нормальный свет делают чудеса.",
    ),
    "Rare": (
        "В 2027-м тебя ждут неожиданные плюсы — держи лицо, когда улыбаешься.",
        "Год обещает быть вкуснее, чем салат с майонезом.",
        "Ты в списке на удачу: кто-то сверху уже открыл шампанское.",
        "2027-й даст шанс проявить себя — не проспи его.",
    ),
    "Epic": (
        "В 2027-м ты будешь популярнее, чем ёлка на главной площади.",
        "Твой вайб попадёт в рекомендации — готовься к вниманию.",
        "Год большой харизмы: даже Дед Мороз будет просить фото.",
        "2027-й — время собирать комплименты и не спорить с зеркалом.",
    ),
    "Legendary": (
        "В 2027-м ты — легенда района: держись уверенно, это твой год.",
        "Судьба уже бросила тебе плюс к ауре — не трать его на сомнения.",
        "Год войдёт в историю, а ты — в чужой чат с вопросом «как ты это сделал?».",
    ),
    "Mythic": (
        "В 2027-м ты — сюжет для мема и пример для подражания.",
        "Крит-год: Дед Мороз лично записал тебя в список легенд.",
        "Твой МОГ попал в историю — дальше только выше.",
    ),
}


_PREDICTIONS_EN: dict[str, tuple[str, ...]] = {
    "Common": (
        "2027 is your quiet-grind year: fewer words, more action.",
        "Santa put you in the draft list, but your gift is already on its way.",
        "Your vibe goes up in 2027 — just don't get in your own way.",
        "The salad is gone, the plan is ready: next year will be easier than it looks.",
        "Your MOG is still growing: sleep, gym and proper light work wonders.",
    ),
    "Rare": (
        "Unexpected wins are coming in 2027 — keep a straight face when you smile.",
        "The year will taste better than mayo salad.",
        "You're on the luck list: someone upstairs already opened the champagne.",
        "2027 gives you a chance to shine — don't oversleep it.",
    ),
    "Epic": (
        "In 2027 you'll be more popular than the New Year tree on the main square.",
        "Your vibe is going viral — get ready for attention.",
        "A year of big charisma: even Santa will ask for a photo.",
        "2027 is for collecting compliments, not arguing with the mirror.",
    ),
    "Legendary": (
        "In 2027 you're a local legend: walk in like you own the year.",
        "Fate already gave you bonus aura — don't spend it on doubts.",
        "This year goes down in history, and you go into someone's chat: “how did you do that?”",
    ),
    "Mythic": (
        "In 2027 you're a meme plot and a role model at once.",
        "Crit year: Santa personally put you on the legends list.",
        "Your MOG made history — only up from here.",
    ),
}

_PREDICTIONS_ZH: dict[str, tuple[str, ...]] = {
    "Common": (
        "2027 是你的默默努力年：少说多做。",
        "圣诞老人把你写进了草稿名单，但礼物已经在路上。",
        "新的一年你的气场会上升——别自己拖自己后腿。",
        "沙拉吃完了，计划也想好了：明年会比看起来更顺。",
        "你的 MOG 还会涨：睡眠、健身和好光线真的很管用。",
    ),
    "Rare": (
        "2027 会有意外的好运——笑的时候记得稳住表情。",
        "新的一年会比蛋黄酱沙拉更有滋味。",
        "你在幸运名单上：楼上已经有人开了香槟。",
        "2027 会给你发光的机会——别睡过头。",
    ),
    "Epic": (
        "2027 你会比广场上的圣诞树还受欢迎。",
        "你的气场要上热门了——准备好迎接关注。",
        "魅力爆棚的一年：连圣诞老人都会找你要合照。",
        "2027 是用来收集夸奖的，不是用来和镜子吵架的。",
    ),
    "Legendary": (
        "2027 你就是街区传说：走路带风就对了。",
        "命运已经给你加了光环——别把它浪费在怀疑上。",
        "这一年会写进历史，而你会被别人私聊问：『你怎么做到的？』",
    ),
    "Mythic": (
        "2027 你既是梗图主角，也是大家学习的榜样。",
        "暴击之年：圣诞老人亲自把你写进了传奇名单。",
        "你的 MOG 已经载入史册——接下来只会更高。",
    ),
}


def prediction_for(tier: str, score: float = 0.0, lang: str = "ru") -> str:
    """Смешное предсказание на Новый год по тиру (RU/EN/ZH)."""
    bank = _PREDICTIONS_ZH if lang == "zh" else (_PREDICTIONS_EN if lang == "en" else _PREDICTIONS)
    lines = bank.get(tier) or bank["Common"]
    idx = int(abs(float(score or 0.0)) * 1000) % len(lines)
    return lines[idx]
