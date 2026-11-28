import logging

from aiogram import F, Router, types
from aiogram.filters import Command
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import select, update

from database.connection import AsyncSessionLocal
from database.models import User
from services.accounts import ensure_user
from utils.i18n import LANGUAGE_NAMES, lang_for, t


router = Router()
logger = logging.getLogger("LazyAlice.Settings")


async def _settings_view(tg_id: int, lang: str):
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(User.weekly_summary_enabled).where(User.tg_id == tg_id)
        )
        weekly = result.scalar_one_or_none()

    # None (old rows) means enabled.
    weekly_enabled = weekly is not False

    text = t(
        "settings_text",
        lang,
        language=LANGUAGE_NAMES.get(lang, lang),
        weekly=t("on" if weekly_enabled else "off", lang),
    )

    builder = InlineKeyboardBuilder()
    builder.row(
        types.InlineKeyboardButton(
            text=t("btn_language", lang),
            callback_data="view_language",
        )
    )
    builder.row(
        types.InlineKeyboardButton(
            text=t("btn_weekly_toggle", lang),
            callback_data="toggle_weekly_summary",
        )
    )

    return text, builder.as_markup()


@router.message(Command("settings"))
async def show_settings(message: types.Message):
    """
    Show Alice's settings/control panel.

    Template creation, viewing, and reset commands are handled
    by the main template system in start.py/extractor.py.
    """
    if not message.from_user:
        return

    await ensure_user(message.from_user)

    lang = await lang_for(message)
    text, markup = await _settings_view(message.from_user.id, lang)

    await message.answer(
        text,
        reply_markup=markup,
        parse_mode="HTML",
    )


@router.callback_query(F.data == "toggle_weekly_summary")
async def toggle_weekly_summary(callback: types.CallbackQuery):
    tg_id = callback.from_user.id
    lang = await lang_for(callback)

    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(User.weekly_summary_enabled).where(User.tg_id == tg_id)
        )
        current = result.scalar_one_or_none()

        await session.execute(
            update(User)
            .where(User.tg_id == tg_id)
            .values(weekly_summary_enabled=(current is False))
        )
        await session.commit()

    text, markup = await _settings_view(tg_id, lang)

    if callback.message:
        try:
            await callback.message.edit_text(
                text,
                reply_markup=markup,
                parse_mode="HTML",
            )
        except Exception:
            pass

    await callback.answer()
