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


def prediction_for(tier: str, score: float = 0.0) -> str:
    """Смешное предсказание на Новый год по тиру."""
    lines = _PREDICTIONS.get(tier) or _PREDICTIONS["Common"]
    idx = int(abs(float(score or 0.0)) * 1000) % len(lines)
    return lines[idx]
