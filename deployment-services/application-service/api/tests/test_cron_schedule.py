"""Cron expressions: what is accepted, what the plain-language preview says, when the next runs fall,
and how the same schedule is spelled for EventBridge Scheduler and systemd."""
from datetime import datetime, timezone

import pytest

from api.jobs import cron

NOON_2026 = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)


@pytest.mark.parametrize("expression,expected", [
    ("0 3 * * *", "every day at 03:00 UTC"),
    ("*/15 * * * *", "every 15 minutes"),
    ("* * * * *", "every minute"),
    ("30 9 * * 1", "every Monday at 09:30 UTC"),
    ("30 9 * * 1-3", "on Monday, Tuesday, Wednesday at 09:30 UTC"),
    ("0 0 1 * *", "on day 1 of the month at 00:00 UTC"),
    ("5 * * * *", "at minute 5 of every hour"),
    ("0 6,18 * * *", "every day at 06:00, 18:00 UTC"),
    ("0 0 1 jan,jul *", "on day 1 of the month at 00:00 UTC in January, July"),
])
def test_describe_in_plain_language(expression, expected):
    assert cron.describe(expression, "UTC") == expected


@pytest.mark.parametrize("expression,message", [
    ("", "5 fields"),
    ("0 3 * *", "5 fields"),
    ("0 3 * * * *", "5 fields"),
    ("60 * * * *", "out of range for the minute field"),
    ("* 24 * * *", "out of range for the hour field"),
    ("* * 0 * *", "out of range for the dom field"),
    ("* * * 13 *", "out of range for the month field"),
    ("*/0 * * * *", "step in the minute field"),
    ("a b c d e", "not a valid"),
    ("0 3 1 * 1", "not both"),
    ("5-1 * * * *", "out of range"),
])
def test_invalid_expressions_say_why(expression, message):
    with pytest.raises(cron.CronError, match=message):
        cron.parse(expression)


def test_unknown_timezone_is_rejected():
    with pytest.raises(cron.CronError, match="Unknown timezone"):
        cron.zone("Mars/Olympus")


def test_next_runs_are_the_next_three_in_order():
    runs = cron.next_runs("0 3 * * *", "UTC", 3, after=NOON_2026)
    assert [r.isoformat() for r in runs] == [
        "2026-12-30T03:00:00+00:00", "2026-12-31T03:00:00+00:00", "2027-01-01T03:00:00+00:00",
    ]


def test_next_runs_respect_the_timezone():
    runs = cron.next_runs("0 3 * * *", "America/New_York", 1, after=NOON_2026)
    assert runs[0].isoformat() == "2026-12-30T08:00:00+00:00"


def test_a_local_time_skipped_by_daylight_saving_does_not_fire_that_day():
    before_spring_forward = datetime(2026, 3, 8, 0, 0, tzinfo=timezone.utc)
    runs = cron.next_runs("30 2 * * *", "America/New_York", 2, after=before_spring_forward)
    assert [r.date().isoformat() for r in runs] == ["2026-03-09", "2026-03-10"]


def test_weekday_and_day_of_month_schedules_find_their_days():
    mondays = cron.next_runs("0 9 * * 1", "UTC", 2, after=NOON_2026)
    assert [r.date().isoformat() for r in mondays] == ["2027-01-04", "2027-01-11"]
    leap_day = cron.next_runs("0 0 29 2 *", "UTC", 1, after=NOON_2026)
    assert leap_day[0].date().isoformat() == "2028-02-29"


def test_previous_runs_walk_backwards():
    runs = cron.previous_runs("0 3 * * *", "UTC", 2, before=NOON_2026)
    assert [r.isoformat() for r in runs] == ["2026-12-29T03:00:00+00:00", "2026-12-28T03:00:00+00:00"]


def test_normalised_expression_lists_values_and_sunday_seven_is_zero():
    assert cron.parse("*/20 0-2 * * 7").expression == "0,20,40 0,1,2 * * 0"


@pytest.mark.parametrize("expression,expected", [
    ("0 3 * * *", "cron(0 3 * * ? *)"),
    ("30 9 * * 1-5", "cron(30 9 ? * MON,TUE,WED,THU,FRI *)"),
    ("0 0 1 * *", "cron(0 0 1 * ? *)"),
    ("*/15 * * * *", "cron(0,15,30,45 * * * ? *)"),
    ("0 0 1 jan *", "cron(0 0 1 1 ? *)"),
])
def test_eventbridge_expression(expression, expected):
    assert cron.to_eventbridge(expression) == expected


@pytest.mark.parametrize("expression,expected", [
    ("0 3 * * *", "*-*-* 03:00:00 UTC"),
    ("30 9 * * 1,3", "Mon,Wed *-*-* 09:30:00 UTC"),
    ("0 0 1 * *", "*-*-1 00:00:00 UTC"),
    ("* * * * *", "*-*-* *:*:00 UTC"),
])
def test_systemd_calendar_expression(expression, expected):
    assert cron.to_systemd(expression, "UTC") == expected
