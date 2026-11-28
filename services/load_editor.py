"""
Editing a load message Alice already sent (/change).

Safety model:
1. The AI never writes the message. It only returns a small JSON patch
   ("rate" -> "2800", "PU1 time" -> "15:00", ...).
2. Every value in that patch is checked here against an allow-list
   (known fields only, real numbers for rate and miles, existing stops
   only, length limits). Anything else is ignored.
3. The message is rebuilt with the SAME renderer and the SAME template
   that produced the original, so the format stays identical and
   $/mile and duration are recalculated automatically.
4. If the rebuilt text is empty, too long or a template error, nothing
   is changed.
"""

import copy
import html
import json
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import httpx
from sqlalchemy import select

from config import DEEPSEEK_API_KEY, DEEPSEEK_URL
from database.connection import AsyncSessionLocal
from database.models import LoadMessage
from services.extractor import clean_ai_json
from services.renderer import _parse_number, render_result


logger = logging.getLogger("LazyAlice.LoadEditor")

DEEPSEEK_MODEL = "deepseek-v4-flash"

# How long a load message can still be changed.
LOAD_EDIT_KEEP_DAYS = 7

# Per load message, to keep AI costs predictable.
MAX_EDITS_PER_MESSAGE = 20

MAX_NOTES = 5
MAX_NOTE_LENGTH = 200
TELEGRAM_MESSAGE_LIMIT = 4096

UNDO_WORDS = {
    "undo", "revert", "back",
    "отмена", "отменить", "верни", "вернуть", "назад",
    "bekor", "qaytar", "orqaga", "ortga",
}

MISSING = "N/A"


class EditError(Exception):
    """The request could not be turned into a safe change."""


# ============================================================
# Field rules
# ============================================================

# field -> (kind, max length, label shown in the confirmation)
FIELD_RULES: Dict[str, Tuple[str, int, str]] = {
    "broker": ("text", 120, "BROKER"),
    "load_number": ("text", 64, "LOAD#"),
    "ref_number": ("text", 64, "REF#"),
    "bol_number": ("text", 64, "BOL#"),
    "pu_number": ("text", 64, "PU#"),
    "del_number": ("text", 64, "DEL#"),
    "rate": ("money", 0, "RATE"),
    "total_miles": ("miles", 0, "MILES"),
    "weight": ("weight", 40, "WEIGHT"),
    "temperature_set": ("text", 40, "TEMP"),
    "temperature_mode": ("text", 40, "TEMP MODE"),
    "temperature_notes": ("text", 120, "TEMP NOTES"),
}

STOP_FIELDS: Dict[str, Tuple[int, str]] = {
    "facility": (120, "facility"),
    "address": (200, "address"),
    "time": (80, "time"),
}

# Only an explicit word clears a value. An empty string means "no change",
# so a sloppy AI answer can never wipe a field.
CLEAR_WORDS = {"n/a", "na", "none", "null", "remove", "delete", "clear"}


def _clean_text(value: Any, max_length: int) -> Optional[str]:
    """
    One line of plain text, or None when it is unusable.
    """
    if value is None:
        return None

    text = " ".join(str(value).split())

    # Control characters never belong in a load message.
    text = "".join(ch for ch in text if ch.isprintable())

    if not text or len(text) > max_length:
        return None

    return text


def _is_clear(value: Any) -> bool:
    return str(value).strip().lower() in CLEAR_WORDS


def _same_value(field: str, old_value: Any, new_value: str) -> bool:
    """
    True when the new value would not change anything. Money and miles
    are compared as numbers ("$2,500.00" == "2500.00").
    """
    old_missing = old_value is None or str(old_value).strip().lower() in CLEAR_WORDS | {""}

    if new_value == MISSING:
        return old_missing

    if old_missing:
        return False

    if FIELD_RULES.get(field, ("text",))[0] in ("money", "miles"):
        old_number = _parse_number(old_value)
        return old_number is not None and abs(old_number - float(new_value)) < 0.005

    return str(old_value).strip() == new_value


def _validate_field(field: str, value: Any) -> Optional[str]:
    """
    Return the value to store, MISSING to clear the field, or None when
    the value is not acceptable.
    """
    kind, max_length, _ = FIELD_RULES[field]

    if value is None:
        return None

    if _is_clear(value):
        return MISSING

    if kind == "money":
        number = _parse_number(value)
        if number is None or not (0 < number <= 1_000_000):
            return None
        return f"{number:.2f}"

    if kind == "miles":
        number = _parse_number(value)
        if number is None or not (0 < number <= 15_000):
            return None
        return f"{number:g}"

    if kind == "weight":
        text = _clean_text(value, max_length)
        if text is None or not any(ch.isdigit() for ch in text):
            return None
        return text

    return _clean_text(value, max_length)


# ============================================================
# Displaying values in the confirmation
# ============================================================

def _display(field: str, value: str) -> str:
    if value == MISSING:
        return "—"

    kind = FIELD_RULES[field][0] if field in FIELD_RULES else "text"

    if kind == "money":
        return f"${float(value):,.2f}"

    if kind == "miles":
        return f"{float(value):,.1f} mi"

    return value


# ============================================================
# Applying a patch
# ============================================================

def _stop_list(data: Dict[str, Any], stop_type: str) -> List[Dict[str, Any]]:
    key = "pickups" if stop_type == "pickup" else "deliveries"
    stops = data.get(key)

    if not isinstance(stops, list):
        stops = []
        data[key] = stops

    return stops


def apply_patch(
    data: Dict[str, Any],
    notes: List[str],
    patch: Dict[str, Any],
) -> Tuple[Dict[str, Any], List[str], List[str]]:
    """
    Apply a validated AI patch to COPIES of data and notes.

    Returns (new_data, new_notes, change_lines). Raises EditError when
    nothing valid would change. The inputs are never modified.
    """
    if not isinstance(patch, dict) or patch.get("understood") is False:
        raise EditError("not_understood")

    new_data = copy.deepcopy(data) if isinstance(data, dict) else {}
    new_notes = list(notes or [])
    changes: List[str] = []

    # --- Simple fields ---
    fields = patch.get("fields")

    if isinstance(fields, dict):
        for field, raw_value in fields.items():
            if field not in FIELD_RULES:
                continue

            value = _validate_field(field, raw_value)

            if value is None:
                continue

            if _same_value(field, new_data.get(field), value):
                continue

            new_data[field] = value
            changes.append(f"{FIELD_RULES[field][2]} → {_display(field, value)}")

    # --- Stops (existing ones only) ---
    stops = patch.get("stops")

    if isinstance(stops, list):
        for stop_patch in stops[:10]:
            if not isinstance(stop_patch, dict):
                continue

            stop_type = str(stop_patch.get("type", "")).lower()

            if stop_type not in ("pickup", "delivery"):
                continue

            try:
                number = int(stop_patch.get("number"))
            except (TypeError, ValueError):
                continue

            stop_list = _stop_list(new_data, stop_type)

            if not (1 <= number <= len(stop_list)) or not isinstance(stop_list[number - 1], dict):
                continue

            stop = stop_list[number - 1]
            prefix = "PU" if stop_type == "pickup" else "DEL"

            for key, (max_length, label) in STOP_FIELDS.items():
                if key not in stop_patch:
                    continue

                raw_value = stop_patch.get(key)

                if raw_value is None:
                    continue

                value = MISSING if _is_clear(raw_value) else _clean_text(raw_value, max_length)

                if value is None or _same_value(key, stop.get(key), value):
                    continue

                stop[key] = value
                changes.append(f"{prefix}{number} {label} → {'—' if value == MISSING else value}")

    # --- Notes ---
    if patch.get("clear_notes") is True and new_notes:
        new_notes = []
        changes.append("notes → —")

    note = _clean_text(patch.get("add_note"), MAX_NOTE_LENGTH)

    if note and note not in new_notes:
        if len(new_notes) >= MAX_NOTES:
            new_notes = new_notes[1:]
        new_notes.append(note)
        changes.append(f"+ {note}")

    if not changes:
        raise EditError("not_understood")

    return new_data, new_notes, changes


# ============================================================
# Building the message text
# ============================================================

def build_message_text(
    data: Dict[str, Any],
    template: Optional[str],
    notes: Optional[List[str]] = None,
) -> str:
    """
    Rebuild the load message exactly like the processor does, plus the
    /change notes at the end. Raises EditError when the result is not
    safe to send.
    """
    text = render_result(copy.deepcopy(data), template)

    if not text or not text.strip():
        raise EditError("render_failed")

    if text.startswith("⚠️ <b>Template Error</b>"):
        raise EditError("render_failed")

    if notes:
        note_lines = "\n".join(
            f"📝 {html.escape(note, quote=False)}" for note in notes
        )
        text = f"{text}\n\n{note_lines}"

    if len(text) > TELEGRAM_MESSAGE_LIMIT:
        raise EditError("too_long")

    return text


def is_undo_request(request: str) -> bool:
    words = request.lower().strip(" .!").split()
    return len(words) <= 2 and any(word in UNDO_WORDS for word in words)


# ============================================================
# Storage
# ============================================================

def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _loads(value: Optional[str], default: Any) -> Any:
    if not value:
        return default

    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


async def save_load_message(
    chat_id: int,
    message_id: int,
    tg_user_id: int,
    data: Dict[str, Any],
    template: Optional[str],
) -> None:
    """
    Remember a freshly sent load message. Never raises.
    """
    try:
        async with AsyncSessionLocal() as session:
            session.add(
                LoadMessage(
                    chat_id=chat_id,
                    message_id=message_id,
                    tg_user_id=tg_user_id,
                    data_json=_dumps(data),
                    template_text=template,
                    edit_count=0,
                )
            )
            await session.commit()

    except Exception:
        logger.exception(
            "Could not remember load message %s in chat %s.",
            message_id,
            chat_id,
        )


async def get_load_message(chat_id: int, message_id: int) -> Optional[LoadMessage]:
    cutoff = datetime.utcnow() - timedelta(days=LOAD_EDIT_KEEP_DAYS)

    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(LoadMessage).where(
                LoadMessage.chat_id == chat_id,
                LoadMessage.message_id == message_id,
                LoadMessage.created_at >= cutoff,
            )
        )
        return result.scalar_one_or_none()


def record_state(record: LoadMessage) -> Tuple[Dict[str, Any], List[str]]:
    data = _loads(record.data_json, {})
    notes = _loads(record.notes_json, [])

    if not isinstance(data, dict):
        data = {}

    if not isinstance(notes, list):
        notes = []

    return data, [str(n) for n in notes]


def record_previous(record: LoadMessage) -> Optional[Tuple[Dict[str, Any], List[str]]]:
    previous = _loads(record.previous_json, None)

    if not isinstance(previous, dict) or not isinstance(previous.get("data"), dict):
        return None

    notes = previous.get("notes") if isinstance(previous.get("notes"), list) else []

    return previous["data"], [str(n) for n in notes]


async def store_new_version(
    record_id: int,
    new_data: Dict[str, Any],
    new_notes: List[str],
    old_data: Dict[str, Any],
    old_notes: List[str],
    new_message_id: Optional[int] = None,
) -> None:
    """
    Save the new version and keep the old one for undo. Raises on
    failure so the caller can restore the message.
    """
    async with AsyncSessionLocal() as session:
        record = await session.get(LoadMessage, record_id)

        if record is None:
            raise EditError("record_missing")

        record.previous_json = _dumps({"data": old_data, "notes": old_notes})
        record.data_json = _dumps(new_data)
        record.notes_json = _dumps(new_notes)
        record.edit_count = int(record.edit_count or 0) + 1

        if new_message_id is not None:
            record.message_id = new_message_id

        await session.commit()


# ============================================================
# AI: request -> patch
# ============================================================

def _current_values(data: Dict[str, Any], notes: List[str]) -> Dict[str, Any]:
    values = {field: data.get(field, MISSING) for field in FIELD_RULES}

    for stop_type, key in (("pickup", "pickups"), ("delivery", "deliveries")):
        stops = data.get(key) if isinstance(data.get(key), list) else []
        values[key] = [
            {
                "number": index,
                "facility": (stop or {}).get("facility", ""),
                "address": (stop or {}).get("address", ""),
                "time": (stop or {}).get("time", ""),
            }
            for index, stop in enumerate(stops, start=1)
            if isinstance(stop, dict)
        ]

    values["notes"] = notes
    return values


EDIT_SYSTEM_PROMPT = """You turn a dispatcher's correction request for a US trucking load message into a JSON patch.

Return ONLY one JSON object in this exact shape:
{"understood": true,
 "fields": {"rate": "2800"},
 "stops": [{"type": "pickup", "number": 1, "time": "11/28 15:00"}],
 "add_note": "",
 "clear_notes": false}

Rules:
- Change ONLY what the user explicitly asks for. Never touch, guess or "fix" anything else.
- Allowed fields: broker, load_number, ref_number, bol_number, pu_number, del_number, rate, total_miles, weight, temperature_set, temperature_mode, temperature_notes.
- rate and total_miles: only the number (e.g. "2800", "812.5"). Never calculate rate per mile or duration: they are recalculated automatically.
- Keep other values exactly as the user wrote them, including units (e.g. weight "42,000 lbs", temperature_set "20C" or "-10F").
- "temp", "reefer", "set" -> temperature_set. "continuous", "cycle", "start/stop" -> temperature_mode.
- Stops: PU1 / first pickup = {"type":"pickup","number":1}; DEL2 = {"type":"delivery","number":2}. If the user says "pickup" or "delivery" without a number and there is only one, use number 1. Only stops that already exist. Stop fields: facility, address, time.
- To remove a value, set it to "N/A".
- Extra information that is not one of these fields (e.g. "add note: call 1 hour before") -> add_note, as short text. "remove notes" -> clear_notes true.
- If the request is unclear, is a question, asks to add or delete whole stops, or is not a correction, return {"understood": false}.
- The user may write in English, Russian or Uzbek. Values stay as written.
"""


async def interpret_request(
    request: str,
    data: Dict[str, Any],
    notes: List[str],
) -> Dict[str, Any]:
    """
    Ask the AI for a patch. Raises EditError("ai_failed") on any problem.
    """
    if not DEEPSEEK_API_KEY:
        raise EditError("ai_failed")

    payload = {
        "model": DEEPSEEK_MODEL,
        "messages": [
            {"role": "system", "content": EDIT_SYSTEM_PROMPT},
            {
                "role": "user",
                "content": (
                    "Current load values:\n"
                    + _dumps(_current_values(data, notes))
                    + "\n\nCorrection request:\n"
                    + request[:500]
                ),
            },
        ],
        "thinking": {"type": "disabled"},
        "response_format": {"type": "json_object"},
        "temperature": 0,
        "max_tokens": 600,
    }

    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(connect=10.0, read=45.0, write=20.0, pool=10.0)
        ) as client:
            response = await client.post(
                DEEPSEEK_URL,
                headers={
                    "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            response.raise_for_status()

        content = (
            response.json()["choices"][0]["message"].get("content") or ""
        )

        return clean_ai_json(content)

    except Exception as exc:
        logger.warning("Load edit AI request failed: %s", exc)
        raise EditError("ai_failed") from exc
