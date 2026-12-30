"""Вирусный рост MOG: разбор deep-link `?start=...`, реф-ссылки и шаринг.

Чистые функции без БД и Telegram — их легко тестировать отдельно от бота.
"""
from __future__ import annotations

import re
from urllib.parse import quote

_SRC_RE = re.compile(r"[^A-Za-z0-9_-]+")
REF_PREFIX = "r_"
DUEL_PREFIX = "duel_"
SRC_PREFIXES = ("s_", "src_", "m_")


def sanitize_src(raw: str, max_len: int = 32) -> str:
    """Оставляет только безопасные символы метки источника."""
    return _SRC_RE.sub("", raw or "")[:max_len]


def parse_start(payload: str) -> dict:
    """Разбирает payload после `/start`.

    Форматы:
      duel_<code>            → {"kind": "duel", "code": ...}
      r_<uid>[_<src>]        → {"kind": "ref", "ref_id": int, "src": str}
      s_<src> / src_ / m_    → {"kind": "src", "src": ...}
      иначе непустое         → {"kind": "src", "src": sanitized}
      пусто                  → {"kind": "none"}
    """
    raw = (payload or "").strip()
    if not raw:
        return {"kind": "none"}
    if raw.startswith(DUEL_PREFIX):
        return {"kind": "duel", "code": raw[len(DUEL_PREFIX):]}
    if raw.startswith(REF_PREFIX):
        rest = raw[len(REF_PREFIX):]
        uid_raw, _, tail = rest.partition("_")
        try:
            ref_id = int(uid_raw)
        except ValueError:
            ref_id = 0
        if ref_id > 0:
            return {"kind": "ref", "ref_id": ref_id, "src": sanitize_src(tail)}
        # Битый реф-код не считаем источником, чтобы не мусорить в /src.
        return {"kind": "none"}
    for prefix in SRC_PREFIXES:
        if raw.startswith(prefix):
            raw = raw[len(prefix):]
            break
    src = sanitize_src(raw)
    return {"kind": "src", "src": src} if src else {"kind": "none"}


def ref_link(bot_username: str, user_id: int, src: str = "") -> str:
    """Персональная ссылка-приглашение: `t.me/<bot>?start=r_<uid>[_<src>]`."""
    bot = (bot_username or "").lstrip("@") or "lookernice_bot"
    tag = sanitize_src(src)
    payload = f"r_{int(user_id)}" + (f"_{tag}" if tag else "")
    return f"https://t.me/{bot}?start={payload}"


def share_url(url: str, text: str) -> str:
    """Ссылка «поделиться» Telegram с готовым текстом."""
    return (
        "https://t.me/share/url?url="
        + quote(url, safe="")
        + "&text="
        + quote(text, safe="")
    )
