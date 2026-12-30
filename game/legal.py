"""Юридический слой MOG: страница согласия + версия политики (RU / EN / 中文).

⚠️ Это НЕ юридическая консультация. Текст — рабочая заготовка под 152-ФЗ
(РФ) с учётом GDPR-терминов. Перед продакшеном показать юристу и вписать
оператора/контакты (env LEGAL_OPERATOR / LEGAL_CONTACT).
"""
from __future__ import annotations

import os
from html import escape

POLICY_VERSION = "2026-12-30"


_DEFAULT_OPERATOR = {
    "ru": "Владелец бота @lookernice_bot",
    "en": "Bot owner @lookernice_bot",
    "zh": "机器人所有者 @lookernice_bot",
}
_DEFAULT_CONTACT = {
    "ru": "Telegram: @lookernice_bot — /report или /forget",
    "en": "Telegram: @lookernice_bot — /report or /forget",
    "zh": "Telegram：@lookernice_bot — /report 或 /forget",
}


def _operator(lang: str = "ru") -> str:
    env = os.environ.get("LEGAL_OPERATOR", "").strip()
    if env:
        return env
    return _DEFAULT_OPERATOR.get(lang, _DEFAULT_OPERATOR["ru"])


def _contact(lang: str = "ru") -> str:
    env = os.environ.get("LEGAL_CONTACT", "").strip()
    if env:
        return env
    return _DEFAULT_CONTACT.get(lang, _DEFAULT_CONTACT["ru"])


def _e(s: str) -> str:
    return escape(s or "", quote=False)


def consent_short(lang: str = "ru") -> str:
    """Короткий текст согласия (для совместимости; основной источник — game.i18n)."""
    from . import i18n

    return i18n.t(lang, "consent_short")


_TEXT: dict[str, dict[str, str]] = {
    "ru": {
        "html_lang": "ru",
        "title": "MOG — согласие на обработку данных (18+)",
        "h1": "Согласие на обработку персональных данных",
        "sub": 'Игра «MOG» · <span class="pill">18+</span> · версия политики {ver} · обновлено {ver}',
        "short": (
            "<b>Коротко.</b> Отправляя фото и подтверждая согласие кнопкой, ты соглашаешься, что "
            "изображение лица и Telegram-идентификатор обрабатываются <b>исключительно для этой игры</b> "
            "(расчёт игрового балла «МОГ», баттлы, рейтинг). Фото не записывается на диск и не хранится "
            "в базе, балл выдуманный, сервис — только для лиц 18+."
        ),
        "h_operator": "1. Кто обрабатывает данные (оператор)",
        "p_operator": "Оператор: {op}<br>Контакт по вопросам данных: {ct}",
        "h_data": "2. Какие данные мы обрабатываем",
        "li_data": [
            "<b>Изображение лица</b> с присланного тобой фото (может относиться к биометрическим ПД).",
            "Telegram-идентификатор, имя, username и твои действия в боте (роллы, баттлы, покупки).",
            "Технический <b>необратимый хеш</b> фото — чтобы не считать одно и то же дважды.",
            "Записи о согласиях и событиях оплаты (товар, сумма в Stars; платёж обрабатывает Telegram, данные карты нам не передаются).",
        ],
        "h_purpose": "3. Зачем (цель обработки)",
        "p_purpose": (
            "Только для работы игры: рассчитать игровой балл «МОГ», показать разбор, провести баттлы "
            "и рейтинг. Балл — <b>выдуманный и развлекательный</b>, это <b>не</b> медицинская, "
            "психологическая или профессиональная оценка внешности."
        ),
        "h_retention": "4. Сколько храним",
        "p_retention": (
            "Само фото <b>не записывается на диск и не сохраняется в базе</b>: байты обрабатываются "
            "в оперативной памяти и удаляются (≤ 15 минут — для кнопок «Подробный разбор» и «Реролл»). "
            "В БД остаются необратимый хеш, баллы, согласие и история действий. Резервные копии базы "
            "(без фото) хранятся в Cloudflare KV. Удалить данные можно командой /forget или через поддержку."
        ),
        "h_third": "5. Передача третьим лицам и трансграничная передача",
        "p_third": (
            "Для генерации текста фото отправляется во <b>внешние нейросетевые сервисы</b> "
            "(Google, Groq, Zhipu, DashScope, OpenRouter и подобные) — это <b>трансграничная передача</b>. "
            "База и резервные копии размещаются у зарубежных хостинг-провайдеров (Render, Cloudflare). "
            "Мы не продаём данные рекламодателям."
        ),
        "h_basis": "6. Правовое основание",
        "p_basis": (
            "Обработка — на основании твоего <b>согласия</b> (ст. 6 и ст. 9/ст. 11 152-ФЗ; в терминах GDPR — "
            "Art. 6(1)(a), для специальных категорий — Art. 9(2)(a)). Согласие подтверждается кнопкой "
            "перед первым фото и фиксируется с версией политики."
        ),
        "h_rights": "7. Твои права",
        "li_rights": [
            "Отозвать согласие в любой момент — /forget удаляет профиль, согласие, роллы, события и связанные записи.",
            "Запросить доступ, уточнение или удаление своих данных.",
            "Обжаловать обработку в надзорном органе (в РФ — Роскомнадзор).",
        ],
        "p_contact": "Для реализации прав пиши: {ct}",
        "h_age": "8. Возраст и чужие фото",
        "p_age": (
            "Сервис <b>только для лиц 18+</b>. Подтверждая согласие кнопкой, ты подтверждаешь, что тебе 18+. "
            "Отправляя фото других людей, ты подтверждаешь, что получил их согласие; не отправляй фото несовершеннолетних."
        ),
        "h_disclaimer": "9. Отказ от ответственности",
        "p_disclaimer": (
            "Игра не является медицинской, косметологической или иной профессиональной услугой. "
            "Любые «баллы», «замеры» и «диагнозы» — художественный вымысел для развлечения."
        ),
    },
    "en": {
        "html_lang": "en",
        "title": "MOG — personal data consent (18+)",
        "h1": "Personal Data Processing Consent",
        "sub": 'Game “MOG” · <span class="pill">18+</span> · policy version {ver} · updated {ver}',
        "short": (
            "<b>In short.</b> By sending a photo and confirming with the button you agree that your face image "
            "and Telegram ID are processed <b>solely for this game</b> (calculating the game “MOG” score, battles, "
            "leaderboard). Photos are not written to disk or stored in the database; the score is fictional; 18+ only."
        ),
        "h_operator": "1. Who processes the data (operator)",
        "p_operator": "Operator: {op}<br>Data contact: {ct}",
        "h_data": "2. What data we process",
        "li_data": [
            "<b>Face image</b> from the photo you send (may qualify as biometric personal data).",
            "Telegram ID, name, username and your actions in the bot (rolls, battles, purchases).",
            "An irreversible technical <b>hash</b> of the photo — to avoid scoring the same image twice.",
            "Consent records and payment events (product, Stars amount; payment is processed by Telegram, card data is never sent to us).",
        ],
        "h_purpose": "3. Purpose of processing",
        "p_purpose": (
            "Only to operate the game: calculate the game score “MOG”, show the breakdown, run battles and the "
            "leaderboard. The score is <b>fictional and for entertainment</b>; it is <b>not</b> a medical, "
            "psychological or professional evaluation of appearance."
        ),
        "h_retention": "4. How long we keep it",
        "p_retention": (
            "Photos are <b>not written to disk or stored in the database</b>: bytes are processed in RAM and deleted "
            "(≤ 15 minutes — needed for the “Full breakdown” and “Reroll” buttons). The DB keeps an irreversible hash, "
            "scores, consent and action history. Database backups (without photos) are stored in Cloudflare KV. "
            "You can erase your data with /forget or via support."
        ),
        "h_third": "5. Third parties and cross-border transfer",
        "p_third": (
            "To generate text, the photo is sent to <b>external neural network providers</b> "
            "(Google, Groq, Zhipu, DashScope, OpenRouter and similar) — this is a <b>cross-border transfer</b>. "
            "The database and backups are hosted by foreign providers (Render, Cloudflare). "
            "We do not sell data to advertisers."
        ),
        "h_basis": "6. Legal basis",
        "p_basis": (
            "Processing is based on your <b>consent</b> (Russian Federal Law No. 152-FZ, Art. 6 and Art. 9/11; "
            "under GDPR — Art. 6(1)(a), and for special categories — Art. 9(2)(a)). Consent is confirmed by a button "
            "before your first photo and recorded with the policy version."
        ),
        "h_rights": "7. Your rights",
        "li_rights": [
            "Withdraw consent at any time — /forget deletes the profile, consent, rolls, events and related records.",
            "Request access, correction or deletion of your data.",
            "Lodge a complaint with a supervisory authority (in Russia — Roskomnadzor).",
        ],
        "p_contact": "To exercise your rights contact: {ct}",
        "h_age": "8. Age and other people's photos",
        "p_age": (
            "The service is <b>for persons 18+ only</b>. By confirming consent with the button you confirm you are 18+. "
            "By sending photos of other people you confirm you have their consent; do not send photos of minors."
        ),
        "h_disclaimer": "9. Disclaimer",
        "p_disclaimer": (
            "This game is not a medical, cosmetic or other professional service. Any “scores”, “measurements” "
            "or “diagnoses” are fiction for entertainment."
        ),
    },
    "zh": {
        "html_lang": "zh",
        "title": "MOG — 个人数据处理同意（18+）",
        "h1": "个人数据处理同意书",
        "sub": '游戏「MOG」· <span class="pill">18+</span> · 政策版本 {ver} · 更新 {ver}',
        "short": (
            "<b>简要说明。</b>发送照片并点击按钮确认，即表示你同意你的面部图像和 Telegram ID "
            "<b>仅用于本游戏</b>（计算游戏「MOG」分数、对战和排行榜）。照片不会写入磁盘或保存在数据库中；"
            "分数是虚构的；仅限 18+ 用户。"
        ),
        "h_operator": "1. 数据处理者（运营方）",
        "p_operator": "运营方：{op}<br>数据事务联系：{ct}",
        "h_data": "2. 我们处理哪些数据",
        "li_data": [
            "你发送照片中的<b>面部图像</b>（可能属于生物识别个人数据）。",
            "Telegram ID、姓名、用户名以及你在机器人中的操作（抽取、对战、购买）。",
            "照片的技术性<b>不可逆哈希</b>——用于避免重复计算同一张图片。",
            "同意记录和支付事件（商品、Stars 金额；支付由 Telegram 处理，我们不会收到银行卡数据）。",
        ],
        "h_purpose": "3. 处理目的",
        "p_purpose": (
            "仅用于运行游戏：计算游戏分数「MOG」、展示点评、进行对战和排行榜。分数是<b>虚构的娱乐内容</b>，"
            "<b>不是</b>医疗、心理或专业的外貌评价。"
        ),
        "h_retention": "4. 保存期限",
        "p_retention": (
            "照片<b>不会写入磁盘，也不会保存在数据库中</b>：字节仅在内存中处理并删除（最多 15 分钟——"
            "用于「详细分析」和「重抽」按钮）。数据库中仅保留不可逆哈希、分数、同意记录和操作历史。"
            "数据库备份（不含照片）存储在 Cloudflare KV。你可以使用 /forget 或联系客服删除数据。"
        ),
        "h_third": "5. 第三方与跨境传输",
        "p_third": (
            "为生成文字，照片会发送给<b>外部神经网络服务商</b>（Google、Groq、Zhipu、DashScope、OpenRouter 等）——"
            "这属于<b>跨境传输</b>。数据库和备份托管在境外服务商（Render、Cloudflare）。"
            "我们不会向广告商出售数据。"
        ),
        "h_basis": "6. 法律依据",
        "p_basis": (
            "处理基于你的<b>同意</b>（俄罗斯《个人数据法》第 152-FZ 号第 6 条及第 9/11 条；GDPR 第 6(1)(a) 条，"
            "特殊类别为第 9(2)(a) 条）。同意通过首次发送照片前的按钮确认，并记录政策版本。"
        ),
        "h_rights": "7. 你的权利",
        "li_rights": [
            "随时撤回同意——/forget 会删除个人资料、同意记录、抽取记录、事件及相关数据。",
            "请求访问、更正或删除你的数据。",
            "向监管机构投诉（俄罗斯为 Roskomnadzor）。",
        ],
        "p_contact": "行使权利请联系：{ct}",
        "h_age": "8. 年龄与他人照片",
        "p_age": (
            "本服务<b>仅限 18 岁以上人士</b>。点击按钮确认同意即表示你已满 18 岁。"
            "发送他人照片即表示你已获得对方同意；请勿发送未成年人的照片。"
        ),
        "h_disclaimer": "9. 免责声明",
        "p_disclaimer": (
            "本游戏不是医疗、美容或其他专业服务。任何「分数」「测量」或「诊断」均为娱乐性虚构内容。"
        ),
    },
}


def page_html(
    base_url: str = "",
    operator: str | None = None,
    contact: str | None = None,
    lang: str = "ru",
    links_mode: str = "query",
) -> str:
    """Полная страница согласия/политики (HTML, RU/EN/中文).

    links_mode="query" — переключатель языка через ?lang=en|zh (Render).
    links_mode="path"  — статические подпапки ../, ./ , ../zh/ (Netlify).
    """
    if lang not in _TEXT:
        lang = "ru"
    t = _TEXT[lang]
    op = _e(operator or _operator(lang))
    ct = _e(contact or _contact(lang))
    ver = _e(POLICY_VERSION)
    hl = _e(t["html_lang"])
    lis = lambda items: "".join(f"<li>{x}</li>" for x in items)  # noqa: E731
    if links_mode == "path":
        hrefs = {"ru": "../", "en": "./", "zh": "../zh/"}
    else:
        hrefs = {"ru": "?lang=ru", "en": "?lang=en", "zh": "?lang=zh"}
    on_attr = ' class="on"'
    parts = []
    for code, label in (("ru", "RU"), ("en", "EN"), ("zh", "中文")):
        cls = on_attr if code == lang else ""
        parts.append(f'<a href="{hrefs[code]}"{cls}>{label}</a>')
    lang_links = " · ".join(parts)
    return f"""<!doctype html>
<html lang="{hl}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{t['title']}</title>
<style>
  :root {{ color-scheme: dark; }}
  * {{ box-sizing: border-box; }}
  body {{ margin:0; padding:24px 16px 64px; background:#0d0f14; color:#e7e9ee;
         font:16px/1.6 -apple-system,Segoe UI,Roboto,Arial,sans-serif; }}
  main {{ max-width:760px; margin:0 auto; }}
  h1 {{ font-size:26px; margin:0 0 4px; }}
  h2 {{ font-size:18px; margin:28px 0 8px; color:#fff; }}
  .sub {{ color:#9aa3b2; margin:0 0 20px; }}
  .card {{ background:#141821; border:1px solid #232a38; border-radius:14px;
           padding:16px 18px; margin:16px 0; }}
  .warn {{ border-color:#5a2a2a; background:#1c1416; }}
  ul {{ margin:8px 0 0; padding-left:20px; }}
  li {{ margin:6px 0; }}
  code {{ background:#0a0c10; padding:1px 6px; border-radius:6px; color:#cfe3ff; }}
  a {{ color:#7ab7ff; }}
  .pill {{ display:inline-block; background:#212a3a; border-radius:999px;
           padding:2px 10px; font-size:13px; color:#cfe3ff; }}
  footer {{ color:#8b93a3; font-size:13px; margin-top:32px; }}
  .langs {{ float:right; font-size:13px; color:#8b93a3; }}
  .langs a {{ text-decoration:none; }}
  .langs a.on {{ color:#fff; font-weight:700; }}
</style>
</head>
<body>
<main>
  <div class="langs">{lang_links}</div>
  <h1>{t['h1']}</h1>
  <p class="sub">{t['sub'].format(ver=ver)}</p>

  <div class="card warn">{t['short']}</div>

  <h2>{t['h_operator']}</h2>
  <p>{t['p_operator'].format(op=op, ct=ct)}</p>

  <h2>{t['h_data']}</h2>
  <ul>{lis(t['li_data'])}</ul>

  <h2>{t['h_purpose']}</h2>
  <p>{t['p_purpose']}</p>

  <h2>{t['h_retention']}</h2>
  <p>{t['p_retention']}</p>

  <h2>{t['h_third']}</h2>
  <p>{t['p_third']}</p>

  <h2>{t['h_basis']}</h2>
  <p>{t['p_basis']}</p>

  <h2>{t['h_rights']}</h2>
  <ul>{lis(t['li_rights'])}</ul>
  <p>{t['p_contact'].format(ct=ct)}</p>

  <h2>{t['h_age']}</h2>
  <p>{t['p_age']}</p>

  <h2>{t['h_disclaimer']}</h2>
  <p>{t['p_disclaimer']}</p>

  <footer>
    © MOG · {t['sub'].format(ver=ver)} · {op} · {ct}
  </footer>
</main>
</body>
</html>"""
