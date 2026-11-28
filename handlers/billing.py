import logging
from datetime import date, datetime, timedelta
from typing import Optional

from aiogram import F, Router, types
from aiogram.filters import Command
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    PreCheckoutQuery,
)
from sqlalchemy import select

from database.connection import AsyncSessionLocal
from config import FREE_TRIAL_RCS, REFERRAL_BONUS_DAYS
from database.models import Payment, User
from utils.i18n import lang_for, t


logger = logging.getLogger("LazyAlice.Billing")
router = Router()


# ============================================================
# Plan configuration
# ============================================================

# Telegram Stars plans: invoice payload -> (days, price in Stars).
# "pro_sub_30d" is the original payload: invoices already sent to users
# before this update stay payable.
STARS_PLANS = {
    "pro_sub_30d": (30, 150),
    "pro_sub_60d": (60, 250),
    "pro_sub_90d": (90, 400),
}

# Kept for compatibility (the 30-day plan).
PRO_PLAN_PAYLOAD = "pro_sub_30d"
PRO_PLAN_DAYS, PRO_PLAN_PRICE_STARS = STARS_PLANS[PRO_PLAN_PAYLOAD]


def _plan_for(payload: str, currency: str, amount: int) -> Optional[int]:
    """
    Return the number of days for a valid Stars invoice, else None.
    Payload, currency AND exact amount must all match one plan.
    """
    plan = STARS_PLANS.get(payload)

    if plan is None or currency != "XTR":
        return None

    days, price = plan

    return days if amount == price else None


def _normalize_datetime(
    value: Optional[datetime],
) -> Optional[datetime]:
    """
    Convert timezone-aware database values to naive datetime values.

    The current User model stores expiry_date as a normal DateTime.
    """
    if value is None:
        return None

    if value.tzinfo is not None:
        return value.replace(tzinfo=None)

    return value


# ============================================================
# Plans and invoice
# ============================================================

@router.message(Command("plans"))
async def show_plans(
    message: types.Message,
    lang: Optional[str] = None,
) -> None:
    # When opened from a button, the caller passes the user's language
    # (message.from_user is the bot in that case).
    if lang is None:
        lang = await lang_for(message)

    plan_details = t(
        "plans_text",
        lang,
        s30=STARS_PLANS["pro_sub_30d"][1],
        s60=STARS_PLANS["pro_sub_60d"][1],
        s90=STARS_PLANS["pro_sub_90d"][1],
        ref_days=REFERRAL_BONUS_DAYS,
    )

    # One button per Stars plan; tapping opens that plan's invoice.
    rows = [
        [
            InlineKeyboardButton(
                text=t("btn_stars_plan", lang, days=days, stars=price),
                callback_data=f"buy_stars:{payload}",
            )
        ]
        for payload, (days, price) in STARS_PLANS.items()
    ]

    rows.append(
        [
            InlineKeyboardButton(
                text=t("btn_send_receipt", lang),
                url="https://t.me/lazyalice_admin",
            )
        ]
    )

    await message.answer(
        plan_details,
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


async def send_stars_invoice(
    message: types.Message,
    payload: str,
    lang: str,
) -> None:
    days, price = STARS_PLANS[payload]

    await message.answer_invoice(
        title=t("invoice_title", lang),
        description=t("invoice_desc", lang, days=days),
        payload=payload,

        # Empty provider token is used by aiogram for Stars.
        provider_token="",

        currency="XTR",
        prices=[
            LabeledPrice(
                label=t("invoice_label", lang, days=days),
                amount=price,
            )
        ],
        start_parameter=f"pro-{days}d",
        reply_markup=InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=t("btn_pay_stars", lang, stars=price),
                        pay=True,
                    )
                ]
            ]
        ),
        protect_content=True,
    )


@router.callback_query(F.data.startswith("buy_stars:"))
async def on_choose_stars_plan(
    callback: types.CallbackQuery,
) -> None:
    payload = callback.data.split(":", 1)[1]

    if payload not in STARS_PLANS or not callback.message:
        await callback.answer()
        return

    await send_stars_invoice(
        callback.message,
        payload,
        await lang_for(callback),
    )

    await callback.answer()


# ============================================================
# Pre-checkout validation
# ============================================================

@router.pre_checkout_query()
async def process_pre_checkout(
    query: PreCheckoutQuery,
) -> None:
    """
    Validate the invoice before allowing Telegram to complete payment.
    """
    is_valid = _plan_for(
        query.invoice_payload,
        query.currency,
        query.total_amount,
    ) is not None

    if not is_valid:
        logger.error(
            "Rejected invalid pre-checkout request: "
            "user=%s payload=%r currency=%r amount=%r",
            query.from_user.id,
            query.invoice_payload,
            query.currency,
            query.total_amount,
        )

        await query.answer(
            ok=False,
            error_message=(
                "This invoice is invalid or has expired. "
                "Please return to the bot and use /plans again."
            ),
        )

        return

    logger.info(
        "Pre-checkout approved: user=%s payload=%s amount=%s %s",
        query.from_user.id,
        query.invoice_payload,
        query.total_amount,
        query.currency,
    )

    await query.answer(
        ok=True,
    )


# ============================================================
# Successful Stars payment
# ============================================================

@router.message(F.successful_payment)
async def on_successful_payment(
    message: types.Message,
) -> None:
    """
    Automatically create or update the user after a valid Stars payment.
    """
    payment = message.successful_payment

    if not payment or not message.from_user:
        logger.error(
            "Successful payment handler received incomplete message."
        )
        return

    tg_id = message.from_user.id
    lang = await lang_for(message)

    logger.info(
        "Successful Stars payment received: "
        "user=%s payload=%s currency=%s amount=%s charge_id=%s",
        tg_id,
        payment.invoice_payload,
        payment.currency,
        payment.total_amount,
        payment.telegram_payment_charge_id,
    )

    # Never activate Pro for an unexpected invoice.
    plan_days = _plan_for(
        payment.invoice_payload,
        payment.currency,
        payment.total_amount,
    )

    if plan_days is None:
        logger.error(
            "Payment received with invalid invoice information: "
            "user=%s payload=%r currency=%r amount=%r",
            tg_id,
            payment.invoice_payload,
            payment.currency,
            payment.total_amount,
        )

        await message.answer(
            t("pay_verify_problem", lang),
            parse_mode="HTML",
        )

        return

    now = datetime.utcnow()

    try:
        async with AsyncSessionLocal() as session:
            async with session.begin():
                result = await session.execute(
                    select(User)
                    .where(User.tg_id == tg_id)
                    .with_for_update()
                )

                user = result.scalar_one_or_none()

                # Critical fix:
                # Create the user when no database row exists.
                if user is None:
                    user = User(
                        tg_id=tg_id,
                        username=message.from_user.username,
                        weekly_requests=0,
                        last_request_date=date.today(),
                        is_pro=False,
                    )

                    session.add(user)

                    logger.info(
                        "Created missing database user during payment: %s",
                        tg_id,
                    )

                else:
                    # Update the latest Telegram username.
                    user.username = message.from_user.username

                current_expiry = _normalize_datetime(
                    user.expiry_date
                )

                # Extend an active subscription instead of discarding
                # the remaining paid days.
                if (
                    user.is_pro
                    and current_expiry
                    and current_expiry > now
                ):
                    expire_at = (
                        current_expiry
                        + timedelta(days=plan_days)
                    )

                else:
                    expire_at = (
                        now
                        + timedelta(days=plan_days)
                    )

                user.is_pro = True
                user.expiry_date = expire_at

        logger.info(
            "Pro subscription activated: user=%s days=%s expiry=%s charge_id=%s",
            tg_id,
            plan_days,
            expire_at.isoformat(),
            payment.telegram_payment_charge_id,
        )

    except Exception:
        logger.exception(
            "Database activation failed after successful payment: "
            "user=%s charge_id=%s",
            tg_id,
            payment.telegram_payment_charge_id,
        )

        await message.answer(
            t("pay_activation_failed", lang),
            parse_mode="HTML",
        )

        return

    # Revenue log for admin stats. Separate from activation on purpose:
    # a logging problem must never undo a successful activation.
    await record_payment(
        tg_id,
        amount=payment.total_amount,
        currency="XTR",
        days=plan_days,
        charge_id=payment.telegram_payment_charge_id,
    )

    success_text = t(
        "pay_success",
        lang,
        amount=payment.total_amount,
        expiry=expire_at.strftime("%d.%m.%Y"),
    )

    await message.answer(
        success_text,
        parse_mode="HTML",
    )


# ============================================================
# Subscription status
# ============================================================

@router.message(Command("status"))
async def check_status(
    message: types.Message,
) -> None:
    if not message.from_user:
        return

    tg_id = message.from_user.id
    now = datetime.utcnow()
    lang = await lang_for(message)

    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(User).where(
                User.tg_id == tg_id
            )
        )

        user = result.scalar_one_or_none()

        if not user:
            await message.answer(
                t("status_none", lang),
                parse_mode="HTML",
            )
            return

        expiry = _normalize_datetime(
            user.expiry_date
        )

        if (
            user.is_pro
            and expiry
            and expiry > now
        ):
            status = t(
                "status_pro",
                lang,
                expiry=expiry.strftime("%d.%m.%Y"),
            )

        elif (
            user.is_pro
            and expiry
            and expiry <= now
        ):
            user.is_pro = False
            await session.commit()

            status = t("status_expired", lang)

        else:
            status = t(
                "status_free",
                lang,
                left=max(
                    FREE_TRIAL_RCS - int(user.free_rcs_used or 0),
                    0,
                ),
                total=FREE_TRIAL_RCS,
            )

    await message.answer(
        t("status_header", lang) + status,
        parse_mode="HTML",
    )


# ============================================================
# Revenue log
# ============================================================

async def record_payment(
    tg_id: int,
    amount: int,
    currency: str,
    days: int,
    charge_id: Optional[str] = None,
) -> None:
    """
    Store one payment / manual activation for admin revenue stats and
    remember when the user paid for the first time (trial conversion).
    Never raises.
    """
    try:
        async with AsyncSessionLocal() as session:
            session.add(
                Payment(
                    tg_user_id=tg_id,
                    amount=int(amount or 0),
                    currency=currency,
                    days=days,
                    charge_id=charge_id,
                )
            )

            result = await session.execute(
                select(User).where(User.tg_id == tg_id)
            )
            user = result.scalar_one_or_none()

            if user is not None and user.first_paid_at is None:
                user.first_paid_at = datetime.utcnow()

            await session.commit()

    except Exception:
        logger.exception(
            "Could not record payment for user %s.",
            tg_id,
        )
