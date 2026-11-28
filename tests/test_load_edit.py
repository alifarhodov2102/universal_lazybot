"""
Safety checks for /change (editing a load message).

    BOT_TOKEN=test python tests/test_load_edit.py
"""

import copy
import os
import sys

os.environ.setdefault("BOT_TOKEN", "test")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.load_editor import (  # noqa: E402
    EditError,
    apply_patch,
    build_message_text,
    is_undo_request,
)
from services.renderer import render_result  # noqa: E402


LOAD = {
    "broker": "TQL",
    "load_number": "12345",
    "pu_number": "PU-77",
    "ref_number": "N/A",
    "bol_number": "N/A",
    "del_number": "N/A",
    "rate": "$2,500.00",
    "total_miles": "1,000",
    "weight": "42000",
    "pickups": [{"facility": "Acme DC", "address": "123 Main St, Dallas, TX 75201", "time": "11/28 08:00"}],
    "deliveries": [{"facility": "Shop", "address": "9 Oak Rd, Atlanta, GA 30301", "time": "11/29 14:00"}],
    "temperature_set": "N/A",
    "temperature_mode": "N/A",
    "temperature_notes": "N/A",
}

CUSTOM = "🚚 {{ broker }} | {{ load_number }}\n{{ stops_info }}\n💵 {{ rate }} ({{ per_mile }}) · {{ total_miles }}"


def _raises(fn, *args, reason=None):
    try:
        fn(*args)
    except EditError as exc:
        assert reason is None or str(exc) == reason, (str(exc), reason)
        return
    raise AssertionError("EditError expected")


def test_rebuild_without_changes_is_identical():
    for template in (None, CUSTOM):
        assert build_message_text(LOAD, template, []) == render_result(copy.deepcopy(LOAD), template)


def test_rate_change_recalculates_per_mile_and_keeps_everything_else():
    new_data, notes, changes = apply_patch(LOAD, [], {"fields": {"rate": "2800"}})
    before = build_message_text(LOAD, None, []).splitlines()
    after = build_message_text(new_data, None, notes).splitlines()

    changed = [(a, b) for a, b in zip(before, after) if a != b]
    assert len(before) == len(after)
    assert all("RATE" in a or "PER MILE" in a for a, _ in changed), changed
    assert any("$2,800.00" in b for _, b in changed)
    assert any("$2.80/mi" in b for _, b in changed)
    assert changes == ["RATE → $2,800.00"]


def test_input_is_never_modified():
    original = copy.deepcopy(LOAD)
    apply_patch(LOAD, ["a"], {"fields": {"rate": "2800"}, "stops": [{"type": "pickup", "number": 1, "time": "x"}]})
    assert LOAD == original


def test_empty_values_never_clear_fields():
    _raises(apply_patch, LOAD, [], {"fields": {"rate": "", "broker": "  "}, "stops": [{"type": "pickup", "number": 1, "facility": ""}]}, reason="not_understood")


def test_explicit_na_clears_a_field():
    new_data, _, changes = apply_patch(LOAD, [], {"fields": {"pu_number": "N/A"}})
    assert new_data["pu_number"] == "N/A" and changes == ["PU# → —"]


def test_invalid_numbers_and_unknown_fields_are_ignored():
    _raises(apply_patch, LOAD, [], {"fields": {"rate": "abc", "total_miles": "-5", "per_mile": "3", "evil": "x"}}, reason="not_understood")
    _raises(apply_patch, LOAD, [], {"fields": {"rate": "99999999"}}, reason="not_understood")


def test_same_value_is_not_a_change():
    _raises(apply_patch, LOAD, [], {"fields": {"rate": "2500", "broker": "TQL"}}, reason="not_understood")


def test_not_understood_changes_nothing():
    _raises(apply_patch, LOAD, [], {"understood": False, "fields": {"rate": "2800"}}, reason="not_understood")
    _raises(apply_patch, LOAD, [], "garbage", reason="not_understood")


def test_stops_only_existing_ones():
    _raises(apply_patch, LOAD, [], {"stops": [{"type": "pickup", "number": 2, "time": "10:00"}]}, reason="not_understood")
    new_data, _, changes = apply_patch(LOAD, [], {"stops": [{"type": "delivery", "number": 1, "time": "11/29 15:00"}]})
    assert new_data["deliveries"][0]["time"] == "11/29 15:00"
    assert changes == ["DEL1 time → 11/29 15:00"]


def test_adding_temperature_shows_in_default_and_custom_template():
    new_data, notes, _ = apply_patch(LOAD, [], {"fields": {"temperature_set": "20C", "temperature_mode": "Continuous"}})
    for template in (None, CUSTOM):
        text = build_message_text(new_data, template, notes)
        assert "20C" in text and "Continuous" in text
    assert "TEMP" not in build_message_text(LOAD, None, [])


def test_notes_are_escaped_and_limited():
    _, notes, _ = apply_patch(LOAD, [], {"add_note": "<b>call</b> {{ cycler }}"})
    text = build_message_text(LOAD, None, notes)
    assert "📝 &lt;b&gt;call&lt;/b&gt; {{ cycler }}" in text
    many = ["n1", "n2", "n3", "n4", "n5"]
    _, notes, _ = apply_patch(LOAD, many, {"add_note": "n6"})
    assert notes == ["n2", "n3", "n4", "n5", "n6"]


def test_user_text_cannot_inject_template_code():
    new_data, _, _ = apply_patch(LOAD, [], {"fields": {"broker": "{{ cycler.__init__.__globals__ }}"}})
    text = build_message_text(new_data, None, [])
    assert "{{ cycler.__init__.__globals__ }}" in text and "BOT_TOKEN" not in text


def test_too_long_and_template_errors_are_refused():
    huge_notes = ["x" * 200] * 30
    _raises(build_message_text, LOAD, None, huge_notes, reason="too_long")
    _raises(build_message_text, LOAD, "{{ broken ", [], reason="render_failed")


def test_undo_detection():
    assert is_undo_request("undo") and is_undo_request("отмена") and is_undo_request("bekor qil")
    assert not is_undo_request("rate 2800") and not is_undo_request("undo the rate change please")


if __name__ == "__main__":
    tests = [value for name, value in sorted(globals().items()) if name.startswith("test_")]
    for test in tests:
        test()
        print("ok ", test.__name__)
    print(f"{len(tests)} tests passed")
