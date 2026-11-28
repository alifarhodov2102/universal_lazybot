import html
import logging
from datetime import date, datetime

from aiogram import Router, types, F
from aiogram.filters import CommandObject, CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.enums import ParseMode
from aiogram.utils.keyboard import InlineKeyboardBuilder
from sqlalchemy import select, update

from database.models import User
from database.connection import AsyncSessionLocal
from utils.states import TemplateStates
from config import FREE_TRIAL_RCS, REFERRAL_BONUS_DAYS
from services.extractor import extract_template_structure
from utils.i18n import lang_for, t


router = Router()
logger = logging.getLogger("LazyAlice.Start")


# ============================================================
# Privacy policy
# ============================================================

PRIVACY_TEXT = t("privacy_text", "en")


# ============================================================
# Helpers
# ============================================================

async def _get_or_create_user(
    message: types.Message,
) -> User:
    """
    Make sure a Telegram user exists in the database.

    This allows commands such as /set_template to work even if,
    for some reason, the user did not complete /start first.
    """
    tg_id = message.from_user.id

    async with AsyncSessionLocal() as session:
        stmt = select(User).where(
            User.tg_id == tg_id
        )

        result = await session.execute(
            stmt
        )

        user = result.scalar_one_or_none()

        if user:
            # Keep Telegram username reasonably fresh.
            current_username = message.from_user.username

            if (
                current_username
                and getattr(user, "username", None)
                != current_username
            ):
                user.username = current_username
                await session.commit()

            return user

        user = User(
            tg_id=tg_id,
            username=message.from_user.username,
            weekly_requests=0,
            last_request_date=date.today(),
        )

        session.add(user)
        await session.commit()
        await session.refresh(user)

        return user


# ============================================================
# /start
# ============================================================

@router.message(CommandStart())
async def cmd_start(
    message: types.Message,
    command: CommandObject = None,
):
    """
    Alice greets the user and checks subscription status.

    Invite links look like: https://t.me/<bot>?start=ref_<telegram_id>
    """
    if not message.from_user:
        return

    tg_id = message.from_user.id
    lang = await lang_for(message)

    referrer_id = None
    start_args = (command.args or "").strip() if command else ""

    if start_args.startswith("ref_"):
        try:
            referrer_id = int(start_args[4:])
        except ValueError:
            referrer_id = None

    if referrer_id == tg_id:
        referrer_id = None

    joined_by_referral = False

    full_name = html.escape(
        message.from_user.full_name or "there",
        quote=False,
    )

    status_msg = await message.answer(
        t("start_checking", lang),
        parse_mode=ParseMode.HTML,
    )

    async with AsyncSessionLocal() as session:
        stmt = select(User).where(
            User.tg_id == tg_id
        )

        result = await session.execute(
            stmt
        )

        user = result.scalar_one_or_none()

        # ----------------------------------------------------
        # Register brand-new user
        # ----------------------------------------------------

        if not user:
            # Referral only counts for brand-new users and only when
            # the inviter really exists.
            if referrer_id:
                referrer_exists = await session.execute(
                    select(User.id).where(
                        User.tg_id == referrer_id
                    )
                )

                if referrer_exists.scalar_one_or_none() is None:
                    referrer_id = None

            user = User(
                tg_id=tg_id,
                username=message.from_user.username,
                weekly_requests=0,
                last_request_date=date.today(),
                free_rcs_used=0,
                referred_by=referrer_id,
                referral_rewarded=False,
            )

            joined_by_referral = bool(referrer_id)

            session.add(user)

            await session.commit()
            await session.refresh(user)

        # ----------------------------------------------------
        # Keep username updated
        # ----------------------------------------------------

        elif (
            message.from_user.username
            and user.username != message.from_user.username
        ):
            user.username = message.from_user.username
            await session.commit()

        # ----------------------------------------------------
        # Check Pro subscription
        # ----------------------------------------------------

        now = datetime.utcnow()

        is_pro = False

        if (
            user.is_pro
            and user.expiry_date
        ):
            expiry = user.expiry_date

            if getattr(
                expiry,
                "tzinfo",
                None,
            ):
                expiry = expiry.replace(
                    tzinfo=None
                )

            is_pro = expiry > now

        # ----------------------------------------------------
        # Welcome message
        # ----------------------------------------------------

        free_used = int(user.free_rcs_used or 0)
        free_left = max(FREE_TRIAL_RCS - free_used, 0)

        if is_pro:
            welcome_text = t(
                "welcome_pro",
                lang,
                name=full_name,
                expiry=expiry.strftime("%d.%m.%Y"),
            )

        elif free_left > 0:
            welcome_text = t(
                "welcome_trial",
                lang,
                name=full_name,
                left=free_left,
                total=FREE_TRIAL_RCS,
                ref_days=REFERRAL_BONUS_DAYS,
            )

        else:
            welcome_text = t(
                "welcome_no_trial",
                lang,
                name=full_name,
                ref_days=REFERRAL_BONUS_DAYS,
            )

        if joined_by_referral:
            welcome_text += "\n\n" + t(
                "referral_welcome",
                lang,
                days=REFERRAL_BONUS_DAYS,
            )

        # ----------------------------------------------------
        # Buttons
        # ----------------------------------------------------

        builder = InlineKeyboardBuilder()

        if not is_pro:
            builder.row(
                types.InlineKeyboardButton(
                    text=t("btn_plans", lang),
                    callback_data="view_plans",
                )
            )

        builder.row(
            types.InlineKeyboardButton(
                text=t("btn_invite", lang),
                callback_data="view_invite",
            )
        )

        builder.row(
            types.InlineKeyboardButton(
                text=t("btn_help", lang),
                callback_data="view_help",
            ),
            types.InlineKeyboardButton(
                text=t("btn_language", lang),
                callback_data="view_language",
            ),
        )

        builder.row(
            types.InlineKeyboardButton(
                text=t("btn_privacy", lang),
                callback_data="view_privacy",
            )
        )

        await status_msg.edit_text(
            welcome_text,
            reply_markup=builder.as_markup(),
            parse_mode=ParseMode.HTML,
        )


# ============================================================
# Privacy callbacks
# ============================================================

@router.callback_query(
    F.data == "view_privacy"
)
async def callback_privacy(
    callback: types.CallbackQuery,
):
    if callback.message:
        await callback.message.answer(
            t("privacy_text", await lang_for(callback)),
            parse_mode=ParseMode.HTML,
        )

    await callback.answer()


@router.callback_query(
    F.data == "view_help"
)
async def callback_help(
    callback: types.CallbackQuery,
):
    if callback.message:
        await callback.message.answer(
            t("help_text", await lang_for(callback)),
            parse_mode=ParseMode.HTML,
        )

    await callback.answer()


@router.callback_query(
    F.data == "view_plans"
)
async def callback_plans(
    callback: types.CallbackQuery,
):
    """
    Open the same plans screen used by /plans.
    """
    if callback.message:
        from handlers.billing import show_plans

        await show_plans(
            callback.message,
            lang=await lang_for(callback),
        )

    await callback.answer()


@router.message(
    Command("privacy")
)
async def cmd_privacy(
    message: types.Message,
):
    await message.answer(
        t("privacy_text", await lang_for(message)),
        parse_mode=ParseMode.HTML,
    )


# ============================================================
# Template management
# ============================================================

@router.message(
    Command("set_template")
)
async def cmd_set_template(
    message: types.Message,
    state: FSMContext,
):
    """
    Begin custom-template setup.
    """
    if not message.from_user:
        return

    await _get_or_create_user(
        message
    )

    # Clear an unfinished previous setup first.
    await state.clear()

    lang = await lang_for(message)

    builder = InlineKeyboardBuilder()

    builder.row(
        types.InlineKeyboardButton(
            text=t("tpl_cancel_btn", lang),
            callback_data="cancel_template",
        )
    )

    guide = t("tpl_guide", lang)

    await message.answer(
        guide,
        parse_mode=ParseMode.HTML,
        reply_markup=builder.as_markup(),
    )

    await state.set_state(
        TemplateStates.waiting_for_template
    )


@router.message(
    TemplateStates.waiting_for_template,
    F.text,
)
async def process_template(
    message: types.Message,
    state: FSMContext,
):
    """
    Convert the user's example into a reusable Jinja template.
    """
    if (
        not message.from_user
        or not message.text
    ):
        return

    example_text = message.text.strip()
    lang = await lang_for(message)

    # --------------------------------------------------------
    # Validation
    # --------------------------------------------------------

    if (
        len(example_text) < 20
        or example_text.startswith("/")
    ):
        await message.answer(
            t("tpl_need_example", lang)
        )

        return

    await _get_or_create_user(
        message
    )

    status_msg = await message.answer(
        t("tpl_processing", lang),
        parse_mode=ParseMode.HTML,
    )

    # --------------------------------------------------------
    # Template-learning instructions
    # --------------------------------------------------------

    system_prompt = (
        "Convert the user's formatted US logistics load message "
        "into a reusable Jinja2 template.\n\n"

        "AVAILABLE VARIABLES:\n"
        "{{ broker }}\n"
        "{{ load_number }}\n"
        "{{ ref_number }}\n"
        "{{ bol_number }}\n"
        "{{ pu_number }}\n"
        "{{ del_number }}\n"
        "{{ stops_info }}\n"
        "{{ weight }}\n"
        "{{ total_miles }}\n"
        "{{ rate }}\n"
        "{{ per_mile }}\n"
        "{{ duration }}\n\n"

        "STRICT RULES:\n"

        "1. Preserve the user's wording, emojis, separators, "
        "spacing, notes, and general structure.\n"

        "2. Replace all pickup and delivery sections with "
        "{{ stops_info }}. Do NOT use pickup_info or delivery_info.\n"

        "3. Replace actual broker, load number, references, weight, "
        "miles, rate, per-mile price, and duration with the "
        "appropriate variables.\n"

        "4. Do not put '$' before {{ rate }} because the renderer "
        "already formats the currency.\n"

        "5. Do not put 'mi', 'mile', or 'miles' after "
        "{{ total_miles }} because the renderer already supplies "
        "the mileage unit.\n"

        "6. Do not put 'lbs' after {{ weight }} because the renderer "
        "already supplies the weight unit.\n"

        "7. Do not invent information or sections that were not "
        "present in the user's example.\n"

        "8. Temperature support is handled automatically by Alice. "
        "Do not invent a temperature section merely because one is "
        "not present in the example.\n"

        "9. If the user's example already explicitly contains a "
        "temperature or reefer section, preserve that structure.\n"

        "10. Output only the Jinja2 template."
    )

    # --------------------------------------------------------
    # Learn and save
    # --------------------------------------------------------

    try:
        skeleton_template = (
            await extract_template_structure(
                system_prompt,
                example_text,
            )
        )

        if not skeleton_template:
            raise ValueError(
                "Template learner returned an empty template."
            )

        async with AsyncSessionLocal() as session:
            await session.execute(
                update(User)
                .where(
                    User.tg_id
                    == message.from_user.id
                )
                .values(
                    template_text=skeleton_template
                )
            )

            await session.commit()

        await status_msg.edit_text(
            t("tpl_saved", lang),
            parse_mode=ParseMode.HTML,
        )

    except Exception:
        logger.exception(
            "Failed to create custom template for user %s.",
            message.from_user.id,
        )

        await status_msg.edit_text(
            t("tpl_failed", lang),
            parse_mode=ParseMode.HTML,
        )

    finally:
        await state.clear()


# ============================================================
# Cancel template setup
# ============================================================

@router.callback_query(
    F.data == "cancel_template"
)
async def cancel_template(
    callback: types.CallbackQuery,
    state: FSMContext,
):
    await state.clear()

    if callback.message:
        try:
            await callback.message.edit_text(
                t("tpl_cancelled", await lang_for(callback)),
                parse_mode=ParseMode.HTML,
            )

        except Exception:
            logger.exception(
                "Failed to edit cancelled template message."
            )

    await callback.answer()


# ============================================================
# /my_template
# ============================================================

@router.message(
    Command("my_template")
)
async def cmd_my_template(
    message: types.Message,
):
    if not message.from_user:
        return

    await _get_or_create_user(
        message
    )

    async with AsyncSessionLocal() as session:
        stmt = select(
            User.template_text
        ).where(
            User.tg_id == message.from_user.id
        )

        result = await session.execute(
            stmt
        )

        current_template = (
            result.scalar_one_or_none()
        )

    lang = await lang_for(message)

    if not current_template:
        await message.answer(
            t("tpl_current_default", lang),
            parse_mode=ParseMode.HTML,
        )

        return

    # Escape Jinja/HTML code before putting it inside Telegram <pre>.
    safe_template = html.escape(
        str(current_template),
        quote=False,
    )

    # Telegram messages have a maximum size, so avoid accidentally
    # breaking the command with an unusually large stored template.
    if len(safe_template) > 3500:
        safe_template = (
            safe_template[:3500]
            + "\n\n...template shortened..."
        )

    await message.answer(
        t("tpl_current", lang, template=safe_template),
        parse_mode=ParseMode.HTML,
    )


# ============================================================
# /reset_template
# ============================================================

@router.message(
    Command("reset_template")
)
async def cmd_reset_template(
    message: types.Message,
):
    if not message.from_user:
        return

    await _get_or_create_user(
        message
    )

    async with AsyncSessionLocal() as session:
        await session.execute(
            update(User)
            .where(
                User.tg_id == message.from_user.id
            )
            .values(
                template_text=None
            )
        )

        await session.commit()

    await message.answer(
        t("tpl_reset", await lang_for(message)),
        parse_mode=ParseMode.HTML,
    )


# ============================================================
# /help
# ============================================================

@router.message(
    Command("help")
)
async def cmd_help(
    message: types.Message,
):
    help_text = t("help_text", await lang_for(message))

    await message.answer(
        help_text,
        parse_mode=ParseMode.HTML,
    )
