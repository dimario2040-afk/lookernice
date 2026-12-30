"""ТЕСТОВЫЙ ТУРНИР: один человек загружает до 8 фото и сам разводит сетку.

Зачем: когда в чате никого нет и баттл запустить не с кем — можно прогнать
сетку на своих фото (друзья, мемы, селфи из галереи) и посмотреть, кто дойдёт
до финала. Счёт детерминирован по фото, поэтому сетка честная и повторяемая.

Поток: /tournament → до 8 фото → «Готово» → свап слотов 1..8 → «FIGHT» →
раунды текстом (без анимации) → чемпион.

Здесь только чистая логика и тексты: ни БД, ни Telegram — так проще тестировать.
Все тексты локализованы (RU / EN / 中文); lang по умолчанию — "ru".
"""
from __future__ import annotations

from html import escape
from .textfmt import fmt

MIN_PHOTOS = 2
MAX_PHOTOS = 8

# Разница в МОГ, после которой бой считается разгромным / впритык.
FATALITY_GAP = 2.0
FLAWLESS_GAP = 0.35


def _esc(s) -> str:
    return escape(str(s or ""), quote=False)


def _pick(table: dict, lang: str) -> str:
    return table.get(lang) or table["ru"]


# ------------------------------------------------------------------ словари
_STAT = {
    "ru": {"jaw": "челюсть", "eyes": "взгляд", "cheeks": "скулы", "harmony": "гармония", "groom": "груминг", "aura": "аура"},
    "en": {"jaw": "jaw", "eyes": "gaze", "cheeks": "cheekbones", "harmony": "harmony", "groom": "grooming", "aura": "aura"},
    "zh": {"jaw": "下颌", "eyes": "眼神", "cheeks": "颧骨", "harmony": "协调", "groom": "修饰", "aura": "气场"},
}

_TT_TITLE = {"ru": "ТЕСТОВЫЙ ТУРНИР", "en": "TEST TOURNAMENT", "zh": "测试锦标赛"}

_ROUND_FINAL = {"ru": "FINAL", "en": "FINAL", "zh": "决赛"}
_ROUND_SEMI = {"ru": "SEMIFINAL", "en": "SEMIFINAL", "zh": "半决赛"}
_ROUND_N = {"ru": "ROUND {n}", "en": "ROUND {n}", "zh": "第 {n} 轮"}

_HYPE_HUGE = {
    "ru": (
        "букмекеры посмотрели пару и ушли курить",
        "похоже на спарринг с манекеном, который уже сдался",
        "второй участник заранее извиняется за неудобства",
        "разрыв такой, что можно было не выставлять второе фото",
        "тут не бой, а документальная хроника унижения",
    ),
    "en": (
        "the bookies took one look and went for a smoke",
        "it looks like sparring with a dummy that already gave up",
        "the second contestant apologises for the inconvenience in advance",
        "the gap is so wide they didn't even need the second photo",
        "this isn't a fight, it's a documentary on humiliation",
    ),
    "zh": (
        "庄家看了一眼就跑出去抽烟了。",
        "像是跟一个已经认输的假人对练。",
        "二号选手提前为带来的不便道歉。",
        "差距大到第二张照片根本不用出场。",
        "这不是比赛，是一部羞辱纪录片。",
    ),
}
_HYPE_MID = {
    "ru": (
        "крепкая заруба: фаворит есть, но он об этом не знает",
        "второй не мальчик для битья, но и не любимец публики",
        "как борщ без сметаны — съедобно, но никто не в восторге",
        "нормальный матч, решит не талант, а отсутствие провалов",
        "судьи уже достали блокноты, зрители — телефоны",
    ),
    "en": (
        "a solid scrap: there's a favourite, he just doesn't know it yet",
        "the underdog isn't a punching bag, but isn't the crowd's darling either",
        "like soup without sour cream — edible, but nobody's thrilled",
        "a normal match: not talent but fewer slips will decide it",
        "the judges already got out their notebooks, the crowd — their phones",
    ),
    "zh": (
        "硬碰硬：有热门选手，只是他自己还不知道。",
        "二号不是沙包，但也不是观众的宠儿。",
        "像没有酸奶油的红菜汤——能吃，但没人兴奋。",
        "正常的一场对决：决定的不是天赋，而是谁失误更少。",
        "裁判已经掏出本子，观众已经掏出手机。",
    ),
}
_HYPE_CLOSE = {
    "ru": (
        "качели: решит один пиксель и немного удачи",
        "оба на грани, и оба это чувствуют",
        "ничья по вайбу — разводим по цифрам, как взрослые",
        "такое обычно заканчивается спором в комментариях",
        "разница в погрешности, так что победил тот, кто не моргнул",
    ),
    "en": (
        "a seesaw: one pixel and a bit of luck will decide it",
        "both are on the edge, and both can feel it",
        "a tie on vibes — so we settle it by numbers, like adults",
        "these usually end in an argument in the comments",
        "the difference is within the margin of error, so the winner is whoever didn't blink",
    ),
    "zh": (
        "拉锯战：一个像素加一点运气就能定胜负。",
        "两人都在边缘，彼此都感觉得到。",
        "气质上五五开——那就按数字来分，像成年人一样。",
        "这种比赛通常以评论区吵架收场。",
        "差距在误差范围内，所以赢的是没眨眼的那位。",
    ),
}

_CROWN = {
    "ru": (
        "Корона жмёт. Он терпит.",
        "Корона подошла с первого раза — такое бывает раз в жизни.",
        "Корона держится на честном слове и хорошем ракурсе.",
    ),
    "en": (
        "The crown fits tight. They endure.",
        "The crown fit on the first try — that happens once in a lifetime.",
        "The crown stays on by sheer willpower and a good angle.",
    ),
    "zh": (
        "王冠有点紧，忍了。",
        "王冠第一次就戴上了——这种运气一生只有一次。",
        "王冠全靠一口气和好角度撑着。",
    ),
}

_WHY_TAIL_BIG = {
    "ru": (
        "и это не бой, а объяснение",
        "второй стат даже не приехал",
        "тут можно было не выходить на ринг",
        "чистая арифметика без интриги",
    ),
    "en": (
        "and this isn't a fight, it's an explanation",
        "the second stat didn't even show up",
        "no need to step into the ring for this one",
        "pure arithmetic, zero suspense",
    ),
    "zh": (
        "这根本不是比赛，是讲解",
        "第二项数据干脆没出场",
        "这架根本不用上擂台",
        "纯算术，毫无悬念",
    ),
}
_WHY_TAIL_MID = {
    "ru": (
        "с запасом",
        "уверенно, без нервов",
        "как по расписанию",
        "ровно столько, сколько нужно",
    ),
    "en": (
        "with room to spare",
        "confidently, no nerves",
        "right on schedule",
        "exactly as much as needed",
    ),
    "zh": (
        "留有余量",
        "稳稳当当，毫无紧张",
        "像按计划进行",
        "刚刚好够用",
    ),
}
_WHY_TAIL_TINY = {
    "ru": (
        "на тоненького",
        "на честном слове и одном пикселе",
        "судьи дышали через раз",
        "решил один кадр",
    ),
    "en": (
        "by a hair",
        "on a wing and a single pixel",
        "the judges barely breathed",
        "one single frame decided it",
    ),
    "zh": (
        "险之又险",
        "全靠一口气和一个像素",
        "裁判连呼吸都小心翼翼",
        "只靠一个画面定胜负",
    ),
}
_WHY_TIGHT = {
    "ru": (
        "и этого хватило, чтобы решить исход на волоске",
        "но общий балл всё равно качнулся одним пикселем",
        "а сетка упала в его сторону на честном слове",
    ),
    "en": (
        "and that was enough to decide it on a razor's edge",
        "but the total score still tipped by one pixel",
        "and the bracket fell their way on sheer willpower",
    ),
    "zh": (
        "但这就足够在刀尖上分出胜负",
        "但总分还是被一个像素撬动了",
        "对阵表就是靠一口气倒向了他那边",
    ),
}

_WHY_NONE = {
    "ru": "🧠 Почему: ни один стат не решающий — просто меньше провалов по сумме, а это тоже искусство",
    "en": "🧠 Why: no single stat was decisive — just fewer slips overall, and that's an art too",
    "zh": "🧠 原因：没有哪项数据起决定作用——只是整体失误更少，这也是一门艺术",
}
_WHY_FMT = {
    "ru": "🧠 Почему: {stat} {w} против {l} — {tail}",
    "en": "🧠 Why: {stat} {w} vs {l} — {tail}",
    "zh": "🧠 原因：{stat} {w} 对 {l}——{tail}",
}
_WHY_PREFIX = {
    "ru": "🧠 Почему: ",
    "en": "🧠 Why: ",
    "zh": "🧠 原因：",
}

_NO_LUCK = {
    "ru": (
        "кадр не дотянул",
        "не хватило одного ракурса",
        "сетка была против",
        "фото уходит в архив",
        "свет упал не туда",
    ),
    "en": (
        "the frame didn't make it",
        "one camera angle short",
        "the bracket was against them",
        "the photo goes to the archive",
        "the light fell the wrong way",
    ),
    "zh": (
        "画面差了点",
        "就差一个角度",
        "对阵表不站他这边",
        "照片进了档案库",
        "光线打偏了",
    ),
}

_GRADE = {
    "ru": ((85, "неприлично"), (70, "крепко"), (55, "рабоче"), (0, "на морально-волевых")),
    "en": ((85, "absurd"), (70, "solid"), (55, "decent"), (0, "on sheer willpower")),
    "zh": ((85, "离谱"), (70, "扎实"), (55, "还行"), (0, "全靠意志力")),
}

_BYE_LINE = {
    "ru": "▫️ бай: {f} проходит без боя",
    "en": "▫️ bye: {f} advances without a fight",
    "zh": "▫️ 轮空：{f} 直接晋级",
}
_WIN_PREFIX = {"ru": "✅ победа: ", "en": "✅ winner: ", "zh": "✅ 胜者："}

_PAIR_FMT = {
    "ru": "<b>#{a_slot}</b> {a_score} против <b>#{b_slot}</b> {b_score} — разрыв {gap}. {hype}",
    "en": "<b>#{a_slot}</b> {a_score} vs <b>#{b_slot}</b> {b_score} — gap {gap}. {hype}",
    "zh": "<b>#{a_slot}</b> {a_score} 对阵 <b>#{b_slot}</b> {b_score}——分差 {gap}。{hype}",
}
_TRUMP_FMT = {
    "ru": " Козырь первого — {sa}, второго — {sb}.",
    "en": " First's trump card — {sa}, second's — {sb}.",
    "zh": " 一号的杀手锏——{sa}，二号的——{sb}。",
}
_CORE_FMT = {
    "ru": "<b>#{slot}</b> забирает бой — {verdict} с запасом {gap}.",
    "en": "<b>#{slot}</b> takes the fight — {verdict} with a margin of {gap}.",
    "zh": "<b>#{slot}</b> 拿下这一战——{verdict}，领先 {gap}。",
}
_LOSER_STAT_FMT = {
    "ru": "Проигравшему <b>#{slot}</b> даже {stat} {v} не помогли: {luck}.",
    "en": "Even {stat} {v} couldn't save <b>#{slot}</b>: {luck}.",
    "zh": "<b>#{slot}</b> 就算{stat} {v}也救不了：{luck}。",
}
_STRONG_SEP = {"ru": ", ", "en": ", ", "zh": "、"}
_LOSER_FMT = {
    "ru": "<b>#{slot}</b> уходит без трофея: {luck}.",
    "en": "<b>#{slot}</b> leaves without a trophy: {luck}.",
    "zh": "<b>#{slot}</b> 空手而归：{luck}。",
}

_BYE_POST = {
    "ru": "<b>{title}</b>\n\n▫️ <b>#{slot}</b> проходит дальше без боя: пары не нашлось. Балл у него всё равно {score} — сетка просто подождала.",
    "en": "<b>{title}</b>\n\n▫️ <b>#{slot}</b> advances without a fight: no opponent available. Their score is still {score} — the bracket simply waited.",
    "zh": "<b>{title}</b>\n\n▫️ <b>#{slot}</b> 不战而晋级：没找到对手。分数仍是 {score}——对阵表只是等了一下。",
}
_HEADER_FMT = {
    "ru": "⚔️ <b>СЕТКА СЫГРАНА</b> · {total} фото\n\n🏆 Чемпион: <b>#{slot}</b> · {score} · {tier}\n\nНиже — по постеру на каждый бой и два абзаца: как прошло и почему так.",
    "en": "⚔️ <b>BRACKET COMPLETE</b> · {total} photos\n\n🏆 Champion: <b>#{slot}</b> · {score} · {tier}\n\nBelow: a poster for every fight and two paragraphs — how it went and why.",
    "zh": "⚔️ <b>对阵表已打完</b> · {total} 张照片\n\n🏆 冠军：<b>#{slot}</b> · {score} · {tier}\n\n下面是每场对战的宣传图和两段文字：过程如何，为何如此。",
}

_STRONG_LABEL = {"ru": "💪 Чем берёт: ", "en": "💪 What wins it: ", "zh": "💪 靠什么取胜："}
_STRONG_PAIR_JOIN = {"ru": " и ", "en": " and ", "zh": " 和 "}
_NO_DATA_STRONG = {
    "ru": "данных нет, но харизма на месте",
    "en": "no data, but the charisma is there",
    "zh": "没有数据，但魅力在线",
}
_CHAMP_FOOTER = {
    "ru": "<i>Сетка из {total} фото, победитель — по МОГ. MOG — игра, баллы случайны, не оценка внешности.</i>",
    "en": "<i>A bracket of {total} photos; the winner is decided by MOG. MOG is a game, scores are random, not a looks rating.</i>",
    "zh": "<i>共 {total} 张照片的对阵表，按 MOG 决出胜者。MOG 是游戏，分数随机，不是外貌评价。</i>",
}

_CANCEL = {"ru": "✖️ Отмена", "en": "✖️ Cancel", "zh": "✖️ 取消"}
_DONE_BTN = {"ru": "✅ Готово ({n})", "en": "✅ Done ({n})", "zh": "✅ 完成（{n}）"}
_AGAIN_BTN = {"ru": "🔁 Ещё раз", "en": "🔁 Again", "zh": "🔁 再来一次"}
_CLOSE_BTN = {"ru": "✖️ Закрыть", "en": "✖️ Close", "zh": "✖️ 关闭"}


def _round_title(index: int, total: int, lang: str = "ru") -> str:
    """Название раунда по порядку: ROUND 1, ROUND 2, ... SEMIFINAL, FINAL."""
    if index >= total - 1:
        return _pick(_ROUND_FINAL, lang)
    if index == total - 2:
        return _pick(_ROUND_SEMI, lang)
    return _pick(_ROUND_N, lang).format(n=index + 1)


def build_rounds(items: list[dict]) -> tuple[list[list[tuple]], dict | None]:
    """Сетка строго по порядку items (как расставил человек), без пересева.

    items: [{"slot": 1, "score": 6.1, "tier": "Epic"}, ...] в порядке пар:
    (1,2), (3,4), ... Нечётный хвост получает бай и проходит дальше сам.

    Возвращает (rounds, champion); rounds — список раундов, каждый список матчей
    (a, b, winner), где b=None означает бай.
    """
    field = list(items)
    rounds: list[list[tuple]] = []
    if not field:
        return rounds, None
    while len(field) > 1:
        nxt: list[dict] = []
        matches: list[tuple] = []
        for i in range(0, len(field), 2):
            a = field[i]
            b = field[i + 1] if i + 1 < len(field) else None
            if b is None:
                nxt.append(a)
                matches.append((a, None, a))
                continue
            # Ничья по score — побеждает тот, кто выше в сетке (стабильно).
            winner = a if a["score"] >= b["score"] else b
            nxt.append(winner)
            matches.append((a, b, winner))
        rounds.append(matches)
        field = nxt
    return rounds, field[0]


def _verdict(gap: float, lang: str = "ru") -> str:
    """Короткая добивка в стиле аркадного файтинга (без анимации, только текст)."""
    if gap >= FATALITY_GAP:
        return "💀 <b>FATALITY</b>"
    if gap >= FLAWLESS_GAP:
        return "🔥 <b>FLAWLESS VICTORY</b>"
    return "😮‍💨 <b>PHOTO FINISH</b>"


def _rng(*parts) -> "random.Random":
    """Стабильный рандом: одни и те же фото → одни и те же шутки."""
    import hashlib
    import random

    seed = "|".join(str(p) for p in parts)
    return random.Random(int(hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16], 16))


def _top_stats(p: dict, k: int = 2) -> list[tuple[str, int]]:
    st = p.get("stats") or {}
    if not st:
        return []
    return sorted(st.items(), key=lambda kv: (-kv[1], kv[0]))[:k]


def _grade(v: int, lang: str = "ru") -> str:
    """Как звучит цифра стата по-человечески."""
    for threshold, word in _GRADE.get(lang) or _GRADE["ru"]:
        if v >= threshold:
            return word
    return _GRADE["ru"][-1][1]


def hype_line(a: dict, b: dict, rng: "random.Random", lang: str = "ru") -> str:
    """Подводка к матчу: почему на это стоит смотреть."""
    gap = abs(a["score"] - b["score"])
    if gap >= FATALITY_GAP:
        pool = _HYPE_HUGE
    elif gap <= FLAWLESS_GAP:
        pool = _HYPE_CLOSE
    else:
        pool = _HYPE_MID
    return rng.choice(_pick(pool, lang))


def why_line(
    winner: dict,
    loser: dict,
    rng: "random.Random | None" = None,
    tight: bool = False,
    lang: str = "ru",
) -> str:
    """Почему победил именно он — через разницу статов, а не «повезло»."""
    sw = winner.get("stats") or {}
    sl = loser.get("stats") or {}
    keys = [k for k in sw if k in sl]
    if not keys:
        return ""
    key = max(keys, key=lambda k: (sw[k] - sl[k], sw[k]))
    diff = sw[key] - sl[key]
    if diff <= 0:
        return _pick(_WHY_NONE, lang)
    rng = rng or _rng(key, sw[key], sl[key])
    if tight:
        # Общий балл решился на волоске — «с запасом» тут звучало бы как враньё.
        pool = _WHY_TIGHT
    elif diff >= 25:
        pool = _WHY_TAIL_BIG
    elif diff >= 10:
        pool = _WHY_TAIL_MID
    else:
        pool = _WHY_TAIL_TINY
    stat = (_STAT.get(lang) or _STAT["ru"]).get(key, key)
    return _pick(_WHY_FMT, lang).format(
        stat=stat,
        w=sw[key],
        l=sl[key],
        tail=rng.choice(_pick(pool, lang)),
    )


def _fighter(p: dict | None) -> str:
    if p is None:
        return "—"
    return f"<b>#{p['slot']}</b>"


def match_line(
    a: dict, b: dict | None, w: dict, *, rng=None, lang: str = "ru"
) -> str:
    """Блок матча: пара, подводка, победа, причина победы."""
    if b is None:
        return _pick(_BYE_LINE, lang).format(f=_fighter(a))
    rng = rng or _rng(a.get("hash"), b.get("hash"), a["score"], b["score"])
    gap = abs(a["score"] - b["score"])
    loser = b if w is a else a
    lines = [
        f'🥊 {_fighter(a)} <code>{fmt(a["score"])}</code> '
        f'⚔ {_fighter(b)} <code>{fmt(b["score"])}</code>',
        f"   💬 {hype_line(a, b, rng, lang)}",
        f"   {_pick(_WIN_PREFIX, lang)}{_fighter(w)} · {_verdict(gap, lang)}",
    ]
    why = why_line(w, loser, rng, tight=gap <= FLAWLESS_GAP, lang=lang)
    if why:
        lines.append(f"   {why}")
    return "\n".join(lines)


def verdict_label(gap: float, lang: str = "ru") -> str:
    """Вердикт словами без разметки — для штампа на постере и для подписи."""
    if gap >= FATALITY_GAP:
        return "FATALITY"
    if gap >= FLAWLESS_GAP:
        return "FLAWLESS VICTORY"
    return "PHOTO FINISH"


def top_note(p: dict, lang: str = "ru") -> str:
    """Козырь фото одной строкой: «челюсть 84». Для постера, без emoji."""
    tops = _top_stats(p, 1)
    if not tops:
        return ""
    k, v = tops[0]
    return f"{(_STAT.get(lang) or _STAT['ru']).get(k, k)} {v}"


def _loser_note(loser: dict, rng, lang: str = "ru") -> str:
    """Что стало с проигравшим — вторая половина второго абзаца."""
    tops = _top_stats(loser, 1)
    luck = rng.choice(_pick(_NO_LUCK, lang))
    if tops:
        k, v = tops[0]
        stat = (_STAT.get(lang) or _STAT["ru"]).get(k, k)
        return _pick(_LOSER_STAT_FMT, lang).format(slot=loser["slot"], stat=stat, v=v, luck=luck)
    return _pick(_LOSER_FMT, lang).format(slot=loser["slot"], luck=luck)


def match_post_text(a: dict, b: dict, w: dict, *, rng=None, lang: str = "ru") -> str:
    """Два абзаца про бой — подпись к VS-постеру.

    Абзац 1: кто с кем, баллы, разрыв, козыри обоих.
    Абзац 2: почему победил именно он и что стало с проигравшим.
    Без HTML-заголовков: их добавляет вызывающий код.
    """
    rng = rng or _rng(a.get("hash"), b.get("hash"), a["score"], b["score"])
    gap = abs(a["score"] - b["score"])
    loser = b if w is a else a

    para1 = _pick(_PAIR_FMT, lang).format(
        a_slot=a["slot"],
        a_score=fmt(a["score"]),
        b_slot=b["slot"],
        b_score=fmt(b["score"]),
        gap=fmt(gap),
        hype=hype_line(a, b, rng, lang),
    )
    ta, tb = _top_stats(a, 1), _top_stats(b, 1)
    if ta and tb:
        stat_map = _STAT.get(lang) or _STAT["ru"]
        para1 += _pick(_TRUMP_FMT, lang).format(
            sa=f"{stat_map.get(ta[0][0], ta[0][0])} {ta[0][1]}",
            sb=f"{stat_map.get(tb[0][0], tb[0][0])} {tb[0][1]}",
        )

    core = _pick(_CORE_FMT, lang).format(
        slot=w["slot"],
        verdict=verdict_label(gap, lang),
        gap=fmt(gap),
    )
    why = why_line(w, loser, rng, tight=gap <= FLAWLESS_GAP, lang=lang)
    if why:
        why_txt = why.replace(_pick(_WHY_PREFIX, lang), "").strip()
        if why_txt:
            end_punct = "。" if lang == "zh" else "."
            core += f" {why_txt[0].upper()}{why_txt[1:]}{end_punct}"
    return para1 + "\n\n" + core + " " + _loser_note(loser, rng, lang)


def bye_post(a: dict, title: str, lang: str = "ru") -> str:
    """Бай — не бой, но и о нём надо сказать, иначе лента рвётся."""
    return _pick(_BYE_POST, lang).format(title=title, slot=a["slot"], score=fmt(a["score"]))


def result_header(rounds: list[list[tuple]], champion: dict, *, total: int, lang: str = "ru") -> str:
    """Короткая шапка после FIGHT: дальше идут отдельные посты по боям."""
    return _pick(_HEADER_FMT, lang).format(
        total=total,
        slot=champion["slot"],
        score=fmt(champion["score"]),
        tier=_esc(champion["tier"]),
    )


def path_plain(rounds: list[list[tuple]] | None, champion: dict, lang: str = "ru") -> str:
    """Путь чемпиона без emoji — для постера (DejaVu не рисует эмодзи)."""
    if not rounds:
        return ""
    wins = [m for r in rounds for m in r if m[2] is champion and m[1] is not None]
    if not wins:
        return ""
    avg = sum(abs(m[0]["score"] - m[1]["score"]) for m in wins) / len(wins)
    n = len(wins)
    if lang == "en":
        return f"{n} {'win' if n == 1 else 'wins'} · avg gap {avg:.2f}"
    if lang == "zh":
        return f"{n} 胜 · 平均分差 {avg:.2f}"
    cnt = f"{n} " + _plural(n, "победа", "победы", "побед")
    return f"{cnt} · средний разрыв {avg:.2f}"


def crown_line(champion: dict, lang: str = "ru") -> str:
    """Та же коронная фраза, что в подписи: один сид → один и тот же текст."""
    rng = _rng("crown", champion.get("hash"), champion["score"])
    return rng.choice(_pick(_CROWN, lang))


def _seed_of(rounds: list[list[tuple]]) -> str:
    """Один сид на весь турнир — чтобы повторный FIGHT давал те же шутки."""
    parts = []
    for matches in rounds:
        for a, b, _w in matches:
            parts.append(str(a.get("hash") or f"{a['slot']}:{a['score']}"))
            if b is not None:
                parts.append(str(b.get("hash") or f"{b['slot']}:{b['score']}"))
    return "|".join(sorted(parts))


def rounds_text(rounds: list[list[tuple]], *, total: int, lang: str = "ru") -> str:
    """Весь турнир одним сообщением: раунды, матчи, подводки, добивки."""
    title_tt = _pick(_TT_TITLE, lang)
    if not rounds:
        if lang == "en":
            return f"⚔️ <b>{title_tt}</b>\n\nEmpty — you need at least 2 photos."
        if lang == "zh":
            return f"⚔️ <b>{title_tt}</b>\n\n空——至少需要 2 张照片。"
        return f"⚔️ <b>{title_tt}</b>\n\nПусто — нужно хотя бы 2 фото."
    rng = _rng(_seed_of(rounds))
    head_tail = {"ru": "фото", "en": "photos", "zh": "张照片"}.get(lang, "фото")
    out = [f"⚔️ <b>{title_tt}</b> · {total} {head_tail}", ""]
    for i, matches in enumerate(rounds):
        title = _round_title(i, len(rounds), lang)
        out.append(f"<b>{title} — FIGHT!</b>")
        for a, b, w in matches:
            out.append(match_line(a, b, w, rng=rng, lang=lang))
        out.append("")
    return "\n".join(out).rstrip()


def _plural(n: int, one: str, few: str, many: str) -> str:
    """Русское склонение: 1 победа / 2 победы / 5 побед."""
    if n % 10 == 1 and n % 100 != 11:
        return one
    if n % 10 in (2, 3, 4) and n % 100 not in (12, 13, 14):
        return few
    return many


def _path_line(rounds: list[list[tuple]] | None, champion: dict, lang: str = "ru") -> str:
    """Путь чемпиона: сколько боёв, сколько баёв, средний разрыв."""
    if not rounds:
        return ""
    wins = [m for r in rounds for m in r if m[2] is champion and m[1] is not None]
    byes = [m for r in rounds for m in r if m[2] is champion and m[1] is None]
    if not wins:
        return ""
    avg = sum(abs(m[0]["score"] - m[1]["score"]) for m in wins) / len(wins)
    n = len(wins)
    if lang == "en":
        tail = ""
        if byes:
            nb = len(byes)
            tail = f" · {nb} {'bye' if nb == 1 else 'byes'}"
        cnt = f"{n} {'win' if n == 1 else 'wins'}"
        return f"🛣 Path: {cnt}{tail} · average gap {avg:.2f}"
    if lang == "zh":
        tail = f" · {len(byes)} 轮空" if byes else ""
        return f"🛣 晋级之路：{n} 胜{tail} · 平均分差 {avg:.2f}"
    tail = ""
    if byes:
        tail = f" · {len(byes)} " + _plural(len(byes), "бай", "бая", "баёв")
    cnt = f"{n} " + _plural(n, "победа", "победы", "побед")
    return f"🛣 Путь: {cnt}{tail} · средний разрыв {avg:.2f}"


def champion_text(
    champion: dict,
    *,
    total: int,
    rounds: list[list[tuple]] | None = None,
    lang: str = "ru",
) -> str:
    """Финальный блок: кто взял корону и ЧЕМ он хорош."""
    stat_map = _STAT.get(lang) or _STAT["ru"]
    tops = _top_stats(champion, 2)
    if tops:
        pairs = _pick(_STRONG_PAIR_JOIN, lang).join(f"{stat_map.get(k, k)} {v}" for k, v in tops)
        grades = {_grade(v, lang) for _, v in tops}
        # Одинаковая оценка у обоих статов — не повторяем слово дважды.
        if len(grades) == 1 and len(tops) > 1:
            strong = f"{pairs} — {_grade(tops[0][1], lang)}"
        elif lang == "zh":
            strong = "、".join(
                f"{stat_map.get(k, k)} {v}（{_grade(v, lang)}）" for k, v in tops
            )
        else:
            strong = _STRONG_SEP.get(lang, ", ").join(
                f"{stat_map.get(k, k)} {v} ({_grade(v, lang)})" for k, v in tops
            )
    else:
        strong = _pick(_NO_DATA_STRONG, lang)
    rng = _rng("crown", champion.get("hash"), champion["score"])
    lines = [
        f"🏆 <b>CHAMPION</b> · {_fighter(champion)}",
        f"<b>{fmt(champion['score'])}</b> · {_esc(champion['tier'])}",
        "",
        _pick(_STRONG_LABEL, lang) + strong,
    ]
    path = _path_line(rounds, champion, lang)
    if path:
        lines.append(path)
    lines += [
        "",
        f"👑 {rng.choice(_pick(_CROWN, lang))}",
        "",
        _pick(_CHAMP_FOOTER, lang).format(total=total),
    ]
    return "\n".join(lines)


def result_text(
    rounds: list[list[tuple]], champion: dict, *, total: int, lang: str = "ru"
) -> str:
    """Раунды + чемпион одним текстом (для одного сообщения без анимации)."""
    return (
        rounds_text(rounds, total=total, lang=lang)
        + "\n\n"
        + champion_text(champion, total=total, rounds=rounds, lang=lang)
    )


# ---------------------------------------------------------------- клавиатуры
def slots_keyboard(n: int, picked: int | None = None, lang: str = "ru"):
    """Кнопки слотов 1..n. Нажал один — подсветился, нажал второй — свап."""
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    rows: list[list] = []
    row: list = []
    for i in range(1, n + 1):
        mark = f"[{i}]" if picked == i else str(i)
        row.append(
            InlineKeyboardButton(text=mark, callback_data=f"tt:pick:{i}")
        )
        if len(row) == 4:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    rows.append(
        [
            InlineKeyboardButton(text="⚔️ FIGHT", callback_data="tt:fight"),
            InlineKeyboardButton(text=_pick(_CANCEL, lang), callback_data="tt:cancel"),
        ]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def collect_keyboard(n: int, lang: str = "ru"):
    """Панель сбора: «Готово» активна, когда есть минимум 2 фото."""
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    rows = []
    if n >= MIN_PHOTOS:
        rows.append(
            [
                InlineKeyboardButton(
                    text=_pick(_DONE_BTN, lang).format(n=n), callback_data="tt:done"
                )
            ]
        )
    rows.append(
        [InlineKeyboardButton(text=_pick(_CANCEL, lang), callback_data="tt:cancel")]
    )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def collect_text(n: int, lang: str = "ru") -> str:
    """Текст панели сбора. Мелкий, без простыни."""
    left = MAX_PHOTOS - n
    title_tt = _pick(_TT_TITLE, lang)
    if n == 0:
        if lang == "en":
            return (
                f"🏟 <b>{title_tt}</b>\n\n"
                f"Send up to {MAX_PHOTOS} photos — as an album or one by one.\n"
                "📎 On your phone: paperclip → “Photo”/“Gallery”, you can pick several at once.\n"
                "Then you'll arrange the pairs and start the bracket."
            )
        if lang == "zh":
            return (
                f"🏟 <b>{title_tt}</b>\n\n"
                f"最多发 {MAX_PHOTOS} 张照片——可以相册形式或一张一张发。\n"
                "📎 手机上：回形针 →「照片」/「图库」，可以一次选多张。\n"
                "然后排列对阵并开始比赛。"
            )
        return (
            f"🏟 <b>{title_tt}</b>\n\n"
            f"Кидай до {MAX_PHOTOS} фото — альбомом или по одному.\n"
            "📎 С телефона: скрепка → «Фото»/«Галерея», можно выбрать сразу несколько.\n"
            "Потом расставишь пары и запустишь сетку."
        )
    if lang == "en":
        tail = f"You can add {left} more." if left else "Enough — tap “Done”."
        return f"🏟 <b>{title_tt}</b>\n\n📥 Collected: <b>{n}/{MAX_PHOTOS}</b>. {tail}"
    if lang == "zh":
        tail = f"还能再加 {left} 张。" if left else "够了——点「完成」。"
        return f"🏟 <b>{title_tt}</b>\n\n📥 已收集：<b>{n}/{MAX_PHOTOS}</b>。{tail}"
    tail = f"Можно ещё {left}." if left else "Хватит — жми «Готово»."
    return f"🏟 <b>{title_tt}</b>\n\n📥 Собрано: <b>{n}/{MAX_PHOTOS}</b>. {tail}"


def panel_text(n: int, picked: int | None, lang: str = "ru") -> str:
    """Панель распределения: что за порядок и что делать дальше."""
    if lang == "en":
        hint = (
            f"Slot <b>{picked}</b> selected — tap a second one to swap them."
            if picked
            else "Tap two numbers to swap them. Pairs: (1,2), (3,4)…"
        )
        return (
            f"🎛 <b>Seeding</b> · {n} photos\n\n{hint}\n\n"
            "Photos are numbered in the same order as in the album below. "
            "An odd tail gets a bye."
        )
    if lang == "zh":
        hint = (
            f"已选槽位 <b>{picked}</b>——再点第二个即可交换。"
            if picked
            else "点两个编号即可交换位置。对阵：(1,2)、(3,4)…"
        )
        return (
            f"🎛 <b>排位</b> · {n} 张照片\n\n{hint}\n\n"
            "照片编号与下方相册顺序一致。奇数时最后一位轮空。"
        )
    hint = (
        f"Выбран слот <b>{picked}</b> — жми второй, чтобы поменять их местами."
        if picked
        else "Жми два номера, чтобы поменять их местами. Пары: (1,2), (3,4)…"
    )
    return (
        f"🎛 <b>Расстановка</b> · {n} фото\n\n{hint}\n\n"
        "Фото пронумерованы в том же порядке, что в альбоме ниже. "
        "Нечётный хвост получает бай."
    )


def fight_keyboard(lang: str = "ru"):
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=_pick(_AGAIN_BTN, lang), callback_data="tt:reset")],
            [InlineKeyboardButton(text=_pick(_CLOSE_BTN, lang), callback_data="tt:cancel")],
        ]
    )
