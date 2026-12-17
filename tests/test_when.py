"""Natural times in Asia/Kolkata (UTC+5:30, no daylight saving)."""

from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from core.when import fmt_time, local_tz, parse, parse_range

IST = ZoneInfo("Asia/Kolkata")
NOW = datetime(2026, 12, 15, 14, 10, tzinfo=IST)  # Tuesday 2:10 PM


@pytest.mark.parametrize("text,context,expected,assumed", [
    ("tomorrow at 5", "study session", datetime(2026, 12, 16, 17, 0), "5 PM"),
    ("tomorrow at 5 pm", "", datetime(2026, 12, 16, 17, 0), ""),
    ("tomorrow at 5am", "", datetime(2026, 12, 16, 5, 0), ""),
    ("next Monday morning", "", datetime(2026, 12, 21, 9, 0), ""),
    ("this Friday evening", "", datetime(2026, 12, 18, 18, 0), ""),
    ("in 2 hours", "", datetime(2026, 12, 15, 16, 10), ""),
    ("in 30 minutes", "", datetime(2026, 12, 15, 14, 40), ""),
    ("30 minutes before tomorrow at 5 pm", "", datetime(2026, 12, 16, 16, 30), ""),
    ("at 5", "", datetime(2026, 12, 15, 17, 0), "5 PM"),  # later today
    ("at 9", "gym", datetime(2026, 12, 16, 9, 0), "9 AM"),  # 9 AM has passed → tomorrow morning
    ("at 9", "dinner", datetime(2026, 12, 15, 21, 0), "9 PM"),
    ("at 1", "", datetime(2026, 12, 16, 13, 0), "1 PM"),  # 1 PM has passed → tomorrow
    ("tonight", "", datetime(2026, 12, 15, 20, 0), ""),
    ("noon tomorrow", "", datetime(2026, 12, 16, 12, 0), ""),
    ("17:30", "", datetime(2026, 12, 15, 17, 30), ""),
    ("on thursday at 3", "", datetime(2026, 12, 17, 15, 0), "3 PM"),
    ("Jan 10 at 10am", "", datetime(2027, 1, 10, 10, 0), ""),
])
def test_parse(text, context, expected, assumed):
    w = parse(text, NOW, context)
    assert w.start == expected.replace(tzinfo=IST) and w.assumed == assumed and w.has_time


def test_results_are_in_kolkata_time():
    w = parse("tomorrow at 5 pm", NOW)
    assert w.start.utcoffset() == timedelta(hours=5, minutes=30)
    assert w.start.astimezone(timezone.utc).hour == 11 and w.start.astimezone(timezone.utc).minute == 30


def test_today_is_the_kolkata_day_not_the_utc_day():
    # 1:00 AM on the 16th in Kolkata is still the 15th in UTC: "today" must mean the 16th
    early = datetime(2026, 12, 16, 1, 0, tzinfo=IST)
    assert early.astimezone(timezone.utc).day == 15
    assert parse("today at 5 pm", early).start.date().day == 16
    assert parse("tomorrow at 9 am", early).start.date().day == 17
    start, end, label = parse_range("today", early)
    assert start.date().day == 16 and end == datetime(2026, 12, 17, 0, 0, tzinfo=IST)


def test_late_night_rollover():
    late = datetime(2026, 12, 15, 23, 50, tzinfo=IST)
    assert parse("in 20 minutes", late).start == datetime(2026, 12, 16, 0, 10, tzinfo=IST)
    assert parse("at 5", late).start == datetime(2026, 12, 16, 17, 0, tzinfo=IST)


def test_day_without_time_is_date_only():
    w = parse("friday", NOW)
    assert w.start.date() == datetime(2026, 12, 18).date() and not w.has_time
    assert parse("nothing here", NOW) is None


def test_say_and_fmt():
    assert parse("tomorrow at 5", NOW, "study").say() == "Wednesday 16 December at 5:00 PM"
    assert fmt_time(time(0, 5)) == "12:05 AM" and fmt_time(time(12, 0)) == "12:00 PM"


@pytest.mark.parametrize("text,start,end", [
    ("thursday afternoon", datetime(2026, 12, 17, 12, 0), datetime(2026, 12, 17, 17, 0)),
    ("tomorrow morning", datetime(2026, 12, 16, 8, 0), datetime(2026, 12, 16, 12, 0)),
    ("this week", datetime(2026, 12, 15, 14, 10), datetime(2026, 12, 21, 0, 0)),
    ("today", datetime(2026, 12, 15, 14, 10), datetime(2026, 12, 16, 0, 0)),
])
def test_ranges(text, start, end):
    s, e, _ = parse_range(text, NOW)
    assert (s, e) == (start.replace(tzinfo=IST), end.replace(tzinfo=IST))


def test_timezone_setting(monkeypatch):
    monkeypatch.setenv("ROBIN_TIMEZONE", "Asia/Kolkata")
    assert str(local_tz()) == "Asia/Kolkata"
    monkeypatch.setenv("ROBIN_TIMEZONE", "Not/AZone")
    assert str(local_tz()) == "UTC"
