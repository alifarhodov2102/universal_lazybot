import os
import tempfile
import asyncio
import logging
from datetime import datetime
from typing import Dict, Any, Callable, Awaitable, List, Optional, Set

from aiogram import Router, types, F, Bot
from aiogram.enums import ChatType, ParseMode
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from sqlalchemy import select

from config import (
    ADMIN_IDS,
    FREE_TRIAL_RCS,
    MAX_CONCURRENT_JOBS,
    REFERRAL_BONUS_DAYS,
)
from database.connection import AsyncSessionLocal
from database.models import User
from services.accounts import (
    consume_free_rc,
    ensure_user,
    get_access,
    record_load,
    reward_referral_if_due,
)
from services.pdf_engine import (
    extract_images_text_async,
    extract_text_async,
)
from services.extractor import smart_extract
from services.load_editor import save_load_message
from services.renderer import render_result
from utils.i18n import lang_for, t


logger = logging.getLogger("LazyAlice.Processor")
router = Router()


# ============================================================
# In-memory queues
# ============================================================

# Each user gets a separate queue.
# This keeps multiple PDFs from the same user in the correct order.
user_queues: Dict[int, asyncio.Queue] = {}

# One worker task per user.
user_workers: Dict[int, asyncio.Task] = {}

# Tracks how many files arrived in one Telegram media group.
media_group_tracker: Dict[str, int] = {}

# Prevents creating several cleanup tasks for the same media group.
media_group_cleanup_tasks: Dict[str, asyncio.Task] = {}

MEDIA_GROUP_LIMIT = 5


# ============================================================
# Concurrency controls
# ============================================================

# Several different users can now process PDFs simultaneously.
#
# Example:
# MAX_CONCURRENT_JOBS=3
#
# User A: PDF processing
# User B: PDF processing
# User C: PDF processing
# User D: waits until one processing slot becomes available
GLOBAL_JOB_SEM = asyncio.Semaphore(MAX_CONCURRENT_JOBS)

# Telegram messages are still sent sequentially to reduce flood-limit errors.
TG_SEND_SEM = asyncio.Semaphore(1)


# ============================================================
# Telegram safe calls
# ============================================================

async def tg_call_with_retry(
    factory: Callable[[], Awaitable[Any]],
    *,
    max_retries: int = 6,
) -> Any:
    """
    Execute a Telegram API request with retry handling.

    TelegramRetryAfter is respected using Telegram's retry_after value.
    Other temporary errors are retried with a short delay.
    """
    last_exc: Optional[Exception] = None

    for attempt in range(max_retries):
        try:
            async with TG_SEND_SEM:
                return await factory()

        except TelegramRetryAfter as exc:
            last_exc = exc

            retry_after = int(
                getattr(exc, "retry_after", 1)
            )

            logger.warning(
                "Telegram flood limit. Waiting %s seconds.",
                retry_after,
            )

            await asyncio.sleep(retry_after + 1)

        except Exception as exc:
            last_exc = exc

            logger.warning(
                "Telegram request failed on attempt %s/%s: %s",
                attempt + 1,
                max_retries,
                exc,
            )

            await asyncio.sleep(1)

    if last_exc:
        raise last_exc

    return await factory()


async def safe_send(bot: Bot, **kwargs):
    return await tg_call_with_retry(
        lambda: bot.send_message(**kwargs)
    )


async def safe_edit(
    bot: Bot,
    chat_id: int,
    message_id: int,
    text: str,
):
    async def _call():
        return await bot.edit_message_text(
            chat_id=chat_id,
            message_id=message_id,
            text=text,
            parse_mode=ParseMode.HTML,
        )

    try:
        return await tg_call_with_retry(_call)

    except TelegramBadRequest as exc:
        error_text = str(exc).lower()

        if "message is not modified" in error_text:
            return None

        logger.warning(
            "Could not edit Telegram message %s: %s",
            message_id,
            exc,
        )

        return None

    except Exception as exc:
        logger.warning(
            "Could not edit Telegram message %s: %s",
            message_id,
            exc,
        )

        return None


async def safe_delete(
    bot: Bot,
    chat_id: int,
    message_id: int,
):
    try:
        return await tg_call_with_retry(
            lambda: bot.delete_message(
                chat_id=chat_id,
                message_id=message_id,
            )
        )

    except Exception:
        return None


# ============================================================
# Subscription access
# ============================================================

async def check_is_paid_user(uid: int) -> bool:
    """
    Allow access only to administrators or users with an active
    Pro subscription.
    """
    # Administrators should not depend on having a database record.
    if uid in ADMIN_IDS:
        return True

    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(User).where(User.tg_id == uid)
        )

        user = result.scalar_one_or_none()

        if not user:
            return False

        if not user.is_pro or not user.expiry_date:
            return False

        expiry = user.expiry_date

        # Database drivers may return timezone-aware datetimes.
        # The current project stores subscription times as naive UTC.
        if getattr(expiry, "tzinfo", None):
            expiry = expiry.replace(tzinfo=None)

        return expiry > datetime.utcnow()


# ============================================================
# Free trial reservations
# ============================================================

# Free RCs that are queued but not processed yet. This stops a user
# with 1 free RC left from queueing 5 files at once.
pending_trial_reservations: Dict[int, int] = {}

# Media groups where the "trial is over" notice was already sent,
# so an album of 5 files produces only one notice.
trial_notice_sent_groups: Set[str] = set()


def _release_trial_reservation(uid: int) -> None:
    remaining = pending_trial_reservations.get(uid, 0) - 1

    if remaining > 0:
        pending_trial_reservations[uid] = remaining
    else:
        pending_trial_reservations.pop(uid, None)


async def _reserve_access(
    message: types.Message,
    lang: str,
) -> Optional[bool]:
    """
    Decide whether this file may be processed.

    Returns:
        False -> Pro / admin (unlimited)
        True  -> allowed as a free-trial RC (one slot reserved)
        None  -> not allowed (the user was already told why)
    """
    uid = message.from_user.id

    access, used = await get_access(uid)

    if access == "pro":
        return False

    if access == "trial":
        reserved = pending_trial_reservations.get(uid, 0)

        if used + reserved < FREE_TRIAL_RCS:
            pending_trial_reservations[uid] = reserved + 1
            await ensure_user(message.from_user)
            return True

    media_group_id = message.media_group_id

    if media_group_id:
        if media_group_id in trial_notice_sent_groups:
            return None

        trial_notice_sent_groups.add(media_group_id)
        asyncio.get_running_loop().call_later(
            300,
            trial_notice_sent_groups.discard,
            media_group_id,
        )

    await message.answer(
        t(
            "trial_over",
            lang,
            total=FREE_TRIAL_RCS,
            ref_days=REFERRAL_BONUS_DAYS,
        ),
        parse_mode=ParseMode.HTML,
    )

    return None


# ============================================================
# Errors shown to users
# ============================================================

class UnreadableFileError(Exception):
    """The PDF or image contained no readable text."""


class UnreadableImageError(Exception):
    """OCR produced too little text from a photo/screenshot."""


# Screenshots with less OCR text than this are almost certainly not
# a readable Rate Confirmation.
MIN_IMAGE_TEXT_LENGTH = 60


# ============================================================
# User queue worker
# ============================================================

async def _download_to_temp(
    bot: Bot,
    file_id: str,
    suffix: str,
) -> str:
    telegram_file = await bot.get_file(file_id)

    downloaded_file = await bot.download_file(
        telegram_file.file_path
    )

    with tempfile.NamedTemporaryFile(
        delete=False,
        suffix=suffix,
    ) as tmp:
        tmp.write(downloaded_file.read())
        return tmp.name


async def _after_success(
    bot: Bot,
    uid: int,
    item: Dict[str, Any],
    data: Dict[str, Any],
) -> None:
    """
    History, free-trial counting and referral bonus. Runs only after the
    result was delivered and never affects that result.
    """
    chat_id = item["chat_id"]
    lang = item.get("lang", "en")

    await record_load(
        uid,
        data,
        "photo" if item.get("kind") == "photo" else "pdf",
    )

    if item.get("result_message_id"):
        await save_load_message(
            chat_id,
            item["result_message_id"],
            uid,
            data,
            item.get("template_used"),
        )

    if item.get("is_trial") and not await check_is_paid_user(uid):
        try:
            used = await consume_free_rc(uid)

            if used >= FREE_TRIAL_RCS:
                note = t(
                    "trial_last_used",
                    lang,
                    ref_days=REFERRAL_BONUS_DAYS,
                )
            else:
                note = t(
                    "trial_used_note",
                    lang,
                    used=used,
                    total=FREE_TRIAL_RCS,
                )

            await safe_send(
                bot,
                chat_id=chat_id,
                text=note,
                parse_mode=ParseMode.HTML,
            )

        except Exception:
            logger.exception(
                "Could not count free RC for user %s.",
                uid,
            )

    await reward_referral_if_due(
        bot,
        uid,
        item.get("display_name", ""),
    )


async def process_user_queue(
    uid: int,
    bot: Bot,
):
    """
    Process one user's files sequentially.

    Different users may run simultaneously through GLOBAL_JOB_SEM.
    """
    queue = user_queues.get(uid)

    if queue is None:
        return

    logger.info("Worker started for user %s", uid)

    try:
        while True:
            try:
                item = await asyncio.wait_for(
                    queue.get(),
                    timeout=10,
                )

            except asyncio.TimeoutError:
                if queue.empty():
                    break

                continue

            chat_id: int = item["chat_id"]
            status_id: int = item["status_msg_id"]
            reply_id: int = item["reply_to_id"]
            lang: str = item.get("lang", "en")
            kind: str = item.get("kind", "pdf")

            tmp_paths: List[str] = []

            try:
                # Show a waiting status only when every processing
                # slot is currently occupied.
                if GLOBAL_JOB_SEM.locked():
                    await safe_edit(
                        bot,
                        chat_id,
                        status_id,
                        t("q_waiting_slot", lang),
                    )

                # This semaphore allows several users to process
                # files together while respecting the configured limit.
                async with GLOBAL_JOB_SEM:
                    logger.info(
                        "Processing started for user %s (%s). "
                        "Available job slots after acquisition: %s",
                        uid,
                        kind,
                        GLOBAL_JOB_SEM._value,
                    )

                    await safe_edit(
                        bot,
                        chat_id,
                        status_id,
                        t("q_downloading", lang),
                    )

                    if kind == "photo":
                        for file_id in item["file_ids"]:
                            tmp_paths.append(
                                await _download_to_temp(
                                    bot,
                                    file_id,
                                    ".jpg",
                                )
                            )

                        await safe_edit(
                            bot,
                            chat_id,
                            status_id,
                            t("q_reading_photo", lang),
                        )

                        text = await extract_images_text_async(
                            tmp_paths
                        )

                        if (
                            not text
                            or len(text.strip()) < MIN_IMAGE_TEXT_LENGTH
                        ):
                            raise UnreadableImageError(
                                "Not enough OCR text in image(s)."
                            )

                    else:
                        tmp_paths.append(
                            await _download_to_temp(
                                bot,
                                item["file_id"],
                                ".pdf",
                            )
                        )

                        await safe_edit(
                            bot,
                            chat_id,
                            status_id,
                            t("q_extracting", lang),
                        )

                        text = await extract_text_async(
                            tmp_paths[0]
                        )

                        if not text or not text.strip():
                            raise UnreadableFileError(
                                "No readable text was found in this PDF."
                            )

                    await safe_edit(
                        bot,
                        chat_id,
                        status_id,
                        t("q_analyzing", lang),
                    )

                    # --- Unchanged extraction + rendering pipeline ---

                    data = await smart_extract(text)

                    async with AsyncSessionLocal() as session:
                        result = await session.execute(
                            select(User).where(
                                User.tg_id == uid
                            )
                        )

                        user = result.scalar_one_or_none()

                        template = (
                            user.template_text
                            if user
                            else None
                        )

                    formatted = render_result(
                        data,
                        template,
                    )

                    await safe_edit(
                        bot,
                        chat_id,
                        status_id,
                        t("q_sending", lang),
                    )

                    sent_message = await safe_send(
                        bot,
                        chat_id=chat_id,
                        text=formatted,
                        reply_to_message_id=reply_id,
                        parse_mode=ParseMode.HTML,
                    )

                    # Remember which message holds this load, so /change
                    # can rebuild it later with the same template.
                    item["result_message_id"] = getattr(
                        sent_message,
                        "message_id",
                        None,
                    )
                    item["template_used"] = template

                    logger.info(
                        "Processing completed for user %s",
                        uid,
                    )

                # Outside the processing slot: history, trial, referral.
                try:
                    await _after_success(
                        bot,
                        uid,
                        item,
                        data,
                    )
                except Exception:
                    logger.exception(
                        "Post-processing steps failed for user %s",
                        uid,
                    )

            except asyncio.CancelledError:
                logger.info(
                    "Worker was cancelled for user %s",
                    uid,
                )
                raise

            except Exception as exc:
                logger.exception(
                    "File processing error for user %s",
                    uid,
                )

                # Never show raw technical errors to users.
                if isinstance(exc, UnreadableImageError):
                    error_text = t("err_photo_unreadable", lang)
                elif isinstance(exc, UnreadableFileError):
                    error_text = t("err_no_text", lang)
                else:
                    error_text = t("err_generic", lang)

                try:
                    await safe_send(
                        bot,
                        chat_id=chat_id,
                        text=error_text,
                        reply_to_message_id=reply_id,
                        parse_mode=ParseMode.HTML,
                    )

                except Exception:
                    logger.exception(
                        "Could not send error message to user %s",
                        uid,
                    )

            finally:
                if item.get("is_trial"):
                    _release_trial_reservation(uid)

                await safe_delete(
                    bot,
                    chat_id,
                    status_id,
                )

                for tmp_path in tmp_paths:
                    if tmp_path and os.path.exists(tmp_path):
                        try:
                            os.remove(tmp_path)

                        except Exception as exc:
                            logger.warning(
                                "Could not remove temporary file %s: %s",
                                tmp_path,
                                exc,
                            )

                queue.task_done()

    finally:
        user_workers.pop(uid, None)

        # Remove empty queues so memory does not grow indefinitely.
        current_queue = user_queues.get(uid)

        if current_queue is not None and current_queue.empty():
            user_queues.pop(uid, None)

        logger.info("Worker stopped for user %s", uid)


# ============================================================
# Queue helper (shared by PDFs and photos)
# ============================================================

async def _enqueue(
    message: types.Message,
    bot: Bot,
    item: Dict[str, Any],
    is_trial: bool,
    lang: str,
) -> None:
    uid = message.from_user.id

    if uid not in user_queues:
        user_queues[uid] = asyncio.Queue()

    queue = user_queues[uid]

    # qsize() does not include the item currently being processed,
    # so add one when a worker is already active.
    waiting_count = queue.qsize()

    worker_is_active = (
        uid in user_workers
        and not user_workers[uid].done()
    )

    queue_position = waiting_count + (
        1 if worker_is_active else 0
    )

    status_text = t(
        "q_queued_trial" if is_trial else "q_queued_pro",
        lang,
    )

    if queue_position > 0:
        status_text += t(
            "q_position",
            lang,
            position=queue_position + 1,
        )

    try:
        status_message = await message.reply(
            status_text,
            parse_mode=ParseMode.HTML,
        )
    except Exception:
        if is_trial:
            _release_trial_reservation(uid)
        raise

    item.update(
        {
            "chat_id": message.chat.id,
            "status_msg_id": status_message.message_id,
            "reply_to_id": message.message_id,
            "lang": lang,
            "is_trial": is_trial,
            "display_name": (
                message.from_user.full_name
                or message.from_user.username
                or ""
            ),
        }
    )

    await queue.put(item)

    if (
        uid not in user_workers
        or user_workers[uid].done()
    ):
        user_workers[uid] = asyncio.create_task(
            process_user_queue(uid, bot)
        )


# ============================================================
# PDF message handler
# ============================================================

@router.message(F.document.mime_type == "application/pdf")
async def handle_pdf(
    message: types.Message,
    bot: Bot,
):
    if not message.from_user or not message.document:
        return

    media_group_id = message.media_group_id
    lang = await lang_for(message)

    # Limit the number of PDFs sent inside one Telegram album.
    if media_group_id:
        media_group_tracker[media_group_id] = (
            media_group_tracker.get(media_group_id, 0) + 1
        )

        current_count = media_group_tracker[media_group_id]

        # Create only one cleanup task per media group.
        if media_group_id not in media_group_cleanup_tasks:
            media_group_cleanup_tasks[media_group_id] = (
                asyncio.create_task(
                    _cleanup_media_group(media_group_id)
                )
            )

        if current_count > MEDIA_GROUP_LIMIT:
            if current_count == MEDIA_GROUP_LIMIT + 1:
                await message.reply(
                    t("album_limit", lang, limit=MEDIA_GROUP_LIMIT),
                    parse_mode=ParseMode.HTML,
                )

            return

    is_trial = await _reserve_access(message, lang)

    if is_trial is None:
        return

    await _enqueue(
        message,
        bot,
        {
            "kind": "pdf",
            "file_id": message.document.file_id,
        },
        is_trial,
        lang,
    )


# ============================================================
# Photo / screenshot handler
# ============================================================

# Screenshots of ONE Rate Confirmation sent together as an album are
# read as one document (like pages of a PDF).
MAX_IMAGES_PER_RC = 6
ALBUM_COLLECT_SECONDS = 1.5

photo_albums: Dict[str, Dict[str, Any]] = {}
ignored_photo_albums: Set[str] = set()


def _image_file_id(message: types.Message) -> Optional[str]:
    if message.photo:
        # The last size is the largest one.
        return message.photo[-1].file_id

    if (
        message.document
        and (message.document.mime_type or "").startswith("image/")
    ):
        return message.document.file_id

    return None


async def _image_allowed_in_chat(
    message: types.Message,
    bot: Bot,
) -> bool:
    """
    Private chats: every photo is treated as an RC.
    Groups: only when Alice is mentioned in the caption, because groups
    share many photos that are not Rate Confirmations.
    """
    if message.chat.type == ChatType.PRIVATE:
        return True

    if message.chat.type not in (ChatType.GROUP, ChatType.SUPERGROUP):
        return False

    me = await bot.me()
    username = (me.username or "").lower()
    caption = (message.caption or "").lower()

    return bool(username and f"@{username}" in caption)


async def _flush_photo_album(
    media_group_id: str,
    bot: Bot,
) -> None:
    await asyncio.sleep(ALBUM_COLLECT_SECONDS)

    album = photo_albums.pop(media_group_id, None)

    if not album:
        return

    message: types.Message = album["message"]
    lang: str = album["lang"]

    try:
        is_trial = await _reserve_access(message, lang)

        if is_trial is None:
            return

        await _enqueue(
            message,
            bot,
            {
                "kind": "photo",
                "file_ids": album["file_ids"][:MAX_IMAGES_PER_RC],
            },
            is_trial,
            lang,
        )

    except Exception:
        logger.exception(
            "Could not queue photo album %s.",
            media_group_id,
        )


@router.message(F.photo)
@router.message(F.document.mime_type.startswith("image/"))
async def handle_photo(
    message: types.Message,
    bot: Bot,
):
    if not message.from_user:
        return

    file_id = _image_file_id(message)

    if not file_id:
        return

    media_group_id = message.media_group_id

    if media_group_id and media_group_id in ignored_photo_albums:
        return

    if media_group_id and media_group_id in photo_albums:
        photo_albums[media_group_id]["file_ids"].append(file_id)
        return

    if not await _image_allowed_in_chat(message, bot):
        if media_group_id:
            ignored_photo_albums.add(media_group_id)
            asyncio.get_running_loop().call_later(
                120,
                ignored_photo_albums.discard,
                media_group_id,
            )
        return

    lang = await lang_for(message)

    if media_group_id:
        photo_albums[media_group_id] = {
            "message": message,
            "lang": lang,
            "file_ids": [file_id],
        }

        asyncio.create_task(
            _flush_photo_album(media_group_id, bot)
        )
        return

    is_trial = await _reserve_access(message, lang)

    if is_trial is None:
        return

    await _enqueue(
        message,
        bot,
        {
            "kind": "photo",
            "file_ids": [file_id],
        },
        is_trial,
        lang,
    )


# ============================================================
# Media group cleanup
# ============================================================

async def _cleanup_media_group(
    media_group_id: str,
):
    try:
        await asyncio.sleep(120)

    finally:
        media_group_tracker.pop(
            media_group_id,
            None,
        )

        media_group_cleanup_tasks.pop(
            media_group_id,
            None,
        )
