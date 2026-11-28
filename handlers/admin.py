import os
import asyncio
from datetime import datetime, timedelta

from aiogram import Router, types, F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiogram.types import FSInputFile
from sqlalchemy import select, update, func

from database.connection import AsyncSessionLocal
from database.models import LoadRecord, Payment, User, UserActivity
from handlers.billing import record_payment
from services.accounts import extend_pro
from utils.i18n import get_user_lang, t
from config import ADMIN_IDS, FREE_TRIAL_RCS

router = Router()

# Day options for manual Pro activation in the admin panel.
# 7 = promo / compensation, 30 / 60 / 90 = 1, 2, 3 months paid by card.
MANUAL_PRO_DAYS = (7, 30, 60, 90)

# 1. State Management
class AdminStates(StatesGroup):
    waiting_for_search_query = State()
    waiting_for_broadcast_content = State()

@router.message(Command("admin_panel"))
async def admin_panel_root(message: types.Message):
    """The main entry point for the boss. 💅"""
    if message.from_user.id not in ADMIN_IDS:
        return await message.reply("💅 Nice try, honey. You aren't my boss.")

    builder = InlineKeyboardBuilder()
    builder.row(types.InlineKeyboardButton(text="🔍 Search User", callback_data="admin_search"))
    builder.row(types.InlineKeyboardButton(text="📢 Broadcast", callback_data="admin_broadcast"))
    builder.row(types.InlineKeyboardButton(text="📊 Stats", callback_data="admin_stats"))
    builder.row(types.InlineKeyboardButton(text="💾 Download DB", callback_data="admin_download_db"))

    await message.answer(
        "🛠 <b>Alice's High-Level Control</b>\n\nHow do you want to manage your empire today? 🥱",
        reply_markup=builder.as_markup(),
        parse_mode="HTML"
    )

@router.callback_query(F.data == "admin_cancel")
async def cancel_admin_action(callback: types.CallbackQuery, state: FSMContext):
    """Alice stops what she's doing 🙄"""
    await state.clear()
    await callback.message.edit_text("🔄 <b>Action cancelled.</b> Back to the panel. 💅", parse_mode="HTML")
    
    # Re-show the panel
    builder = InlineKeyboardBuilder()
    builder.row(types.InlineKeyboardButton(text="🔍 Search User", callback_data="admin_search"))
    builder.row(types.InlineKeyboardButton(text="📢 Broadcast", callback_data="admin_broadcast"))
    builder.row(types.InlineKeyboardButton(text="📊 Stats", callback_data="admin_stats"))
    builder.row(types.InlineKeyboardButton(text="💾 Download DB", callback_data="admin_download_db"))
    await callback.message.answer(
        "🛠 <b>Alice's High-Level Control</b>",
        reply_markup=builder.as_markup(),
        parse_mode="HTML"
    )

# --- DATABASE BACKUP --- 💾
@router.callback_query(F.data == "admin_download_db")
async def download_db_file(callback: types.CallbackQuery):
    """Alice packs up her memory for the boss. 🥱"""
    if callback.from_user.id not in ADMIN_IDS:
        return await callback.answer("💅 Hands off.")

    db_path = "bot_database.db" 
    
    if os.path.exists(db_path):
        await callback.message.answer_document(
            document=FSInputFile(db_path),
            caption=f"💾 <b>Database Backup</b>\nGenerated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n\nKeep this safe, Ali. 💅"
        )
    else:
        await callback.message.answer("🙄 No local .db file found. Check your Railway volume settings.")
    
    await callback.answer()

# --- BROADCAST --- 📢
@router.callback_query(F.data == "admin_broadcast")
async def start_broadcast(callback: types.CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMIN_IDS:
        return await callback.answer("💅 Hands off.")

    builder = InlineKeyboardBuilder()
    builder.row(types.InlineKeyboardButton(text="❌ Cancel", callback_data="admin_cancel"))

    await callback.message.answer(
        "📣 <b>Broadcast Mode</b>\n\nSend me <b>ANYTHING</b> (Text, Photo, or Video). "
        "I will copy it to everyone immediately! 💅",
        parse_mode="HTML",
        reply_markup=builder.as_markup()
    )
    await state.set_state(AdminStates.waiting_for_broadcast_content)
    await callback.answer()

@router.message(AdminStates.waiting_for_broadcast_content)
async def execute_broadcast(message: types.Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        await state.clear()
        return

    status_msg = await message.answer("🚀 <b>Starting Broadcast...</b> 💅")
    
    async with AsyncSessionLocal() as session:
        result = await session.execute(select(User.tg_id))
        user_ids = result.scalars().all()

    success_count = 0
    fail_count = 0

    for uid in user_ids:
        try:
            await message.copy_to(chat_id=uid)
            success_count += 1
            if success_count % 30 == 0:
                await asyncio.sleep(1.0)
        except Exception:
            fail_count += 1
    
    await status_msg.delete()
    await message.answer(
        f"🏁 <b>Broadcast Finished!</b>\n\n✅ Delivered: <b>{success_count}</b>\n❌ Failed: <b>{fail_count}</b>\n\n🥱💅",
        parse_mode="HTML"
    )
    await state.clear()

# --- SEARCH & PRO GRANT --- 🔍
@router.callback_query(F.data == "admin_search")
async def start_search(callback: types.CallbackQuery, state: FSMContext):
    if callback.from_user.id not in ADMIN_IDS:
        return await callback.answer("💅 Hands off.")

    builder = InlineKeyboardBuilder()
    builder.row(types.InlineKeyboardButton(text="❌ Cancel", callback_data="admin_cancel"))

    await callback.message.answer(
        "⌨️ <b>Send me their Telegram ID or @Username:</b>", 
        parse_mode="HTML",
        reply_markup=builder.as_markup()
    )
    await state.set_state(AdminStates.waiting_for_search_query)
    await callback.answer()

@router.message(AdminStates.waiting_for_search_query)
async def process_admin_search(message: types.Message, state: FSMContext):
    if message.from_user.id not in ADMIN_IDS:
        await state.clear()
        return

    query = (message.text or "").replace("@", "").strip()
    
    async with AsyncSessionLocal() as session:
        if query.isdigit():
            stmt = select(User).where(User.tg_id == int(query))
        else:
            stmt = select(User).where(User.username.ilike(query))
        
        result = await session.execute(stmt)
        user = result.scalar_one_or_none()

    if not user:
        return await message.answer("🤷‍♂️ <b>User not found.</b> Try an ID or type /admin_panel. 🥱", parse_mode="HTML")

    builder = InlineKeyboardBuilder()
    status_text = "PRO ✅" if user.is_pro else "FREE 🆓"
    
    # GRANT PRO 30 DAYS BUTTON
    # Manual Pro options: 2 buttons per row (7 / 30, then 60 / 90).
    builder.row(
        *[
            types.InlineKeyboardButton(
                text=f"💎 +{days} days",
                callback_data=f"setpro_{user.tg_id}_{days}",
            )
            for days in MANUAL_PRO_DAYS[:2]
        ]
    )
    builder.row(
        *[
            types.InlineKeyboardButton(
                text=f"💎 +{days} days",
                callback_data=f"setpro_{user.tg_id}_{days}",
            )
            for days in MANUAL_PRO_DAYS[2:]
        ]
    )
    builder.row(types.InlineKeyboardButton(text="🔙 Back", callback_data="admin_cancel"))

    await message.answer(
        f"👤 <b>User Found:</b>\n"
        f"ID: <code>{user.tg_id}</code>\n"
        f"User: @{user.username if user.username else 'N/A'}\n"
        f"Status: <b>{status_text}</b>\n"
        f"Expire Date: <b>{user.expiry_date.strftime('%d.%m.%Y') if user.expiry_date else 'N/A'}</b>",
        reply_markup=builder.as_markup(),
        parse_mode="HTML"
    )
    await state.clear()

@router.callback_query(F.data.startswith("setpro_"))
async def execute_pro_grant(callback: types.CallbackQuery):
    """Alice grants Pro for the chosen number of days 💅"""
    if callback.from_user.id not in ADMIN_IDS:
        return await callback.answer("💅 Hands off.")

    data = callback.data.split("_")

    try:
        user_id = int(data[1])
        days = int(data[2])
    except (IndexError, ValueError):
        return await callback.answer("🙄 Invalid button.", show_alert=True)

    if days not in MANUAL_PRO_DAYS:
        return await callback.answer("🙄 Invalid number of days.", show_alert=True)
    
    # Extend from the current expiry if Pro is still active, so a user
    # who renews early never loses already-paid days (same as Stars).
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(User).where(User.tg_id == user_id)
        )
        user = result.scalar_one_or_none()

        if user is None:
            return await callback.answer("🤷‍♂️ User not found.", show_alert=True)

        expire_at = extend_pro(user, days)
        await session.commit()

    await record_payment(
        user_id,
        amount=0,
        currency="MANUAL",
        days=days,
    )

    await callback.answer(
        f"✅ User {user_id}: +{days} days Pro.\n"
        f"Valid until {expire_at.strftime('%d.%m.%Y')}",
        show_alert=True,
    )
    
    # Notify user of manual activation
    try:
        lang = await get_user_lang(user_id)
        await callback.bot.send_message(
            user_id,
            t(
                "pay_manual_confirmed",
                lang,
                days=days,
                expiry=expire_at.strftime('%d.%m.%Y'),
            ),
            parse_mode="HTML"
        )
    except Exception:
        pass

async def _count(session, stmt) -> int:
    result = await session.execute(stmt)
    return int(result.scalar() or 0)


@router.callback_query(F.data == "admin_stats")
async def show_stats(callback: types.CallbackQuery):
    if callback.from_user.id not in ADMIN_IDS:
        return await callback.answer("💅 Hands off.")

    now = datetime.utcnow()
    today = now.date()
    week_ago = now - timedelta(days=7)
    month_ago = now - timedelta(days=30)

    async with AsyncSessionLocal() as session:
        total_users = await _count(session, select(func.count(User.id)))
        new_today = await _count(
            session,
            select(func.count(User.id)).where(
                User.created_at >= datetime(today.year, today.month, today.day)
            ),
        )
        new_7d = await _count(
            session, select(func.count(User.id)).where(User.created_at >= week_ago)
        )

        dau = await _count(
            session,
            select(func.count(UserActivity.id)).where(UserActivity.day == today),
        )
        wau = await _count(
            session,
            select(func.count(func.distinct(UserActivity.tg_user_id))).where(
                UserActivity.day >= (today - timedelta(days=6))
            ),
        )

        pro_active = await _count(
            session,
            select(func.count(User.id)).where(
                User.is_pro.is_(True), User.expiry_date > now
            ),
        )

        trial_started = await _count(
            session, select(func.count(User.id)).where(User.free_rcs_used > 0)
        )
        trial_finished = await _count(
            session, select(func.count(User.id)).where(User.free_rcs_used >= FREE_TRIAL_RCS)
        )
        trial_converted = await _count(
            session,
            select(func.count(User.id)).where(
                User.free_rcs_used > 0, User.first_paid_at.is_not(None)
            ),
        )
        paying_users = await _count(
            session,
            select(func.count(User.id)).where(User.first_paid_at.is_not(None)),
        )

        referred = await _count(
            session, select(func.count(User.id)).where(User.referred_by.is_not(None))
        )
        referral_rewards = await _count(
            session,
            select(func.count(User.id)).where(User.referral_rewarded.is_(True)),
        )

        stars_total = await _count(
            session,
            select(func.coalesce(func.sum(Payment.amount), 0)).where(
                Payment.currency == "XTR"
            ),
        )
        stars_30d = await _count(
            session,
            select(func.coalesce(func.sum(Payment.amount), 0)).where(
                Payment.currency == "XTR", Payment.created_at >= month_ago
            ),
        )
        star_payments_30d = await _count(
            session,
            select(func.count(Payment.id)).where(
                Payment.currency == "XTR", Payment.created_at >= month_ago
            ),
        )
        manual_30d = await _count(
            session,
            select(func.count(Payment.id)).where(
                Payment.currency == "MANUAL", Payment.created_at >= month_ago
            ),
        )

        rcs_today = await _count(
            session,
            select(func.count(LoadRecord.id)).where(
                LoadRecord.created_at >= datetime(today.year, today.month, today.day)
            ),
        )
        rcs_7d = await _count(
            session,
            select(func.count(LoadRecord.id)).where(LoadRecord.created_at >= week_ago),
        )
        photo_rcs_7d = await _count(
            session,
            select(func.count(LoadRecord.id)).where(
                LoadRecord.created_at >= week_ago, LoadRecord.source == "photo"
            ),
        )

    conversion = (
        f"{trial_converted / trial_started * 100:.1f}%" if trial_started else "N/A"
    )

    text = (
        "📊 <b>Lazy Alice Stats</b>\n\n"
        "👥 <b>Users</b>\n"
        f"Total: <b>{total_users}</b>  •  New today: <b>{new_today}</b>  •  "
        f"New 7d: <b>{new_7d}</b>\n"
        f"Active today (DAU): <b>{dau}</b>  •  Active 7d (WAU): <b>{wau}</b>\n\n"
        "💎 <b>Subscriptions</b>\n"
        f"Pro active now: <b>{pro_active}</b>\n"
        f"Ever paid: <b>{paying_users}</b>\n\n"
        "🎁 <b>Free trial</b>\n"
        f"Started: <b>{trial_started}</b>  •  Used all: <b>{trial_finished}</b>\n"
        f"Trial → paid: <b>{trial_converted}</b> (<b>{conversion}</b>)\n\n"
        "🤝 <b>Referrals</b>\n"
        f"Joined by invite: <b>{referred}</b>  •  Bonuses given: <b>{referral_rewards}</b>\n\n"
        "⭐ <b>Revenue</b>\n"
        f"Stars last 30d: <b>{stars_30d}</b> ({star_payments_30d} payments)\n"
        f"Stars all time: <b>{stars_total}</b>\n"
        f"Manual activations 30d: <b>{manual_30d}</b>\n\n"
        "📄 <b>Rate Confirmations</b>\n"
        f"Today: <b>{rcs_today}</b>  •  7d: <b>{rcs_7d}</b> "
        f"(photos: {photo_rcs_7d})\n\n"
        "<i>Revenue and DAU are counted from this update onward.</i>"
    )

    await callback.message.answer(text, parse_mode="HTML")
    await callback.answer()
