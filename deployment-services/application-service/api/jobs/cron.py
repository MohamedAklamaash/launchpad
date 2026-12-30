import calendar
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

MONTH_NAMES = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
DOW_NAMES = ("SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT")
MONTH_LABELS = tuple(calendar.month_name)[1:]
DOW_LABELS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")
LIMITS = {"minute": (0, 59), "hour": (0, 23), "dom": (1, 31), "month": (1, 12), "dow": (0, 7)}
SEARCH_DAYS = 366 * 9


class CronError(ValueError):
    pass


@dataclass(frozen=True)
class CronSchedule:
    minutes: tuple
    hours: tuple
    dom: tuple
    months: tuple
    dows: tuple
    dom_any: bool
    dow_any: bool

    @property
    def expression(self) -> str:
        return " ".join((
            _join(self.minutes, 0, 59), _join(self.hours, 0, 23),
            "*" if self.dom_any else _join(self.dom, 1, 31), _join(self.months, 1, 12),
            "*" if self.dow_any else _join(self.dows, 0, 6),
        ))


def _join(values, low, high) -> str:
    return "*" if tuple(values) == tuple(range(low, high + 1)) else ",".join(str(v) for v in values)


def _number(token, field, names):
    if names and token.upper() in names:
        return names.index(token.upper()) + (1 if field == "month" else 0)
    if not token.isdigit():
        raise CronError(f"'{token}' is not a valid {field} value")
    return int(token)


def _parse_field(text, field, names=()):
    low, high = LIMITS[field]
    values = set()
    for part in text.split(","):
        base, _, step_text = part.partition("/")
        if step_text and (not step_text.isdigit() or int(step_text) < 1):
            raise CronError(f"'{part}': the step in the {field} field must be a positive number")
        step = int(step_text) if step_text else 1
        if base == "*":
            start, end = low, (6 if field == "dow" else high)
        elif "-" in base:
            first, _, last = base.partition("-")
            start, end = _number(first, field, names), _number(last, field, names)
        else:
            start = _number(base, field, names)
            end = high if step_text else start
        if not low <= start <= high or not low <= end <= high or start > end:
            raise CronError(f"'{part}' is out of range for the {field} field ({low}-{high})")
        values.update(range(start, end + 1, step))
    if field == "dow" and 7 in values:
        values = (values - {7}) | {0}
    return tuple(sorted(values))


def parse(expression) -> CronSchedule:
    fields = str(expression or "").split()
    if len(fields) != 5:
        raise CronError("A schedule has 5 fields: minute hour day-of-month month day-of-week")
    minute, hour, dom, month, dow = fields
    parsed = (
        _parse_field(minute, "minute"), _parse_field(hour, "hour"), _parse_field(dom, "dom"),
        _parse_field(month, "month", MONTH_NAMES), _parse_field(dow, "dow", DOW_NAMES),
    )
    dom_any, dow_any = dom == "*", dow == "*"
    if not dom_any and not dow_any:
        raise CronError("Restrict either the day of the month or the day of the week, not both")
    return CronSchedule(*parsed, dom_any=dom_any, dow_any=dow_any)


def zone(name) -> ZoneInfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise CronError(f"Unknown timezone '{name}'. Use an IANA name such as UTC or America/New_York") from None


def _day_matches(schedule, day) -> bool:
    if day.month not in schedule.months:
        return False
    if not schedule.dom_any:
        return day.day in schedule.dom
    return schedule.dow_any or (day.isoweekday() % 7) in schedule.dows


def runs_per_day(expression) -> float:
    """Average runs in a day of the year, for cost estimates (matches `_day_matches`: a restricted
    day-of-month overrides the weekday field)."""
    schedule = parse(expression)
    if not schedule.dom_any:
        day_share = len(schedule.dom) / 30.4
    elif not schedule.dow_any:
        day_share = len(schedule.dows) / 7
    else:
        day_share = 1.0
    return len(schedule.minutes) * len(schedule.hours) * min(1.0, day_share) * len(schedule.months) / 12


def _fire_times(schedule, day, tz):
    for hour in schedule.hours:
        for minute in schedule.minutes:
            local = datetime.combine(day, time(hour, minute), tzinfo=tz)
            instant = local.astimezone(timezone.utc)
            if instant.astimezone(tz).replace(tzinfo=None) == local.replace(tzinfo=None):
                yield instant


def next_runs(expression, timezone_name="UTC", count=3, after=None) -> list:
    schedule, tz = parse(expression), zone(timezone_name)
    start = (after or datetime.now(timezone.utc)).astimezone(tz)
    found = []
    for offset in range(SEARCH_DAYS):
        day = start.date() + timedelta(days=offset)
        if not _day_matches(schedule, day):
            continue
        found.extend(instant for instant in _fire_times(schedule, day, tz) if instant > start)
        if len(found) >= count:
            break
    return sorted(found)[:count]


def previous_runs(expression, timezone_name="UTC", count=3, before=None) -> list:
    schedule, tz = parse(expression), zone(timezone_name)
    start = (before or datetime.now(timezone.utc)).astimezone(tz)
    found = []
    for offset in range(SEARCH_DAYS):
        day = start.date() - timedelta(days=offset)
        if not _day_matches(schedule, day):
            continue
        found.extend(instant for instant in _fire_times(schedule, day, tz) if instant < start)
        if len(found) >= count:
            break
    return sorted(found, reverse=True)[:count]


def _step_of(values, low, high):
    if len(values) < 2:
        return None
    step = values[1] - values[0]
    return step if values[0] == low and tuple(range(low, high + 1, step)) == tuple(values) else None


def _time_phrase(schedule) -> str:
    minutes, hours = schedule.minutes, schedule.hours
    every_hour = len(hours) == 24
    if every_hour and len(minutes) == 60:
        return "every minute"
    if every_hour and (step := _step_of(minutes, 0, 59)):
        return f"every {step} minutes"
    if every_hour and len(minutes) == 1:
        return f"at minute {minutes[0]} of every hour"
    if len(minutes) == 1 and len(hours) <= 6:
        return "at " + ", ".join(f"{h:02d}:{minutes[0]:02d}" for h in hours)
    if len(minutes) == 1 and (step := _step_of(hours, 0, 23)):
        return f"at minute {minutes[0]} every {step} hours"
    return f"at minutes {', '.join(map(str, minutes))} of hours {', '.join(map(str, hours))}"


def _day_phrase(schedule) -> str:
    if not schedule.dom_any:
        return f"on day {', '.join(str(d) for d in schedule.dom)} of the month"
    if not schedule.dow_any:
        names = [DOW_LABELS[d] for d in schedule.dows]
        return f"every {names[0]}" if len(names) == 1 else "on " + ", ".join(names)
    return "every day"


def describe(expression, timezone_name="UTC") -> str:
    schedule = parse(expression)
    time_phrase, day_phrase = _time_phrase(schedule), _day_phrase(schedule)
    zone_name = timezone_name or "UTC"
    if time_phrase.startswith("every ") or time_phrase.endswith("of every hour"):
        text = time_phrase if day_phrase == "every day" else f"{time_phrase}, {day_phrase}"
    else:
        text = f"{day_phrase} {time_phrase} {zone_name}"
    if len(schedule.months) < 12:
        text += " in " + ", ".join(MONTH_LABELS[m - 1] for m in schedule.months)
    return text


def to_eventbridge(expression) -> str:
    schedule = parse(expression)
    if not schedule.dow_any:
        dom, dow = "?", ",".join(DOW_NAMES[d] for d in schedule.dows)
    elif not schedule.dom_any:
        dom, dow = _join(schedule.dom, 1, 31), "?"
    else:
        dom, dow = "*", "?"
    return (
        f"cron({_join(schedule.minutes, 0, 59)} {_join(schedule.hours, 0, 23)} {dom} "
        f"{_join(schedule.months, 1, 12)} {dow} *)"
    )


def to_systemd(expression, timezone_name="UTC") -> str:
    schedule = parse(expression)
    weekdays = "" if schedule.dow_any else ",".join(DOW_NAMES[d].capitalize() for d in schedule.dows) + " "
    day = "*" if schedule.dom_any else ",".join(str(d) for d in schedule.dom)
    month = "*" if len(schedule.months) == 12 else ",".join(str(m) for m in schedule.months)
    hours = "*" if len(schedule.hours) == 24 else ",".join(f"{h:02d}" for h in schedule.hours)
    minutes = "*" if len(schedule.minutes) == 60 else ",".join(f"{m:02d}" for m in schedule.minutes)
    return f"{weekdays}*-{month}-{day} {hours}:{minutes}:00 {timezone_name or 'UTC'}"
