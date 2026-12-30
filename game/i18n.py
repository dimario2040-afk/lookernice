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
