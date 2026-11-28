"""
Interface translations for Lazy Alice (English, Russian, Uzbek).

Only menus and system messages are translated here. The Rate
Confirmation output itself is NOT translated: it keeps the exact
format (default or the user's custom template).

Usage:
    lang = await get_user_lang(user_id, message.from_user.language_code)
    await message.answer(t("help_text", lang))
"""

import logging
from typing import Dict, Optional

from sqlalchemy import select, update

from database.connection import AsyncSessionLocal
from database.models import User


logger = logging.getLogger("LazyAlice.i18n")

SUPPORTED_LANGUAGES = ("en", "ru", "uz")
DEFAULT_LANGUAGE = "en"

LANGUAGE_NAMES = {
    "en": "🇺🇸 English",
    "ru": "🇷🇺 Русский",
    "uz": "🇺🇿 O‘zbekcha",
}


# ============================================================
# Texts
# ============================================================

TEXTS: Dict[str, Dict[str, str]] = {

    # ---------------- /start ----------------

    "start_checking": {
        "en": "⏳ <b>Checking your access...</b>",
        "ru": "⏳ <b>Проверяю ваш доступ...</b>",
        "uz": "⏳ <b>Kirish huquqingizni tekshiryapman...</b>",
    },
    "welcome_pro": {
        "en": (
            "❤️ <b>Welcome back, {name}!</b>\n\n"
            "Status: <b>Pro ✅ (Unlimited)</b>\n"
            "Valid until: <b>{expiry}</b>\n\n"
            "Ready to work? Drop a <b>Rate Confirmation</b> here: "
            "PDF, photo or screenshot. 🥱"
        ),
        "ru": (
            "❤️ <b>С возвращением, {name}!</b>\n\n"
            "Статус: <b>Pro ✅ (Безлимит)</b>\n"
            "Действует до: <b>{expiry}</b>\n\n"
            "Готовы работать? Отправьте <b>Rate Confirmation</b>: "
            "PDF, фото или скриншот. 🥱"
        ),
        "uz": (
            "❤️ <b>Qaytganingizdan xursandman, {name}!</b>\n\n"
            "Status: <b>Pro ✅ (Cheksiz)</b>\n"
            "Amal qiladi: <b>{expiry}</b> gacha\n\n"
            "Ishga tayyormisiz? <b>Rate Confirmation</b> yuboring: "
            "PDF, rasm yoki skrinshot. 🥱"
        ),
    },
    "welcome_trial": {
        "en": (
            "👋 <b>Welcome to Lazy Alice, {name}!</b>\n\n"
            "I turn messy US Rate Confirmations into clean, "
            "ready-to-send load messages in seconds.\n\n"
            "🎁 <b>Free trial:</b> {left} of {total} free RCs left.\n"
            "Just send me a PDF, photo or screenshot of an RC.\n\n"
            "👥 Invite a driver with /invite and you both get "
            "<b>{ref_days} days of Pro</b>."
        ),
        "ru": (
            "👋 <b>Добро пожаловать в Lazy Alice, {name}!</b>\n\n"
            "Я превращаю запутанные американские Rate Confirmation "
            "в аккуратные готовые сообщения о грузе за секунды.\n\n"
            "🎁 <b>Пробный период:</b> осталось {left} из {total} "
            "бесплатных RC.\n"
            "Просто отправьте PDF, фото или скриншот RC.\n\n"
            "👥 Пригласите водителя через /invite, и вы оба получите "
            "<b>{ref_days} дней Pro</b>."
        ),
        "uz": (
            "👋 <b>Lazy Alice’ga xush kelibsiz, {name}!</b>\n\n"
            "Men chalkash AQSh Rate Confirmation’larini bir necha "
            "soniyada toza, yuborishga tayyor yuk xabariga "
            "aylantiraman.\n\n"
            "🎁 <b>Bepul sinov:</b> {total} ta bepul RC’dan {left} tasi "
            "qoldi.\n"
            "RC’ning PDF, rasm yoki skrinshotini yuboring.\n\n"
            "👥 /invite orqali haydovchini taklif qiling, ikkalangiz "
            "ham <b>{ref_days} kunlik Pro</b> olasiz."
        ),
    },
    "welcome_no_trial": {
        "en": (
            "👋 <b>Welcome back, {name}!</b>\n\n"
            "Your free trial is used up. Get <b>Pro</b> for unlimited "
            "Rate Confirmations with /plans.\n\n"
            "👥 Or invite a driver with /invite: you both get "
            "<b>{ref_days} days of Pro</b> for free."
        ),
        "ru": (
            "👋 <b>С возвращением, {name}!</b>\n\n"
            "Пробный период закончился. Оформите <b>Pro</b> для "
            "безлимитной обработки RC: /plans\n\n"
            "👥 Или пригласите водителя через /invite: вы оба получите "
            "<b>{ref_days} дней Pro</b> бесплатно."
        ),
        "uz": (
            "👋 <b>Qaytganingizdan xursandman, {name}!</b>\n\n"
            "Bepul sinov tugadi. Cheksiz RC uchun <b>Pro</b> oling: "
            "/plans\n\n"
            "👥 Yoki /invite orqali haydovchini taklif qiling: ikkalangiz "
            "ham bepul <b>{ref_days} kunlik Pro</b> olasiz."
        ),
    },
    "btn_privacy": {
        "en": "🔒 Privacy",
        "ru": "🔒 Конфиденциальность",
        "uz": "🔒 Maxfiylik",
    },
    "btn_plans": {
        "en": "✨ Pro Plans",
        "ru": "✨ Тарифы Pro",
        "uz": "✨ Pro tariflar",
    },
    "btn_invite": {
        "en": "👥 Invite & get Pro",
        "ru": "👥 Пригласить и получить Pro",
        "uz": "👥 Taklif qilib Pro olish",
    },
    "btn_language": {
        "en": "🌐 Language",
        "ru": "🌐 Язык",
        "uz": "🌐 Til",
    },
    "btn_help": {
        "en": "❓ Help",
        "ru": "❓ Помощь",
        "uz": "❓ Yordam",
    },
    "referral_welcome": {
        "en": (
            "🤝 You joined with a friend’s invite. Process your first "
            "RC and you <b>both get {days} days of Pro</b>."
        ),
        "ru": (
            "🤝 Вы пришли по приглашению друга. Обработайте первый RC, "
            "и вы <b>оба получите {days} дней Pro</b>."
        ),
        "uz": (
            "🤝 Siz do‘stingiz taklifi bilan keldingiz. Birinchi RC’ni "
            "ishlating va <b>ikkalangiz {days} kunlik Pro</b> olasiz."
        ),
    },

    # ---------------- Privacy ----------------

    "privacy_text": {
        "en": (
            "🔒 <b>Lazy Alice Privacy & Data Policy</b>\n\n"
            "1. <b>PDF and photo files</b> are used only while Alice "
            "processes your request and are deleted from temporary "
            "storage right after.\n\n"
            "2. <b>Load history:</b> Alice keeps a short summary of each "
            "processed load (broker, load #, pickup and delivery city, "
            "dates, miles, rate, weight) so you can use /history, "
            "/week and /export. It is kept for 12 months and then deleted "
            "automatically. The values of your last 7 days of load messages "
            "are also kept so you can fix them with /change. "
            "The full document text is never stored. "
            "Delete it anytime with /delete_history.\n\n"
            "3. <b>24-hour chat memory:</b> normal text conversations "
            "are stored for up to 24 hours so Alice can follow the "
            "conversation, then deleted automatically.\n\n"
            "4. <b>Security:</b> your data is never sold. Your Telegram "
            "ID is used for your account, subscription, settings and "
            "usage.\n\n"
            "5. <b>AI processing:</b> Alice uses an external AI service "
            "to read documents and generate replies.\n\n"
            "<i>By using Alice, you agree to these terms.</i>"
        ),
        "ru": (
            "🔒 <b>Политика конфиденциальности Lazy Alice</b>\n\n"
            "1. <b>PDF и фото</b> используются только во время обработки "
            "и сразу удаляются из временного хранилища.\n\n"
            "2. <b>История грузов:</b> Alice хранит краткую сводку по "
            "каждому грузу (брокер, номер груза, города погрузки и "
            "выгрузки, даты, мили, ставка, вес) для команд /history, "
            "/week и /export. Она хранится 12 месяцев и затем удаляется "
            "автоматически. Данные сообщений о грузах за последние 7 дней "
            "тоже хранятся, чтобы их можно было исправить через /change. "
            "Полный текст документа не хранится. "
            "Удалить историю: /delete_history.\n\n"
            "3. <b>Память чата 24 часа:</b> обычные переписки хранятся "
            "до 24 часов, чтобы Alice понимала контекст, затем "
            "удаляются автоматически.\n\n"
            "4. <b>Безопасность:</b> ваши данные никогда не продаются. "
            "Telegram ID используется для аккаунта, подписки, настроек "
            "и статистики использования.\n\n"
            "5. <b>Обработка ИИ:</b> Alice использует внешний ИИ-сервис "
            "для чтения документов и ответов.\n\n"
            "<i>Используя Alice, вы соглашаетесь с этими условиями.</i>"
        ),
        "uz": (
            "🔒 <b>Lazy Alice maxfiylik siyosati</b>\n\n"
            "1. <b>PDF va rasmlar</b> faqat so‘rovingizni ishlash "
            "vaqtida ishlatiladi va darhol vaqtinchalik xotiradan "
            "o‘chiriladi.\n\n"
            "2. <b>Yuklar tarixi:</b> Alice har bir yuk bo‘yicha qisqa "
            "ma’lumotni saqlaydi (broker, yuk raqami, yuklash va "
            "tushirish shahri, sanalar, mil, narx, og‘irlik). Bu /history, "
            "/week va /export uchun kerak. U 12 oy saqlanadi, so‘ng "
            "avtomatik o‘chiriladi. Oxirgi 7 kunlik yuk xabarlari ma’lumoti "
            "ham /change orqali tuzatish uchun saqlanadi. Hujjatning to‘liq matni "
            "saqlanmaydi. O‘chirish: /delete_history.\n\n"
            "3. <b>24 soatlik chat xotirasi:</b> oddiy yozishmalar "
            "suhbatni tushunish uchun 24 soatgacha saqlanadi, so‘ng "
            "avtomatik o‘chiriladi.\n\n"
            "4. <b>Xavfsizlik:</b> ma’lumotlaringiz hech qachon "
            "sotilmaydi. Telegram ID akkaunt, obuna, sozlamalar va "
            "foydalanish statistikasi uchun ishlatiladi.\n\n"
            "5. <b>Sun’iy intellekt:</b> Alice hujjatlarni o‘qish va "
            "javob berish uchun tashqi AI xizmatidan foydalanadi.\n\n"
            "<i>Alice’dan foydalanib, siz ushbu shartlarga rozilik "
            "bildirasiz.</i>"
        ),
    },

    # ---------------- /help ----------------

    "help_text": {
        "en": (
            "❓ <b>Lazy Alice Help</b>\n\n"
            "📄 <b>Send a Rate Confirmation</b> as a PDF, photo or "
            "screenshot. Several screenshots of one RC? Send them "
            "together as one album.\n\n"
            "⚙️ <b>Custom format</b>\n"
            "/set_template — teach Alice your format\n"
            "/my_template — view your format\n"
            "/reset_template — back to default\n\n"
            "✏️ <b>Fix a load</b>\n"
            "Reply to a load message with /change, e.g. /change rate 2800\n\n"
            "📊 <b>Your loads</b>\n"
            "/history — last 10 loads\n"
            "/week — this week’s earnings\n"
            "/export — all loads as a CSV file (Excel / Google Sheets)\n\n"
            "💎 <b>Account</b>\n"
            "/status — subscription status\n"
            "/plans — Pro plans\n"
            "/invite — invite a driver, get free Pro\n"
            "/settings — language and weekly summary\n"
            "/privacy — privacy\n\n"
            "💬 You can also just chat with Alice.\n\n"
            "Support: @lazyalice_admin"
        ),
        "ru": (
            "❓ <b>Помощь Lazy Alice</b>\n\n"
            "📄 <b>Отправьте Rate Confirmation</b>: PDF, фото или "
            "скриншот. Несколько скриншотов одного RC? Отправьте их "
            "вместе одним альбомом.\n\n"
            "⚙️ <b>Свой формат</b>\n"
            "/set_template — научить Alice вашему формату\n"
            "/my_template — посмотреть формат\n"
            "/reset_template — вернуть стандартный\n\n"
            "✏️ <b>Исправить груз</b>\n"
            "Ответьте на сообщение о грузе: /change ставка 2800\n\n"
            "📊 <b>Ваши грузы</b>\n"
            "/history — последние 10 грузов\n"
            "/week — заработок за неделю\n"
            "/export — все грузы в CSV (Excel / Google Sheets)\n\n"
            "💎 <b>Аккаунт</b>\n"
            "/status — статус подписки\n"
            "/plans — тарифы Pro\n"
            "/invite — пригласить водителя и получить Pro\n"
            "/settings — язык и недельная сводка\n"
            "/privacy — конфиденциальность\n\n"
            "💬 С Alice можно просто поговорить.\n\n"
            "Поддержка: @lazyalice_admin"
        ),
        "uz": (
            "❓ <b>Lazy Alice yordam</b>\n\n"
            "📄 <b>Rate Confirmation yuboring</b>: PDF, rasm yoki "
            "skrinshot. Bitta RC’ning bir nechta skrinshoti bormi? "
            "Ularni bitta albom qilib yuboring.\n\n"
            "⚙️ <b>Shaxsiy format</b>\n"
            "/set_template — Alice’ga formatingizni o‘rgatish\n"
            "/my_template — formatni ko‘rish\n"
            "/reset_template — standart formatga qaytish\n\n"
            "✏️ <b>Yukni tuzatish</b>\n"
            "Yuk xabariga javob yozing: /change narx 2800\n\n"
            "📊 <b>Yuklaringiz</b>\n"
            "/history — oxirgi 10 ta yuk\n"
            "/week — shu haftalik daromad\n"
            "/export — barcha yuklar CSV faylda (Excel / Google Sheets)\n\n"
            "💎 <b>Akkaunt</b>\n"
            "/status — obuna holati\n"
            "/plans — Pro tariflar\n"
            "/invite — haydovchini taklif qilib, bepul Pro olish\n"
            "/settings — til va haftalik hisobot\n"
            "/privacy — maxfiylik\n\n"
            "💬 Alice bilan oddiy suhbatlashish ham mumkin.\n\n"
            "Yordam: @lazyalice_admin"
        ),
    },

    # ---------------- /settings & language ----------------

    "settings_text": {
        "en": (
            "⚙️ <b>Settings</b>\n\n"
            "🌐 Language: <b>{language}</b>\n"
            "📊 Monday weekly summary: <b>{weekly}</b>\n\n"
            "🛠 /set_template — teach me your load format\n"
            "📋 /my_template — see your active format\n"
            "🔄 /reset_template — back to the default style\n\n"
            "🌡 Reefer temperature is added automatically when the RC "
            "actually states one."
        ),
        "ru": (
            "⚙️ <b>Настройки</b>\n\n"
            "🌐 Язык: <b>{language}</b>\n"
            "📊 Сводка по понедельникам: <b>{weekly}</b>\n\n"
            "🛠 /set_template — научить меня вашему формату\n"
            "📋 /my_template — текущий формат\n"
            "🔄 /reset_template — стандартный формат\n\n"
            "🌡 Температура рефа добавляется автоматически, если она "
            "указана в RC."
        ),
        "uz": (
            "⚙️ <b>Sozlamalar</b>\n\n"
            "🌐 Til: <b>{language}</b>\n"
            "📊 Dushanba haftalik hisoboti: <b>{weekly}</b>\n\n"
            "🛠 /set_template — formatingizni o‘rgatish\n"
            "📋 /my_template — joriy format\n"
            "🔄 /reset_template — standart formatga qaytish\n\n"
            "🌡 Reefer harorati RC’da ko‘rsatilgan bo‘lsa, avtomatik "
            "qo‘shiladi."
        ),
    },
    "on": {"en": "On ✅", "ru": "Вкл ✅", "uz": "Yoqilgan ✅"},
    "off": {"en": "Off ❌", "ru": "Выкл ❌", "uz": "O‘chirilgan ❌"},
    "btn_weekly_toggle": {
        "en": "📊 Weekly summary: on/off",
        "ru": "📊 Недельная сводка: вкл/выкл",
        "uz": "📊 Haftalik hisobot: yoq/o‘chir",
    },
    "lang_choose": {
        "en": "🌐 Choose your language:",
        "ru": "🌐 Выберите язык:",
        "uz": "🌐 Tilni tanlang:",
    },
    "lang_set": {
        "en": "✅ Language set to English.",
        "ru": "✅ Язык изменён на русский.",
        "uz": "✅ Til o‘zbekchaga o‘zgartirildi.",
    },

    # ---------------- Template setup ----------------

    "tpl_guide": {
        "en": (
            "⚙️ <b>Teach Me Your Style!</b>\n\n"
            "Paste one previous load message formatted exactly the way "
            "you want Alice to send future loads.\n\n"
            "Alice will learn the structure, spacing, emojis, labels "
            "and notes automatically.\n\n"
            "🌡 <b>Reefer loads are automatic.</b>\n"
            "You don’t need to add temperature fields. If the RC "
            "contains a real temperature requirement, Alice adds it. "
            "Dry loads stay clean.\n\n"
            "⚠️ <i>Your example must be at least 20 characters long.</i>"
        ),
        "ru": (
            "⚙️ <b>Научите меня своему стилю!</b>\n\n"
            "Вставьте одно прошлое сообщение о грузе ровно в том "
            "формате, в котором Alice должна отправлять грузы.\n\n"
            "Alice сама запомнит структуру, отступы, эмодзи, подписи "
            "и заметки.\n\n"
            "🌡 <b>Реф-грузы обрабатываются автоматически.</b>\n"
            "Поля температуры добавлять не нужно. Если в RC указана "
            "температура, Alice добавит её. Сухие грузы остаются "
            "чистыми.\n\n"
            "⚠️ <i>Пример должен быть не короче 20 символов.</i>"
        ),
        "uz": (
            "⚙️ <b>Menga uslubingizni o‘rgating!</b>\n\n"
            "Alice keyingi yuklarni qaysi formatda yuborishini "
            "xohlasangiz, aynan shu formatdagi oldingi yuk xabarini "
            "yuboring.\n\n"
            "Alice tuzilma, bo‘shliqlar, emoji, sarlavha va "
            "eslatmalarni avtomatik o‘rganadi.\n\n"
            "🌡 <b>Reefer yuklar avtomatik.</b>\n"
            "Harorat maydonlarini qo‘shish shart emas. RC’da harorat "
            "talabi bo‘lsa, Alice o‘zi qo‘shadi. Dry yuklar toza "
            "qoladi.\n\n"
            "⚠️ <i>Namuna kamida 20 belgidan iborat bo‘lishi kerak.</i>"
        ),
    },
    "tpl_cancel_btn": {
        "en": "❌ Cancel Setup",
        "ru": "❌ Отменить",
        "uz": "❌ Bekor qilish",
    },
    "tpl_need_example": {
        "en": "🙄 I need a real example.\n\nPaste a full formatted load message.",
        "ru": "🙄 Нужен настоящий пример.\n\nВставьте полное сообщение о грузе.",
        "uz": "🙄 Menga haqiqiy namuna kerak.\n\nTo‘liq yuk xabarini yuboring.",
    },
    "tpl_processing": {
        "en": "🧠 <b>Processing your template...</b>\n<i>Alice is learning your style.</i>",
        "ru": "🧠 <b>Обрабатываю шаблон...</b>\n<i>Alice изучает ваш стиль.</i>",
        "uz": "🧠 <b>Shablon ishlanmoqda...</b>\n<i>Alice uslubingizni o‘rganmoqda.</i>",
    },
    "tpl_saved": {
        "en": (
            "✅ <b>Template saved!</b>\n\n"
            "Alice learned your format. Future Rate Confirmations will "
            "follow your style.\n\n"
            "🌡 Reefer temperature will appear automatically when the "
            "load actually requires it."
        ),
        "ru": (
            "✅ <b>Шаблон сохранён!</b>\n\n"
            "Alice запомнила ваш формат. Следующие RC будут в вашем "
            "стиле.\n\n"
            "🌡 Температура рефа появится автоматически, когда она "
            "действительно нужна."
        ),
        "uz": (
            "✅ <b>Shablon saqlandi!</b>\n\n"
            "Alice formatingizni o‘rgandi. Keyingi RC’lar sizning "
            "uslubingizda bo‘ladi.\n\n"
            "🌡 Reefer harorati kerak bo‘lganda avtomatik chiqadi."
        ),
    },
    "tpl_failed": {
        "en": (
            "🙄 <b>Something went wrong.</b>\n\n"
            "Your template was not changed. Please try /set_template again."
        ),
        "ru": (
            "🙄 <b>Что-то пошло не так.</b>\n\n"
            "Шаблон не изменён. Попробуйте /set_template ещё раз."
        ),
        "uz": (
            "🙄 <b>Nimadir xato ketdi.</b>\n\n"
            "Shabloningiz o‘zgarmadi. /set_template ni qayta urinib ko‘ring."
        ),
    },
    "tpl_cancelled": {
        "en": "🔄 <b>Template setup cancelled.</b>",
        "ru": "🔄 <b>Настройка шаблона отменена.</b>",
        "uz": "🔄 <b>Shablon sozlash bekor qilindi.</b>",
    },
    "tpl_current_default": {
        "en": "📋 <b>Your Current Format</b>\n\nYou are using <b>Alice’s Default Style</b>.",
        "ru": "📋 <b>Ваш текущий формат</b>\n\nИспользуется <b>стандартный стиль Alice</b>.",
        "uz": "📋 <b>Joriy formatingiz</b>\n\nSiz <b>Alice’ning standart uslubidan</b> foydalanyapsiz.",
    },
    "tpl_current": {
        "en": "📋 <b>Your Current Format:</b>\n\n<pre>{template}</pre>",
        "ru": "📋 <b>Ваш текущий формат:</b>\n\n<pre>{template}</pre>",
        "uz": "📋 <b>Joriy formatingiz:</b>\n\n<pre>{template}</pre>",
    },
    "tpl_reset": {
        "en": "🔄 <b>Template reset!</b>\n\nYou’re back to Alice’s default format.",
        "ru": "🔄 <b>Шаблон сброшен!</b>\n\nВы снова используете стандартный формат.",
        "uz": "🔄 <b>Shablon tiklandi!</b>\n\nSiz yana standart formatdasiz.",
    },

    # ---------------- Billing ----------------

    "plans_text": {
        "en": (
            "✨ <b>Alice Pro</b>\n\n"
            "✅ Unlimited Rate Confirmations (PDF, photo, screenshot)\n"
            "✅ Your own custom format\n"
            "✅ Reefer temperature\n"
            "✅ Load history, weekly earnings, CSV export\n\n"
            "⭐ <b>Telegram Stars:</b>\n"
            "30 days — <b>{s30} Stars</b>\n"
            "60 days — <b>{s60} Stars</b>\n"
            "90 days — <b>{s90} Stars</b>\n\n"
            "💳 <b>Card:</b>\n"
            "30 days — <b>$3</b>\n"
            "60 days — <b>$5</b>\n"
            "90 days — <b>$8</b>\n\n"
            "<code>5614682203258662</code>\n"
            "Ali Farhodov\n"
            "<i>After paying, send the receipt to @lazyalice_admin.</i>\n\n"
            "👥 Free Pro: /invite a driver, you both get {ref_days} days."
        ),
        "ru": (
            "✨ <b>Alice Pro</b>\n\n"
            "✅ Безлимит Rate Confirmation (PDF, фото, скриншот)\n"
            "✅ Ваш собственный формат\n"
            "✅ Температура рефа\n"
            "✅ История грузов, заработок за неделю, экспорт CSV\n\n"
            "⭐ <b>Telegram Stars:</b>\n"
            "30 дней — <b>{s30} Stars</b>\n"
            "60 дней — <b>{s60} Stars</b>\n"
            "90 дней — <b>{s90} Stars</b>\n\n"
            "💳 <b>Картой:</b>\n"
            "30 дней — <b>$3</b>\n"
            "60 дней — <b>$5</b>\n"
            "90 дней — <b>$8</b>\n\n"
            "<code>5614682203258662</code>\n"
            "Ali Farhodov\n"
            "<i>После оплаты отправьте чек @lazyalice_admin.</i>\n\n"
            "👥 Бесплатный Pro: /invite — пригласите водителя, вы оба "
            "получите {ref_days} дней."
        ),
        "uz": (
            "✨ <b>Alice Pro</b>\n\n"
            "✅ Cheksiz Rate Confirmation (PDF, rasm, skrinshot)\n"
            "✅ O‘zingizning shaxsiy formatingiz\n"
            "✅ Reefer harorati\n"
            "✅ Yuklar tarixi, haftalik daromad, CSV eksport\n\n"
            "⭐ <b>Telegram Stars:</b>\n"
            "30 kun — <b>{s30} Stars</b>\n"
            "60 kun — <b>{s60} Stars</b>\n"
            "90 kun — <b>{s90} Stars</b>\n\n"
            "💳 <b>Karta orqali:</b>\n"
            "30 kun — <b>$3</b>\n"
            "60 kun — <b>$5</b>\n"
            "90 kun — <b>$8</b>\n\n"
            "<code>5614682203258662</code>\n"
            "Ali Farhodov\n"
            "<i>To‘lovdan so‘ng chekni @lazyalice_admin ga yuboring.</i>\n\n"
            "👥 Bepul Pro: /invite orqali haydovchini taklif qiling, "
            "ikkalangiz {ref_days} kun olasiz."
        ),
    },
    "invoice_title": {
        "en": "Lazy Alice Pro Access",
        "ru": "Lazy Alice Pro",
        "uz": "Lazy Alice Pro",
    },
    "invoice_desc": {
        "en": "{days} days of unlimited Rate Confirmation processing.",
        "ru": "{days} дней безлимитной обработки Rate Confirmation.",
        "uz": "{days} kunlik cheksiz Rate Confirmation ishlash.",
    },
    "invoice_label": {
        "en": "Pro Plan — {days} days",
        "ru": "Pro — {days} дней",
        "uz": "Pro — {days} kun",
    },
    "btn_pay_stars": {
        "en": "✨ Pay with {stars} Stars",
        "ru": "✨ Оплатить {stars} Stars",
        "uz": "✨ {stars} Stars bilan to‘lash",
    },
    "btn_stars_plan": {
        "en": "⭐ {days} days — {stars} Stars",
        "ru": "⭐ {days} дней — {stars} Stars",
        "uz": "⭐ {days} kun — {stars} Stars",
    },
    "btn_send_receipt": {
        "en": "📩 Send Receipt to Admin",
        "ru": "📩 Отправить чек админу",
        "uz": "📩 Chekni adminga yuborish",
    },
    "pay_success": {
        "en": (
            "❤️ <b>Payment successful!</b>\n\n"
            "Your Pro subscription is now active.\n\n"
            "⭐ Paid: <b>{amount} Stars</b>\n"
            "📅 Valid until: <b>{expiry}</b>\n\n"
            "Send me a Rate Confirmation anytime."
        ),
        "ru": (
            "❤️ <b>Оплата прошла успешно!</b>\n\n"
            "Подписка Pro активна.\n\n"
            "⭐ Оплачено: <b>{amount} Stars</b>\n"
            "📅 Действует до: <b>{expiry}</b>\n\n"
            "Отправляйте Rate Confirmation в любое время."
        ),
        "uz": (
            "❤️ <b>To‘lov muvaffaqiyatli!</b>\n\n"
            "Pro obunangiz faollashdi.\n\n"
            "⭐ To‘landi: <b>{amount} Stars</b>\n"
            "📅 Amal qiladi: <b>{expiry}</b> gacha\n\n"
            "Istalgan vaqtda Rate Confirmation yuboring."
        ),
    },
    "pay_verify_problem": {
        "en": (
            "⚠️ <b>Payment verification problem</b>\n\n"
            "Your payment reached the bot, but the invoice information "
            "did not match the Pro plan.\n\nPlease contact @lazyalice_admin."
        ),
        "ru": (
            "⚠️ <b>Проблема с проверкой оплаты</b>\n\n"
            "Оплата получена, но данные счёта не совпали с тарифом Pro.\n\n"
            "Пожалуйста, напишите @lazyalice_admin."
        ),
        "uz": (
            "⚠️ <b>To‘lovni tekshirishda muammo</b>\n\n"
            "To‘lov botga yetib keldi, lekin hisob ma’lumotlari Pro "
            "tarifiga mos kelmadi.\n\n@lazyalice_admin ga yozing."
        ),
    },
    "pay_activation_failed": {
        "en": (
            "⚠️ <b>Your payment was successful, but automatic activation "
            "failed.</b>\n\nYour payment is recorded in the bot logs.\n"
            "Please contact @lazyalice_admin for activation."
        ),
        "ru": (
            "⚠️ <b>Оплата прошла, но автоматическая активация не "
            "удалась.</b>\n\nПлатёж записан в журнал бота.\n"
            "Напишите @lazyalice_admin для активации."
        ),
        "uz": (
            "⚠️ <b>To‘lov o‘tdi, lekin avtomatik faollashtirish "
            "ishlamadi.</b>\n\nTo‘lov bot jurnalida qayd etildi.\n"
            "Faollashtirish uchun @lazyalice_admin ga yozing."
        ),
    },
    "pay_manual_confirmed": {
        "en": (
            "❤️ <b>Payment confirmed!</b>\n\n"
            "Your Pro status is active for <b>{days} days</b>.\n"
            "Valid until: <b>{expiry}</b>\n\nEnjoy unlimited RCs!"
        ),
        "ru": (
            "❤️ <b>Оплата подтверждена!</b>\n\n"
            "Pro активен на <b>{days} дней</b>.\n"
            "Действует до: <b>{expiry}</b>\n\nПриятной работы!"
        ),
        "uz": (
            "❤️ <b>To‘lov tasdiqlandi!</b>\n\n"
            "Pro <b>{days} kunga</b> faollashdi.\n"
            "Amal qiladi: <b>{expiry}</b> gacha\n\nOmad!"
        ),
    },
    "status_header": {
        "en": "❤️ <b>Current Status</b>\n\n",
        "ru": "❤️ <b>Текущий статус</b>\n\n",
        "uz": "❤️ <b>Joriy holat</b>\n\n",
    },
    "status_none": {
        "en": "No account was found.\n\nUse /start first.",
        "ru": "Аккаунт не найден.\n\nСначала нажмите /start.",
        "uz": "Akkaunt topilmadi.\n\nAvval /start bosing.",
    },
    "status_pro": {
        "en": "✅ <b>Pro Active</b>\nValid until: <b>{expiry}</b>\nAccess: <b>Unlimited Rate Confirmations</b>",
        "ru": "✅ <b>Pro активен</b>\nДействует до: <b>{expiry}</b>\nДоступ: <b>безлимит RC</b>",
        "uz": "✅ <b>Pro faol</b>\nAmal qiladi: <b>{expiry}</b> gacha\nKirish: <b>cheksiz RC</b>",
    },
    "status_expired": {
        "en": "🚫 <b>Subscription Expired</b>\nUse /plans to renew your Pro access.",
        "ru": "🚫 <b>Подписка истекла</b>\nПродлить Pro: /plans",
        "uz": "🚫 <b>Obuna muddati tugadi</b>\nPro’ni uzaytirish: /plans",
    },
    "status_free": {
        "en": "🆓 <b>Free Account</b>\nFree trial: <b>{left} of {total}</b> RCs left.\n\nUnlimited: /plans  •  Free Pro: /invite",
        "ru": "🆓 <b>Бесплатный аккаунт</b>\nПробный период: осталось <b>{left} из {total}</b> RC.\n\nБезлимит: /plans  •  Бесплатный Pro: /invite",
        "uz": "🆓 <b>Bepul akkaunt</b>\nBepul sinov: <b>{total} tadan {left} ta</b> RC qoldi.\n\nCheksiz: /plans  •  Bepul Pro: /invite",
    },

    # ---------------- Processing ----------------

    "q_queued_pro": {
        "en": "👀 <b>Queued — Pro Access</b>",
        "ru": "👀 <b>В очереди — Pro</b>",
        "uz": "👀 <b>Navbatda — Pro</b>",
    },
    "q_queued_trial": {
        "en": "👀 <b>Queued — Free trial</b>",
        "ru": "👀 <b>В очереди — пробный период</b>",
        "uz": "👀 <b>Navbatda — bepul sinov</b>",
    },
    "q_position": {
        "en": "\n📥 <i>Queue position: {position}</i>",
        "ru": "\n📥 <i>Место в очереди: {position}</i>",
        "uz": "\n📥 <i>Navbatdagi o‘rni: {position}</i>",
    },
    "q_waiting_slot": {
        "en": "⏳ <b>Waiting for a processing slot...</b>",
        "ru": "⏳ <b>Жду свободного места для обработки...</b>",
        "uz": "⏳ <b>Bo‘sh navbat kutilmoqda...</b>",
    },
    "q_downloading": {
        "en": "📄 <b>Downloading file...</b>",
        "ru": "📄 <b>Скачиваю файл...</b>",
        "uz": "📄 <b>Fayl yuklanmoqda...</b>",
    },
    "q_extracting": {
        "en": "🔍 <b>Extracting PDF text...</b>",
        "ru": "🔍 <b>Извлекаю текст из PDF...</b>",
        "uz": "🔍 <b>PDF matni o‘qilmoqda...</b>",
    },
    "q_reading_photo": {
        "en": "🔍 <b>Reading the image...</b>",
        "ru": "🔍 <b>Читаю изображение...</b>",
        "uz": "🔍 <b>Rasm o‘qilmoqda...</b>",
    },
    "q_analyzing": {
        "en": "🧠 <b>Analyzing load information...</b>",
        "ru": "🧠 <b>Анализирую данные груза...</b>",
        "uz": "🧠 <b>Yuk ma’lumotlari tahlil qilinmoqda...</b>",
    },
    "q_sending": {
        "en": "📤 <b>Sending result...</b>",
        "ru": "📤 <b>Отправляю результат...</b>",
        "uz": "📤 <b>Natija yuborilmoqda...</b>",
    },
    "err_no_text": {
        "en": (
            "⚠️ <b>I couldn’t read any text in this file.</b>\n\n"
            "Try a clearer copy, or the original PDF from the broker. "
            "This attempt did not use your free trial."
        ),
        "ru": (
            "⚠️ <b>Не удалось прочитать текст в этом файле.</b>\n\n"
            "Попробуйте более чёткую копию или оригинальный PDF от "
            "брокера. Эта попытка не списана с пробного периода."
        ),
        "uz": (
            "⚠️ <b>Bu fayldan matnni o‘qiy olmadim.</b>\n\n"
            "Aniqroq nusxa yoki brokerdan kelgan asl PDF’ni yuboring. "
            "Bu urinish bepul sinovdan hisoblanmadi."
        ),
    },
    "err_photo_unreadable": {
        "en": (
            "⚠️ <b>The image is too blurry or small to read.</b>\n\n"
            "Tips: take the screenshot without zooming out, send it "
            "<b>as a file</b> (no compression), or send the PDF. "
            "This attempt did not use your free trial."
        ),
        "ru": (
            "⚠️ <b>Изображение слишком размытое или мелкое.</b>\n\n"
            "Совет: сделайте скриншот без уменьшения, отправьте его "
            "<b>как файл</b> (без сжатия) или пришлите PDF. Эта попытка "
            "не списана с пробного периода."
        ),
        "uz": (
            "⚠️ <b>Rasm juda xira yoki kichik.</b>\n\n"
            "Maslahat: skrinshotni kichraytirmasdan oling, uni "
            "<b>fayl sifatida</b> (siqmasdan) yuboring yoki PDF yuboring. "
            "Bu urinish bepul sinovdan hisoblanmadi."
        ),
    },
    "err_generic": {
        "en": (
            "⚠️ <b>Something went wrong while processing this RC.</b>\n\n"
            "Please try again in a minute. If it keeps happening, "
            "forward the file to @lazyalice_admin. This attempt did not "
            "use your free trial."
        ),
        "ru": (
            "⚠️ <b>Ошибка при обработке этого RC.</b>\n\n"
            "Попробуйте ещё раз через минуту. Если повторится, "
            "перешлите файл @lazyalice_admin. Эта попытка не списана "
            "с пробного периода."
        ),
        "uz": (
            "⚠️ <b>Bu RC’ni ishlashda xatolik yuz berdi.</b>\n\n"
            "Bir daqiqadan so‘ng qayta urinib ko‘ring. Takrorlansa, "
            "faylni @lazyalice_admin ga yuboring. Bu urinish bepul "
            "sinovdan hisoblanmadi."
        ),
    },
    "trial_over": {
        "en": (
            "🔒 <b>Your free trial is used up</b>\n\n"
            "You’ve used all {total} free Rate Confirmations. "
            "Hope Alice saved you some time!\n\n"
            "💎 Unlimited RCs: /plans\n"
            "👥 Free Pro: /invite a driver, you both get {ref_days} days."
        ),
        "ru": (
            "🔒 <b>Пробный период закончился</b>\n\n"
            "Вы использовали все {total} бесплатных RC. Надеюсь, Alice "
            "сэкономила вам время!\n\n"
            "💎 Безлимит: /plans\n"
            "👥 Бесплатный Pro: /invite — пригласите водителя, вы оба "
            "получите {ref_days} дней."
        ),
        "uz": (
            "🔒 <b>Bepul sinov tugadi</b>\n\n"
            "Siz {total} ta bepul RC’ning hammasini ishlatdingiz. Umid "
            "qilamanki, Alice vaqtingizni tejadi!\n\n"
            "💎 Cheksiz RC: /plans\n"
            "👥 Bepul Pro: /invite orqali haydovchini taklif qiling, "
            "ikkalangiz {ref_days} kun olasiz."
        ),
    },
    "album_limit": {
        "en": "💅 Maximum {limit} files can be sent at once. The rest were ignored.",
        "ru": "💅 За раз можно отправить не больше {limit} файлов. Остальные пропущены.",
        "uz": "💅 Bir martada ko‘pi bilan {limit} ta fayl yuborish mumkin. Qolganlari o‘tkazib yuborildi.",
    },
    "trial_used_note": {
        "en": "🎁 Free trial: <b>{used} of {total}</b> RCs used. Unlimited: /plans",
        "ru": "🎁 Пробный период: использовано <b>{used} из {total}</b> RC. Безлимит: /plans",
        "uz": "🎁 Bepul sinov: <b>{total} tadan {used} ta</b> RC ishlatildi. Cheksiz: /plans",
    },
    "trial_last_used": {
        "en": (
            "🎁 That was your <b>last free RC</b>.\n\n"
            "Keep going with Pro: /plans\n"
            "Or /invite a driver and you both get {ref_days} days free."
        ),
        "ru": (
            "🎁 Это был ваш <b>последний бесплатный RC</b>.\n\n"
            "Продолжить с Pro: /plans\n"
            "Или /invite — пригласите водителя, и вы оба получите "
            "{ref_days} дней бесплатно."
        ),
        "uz": (
            "🎁 Bu sizning <b>oxirgi bepul RC’ingiz</b> edi.\n\n"
            "Pro bilan davom eting: /plans\n"
            "Yoki /invite orqali haydovchini taklif qiling, ikkalangiz "
            "{ref_days} kun bepul olasiz."
        ),
    },
    "referral_reward_you": {
        "en": "🎉 <b>Invite bonus!</b> You got <b>{days} days of Pro</b>. Valid until <b>{expiry}</b>.",
        "ru": "🎉 <b>Бонус за приглашение!</b> Вы получили <b>{days} дней Pro</b>. Действует до <b>{expiry}</b>.",
        "uz": "🎉 <b>Taklif bonusi!</b> Siz <b>{days} kunlik Pro</b> oldingiz. Amal qiladi: <b>{expiry}</b> gacha.",
    },
    "referral_reward_referrer": {
        "en": (
            "🎉 <b>Your friend {name} just processed their first RC!</b>\n\n"
            "You got <b>{days} days of Pro</b>. Valid until <b>{expiry}</b>.\n"
            "Invite more drivers: /invite"
        ),
        "ru": (
            "🎉 <b>Ваш друг {name} обработал свой первый RC!</b>\n\n"
            "Вы получили <b>{days} дней Pro</b>. Действует до "
            "<b>{expiry}</b>.\nПригласить ещё: /invite"
        ),
        "uz": (
            "🎉 <b>Do‘stingiz {name} birinchi RC’ni ishlatdi!</b>\n\n"
            "Siz <b>{days} kunlik Pro</b> oldingiz. Amal qiladi: "
            "<b>{expiry}</b> gacha.\nYana taklif qilish: /invite"
        ),
    },

    # ---------------- /invite ----------------

    "invite_text": {
        "en": (
            "👥 <b>Invite drivers, get Pro for free</b>\n\n"
            "Share your link. When a new driver joins and processes "
            "their first RC, <b>you both get {days} days of Pro</b>.\n\n"
            "🔗 Your link:\n<code>{link}</code>\n\n"
            "📊 Joined with your link: <b>{invited}</b>\n"
            "🎁 Bonuses earned: <b>{rewarded}</b>"
        ),
        "ru": (
            "👥 <b>Приглашайте водителей — получайте Pro бесплатно</b>\n\n"
            "Поделитесь ссылкой. Когда новый водитель присоединится и "
            "обработает первый RC, <b>вы оба получите {days} дней Pro</b>.\n\n"
            "🔗 Ваша ссылка:\n<code>{link}</code>\n\n"
            "📊 Пришли по ссылке: <b>{invited}</b>\n"
            "🎁 Получено бонусов: <b>{rewarded}</b>"
        ),
        "uz": (
            "👥 <b>Haydovchilarni taklif qiling, Pro’ni bepul oling</b>\n\n"
            "Havolangizni ulashing. Yangi haydovchi qo‘shilib, birinchi "
            "RC’ni ishlatganda <b>ikkalangiz {days} kunlik Pro</b> olasiz.\n\n"
            "🔗 Havolangiz:\n<code>{link}</code>\n\n"
            "📊 Havola orqali qo‘shilganlar: <b>{invited}</b>\n"
            "🎁 Olingan bonuslar: <b>{rewarded}</b>"
        ),
    },
    "btn_share": {
        "en": "📤 Share link",
        "ru": "📤 Поделиться",
        "uz": "📤 Ulashish",
    },
    "share_text": {
        "en": "Lazy Alice turns Rate Confirmations into clean load messages in seconds. Try it free:",
        "ru": "Lazy Alice за секунды превращает Rate Confirmation в аккуратное сообщение о грузе. Попробуй бесплатно:",
        "uz": "Lazy Alice Rate Confirmation’ni soniyalarda toza yuk xabariga aylantiradi. Bepul sinab ko‘r:",
    },

    # ---------------- History / summary / export ----------------

    "history_empty": {
        "en": "📭 No loads yet. Send me a Rate Confirmation and it will show up here.",
        "ru": "📭 Грузов пока нет. Отправьте Rate Confirmation, и он появится здесь.",
        "uz": "📭 Hozircha yuklar yo‘q. Rate Confirmation yuboring, u shu yerda chiqadi.",
    },
    "history_header": {
        "en": "🗂 <b>Your last {count} loads</b>\n",
        "ru": "🗂 <b>Ваши последние {count} грузов</b>\n",
        "uz": "🗂 <b>Oxirgi {count} ta yukingiz</b>\n",
    },
    "history_footer": {
        "en": "\n📊 /week — weekly earnings  •  📥 /export — CSV file",
        "ru": "\n📊 /week — заработок за неделю  •  📥 /export — CSV файл",
        "uz": "\n📊 /week — haftalik daromad  •  📥 /export — CSV fayl",
    },
    "week_title_current": {
        "en": "📊 <b>This week</b> ({start} – {end})",
        "ru": "📊 <b>Эта неделя</b> ({start} – {end})",
        "uz": "📊 <b>Shu hafta</b> ({start} – {end})",
    },
    "week_title_last": {
        "en": "📊 <b>Your week</b> ({start} – {end})",
        "ru": "📊 <b>Ваша неделя</b> ({start} – {end})",
        "uz": "📊 <b>Haftangiz</b> ({start} – {end})",
    },
    "week_body": {
        "en": (
            "\n\n🚚 Loads: <b>{loads}</b>\n"
            "💵 Gross: <b>{gross}</b>\n"
            "🛣 Miles: <b>{miles}</b>\n"
            "📈 Average: <b>{rpm}</b>\n"
            "🏆 Best load: <b>{best}</b>"
        ),
        "ru": (
            "\n\n🚚 Грузов: <b>{loads}</b>\n"
            "💵 Сумма: <b>{gross}</b>\n"
            "🛣 Мили: <b>{miles}</b>\n"
            "📈 В среднем: <b>{rpm}</b>\n"
            "🏆 Лучший груз: <b>{best}</b>"
        ),
        "uz": (
            "\n\n🚚 Yuklar: <b>{loads}</b>\n"
            "💵 Jami: <b>{gross}</b>\n"
            "🛣 Mil: <b>{miles}</b>\n"
            "📈 O‘rtacha: <b>{rpm}</b>\n"
            "🏆 Eng yaxshi yuk: <b>{best}</b>"
        ),
    },
    "week_note": {
        "en": "\n\n<i>Based on RCs processed by Alice. Totals by UTC week (Mon–Sun).</i>",
        "ru": "\n\n<i>По RC, обработанным Alice. Неделя по UTC (пн–вс).</i>",
        "uz": "\n\n<i>Alice ishlagan RC’lar asosida. Hafta UTC bo‘yicha (du–ya).</i>",
    },
    "week_empty": {
        "en": "📊 No loads processed this week yet. Send me an RC and I’ll start counting.",
        "ru": "📊 На этой неделе грузов ещё не было. Отправьте RC, и я начну считать.",
        "uz": "📊 Bu hafta hali yuk ishlanmadi. RC yuboring, hisoblashni boshlayman.",
    },
    "weekly_auto_intro": {
        "en": "☀️ <b>Good morning!</b> Here’s how last week went:\n\n",
        "ru": "☀️ <b>Доброе утро!</b> Вот итоги прошлой недели:\n\n",
        "uz": "☀️ <b>Xayrli tong!</b> O‘tgan hafta natijalari:\n\n",
    },
    "weekly_auto_outro": {
        "en": "\n\n<i>Turn off: /settings</i>",
        "ru": "\n\n<i>Отключить: /settings</i>",
        "uz": "\n\n<i>O‘chirish: /settings</i>",
    },
    "export_empty": {
        "en": "📭 Nothing to export yet. Process a Rate Confirmation first.",
        "ru": "📭 Пока нечего экспортировать. Сначала обработайте Rate Confirmation.",
        "uz": "📭 Hozircha eksport qilinadigan narsa yo‘q. Avval Rate Confirmation ishlating.",
    },
    "export_caption": {
        "en": "📥 <b>{count} loads</b>. Opens in Excel, or Google Sheets → File → Import.",
        "ru": "📥 <b>{count} грузов</b>. Открывается в Excel или Google Sheets → Файл → Импорт.",
        "uz": "📥 <b>{count} ta yuk</b>. Excel’da yoki Google Sheets → Fayl → Import orqali ochiladi.",
    },
    "delete_history_confirm": {
        "en": "🗑 Delete your entire load history? This cannot be undone.",
        "ru": "🗑 Удалить всю историю грузов? Это действие нельзя отменить.",
        "uz": "🗑 Barcha yuklar tarixini o‘chirasizmi? Buni qaytarib bo‘lmaydi.",
    },
    "btn_delete_yes": {
        "en": "🗑 Yes, delete",
        "ru": "🗑 Да, удалить",
        "uz": "🗑 Ha, o‘chirish",
    },
    "btn_cancel": {
        "en": "❌ Cancel",
        "ru": "❌ Отмена",
        "uz": "❌ Bekor qilish",
    },
    "history_deleted": {
        "en": "✅ Load history deleted ({count} loads).",
        "ru": "✅ История грузов удалена ({count}).",
        "uz": "✅ Yuklar tarixi o‘chirildi ({count} ta).",
    },
    "cancelled": {
        "en": "👌 Cancelled.",
        "ru": "👌 Отменено.",
        "uz": "👌 Bekor qilindi.",
    },

    # ---------------- Reminders ----------------

    "remind_3d": {
        "en": (
            "⏰ <b>Your Pro ends in 3 days</b> ({expiry}).\n\n"
            "Renew now so your RCs don’t stop mid-week: /plans\n"
            "Remaining days are kept when you renew early."
        ),
        "ru": (
            "⏰ <b>Pro закончится через 3 дня</b> ({expiry}).\n\n"
            "Продлите сейчас, чтобы RC не остановились посреди недели: "
            "/plans\nОставшиеся дни сохраняются при раннем продлении."
        ),
        "uz": (
            "⏰ <b>Pro 3 kundan keyin tugaydi</b> ({expiry}).\n\n"
            "Hafta o‘rtasida RC’lar to‘xtab qolmasligi uchun hozir "
            "uzaytiring: /plans\nErta uzaytirsangiz, qolgan kunlar "
            "saqlanadi."
        ),
    },
    "remind_1d": {
        "en": "⏰ <b>Pro ends tomorrow</b> ({expiry}). Renew in one tap: /plans",
        "ru": "⏰ <b>Pro заканчивается завтра</b> ({expiry}). Продлить: /plans",
        "uz": "⏰ <b>Pro ertaga tugaydi</b> ({expiry}). Uzaytirish: /plans",
    },
    "winback": {
        "en": (
            "👋 <b>Miss me?</b>\n\n"
            "Your Pro ended a week ago. Brokers are still sending messy "
            "RCs and I’m still lazy-fast at fixing them.\n\n"
            "Come back: /plans  •  Or free Pro: /invite"
        ),
        "ru": (
            "👋 <b>Скучаете?</b>\n\n"
            "Ваш Pro закончился неделю назад. Брокеры всё так же "
            "присылают запутанные RC, а я всё так же быстро их "
            "разбираю.\n\nВернуться: /plans  •  Бесплатный Pro: /invite"
        ),
        "uz": (
            "👋 <b>Sog‘indingizmi?</b>\n\n"
            "Pro’ingiz bir hafta oldin tugadi. Brokerlar hali ham "
            "chalkash RC yuboryapti, men esa ularni hali ham tez "
            "tartibga solaman.\n\nQaytish: /plans  •  Bepul Pro: /invite"
        ),
    },

    # ---------------- /change (edit a load message) ----------------

    "change_usage": {
        "en": (
            "✏️ <b>Fix a load message</b>\n\n"
            "<b>Reply</b> to my load message with /change and what to fix:\n\n"
            "<code>/change rate 2800</code>\n"
            "<code>/change add TEMP 20C continuous</code>\n"
            "<code>/change PU1 time 11/29 15:00</code>\n"
            "<code>/change note: call 1 hour before</code>\n"
            "<code>/change undo</code>\n\n"
            "I update the same message. $/mile is recalculated automatically."
        ),
        "ru": (
            "✏️ <b>Исправить сообщение о грузе</b>\n\n"
            "<b>Ответьте</b> на моё сообщение о грузе командой /change и "
            "напишите, что исправить:\n\n"
            "<code>/change ставка 2800</code>\n"
            "<code>/change добавь TEMP 20C continuous</code>\n"
            "<code>/change PU1 время 11/29 15:00</code>\n"
            "<code>/change заметка: позвонить за час</code>\n"
            "<code>/change undo</code>\n\n"
            "Я обновлю это же сообщение. $/mile пересчитается автоматически."
        ),
        "uz": (
            "✏️ <b>Yuk xabarini tuzatish</b>\n\n"
            "Mening yuk xabarimga /change bilan <b>javob yozing</b> va nimani "
            "tuzatishni ayting:\n\n"
            "<code>/change narx 2800</code>\n"
            "<code>/change TEMP 20C continuous qo‘sh</code>\n"
            "<code>/change PU1 vaqti 11/29 15:00</code>\n"
            "<code>/change eslatma: 1 soat oldin qo‘ng‘iroq qilish</code>\n"
            "<code>/change undo</code>\n\n"
            "Men aynan shu xabarni yangilayman. $/mile avtomatik qayta hisoblanadi."
        ),
    },
    "change_hint": {
        "en": "To fix this load, reply to it with `/change` and what to change. Example: `/change rate 2800`",
        "ru": "Чтобы исправить этот груз, ответьте на него `/change` и напишите, что изменить. Пример: `/change ставка 2800`",
        "uz": "Bu yukni tuzatish uchun unga `/change` bilan javob yozing. Misol: `/change narx 2800`",
    },
    "change_not_found": {
        "en": "🙄 I can only fix load messages I sent in the last 7 days. Reply to the load message itself.",
        "ru": "🙄 Я могу исправлять только сообщения о грузе за последние 7 дней. Ответьте именно на сообщение с грузом.",
        "uz": "🙄 Men faqat oxirgi 7 kunda yuborgan yuk xabarlarimni tuzata olaman. Aynan yuk xabariga javob yozing.",
    },
    "change_not_owner": {
        "en": "🔒 Only the person who sent this RC can change it.",
        "ru": "🔒 Изменить может только тот, кто отправил этот RC.",
        "uz": "🔒 Buni faqat shu RC’ni yuborgan odam o‘zgartira oladi.",
    },
    "change_limit": {
        "en": "😮‍💨 This load was changed {limit} times already. Send the RC again for a fresh message.",
        "ru": "😮‍💨 Этот груз уже изменяли {limit} раз. Отправьте RC заново, чтобы получить новое сообщение.",
        "uz": "😮‍💨 Bu yuk allaqachon {limit} marta o‘zgartirildi. Yangi xabar uchun RC’ni qayta yuboring.",
    },
    "change_not_understood": {
        "en": (
            "🤔 I didn’t catch what to change, so the message stays as it is.\n\n"
            "Try: <code>/change rate 2800</code> or "
            "<code>/change DEL1 time 12/01 09:00</code>"
        ),
        "ru": (
            "🤔 Не поняла, что изменить, поэтому сообщение осталось без "
            "изменений.\n\nПопробуйте: <code>/change ставка 2800</code> или "
            "<code>/change DEL1 время 12/01 09:00</code>"
        ),
        "uz": (
            "🤔 Nimani o‘zgartirishni tushunmadim, xabar o‘zgarmadi.\n\n"
            "Masalan: <code>/change narx 2800</code> yoki "
            "<code>/change DEL1 vaqti 12/01 09:00</code>"
        ),
    },
    "change_failed": {
        "en": "⚠️ I couldn’t make that change. Your load message was not touched. Please try again in a minute.",
        "ru": "⚠️ Не получилось внести изменение. Сообщение о грузе не тронуто. Попробуйте через минуту.",
        "uz": "⚠️ O‘zgartirib bo‘lmadi. Yuk xabaringizga tegilmadi. Bir daqiqadan so‘ng qayta urinib ko‘ring.",
    },
    "change_too_long": {
        "en": "⚠️ With that change the message would be too long for Telegram, so I left it as it is.",
        "ru": "⚠️ С этим изменением сообщение стало бы слишком длинным для Telegram, поэтому я его не меняла.",
        "uz": "⚠️ Bu o‘zgarish bilan xabar Telegram uchun juda uzun bo‘lib qoladi, shuning uchun o‘zgartirmadim.",
    },
    "change_done": {
        "en": "✅ <b>Updated:</b>\n{changes}",
        "ru": "✅ <b>Обновлено:</b>\n{changes}",
        "uz": "✅ <b>Yangilandi:</b>\n{changes}",
    },
    "change_undone": {
        "en": "↩️ Done, the message is back to the previous version.",
        "ru": "↩️ Готово, сообщение вернулось к прошлой версии.",
        "uz": "↩️ Tayyor, xabar oldingi holatiga qaytdi.",
    },
    "change_nothing_to_undo": {
        "en": "Nothing to undo yet.",
        "ru": "Пока нечего отменять.",
        "uz": "Hozircha bekor qiladigan narsa yo‘q.",
    },
    "change_sent_new": {
        "en": "ℹ️ The old message can’t be edited anymore, so I sent the corrected one above.",
        "ru": "ℹ️ Старое сообщение уже нельзя изменить, поэтому я отправила исправленное выше.",
        "uz": "ℹ️ Eski xabarni endi tahrirlab bo‘lmaydi, shuning uchun tuzatilganini yuqorida yubordim.",
    },

    # ---------------- Alice chat errors ----------------

    "chat_offline": {
        "en": "🙄 My AI connection is offline right now. Try again later.",
        "ru": "🙄 Связь с ИИ сейчас недоступна. Попробуйте позже.",
        "uz": "🙄 Hozir AI bilan aloqa yo‘q. Keyinroq urinib ko‘ring.",
    },
    "chat_empty": {
        "en": "🥱 I blanked for a second. Say that again?",
        "ru": "🥱 Я на секунду зависла. Повторите?",
        "uz": "🥱 Bir soniya qotib qoldim. Qaytarib yozing-chi?",
    },
    "chat_busy": {
        "en": "😮‍💨 Too many people are talking to me at once. Give me a moment.",
        "ru": "😮‍💨 Со мной сейчас говорит слишком много людей. Минутку.",
        "uz": "😮‍💨 Hozir men bilan juda ko‘p odam gaplashyapti. Bir daqiqa.",
    },
    "chat_broken": {
        "en": "😵‍💫 Something’s off on my side. Try again in a bit.",
        "ru": "😵‍💫 У меня что-то сломалось. Попробуйте чуть позже.",
        "uz": "😵‍💫 Menda nimadir buzildi. Birozdan keyin urinib ko‘ring.",
    },
    "chat_timeout": {
        "en": "🥱 That took too long. Try again?",
        "ru": "🥱 Слишком долго. Попробуете ещё раз?",
        "uz": "🥱 Juda uzoq cho‘zildi. Yana urinib ko‘rasizmi?",
    },
}


# ============================================================
# Helpers
# ============================================================

def normalize_lang(code: Optional[str]) -> str:
    """
    Map a Telegram language_code (e.g. "ru", "uz", "en-US") to a
    supported interface language.
    """
    if not code:
        return DEFAULT_LANGUAGE

    short_code = str(code).lower().split("-")[0].split("_")[0]

    if short_code in SUPPORTED_LANGUAGES:
        return short_code

    # Many Uzbek and Central Asian users run Telegram in Russian.
    if short_code in ("kk", "ky", "tg", "be", "uk"):
        return "ru"

    return DEFAULT_LANGUAGE


def t(key: str, lang: Optional[str] = None, **kwargs) -> str:
    """
    Return a translated text. Falls back to English, then to the key.
    """
    lang = lang if lang in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE

    entry = TEXTS.get(key)

    if not entry:
        logger.warning("Missing translation key: %s", key)
        return key

    text = entry.get(lang) or entry.get(DEFAULT_LANGUAGE) or key

    if kwargs:
        try:
            return text.format(**kwargs)
        except (KeyError, IndexError, ValueError):
            logger.exception("Bad format arguments for key %s", key)
            return text

    return text


# In-memory cache: tg_id -> language. Language changes are rare.
_lang_cache: Dict[int, str] = {}


async def get_user_lang(
    tg_id: int,
    telegram_language_code: Optional[str] = None,
) -> str:
    """
    Language chosen by the user (/language), otherwise their Telegram
    app language. Never raises.
    """
    cached = _lang_cache.get(tg_id)

    if cached:
        return cached

    try:
        async with AsyncSessionLocal() as session:
            result = await session.execute(
                select(User.language).where(User.tg_id == tg_id)
            )
            stored = result.scalar_one_or_none()

    except Exception:
        # Do not cache on errors, so the next message tries again.
        logger.exception("Could not load language for user %s.", tg_id)
        return normalize_lang(telegram_language_code)

    lang = (
        stored
        if stored in SUPPORTED_LANGUAGES
        else normalize_lang(telegram_language_code)
    )

    # Safe to cache: the stored language only changes through
    # set_user_lang(), which updates this cache too.
    _lang_cache[tg_id] = lang

    return lang


async def set_user_lang(tg_id: int, lang: str) -> None:
    lang = lang if lang in SUPPORTED_LANGUAGES else DEFAULT_LANGUAGE

    async with AsyncSessionLocal() as session:
        await session.execute(
            update(User).where(User.tg_id == tg_id).values(language=lang)
        )
        await session.commit()

    _lang_cache[tg_id] = lang


async def lang_for(event) -> str:
    """
    Shortcut for a Message or CallbackQuery.
    """
    user = getattr(event, "from_user", None)

    if not user:
        return DEFAULT_LANGUAGE

    return await get_user_lang(user.id, user.language_code)
