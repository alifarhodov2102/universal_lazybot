"""
Account helpers for the growth features:
free trial, Pro extension, referral bonuses and load history.

Nothing in this module changes how Rate Confirmations are extracted
or rendered. It only reads the already-extracted data dictionary.
"""

import html
import logging
import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from aiogram import Bot
from sqlalchemy import func, select, update

from config import ADMIN_IDS, FREE_TRIAL_RCS, REFERRAL_BONUS_DAYS
from database.connection import AsyncSessionLocal
from database.models import LoadRecord, User
from services.renderer import _parse_number
from utils.i18n import get_user_lang, t


logger = logging.getLogger("LazyAlice.Accounts")


# ============================================================
# Small helpers
# ============================================================

def normalize_dt(value: Optional[datetime]) -> Optional[datetime]:
    if value is None:
        return None

    if getattr(value, "tzinfo", None) is not None:
        return value.replace(tzinfo=None)

    return value


def fmt_date(value: Optional[datetime]) -> str:
    return value.strftime("%d.%m.%Y") if value else "N/A"


def is_active_pro(user: Optional[User], now: Optional[datetime] = None) -> bool:
    if not user or not user.is_pro:
        return False

    expiry = normalize_dt(user.expiry_date)
    now = now or datetime.utcnow()

    return bool(expiry and expiry > now)


def extend_pro(user: User, days: int, now: Optional[datetime] = None) -> datetime:
    """
    Add Pro days. An active subscription is extended from its current
    expiry, so the user never loses already-paid days.
    """
    now = now or datetime.utcnow()
    current_expiry = normalize_dt(user.expiry_date)

    if user.is_pro and current_expiry and current_expiry > now:
        new_expiry = current_expiry + timedelta(days=days)
    else:
        new_expiry = now + timedelta(days=days)

    user.is_pro = True
    user.expiry_date = new_expiry

    return new_expiry


async def ensure_user(tg_user) -> None:
    """
    Create the users row if it does not exist yet (for people who send
    an RC before pressing /start).
    """
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(User.id).where(User.tg_id == tg_user.id)
        )

        if result.scalar_one_or_none() is not None:
            return

        session.add(
            User(
                tg_id=tg_user.id,
                username=tg_user.username,
                weekly_requests=0,
                last_request_date=date.today(),
                free_rcs_used=0,
            )
        )

        try:
            await session.commit()
        except Exception:
            # Another handler created the same user at the same moment.
            await session.rollback()


# ============================================================
# Free trial
# ============================================================

async def get_access(tg_id: int) -> Tuple[str, int]:
    """
    Returns (access, free_rcs_used)
        access = "pro" | "trial" | "none"

    "trial" means the user still has free RCs left (before counting
    files that are currently waiting in the queue).
    """
    if tg_id in ADMIN_IDS:
        return "pro", 0

    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(User).where(User.tg_id == tg_id)
        )
        user = result.scalar_one_or_none()

    if user is None:
        return "trial", 0

    if is_active_pro(user):
        return "pro", int(user.free_rcs_used or 0)

    used = int(user.free_rcs_used or 0)

    if used < FREE_TRIAL_RCS:
        return "trial", used

    return "none", used


async def consume_free_rc(tg_id: int) -> int:
    """
    Count one successfully processed free RC. Returns the new total.
    """
    async with AsyncSessionLocal() as session:
        await session.execute(
            update(User)
            .where(User.tg_id == tg_id)
            .values(free_rcs_used=func.coalesce(User.free_rcs_used, 0) + 1)
        )
        await session.commit()

        result = await session.execute(
            select(User.free_rcs_used).where(User.tg_id == tg_id)
        )

        return int(result.scalar_one_or_none() or 0)


# ============================================================
# Referrals
# ============================================================

async def reward_referral_if_due(bot: Bot, tg_id: int, display_name: str) -> None:
    """
    Called after a user's RC was processed successfully.

    If this user joined through an invite link and the bonus was not
    given yet, both the user and the inviter receive Pro days.
    Requiring a real processed RC stops fake-account abuse.
    """
    try:
        async with AsyncSessionLocal() as session:
            async with session.begin():
                result = await session.execute(
                    select(User).where(User.tg_id == tg_id).with_for_update()
                )
                user = result.scalar_one_or_none()

                if (
                    user is None
                    or not user.referred_by
                    or user.referral_rewarded
                ):
                    return

                user.referral_rewarded = True
                user_expiry = extend_pro(user, REFERRAL_BONUS_DAYS)

                referrer_result = await session.execute(
                    select(User)
                    .where(User.tg_id == user.referred_by)
                    .with_for_update()
                )
                referrer = referrer_result.scalar_one_or_none()

                referrer_expiry = None
                referrer_id = None

                if referrer is not None:
                    referrer_expiry = extend_pro(referrer, REFERRAL_BONUS_DAYS)
                    referrer_id = referrer.tg_id

        logger.info(
            "Referral bonus given: user=%s referrer=%s days=%s",
            tg_id,
            referrer_id,
            REFERRAL_BONUS_DAYS,
        )

    except Exception:
        logger.exception("Referral reward failed for user %s.", tg_id)
        return

    try:
        lang = await get_user_lang(tg_id)
        await bot.send_message(
            tg_id,
            t(
                "referral_reward_you",
                lang,
                days=REFERRAL_BONUS_DAYS,
                expiry=fmt_date(user_expiry),
            ),
        )
    except Exception:
        logger.warning("Could not notify referred user %s.", tg_id)

    if referrer_id and referrer_expiry:
        try:
            lang = await get_user_lang(referrer_id)
            await bot.send_message(
                referrer_id,
                t(
                    "referral_reward_referrer",
                    lang,
                    name=html.escape(display_name or "Driver", quote=False),
                    days=REFERRAL_BONUS_DAYS,
                    expiry=fmt_date(referrer_expiry),
                ),
            )
        except Exception:
            logger.warning("Could not notify referrer %s.", referrer_id)


# ============================================================
# Load history
# ============================================================

_MISSING_VALUES = {"", "n/a", "na", "none", "null", "unknown", "not stated"}

_CITY_STATE_RE = re.compile(
    r"([A-Za-z][A-Za-z .'\-]{1,40}?)\s*,?\s+([A-Z]{2})\b\.?\s*(?:\d{5}(?:-\d{4})?)?\s*$"
)


def _clean(value: Any, limit: int = 255) -> Optional[str]:
    if value is None:
        return None

    text = re.sub(r"\s+", " ", str(value)).strip()

    if text.lower() in _MISSING_VALUES:
        return None

    return text[:limit]


def short_location(stop: Any) -> Optional[str]:
    """
    'Acme DC, 123 Main St, Dallas, TX 75201' -> 'Dallas, TX'
    Falls back to the last part of the address or the facility name.
    """
    if not isinstance(stop, dict):
        return None

    raw_address = stop.get("address")
    address = _clean(
        str(raw_address).replace("\n", ", ") if raw_address else None
    )

    if address:
        flat = address
        parts = [p.strip() for p in flat.split(",") if p.strip()]

        # Try "City, ST 12345" on the last two comma parts first.
        for candidate in (
            ", ".join(parts[-2:]) if len(parts) >= 2 else flat,
            flat,
        ):
            match = _CITY_STATE_RE.search(candidate)

            if match:
                city = match.group(1).strip(" ,")
                # Drop a street number glued to the city (e.g. "1200 Dallas").
                city = re.sub(r"^\d+\s+", "", city)
                return f"{city.title() if city.isupper() else city}, {match.group(2)}"[:255]

        return parts[-1][:255] if parts else None

    return _clean(stop.get("facility"))


def _positive_number(value: Any) -> Optional[float]:
    if value is None or str(value).strip().lower() in _MISSING_VALUES:
        return None

    number = _parse_number(value)

    if number is None or number <= 0:
        return None

    return round(number, 2)


async def record_load(tg_id: int, data: Dict[str, Any], source: str) -> None:
    """
    Save a short summary of a processed RC. Never raises, so it can
    never break the result the user already received.

    The same load number from the same broker within 30 days updates
    the existing row instead of counting the load twice.
    """
    try:
        if not isinstance(data, dict):
            return

        pickups = [s for s in (data.get("pickups") or []) if isinstance(s, dict)]
        deliveries = [s for s in (data.get("deliveries") or []) if isinstance(s, dict)]

        first_pickup = pickups[0] if pickups else None
        last_delivery = deliveries[-1] if deliveries else None

        values = {
            "broker": _clean(data.get("broker")),
            "load_number": _clean(data.get("load_number"), 128),
            "pickup_location": short_location(first_pickup),
            "pickup_time": _clean(first_pickup.get("time"), 128) if first_pickup else None,
            "delivery_location": short_location(last_delivery),
            "delivery_time": _clean(last_delivery.get("time"), 128) if last_delivery else None,
            "stops_count": len(pickups) + len(deliveries),
            "rate": _positive_number(data.get("rate")),
            "total_miles": _positive_number(data.get("total_miles")),
            "weight": _clean(data.get("weight"), 64),
            "source": source,
        }

        async with AsyncSessionLocal() as session:
            existing = None

            if values["load_number"]:
                cutoff = datetime.utcnow() - timedelta(days=30)

                result = await session.execute(
                    select(LoadRecord)
                    .where(
                        LoadRecord.tg_user_id == tg_id,
                        LoadRecord.load_number == values["load_number"],
                        LoadRecord.created_at >= cutoff,
                    )
                    .order_by(LoadRecord.created_at.desc())
                    .limit(1)
                )
                candidate = result.scalar_one_or_none()

                if candidate is not None and (
                    (candidate.broker or "").lower()
                    == (values["broker"] or "").lower()
                ):
                    existing = candidate

            if existing is not None:
                for key, value in values.items():
                    if value is not None:
                        setattr(existing, key, value)
            else:
                session.add(LoadRecord(tg_user_id=tg_id, **values))

            await session.commit()

    except Exception:
        logger.exception("Could not save load history for user %s.", tg_id)


async def get_loads(
    tg_id: int,
    start: Optional[datetime] = None,
    end: Optional[datetime] = None,
    limit: Optional[int] = None,
) -> List[LoadRecord]:
    async with AsyncSessionLocal() as session:
        stmt = select(LoadRecord).where(LoadRecord.tg_user_id == tg_id)

        if start is not None:
            stmt = stmt.where(LoadRecord.created_at >= start)

        if end is not None:
            stmt = stmt.where(LoadRecord.created_at < end)

        stmt = stmt.order_by(LoadRecord.created_at.desc(), LoadRecord.id.desc())

        if limit:
            stmt = stmt.limit(limit)

        result = await session.execute(stmt)

        return list(result.scalars().all())


def week_bounds(reference: Optional[datetime] = None, previous: bool = False) -> Tuple[datetime, datetime]:
    """
    Monday 00:00 UTC to next Monday 00:00 UTC.
    """
    reference = reference or datetime.utcnow()
    monday = datetime(reference.year, reference.month, reference.day) - timedelta(
        days=reference.weekday()
    )

    if previous:
        monday -= timedelta(days=7)

    return monday, monday + timedelta(days=7)


def route_label(load: LoadRecord) -> str:
    origin = load.pickup_location or "?"
    destination = load.delivery_location or "?"
    return f"{origin} → {destination}"


def money(value: Optional[float]) -> str:
    return f"${value:,.2f}" if value else "N/A"


def summarize_week(loads: List[LoadRecord]) -> Dict[str, str]:
    """
    Totals for the weekly summary. Rate per mile only uses loads that
    have both a rate and miles, so missing data never skews it.
    """
    gross = sum(l.rate for l in loads if l.rate)
    miles = sum(l.total_miles for l in loads if l.total_miles)

    paired_rate = sum(l.rate for l in loads if l.rate and l.total_miles)
    paired_miles = sum(l.total_miles for l in loads if l.rate and l.total_miles)

    rated = [l for l in loads if l.rate]
    best = max(rated, key=lambda l: l.rate) if rated else None

    best_text = "N/A"

    if best is not None:
        best_text = html.escape(f"{money(best.rate)} · {route_label(best)}", quote=False)

    return {
        "loads": str(len(loads)),
        "gross": money(gross),
        "miles": f"{miles:,.0f} mi" if miles else "N/A",
        "rpm": f"${paired_rate / paired_miles:,.2f}/mi" if paired_miles else "N/A",
        "best": best_text,
    }
