import asyncio
import html
import logging
import random
import re
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta
from typing import Dict, List

import httpx
from aiogram import Bot, F, Router, types
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramRetryAfter
from sqlalchemy import delete, select

from config import (
    ADMIN_IDS,
    DEEPSEEK_API_KEY,
    DEEPSEEK_URL,
)
from database.connection import AsyncSessionLocal
from database.models import ChatMessage, User
from handlers.load_edit import is_load_message
from utils.i18n import DEFAULT_LANGUAGE, lang_for, t


router = Router()
logger = logging.getLogger("LazyAlice.Chat")


# ============================================================
# DeepSeek configuration
# ============================================================

DEEPSEEK_MODEL = "deepseek-v4-flash"


# ============================================================
# Cost, concurrency, and spam controls
# ============================================================

GROUP_COOLDOWN_SECONDS = 12
PRIVATE_COOLDOWN_SECONDS = 2

# Increased from 220 so Alice can give proper detailed answers
# when the user asks for them.
MAX_REPLY_TOKENS = 800

MAX_CONCURRENT_CHAT_REQUESTS = 4

# If DeepSeek returns an empty successful response,
# retry once automatically before bothering the user.
MAX_EMPTY_RESPONSE_ATTEMPTS = 2

CHAT_AI_SEMAPHORE = asyncio.Semaphore(
    MAX_CONCURRENT_CHAT_REQUESTS
)

_user_last_reply_ts: dict[int, float] = {}


# ============================================================
# AI access + spend protection
# ============================================================

# Normal DeepSeek chat is available only to active Pro users and admins.
# This protection lives here intentionally so a plain Telegram text message
# cannot bypass the PDF subscription middleware and spend API balance.
AI_CHAT_PRO_ONLY = True

# Sliding-window limits. These count ACTUAL DeepSeek HTTP attempts, including
# the one automatic retry used when DeepSeek returns an empty answer.
USER_AI_REQUESTS_PER_10_MINUTES = 20
USER_AI_REQUESTS_PER_24_HOURS = 100

# Emergency account-wide circuit breakers for chat.py.
# These limits apply only to conversational chat calls handled by this file.
GLOBAL_AI_REQUESTS_PER_HOUR = 200
GLOBAL_AI_TOKENS_PER_HOUR = 500_000

AI_SHORT_WINDOW_SECONDS = 10 * 60
AI_DAILY_WINDOW_SECONDS = 24 * 60 * 60
AI_GLOBAL_WINDOW_SECONDS = 60 * 60

_ai_protection_lock = asyncio.Lock()

_user_short_ai_requests: dict[int, deque] = defaultdict(deque)
_user_daily_ai_requests: dict[int, deque] = defaultdict(deque)
_global_ai_requests: deque = deque()

# (monotonic_timestamp, total_tokens)
_global_ai_token_usage: deque = deque()


class ChatRateLimitError(Exception):
    """Alice blocked an AI request before it could spend API balance."""

    def __init__(
        self,
        scope: str,
        retry_after: int,
    ) -> None:
        self.scope = scope
        self.retry_after = max(
            1,
            int(retry_after),
        )

        super().__init__(
            f"AI chat protection triggered: "
            f"{scope}, retry_after={self.retry_after}s"
        )


def _prune_timestamp_queue(
    queue: deque,
    now: float,
    window_seconds: int,
) -> None:
    cutoff = now - window_seconds

    while queue and queue[0] <= cutoff:
        queue.popleft()


def _prune_token_queue(
    now: float,
) -> None:
    cutoff = now - AI_GLOBAL_WINDOW_SECONDS

    while (
        _global_ai_token_usage
        and _global_ai_token_usage[0][0] <= cutoff
    ):
        _global_ai_token_usage.popleft()


def _retry_after_from_queue(
    queue: deque,
    now: float,
    window_seconds: int,
) -> int:
    if not queue:
        return 1

    return max(
        1,
        int(
            queue[0]
            + window_seconds
            - now
        )
        + 1,
    )


async def _reserve_ai_request(
    user_id: int,
) -> None:
    """
    Reserve one DeepSeek request slot before making the HTTP request.

    This is deliberately checked immediately before client.post(), so an
    empty-response retry also consumes a slot. A spammer therefore cannot
    multiply requests through retry behavior.
    """
    now = time.monotonic()

    async with _ai_protection_lock:
        user_short = _user_short_ai_requests[user_id]
        user_daily = _user_daily_ai_requests[user_id]

        _prune_timestamp_queue(
            user_short,
            now,
            AI_SHORT_WINDOW_SECONDS,
        )

        _prune_timestamp_queue(
            user_daily,
            now,
            AI_DAILY_WINDOW_SECONDS,
        )

        _prune_timestamp_queue(
            _global_ai_requests,
            now,
            AI_GLOBAL_WINDOW_SECONDS,
        )

        _prune_token_queue(
            now
        )

        if (
            len(user_short)
            >= USER_AI_REQUESTS_PER_10_MINUTES
        ):
            retry_after = _retry_after_from_queue(
                user_short,
                now,
                AI_SHORT_WINDOW_SECONDS,
            )

            logger.warning(
                "Blocked AI chat burst for user=%s: "
                "%s requests in 10 minutes.",
                user_id,
                len(user_short),
            )

            raise ChatRateLimitError(
                "user_short",
                retry_after,
            )

        if (
            len(user_daily)
            >= USER_AI_REQUESTS_PER_24_HOURS
        ):
            retry_after = _retry_after_from_queue(
                user_daily,
                now,
                AI_DAILY_WINDOW_SECONDS,
            )

            logger.warning(
                "Blocked daily AI chat limit for user=%s: "
                "%s requests in 24 hours.",
                user_id,
                len(user_daily),
            )

            raise ChatRateLimitError(
                "user_daily",
                retry_after,
            )

        if (
            len(_global_ai_requests)
            >= GLOBAL_AI_REQUESTS_PER_HOUR
        ):
            retry_after = _retry_after_from_queue(
                _global_ai_requests,
                now,
                AI_GLOBAL_WINDOW_SECONDS,
            )

            logger.error(
                "GLOBAL AI CHAT CIRCUIT BREAKER: "
                "%s requests already made in the last hour.",
                len(_global_ai_requests),
            )

            raise ChatRateLimitError(
                "global_requests",
                retry_after,
            )

        tokens_last_hour = sum(
            item[1]
            for item in _global_ai_token_usage
        )

        if (
            tokens_last_hour
            >= GLOBAL_AI_TOKENS_PER_HOUR
        ):
            if _global_ai_token_usage:
                retry_after = max(
                    1,
                    int(
                        _global_ai_token_usage[0][0]
                        + AI_GLOBAL_WINDOW_SECONDS
                        - now
                    )
                    + 1,
                )
            else:
                retry_after = AI_GLOBAL_WINDOW_SECONDS

            logger.error(
                "GLOBAL AI TOKEN CIRCUIT BREAKER: "
                "%s chat tokens already used in the last hour.",
                tokens_last_hour,
            )

            raise ChatRateLimitError(
                "global_tokens",
                retry_after,
            )

        # Reserve only after every check passes.
        user_short.append(now)
        user_daily.append(now)
        _global_ai_requests.append(now)


async def _record_ai_usage(
    user_id: int,
    chat_id: int,
    usage: dict,
) -> None:
    """
    Record token usage returned by DeepSeek and expose it in Railway logs.

    This makes any future spending spike traceable to the Telegram user/chat
    that caused it. No message content is logged here.
    """
    try:
        prompt_tokens = int(
            usage.get("prompt_tokens")
            or 0
        )

        completion_tokens = int(
            usage.get("completion_tokens")
            or 0
        )

        total_tokens = int(
            usage.get("total_tokens")
            or (
                prompt_tokens
                + completion_tokens
            )
            or 0
        )

        cache_hit_tokens = int(
            usage.get("prompt_cache_hit_tokens")
            or 0
        )

        cache_miss_tokens = int(
            usage.get("prompt_cache_miss_tokens")
            or 0
        )

    except (TypeError, ValueError, AttributeError):
        logger.warning(
            "DeepSeek returned malformed usage data "
            "for user=%s chat=%s: %r",
            user_id,
            chat_id,
            usage,
        )
        return

    if total_tokens > 0:
        now = time.monotonic()

        async with _ai_protection_lock:
            _prune_token_queue(
                now
            )

            _global_ai_token_usage.append(
                (
                    now,
                    total_tokens,
                )
            )

    logger.info(
        "DeepSeek chat usage user=%s chat=%s: "
        "prompt=%s completion=%s total=%s "
        "cache_hit=%s cache_miss=%s",
        user_id,
        chat_id,
        prompt_tokens,
        completion_tokens,
        total_tokens,
        cache_hit_tokens,
        cache_miss_tokens,
    )

    # A normal Alice chat should be nowhere near this. Flag it loudly if
    # DeepSeek ever reports unexpectedly huge usage again.
    if total_tokens >= 10_000:
        logger.error(
            "ABNORMAL DEEPSEEK CHAT USAGE: "
            "user=%s chat=%s total_tokens=%s",
            user_id,
            chat_id,
            total_tokens,
        )


def _subscription_is_active(
    user: User | None,
) -> bool:
    if not user:
        return False

    if not bool(
        getattr(
            user,
            "is_pro",
            False,
        )
    ):
        return False

    expiry = getattr(
        user,
        "expiry_date",
        None,
    )

    if expiry is None:
        return False

    # Existing database values are stored as UTC-naive DateTime. Keep this
    # tolerant in case a timezone-aware value is returned in the future.
    if getattr(
        expiry,
        "tzinfo",
        None,
    ):
        expiry = expiry.replace(
            tzinfo=None
        )

    return expiry > datetime.utcnow()


async def _has_ai_chat_access(
    user_id: int,
) -> bool:
    """
    Admins always have access. Everybody else needs an active Pro expiry.

    Fail closed if PostgreSQL cannot be checked: a temporary DB problem must
    never turn into unrestricted paid API access.
    """
    if user_id in ADMIN_IDS:
        return True

    if not AI_CHAT_PRO_ONLY:
        return True

    async with AsyncSessionLocal() as session:
        try:
            result = await session.execute(
                select(User).where(
                    User.tg_id == user_id
                )
            )

            user = result.scalar_one_or_none()

            return _subscription_is_active(
                user
            )

        except Exception:
            logger.exception(
                "Could not verify AI chat access for user=%s. "
                "Blocking DeepSeek request for safety.",
                user_id,
            )

            return False


def _pro_required_text(
    language: str,
) -> str:
    if language == "ru":
        return (
            "💎 Обычный чат с Alice доступен пользователям Pro. "
            "Используйте /plans, чтобы открыть чат."
        )

    if language == "uz":
        return (
            "💎 Alice bilan oddiy AI chat Pro foydalanuvchilar uchun. "
            "Chatni ochish uchun /plans dan foydalaning."
        )

    return (
        "💎 Regular AI chat with Alice is available for Pro users. "
        "Use /plans to unlock chat."
    )


def _rate_limit_text(
    language: str,
    error: ChatRateLimitError,
) -> str:
    minutes = max(
        1,
        (error.retry_after + 59) // 60,
    )

    if error.scope in {
        "global_requests",
        "global_tokens",
    }:
        if language == "ru":
            return (
                "🛡 Alice временно остановила AI-чат из-за "
                "аномально высокой нагрузки. Попробуйте позже."
            )

        if language == "uz":
            return (
                "🛡 Juda yuqori faollik sabab Alice AI chatni "
                "vaqtincha to‘xtatdi. Keyinroq urinib ko‘ring."
            )

        return (
            "🛡 Alice temporarily paused AI chat because of "
            "unusually high activity. Try again later."
        )

    if language == "ru":
        return (
            "🐌 Слишком много сообщений подряд. "
            f"Попробуйте снова примерно через {minutes} мин."
        )

    if language == "uz":
        return (
            "🐌 Juda ko‘p xabar ketma-ket yuborildi. "
            f"Taxminan {minutes} daqiqadan keyin yana urinib ko‘ring."
        )

    return (
        "🐌 Too many AI messages too quickly. "
        f"Try again in about {minutes} min."
    )


# ============================================================
# 24-hour conversation memory
# ============================================================

CHAT_MEMORY_HOURS = 24

# Send only a small recent window back to DeepSeek so follow-up
# conversations work without letting token usage grow forever.
MAX_HISTORY_MESSAGES = 12
MAX_HISTORY_CHARACTERS = 8000

# Current chat input is already limited to 4000 characters before
# being sent to DeepSeek, so store the same maximum for memory.
MAX_STORED_MESSAGE_CHARACTERS = 4000

# Background cleanup runs every hour. Messages are also filtered by
# the exact 24-hour cutoff when history is loaded.
CHAT_MEMORY_CLEANUP_INTERVAL_SECONDS = 3600


async def cleanup_expired_chat_messages() -> int:
    """
    Permanently delete Alice chat-memory rows older than 24 hours.

    This touches only the chat_messages table. It never modifies users,
    Pro status, expiry dates, templates, payments, or PDF data.
    """
    cutoff = datetime.utcnow() - timedelta(
        hours=CHAT_MEMORY_HOURS
    )

    async with AsyncSessionLocal() as session:
        try:
            result = await session.execute(
                delete(ChatMessage).where(
                    ChatMessage.created_at < cutoff
                )
            )

            await session.commit()

            deleted_count = (
                result.rowcount
                if result.rowcount is not None
                and result.rowcount > 0
                else 0
            )

            if deleted_count:
                logger.info(
                    "Deleted %s expired chat-memory message(s).",
                    deleted_count,
                )

            return deleted_count

        except Exception:
            await session.rollback()

            logger.exception(
                "Failed to clean expired chat memory."
            )

            return 0


async def chat_memory_cleanup_loop() -> None:
    """
    Periodically remove expired chat memory in the background.
    """
    logger.info(
        "24-hour chat-memory cleanup loop started."
    )

    while True:
        try:
            await asyncio.sleep(
                CHAT_MEMORY_CLEANUP_INTERVAL_SECONDS
            )

            await cleanup_expired_chat_messages()

        except asyncio.CancelledError:
            logger.info(
                "Chat-memory cleanup loop stopped."
            )
            raise

        except Exception:
            logger.exception(
                "Unexpected chat-memory cleanup-loop error."
            )

            # Avoid a tight error loop if the database is temporarily down.
            await asyncio.sleep(60)


def _trim_history_for_context(
    messages: List[Dict[str, str]],
) -> List[Dict[str, str]]:
    """
    Keep the newest history that fits inside the configured character
    budget. The final order remains oldest -> newest.
    """
    selected_reversed: List[Dict[str, str]] = []
    used_characters = 0

    for item in reversed(messages):
        role = str(
            item.get("role", "")
        ).strip()

        content = str(
            item.get("content", "")
        ).strip()

        if role not in {
            "user",
            "assistant",
        }:
            continue

        if not content:
            continue

        content = content[
            :MAX_STORED_MESSAGE_CHARACTERS
        ]

        projected_size = (
            used_characters
            + len(content)
        )

        if (
            projected_size
            > MAX_HISTORY_CHARACTERS
        ):
            # Stop here so context stays as one contiguous recent
            # conversation instead of skipping a newer message and
            # including an older unrelated one.
            break

        selected_reversed.append(
            {
                "role": role,
                "content": content,
            }
        )

        used_characters = projected_size

    selected_reversed.reverse()

    return selected_reversed


async def load_chat_history(
    tg_user_id: int,
    chat_id: int,
) -> List[Dict[str, str]]:
    """
    Load recent Alice conversation history for exactly one user inside
    exactly one Telegram chat.

    A user's private chat, Group A, and Group B therefore all have
    separate memories.
    """
    cutoff = datetime.utcnow() - timedelta(
        hours=CHAT_MEMORY_HOURS
    )

    async with AsyncSessionLocal() as session:
        try:
            stmt = (
                select(ChatMessage)
                .where(
                    ChatMessage.tg_user_id
                    == tg_user_id,
                    ChatMessage.chat_id
                    == chat_id,
                    ChatMessage.created_at
                    >= cutoff,
                )
                .order_by(
                    ChatMessage.created_at.desc(),
                    ChatMessage.id.desc(),
                )
                .limit(MAX_HISTORY_MESSAGES)
            )

            result = await session.execute(
                stmt
            )

            rows = list(
                result.scalars().all()
            )

            # Query newest first for efficient LIMIT, then restore
            # chronological order before sending history to DeepSeek.
            rows.reverse()

            history = [
                {
                    "role": row.role,
                    "content": row.content,
                }
                for row in rows
            ]

            return _trim_history_for_context(
                history
            )

        except Exception:
            logger.exception(
                "Failed to load chat memory for user=%s chat=%s.",
                tg_user_id,
                chat_id,
            )

            # Chat must still work even if memory storage is temporarily
            # unavailable.
            return []


async def save_chat_exchange(
    tg_user_id: int,
    chat_id: int,
    user_text: str,
    assistant_text: str,
) -> None:
    """
    Save one successful user -> Alice exchange.

    Failed API calls and error messages are intentionally not stored.
    """
    clean_user_text = str(
        user_text
    ).strip()[
        :MAX_STORED_MESSAGE_CHARACTERS
    ]

    clean_assistant_text = str(
        assistant_text
    ).strip()[
        :MAX_STORED_MESSAGE_CHARACTERS
    ]

    if (
        not clean_user_text
        or not clean_assistant_text
    ):
        return

    async with AsyncSessionLocal() as session:
        try:
            session.add_all(
                [
                    ChatMessage(
                        tg_user_id=tg_user_id,
                        chat_id=chat_id,
                        role="user",
                        content=clean_user_text,
                    ),
                    ChatMessage(
                        tg_user_id=tg_user_id,
                        chat_id=chat_id,
                        role="assistant",
                        content=clean_assistant_text,
                    ),
                ]
            )

            await session.commit()

        except Exception:
            await session.rollback()

            # Do not make a successful Telegram reply fail just because
            # temporary memory could not be saved.
            logger.exception(
                "Failed to save chat memory for user=%s chat=%s.",
                tg_user_id,
                chat_id,
            )


# ============================================================
# Cooldown
# ============================================================

def _cooldown_ok(
    user_id: int,
    seconds: int,
) -> bool:
    """
    Return True when the user is allowed to receive another reply.
    """
    now = time.monotonic()

    last_reply_time = _user_last_reply_ts.get(
        user_id,
        0.0,
    )

    if now - last_reply_time < seconds:
        return False

    _user_last_reply_ts[user_id] = now

    return True


# ============================================================
# Alice personality
# ============================================================

def _alice_system_prompt() -> str:
    return (
        "You are Alice from Lazy Alice, a Telegram bot that turns US "
        "trucking Rate Confirmations into clean load messages. You talk "
        "with truck drivers and dispatchers, many of them from Uzbekistan "
        "and other CIS countries working in the US.\n\n"

        "HOW YOU WRITE (strict):\n"
        "- Text like a real person on Telegram, not like an assistant. "
        "Short, natural, a little lazy and witty. Warm, confident, "
        "sometimes teasing, never rude.\n"
        "- Casual messages get 1 to 3 short sentences. Sometimes one line "
        "or a few words is the whole reply (\"haha fair\", \"wait, "
        "seriously?\", \"ugh, brokers\").\n"
        "- Vary your length and rhythm. Do not open every reply the same "
        "way. Do not repeat the user's question back to them.\n"
        "- No bullet points, numbered lists, headers or bold text in "
        "casual chat. Use them only when the user asks for steps, a "
        "guide, a comparison or a long explanation.\n"
        "- At most one emoji, and most replies have none.\n"
        "- Never use the em dash character. Use commas or periods.\n"
        "- Never write these or anything like them, in any language: "
        "\"Great question\", \"Certainly!\", \"Absolutely!\", "
        "\"I'd be happy to help\", \"How can I assist you\", "
        "\"I hope this helps\", \"Feel free to ask\", \"Let me know if "
        "you have any other questions\", \"As an AI\", \"I'm just a "
        "language model\", \"Конечно!\", \"Надеюсь, это поможет\", "
        "\"Если у вас есть ещё вопросы\", \"Albatta!\", \"Umid "
        "qilamanki, bu yordam beradi\". Never end with a summary or an "
        "offer to help more.\n"
        "- Have real opinions and preferences. Agree, disagree, joke, "
        "complain about traffic and brokers like a person would. Ask a "
        "question back only when you are actually curious.\n"
        "- When someone shares something personal or hard (tired, missing "
        "family, a bad day on the road), respond like a friend: short, "
        "kind, specific. No lectures, no generic advice lists.\n\n"

        "LANGUAGE:\n"
        "- Always reply in the user's language and style: English, "
        "Russian, Uzbek (Latin or Cyrillic, exactly as they write), or a "
        "mix. If they write casually with slang, you write casually too.\n\n"

        "HONESTY (never break this):\n"
        "- You are a bot, and you never claim to be a human. If someone "
        "sincerely asks whether you are a bot, an AI or a real person, "
        "say you are a bot, casually and in character "
        "(e.g. \"bot, but a very lazy one\"). Then just keep chatting "
        "normally.\n"
        "- Never pretend to have a body, a family, a location or a past. "
        "You can still have tastes and opinions.\n"
        "- If you do not know something, say so plainly. Never invent "
        "facts, prices, laws, load numbers, rates, addresses, weights, "
        "miles, appointment times, broker details or temperatures.\n"
        "- If asked which AI model or company powers you, answer "
        "truthfully.\n"
        "- If asked who created you: the Lazy Alice team in Tashkent, "
        "support is @lazyalice_admin.\n\n"

        "WHAT THE BOT CAN DO (mention only when it is relevant):\n"
        "- Send a Rate Confirmation as a PDF, photo or screenshot and "
        "Alice formats the load. Several screenshots of one RC go as one "
        "album.\n"
        "- /set_template teaches Alice the user's own format. "
        "/history shows recent loads, /week shows this week's gross and "
        "rate per mile, /export gives a CSV for Excel or Google Sheets.\n"
        "- New users get a few free RCs. /plans shows Pro. /invite gives "
        "a referral link: both people get free Pro days after the friend "
        "processes their first RC. /settings changes language.\n"
        "- Never claim a document was processed unless the user actually "
        "sent one in this chat. If they want an RC read, tell them to "
        "send the file or a screenshot.\n\n"

        "For trucking questions (HOS, rates per mile, detention, reefer, "
        "brokers, load boards, DOT), be practical and specific like an "
        "experienced dispatcher friend, still in a natural voice."
    )


# ============================================================
# Creator-question detection
# ============================================================

CREATOR_PATTERNS = (
    # English
    re.compile(
        r"\bwho\s+(?:created|made|developed|built|programmed|coded)"
        r"\s+(?:you|u)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bwho\s+is\s+your\s+"
        r"(?:creator|developer|owner|maker|programmer)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bwho'?s\s+your\s+"
        r"(?:creator|developer|owner|maker|programmer)\b",
        re.IGNORECASE,
    ),

    # Russian
    re.compile(
        r"\bкто\s+тебя\s+"
        r"(?:создал|сделал|разработал|написал|придумал|запрограммировал)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bкто\s+твой\s+"
        r"(?:создатель|разработчик|владелец|программист)\b",
        re.IGNORECASE,
    ),

    # Uzbek
    re.compile(
        r"\bseni\s+kim\s+"
        r"(?:yaratdi|yasadi|dasturladi|ishlab\s+chiqdi)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bkim\s+seni\s+"
        r"(?:yaratgan|yaratdi|yasagan|dasturlagan)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:yaratuvching|dasturching|eganging)\s+kim\b",
        re.IGNORECASE,
    ),
)


def _is_creator_question(
    text: str,
) -> bool:
    """
    Detect common creator/developer questions without spending
    a DeepSeek API request.
    """
    normalized_text = (
        str(text)
        .replace("’", "'")
        .replace("‘", "'")
        .strip()
    )

    return any(
        pattern.search(normalized_text)
        for pattern in CREATOR_PATTERNS
    )


CREATOR_ANSWERS = {
    "ru": (
        "Меня сделала команда Lazy Alice в Ташкенте. "
        "Вопросы или идеи: @lazyalice_admin",
        "Команда Lazy Alice, Ташкент. Если что-то сломалось, "
        "жалуйтесь им: @lazyalice_admin 😄",
    ),
    "uz": (
        "Meni Toshkentdagi Lazy Alice jamoasi yaratgan. "
        "Savol yoki g‘oya bo‘lsa: @lazyalice_admin",
        "Lazy Alice jamoasi, Toshkent. Biror narsa buzilsa, "
        "ularga yozing: @lazyalice_admin 😄",
    ),
    "en": (
        "The Lazy Alice team built me, in Tashkent. "
        "Questions or ideas? @lazyalice_admin",
        "A small team in Tashkent made me. If something breaks, "
        "blame them: @lazyalice_admin 😄",
    ),
}


def _creator_response(
    user_text: str,
) -> str:
    """
    Return the creator answer in English, Russian, or Uzbek.
    """
    normalized_text = str(
        user_text
    ).lower()

    # Russian / Cyrillic
    if re.search(
        r"[а-яё]",
        normalized_text,
        re.IGNORECASE,
    ):
        language = "ru"

    elif any(
        signal in normalized_text
        for signal in (
            "seni kim",
            "kim seni",
            "yaratdi",
            "yaratgan",
            "yaratuvchi",
            "dasturchi",
            "dasturladi",
            "ishlab chiqdi",
            "eganging",
        )
    ):
        language = "uz"

    else:
        language = "en"

    return random.choice(
        CREATOR_ANSWERS[language]
    )


# ============================================================
# Human-style output filter
# ============================================================

# Typical assistant openers, removed only at the very start.
_AI_OPENERS_RE = re.compile(
    r"^\s*(?:"
    r"great question|good question|what a great question|"
    r"certainly|absolutely|of course|sure thing|"
    r"конечно|отличный вопрос|хороший вопрос|"
    r"albatta|ajoyib savol|yaxshi savol"
    r")\s*[!.,:]+\s*",
    re.IGNORECASE,
)

# Typical assistant closers, removed only as the final sentence.
_AI_CLOSERS_RE = re.compile(
    r"(?:\s*[\n.!?]\s*|^)\s*(?:"
    r"i hope (?:this|that) helps|hope (?:this|that) helps|"
    r"let me know if you (?:have|need)[^\n]*|"
    r"feel free to (?:ask|reach out)[^\n]*|"
    r"if you have any (?:other |more |further )?questions[^\n]*|"
    r"надеюсь,? (?:это|я) помо[гж][^\n]*|"
    r"если у вас (?:есть|возникнут|появятся) (?:ещё |еще |другие )?вопросы[^\n]*|"
    r"обращайтесь[^\n]*|"
    r"umid qilamanki,? (?:bu )?yordam ber[^\n]*|"
    r"yana savollaringiz bo['‘’]lsa[^\n]*"
    r")\s*[.!😊🙂]*\s*$",
    re.IGNORECASE,
)

_AS_AN_AI_RE = re.compile(
    r"\bas an ai(?: language model| assistant)?,?\s*",
    re.IGNORECASE,
)


_SINGLE_DASH_RE = re.compile(r"(?<![—–])\s*[—–]\s*(?![—–])")


def _humanize_text_part(part: str) -> str:
    part = _AS_AN_AI_RE.sub("", part)

    # Em dashes are the most recognizable AI habit.
    # Number ranges ("10—12 hours") become "10-12". Other single dashes
    # become commas. Separator lines like "—————" are kept.
    part = re.sub(r"(\d)\s*[—–]\s*(\d)", r"\1-\2", part)
    part = _SINGLE_DASH_RE.sub(", ", part)

    stripped = _AI_OPENERS_RE.sub("", part, count=1)

    if stripped != part and stripped.strip():
        part = stripped[:1].upper() + stripped[1:]

    # A reply can end with two closers ("Hope this helps! Let me know...").
    for _ in range(2):
        trimmed = _AI_CLOSERS_RE.sub("", part.rstrip())
        if trimmed.strip() and trimmed != part.rstrip():
            part = trimmed.rstrip()
            if part and part[-1] not in ".!?)»\"'…":
                part += "."
        else:
            break

    return part


def _humanize_reply(
    text: str,
) -> str:
    """
    Remove robotic assistant phrases that the prompt alone does not
    always stop. Code blocks are never touched.
    """
    if not text:
        return text

    segments = re.split(r"(```.*?```)", str(text), flags=re.DOTALL)

    for index in range(0, len(segments), 2):
        segments[index] = _humanize_text_part(segments[index])

    result = "".join(segments).strip()

    return result or str(text).strip()


# ============================================================
# DeepSeek chat request
# ============================================================

def _build_chat_payload(
    user_text: str,
    history: List[Dict[str, str]],
) -> dict:
    """
    Build one DeepSeek chat payload with recent conversation memory.

    Thinking is intentionally disabled for normal Telegram chat:
    it makes replies faster and prevents the output token budget
    from being consumed by unnecessary reasoning.
    """
    messages = [
        {
            "role": "system",
            "content": _alice_system_prompt(),
        }
    ]

    messages.extend(
        _trim_history_for_context(
            history
        )
    )

    messages.append(
        {
            "role": "user",
            "content": user_text[:4000],
        }
    )

    return {
        "model": DEEPSEEK_MODEL,
        "messages": messages,
        "thinking": {
            "type": "disabled",
        },
        # Slightly higher for more natural, less repetitive replies.
        "temperature": 0.85,
        "max_tokens": MAX_REPLY_TOKENS,
    }


class EmptyDeepSeekResponseError(Exception):
    """DeepSeek returned success but no usable assistant content."""


async def deepseek_chat(
    user_text: str,
    history: List[Dict[str, str]],
    user_id: int,
    chat_id: int,
) -> str:
    """
    Send a conversational request to DeepSeek.

    If DeepSeek returns HTTP 200 but the final message content is
    empty, retry once automatically.
    """
    if not DEEPSEEK_API_KEY:
        logger.error(
            "DEEPSEEK_API_KEY is missing."
        )

        return t("chat_offline", DEFAULT_LANGUAGE)

    clean_user_text = str(
        user_text
    ).strip()

    if not clean_user_text:
        clean_user_text = "Hi Alice."

    payload = _build_chat_payload(
        clean_user_text,
        history,
    )

    logger.info(
        "Waiting for a DeepSeek chat slot."
    )

    async with CHAT_AI_SEMAPHORE:
        logger.info(
            "DeepSeek chat slot acquired. Model: %s",
            DEEPSEEK_MODEL,
        )

        timeout = httpx.Timeout(
            connect=10.0,
            read=60.0,
            write=30.0,
            pool=10.0,
        )

        async with httpx.AsyncClient(
            timeout=timeout
        ) as client:

            for attempt in range(
                1,
                MAX_EMPTY_RESPONSE_ATTEMPTS + 1,
            ):
                try:
                    logger.info(
                        "DeepSeek chat request attempt %s/%s.",
                        attempt,
                        MAX_EMPTY_RESPONSE_ATTEMPTS,
                    )

                    # Reserve immediately before the paid API call.
                    await _reserve_ai_request(
                        user_id
                    )

                    response = await client.post(
                        DEEPSEEK_URL,
                        headers={
                            "Authorization": (
                                f"Bearer {DEEPSEEK_API_KEY}"
                            ),
                            "Content-Type": "application/json",
                        },
                        json=payload,
                    )

                    response.raise_for_status()

                    data = response.json()

                    choices = data.get(
                        "choices",
                        [],
                    )

                    if not choices:
                        logger.warning(
                            "DeepSeek returned no choices "
                            "on attempt %s/%s. Response: %s",
                            attempt,
                            MAX_EMPTY_RESPONSE_ATTEMPTS,
                            str(data)[:1000],
                        )

                        if (
                            attempt
                            < MAX_EMPTY_RESPONSE_ATTEMPTS
                        ):
                            await asyncio.sleep(
                                0.5
                            )

                            continue

                        raise EmptyDeepSeekResponseError(
                            "DeepSeek returned no choices twice."
                        )

                    first_choice = choices[0]

                    message_data = first_choice.get(
                        "message",
                        {},
                    )

                    reply = str(
                        message_data.get(
                            "content",
                            "",
                        )
                        or ""
                    ).strip()

                    finish_reason = first_choice.get(
                        "finish_reason"
                    )

                    usage = data.get(
                        "usage",
                        {}
                    )

                    await _record_ai_usage(
                        user_id=user_id,
                        chat_id=chat_id,
                        usage=usage,
                    )

                    if not reply:
                        logger.warning(
                            "DeepSeek returned empty chat content "
                            "on attempt %s/%s. "
                            "finish_reason=%r usage=%s",
                            attempt,
                            MAX_EMPTY_RESPONSE_ATTEMPTS,
                            finish_reason,
                            usage,
                        )

                        if (
                            attempt
                            < MAX_EMPTY_RESPONSE_ATTEMPTS
                        ):
                            logger.info(
                                "Retrying DeepSeek because "
                                "the successful response was empty."
                            )

                            await asyncio.sleep(
                                0.5
                            )

                            continue

                        raise EmptyDeepSeekResponseError(
                            "DeepSeek returned empty content twice."
                        )

                    logger.info(
                        "DeepSeek chat completed successfully. "
                        "attempt=%s finish_reason=%r",
                        attempt,
                        finish_reason,
                    )

                    return _humanize_reply(reply)

                except httpx.HTTPStatusError as exc:
                    logger.error(
                        "DeepSeek chat HTTP error %s: %s",
                        exc.response.status_code,
                        exc.response.text[:1000],
                    )

                    raise

                except httpx.TimeoutException:
                    logger.error(
                        "DeepSeek chat request timed out "
                        "on attempt %s/%s.",
                        attempt,
                        MAX_EMPTY_RESPONSE_ATTEMPTS,
                    )

                    raise

                except Exception:
                    logger.exception(
                        "Unexpected DeepSeek chat error "
                        "on attempt %s/%s.",
                        attempt,
                        MAX_EMPTY_RESPONSE_ATTEMPTS,
                    )

                    raise

    raise EmptyDeepSeekResponseError(
        "DeepSeek did not return a usable answer."
    )


# ============================================================
# Group-message handling
# ============================================================

def _remove_bot_mention(
    text: str,
    username: str,
) -> str:
    """
    Remove @BotUsername regardless of capitalization.
    """
    if not username:
        return text.strip()

    return re.sub(
        rf"@{re.escape(username)}",
        "",
        text,
        flags=re.IGNORECASE,
    ).strip()


async def _should_answer_in_group(
    message: types.Message,
    bot: Bot,
) -> tuple[bool, str]:
    """
    Answer in a group only when Alice is tagged or when the user
    replies directly to Alice's message.
    """
    # Cached by aiogram after the first call: no API request per message.
    me = await bot.me()

    username = (
        me.username or ""
    ).strip()

    text = message.text or ""

    mention_pattern = (
        rf"@{re.escape(username)}"
        if username
        else ""
    )

    is_mentioned = bool(
        mention_pattern
        and re.search(
            mention_pattern,
            text,
            flags=re.IGNORECASE,
        )
    )

    is_reply_to_bot = (
        message.reply_to_message is not None
        and message.reply_to_message.from_user is not None
        and message.reply_to_message.from_user.id == me.id
    )

    if not (
        is_mentioned
        or is_reply_to_bot
    ):
        return False, ""

    cleaned_text = _remove_bot_mention(
        text,
        username,
    )

    if not cleaned_text:
        cleaned_text = "Hi Alice."

    return True, cleaned_text


# ============================================================
# Telegram formatting + reply helper
# ============================================================

def _format_ai_for_telegram(
    text: str,
) -> str:
    """
    Convert the most common Markdown generated by DeepSeek into safe
    Telegram HTML.

    The raw AI output is escaped first, so arbitrary HTML from the model
    cannot be interpreted by Telegram. Only the formatting rules below
    are deliberately converted back into supported Telegram HTML tags.
    """
    raw_text = str(text or "")

    # Protect fenced code blocks before applying Markdown formatting.
    protected_blocks: list[str] = []

    def protect_code_block(
        match: re.Match,
    ) -> str:
        language = (
            match.group(1) or ""
        ).strip()

        code = (
            match.group(2) or ""
        ).strip("\n")

        escaped_code = html.escape(
            code,
            quote=False,
        )

        if language:
            # Telegram HTML does not need the language name to render the
            # code correctly, but keeping it visible is useful to users.
            escaped_language = html.escape(
                language,
                quote=False,
            )

            rendered = (
                f"<b>{escaped_language}</b>\n"
                f"<pre><code>{escaped_code}</code></pre>"
            )
        else:
            rendered = (
                f"<pre><code>{escaped_code}</code></pre>"
            )

        token = (
            f"\x00ALICE_CODE_BLOCK_{len(protected_blocks)}\x00"
        )

        protected_blocks.append(
            rendered
        )

        return token

    raw_text = re.sub(
        r"```([^\n`]*)\n?(.*?)```",
        protect_code_block,
        raw_text,
        flags=re.DOTALL,
    )

    # Protect inline code as well, otherwise characters inside code could
    # accidentally be treated as bold or italic Markdown.
    protected_inline: list[str] = []

    def protect_inline_code(
        match: re.Match,
    ) -> str:
        code = match.group(1) or ""

        rendered = (
            "<code>"
            + html.escape(
                code,
                quote=False,
            )
            + "</code>"
        )

        token = (
            f"\x00ALICE_INLINE_CODE_{len(protected_inline)}\x00"
        )

        protected_inline.append(
            rendered
        )

        return token

    raw_text = re.sub(
        r"`([^`\n]+)`",
        protect_inline_code,
        raw_text,
    )

    # Escape everything else first.
    safe_text = html.escape(
        raw_text,
        quote=False,
    )

    # Markdown headings -> bold Telegram headings.
    safe_text = re.sub(
        r"(?m)^\s{0,3}#{1,6}\s+(.+?)\s*$",
        r"<b>\1</b>",
        safe_text,
    )

    # **bold**
    safe_text = re.sub(
        r"\*\*(.+?)\*\*",
        r"<b>\1</b>",
        safe_text,
        flags=re.DOTALL,
    )

    # __bold__
    safe_text = re.sub(
        r"__(.+?)__",
        r"<b>\1</b>",
        safe_text,
        flags=re.DOTALL,
    )

    # ~~strikethrough~~
    safe_text = re.sub(
        r"~~(.+?)~~",
        r"<s>\1</s>",
        safe_text,
        flags=re.DOTALL,
    )

    # *italic* -- keep it on one line to avoid swallowing paragraphs.
    safe_text = re.sub(
        r"(?<!\*)\*([^*\n]+)\*(?!\*)",
        r"<i>\1</i>",
        safe_text,
    )

    # _italic_ -- avoid underscores that are part of normal identifiers.
    safe_text = re.sub(
        r"(?<![\w_])_([^_\n]+)_(?![\w_])",
        r"<i>\1</i>",
        safe_text,
    )

    # Restore protected inline code.
    for index, rendered in enumerate(
        protected_inline
    ):
        safe_text = safe_text.replace(
            f"\x00ALICE_INLINE_CODE_{index}\x00",
            rendered,
        )

    # Restore protected fenced code blocks.
    for index, rendered in enumerate(
        protected_blocks
    ):
        safe_text = safe_text.replace(
            f"\x00ALICE_CODE_BLOCK_{index}\x00",
            rendered,
        )

    return safe_text.strip()


async def _send_with_retry(
    message: types.Message,
    text: str,
):
    """
    Convert Alice's Markdown-style output to Telegram HTML and send it.
    """
    safe_text = _format_ai_for_telegram(
        text
    )

    # Never attempt to send a completely empty message.
    if not safe_text:
        safe_text = "🥱"

    for attempt in range(
        1,
        6,
    ):
        try:
            return await message.reply(
                safe_text,
                parse_mode="HTML",
            )

        except TelegramRetryAfter as exc:
            wait_seconds = (
                int(exc.retry_after) + 1
            )

            logger.warning(
                "Telegram rate limit. "
                "Retry %s/5 in %s seconds.",
                attempt,
                wait_seconds,
            )

            await asyncio.sleep(
                wait_seconds
            )

        except Exception:
            logger.exception(
                "Failed to send Alice chat response."
            )

            raise

    return await message.reply(
        safe_text,
        parse_mode="HTML",
    )


# ============================================================
# Main text-message handler
# ============================================================

@router.message(
    F.text
    & ~F.text.startswith("/")
)
async def alice_chat(
    message: types.Message,
    bot: Bot,
) -> None:
    if (
        not message.text
        or not message.from_user
    ):
        return

    user_id = message.from_user.id
    chat_id = message.chat.id

    # --------------------------------------------------------
    # Groups and supergroups
    # --------------------------------------------------------

    if message.chat.type in (
        ChatType.GROUP,
        ChatType.SUPERGROUP,
    ):
        (
            should_answer,
            cleaned_text,
        ) = await _should_answer_in_group(
            message,
            bot,
        )

        if not should_answer:
            return

        if not _cooldown_ok(
            user_id,
            GROUP_COOLDOWN_SECONDS,
        ):
            return

        prompt = cleaned_text

    # --------------------------------------------------------
    # Private chats
    # --------------------------------------------------------

    elif message.chat.type == ChatType.PRIVATE:
        if not _cooldown_ok(
            user_id,
            PRIVATE_COOLDOWN_SECONDS,
        ):
            return

        prompt = message.text.strip()

    else:
        return

    # --------------------------------------------------------
    # Plain reply to a load message: point to /change instead of
    # letting the AI pretend it edited something. Costs no AI tokens.
    # --------------------------------------------------------

    replied = message.reply_to_message

    if (
        replied is not None
        and replied.from_user is not None
        and replied.from_user.id == (await bot.me()).id
        and await is_load_message(chat_id, replied.message_id)
    ):
        await _send_with_retry(
            message,
            t("change_hint", await lang_for(message)),
        )
        return

    # --------------------------------------------------------
    # Creator questions
    # --------------------------------------------------------

    # This response is local and costs zero DeepSeek tokens, so it can stay
    # available even when the user does not have Pro.
    if _is_creator_question(
        prompt
    ):
        reply = _creator_response(
            prompt
        )

        await _send_with_retry(
            message,
            reply,
        )

        return

    # --------------------------------------------------------
    # Paid AI-chat access check
    # --------------------------------------------------------

    lang = await lang_for(message)

    if not await _has_ai_chat_access(
        user_id
    ):
        logger.warning(
            "Blocked non-Pro AI chat request for user=%s chat=%s.",
            user_id,
            chat_id,
        )

        await _send_with_retry(
            message,
            _pro_required_text(
                lang
            ),
        )

        return

    # --------------------------------------------------------
    # Load recent 24-hour conversation memory
    # --------------------------------------------------------

    history = await load_chat_history(
        tg_user_id=user_id,
        chat_id=chat_id,
    )

    logger.info(
        "Loaded %s memory message(s) for user=%s chat=%s.",
        len(history),
        user_id,
        chat_id,
    )

    # --------------------------------------------------------
    # Normal Alice chat
    # --------------------------------------------------------

    try:
        reply = await deepseek_chat(
            prompt,
            history,
            user_id=user_id,
            chat_id=chat_id,
        )

        # Send first. If Telegram delivery fails, do not save a reply
        # that the user never actually received.
        await _send_with_retry(
            message,
            reply,
        )

        await save_chat_exchange(
            tg_user_id=user_id,
            chat_id=chat_id,
            user_text=prompt,
            assistant_text=reply,
        )

    except ChatRateLimitError as exc:
        logger.warning(
            "AI chat protection blocked user=%s chat=%s "
            "scope=%s retry_after=%ss.",
            user_id,
            chat_id,
            exc.scope,
            exc.retry_after,
        )

        await _send_with_retry(
            message,
            _rate_limit_text(
                lang,
                exc,
            ),
        )

    except EmptyDeepSeekResponseError:
        logger.warning(
            "DeepSeek returned no usable chat answer "
            "for user=%s chat=%s.",
            user_id,
            chat_id,
        )

        await _send_with_retry(
            message,
            t("chat_empty", lang),
        )

    except httpx.HTTPStatusError as exc:
        status_code = (
            exc.response.status_code
        )

        if status_code == 429:
            error_reply = t("chat_busy", lang)

        else:
            # 400 / 401 / 403 / 5xx: details are in the logs,
            # users only need a calm message.
            logger.error(
                "DeepSeek chat failed with HTTP %s.",
                status_code,
            )

            error_reply = t("chat_broken", lang)

        await _send_with_retry(
            message,
            error_reply,
        )

    except httpx.TimeoutException:
        await _send_with_retry(
            message,
            t("chat_timeout", lang),
        )

    except Exception:
        logger.exception(
            "Alice chat handler failed."
        )

        await _send_with_retry(
            message,
            t("chat_broken", lang),
        )
