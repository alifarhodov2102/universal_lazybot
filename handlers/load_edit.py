"""
/change — fix a load message Alice already sent, in place.

Usage: reply to Alice's load message with
    /change rate 2800
    /change add TEMP 20C
    /change PU1 time 15:00
    /change undo

The old message is only edited after the new text has been built and
checked. If anything fails, the old message stays exactly as it was.
"""

import asyncio
import html
import logging
from typing import Dict, Tuple

from aiogram import Bot, Router, types
from aiogram.enums import ChatAction, ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command, CommandObject

from config import ADMIN_IDS
from services.load_editor import (
    MAX_EDITS_PER_MESSAGE,
    EditError,
    apply_patch,
    build_message_text,
    get_load_message,
    interpret_request,
    is_undo_request,
    record_previous,
    record_state,
    store_new_version,
)
from utils.i18n import lang_for, t


router = Router()
logger = logging.getLogger("LazyAlice.LoadEdit")

# One edit at a time per load message, so two quick /change commands
# can never overwrite each other.
_edit_locks: Dict[Tuple[int, int], asyncio.Lock] = {}


def _lock_for(chat_id: int, message_id: int) -> asyncio.Lock:
    if len(_edit_locks) > 5000:
        for key in [k for k, lock in _edit_locks.items() if not lock.locked()]:
            _edit_locks.pop(key, None)

    return _edit_locks.setdefault((chat_id, message_id), asyncio.Lock())


async def _edit_in_place(
    bot: Bot,
    chat_id: int,
    message_id: int,
    text: str,
) -> str:
    """
    Returns "edited", "unchanged" or "impossible".
    """
    try:
        await bot.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            text=text,
            parse_mode=ParseMode.HTML,
        )
        return "edited"

    except TelegramBadRequest as exc:
        error_text = str(exc).lower()

        if "message is not modified" in error_text:
            return "unchanged"

        logger.warning(
            "Could not edit load message %s in chat %s: %s",
            message_id,
            chat_id,
            exc,
        )
        return "impossible"


@router.message(Command("change", "edit"))
async def cmd_change(
    message: types.Message,
    bot: Bot,
    command: CommandObject = None,
):
    if not message.from_user:
        return

    lang = await lang_for(message)
    request = ((command.args if command else None) or "").strip()
    target = message.reply_to_message
    me = await bot.me()

    # --- Must be a reply to one of Alice's messages, with a request ---
    if (
        target is None
        or target.from_user is None
        or target.from_user.id != me.id
        or not request
    ):
        await message.reply(t("change_usage", lang), parse_mode=ParseMode.HTML)
        return

    chat_id = message.chat.id
    record = await get_load_message(chat_id, target.message_id)

    if record is None:
        await message.reply(t("change_not_found", lang), parse_mode=ParseMode.HTML)
        return

    user_id = message.from_user.id

    if record.tg_user_id != user_id and user_id not in ADMIN_IDS:
        await message.reply(t("change_not_owner", lang), parse_mode=ParseMode.HTML)
        return

    async with _lock_for(chat_id, target.message_id):
        # Re-read inside the lock: another edit may have just finished.
        record = await get_load_message(chat_id, target.message_id)

        if record is None:
            await message.reply(t("change_not_found", lang), parse_mode=ParseMode.HTML)
            return

        if int(record.edit_count or 0) >= MAX_EDITS_PER_MESSAGE:
            await message.reply(
                t("change_limit", lang, limit=MAX_EDITS_PER_MESSAGE),
                parse_mode=ParseMode.HTML,
            )
            return

        old_data, old_notes = record_state(record)
        undo = is_undo_request(request)

        try:
            # --- 1. Work out the new version (nothing is changed yet) ---
            if undo:
                previous = record_previous(record)

                if previous is None:
                    await message.reply(t("change_nothing_to_undo", lang))
                    return

                new_data, new_notes = previous
                changes = []

            else:
                await bot.send_chat_action(chat_id, ChatAction.TYPING)
                patch = await interpret_request(request, old_data, old_notes)
                new_data, new_notes, changes = apply_patch(old_data, old_notes, patch)

            # --- 2. Build and check the new text BEFORE touching anything ---
            new_text = build_message_text(new_data, record.template_text, new_notes)
            old_text = build_message_text(old_data, record.template_text, old_notes)

        except EditError as exc:
            key = {
                "not_understood": "change_not_understood",
                "too_long": "change_too_long",
            }.get(str(exc), "change_failed")

            await message.reply(t(key, lang), parse_mode=ParseMode.HTML)
            return

        except Exception:
            logger.exception("Unexpected /change error for user %s.", user_id)
            await message.reply(t("change_failed", lang), parse_mode=ParseMode.HTML)
            return

        # --- 3. Edit the old message in place ---
        result = await _edit_in_place(bot, chat_id, target.message_id, new_text)
        new_message_id = None

        if result == "unchanged":
            await message.reply(t("change_not_understood", lang), parse_mode=ParseMode.HTML)
            return

        if result == "impossible":
            # The old message was deleted or can no longer be edited:
            # send the corrected version as a new message instead.
            try:
                sent = await message.reply(new_text, parse_mode=ParseMode.HTML)
                new_message_id = sent.message_id
            except Exception:
                logger.exception("Could not send corrected copy for user %s.", user_id)
                await message.reply(t("change_failed", lang), parse_mode=ParseMode.HTML)
                return

        # --- 4. Save. If saving fails, put the old text back. ---
        try:
            await store_new_version(
                record.id,
                new_data,
                new_notes,
                old_data,
                old_notes,
                new_message_id=new_message_id,
            )

        except Exception:
            logger.exception("Could not save /change for user %s.", user_id)

            if result == "edited":
                await _edit_in_place(bot, chat_id, target.message_id, old_text)

            await message.reply(t("change_failed", lang), parse_mode=ParseMode.HTML)
            return

    # --- 5. Tell the user exactly what changed ---
    if undo:
        confirmation = t("change_undone", lang)
    else:
        confirmation = t(
            "change_done",
            lang,
            changes="\n".join(
                f"• {html.escape(line, quote=False)}" for line in changes
            ),
        )

    if new_message_id is not None:
        confirmation = t("change_sent_new", lang) + "\n\n" + confirmation

    await message.reply(confirmation, parse_mode=ParseMode.HTML)


async def is_load_message(chat_id: int, message_id: int) -> bool:
    """
    Used by the chat handler: a plain reply to a load message gets a
    /change hint instead of an AI chat answer.
    """
    try:
        return await get_load_message(chat_id, message_id) is not None
    except Exception:
        return False
