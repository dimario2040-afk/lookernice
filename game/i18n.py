"""Локализация MOG: RU / EN / 中文.

MVP покрывает основной пользовательский путь: /start, согласие, карточка,
кнопки, реролл, сторис, пейволл, /buy, /lang, предсказания и VLM-ответы.
Второстепенные групповые флоу (арена/турнир/дуэли) пока остаются на RU.
"""
from __future__ import annotations

LANGS = ("ru", "en", "zh")
DEFAULT_LANG = "ru"
LANG_LABELS = {
    "ru": "🇷🇺 Русский",
    "en": "🇬🇧 English",
    "zh": "🇨🇳 中文",
}


def normalize_lang(code: str | None) -> str:
    raw = (code or "").strip().lower().replace("_", "-")
    if not raw:
        return DEFAULT_LANG
    if raw.startswith("zh"):
        return "zh"
    if raw.startswith(("ru", "uk", "be", "kk", "ky", "uz", "tg", "hy", "az", "ka")):
        return "ru"
    if raw.startswith("en"):
        return "en"
    # Неизвестный язык — английский (международная аудитория), пустой — русский.
    return "en"


def _t(lang: str, ru: str, en: str, zh: str) -> str:
    if lang == "en":
        return en
    if lang == "zh":
        return zh
    return ru


def t(lang: str, key: str, **kwargs) -> str:
    """Строка по ключу с подстановкой {placeholder}. Fallback — русский."""
    table = _T.get(key)
    if table is None:
        return key
    val = table.get(lang) or table.get(DEFAULT_LANG) or next(iter(table.values()), key)
    try:
        return val.format(**kwargs) if kwargs else val
    except Exception:  # noqa: BLE001 — не роняем текст из-за кривого плейсхолдера
        return val


def product_title(lang: str, key: str, fallback: str = "") -> str:
    """Локализованное название товара Stars."""
    title = _PRODUCTS.get(lang, {}).get(key) or _PRODUCTS.get("en", {}).get(key)
    return title or fallback or key


def disclaimer(lang: str) -> str:
    return t(lang, "disclaimer")


def punchline(lang: str, idx: int) -> str:
    lines = _PUNCHLINES.get(lang) or _PUNCHLINES[DEFAULT_LANG]
    return lines[idx % len(lines)]


# ------------------------------------------------------------------ строки

_T: dict[str, dict[str, str]] = {
    "mog_label": {"ru": "МОГ", "en": "MOG", "zh": "MOG"},
    "btn_check_friend": {"ru": "🔍 Проверь друга", "en": "🔍 Check a friend", "zh": "🔍 测测朋友"},
    "share_text": {"ru": "Узнай свой МОГ 👇", "en": "Find out your MOG 👇", "zh": "看看你的 MOG 👇"},
    "btn_add_to_chat": {"ru": "➕ Добавить в чат", "en": "➕ Add to chat", "zh": "➕ 添加到群聊"},
    "btn_tournament": {"ru": "🏟 Тестовый турнир", "en": "🏟 Test tournament", "zh": "🏟 测试锦标赛"},
    "btn_language": {"ru": "🌐 Язык / Language", "en": "🌐 Language / Язык", "zh": "🌐 语言 / Language"},
    "btn_send_photo": {"ru": "📸 Скинуть фото", "en": "📸 Send photo", "zh": "📸 发照片"},
    "welcome": {
        "ru": (
            "💀 <b>MOG — узнай свой балл.</b>\n\n"
            "📸 Кинь фото (скрепка → «Фото» или файлом): верну карточку "
            "с <b>МОГ-баллом</b>, тиром и жёстким вердиктом.\n"
            "🔒 Фото не записываю на диск и не храню в базе — только балл и хэш.\n"
            "✅ Перед первым фото попрошу подтвердить 18+ и согласие.\n\n"
            "⚔️ <code>/mog @друг</code> — публичный батл в чате.\n"
            "🎰 3 бесплатных ролла в день.\n\n"
            "🔞 18+ · балл выдуманный, это не оценка внешности. "
            "Правила — /legal, стереть — /forget."
        ),
        "en": (
            "💀 <b>MOG — find out your score.</b>\n\n"
            "📸 Send a photo (paperclip → Photo, or as a file): you'll get a card "
            "with your <b>MOG score</b>, tier and a savage verdict.\n"
            "🔒 I don't write photos to disk or keep them in the database — only the score and a hash.\n"
            "✅ Before your first photo I'll ask you to confirm 18+ and consent.\n\n"
            "⚔️ <code>/mog @friend</code> — public battle in chat.\n"
            "🎰 3 free rolls a day.\n\n"
            "🔞 18+ · the score is made up, not an appearance rating. "
            "Rules — /legal, erase — /forget."
        ),
        "zh": (
            "💀 <b>MOG — 测测你的分数。</b>\n\n"
            "📸 发一张照片（回形针 → 照片，或文件）：你会得到一张带有 <b>MOG 分数</b>、"
            "等级和毒舌点评的卡片。\n"
            "🔒 我不会把照片写入磁盘或保存在数据库中——只保存分数和哈希。\n"
            "✅ 第一次发照片前，需要确认 18+ 并同意处理数据。\n\n"
            "⚔️ <code>/mog @好友</code> — 在群里发起公开对决。\n"
            "🎰 每天 3 次免费抽取。\n\n"
            "🔞 18+ · 分数是随机虚构的，不是外貌评价。"
            "规则 — /legal，删除数据 — /forget。"
        ),
    },
    "welcome_ref_note": {
        "ru": "\n\n🎁 <b>+1 ролл за приглашение</b> уже начислен — пришли фото и забери свой МОГ.",
        "en": "\n\n🎁 <b>+1 roll for the invite</b> is already on your account — send a photo to claim your MOG.",
        "zh": "\n\n🎁 <b>邀请奖励 +1 次抽取</b>已到账——发张照片领取你的 MOG。",
    },
    "send_photo_hint": {
        "ru": "📸 Жми <b>«Скинуть фото»</b> ниже — откроется выбор снимка. Или просто отправь фото в чат (скрепка 📎 → «Фото»).",
        "en": "📸 Tap <b>“Send photo”</b> below to open the picker. Or just send a photo in chat (paperclip 📎 → Photo).",
        "zh": "📸 点下面的 <b>「发照片」</b> 打开相册；也可以直接在聊天里发照片（回形针 📎 → 照片）。",
    },
    "consent_header": {
        "ru": "🔞 <b>Перед первым замером — подтверди согласие.</b>",
        "en": "🔞 <b>Before your first roll — please confirm.</b>",
        "zh": "🔞 <b>第一次抽取前，请先确认同意。</b>",
    },
    "consent_button": {
        "ru": "✅ Мне 18+, я согласен",
        "en": "✅ I'm 18+, I agree",
        "zh": "✅ 我已满 18 岁，同意",
    },
    "consent_hint": {
        "ru": "\n\n👇 Нажми кнопку — сразу пришлю карточку.",
        "en": "\n\n👇 Tap the button — I'll send the card right away.",
        "zh": "\n\n👇 点击按钮，马上给你卡片。",
    },
    "consent_short": {
        "ru": (
            "Нажимая кнопку ниже, ты подтверждаешь, что тебе <b>18+</b>, и даёшь "
            "<b>согласие на обработку персональных данных</b> (изображение лица, "
            "Telegram-id, имя/username) <b>только для этой игры</b>: расчёт игрового "
            "балла «МОГ», баттлы и рейтинг.\n\n"
            "• Фото <b>не записывается на диск и не хранится в базе</b>: байты живут "
            "в оперативной памяти до 15 минут (для кнопок «Подробный разбор»/«Реролл») "
            "и удаляются. Остаётся только необратимый хеш.\n"
            "• Для текста фото отправляется во внешние нейросети — возможна "
            "<b>трансграничная передача</b>.\n"
            "• Данные игры (id, имя, баллы, платежи) и резервные копии хранятся на "
            "серверах за пределами РФ (Render, Cloudflare).\n"
            "• Балл выдуманный, это не оценка внешности.\n"
            "• Отозвать согласие и удалить данные — /forget или напиши в поддержку."
        ),
        "en": (
            "By tapping the button below you confirm you are <b>18+</b> and give "
            "<b>consent to the processing of personal data</b> (face image, Telegram ID, "
            "name/username) <b>solely for this game</b>: calculating the game score "
            "“MOG”, battles and the leaderboard.\n\n"
            "• Photos are <b>not written to disk or stored in the database</b>: bytes live "
            "in RAM for up to 15 minutes (needed for the “Full breakdown”/“Reroll” buttons) "
            "and are then deleted. Only an irreversible hash remains.\n"
            "• To generate text the photo is sent to external neural networks — "
            "<b>cross-border transfer</b> is possible.\n"
            "• Game data (ID, name, scores, payments) and backups are stored on servers "
            "outside Russia (Render, Cloudflare).\n"
            "• The score is fictional and is not an appearance rating.\n"
            "• Withdraw consent and delete data — /forget or contact support."
        ),
        "zh": (
            "点击下方按钮即表示你确认已满 <b>18 岁</b>，并同意你的<b>个人数据</b>"
            "（面部图像、Telegram ID、姓名/用户名）<b>仅用于本游戏</b>：计算游戏分数"
            "「MOG」、对战和排行榜。\n\n"
            "• 照片<b>不会写入磁盘，也不会保存在数据库中</b>：字节仅在内存中保留最多 15 分钟"
            "（用于「详细分析」/「重抽」按钮），随后删除。仅保留不可逆的哈希。\n"
            "• 为生成文字，照片会发送到外部神经网络——可能涉及<b>跨境传输</b>。\n"
            "• 游戏数据（ID、姓名、分数、支付记录）和备份存储在俄罗斯境外的服务器上"
            "（Render、Cloudflare）。\n"
            "• 分数为虚构，不是外貌评价。\n"
            "• 撤回同意并删除数据——发送 /forget 或联系客服。"
        ),
    },
    "consent_ok": {"ru": "✅ Согласие принято", "en": "✅ Consent accepted", "zh": "✅ 已同意"},
    "consent_other": {
        "ru": "Это согласие для другого пользователя.",
        "en": "This consent belongs to another user.",
        "zh": "这个确认属于其他用户。",
    },
    "consent_expired": {
        "ru": "Фото уже устарело — пришли его ещё раз.",
        "en": "The photo has expired — send it again.",
        "zh": "照片已过期——请重新发送。",
    },
    "no_face": {
        "ru": (
            "🙈 Лица не вижу — МОГать нечего.\n"
            "Скрины документов, котов и пейзажей не оцениваю: пришли селфи или фото, "
            "где человека видно."
        ),
        "en": (
            "🙈 No face detected — nothing to MOG.\n"
            "I don't rate documents, cats or landscapes: send a selfie or a photo "
            "where a person is visible."
        ),
        "zh": (
            "🙈 没看到人脸——没法测 MOG。\n"
            "不评价文档截图、猫和风景：请发自拍或能看到人的照片。"
        ),
    },
    "photo_footer": {
        "ru": "😏 Перешли другу — пусть тоже узнает правду",
        "en": "😏 Forward to a friend — let them learn the truth",
        "zh": "😏 转发给朋友，让他也知道真相",
    },
    "photo_fallback": {
        "ru": "Не разглядел по-простому — жми, разъебу по-полной 👇",
        "en": "Couldn't keep it simple — tap for the full roast 👇",
        "zh": "简单版没看出来——点下面看完整毒舌 👇",
    },
    "card_send_friend": {
        "ru": "😏 Печать стоит — кинь другу",
        "en": "😏 Stamp is set — send it to a friend",
        "zh": "😏 盖章完成——发给朋友",
    },
    "battle_draw": {
        "ru": "🤝 <b>НИЧЬЯ</b> · {you} vs {foe}",
        "en": "🤝 <b>DRAW</b> · {you} vs {foe}",
        "zh": "🤝 <b>平局</b> · {you} vs {foe}",
    },
    "battle_win": {
        "ru": "👑 <b>ПОБЕДА</b> над {foe} · {you} vs {foe_score} (+{gap})",
        "en": "👑 <b>WIN</b> over {foe} · {you} vs {foe_score} (+{gap})",
        "zh": "👑 <b>胜利</b>，击败 {foe} · {you} vs {foe_score}（+{gap}）",
    },
    "battle_lose": {
        "ru": "💀 <b>ПРОИГРЫШ</b> от {foe} · {you} vs {foe_score} (-{gap})",
        "en": "💀 <b>LOSS</b> to {foe} · {you} vs {foe_score} (-{gap})",
        "zh": "💀 <b>失败</b>，输给 {foe} · {you} vs {foe_score}（-{gap}）",
    },
    "battle_tail": {
        "ru": "😏 Табло на картинке — перешли в чат",
        "en": "😏 Scoreboard is on the image — forward it to chat",
        "zh": "😏 计分板在图上——转发到群里",
    },
    "btn_duel_link": {"ru": "⚔️ Сразиться (ссылка)", "en": "⚔️ Duel (link)", "zh": "⚔️ 发起对决（链接）"},
    "btn_arena_quick": {"ru": "🏆 Общий баттл", "en": "🏆 Group battle", "zh": "🏆 群雄混战"},
    "btn_duel_new": {"ru": "⚔️ Дуэль 1×1 в чате", "en": "⚔️ 1v1 duel in chat", "zh": "⚔️ 群内 1v1 对决"},
    "btn_reroll_free": {"ru": "🔄 Ещё раз — бесплатно 🎁", "en": "🔄 Reroll — free 🎁", "zh": "🔄 再抽一次 — 免费 🎁"},
    "btn_reroll_paid": {"ru": "🔄 Ещё раз — 15 ⭐", "en": "🔄 Reroll — 15 ⭐", "zh": "🔄 再抽一次 — 15 ⭐"},
    "btn_studio_free": {"ru": "🎨 Студия — бесплатно 🎁", "en": "🎨 Studio — free 🎁", "zh": "🎨 修图 — 免费 🎁"},
    "btn_studio_paid": {"ru": "🎨 Студия — 35 ⭐", "en": "🎨 Studio — 35 ⭐", "zh": "🎨 修图 — 35 ⭐"},
    "btn_gift": {"ru": "🎁 Подарить", "en": "🎁 Gift", "zh": "🎁 送礼物"},
    "btn_story": {"ru": "🖼 Карточка в сторис (+1 ролл)", "en": "🖼 Story card (+1 roll)", "zh": "🖼 生成快拍卡片（+1 次）"},
    "btn_full_roast": {"ru": "📊 Подробный разбор", "en": "📊 Full breakdown", "zh": "📊 详细分析"},
    "btn_weakspots": {"ru": "🎯 Слабые места (неон)", "en": "🎯 Weak spots (neon)", "zh": "🎯 弱点（霓虹）"},
    "btn_metrics": {"ru": "🧬 Замеры (тех)", "en": "🧬 Metrics (tech)", "zh": "🧬 数据（技术）"},
    "crit_used_line": {
        "ru": "💎 <b>Крит-токен использован:</b> гарантированный Mythic!",
        "en": "💎 <b>Crit token used:</b> guaranteed Mythic!",
        "zh": "💎 <b>暴击券已使用：</b>必出 Mythic！",
    },
    "dev_note_line": {
        "ru": "🛠 Режим разработчика: анлим, роллы не списываются",
        "en": "🛠 Developer mode: unlimited, no rolls deducted",
        "zh": "🛠 开发者模式：无限次数，不扣次数",
    },
    "prediction_line": {
        "ru": "\n🎄 <b>Предсказание на {year}:</b> {text}",
        "en": "\n🎄 <b>New Year {year} prediction:</b> {text}",
        "zh": "\n🎄 <b>{year} 新年预言：</b>{text}",
    },
    "streak_2": {
        "ru": "\n🔥 Стрик {streak} дн. подряд. Завтра третий — и он даёт MYTHIC.",
        "en": "\n🔥 {streak}-day streak. Tomorrow is the third — that's MYTHIC.",
        "zh": "\n🔥 连续 {streak} 天。明天第三天——直接 MYTHIC。",
    },
    "streak_3": {
        "ru": "\n🔥 Стрик {streak} дн. подряд — <b>MYTHIC</b>. Не рви серию.",
        "en": "\n🔥 {streak}-day streak — <b>MYTHIC</b>. Don't break it.",
        "zh": "\n🔥 连续 {streak} 天 — <b>MYTHIC</b>。别中断！",
    },
    "reroll_line": {
        "ru": "🔄 Реролл: было {prev} → стало <b>{score}</b> {arrow}",
        "en": "🔄 Reroll: was {prev} → now <b>{score}</b> {arrow}",
        "zh": "🔄 重抽：从 {prev} → <b>{score}</b> {arrow}",
    },
    "reroll_wait": {
        "ru": "🧠 Пересчитываю судьбу после реролла…",
        "en": "🧠 Recalculating your fate after the reroll…",
        "zh": "🧠 正在重新计算命运…",
    },
    "reroll_new_verdict_tail": {
        "ru": "🎲 <b>МОГ {score} · {tier}</b> — новый вердикт после реролла",
        "en": "🎲 <b>MOG {score} · {tier}</b> — new verdict after the reroll",
        "zh": "🎲 <b>MOG {score} · {tier}</b> — 重抽后的新点评",
    },
    "reroll_fallback": {
        "ru": "🔄 Реролл: было {prev} → стало {score} ({tier})",
        "en": "🔄 Reroll: was {prev} → now {score} ({tier})",
        "zh": "🔄 重抽：从 {prev} → {score}（{tier}）",
    },
    "reroll_vlm_context": {
        "ru": (
            "Это платный переролл того же фото. Новый МОГ: {score} ({tier}), было {prev}. "
            "Перепиши разбор ЗАНОВО в настроении нового тира: для Common/Rare — дружеский подкол, "
            "для Epic — уверенное «почти топ», для Legendary/Mythic — восторг и возвышение. "
            "Не упоминай цифры, баллы, переролл и прошлый разбор. Не повторяй формулировки."
        ),
        "en": (
            "This is a paid reroll of the same photo. New MOG: {score} ({tier}), was {prev}. "
            "Rewrite the description FRESH in the mood of the new tier: Common/Rare — friendly roast, "
            "Epic — confident 'almost top', Legendary/Mythic — hype and praise. "
            "Do not mention numbers, scores, reroll or the previous description. Do not repeat wording."
        ),
        "zh": (
            "这是同一张照片的付费重抽。新的 MOG：{score}（{tier}），之前是 {prev}。"
            "请按新等级的氛围重新写点评：Common/Rare——友好调侃；Epic——自信的「接近顶尖」；"
            "Legendary/Mythic——夸赞和吹捧。不要提数字、分数、重抽或之前的点评，不要重复措辞。"
        ),
    },
    "story_caption": {
        "ru": "1080×1920 — ровно под сторис. Сохрани и выложи.",
        "en": "1080×1920 — made for Stories. Save and post.",
        "zh": "1080×1920——专为快拍设计，保存后发布。",
    },
    "story_bonus_line": {
        "ru": "🎁 <b>+1 бонусный ролл</b> за карточку в сторис — уже на счету!",
        "en": "🎁 <b>+1 bonus roll</b> for the story card — already added!",
        "zh": "🎁 <b>快拍卡片 +1 次奖励</b>已到账！",
    },
    "story_share_text": {
        "ru": "Мой МОГ {score} · {tier}. А твой?",
        "en": "My MOG is {score} · {tier}. What's yours?",
        "zh": "我的 MOG 是 {score} · {tier}，你的呢？",
    },
    "story_btn_forward": {"ru": "↗️ Переслать другу", "en": "↗️ Forward to a friend", "zh": "↗️ 转发给朋友"},
    "story_btn_file": {"ru": "📥 Файлом (без сжатия)", "en": "📥 As file (no compression)", "zh": "📥 文件（不压缩）"},
    "story_empty": {
        "ru": "📸 Карточку собираю из последнего разбора: пришли фото — и она появится под результатом.",
        "en": "📸 I build the card from your last roll: send a photo and it will appear under the result.",
        "zh": "📸 卡片来自你上一次抽取：发张照片，结果下面就会出现卡片。",
    },
    "story_error": {
        "ru": "🖼 Не смог собрать карточку — попробуй ещё раз.",
        "en": "🖼 Couldn't build the card — try again.",
        "zh": "🖼 生成卡片失败——请再试一次。",
    },
    "paywall_text": {
        "ru": (
            "🎰 <b>Бесплатные роллы на сегодня кончились.</b>\n\n"
            "Завтра будет ещё 3 — или продолжай сейчас за Telegram Stars ⭐:\n"
            "• 5 роллов — 25 ⭐\n• 25 роллов — 99 ⭐\n• 100 роллов — 299 ⭐\n\n"
            "Оплаченные роллы не сгорают и тратятся после бесплатных."
        ),
        "en": (
            "🎰 <b>You're out of free rolls for today.</b>\n\n"
            "3 more tomorrow — or keep rolling now with Telegram Stars ⭐:\n"
            "• 5 rolls — 25 ⭐\n• 25 rolls — 99 ⭐\n• 100 rolls — 299 ⭐\n\n"
            "Paid rolls never expire and are used after free ones."
        ),
        "zh": (
            "🎰 <b>今天的免费次数用完了。</b>\n\n"
            "明天还有 3 次——或者现在用 Telegram Stars 继续 ⭐：\n"
            "• 5 次 — 25 ⭐\n• 25 次 — 99 ⭐\n• 100 次 — 299 ⭐\n\n"
            "购买的次数不会过期，会在免费次数用完后扣除。"
        ),
    },
    "paywall_btn_5": {"ru": "🎒 5 роллов — 25 ⭐", "en": "🎒 5 rolls — 25 ⭐", "zh": "🎒 5 次 — 25 ⭐"},
    "paywall_btn_25": {"ru": "🎁 25 роллов — 99 ⭐ (выгоднее)", "en": "🎁 25 rolls — 99 ⭐ (best value)", "zh": "🎁 25 次 — 99 ⭐（更划算）"},
    "paywall_btn_100": {"ru": "👑 100 роллов — 299 ⭐", "en": "👑 100 rolls — 299 ⭐", "zh": "👑 100 次 — 299 ⭐"},
    "paywall_btn_nye": {
        "ru": "🎄 Новогодний пак: 25 роллов + крит — 99 ⭐",
        "en": "🎄 New Year pack: 25 rolls + crit — 99 ⭐",
        "zh": "🎄 新年礼包：25 次 + 暴击券 — 99 ⭐",
    },
    "buy_head_default": {
        "ru": "🛒 <b>Магазин MOG</b>\nОплата в Telegram Stars ⭐. Роллы — на случай, когда 3 бесплатных мало.",
        "en": "🛒 <b>MOG Shop</b>\nPay with Telegram Stars ⭐. Rolls — for when 3 free ones aren't enough.",
        "zh": "🛒 <b>MOG 商店</b>\n使用 Telegram Stars 支付 ⭐。次数不够用时可以购买。",
    },
    "buy_head_nye": {
        "ru": "🛒 <b>Магазин MOG</b>\nОплата в Telegram Stars ⭐. 🎄 Новогодний сезон {year}: сезонный пак доступен до 8 января.",
        "en": "🛒 <b>MOG Shop</b>\nPay with Telegram Stars ⭐. 🎄 New Year season {year}: seasonal pack available until Jan 8.",
        "zh": "🛒 <b>MOG 商店</b>\n使用 Telegram Stars 支付 ⭐。🎄 {year} 新年季：节日礼包限时到 1 月 8 日。",
    },
    "help": {
        "ru": (
            "Как получить охуительный результат:\n"
            "1. Фото при дневном свете, камера на уровне глаз\n"
            "2. Нейтральное лицо, губы сомкнуты\n"
            "3. Без очков, кепок, фильтров и жёсткого ракурса снизу\n\n"
            "Просто отправь фото в чат 👇\n\n"
            "⚔️ Батл: ответь на сообщение и напиши /mog — или /mog без ответа (открытый вызов).\n"
            "🏆 Арена до 8: /arena в группе.\n"
            "🏟 Тестовый турнир (соло, до 8 фото): /tournament в личке со мной.\n"
            "🖼 Карточка в сторис (1080×1920): /card — +1 ролл в день.\n"
            "👑 Топ чата: /king.\n"
            "🌐 Язык: /lang.\n"
            "🧹 Забыть мои баллы и согласие: /forget.\n"
            "🔞 18+ · правила — /legal"
        ),
        "en": (
            "How to get the best result:\n"
            "1. Photo in daylight, camera at eye level\n"
            "2. Neutral face, lips closed\n"
            "3. No glasses, caps, filters or harsh low-angle shots\n\n"
            "Just send a photo to the chat 👇\n\n"
            "⚔️ Battle: reply to a message and type /mog — or /mog without a reply (open challenge).\n"
            "🏆 Arena up to 8: /arena in a group.\n"
            "🏟 Test tournament (solo, up to 8 photos): /tournament in my DM.\n"
            "🖼 Story card (1080×1920): /card — +1 roll per day.\n"
            "👑 Chat top: /king.\n"
            "🌐 Language: /lang.\n"
            "🧹 Forget my scores and consent: /forget.\n"
            "🔞 18+ · rules — /legal"
        ),
        "zh": (
            "怎样得到最好的结果：\n"
            "1. 白天自然光，镜头与眼睛同高\n"
            "2. 表情自然，嘴唇闭合\n"
            "3. 不戴眼镜/帽子，不用滤镜，别低角度仰拍\n\n"
            "直接把照片发到聊天里 👇\n\n"
            "⚔️ 对决：回复消息输入 /mog——或直接 /mog（公开挑战）。\n"
            "🏆 最多 8 人群战：在群里发送 /arena。\n"
            "🏟 测试锦标赛（单人，最多 8 张照片）：私聊我发送 /tournament。\n"
            "🖼 快拍卡片（1080×1920）：/card —— 每天 +1 次。\n"
            "👑 群内排行：/king。\n"
            "🌐 语言：/lang。\n"
            "🧹 删除分数和同意记录：/forget。\n"
            "🔞 18+ · 规则 — /legal"
        ),
    },
    "other_text": {
        "ru": (
            "Я понимаю только <b>фото</b>: пришли снимок — верну МОГ-балл и вердикт 📸\n\n"
            "Удалить свои данные: /forget · Правила и согласие: /legal · "
            "Помощь: /help · Жалоба владельцу: /report текст"
        ),
        "en": (
            "I only understand <b>photos</b>: send a pic — I'll return a MOG score and a verdict 📸\n\n"
            "Delete your data: /forget · Rules & consent: /legal · "
            "Help: /help · Report to owner: /report text"
        ),
        "zh": (
            "我只看得懂<b>照片</b>：发张图——还你 MOG 分数和点评 📸\n\n"
            "删除数据：/forget · 规则与同意：/legal · 帮助：/help · 向站长举报：/report 内容"
        ),
    },
    "lang_menu": {
        "ru": "🌐 Выбери язык / Choose language / 选择语言:",
        "en": "🌐 Choose language / Выбери язык / 选择语言:",
        "zh": "🌐 选择语言 / Choose language / Выбери язык:",
    },
    "lang_set": {
        "ru": "✅ Язык: Русский",
        "en": "✅ Language: English",
        "zh": "✅ 语言：中文",
    },
    "report_usage": {
        "ru": "Напиши так: <code>/report что случилось</code> — передам владельцу.\nУдалить свои данные: /forget · правила: /legal",
        "en": "Write: <code>/report what happened</code> — I'll forward it to the owner.\nDelete your data: /forget · rules: /legal",
        "zh": "请写：<code>/report 发生了什么</code>——我会转告站长。\n删除数据：/forget · 规则：/legal",
    },
    "report_sent": {
        "ru": "✅ Принято, передал владельцу.",
        "en": "✅ Got it, forwarded to the owner.",
        "zh": "✅ 已收到，已转告站长。",
    },
    "report_fail": {
        "ru": "Не смог доставить обращение. Попробуй позже.",
        "en": "Couldn't deliver your report. Try again later.",
        "zh": "举报发送失败，请稍后再试。",
    },
    "disclaimer": {
        "ru": "MOG — развлекательная игра. Балл генерируется случайно, не является научной, медицинской или объективной оценкой внешности.",
        "en": "MOG is an entertainment game. The score is generated randomly and is not a scientific, medical or objective evaluation of appearance.",
        "zh": "MOG 是娱乐游戏。分数随机生成，不是对外貌的科学、医学或客观评价。",
    },
    "share_footer": {
        "ru": "18+ · балл выдуманный · это не оценка внешности",
        "en": "18+ · score is fictional · not an appearance rating",
        "zh": "18+ · 分数为虚构 · 不是外貌评价",
    },
    "festive_label": {
        "ru": "НОВЫЙ ГОД {year}",
        "en": "NEW YEAR {year}",
        "zh": "新年 {year}",
    },
}


_T.update({
    "pay_desc": {
        "ru": "MOG — развлекательная гача 18+",
        "en": "MOG — an entertainment gacha game 18+",
        "zh": "MOG — 18+ 娱乐抽卡游戏",
    },
    "grant_gift": {
        "ru": "Подарок готов — перешли сообщение другу 👇",
        "en": "Gift is ready — forward this message to a friend 👇",
        "zh": "礼物已准备好——把这条消息转发给朋友 👇",
    },
    "grant_artifact": {
        "ru": "Артефакт прикреплён к бою #{battle_id}. Буст учтётся в табло, когда соперник пришлёт фото.",
        "en": "Artifact attached to battle #{battle_id}. The boost applies when your opponent sends a photo.",
        "zh": "道具已绑定到对战 #{battle_id}。对手发照片后加成生效。",
    },
    "grant_rolls": {"ru": "+{n} роллов", "en": "+{n} rolls", "zh": "+{n} 次"},
    "grant_crit": {"ru": "+{n} крит-токен(ов)", "en": "+{n} crit token(s)", "zh": "+{n} 张暴击券"},
    "grant_none": {"ru": "спасибо!", "en": "thanks!", "zh": "谢谢！"},
    "grant_paid": {
        "ru": "Начислено: {tail}. Открывай MOG 🎰",
        "en": "Added: {tail}. Open MOG 🎰",
        "zh": "已到账：{tail}。打开 MOG 🎰",
    },
    "grant_crit_hint": {
        "ru": "\n💎 Крит-токен применится автоматически к следующему новому фото в чате.",
        "en": "\n💎 The crit token will be applied automatically to your next new photo in chat.",
        "zh": "\n💎 暴击券会自动用在下一张新照片上。",
    },
})

_T.update({
    "paywall_btn_1": {
        "ru": "🎯 Ещё 1 ролл — 15 ⭐",
        "en": "🎯 1 more roll — 15 ⭐",
        "zh": "🎯 再来 1 次 — 15 ⭐",
    },
    "story_hint": {
        "ru": "🖼 +1 бесплатный ролл за карточку в сторис — /card",
        "en": "🖼 +1 free roll for a story card — /card",
        "zh": "🖼 生成快拍卡片 +1 次免费——/card",
    },
    "rolls_left_hint": {
        "ru": "🎰 Осталось бесплатных роллов сегодня: {n}",
        "en": "🎰 Free rolls left today: {n}",
        "zh": "🎰 今天剩余免费次数：{n}",
    },
    "thinking": {
        "ru": "🧠 Нейронка думает…",
        "en": "🧠 Thinking…",
        "zh": "🧠 思考中…",
    },
    "biometry_thinking": {
        "ru": "📐 Изучаю пропорции…",
        "en": "📐 Measuring proportions…",
        "zh": "📐 正在测量比例…",
    },
    "ref_notify": {
        "ru": "🎉 <b>Твой друг сделал первый МОГ-замер!</b>\nТебе <b>+1 ролл</b> за приглашение — он уже на счету. Кидай фото или жми /mog в чате.",
        "en": "🎉 <b>Your friend just made their first MOG roll!</b>\nYou got <b>+1 roll</b> for the invite — it's already added. Send a photo or use /mog in chat.",
        "zh": "🎉 <b>你的朋友完成了第一次 MOG 抽取！</b>\n邀请奖励 <b>+1 次抽取</b>已到账。发张照片或在群里发 /mog 吧。",
    },
    "paid_ok": {
        "ru": "✅ Оплачено: <b>{title}</b> ({stars} ⭐)\n{text}",
        "en": "✅ Paid: <b>{title}</b> ({stars} ⭐)\n{text}",
        "zh": "✅ 已支付：<b>{title}</b>（{stars} ⭐）\n{text}",
    },
    "paid_unknown": {
        "ru": "✅ Оплата получена ({stars} ⭐), но товар не распознан.\n<code>{payload}</code>",
        "en": "✅ Payment received ({stars} ⭐), but the product wasn't recognized.\n<code>{payload}</code>",
        "zh": "✅ 已收到付款（{stars} ⭐），但无法识别商品。\n<code>{payload}</code>",
    },
    "king_new": {
        "ru": "👑 <b>Новый король МОГа в чате!</b>\n{name} — <b>{score} · {tier}</b>",
        "en": "👑 <b>New MOG King in this chat!</b>\n{name} — <b>{score} · {tier}</b>",
        "zh": "👑 <b>本群新的 MOG 之王！</b>\n{name} — <b>{score} · {tier}</b>",
    },
    "king_record": {
        "ru": "👑 <b>Новый рекорд чата!</b> {name} — <b>{score} · {tier}</b>",
        "en": "👑 <b>New chat record!</b> {name} — <b>{score} · {tier}</b>",
        "zh": "👑 <b>新的群纪录！</b>{name} — <b>{score} · {tier}</b>",
    },
    "king_prev": {
        "ru": "Было: {name} — {score}.",
        "en": "Previous: {name} — {score}.",
        "zh": "之前：{name} — {score}。",
    },
    "king_tail": {
        "ru": "Кто сможет побить? Кинь фото или /mog @друг 😈",
        "en": "Who can beat it? Send a photo or /mog @friend 😈",
        "zh": "谁能超过？发张照片或 /mog @好友 😈",
    },
    "king_title": {
        "ru": "👑 <b>Король МОГа — топ чата за 7 дней</b>",
        "en": "👑 <b>MOG King — chat top for 7 days</b>",
        "zh": "👑 <b>MOG 之王——本群 7 天排行榜</b>",
    },
    "king_empty": {
        "ru": "👑 <b>Король МОГа</b>\nЗа последние 7 дней в этом чате ещё нет замеров.\nКинь фото — или вызови друга: /mog @друг",
        "en": "👑 <b>MOG King</b>\nNo rolls in this chat in the last 7 days.\nSend a photo — or challenge a friend: /mog @friend",
        "zh": "👑 <b>MOG 之王</b>\n本群最近 7 天还没有抽取记录。\n发张照片——或挑战朋友：/mog @好友",
    },
    "king_tail_top": {
        "ru": "Обогнать? Кинь фото или /mog @друг 😈",
        "en": "Beat them? Send a photo or /mog @friend 😈",
        "zh": "想超越？发张照片或 /mog @好友 😈",
    },
})

_T.update({
    "reroll_owner_free": {"ru": "🛠 Режим разработчика: реролл бесплатно", "en": "🛠 Developer mode: reroll is free", "zh": "🛠 开发者模式：重抽免费"},
    "reroll_free": {"ru": "🎁 Реролл бесплатный — считаю!", "en": "🎁 Reroll is free — rolling!", "zh": "🎁 重抽免费——开始计算！"},
    "studio_owner_free": {"ru": "🛠 Режим разработчика: Студия бесплатно", "en": "🛠 Developer mode: Studio is free", "zh": "🛠 开发者模式：修图免费"},
    "studio_free": {"ru": "🎁 Студия бесплатная — ретуширую!", "en": "🎁 Studio is free — retouching!", "zh": "🎁 修图免费——开始精修！"},
    "spots_title": {"ru": "🎯 <b>СЛАБЫЕ МЕСТА</b> · неон-скан", "en": "🎯 <b>WEAK SPOTS</b> · neon scan", "zh": "🎯 <b>弱点</b> · 霓虹扫描"},
    "spots_weak": {"ru": "▫️ просадки: {list}", "en": "▫️ weak: {list}", "zh": "▫️ 偏弱：{list}"},
    "spots_strong": {"ru": "✦ сильные: {list}", "en": "✦ strong: {list}", "zh": "✦ 强项：{list}"},
    "spots_none": {"ru": "нет", "en": "none", "zh": "无"},
    "spot_groom": {"ru": "лоб/груминг", "en": "forehead/grooming", "zh": "额头/修饰"},
    "spot_eyes": {"ru": "глаза", "en": "eyes", "zh": "眼睛"},
    "spot_harmony": {"ru": "центр/гармония", "en": "center/harmony", "zh": "中庭/协调"},
    "spot_cheeks": {"ru": "скулы", "en": "cheeks", "zh": "颧骨"},
    "spot_jaw": {"ru": "челюсть", "en": "jaw", "zh": "下颌"},
    "spot_aura": {"ru": "аура (общий контур)", "en": "aura (overall outline)", "zh": "气场（整体轮廓）"},
    "legal_title": {"ru": "📄 <b>Правила и согласие</b>", "en": "📄 <b>Rules & consent</b>", "zh": "📄 <b>规则与同意</b>"},
    "legal_link": {"ru": "Полный текст", "en": "Full text", "zh": "完整文本"},
    "legal_link_lead": {"ru": "📄 Полный текст: ", "en": "📄 Full text: ", "zh": "📄 完整文本："},
    "forget_done": {
        "ru": "🧹 Готово. Удалил записей: {n}.\nФото никогда не хранились — только баллы и хеши.\nСогласие сброшено: перед следующим фото спрошу заново.",
        "en": "🧹 Done. Records deleted: {n}.\nPhotos were never stored — only scores and hashes.\nConsent reset: I'll ask again before your next photo.",
        "zh": "🧹 完成。已删除记录：{n} 条。\n照片从未被保存——只有分数和哈希。\n同意已重置：下次发照片前会再次询问。",
    },
    "forget_fail": {
        "ru": "Не смог стереть — напиши в поддержку из /legal.",
        "en": "Couldn't erase — contact support via /legal.",
        "zh": "删除失败——请通过 /legal 联系客服。",
    },
    "ask_question": {
        "ru": "🎰 <b>МОГ</b> · 18+ · не соревнуемся, просто ржём.\nОценить это фото?",
        "en": "🎰 <b>MOG</b> · 18+ · just for laughs, no competition.\nScore this photo?",
        "zh": "🎰 <b>MOG</b> · 18+ · 纯属娱乐，不比高低。\n要给这张照片打分吗？",
    },
    "ask_btn_yes": {"ru": "👌 Оценить", "en": "👌 Score it", "zh": "👌 打分"},
    "ask_btn_no": {"ru": "Мимо", "en": "Skip", "zh": "跳过"},
    "ask_not_yours": {"ru": "Это не твоё фото 😉", "en": "That's not your photo 😉", "zh": "这不是你的照片 😉"},
    "ask_expired": {"ru": "Уже неактуально — пришли фото ещё раз", "en": "Too late — send the photo again", "zh": "已失效——请重新发送照片"},
    "ask_gone": {"ru": "Мимо так мимо", "en": "Skipped, fair enough", "zh": "跳过就跳过"},
    "ask_go": {"ru": "Погнали 🎰", "en": "Let's go 🎰", "zh": "开始 🎰"},
    "photo_open_err": {
        "ru": "Не смог открыть эту картинку 🤷\nЕсли это HEIC с iPhone — отправь как <b>фото</b> (скрепка → Фото), а не файлом.",
        "en": "Couldn't open this image 🤷\nIf it's an iPhone HEIC — send it as a <b>photo</b> (paperclip → Photo), not as a file.",
        "zh": "无法打开这张图片 🤷\n如果是 iPhone 的 HEIC——请以<b>照片</b>方式发送（回形针 → 照片），不要用文件。",
    },
    "photo_dl_err": {"ru": "Не смог скачать фото. Отправь ещё раз 📸", "en": "Couldn't download the photo. Send it again 📸", "zh": "下载照片失败，请重新发送 📸"},
    "bot_not_configured": {"ru": "⚠️ Бот не настроен: нет TELEGRAM_TOKEN или MODEL_API_KEY в .env", "en": "⚠️ Bot isn't configured: TELEGRAM_TOKEN or MODEL_API_KEY is missing", "zh": "⚠️ 机器人未配置：缺少 TELEGRAM_TOKEN 或 MODEL_API_KEY"},
    "doc_not_image": {"ru": "Это не картинка. Кидай jpg/png — фото или файлом.", "en": "That's not an image. Send jpg/png — as a photo or a file.", "zh": "这不是图片。请发 jpg/png——照片或文件都行。"},
    "doc_too_big": {"ru": "Файл больше 10 МБ — сожми и кидай ещё.", "en": "File is larger than 10 MB — compress it and try again.", "zh": "文件超过 10 MB——压缩后再发。"},
    "doc_dl_err": {"ru": "Не смог скачать файл. Отправь ещё раз 📸", "en": "Couldn't download the file. Send it again 📸", "zh": "下载文件失败，请重新发送 📸"},
    "card_make_status": {"ru": "Собираю карточку…", "en": "Building your card…", "zh": "正在生成卡片…"},
    "card_file_status": {"ru": "Отправляю файлом…", "en": "Sending as a file…", "zh": "正在以文件发送…"},
    "card_expired": {"ru": "Карточка устарела — собери заново.", "en": "The card expired — build it again.", "zh": "卡片已过期——请重新生成。"},
    "reroll_expired": {
        "ru": "📸 Фото уже вышло из памяти — просто кинь его заново.",
        "en": "📸 The photo has left memory — just send it again.",
        "zh": "📸 照片已从内存中清除——请重新发送。",
    },
    "studio_expired": {
        "ru": "📸 Фото уже вышло из памяти — кинь его заново.",
        "en": "📸 The photo has left memory — send it again.",
        "zh": "📸 照片已从内存中清除——请重新发送。",
    },
    "reroll_invoice_sent": {"ru": "Счёт на реролл отправлен ⭐", "en": "Reroll invoice sent ⭐", "zh": "重抽账单已发送 ⭐"},
    "studio_invoice_sent": {"ru": "Счёт на Студию отправлен ⭐", "en": "Studio invoice sent ⭐", "zh": "修图账单已发送 ⭐"},
    "studio_caption": {
        "ru": "🎨 <b>MOG STUDIO · {score} · {tier}</b>\nРетушь + золотая рамка. Чистая ванити — балл не менялся.",
        "en": "🎨 <b>MOG STUDIO · {score} · {tier}</b>\nRetouch + golden frame. Pure vanity — the score didn't change.",
        "zh": "🎨 <b>MOG STUDIO · {score} · {tier}</b>\n精修 + 金色边框。纯装饰——分数不变。",
    },
    "studio_err": {
        "ru": "🎨 Не смог обработать — попробуй ещё раз.",
        "en": "🎨 Couldn't process it — try again.",
        "zh": "🎨 处理失败——请再试一次。",
    },
    "no_face_short": {
        "ru": "🙈 Лица не вижу — МОГать нечего.\nСкрины документов, котов и пейзажей не оцениваю: пришли селфи или фото, где человека видно.",
        "en": "🙈 No face detected — nothing to MOG.\nI don't rate documents, cats or landscapes: send a selfie or a photo with a person visible.",
        "zh": "🙈 没看到人脸——没法测 MOG。\n不评价文档截图、猫和风景：请发自拍或能看到人的照片。",
    },
    "full_roast_wait": {"ru": "🧠 Нейронка думает…", "en": "🧠 Thinking…", "zh": "🧠 思考中…"},
    "weakspots_wait": {"ru": "🎯 Рисую неон-скан…", "en": "🎯 Drawing the neon scan…", "zh": "🎯 正在绘制霓虹扫描…"},
    "metrics_wait": {"ru": "🧬 Под капот…", "en": "🧬 Opening the hood…", "zh": "🧬 查看技术数据…"},
    "gift_title": {"ru": "🎁 <b>Подарок другу</b>", "en": "🎁 <b>Gift for a friend</b>", "zh": "🎁 <b>送朋友礼物</b>"},
    "gift_body": {
        "ru": "Выбери, что подарить — бот выдаст карточку-подарок, перешли её другу. Кто первый нажмёт «Забрать» — тому и достанется.",
        "en": "Choose a gift — the bot will make a gift card; forward it to a friend. The first one to tap “Claim” gets it.",
        "zh": "选择礼物——机器人会生成礼物卡片，转发给朋友。第一个点「领取」的人获得。",
    },
    "gift_reroll_btn": {"ru": "🔄 Реролл — 15 ⭐", "en": "🔄 Reroll — 15 ⭐", "zh": "🔄 重抽 — 15 ⭐"},
    "gift_studio_btn": {"ru": "🎨 Студия — 35 ⭐", "en": "🎨 Studio — 35 ⭐", "zh": "🎨 修图 — 35 ⭐"},
    "gift_bad": {"ru": "Неизвестный подарок.", "en": "Unknown gift.", "zh": "未知礼物。"},
    "gift_invoice_sent": {"ru": "Счёт на подарок отправлен ⭐", "en": "Gift invoice sent ⭐", "zh": "礼物账单已发送 ⭐"},
    "gift_used": {"ru": "😔 Этот подарок уже забрали.", "en": "😔 This gift has already been claimed.", "zh": "😔 这个礼物已被领取。"},
    "gift_not_found": {"ru": "Подарок не найден.", "en": "Gift not found.", "zh": "未找到礼物。"},
    "gift_claim_fail": {"ru": "Не получилось забрать подарок.", "en": "Couldn't claim the gift.", "zh": "领取礼物失败。"},
    "gift_claimed": {
        "ru": "🎉 <b>Тебе подарок: {label}!</b>\nКинь фото — и жми «{label} — бесплатно 🎁» под карточкой 👇",
        "en": "🎉 <b>You got a gift: {label}!</b>\nSend a photo and tap “{label} — free 🎁” under the card 👇",
        "zh": "🎉 <b>你收到礼物：{label}！</b>\n发张照片，然后点卡片下的「{label} — 免费 🎁」👇",
    },
    "gift_claimed_btn": {"ru": "Подарок твой 🎁", "en": "It's yours 🎁", "zh": "礼物归你了 🎁"},
    "gift_send_card": {
        "ru": "🎁 <b>Подарок готов: {label}</b>\n\nПерешли это сообщение другу — кто первый нажмёт «Забрать», тому подарок и достанется.",
        "en": "🎁 <b>Gift is ready: {label}</b>\n\nForward this message to a friend — the first one to tap “Claim” gets it.",
        "zh": "🎁 <b>礼物已准备好：{label}</b>\n\n把这条消息转发给朋友——第一个点「领取」的人获得。",
    },
    "gift_claim_btn": {"ru": "🎁 Забрать подарок", "en": "🎁 Claim gift", "zh": "🎁 领取礼物"},
    "gift_label_reroll": {"ru": "🔄 Реролл", "en": "🔄 Reroll", "zh": "🔄 重抽"},
    "gift_label_studio": {"ru": "🎨 Студия", "en": "🎨 Studio", "zh": "🎨 修图"},
    "cards_sent": {"ru": "Счёт отправлен ⭐", "en": "Invoice sent ⭐", "zh": "账单已发送 ⭐"},
    "cancelled": {"ru": "Отмена", "en": "Cancel", "zh": "取消"},
    "tournament_closed": {"ru": "🏟 Турнир закрыт.", "en": "🏟 Tournament closed.", "zh": "🏟 锦标赛已关闭。"},
})

_T.update({
    # ---- arena.py
    "arena_closed": {"ru": "Это лобби уже закрыто.", "en": "This lobby is already closed.", "zh": "这个大厅已经关闭。"},
    "arena_no_roll": {"ru": "Сначала кинь фото в чат — получишь свой МОГ, потом жми 👇", "en": "Send a photo to the chat first — get your MOG, then tap 👇", "zh": "先在群里发张照片拿到 MOG，再点 👇"},
    "arena_full": {"ru": "Мест нет — стартуем без тебя 😈", "en": "No seats left — starting without you 😈", "zh": "满员了——我们先开始了 😈"},
    "arena_joined": {"ru": "Ты в деле ⚔️", "en": "You're in ⚔️", "zh": "你已加入 ⚔️"},
    "arena_already": {"ru": "Ты уже в деле.", "en": "You're already in.", "zh": "你已经加入了。"},
    "arena_lobby_title": {"ru": "⚔️ <b>МОГ-АРЕНА #{id}</b> · {n}/{cap}", "en": "⚔️ <b>MOG ARENA #{id}</b> · {n}/{cap}", "zh": "⚔️ <b>MOG 竞技场 #{id}</b> · {n}/{cap}"},
    "arena_lobby_host": {"ru": "Хост: <b>{name}</b>", "en": "Host: <b>{name}</b>", "zh": "房主：<b>{name}</b>"},
    "arena_lobby_fighters": {"ru": "Бойцы: {names}", "en": "Fighters: {names}", "zh": "选手：{names}"},
    "arena_nobody": {"ru": "пока никого", "en": "nobody yet", "zh": "暂时没人"},
    "arena_lobby_hint": {
        "ru": "Жми «Я в деле» 👇 Заходишь со своим лучшим МОГом.\nНет ролла? Кинь фото в чат — впишу в арену сразу.",
        "en": "Tap “I'm in” 👇 You enter with your best MOG.\nNo roll yet? Send a photo to the chat — I'll add you to the arena right away.",
        "zh": "点「我参加」👇 用你最好的 MOG 参赛。\n还没抽过？在群里发张照片——我马上把你加进竞技场。",
    },
    "arena_start_hint": {
        "ru": "<i>Старт — как соберётся ≥{min} и кто-то нажмёт «Старт».</i>",
        "en": "<i>Start — once there are ≥{min} players and someone taps “Start”.</i>",
        "zh": "<i>人数 ≥{min} 且有人点「开始」后开赛。</i>",
    },
    "arena_btn_join": {"ru": "⚔️ Я в деле ({n}/{cap})", "en": "⚔️ I'm in ({n}/{cap})", "zh": "⚔️ 我参加（{n}/{cap}）"},
    "arena_btn_start": {"ru": "▶️ Старт", "en": "▶️ Start", "zh": "▶️ 开始"},
    "arena_btn_leave": {"ru": "🚪 Выйти", "en": "🚪 Leave", "zh": "🚪 退出"},
    "arena_btn_new": {"ru": "🔁 Новая арена", "en": "🔁 New arena", "zh": "🔁 新竞技场"},
    "arena_result_empty": {"ru": "🏆 <b>МОГ-АРЕНА #{id}</b> — никто не зашёл 😔", "en": "🏆 <b>MOG ARENA #{id}</b> — nobody joined 😔", "zh": "🏆 <b>MOG 竞技场 #{id}</b>——没人参加 😔"},
    "arena_result_title": {"ru": "🏆 <b>МОГ-АРЕНА #{id}</b> · {n} {word}", "en": "🏆 <b>MOG ARENA #{id}</b> · {n} {word}", "zh": "🏆 <b>MOG 竞技场 #{id}</b> · {n} 人"},
    "arena_winner": {"ru": "👑 <b>Корона: {name}</b> · {score}", "en": "👑 <b>Crown: {name}</b> · {score}", "zh": "👑 <b>冠军：{name}</b> · {score}"},
    "arena_play_note": {"ru": "<i>MOG — игра. Баллы случайны, не оценка внешности.</i>", "en": "<i>MOG is a game. Scores are random, not an appearance rating.</i>", "zh": "<i>MOG 是游戏。分数随机，不是外貌评价。</i>"},
    "arena_bracket_title": {"ru": "🏆 <b>МОГ-АРЕНА #{id} — СЕТКА</b>", "en": "🏆 <b>MOG ARENA #{id} — BRACKET</b>", "zh": "🏆 <b>MOG 竞技场 #{id} — 对阵表</b>"},
    "arena_final": {"ru": "ФИНАЛ", "en": "FINAL", "zh": "决赛"},
    "arena_round": {"ru": "Раунд {n}", "en": "Round {n}", "zh": "第 {n} 轮"},
    "arena_bye": {"ru": "бай", "en": "bye", "zh": "轮空"},
    "arena_champion": {"ru": "👑 <b>Чемпион: {name}</b> · {score} ({tier})", "en": "👑 <b>Champion: {name}</b> · {score} ({tier})", "zh": "👑 <b>冠军：{name}</b> · {score}（{tier}）"},
    "arena_you_joined": {"ru": "⚔️ Ты в арене! Твой МОГ: <b>{score}</b> · {tier}. Ждём остальных 👇", "en": "⚔️ You're in the arena! Your MOG: <b>{score}</b> · {tier}. Waiting for the rest 👇", "zh": "⚔️ 你已进入竞技场！你的 MOG：<b>{score}</b> · {tier}。等待其他人 👇"},
    "arena_score_updated": {"ru": "♻️ Балл в арене обновлён: <b>{score}</b> · {tier}.", "en": "♻️ Arena score updated: <b>{score}</b> · {tier}.", "zh": "♻️ 竞技场分数已更新：<b>{score}</b> · {tier}。"},
    # ---- battles.py
    "battle_closed": {"ru": "Этот вызов уже закрыт.", "en": "This challenge is already closed.", "zh": "这个挑战已经结束了。"},
    "battle_self": {"ru": "Себя нельзя — позови другого 😈", "en": "Not yourself — challenge someone else 😈", "zh": "不能挑战自己——叫别人来 😈"},
    "battle_taken": {"ru": "Вызов уже принят другим.", "en": "The challenge was already accepted by someone else.", "zh": "挑战已被别人接受。"},
    "battle_accepted": {"ru": "Принято ⚔️", "en": "Accepted ⚔️", "zh": "已接受 ⚔️"},
    "battle_you": {"ru": "ты", "en": "you", "zh": "你"},
    "battle_foe": {"ru": "соперник", "en": "rival", "zh": "对手"},
    "battle_result_title": {"ru": "🏒 <b>МОГ-БАТТЛ #{id}</b> · итог", "en": "🏒 <b>MOG BATTLE #{id}</b> · result", "zh": "🏒 <b>MOG 对战 #{id}</b> · 结果"},
    "battle_draw": {"ru": "🤝 <b>НИЧЬЯ</b> — оба на {score}. Скучно, но честно.", "en": "🤝 <b>DRAW</b> — both at {score}. Boring but fair.", "zh": "🤝 <b>平局</b>——双方都是 {score}。无聊但公平。"},
    "battle_win": {"ru": "👑 <b>ПОБЕДА: {name}</b> · разрыв {margin}", "en": "👑 <b>WINNER: {name}</b> · margin {margin}", "zh": "👑 <b>胜者：{name}</b> · 领先 {margin}"},
    "battle_tail": {"ru": "Хочешь отыграться — жми «🔁 Реванш» под этим сообщением.", "en": "Want a rematch? Tap “🔁 Rematch” under this message.", "zh": "想扳回来？点这条消息下的「🔁 再战」。"},
    "battle_note": {"ru": "<i>MOG — игра. Баллы случайны, не оценка внешности.</i>", "en": "<i>MOG is a game. Scores are random, not an appearance rating.</i>", "zh": "<i>MOG 是游戏。分数随机，不是外貌评价。</i>"},
    "battle_btn_rematch": {"ru": "🔁 Реванш!", "en": "🔁 Rematch!", "zh": "🔁 再战！"},
    "battle_rematch_alert": {"ru": "Реванш!", "en": "Rematch!", "zh": "再战！"},
    "battle_rematch_text": {"ru": "🔁 <b>РЕВАНШ!</b>\n\n{challenger} снова вызывает {opponent}! {opponent}, кинь своё фото — и табло обновится.", "en": "🔁 <b>REMATCH!</b>\n\n{challenger} challenges {opponent} again! {opponent}, send your photo — and the board will update.", "zh": "🔁 <b>再战！</b>\n\n{challenger} 再次挑战 {opponent}！{opponent}，发张照片——计分板就会更新。"},
    "battle_already_done": {"ru": "Этот бой ещё не закончен — кинь фото!", "en": "This battle isn't over yet — send a photo!", "zh": "这场对战还没结束——发张照片！"},
    "battle_not_found": {"ru": "Бой не найден", "en": "Battle not found", "zh": "未找到对战"},
    # ---- duel_link.py
    "duel_invite_head": {"ru": "⚔️ <b>{challenger}</b> вызывает тебя на дуэль!", "en": "⚔️ <b>{challenger}</b> challenges you to a duel!", "zh": "⚔️ <b>{challenger}</b> 向你发起对决挑战！"},
    "duel_his_mog": {"ru": "Его МОГ: <b>{score}</b>", "en": "Their MOG: <b>{score}</b>", "zh": "对方 MOG：<b>{score}</b>"},
    "duel_invite_body": {
        "ru": "Жми ссылку — попадёшь в бота, примешь вызов и кинешь своё фото. Кто выше по МОГ — тот и победил.\nВ конце оба получат карточку с табло: два балла, победитель, разрыв.",
        "en": "Tap the link — you'll land in the bot, accept the challenge and send your photo. Whoever has the higher MOG wins.\nAt the end both get a scoreboard card: two scores, winner, margin.",
        "zh": "点链接进入机器人，接受挑战并发送你的照片。MOG 更高者获胜。\n结束后双方都会收到计分板卡片：两个分数、胜者和分差。",
    },
    "duel_invite_ttl": {"ru": "<i>Вызов живёт {hours} ч. Не явишься — он сгорит.</i>", "en": "<i>The challenge lives for {hours} h. Don't show up — it burns.</i>", "zh": "<i>挑战有效 {hours} 小时。不来就作废。</i>"},
    "duel_accepted_head": {"ru": "⚔️ Ты принял вызов от {challenger}.", "en": "⚔️ You accepted the challenge from {challenger}.", "zh": "⚔️ 你接受了 {challenger} 的挑战。"},
    "duel_accepted_body": {
        "ru": "📸 <b>Что кидать:</b> ответь <b>на это сообщение</b> своим фото — или просто пришли фото, я жду именно от тебя.\n🎁 <b>Что получишь:</b> карточку с твоим МОГ и табло боя на картинке — оба балла, кто победил и с каким разрывом.",
        "en": "📸 <b>What to send:</b> reply <b>to this message</b> with your photo — or just send a photo, I'm waiting for yours.\n🎁 <b>What you get:</b> a card with your MOG and the battle scoreboard on the image — both scores, winner and margin.",
        "zh": "📸 <b>发送什么：</b><b>回复这条消息</b>并附上你的照片——或者直接发照片，我在等你的。\n🎁 <b>你会得到：</b>带有你的 MOG 和图片计分板的卡片——两个分数、胜者和分差。",
    },
    "duel_result_title": {"ru": "⚔️ <b>ДУЭЛЬ ЗАВЕРШЕНА</b>", "en": "⚔️ <b>DUEL FINISHED</b>", "zh": "⚔️ <b>对决结束</b>"},
    "duel_result_roles": {"ru": "{c} — вызывающий · {o} — принимавший", "en": "{c} — challenger · {o} — opponent", "zh": "{c} — 挑战者 · {o} — 应战者"},
    "duel_draw": {"ru": "🤝 <b>НИЧЬЯ</b> — оба на месте. Так себе мог.", "en": "🤝 <b>DRAW</b> — both showed up. Mid MOG.", "zh": "🤝 <b>平局</b>——都来了，MOG 一般。"},
    "duel_win": {"ru": "👑 <b>ПОБЕДА: {name}</b>", "en": "👑 <b>WINNER: {name}</b>", "zh": "👑 <b>胜者：{name}</b>"},
    "duel_opponent_joined_head": {"ru": "⚔️ <b>{opponent}</b> принял твой вызов и кидает фото 👀", "en": "⚔️ <b>{opponent}</b> accepted your challenge and is sending a photo 👀", "zh": "⚔️ <b>{opponent}</b> 接受了你的挑战，正在发照片 👀"},
    "duel_opponent_joined_body": {
        "ru": "Тебе присылать ничего не нужно — твой балл <b>{score}</b> уже в игре.\nКак придёт его фото — выдам табло обоим.",
        "en": "You don't need to send anything — your score <b>{score}</b> is already in play.\nOnce their photo arrives, both of you get the scoreboard.",
        "zh": "你不需要再发什么——你的分数 <b>{score}</b> 已参赛。\n等对方照片一到，双方都会收到计分板。",
    },
    "duel_expired_head": {"ru": "⌛ <b>Соперник слился.</b>", "en": "⌛ <b>Your opponent ghosted.</b>", "zh": "⌛ <b>对手放鸽子了。</b>"},
    "duel_expired_body": {
        "ru": "Вызов на {score} провисел {hours} ч без ответа.\nСсылка больше не работает. Хочешь ещё — создай новый вызов ⚔️",
        "en": "The {score} challenge sat unanswered for {hours} h.\nThe link no longer works. Want more? Create a new challenge ⚔️",
        "zh": "分数 {score} 的挑战等了 {hours} 小时无人应答。\n链接已失效。还想玩？再发起一个新挑战 ⚔️",
    },
    # ---- artifacts.py
    "art_name_lift": {"ru": "Лифтинг-скотч", "en": "Lifting tape", "zh": "提拉胶带"},
    "art_name_light": {"ru": "Правильный свет", "en": "Good lighting", "zh": "正确打光"},
    "art_name_osteo": {"ru": "Остеопат-стажёр", "en": "Trainee osteopath", "zh": "实习正骨师"},
    "art_name_gaze": {"ru": "Сильный взгляд", "en": "Strong gaze", "zh": "强势眼神"},
    "art_name_anti": {"ru": "Анти-сглаз", "en": "Anti-jinx", "zh": "反诅咒"},
    "art_desc_lift": {"ru": "+0.15 к МОГУ", "en": "+0.15 MOG", "zh": "+0.15 MOG"},
    "art_desc_light": {"ru": "+0.20 к МОГУ", "en": "+0.20 MOG", "zh": "+0.20 MOG"},
    "art_desc_osteo": {"ru": "+0.25 к МОГУ", "en": "+0.25 MOG", "zh": "+0.25 MOG"},
    "art_desc_gaze": {"ru": "+0.30 к МОГУ", "en": "+0.30 MOG", "zh": "+0.30 MOG"},
    "art_desc_anti": {"ru": "снимает сильнейший артефакт соперника", "en": "removes the opponent's strongest artifact", "zh": "移除对手最强的道具"},
    "art_boost_line": {"ru": "⚡ +{boost} буст ({items})", "en": "⚡ +{boost} boost ({items})", "zh": "⚡ +{boost} 加成（{items}）"},
    "art_counter_line": {"ru": "🧿 Анти-сглаз снял {n} артефакт(ов)", "en": "🧿 Anti-jinx removed {n} artifact(s)", "zh": "🧿 反诅咒移除了 {n} 个道具"},
    "art_empty": {"ru": "пусто", "en": "empty", "zh": "空"},
    "art_shop_title": {"ru": "🎒 <b>АРТЕФАКТЫ · МОГ-БАТТЛ #{id}</b>", "en": "🎒 <b>ARTIFACTS · MOG BATTLE #{id}</b>", "zh": "🎒 <b>道具 · MOG 对战 #{id}</b>"},
    "art_shop_yours": {"ru": "Твоё: {items}", "en": "Yours: {items}", "zh": "你的：{items}"},
    "art_shop_opp": {"ru": "У соперника: {items}", "en": "Opponent's: {items}", "zh": "对手的：{items}"},
    "art_shop_rules": {
        "ru": "Бусты суммируются до <b>+{cap}</b> за бой. 🧿 снимает сильнейший артефакт соперника.\n<i>Трать Stars — на реванш и ржу. Балл честный: кап и всё видно.</i>",
        "en": "Boosts stack up to <b>+{cap}</b> per battle. 🧿 removes the opponent's strongest artifact.\n<i>Spend Stars for the rematch and the laughs. The score is fair: capped and visible.</i>",
        "zh": "加成每场最多累计 <b>+{cap}</b>。🧿 移除对手最强的道具。\n<i>花 Stars 换再战和笑声。分数公平：有上限且公开。</i>",
    },
    "art_btn_free": {"ru": "🎁 Бесплатный артефакт (1/день)", "en": "🎁 Free artifact (1/day)", "zh": "🎁 免费道具（每天 1 次）"},
    "art_not_found": {"ru": "Такого артефакта нет.", "en": "No such artifact.", "zh": "没有这个道具。"},
    "art_shop_open_group": {"ru": "Баттлы — в групповом чате 👥", "en": "Battles happen in group chats 👥", "zh": "对战在群聊里进行 👥"},
    "art_gift_free": {"ru": "Подарок! 🎁", "en": "A gift! 🎁", "zh": "礼物！🎁"},
})

_T.update({
    "reroll_refund": {
        "ru": "🔄 Реролл оплачен, но фото уже вышло из памяти.\nВернул его кредитом: пришли фото и жми «🔄 Реролл» — спишется кредит, а не звёзды.",
        "en": "🔄 Reroll paid, but the photo has already left memory.\nRefunded as credit: send the photo again and tap “🔄 Reroll” — the credit will be used, not stars.",
        "zh": "🔄 重抽已付款，但照片已从内存中清除。\n已退回为额度：重新发照片并点「🔄 重抽」——将扣除额度，而不是星星。",
    },
    "studio_refund": {
        "ru": "🎨 Оплачено, но фото уже вышло из памяти.\nВернул кредитом: пришли фото и жми «🎨 Студия» — спишется кредит.",
        "en": "🎨 Paid, but the photo has already left memory.\nRefunded as credit: send the photo again and tap “🎨 Studio” — the credit will be used.",
        "zh": "🎨 已付款，但照片已从内存中清除。\n已退回为额度：重新发照片并点「🎨 修图」——将扣除额度。",
    },
    "battle_private": {
        "ru": "⚔️ Баттлы — для группового чата. Добавь меня в группу и вызови /mog",
        "en": "⚔️ Battles are for group chats. Add me to a group and send /mog",
        "zh": "⚔️ 对战仅限群聊。把我拉进群，然后发送 /mog",
    },
    "battle_open_head": {
        "ru": "⚔️ <b>{name}</b> бросает открытый вызов!\nЕго МОГ: <b>{score}</b>\n\n{cta}",
        "en": "⚔️ <b>{name}</b> throws down an open challenge!\nTheir MOG: <b>{score}</b>\n\n{cta}",
        "zh": "⚔️ <b>{name}</b> 发起公开挑战！\n其 MOG：<b>{score}</b>\n\n{cta}",
    },
    "battle_addr_head": {
        "ru": "⚔️ <b>{c}</b> вызывает <b>{o}</b> на МОГ-БАТТЛ!\nСчёт вызывающего: <b>{score}</b>\n\n👉 <b>{o}</b>, твой ход:\n{cta}",
        "en": "⚔️ <b>{c}</b> challenges <b>{o}</b> to a MOG BATTLE!\nChallenger's score: <b>{score}</b>\n\n👉 <b>{o}</b>, your move:\n{cta}",
        "zh": "⚔️ <b>{c}</b> 向 <b>{o}</b> 发起 MOG 对战！\n挑战者分数：<b>{score}</b>\n\n👉 <b>{o}</b>，轮到你了：\n{cta}",
    },
    "battle_no_roll_warn": {
        "ru": "\n\n⚠️ У вызывающего ещё нет своего ролла — счёт 0.0000. Пусть сначала кинет фото в чат, иначе бой бессмысленный.",
        "en": "\n\n⚠️ The challenger has no roll yet — score 0.0000. Have them send a photo to the chat first, otherwise the battle is pointless.",
        "zh": "\n\n⚠️ 挑战者还没有抽过分数——目前是 0.0000。请先让 TA 在群里发张照片，否则对战没有意义。",
    },
    "cta_addr": {
        "ru": "📸 <b>Что кидать:</b> ответь <b>на это сообщение</b> своим фото: «Ответить» → скрепка → «Фото». Можно и просто в чат, но если на обычное фото тишина — значит бот видит только ответы, тогда отвечай на моё сообщение.\n🎁 <b>Что получишь:</b> карточку с твоим МОГ <b>и табло боя на самой картинке</b> — оба балла, кто победил и с каким разрывом.\n🎯 В зачёт идёт лучший МОГ из твоих фото.",
        "en": "📸 <b>What to send:</b> reply <b>to this message</b> with your photo: “Reply” → paperclip → “Photo”. You can also just post it in the chat, but if a plain photo gets no response — the bot only sees replies, so reply to my message.\n🎁 <b>What you get:</b> a card with your MOG <b>and the battle scoreboard right on the image</b> — both scores, the winner and the margin.\n🎯 Your best MOG from your photos counts.",
        "zh": "📸 <b>发什么：</b><b>回复这条消息</b>并附上照片：「回复」→ 回形针 →「照片」。也可以直接发到群里，但如果普通照片没反应——说明机器人只能识别回复，请回复我的消息。\n🎁 <b>你会得到：</b>一张带有你的 MOG <b>和图片上的对战计分板</b>的卡片——两个分数、胜者和分差。\n🎯 以你照片中最好的 MOG 计入成绩。",
    },
    "cta_open": {
        "ru": "📸 <b>Что кидать:</b> жми «⚔️ Принять» и сразу пришли фото — либо кинь фото в чат: если открытый вызов ровно один, я запишу тебя в него сам.\n🎁 <b>Что получишь:</b> карточку с твоим МОГ <b>и табло боя на самой картинке</b> — оба балла, кто победил и с каким разрывом.\n🎯 В зачёт идёт лучший МОГ из твоих фото.",
        "en": "📸 <b>What to send:</b> tap “⚔️ Accept” and send your photo right away — or just post a photo in the chat: if there's exactly one open challenge, I'll enter you into it myself.\n🎁 <b>What you get:</b> a card with your MOG <b>and the battle scoreboard right on the image</b> — both scores, the winner and the margin.\n🎯 Your best MOG from your photos counts.",
        "zh": "📸 <b>发什么：</b>点「⚔️ 接受」并立刻发照片——或者直接发到群里：如果只有一个公开挑战，我会自动把你加进去。\n🎁 <b>你会得到：</b>一张带有你的 MOG <b>和图片上的对战计分板</b>的卡片——两个分数、胜者和分差。\n🎯 以你照片中最好的 MOG 计入成绩。",
    },
    "battle_btn_accept": {
        "ru": "⚔️ Принять вызов",
        "en": "⚔️ Accept challenge",
        "zh": "⚔️ 接受挑战",
    },
    "battle_btn_accept_app": {
        "ru": "Принять в приложении",
        "en": "Accept in the app",
        "zh": "在应用中接受",
    },
    "art_btn_shop": {
        "ru": "🎒 Артефакты",
        "en": "🎒 Artifacts",
        "zh": "🎒 道具",
    },
    "battle_accepted_msg": {
        "ru": "⚔️ <b>{name}</b> принял вызов.\nБалл соперника: <b>{score}</b>\n\n{cta}",
        "en": "⚔️ <b>{name}</b> accepted the challenge.\nRival's score: <b>{score}</b>\n\n{cta}",
        "zh": "⚔️ <b>{name}</b> 接受了挑战。\n对手分数：<b>{score}</b>\n\n{cta}",
    },
    "battle_group_only": {
        "ru": "Баттлы — в групповом чате 👥",
        "en": "Battles happen in group chats 👥",
        "zh": "对战在群聊里进行 👥",
    },
    "battle_open_sent": {
        "ru": "Вызов брошен ⚔️",
        "en": "Challenge posted ⚔️",
        "zh": "挑战已发出 ⚔️",
    },
    "duel_need_mog": {
        "ru": "Сначала кинь фото — нужен твой МОГ, чтобы вызвать 🔥",
        "en": "Send a photo first — you need your MOG to challenge 🔥",
        "zh": "先发张照片——要有你的 MOG 才能发起挑战 🔥",
    },
    "duel_ready": {
        "ru": "Вызов готов ⚔️",
        "en": "Challenge ready ⚔️",
        "zh": "挑战已准备好 ⚔️",
    },
    "duel_err_not_found": {
        "ru": "Вызов не найден или уже сгорел ⌛",
        "en": "Challenge not found or already expired ⌛",
        "zh": "挑战未找到或已过期 ⌛",
    },
    "duel_err_expired": {
        "ru": "Вызов истёк ⌛",
        "en": "The challenge has expired ⌛",
        "zh": "挑战已过期 ⌛",
    },
    "duel_err_closed": {
        "ru": "Этот вызов уже принят другим ⚔️",
        "en": "This challenge was already accepted by someone else ⚔️",
        "zh": "这个挑战已被别人接受 ⚔️",
    },
    "duel_err_self": {
        "ru": "Себя нельзя 😈",
        "en": "Not yourself 😈",
        "zh": "不能挑战自己 😈",
    },
    "duel_err_fail": {
        "ru": "Не вышло",
        "en": "Didn't work",
        "zh": "失败了",
    },
    "duel_accepted_alert": {
        "ru": "Вызов принят ⚔️",
        "en": "Challenge accepted ⚔️",
        "zh": "已接受挑战 ⚔️",
    },
    "duel_gone": {
        "ru": "⌛ Этот вызов не найден или уже сгорел.\n\nПопроси вызывающего сделать новый ⚔️",
        "en": "⌛ This challenge wasn't found or has already expired.\n\nAsk the challenger to create a new one ⚔️",
        "zh": "⌛ 这个挑战不存在或已过期。\n\n请让挑战者重新发起一个 ⚔️",
    },
    "duel_own": {
        "ru": "Это твой собственный вызов 😏 Перешли его кому-нибудь другому.",
        "en": "That's your own challenge 😏 Forward it to someone else.",
        "zh": "这是你自己发起的挑战 😏 转发给别人吧。",
    },
    "duel_accept_btn": {
        "ru": "✅ Принять вызов",
        "en": "✅ Accept challenge",
        "zh": "✅ 接受挑战",
    },
    "duel_done_head": {
        "ru": "⚔️ <b>Бой окончен!</b>",
        "en": "⚔️ <b>Battle over!</b>",
        "zh": "⚔️ <b>对决结束！</b>",
    },
    "arena_quick_created": {
        "ru": "Общий баттл! 🔥",
        "en": "Group battle! 🔥",
        "zh": "群战！🔥",
    },
    "arena_in": {
        "ru": "Ты в арене ⚔️",
        "en": "You're in the arena ⚔️",
        "zh": "你已进入竞技场 ⚔️",
    },
    "arena_private": {
        "ru": "⚔️ Арена — для группового чата. Добавь меня в группу и вызови /arena",
        "en": "⚔️ The arena is for group chats. Add me to a group and send /arena",
        "zh": "⚔️ 竞技场仅限群聊。把我拉进群，然后发送 /arena",
    },
    "arena_ask_photo": {
        "ru": "⚔️ {mention}, кинь фото сюда 👇\nЯ сразу впишу тебя в арену — со свежим МОГом, без повторных кнопок.",
        "en": "⚔️ {mention}, send a photo here 👇\nI'll add you to the arena right away — with a fresh MOG, no extra taps.",
        "zh": "⚔️ {mention}，在这里发张照片 👇\n我会立刻把你加进竞技场——带上最新的 MOG，不用再点按钮。",
    },
    "arena_need_join": {
        "ru": "Сначала жми «Я в деле» 👇",
        "en": "Tap “I'm in” first 👇",
        "zh": "先点「我参加」👇",
    },
    "arena_need_min": {
        "ru": "Нужно минимум {n} бойца",
        "en": "Need at least {n} fighters",
        "zh": "至少需要 {n} 名选手",
    },
    "arena_start_alert": {
        "ru": "Старт! 🔥",
        "en": "Start! 🔥",
        "zh": "开始！🔥",
    },
    "arena_left": {
        "ru": "Вышел из арены",
        "en": "Left the arena",
        "zh": "已退出竞技场",
    },
    "arena_not_in": {
        "ru": "Ты и не был в деле",
        "en": "You weren't in anyway",
        "zh": "你本来就没参加",
    },
    "arena_new_alert": {
        "ru": "Новая арена ⚔️",
        "en": "New arena ⚔️",
        "zh": "新竞技场 ⚔️",
    },
    "art_guard_closed": {
        "ru": "Бой уже закрыт — артефакты ни к чему 😈",
        "en": "The battle is already closed — no need for artifacts 😈",
        "zh": "对战已结束——道具没用了 😈",
    },
    "art_guard_not_yours": {
        "ru": "Это не твой бой 👀",
        "en": "That's not your battle 👀",
        "zh": "这不是你的对战 👀",
    },
    "art_free_used": {
        "ru": "Бесплатный уже брал сегодня — завтра 😉",
        "en": "You already took your free one today — tomorrow 😉",
        "zh": "今天已经领过免费的了——明天吧 😉",
    },
    "art_free_msg": {
        "ru": "🎁 <b>Бесплатный артефакт:</b> {emoji} {name} — {desc}",
        "en": "🎁 <b>Free artifact:</b> {emoji} {name} — {desc}",
        "zh": "🎁 <b>免费道具：</b>{emoji} {name} — {desc}",
    },
    "tt_private": {
        "ru": "🏟 Тестовый турнир — только в личке: напиши мне /tournament в ЛС.",
        "en": "🏟 The test tournament works only in private chat: message me /tournament in DM.",
        "zh": "🏟 测试锦标赛仅在私聊可用：私信我 /tournament。",
    },
    "tt_consent_hint": {
        "ru": "После согласия напиши /tournament ещё раз.",
        "en": "After consent, send /tournament again.",
        "zh": "同意后再发一次 /tournament。",
    },
    "tt_already_open": {
        "ru": "🏟 Турнир уже открыт — жми «Готово» или «Отмена».",
        "en": "🏟 The tournament is already open — tap “Done” or “Cancel”.",
        "zh": "🏟 锦标赛已开启——点「完成」或「取消」。",
    },
    "tt_max_reached": {
        "ru": "Максимум {n} фото. Жми «✅ Готово» — и разводим пары.",
        "en": "Maximum {n} photos. Tap “✅ Done” — and let's set up the pairs.",
        "zh": "最多 {n} 张照片。点「✅ 完成」——然后排列对阵。",
    },
    "tt_read_fail": {
        "ru": "Не смог прочитать это фото — пропустил 🤷",
        "en": "Couldn't read that photo — skipped 🤷",
        "zh": "无法读取这张照片——已跳过 🤷",
    },
    "tt_dup": {
        "ru": "📸 Это фото уже в сетке. Кидай другое — иначе сам с собой в паре.",
        "en": "📸 This photo is already in the bracket. Send another one — otherwise you'll face yourself.",
        "zh": "📸 这张照片已经在对阵表里了。换一张——不然要跟自己打。",
    },
    "tt_closed_alert": {
        "ru": "Турнир уже закрыт",
        "en": "The tournament is already closed",
        "zh": "锦标赛已关闭",
    },
    "tt_need_min": {
        "ru": "Нужно минимум {n} фото",
        "en": "Need at least {n} photos",
        "zh": "至少需要 {n} 张照片",
    },
    "tt_go_alert": {
        "ru": "Погнали 🎛",
        "en": "Here we go 🎛",
        "zh": "开始吧 🎛",
    },
    "tt_seed_over": {
        "ru": "Расстановка уже закончилась",
        "en": "Seeding is already over",
        "zh": "排位已结束",
    },
    "tt_no_slot": {
        "ru": "Такого слота нет",
        "en": "No such slot",
        "zh": "没有这个槽位",
    },
    "tt_slot_pick": {
        "ru": "Слот {n} — выбери второй",
        "en": "Slot {n} — pick a second one",
        "zh": "槽位 {n}——再选第二个",
    },
    "tt_swapped": {
        "ru": "Поменял {a} ↔ {b}",
        "en": "Swapped {a} ↔ {b}",
        "zh": "已交换 {a} ↔ {b}",
    },
    "tt_pick_cancelled": {
        "ru": "Отменил выбор",
        "en": "Selection cancelled",
        "zh": "已取消选择",
    },
    "tt_rendering": {
        "ru": "🎬 Рендерю постеры… {done}/{total}",
        "en": "🎬 Rendering posters… {done}/{total}",
        "zh": "🎬 正在渲染海报… {done}/{total}",
    },
    "tt_bracket_done": {
        "ru": "Сетка уже сыграна",
        "en": "The bracket has already been played",
        "zh": "对阵表已打完",
    },
    "tt_reset_alert": {
        "ru": "Заново 🔁",
        "en": "From scratch 🔁",
        "zh": "重新开始 🔁",
    },
    "dup_notice": {
        "ru": "📸 Это фото уже было в этом чате — его МОГ <b>{score}</b>{tier}.\nПовтор не пересчитываю: балл от него не меняется, карточка выше.",
        "en": "📸 This photo was already in this chat — its MOG is <b>{score}</b>{tier}.\nI don't recount repeats: the score won't change, the card is above.",
        "zh": "📸 这张照片已经在这个群里出现过了——它的 MOG 是 <b>{score}</b>{tier}。\n重复的不重算：分数不会变，卡片在上面。",
    },
    "roast_fail": {
        "ru": "⚠️ Нейронка сегодня стесняется (finish_reason={finish}). Попробуй другое фото: прямой ракурс, дневной свет, без очков.",
        "en": "⚠️ The neural net is feeling shy today (finish_reason={finish}). Try another photo: straight angle, daylight, no glasses.",
        "zh": "⚠️ 神经网络今天有点害羞（finish_reason={finish}）。换张照片试试：正面角度、白天光线、不戴眼镜。",
    },
    "err_busy": {
        "ru": "🧠 Нейронка сейчас перегружена (бесплатная модель). Кинь фото через минуту — вернётся. Скан «Слабые места» работает всегда.",
        "en": "🧠 The neural net is overloaded right now (free model). Send a photo again in a minute — it'll be back. The “Weak spots” scan always works.",
        "zh": "🧠 神经网络目前过载（免费模型）。过一分钟再发照片——它就恢复了。「弱点」扫描始终可用。",
    },
    "err_with_card_tail": {
        "ru": "\nПечать твоя 👆 Кнопки ниже живут без нейронки.",
        "en": "\nYour stamp is above 👆 The buttons below work without the neural net.",
        "zh": "\n你的印章在上面 👆 下面的按钮无需神经网络也能用。",
    },
    "err_try_other": {
        "ru": "\nПопробуй другое фото.",
        "en": "\nTry another photo.",
        "zh": "\n换张照片试试。",
    },
    "king_error": {
        "ru": "Не смог посчитать топ чата — попробуй позже.",
        "en": "Couldn't compute the chat leaderboard — try again later.",
        "zh": "无法计算群排行榜——请稍后再试。",
    },
    "metrics_unavailable": {
        "ru": "биометрия недоступна (лайт-режим хостинга)",
        "en": "biometry unavailable (hosting lite mode)",
        "zh": "生物识别不可用（托管轻量模式）",
    },
    "metrics_no_face": {
        "ru": "лицо не найдено",
        "en": "no face found",
        "zh": "未检测到人脸",
    },
    "metrics_no_calc": {
        "ru": "метрики не посчитались",
        "en": "metrics couldn't be computed",
        "zh": "指标无法计算",
    },
    "metrics_ui_fwhr": {
        "ru": "fWHR <b>{v}</b> · норм 1.8–2.0",
        "en": "fWHR <b>{v}</b> · norm 1.8–2.0",
        "zh": "fWHR <b>{v}</b> · 正常 1.8–2.0",
    },
    "metrics_ui_jaw": {
        "ru": "челюсть/скулы <b>{v}</b> · ≥0.9",
        "en": "jaw/cheeks <b>{v}</b> · ≥0.9",
        "zh": "下颌/颧骨 <b>{v}</b> · ≥0.9",
    },
    "metrics_ui_canthal": {
        "ru": "кантальн. <b>{v}°</b> · +hunter/−prey",
        "en": "canthal <b>{v}°</b> · +hunter/−prey",
        "zh": "眼裂倾斜 <b>{v}°</b> · +hunter/−prey",
    },
    "metrics_ui_asym": {
        "ru": "асимметрия <b>{v}%</b> · меньше=лучше",
        "en": "asymmetry <b>{v}%</b> · less=better",
        "zh": "不对称 <b>{v}%</b> · 越少越好",
    },
    "report_no_support": {
        "ru": "Контакт поддержки не настроен. Используй /forget или /legal.",
        "en": "Support contact isn't configured. Use /forget or /legal.",
        "zh": "未配置客服联系方式。请使用 /forget 或 /legal。",
    },
    "card_file_caption": {
        "ru": "🖼 Карточка файлом — без сжатия Telegram.",
        "en": "🖼 Card as a file — no Telegram compression.",
        "zh": "🖼 卡片以文件发送——不经 Telegram 压缩。",
    },
    "pay_err_bad": {
        "ru": "Некорректный платёж.",
        "en": "Invalid payment.",
        "zh": "无效的支付。",
    },
    "pay_err_artifact": {
        "ru": "Артефакт не распознан — попробуй ещё раз.",
        "en": "Artifact not recognized — try again.",
        "zh": "无法识别道具——请重试。",
    },
    "pay_err_not_found": {
        "ru": "Товар не найден — попробуй ещё раз.",
        "en": "Product not found — try again.",
        "zh": "未找到商品——请重试。",
    },
    "pay_err_owner_only": {
        "ru": "Тестовый товар доступен только владельцу.",
        "en": "The test product is available only to the owner.",
        "zh": "测试商品仅限所有者。",
    },
    "pay_err_season": {
        "ru": "Сезонный товар недоступен",
        "en": "The seasonal product is unavailable",
        "zh": "季节性商品暂不可用",
    },
    "artifact_pay_desc": {
        "ru": "Артефакт для МОГ-баттла #{id}: {desc}",
        "en": "Artifact for MOG battle #{id}: {desc}",
        "zh": "MOG 对战 #{id} 的道具：{desc}",
    },
})

# ------------------------------------------------------------------ товары Stars

_PRODUCTS: dict[str, dict[str, str]] = {
    "en": {
        "starter": "Starter pack",
        "rolls_5": "Reroll x5",
        "rolls_25": "Reroll x25",
        "rolls_100": "Reroll x100",
        "crit_token": "💎 Crit token (guaranteed Mythic on next photo)",
        "second_chance": "Second chance",
        "reroll": "🔄 Reroll",
        "studio": "🎨 MOG Studio (retouch)",
        "gift_reroll": "🎁 Gift: Reroll",
        "gift_studio": "🎁 Gift: Studio",
        "nye_pack": "🎄 New Year pack: 25 rolls + crit token",
        "test_1": "🧪 Test payment: 5 rolls",
    },
    "zh": {
        "starter": "新手礼包",
        "rolls_5": "重抽 x5",
        "rolls_25": "重抽 x25",
        "rolls_100": "重抽 x100",
        "crit_token": "💎 暴击券（下一张照片必出 Mythic）",
        "second_chance": "再来一次",
        "reroll": "🔄 重抽",
        "studio": "🎨 MOG 修图",
        "gift_reroll": "🎁 礼物：重抽",
        "gift_studio": "🎁 礼物：修图",
        "nye_pack": "🎄 新年礼包：25 次 + 暴击券",
        "test_1": "🧪 测试支付：5 次",
    },
}

_PUNCHLINES: dict[str, list[str]] = {
    "ru": [
        "Счёт зафиксирован нотариусом выдуманных наук. Апелляции принимаются только звёздами.",
        "Эксперты разошлись во мнениях, но сошлись в баре. Твой балл уже обсуждают без тебя.",
        "Замеры проведены линейкой, купленной на сдачу. Погрешность спишем на харизму.",
        "Результат заверен печатью «примерно». Кидай второе фото и держи стрик.",
        "Алгоритм трижды перепроверил и один раз присвистнул. Дальше — только легенда.",
        "Протокол подписан, свидетели подкуплены комплиментами. Балл обжалованию не подлежит.",
        "Коллегия псевдоучёных голосовала дважды: второй раз — чтобы поржать. Вердикт устоял.",
        "Лаборатория подтверждает: лицо настоящее, цифры выдуманные. Наука бессильна.",
    ],
    "en": [
        "The score was certified by a notary of made-up sciences. Appeals accepted in Stars only.",
        "Experts disagreed, then agreed at the bar. Your score is already being discussed without you.",
        "Measured with a ruler bought on change. We'll blame the error on charisma.",
        "Stamped “approximately”. Send another photo and keep the streak.",
        "The algorithm double-checked three times and whistled once. Legend status only from here.",
        "Protocol signed, witnesses bribed with compliments. The score cannot be appealed.",
        "The board of pseudo-scientists voted twice: the second time for laughs. Verdict stands.",
        "Lab confirms: the face is real, the numbers are made up. Science is helpless.",
    ],
    "zh": [
        "分数已由虚构科学公证处盖章，申诉只接受 Stars。",
        "专家意见不一，但在酒吧达成了共识。你的分数已经在你背后被讨论了。",
        "用找零买的尺子量出来的，误差就怪魅力吧。",
        "盖章「大约」。再发一张照片，保持连续记录。",
        "算法核对了三遍还吹了声口哨。接下来只有传说。",
        "协议已签，证人已被夸奖收买。分数不可申诉。",
        "伪科学家委员会投了两次票：第二次是为了笑。结论维持。",
        "实验室确认：脸是真的，数字是编的。科学无能为力。",
    ],
}
