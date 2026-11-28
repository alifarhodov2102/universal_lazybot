from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Float,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)

from .connection import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    tg_id = Column(BigInteger, unique=True, nullable=False)
    username = Column(String, nullable=True)

    # --- 5 RC Weekly Limit Logic 💅 ---
    # We use 'weekly_requests' to track the 5-PDF limit.
    # 'last_request_date' marks the start of the 7-day cycle.
    weekly_requests = Column(Integer, default=0)
    last_request_date = Column(Date, default=date.today)

    is_pro = Column(Boolean, default=False)
    expiry_date = Column(DateTime, nullable=True)

    # Custom Jinja2 Template
    template_text = Column(Text, nullable=True)

    created_at = Column(
        DateTime,
        default=datetime.utcnow,
        nullable=False,
    )

    # --- Growth features (all additive, safe for old databases) ---

    # Interface language: "en", "ru", "uz". None = auto from Telegram.
    language = Column(String(8), nullable=True)

    # Free trial: number of free Rate Confirmations already used.
    free_rcs_used = Column(Integer, default=0)

    # Referral program.
    referred_by = Column(BigInteger, nullable=True)
    referral_rewarded = Column(Boolean, default=False)

    # Activity / conversion tracking.
    last_active_at = Column(DateTime, nullable=True)
    first_paid_at = Column(DateTime, nullable=True)

    # Reminder bookkeeping. Each field stores the expiry date the
    # reminder was sent for, so a renewal automatically re-arms it.
    reminder_3d_sent_for = Column(DateTime, nullable=True)
    reminder_1d_sent_for = Column(DateTime, nullable=True)
    winback_sent_for = Column(DateTime, nullable=True)

    # Weekly earnings summary (Monday message).
    weekly_summary_enabled = Column(Boolean, default=True)
    last_summary_sent = Column(Date, nullable=True)

    def __repr__(self):
        status = "PRO" if self.is_pro else "FREE"

        return (
            f"<User {self.tg_id} ({status}) - "
            f"{self.weekly_requests}/5 RCs used this week>"
        )


class ChatMessage(Base):
    """
    Temporary Alice conversation memory.

    This table is completely separate from the users/subscription table.
    Rows are automatically deleted after the 24-hour memory window.
    """

    __tablename__ = "chat_messages"

    id = Column(
        Integer,
        primary_key=True,
        autoincrement=True,
    )

    # Telegram user who is talking to Alice.
    tg_user_id = Column(
        BigInteger,
        nullable=False,
        index=True,
    )

    # Telegram chat ID.
    # Private chat: normally the user's Telegram ID.
    # Group/supergroup: the group's negative Telegram chat ID.
    chat_id = Column(
        BigInteger,
        nullable=False,
        index=True,
    )

    # "user" or "assistant"
    role = Column(
        String(16),
        nullable=False,
    )

    # Conversation text only.
    # PDF/Rate Confirmation contents are not stored here.
    content = Column(
        Text,
        nullable=False,
    )

    created_at = Column(
        DateTime,
        default=datetime.utcnow,
        nullable=False,
        index=True,
    )

    __table_args__ = (
        Index(
            "ix_chat_messages_conversation_created",
            "tg_user_id",
            "chat_id",
            "created_at",
        ),
    )

    def __repr__(self):
        return (
            f"<ChatMessage user={self.tg_user_id} "
            f"chat={self.chat_id} role={self.role}>"
        )


class LoadRecord(Base):
    """
    Short summary of one processed Rate Confirmation.

    Used only for /history, the weekly summary and CSV export.
    The PDF itself and its full text are never stored.
    """

    __tablename__ = "load_records"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tg_user_id = Column(BigInteger, nullable=False, index=True)

    broker = Column(String(255), nullable=True)
    load_number = Column(String(128), nullable=True)

    pickup_location = Column(String(255), nullable=True)
    pickup_time = Column(String(128), nullable=True)
    delivery_location = Column(String(255), nullable=True)
    delivery_time = Column(String(128), nullable=True)
    stops_count = Column(Integer, default=0)

    rate = Column(Float, nullable=True)
    total_miles = Column(Float, nullable=True)
    weight = Column(String(64), nullable=True)

    # "pdf" or "photo"
    source = Column(String(16), default="pdf")

    created_at = Column(
        DateTime,
        default=datetime.utcnow,
        nullable=False,
        index=True,
    )

    __table_args__ = (
        Index(
            "ix_load_records_user_created",
            "tg_user_id",
            "created_at",
        ),
    )


class Payment(Base):
    """
    Revenue log. One row per Stars payment or manual activation.
    """

    __tablename__ = "payments"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tg_user_id = Column(BigInteger, nullable=False, index=True)

    # Stars amount for XTR payments, 0 for manual activations.
    amount = Column(Integer, default=0)

    # "XTR" (Telegram Stars) or "MANUAL" (admin activation).
    currency = Column(String(16), nullable=False)

    days = Column(Integer, default=30)
    charge_id = Column(String(255), nullable=True)

    created_at = Column(
        DateTime,
        default=datetime.utcnow,
        nullable=False,
        index=True,
    )


class UserActivity(Base):
    """
    One row per user per active day (for DAU / WAU stats).
    """

    __tablename__ = "user_activity"

    id = Column(Integer, primary_key=True, autoincrement=True)
    tg_user_id = Column(BigInteger, nullable=False)
    day = Column(Date, nullable=False, index=True)

    __table_args__ = (
        UniqueConstraint(
            "tg_user_id",
            "day",
            name="uq_user_activity_user_day",
        ),
    )


class LoadMessage(Base):
    """
    A load result message Alice sent, kept for 7 days so the user can
    fix it with /change. Stores the extracted values and the exact
    template used, so the message can be rebuilt identically.
    """

    __tablename__ = "load_messages"

    id = Column(Integer, primary_key=True, autoincrement=True)

    chat_id = Column(BigInteger, nullable=False)
    message_id = Column(BigInteger, nullable=False)

    # The user who sent the RC (only they can change it).
    tg_user_id = Column(BigInteger, nullable=False, index=True)

    # Extracted load values (JSON) and extra notes added with /change.
    data_json = Column(Text, nullable=False)
    notes_json = Column(Text, nullable=True)

    # Template used when the message was sent (None = default).
    template_text = Column(Text, nullable=True)

    # Previous version for /change undo: {"data": {...}, "notes": [...]}
    previous_json = Column(Text, nullable=True)

    edit_count = Column(Integer, default=0)

    created_at = Column(
        DateTime,
        default=datetime.utcnow,
        nullable=False,
        index=True,
    )

    __table_args__ = (
        UniqueConstraint(
            "chat_id",
            "message_id",
            name="uq_load_messages_chat_message",
        ),
    )
