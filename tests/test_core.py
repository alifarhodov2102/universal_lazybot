"""
Quick checks for the logic that does not need Telegram or a database.

Run from the project folder:
    BOT_TOKEN=test python -m pytest tests -q
or without pytest:
    BOT_TOKEN=test python tests/test_core.py
"""

import os
import string
import sys
from datetime import datetime

os.environ.setdefault("BOT_TOKEN", "test")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from handlers import chat  # noqa: E402
from handlers.growth import build_loads_csv  # noqa: E402
from services import accounts  # noqa: E402
from services.renderer import render_result  # noqa: E402
from utils import i18n  # noqa: E402


SAMPLE_LOAD = {
    "broker": "TQL",
    "load_number": "12345",
    "rate": "$2,500.00",
    "total_miles": "1,000",
    "weight": "42000",
    "pickups": [{"facility": "Acme DC", "address": "123 Main St, Dallas, TX 75201", "time": "10/25 08:00"}],
    "deliveries": [{"facility": "Shop", "address": "9 Oak Rd\nAtlanta, GA 30301", "time": "10/27 14:00"}],
}


def test_every_text_has_all_languages_and_same_placeholders():
    formatter = string.Formatter()

    for key, entry in i18n.TEXTS.items():
        assert set(entry) == {"en", "ru", "uz"}, key

        fields = {
            frozenset(name for _, name, _, _ in formatter.parse(text) if name)
            for text in entry.values()
        }
        assert len(fields) == 1, key


def test_language_detection():
    assert i18n.normalize_lang("ru") == "ru"
    assert i18n.normalize_lang("uz") == "uz"
    assert i18n.normalize_lang("en-US") == "en"
    assert i18n.normalize_lang(None) == "en"


def test_template_injection_is_blocked():
    output = render_result({}, "{{ cycler.__init__.__globals__.os.environ }}")
    assert "Template Error" in output
    assert "BOT_TOKEN" not in output


def test_default_template_still_renders():
    output = render_result(dict(SAMPLE_LOAD), None)
    assert "TQL" in output and "12345" in output and "$2,500.00" in output


def test_short_location():
    assert accounts.short_location({"address": "123 Main St, Dallas, TX 75201"}) == "Dallas, TX"
    assert accounts.short_location({"address": "9 Oak Rd\nAtlanta, GA 30301"}) == "Atlanta, GA"
    assert accounts.short_location({"address": "", "facility": "Walmart DC"}) == "Walmart DC"
    assert accounts.short_location(None) is None


def test_week_bounds_start_on_monday():
    start, end = accounts.week_bounds(datetime(2026, 11, 28, 11))
    assert start == datetime(2026, 11, 23) and end == datetime(2026, 11, 30)


class _Load:
    def __init__(self, rate, miles):
        self.rate, self.total_miles = rate, miles
        self.pickup_location, self.delivery_location = "Dallas, TX", "Atlanta, GA"
        self.created_at = datetime(2026, 11, 25)
        self.broker, self.load_number = "TQL", "1"
        self.pickup_time = self.delivery_time = self.weight = None
        self.stops_count, self.source = 2, "pdf"


def test_weekly_summary_ignores_missing_data_for_rate_per_mile():
    summary = accounts.summarize_week([_Load(2500, 1000), _Load(1800, None), _Load(None, 500)])
    assert summary["loads"] == "3"
    assert summary["gross"] == "$4,300.00"
    assert summary["rpm"] == "$2.50/mi"


def test_csv_export():
    text = build_loads_csv([_Load(2500, 1000)]).decode("utf-8-sig")
    assert text.splitlines()[0].startswith("Processed (UTC),Broker")
    assert "2.5" in text.splitlines()[1]


def test_humanize_reply():
    assert chat._humanize_reply("Great question! Reefers run continuous.") == "Reefers run continuous."
    assert chat._humanize_reply("It takes 2 days — maybe 3.\n\nI hope this helps!") == "It takes 2 days, maybe 3."
    assert chat._humanize_reply("Конечно! Детеншн после 2 часов. Надеюсь, это поможет!") == "Детеншн после 2 часов."
    assert chat._humanize_reply("10—12 hours") == "10-12 hours"
    assert chat._humanize_reply("haha true") == "haha true"
    assert "—————" in chat._humanize_reply("Load\n—————\nDone")
    assert "x = 'a — b'" in chat._humanize_reply("```\nx = 'a — b'\n```")


def test_creator_answer_has_no_old_text():
    for question in ("who made you", "кто тебя создал", "seni kim yaratdi"):
        assert chat._is_creator_question(question)
        answer = chat._creator_response(question)
        assert "@lazyalice_admin" in answer and "love" not in answer.lower()


if __name__ == "__main__":
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_")]
    for test in tests:
        test()
        print("ok ", test.__name__)
    print(f"{len(tests)} tests passed")
