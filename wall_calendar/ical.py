"""Read the iCalendar properties needed for a seven-day wall agenda."""

import time

DAY = 86400
DEFAULT_UPCOMING_DAYS = 6
MAX_LINE_BYTES = 65536
WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")
EVENT_FIELDS = ("DTSTART", "DTEND", "DURATION", "SUMMARY", "UID", "STATUS",
                "RRULE", "RDATE", "EXDATE", "RECURRENCE-ID")
ZONE_FIELDS = ("DTSTART", "TZOFFSETFROM", "TZOFFSETTO", "RRULE", "RDATE")


def _property(line):
    quoted = False
    for index, character in enumerate(line):
        if character == '"':
            quoted = not quoted
        elif character == ":" and not quoted:
            key, _, params = line[:index].partition(";")
            return key.upper(), params, line[index + 1:]
    return "", "", ""


def _parameter(params, name):
    for param in params.split(";"):
        key, _, value = param.partition("=")
        if key.upper() == name:
            return value.strip('"')
    return None


def _stamp(year, month, day, hour=0, minute=0, second=0):
    return int(time.mktime((year, month, day, hour, minute, second, 0, 0)))


def _date(value):
    if len(value) not in (8, 15, 16) or (len(value) == 16 and not value.endswith("Z")):
        raise ValueError("Invalid calendar date")
    year, month, day = int(value[:4]), int(value[4:6]), int(value[6:8])
    hour = minute = second = 0
    if len(value) > 8:
        if value[8] != "T":
            raise ValueError("Invalid calendar time")
        hour, minute, second = int(value[9:11]), int(value[11:13]), int(value[13:15])
    if not 1 <= month <= 12 or not 1 <= day <= _month_days(year, month):
        raise ValueError("Invalid calendar date")
    if hour > 23 or minute > 59 or second > 60:
        raise ValueError("Invalid calendar time")
    return _stamp(year, month, day, hour, minute, min(second, 59))


def _moment(params, value):
    if len(value) == 8:
        return _date(value), "date", None
    if value.endswith("Z"):
        return _date(value), "utc", None
    tzid = _parameter(params, "TZID")
    return _date(value), "zone" if tzid else "local", tzid


def _duration(value):
    if not value.startswith("P"):
        raise ValueError("Invalid calendar duration")
    units = {"W": 7 * DAY, "D": DAY, "H": 3600, "M": 60, "S": 1}
    total, digits = 0, ""
    for character in value[1:]:
        if character.isdigit():
            digits += character
        elif character == "T" and not digits:
            continue
        elif character in units and digits:
            total += int(digits) * units[character]
            digits = ""
        else:
            raise ValueError("Invalid calendar duration")
    if digits or total == 0:
        raise ValueError("Invalid calendar duration")
    return total


def _title(value):
    decoded = []
    index = 0
    while index < len(value):
        char = value[index]
        if char == "\\" and index + 1 < len(value):
            index += 1
            char = value[index]
            if char in ("n", "N"):
                char = " "
        if ord(char) >= 32 or char.isspace():
            decoded.append(char)
        index += 1
    return " ".join("".join(decoded).split())[:100] or "Untitled event"


def _month_days(year, month):
    if month == 2:
        return 29 if year % 4 == 0 and (year % 100 != 0 or year % 400 == 0) else 28
    return 30 if month in (4, 6, 9, 11) else 31


def _weekday(value):
    return time.gmtime(value)[6]


def _by_day(value):
    return [(int(day[:-2] or "0"), WEEKDAYS.index(day[-2:])) for day in value.split(",")]


def _numbers(value, low, high):
    result = tuple(int(number) for number in value.split(",")) if value else ()
    if any(number == 0 or not low <= number <= high for number in result):
        raise ValueError("Invalid recurrence rule")
    return result


def _rule(value):
    if not value:
        return None
    parts = dict(item.split("=", 1) for item in value.split(";"))
    supported = ("FREQ", "INTERVAL", "COUNT", "UNTIL", "BYMONTH", "BYMONTHDAY",
                 "BYDAY", "BYSETPOS", "WKST")
    freq = parts.get("FREQ")
    if freq not in ("DAILY", "WEEKLY", "MONTHLY", "YEARLY") or any(k not in supported for k in parts):
        raise ValueError("Unsupported recurrence rule")
    interval = int(parts.get("INTERVAL", "1"))
    count = int(parts["COUNT"]) if "COUNT" in parts else None
    if interval < 1 or (count is not None and count < 1):
        raise ValueError("Invalid recurrence rule")
    by_month = _numbers(parts.get("BYMONTH"), 1, 12)
    by_date = _numbers(parts.get("BYMONTHDAY"), -31, 31)
    by_day = _by_day(parts["BYDAY"]) if "BYDAY" in parts else ()
    if any(ordinal for ordinal, _ in by_day):
        if freq not in ("MONTHLY", "YEARLY") or (freq == "YEARLY" and not by_month):
            raise ValueError("Unsupported ordinal weekday")
    if freq == "WEEKLY" and by_date:
        raise ValueError("Invalid recurrence rule")
    return (freq, interval, count, parts.get("UNTIL"), by_month, by_date, by_day,
            _numbers(parts.get("BYSETPOS"), -366, 366), WEEKDAYS.index(parts.get("WKST", "MO")))


def _month_candidates(year, month, start_day, by_date, by_day, clock):
    length = _month_days(year, month)
    first = _stamp(year, month, 1, *clock)
    first_weekday = _weekday(first)
    for day in range(1, length + 1):
        if by_date and day not in by_date and day - length - 1 not in by_date:
            continue
        if by_day:
            weekday = (first_weekday + day - 1) % 7
            forward = (day - 1) // 7 + 1
            backward = -((length - day) // 7 + 1)
            if not any(target == weekday and ordinal in (0, forward, backward)
                       for ordinal, target in by_day):
                continue
        elif not by_date and day != start_day:
            continue
        yield first + (day - 1) * DAY


def _recurrences(start, rule, lower, upper, to_utc):
    """Generate bounded RRULE starts in the event's own wall time."""
    if rule is None or start >= upper:
        return
    freq, interval, count, until, months, dates, days, positions, week_start = rule
    until_utc = bool(until and until.endswith("Z"))
    until = _date(until) if until else None
    year, month, day, hour, minute, second, weekday, _ = time.gmtime(start)[:8]
    clock = (hour, minute, second)
    first_week = start - (weekday - week_start) % 7 * DAY
    lower_year, lower_month = time.gmtime(lower)[:2]
    if freq == "DAILY":
        period = (lower - start) // (DAY * interval)
    elif freq == "WEEKLY":
        period = (lower - first_week) // (7 * DAY * interval)
    elif freq == "MONTHLY":
        period = ((lower_year - year) * 12 + lower_month - month) // interval
    else:
        period = (lower_year - year) // interval
    period = 0 if count is not None else max(0, period)
    seen = 1  # DTSTART always counts, even when excluded later.
    while count is None or seen < count:
        if freq == "DAILY":
            anchor = start + period * interval * DAY
            if anchor >= upper:
                break
            year_at, month_at, date_at, _, _, _, weekday_at, _ = time.gmtime(anchor)[:8]
            length = _month_days(year_at, month_at)
            candidates = [anchor] if (
                (not months or month_at in months)
                and (not dates or date_at in dates or date_at - length - 1 in dates)
                and (not days or (0, weekday_at) in days)
            ) else []
        elif freq == "WEEKLY":
            anchor = first_week + period * interval * 7 * DAY
            if anchor >= upper:
                break
            offsets = sorted({(target - week_start) % 7 for _, target in days})
            candidates = [anchor + offset * DAY for offset in offsets or [(weekday - week_start) % 7]]
            if months:
                candidates = [candidate for candidate in candidates if time.gmtime(candidate)[1] in months]
        elif freq == "MONTHLY":
            year_offset, month_index = divmod(month - 1 + period * interval, 12)
            year_at, month_at = year + year_offset, month_index + 1
            if _stamp(year_at, month_at, 1) >= upper:
                break
            candidates = list(_month_candidates(year_at, month_at, day, dates, days, clock)) \
                if not months or month_at in months else []
        else:
            year_at = year + period * interval
            if _stamp(year_at, 1, 1) >= upper:
                break
            year_months = sorted(set(months)) if months else (range(1, 13) if dates or days else (month,))
            candidates = []
            for month_at in year_months:
                candidates.extend(_month_candidates(year_at, month_at, day, dates, days, clock))
        if positions:
            indices = (position - 1 if position > 0 else len(candidates) + position for position in positions)
            candidates = sorted({candidates[index] for index in indices if 0 <= index < len(candidates)})
        for candidate in candidates:
            if candidate <= start:
                continue
            if candidate >= upper or (until is not None and (to_utc(candidate) if until_utc else candidate) > until):
                return
            seen += 1
            if candidate >= lower:
                yield candidate
            if count is not None and seen >= count:
                return
        period += 1


class CalendarReader:
    """Accept HTTP chunks and retain fields used by the agenda."""

    def __init__(self, today=None):
        self.events = []
        self.zones = {}
        self.stack = []
        self.fields = None
        self.zone_id = None
        self.observances = None
        self.complete = False
        self.tail = b""
        self.line = b""
        self.first_line = True
        self.keep = {name.encode() for name in EVENT_FIELDS + ZONE_FIELDS + ("BEGIN", "END", "TZID")}
        # Leave enough room for events that overlap midnight or use another
        # time zone. Retain future events for display during a network outage.
        self.cutoff = today - 2 * DAY if today is not None else None

    def write(self, chunk):
        data = self.tail + bytes(chunk)
        position = 0
        while True:
            end = data.find(b"\n", position)
            if end == -1:
                self.tail = data[position:]
                if len(self.tail) > MAX_LINE_BYTES:
                    raise ValueError("Calendar line too long")
                break
            if end - position > MAX_LINE_BYTES:
                raise ValueError("Calendar line too long")
            self._physical_line(data[position:end].rstrip(b"\r"))
            position = end + 1

    def _physical_line(self, line):
        if self.first_line:
            self.first_line = False
            if line.startswith(b"\xef\xbb\xbf"):
                line = line[3:]
        if line.startswith((b" ", b"\t")):
            if self.line:
                if len(self.line) + len(line) > MAX_LINE_BYTES + 1:
                    raise ValueError("Calendar property too long")
                self.line += line[1:]
            return
        if self.line:
            self._property_line()
        # Ignore unused values before decoding or unfolding them. DTSTART and
        # RECURRENCE-ID still work when their parameters continue on a new line.
        prefix = line[:24].upper()
        key = prefix.partition(b":")[0].partition(b";")[0]
        folded = key and len(key) == len(line) and any(name.startswith(key) for name in self.keep)
        self.line = line if key in self.keep or folded else b""

    def _property_line(self):
        key, params, value = _property(self.line.decode("utf-8"))
        stack = self.stack
        if key == "BEGIN":
            parent = stack[-1] if stack else None
            stack.append(value)
            if value == "VCALENDAR" and parent is None:
                self.complete = False
            elif parent == "VCALENDAR" and value == "VTIMEZONE":
                self.zone_id, self.observances = None, []
            elif (parent == "VCALENDAR" and value == "VEVENT") or (
                parent == "VTIMEZONE" and value in ("STANDARD", "DAYLIGHT")
            ):
                self.fields = {}
            return
        if key == "END":
            if not stack or stack.pop() != value:
                raise ValueError("Invalid calendar components")
            if stack == ["VCALENDAR"] and value == "VEVENT":
                if self._relevant_event():
                    self.events.append(self.fields)
                self.fields = None
            elif stack == ["VCALENDAR", "VTIMEZONE"] and value in ("STANDARD", "DAYLIGHT"):
                self.observances.append(self.fields)
                self.fields = None
            elif stack == ["VCALENDAR"] and value == "VTIMEZONE" and self.zone_id:
                self.zones[self.zone_id] = self.observances
            elif not stack and value == "VCALENDAR":
                self.complete = True
            return
        if stack == ["VCALENDAR", "VTIMEZONE"] and key == "TZID":
            self.zone_id = value
        if self.fields is not None and (
            (stack == ["VCALENDAR", "VEVENT"] and key in EVENT_FIELDS)
            or (stack and stack[-1] in ("STANDARD", "DAYLIGHT") and key in ZONE_FIELDS)
        ):
            self.fields.setdefault(key, []).append((params, value))

    def _relevant_event(self):
        fields = self.fields
        if self.cutoff is None or any(key in fields for key in ("RRULE", "RDATE", "RECURRENCE-ID")):
            return True
        if "DTSTART" not in fields:
            return False
        try:
            start, kind, _ = _moment(*fields["DTSTART"][0])
            if start >= self.cutoff:
                return True
            if "DTEND" in fields:
                end = _moment(*fields["DTEND"][0])[0]
            elif "DURATION" in fields:
                end = start + _duration(_get(fields, "DURATION"))
            else:
                end = start + (DAY if kind == "date" else 0)
            return end >= self.cutoff
        except (TypeError, ValueError, OverflowError):
            return True

    def finish(self):
        if self.tail:
            self._physical_line(self.tail.rstrip(b"\r"))
            self.tail = b""
        if self.line:
            self._property_line()
            self.line = b""
        if self.stack or not self.complete:
            raise ValueError("Incomplete calendar response")
        return self.events, self.zones


def read_calendar(data):
    reader = CalendarReader()
    reader.write(data)
    return reader.finish()


def _get(fields, name):
    return fields.get(name, (("", ""),))[0][1]


def _offset(value):
    if len(value) not in (5, 7) or value[0] not in "+-":
        raise ValueError("Invalid time zone offset")
    seconds = int(value[1:3]) * 3600 + int(value[3:5]) * 60 + int(value[5:] or "0")
    return -seconds if value[0] == "-" else seconds


class CalendarZones:
    def __init__(self, zones, fallback):
        self.zones = zones
        self.fallback = fallback
        self.transitions = {}

    def offset(self, tzid, local):
        observances = self.zones.get(tzid)
        if not observances:
            return self.fallback(tzid, local)
        year = time.gmtime(local)[0]
        key = (tzid, year)
        if key not in self.transitions:
            lower = _stamp(year - 2, 1, 1)
            upper = _stamp(year + 1, 1, 1)
            changes = []
            for fields in observances:
                start = _date(_get(fields, "DTSTART"))
                previous = _offset(_get(fields, "TZOFFSETFROM"))
                current = _offset(_get(fields, "TZOFFSETTO"))
                changes.append((start, previous, current))
                rule = _rule(_get(fields, "RRULE"))
                for candidate in _recurrences(start, rule, lower, upper, lambda ns, previous=previous: ns - previous):
                    changes.append((candidate, previous, current))
                for _, values in fields.get("RDATE", ()):
                    for value in values.split(","):
                        changes.append((_date(value), previous, current))
            self.transitions[key] = sorted(changes)
        changes = self.transitions[key]
        result = changes[0][1]
        for start, previous, current in changes:
            # During a repeated hour keep the earlier offset. In a gap use
            # the offset before the jump, as iCalendar does.
            if local < start + max(0, current - previous):
                break
            result = current
        return result


def _utc(value, kind, tzid, zones):
    return value - zones.offset(tzid, value) if kind == "zone" else value


def _key(moment, zones):
    value, kind, tzid = moment
    return ("utc" if kind == "zone" else kind), _utc(value, kind, tzid, zones)


def _entries(fields, zones, lower, upper, local_offset, overrides, title):
    start, kind, tzid = _moment(*fields["DTSTART"][0])
    def utc(value):
        return _utc(value, kind, tzid, zones)

    length = DAY if kind == "date" else 0
    if "DTEND" in fields:
        end = _moment(*fields["DTEND"][0])
        length = _utc(*end, zones) - utc(start)
    elif "DURATION" in fields:
        length = _duration(_get(fields, "DURATION"))
    duration = max(length, 0)
    # A UTC event or an event in another zone can be on a different calendar day.
    bounds = (lower - duration - 2 * DAY, upper + 2 * DAY)
    skipped = set(overrides)
    for params, values in fields.get("EXDATE", ()):
        for value in values.split(","):
            skipped.add(_key(_moment(params, value), zones))
    rdates = {}
    for params, values in fields.get("RDATE", ()):
        for value in values.split(","):
            value, separator, end = value.partition("/")
            moment = _moment(params, value)
            length = duration
            if separator:
                length = _duration(end) if end.startswith("P") else _utc(*_moment(params, end), zones) - _utc(*moment, zones)
            rdates[_key(moment, zones)] = (moment, max(0, length))
    candidates = [(start, kind, tzid)]
    partial = False
    try:
        rule = _rule(_get(fields, "RRULE"))
        candidates.extend((value, kind, tzid) for value in _recurrences(start, rule, *bounds, utc))
    except ValueError:
        partial = True
    distinct = dict(rdates)
    for moment in candidates:
        key = _key(moment, zones)
        if key not in distinct:
            distinct[key] = (moment, duration)

    entries = []
    for key, (moment, length) in distinct.items():
        if key in skipped:
            continue
        value, event_kind, event_zone = moment
        start_time = _utc(value, event_kind, event_zone, zones)
        if event_kind in ("utc", "zone"):
            first = start_time + local_offset(start_time) * 60
            last = start_time + length + local_offset(start_time + length) * 60
        else:
            first, last = start_time, start_time + length
        if first < upper and (first >= lower or last > lower):
            entries.append((first, max(first, last), event_kind == "date", title))
    return entries, partial


def agenda(calendar, today, local_offset, zone_offset, upcoming_days=DEFAULT_UPCOMING_DAYS):
    """Return dated rows for Today and the selected number of following days."""
    events, definitions = calendar
    zones = CalendarZones(definitions, zone_offset)
    upper = today + (upcoming_days + 1) * DAY
    overrides, titles = {}, {}
    partial = False
    for fields in events:
        uid = _get(fields, "UID")
        if uid and "RECURRENCE-ID" in fields:
            try:
                key = _key(_moment(*fields["RECURRENCE-ID"][0]), zones)
                overrides.setdefault(uid, set()).add(key)
            except (TypeError, ValueError):
                partial = True
        elif uid and "SUMMARY" in fields:
            titles[uid] = _title(_get(fields, "SUMMARY"))

    today_rows, upcoming_rows = [], []
    for fields in events:
        if "DTSTART" not in fields or _get(fields, "STATUS").upper() == "CANCELLED":
            continue
        uid = _get(fields, "UID")
        title = _title(_get(fields, "SUMMARY")) if "SUMMARY" in fields else titles.get(uid, "Untitled event")
        skipped = overrides.get(uid, ()) if "RECURRENCE-ID" not in fields else ()
        try:
            rows, incomplete = _entries(fields, zones, today, upper, local_offset, skipped, title)
            partial |= incomplete
        except (TypeError, ValueError, OverflowError):
            partial = True
            continue
        for row in rows:
            start, end, _, _ = row
            if start < today + DAY:
                today_rows.append(row)
            else:
                upcoming_rows.append(row)
    def order(row):
        return max(row[0], today) // DAY, not row[2], row[0], row[3]

    return sorted(set(today_rows), key=order), sorted(set(upcoming_rows), key=order), partial
