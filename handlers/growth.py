"""
Growth and retention features:

/invite          referral link (both get Pro days after first RC)
/history         last 10 processed loads
/week            this week's loads, gross, miles, $/mile
/export          all loads as a CSV file (Excel / Google Sheets)
/delete_history  remove stored load summaries
/language        choose interface language

Plus the background scheduler for renewal reminders, the win-back
message, the Monday weekly summary and the daily cleanup of old data.
"""

import asyncio
import csv
import html
import io
import logging
from datetime import datetime, timedelta

from aiogram import Bot, F, Router, types
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.types import BotCommand, BotCommandScopeDefault, BufferedInputFile
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import delete, func, or_, select
from urllib.parse import quote

from config import REFERRAL_BONUS_DAYS, WEEKLY_SUMMARY_HOUR_UTC
from database.connection import AsyncSessionLocal
from database.models import LoadMessage, LoadRecord, User, UserActivity
from services.load_editor import LOAD_EDIT_KEEP_DAYS
from services.accounts import (
    fmt_date,
    get_loads,
    money,
    normalize_dt,
    route_label,
    summarize_week,
    week_bounds,
)
from utils.i18n import (
    LANGUAGE_NAMES,
    SUPPORTED_LANGUAGES,
    get_user_lang,
    lang_for,
    set_user_lang,
    t,
)


router = Router()
logger = logging.getLogger("LazyAlice.Growth")


# ============================================================
# /invite
# ============================================================

async def _invite_message(bot: Bot, tg_id: int, lang: str):
    me = await bot.me()
    link = f"https://t.me/{me.username}?start=ref_{tg_id}"

    async with AsyncSessionLocal() as session:
        invited = await session.execute(
            select(func.count(User.id)).where(User.referred_by == tg_id)
        )
        rewarded = await session.execute(
            select(func.count(User.id)).where(
                User.referred_by == tg_id,
                User.referral_rewarded.is_(True),
            )
        )

    text = t(
        "invite_text",
        lang,
        days=REFERRAL_BONUS_DAYS,
        link=link,
        invited=invited.scalar() or 0,
        rewarded=rewarded.scalar() or 0,
    )

    share_url = (
        "https://t.me/share/url?url="
        + quote(link, safe="")
        + "&text="
        + quote(t("share_text", lang), safe="")
    )

    builder = InlineKeyboardBuilder()
    builder.row(
        types.InlineKeyboardButton(
            text=t("btn_share", lang),
            url=share_url,
        )
    )

    return text, builder.as_markup()


@router.message(Command("invite", "referral", "ref"))
async def cmd_invite(message: types.Message, bot: Bot):
    if not message.from_user:
        return

    lang = await lang_for(message)
    text, markup = await _invite_message(bot, message.from_user.id, lang)

    await message.answer(
        text,
        reply_markup=markup,
        parse_mode=ParseMode.HTML,
        disable_web_page_preview=True,
    )


@router.callback_query(F.data == "view_invite")
async def callback_invite(callback: types.CallbackQuery, bot: Bot):
    if callback.message:
        lang = await lang_for(callback)
        text, markup = await _invite_message(bot, callback.from_user.id, lang)

        await callback.message.answer(
            text,
            reply_markup=markup,
            parse_mode=ParseMode.HTML,
            disable_web_page_preview=True,
        )

    await callback.answer()


# ============================================================
# /history
# ============================================================

def _history_line(index: int, load: LoadRecord) -> str:
    when = load.created_at.strftime("%d.%m")
    broker = html.escape(load.broker or "N/A", quote=False)
    load_number = html.escape(load.load_number or "N/A", quote=False)
    route = html.escape(route_label(load), quote=False)

    parts = [money(load.rate)]

    if load.total_miles:
        parts.append(f"{load.total_miles:,.0f} mi")

    if load.rate and load.total_miles:
        parts.append(f"${load.rate / load.total_miles:,.2f}/mi")

    return (
        f"\n<b>{index}. {broker}</b> · <code>{load_number}</code> · {when}\n"
        f"   {route}\n"
        f"   {' · '.join(parts)}"
    )


@router.message(Command("history", "loads"))
async def cmd_history(message: types.Message):
    if not message.from_user:
        return

    lang = await lang_for(message)
    loads = await get_loads(message.from_user.id, limit=10)

    if not loads:
        await message.answer(t("history_empty", lang))
        return

    text = t("history_header", lang, count=len(loads))

    for index, load in enumerate(loads, start=1):
        text += _history_line(index, load)

    text += "\n" + t("history_footer", lang)

    await message.answer(text, parse_mode=ParseMode.HTML)


# ============================================================
# /week and the Monday summary
# ============================================================

def _week_text(loads, lang: str, start: datetime, end: datetime, title_key: str) -> str:
    totals = summarize_week(loads)

    return (
        t(
            title_key,
            lang,
            start=start.strftime("%d.%m"),
            end=(end - timedelta(days=1)).strftime("%d.%m"),
        )
        + t("week_body", lang, **totals)
        + t("week_note", lang)
    )


@router.message(Command("week", "summary"))
async def cmd_week(message: types.Message):
    if not message.from_user:
        return

    lang = await lang_for(message)
    start, end = week_bounds()
    loads = await get_loads(message.from_user.id, start=start, end=end)

    if not loads:
        await message.answer(t("week_empty", lang))
        return

    await message.answer(
        _week_text(loads, lang, start, end, "week_title_current"),
        parse_mode=ParseMode.HTML,
    )


# ============================================================
# /export (CSV)
# ============================================================

CSV_HEADER = [
    "Processed (UTC)",
    "Broker",
    "Load #",
    "Pickup",
    "Pickup time",
    "Delivery",
    "Delivery time",
    "Stops",
    "Miles",
    "Rate ($)",
    "Rate per mile ($)",
    "Weight",
    "Source",
]


def build_loads_csv(loads) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(CSV_HEADER)

    # Oldest first reads better in a spreadsheet.
    for load in sorted(loads, key=lambda l: l.created_at):
        rpm = (
            round(load.rate / load.total_miles, 2)
            if load.rate and load.total_miles
            else ""
        )

        writer.writerow(
            [
                load.created_at.strftime("%Y-%m-%d %H:%M"),
                load.broker or "",
                load.load_number or "",
                load.pickup_location or "",
                load.pickup_time or "",
                load.delivery_location or "",
                load.delivery_time or "",
                load.stops_count or "",
                load.total_miles if load.total_miles else "",
                load.rate if load.rate else "",
                rpm,
                load.weight or "",
                load.source or "",
            ]
        )

    # UTF-8 with BOM so Excel opens it correctly.
    return buffer.getvalue().encode("utf-8-sig")


@router.message(Command("export"))
async def cmd_export(message: types.Message):
    if not message.from_user:
        return

    lang = await lang_for(message)
    loads = await get_loads(message.from_user.id)

    if not loads:
        await message.answer(t("export_empty", lang))
        return

    file_name = f"lazy_alice_loads_{datetime.utcnow():%Y-%m-%d}.csv"

    await message.answer_document(
        BufferedInputFile(build_loads_csv(loads), filename=file_name),
        caption=t("export_caption", lang, count=len(loads)),
        parse_mode=ParseMode.HTML,
    )


# ============================================================
# /delete_history
# ============================================================

@router.message(Command("delete_history"))
async def cmd_delete_history(message: types.Message):
    lang = await lang_for(message)

    builder = InlineKeyboardBuilder()
    builder.row(
        types.InlineKeyboardButton(
            text=t("btn_delete_yes", lang),
            callback_data="history_delete_yes",
        ),
        types.InlineKeyboardButton(
            text=t("btn_cancel", lang),
            callback_data="history_delete_no",
        ),
    )

    await message.answer(
        t("delete_history_confirm", lang),
        reply_markup=builder.as_markup(),
    )


@router.callback_query(F.data.in_({"history_delete_yes", "history_delete_no"}))
async def callback_delete_history(callback: types.CallbackQuery):
    lang = await lang_for(callback)

    if callback.data == "history_delete_yes":
        async with AsyncSessionLocal() as session:
            result = await session.execute(
                delete(LoadRecord).where(
                    LoadRecord.tg_user_id == callback.from_user.id
                )
            )
            await session.commit()

        text = t("history_deleted", lang, count=result.rowcount or 0)
    else:
        text = t("cancelled", lang)

    if callback.message:
        try:
            await callback.message.edit_text(text)
        except Exception:
            await callback.message.answer(text)

    await callback.answer()


# ============================================================
# Language
# ============================================================

def _language_keyboard():
    builder = InlineKeyboardBuilder()

    for code in SUPPORTED_LANGUAGES:
        builder.button(text=LANGUAGE_NAMES[code], callback_data=f"setlang_{code}")

    builder.adjust(3)
    return builder.as_markup()


@router.message(Command("language", "lang", "til", "yazyk"))
async def cmd_language(message: types.Message):
    lang = await lang_for(message)

    await message.answer(
        t("lang_choose", lang),
        reply_markup=_language_keyboard(),
    )


@router.callback_query(F.data == "view_language")
async def callback_view_language(callback: types.CallbackQuery):
    if callback.message:
        await callback.message.answer(
            t("lang_choose", await lang_for(callback)),
            reply_markup=_language_keyboard(),
        )

    await callback.answer()


@router.callback_query(F.data.startswith("setlang_"))
async def callback_set_language(callback: types.CallbackQuery):
    code = callback.data.split("_", 1)[1]

    if code not in SUPPORTED_LANGUAGES:
        await callback.answer()
        return

    try:
        await set_user_lang(callback.from_user.id, code)
    except Exception:
        logger.exception("Could not save language for %s.", callback.from_user.id)

    if callback.message:
        try:
            await callback.message.edit_text(t("lang_set", code))
        except Exception:
            await callback.message.answer(t("lang_set", code))

    await callback.answer()


# ============================================================
# Bot command menu (shown in Telegram's "Menu" button)
# ============================================================

COMMAND_MENU = {
    "en": [
        ("start", "Start / main menu"),
        ("history", "My last loads"),
        ("change", "Fix a load: reply with /change"),
        ("week", "This week's earnings"),
        ("export", "Export loads to CSV"),
        ("invite", "Invite a driver, get free Pro"),
        ("plans", "Pro plans"),
        ("status", "Subscription status"),
        ("set_template", "Teach Alice your format"),
        ("settings", "Language & settings"),
        ("help", "Help"),
    ],
    "ru": [
        ("start", "Старт / главное меню"),
        ("history", "Мои последние грузы"),
        ("change", "Исправить груз: ответьте /change"),
        ("week", "Заработок за неделю"),
        ("export", "Экспорт грузов в CSV"),
        ("invite", "Пригласить водителя, получить Pro"),
        ("plans", "Тарифы Pro"),
        ("status", "Статус подписки"),
        ("set_template", "Научить Alice своему формату"),
        ("settings", "Язык и настройки"),
        ("help", "Помощь"),
    ],
    "uz": [
        ("start", "Boshlash / asosiy menyu"),
        ("history", "Oxirgi yuklarim"),
        ("change", "Yukni tuzatish: javobda /change"),
        ("week", "Haftalik daromad"),
        ("export", "Yuklarni CSV’ga eksport"),
        ("invite", "Haydovchini taklif qilib, Pro olish"),
        ("plans", "Pro tariflar"),
        ("status", "Obuna holati"),
        ("set_template", "Alice’ga formatimni o‘rgatish"),
        ("settings", "Til va sozlamalar"),
        ("help", "Yordam"),
    ],
}


async def setup_bot_commands(bot: Bot) -> None:
    try:
        for code, commands in COMMAND_MENU.items():
            await bot.set_my_commands(
                [BotCommand(command=c, description=d) for c, d in commands],
                scope=BotCommandScopeDefault(),
                language_code=None if code == "en" else code,
            )

        logger.info("Bot command menu updated (en/ru/uz).")

    except Exception:
        logger.exception("Could not set bot command menu.")


# ============================================================
# Background scheduler: reminders, win-back, weekly summary
# ============================================================

SCHEDULER_INTERVAL_SECONDS = 1800  # every 30 minutes

# Automatic cleanup: load history is kept for 12 months, daily-activity
# rows (used only for admin DAU/WAU stats) for 90 days.
LOAD_HISTORY_KEEP_DAYS = 365
ACTIVITY_KEEP_DAYS = 90
SEND_PAUSE_SECONDS = 0.05  # ~20 messages/second, below Telegram limits


async def _send_quietly(bot: Bot, tg_id: int, text: str) -> bool:
    """
    Send one scheduled message. Returns False if the user blocked the
    bot or the message could not be delivered.
    """
    for _ in range(3):
        try:
            await bot.send_message(tg_id, text, parse_mode=ParseMode.HTML)
            await asyncio.sleep(SEND_PAUSE_SECONDS)
            return True

        except TelegramRetryAfter as exc:
            await asyncio.sleep(int(exc.retry_after) + 1)

        except TelegramForbiddenError:
            return False

        except Exception as exc:
            logger.warning("Scheduled message to %s failed: %s", tg_id, exc)
            return False

    return False


async def send_expiry_reminders(bot: Bot) -> None:
    now = datetime.utcnow()

    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(User).where(
                User.expiry_date.is_not(None),
                User.expiry_date > now - timedelta(days=30),
                User.expiry_date < now + timedelta(days=3, hours=1),
            )
        )
        users = list(result.scalars().all())

    for user in users:
        expiry = normalize_dt(user.expiry_date)

        if expiry is None:
            continue

        time_left = expiry - now
        lang = await get_user_lang(user.tg_id)
        field = None
        text = None

        if timedelta(0) < time_left <= timedelta(days=1):
            if normalize_dt(user.reminder_1d_sent_for) != expiry:
                field = "reminder_1d_sent_for"
                text = t("remind_1d", lang, expiry=fmt_date(expiry))

        elif timedelta(days=1) < time_left <= timedelta(days=3):
            if normalize_dt(user.reminder_3d_sent_for) != expiry:
                field = "reminder_3d_sent_for"
                text = t("remind_3d", lang, expiry=fmt_date(expiry))

        elif timedelta(days=-14) <= time_left <= timedelta(days=-7):
            if normalize_dt(user.winback_sent_for) != expiry:
                field = "winback_sent_for"
                text = t("winback", lang)

        if not field:
            continue

        await _send_quietly(bot, user.tg_id, text)

        # Mark as sent even if delivery failed (e.g. the user blocked
        # the bot), so nobody is ever messaged twice for the same date.
        async with AsyncSessionLocal() as session:
            db_user = await session.get(User, user.id)

            if db_user is not None:
                setattr(db_user, field, expiry)
                await session.commit()


async def send_weekly_summaries(bot: Bot) -> None:
    now = datetime.utcnow()

    if now.weekday() != 0 or now.hour < WEEKLY_SUMMARY_HOUR_UTC:
        return

    start, end = week_bounds(now, previous=True)
    today = now.date()

    async with AsyncSessionLocal() as session:
        active_ids = await session.execute(
            select(LoadRecord.tg_user_id)
            .where(
                LoadRecord.created_at >= start,
                LoadRecord.created_at < end,
            )
            .distinct()
        )
        user_ids = [row for row in active_ids.scalars().all()]

        if not user_ids:
            return

        result = await session.execute(
            select(User).where(
                User.tg_id.in_(user_ids),
                or_(
                    User.weekly_summary_enabled.is_(None),
                    User.weekly_summary_enabled.is_(True),
                ),
                or_(
                    User.last_summary_sent.is_(None),
                    User.last_summary_sent < today,
                ),
            )
        )
        users = list(result.scalars().all())

    for user in users:
        loads = await get_loads(user.tg_id, start=start, end=end)

        if not loads:
            continue

        lang = await get_user_lang(user.tg_id)
        text = (
            t("weekly_auto_intro", lang)
            + _week_text(loads, lang, start, end, "week_title_last")
            + t("weekly_auto_outro", lang)
        )

        await _send_quietly(bot, user.tg_id, text)

        async with AsyncSessionLocal() as session:
            db_user = await session.get(User, user.id)

            if db_user is not None:
                db_user.last_summary_sent = today
                await session.commit()


async def cleanup_old_records() -> None:
    """
    Delete load history older than 12 months and activity rows older
    than 90 days, so the database does not grow forever.
    """
    now = datetime.utcnow()

    async with AsyncSessionLocal() as session:
        loads = await session.execute(
            delete(LoadRecord).where(
                LoadRecord.created_at
                < now - timedelta(days=LOAD_HISTORY_KEEP_DAYS)
            )
        )
        activity = await session.execute(
            delete(UserActivity).where(
                UserActivity.day
                < (now - timedelta(days=ACTIVITY_KEEP_DAYS)).date()
            )
        )
        # Load messages can be fixed with /change for 7 days.
        await session.execute(
            delete(LoadMessage).where(
                LoadMessage.created_at
                < now - timedelta(days=LOAD_EDIT_KEEP_DAYS)
            )
        )
        await session.commit()

    if loads.rowcount or activity.rowcount:
        logger.info(
            "Cleanup removed %s old load record(s) and %s activity row(s).",
            loads.rowcount or 0,
            activity.rowcount or 0,
        )


async def growth_scheduler_loop(bot: Bot) -> None:
    logger.info("Growth scheduler started (reminders + weekly summary).")

    # Give the bot a moment to finish starting up.
    await asyncio.sleep(60)

    last_cleanup_day = None

    while True:
        # Cleanup once a day.
        today = datetime.utcnow().date()

        if last_cleanup_day != today:
            try:
                await cleanup_old_records()
                last_cleanup_day = today
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Old-record cleanup failed.")

        try:
            await send_expiry_reminders(bot)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Expiry reminder run failed.")

        try:
            await send_weekly_summaries(bot)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Weekly summary run failed.")

        await asyncio.sleep(SCHEDULER_INTERVAL_SECONDS)
