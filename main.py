import asyncio
import logging
from contextlib import suppress
from typing import Optional

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from sqlalchemy import text

from config import (
    BOT_TOKEN,
    DATABASE_URL,
    MAX_CONCURRENT_JOBS,
    MAX_CONCURRENT_OCR,
    MAX_CONCURRENT_AI,
)
from database.connection import (
    init_db,
    AsyncSessionLocal,
)
from handlers import (
    admin,
    billing,
    start,
    settings,
    chat,
    growth,
    load_edit,
    processor,
)
from utils.middlewares import (
    ActivityMiddleware,
    SubscriptionMiddleware,
    ThrottlingMiddleware,
)


# ============================================================
# Logging
# ============================================================

logging.basicConfig(
    level=logging.INFO,
    format=(
        "%(asctime)s - %(name)s - "
        "%(levelname)s - %(message)s"
    ),
)

logger = logging.getLogger("LazyAlice")


# ============================================================
# Background tasks
# ============================================================

chat_memory_cleanup_task: Optional[
    asyncio.Task
] = None

growth_scheduler_task: Optional[
    asyncio.Task
] = None


# ============================================================
# Database synchronization
# ============================================================

async def synchronize_database_columns() -> None:
    """
    Keep compatibility with databases created by older versions.

    This migration is additive only. It never drops the users table
    and never resets subscription/account data.

    For larger future database changes, Alembic migrations should
    eventually replace this temporary migration helper.
    """
    async with AsyncSessionLocal() as session:
        try:
            dialect_name = (
                session.bind.dialect.name
                if session.bind
                else "unknown"
            )

            logger.info(
                "Database dialect: %s",
                dialect_name,
            )

            if dialect_name == "postgresql":
                await session.execute(
                    text(
                        """
                        ALTER TABLE users
                        ADD COLUMN IF NOT EXISTS
                        weekly_requests INTEGER DEFAULT 0;
                        """
                    )
                )

                await session.execute(
                    text(
                        """
                        ALTER TABLE users
                        ADD COLUMN IF NOT EXISTS
                        last_request_date DATE DEFAULT CURRENT_DATE;
                        """
                    )
                )

                await session.execute(
                    text(
                        """
                        ALTER TABLE users
                        ADD COLUMN IF NOT EXISTS
                        daily_requests INTEGER DEFAULT 0;
                        """
                    )
                )

                await session.commit()

                logger.info(
                    "Database columns synchronized successfully."
                )

            else:
                logger.info(
                    "Automatic legacy column migration skipped "
                    "for database dialect %s.",
                    dialect_name,
                )

        except Exception:
            await session.rollback()

            logger.exception(
                "Database column synchronization failed."
            )


# Columns added by the growth update (trial, referrals, reminders...).
# Format: column name -> (PostgreSQL type, SQLite type)
GROWTH_USER_COLUMNS = {
    "language": ("VARCHAR(8)", "VARCHAR(8)"),
    "free_rcs_used": ("INTEGER DEFAULT 0", "INTEGER DEFAULT 0"),
    "referred_by": ("BIGINT", "BIGINT"),
    "referral_rewarded": ("BOOLEAN DEFAULT FALSE", "BOOLEAN DEFAULT 0"),
    "last_active_at": ("TIMESTAMP", "DATETIME"),
    "first_paid_at": ("TIMESTAMP", "DATETIME"),
    "reminder_3d_sent_for": ("TIMESTAMP", "DATETIME"),
    "reminder_1d_sent_for": ("TIMESTAMP", "DATETIME"),
    "winback_sent_for": ("TIMESTAMP", "DATETIME"),
    "weekly_summary_enabled": ("BOOLEAN DEFAULT TRUE", "BOOLEAN DEFAULT 1"),
    "last_summary_sent": ("DATE", "DATE"),
}


async def add_growth_columns() -> None:
    """
    Add the new users-table columns to an existing database.

    Additive only: every column is checked first and only missing
    columns are added. Existing users, Pro status, expiry dates and
    templates are never modified. Works for PostgreSQL and SQLite.
    """
    from sqlalchemy import inspect as sa_inspect

    from database.connection import engine

    try:
        async with engine.begin() as conn:
            dialect_name = conn.dialect.name

            existing_columns = await conn.run_sync(
                lambda sync_conn: {
                    column["name"]
                    for column in sa_inspect(sync_conn).get_columns("users")
                }
            )

            for column_name, (pg_type, sqlite_type) in (
                GROWTH_USER_COLUMNS.items()
            ):
                if column_name in existing_columns:
                    continue

                column_type = (
                    pg_type
                    if dialect_name == "postgresql"
                    else sqlite_type
                )

                await conn.execute(
                    text(
                        f"ALTER TABLE users ADD COLUMN "
                        f"{column_name} {column_type}"
                    )
                )

                logger.info(
                    "Added users.%s column.",
                    column_name,
                )

        logger.info("Growth columns are up to date.")

    except Exception:
        logger.exception(
            "Growth column migration failed. "
            "The bot will continue, but new features may not work."
        )


# ============================================================
# Telegram webhook cleanup
# ============================================================

async def ensure_webhook_disabled(
    bot: Bot,
    max_attempts: int = 3,
) -> None:
    """
    Make sure no Telegram webhook is active before long polling starts.

    Telegram does not allow getUpdates polling while a webhook is
    registered for the same bot token.
    """
    for attempt in range(
        1,
        max_attempts + 1,
    ):
        webhook_info = await bot.get_webhook_info()

        if webhook_info.url:
            logger.warning(
                "Active webhook detected: %s",
                webhook_info.url,
            )

        else:
            logger.info(
                "No active webhook detected."
            )

        deleted = await bot.delete_webhook(
            drop_pending_updates=False,
        )

        logger.info(
            "Webhook deletion attempt %s/%s returned: %s",
            attempt,
            max_attempts,
            deleted,
        )

        await asyncio.sleep(1)

        webhook_info = await bot.get_webhook_info()

        if not webhook_info.url:
            logger.info(
                "Webhook is disabled. Long polling can start."
            )
            return

        logger.warning(
            "Webhook is still active after attempt %s: %s",
            attempt,
            webhook_info.url,
        )

    raise RuntimeError(
        "Telegram webhook is still active after "
        f"{max_attempts} deletion attempts. "
        "Another running service may be setting the webhook."
    )


# ============================================================
# Startup and shutdown
# ============================================================

async def on_startup(
    bot: Bot,
) -> None:
    global chat_memory_cleanup_task
    global growth_scheduler_task

    logger.info(
        "Starting Lazy Alice."
    )

    # create_all() only creates missing tables/indexes.
    # Existing users/subscriptions remain untouched.
    await init_db()

    await synchronize_database_columns()

    # New columns for trial / referrals / reminders (additive only).
    await add_growth_columns()

    # Remove any stale memory left from an older deployment and then
    # keep cleaning expired chat rows every hour.
    await chat.cleanup_expired_chat_messages()

    chat_memory_cleanup_task = asyncio.create_task(
        chat.chat_memory_cleanup_loop()
    )

    logger.info(
        "24-hour conversation memory is active."
    )

    # Renewal reminders, win-back message and Monday weekly summary.
    growth_scheduler_task = asyncio.create_task(
        growth.growth_scheduler_loop(bot)
    )

    # Telegram "Menu" button commands in English, Russian and Uzbek.
    await growth.setup_bot_commands(bot)

    database_type = (
        "PostgreSQL"
        if "postgresql" in DATABASE_URL
        else "SQLite"
    )

    logger.info(
        "Database backend: %s",
        database_type,
    )

    logger.info(
        "Processing limits: jobs=%s, OCR=%s, AI=%s",
        MAX_CONCURRENT_JOBS,
        MAX_CONCURRENT_OCR,
        MAX_CONCURRENT_AI,
    )

    bot_info = await bot.get_me()

    logger.info(
        "Bot connected successfully: @%s (%s)",
        bot_info.username,
        bot_info.id,
    )

    logger.info(
        "Lazy Alice is ready."
    )


async def on_shutdown(
    bot: Bot,
) -> None:
    global chat_memory_cleanup_task
    global growth_scheduler_task

    if growth_scheduler_task:
        growth_scheduler_task.cancel()

        with suppress(
            asyncio.CancelledError
        ):
            await growth_scheduler_task

        growth_scheduler_task = None

    logger.info(
        "Lazy Alice is shutting down."
    )

    if chat_memory_cleanup_task:
        chat_memory_cleanup_task.cancel()

        with suppress(
            asyncio.CancelledError
        ):
            await chat_memory_cleanup_task

        chat_memory_cleanup_task = None

        logger.info(
            "Chat-memory cleanup task closed."
        )


# ============================================================
# Main application
# ============================================================

async def main() -> None:
    bot = Bot(
        token=BOT_TOKEN,
        default=DefaultBotProperties(
            parse_mode=ParseMode.HTML,
        ),
    )

    dispatcher = Dispatcher(
        storage=MemoryStorage(),
    )

    dispatcher.startup.register(
        on_startup
    )

    dispatcher.shutdown.register(
        on_shutdown
    )

    # --------------------------------------------------------
    # Middlewares
    # --------------------------------------------------------

    # Activity is recorded before throttling so DAU stats are complete.
    activity_middleware = ActivityMiddleware()

    dispatcher.message.middleware(
        activity_middleware
    )

    dispatcher.callback_query.middleware(
        activity_middleware
    )

    dispatcher.message.middleware(
        ThrottlingMiddleware()
    )

    dispatcher.message.middleware(
        SubscriptionMiddleware()
    )

    # --------------------------------------------------------
    # Routers
    # --------------------------------------------------------

    dispatcher.include_router(
        admin.router
    )

    dispatcher.include_router(
        billing.router
    )

    dispatcher.include_router(
        start.router
    )

    dispatcher.include_router(
        settings.router
    )

    dispatcher.include_router(
        growth.router
    )

    dispatcher.include_router(
        load_edit.router
    )

    dispatcher.include_router(
        chat.router
    )

    dispatcher.include_router(
        processor.router
    )

    try:
        logger.info(
            "Checking Telegram webhook status."
        )

        await ensure_webhook_disabled(
            bot
        )

        logger.info(
            "Starting Telegram long polling."
        )

        await dispatcher.start_polling(
            bot,
            allowed_updates=(
                dispatcher.resolve_used_update_types()
            ),
        )

    except asyncio.CancelledError:
        logger.info(
            "Telegram polling was cancelled."
        )

        raise

    except Exception:
        logger.exception(
            "Telegram bot stopped because of an error."
        )

        raise

    finally:
        await bot.session.close()

        logger.info(
            "Telegram bot session closed."
        )


if __name__ == "__main__":
    try:
        asyncio.run(
            main()
        )

    except (KeyboardInterrupt, SystemExit):
        logger.info(
            "Bot stopped manually."
        )
