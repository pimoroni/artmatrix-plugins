"""Two paginated agenda views for the 128x128 display."""

import time

WEEKDAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
ROW_HEIGHT = 23
WRAPPED_ROW_HEIGHT = 35
ROW_GAP = 2
ROWS_HEIGHT = 73
TITLE_WIDTH = 114

TITLE_FONT = rom_font.nope
WRAPPED_FONT = rom_font.yolk
TIME_FONT = rom_font.teatime
DATE_FONT = rom_font.match
HEADING_FONT = rom_font.holotype

BACKGROUND = color.rgb(0, 0, 0)
PANEL = color.rgb(14, 24, 32)
TEXT = color.rgb(238, 247, 245)
MUTED = color.rgb(160, 190, 201)
ACCENTS = (color.rgb(112, 237, 200), color.rgb(255, 192, 116))
DIVIDER = color.rgb(34, 53, 64)


def _date_label(value):
    _, month, day, _, _, _, weekday = time.gmtime(value)[:7]
    return "%s %s %d" % (WEEKDAYS[weekday], MONTHS[month - 1], day)


def _clock(value):
    hour, minute = time.gmtime(value)[3:5]
    return "%d:%02d %s" % (hour % 12 or 12, minute, "AM" if hour < 12 else "PM")


def _event_label(row, day, is_today):
    start, _, all_day, _ = row
    when = "All day" if all_day else ("Continues" if start < day else _clock(start))
    if not is_today:
        when = "%s %d  %s" % (WEEKDAYS[time.gmtime(start)[6]], time.gmtime(start)[2], when)
    return when


def _width(target, label):
    # The firmware bitmap measurement can omit non-ASCII glyphs.
    measured = "".join(char if ord(char) < 128 else "WW" for char in label)
    return target.measure_text(measured, 1)[0]


def _fitting_prefix(target, label, width, suffix=""):
    low, high = 0, len(label)
    while low < high:
        middle = (low + high + 1) // 2
        if _width(target, label[:middle] + suffix) <= width:
            low = middle
        else:
            high = middle - 1
    return low


def _fit(target, label, width):
    if _width(target, label) <= width:
        return label
    return label[:_fitting_prefix(target, label, width, "...")].rstrip() + "..."


def _title_lines(target, title):
    target.font = TITLE_FONT
    if _width(target, title) <= TITLE_WIDTH:
        return (title,)
    target.font = WRAPPED_FONT
    split = _fitting_prefix(target, title, TITLE_WIDTH)
    if split == len(title):
        split = len(title) // 2
    boundary = title.rfind(" ", 0, split + 1)
    if boundary > 0:
        split = boundary
    return title[:split].rstrip(), _fit(target, title[split:].lstrip(), TITLE_WIDTH)


def _row_height(lines):
    return WRAPPED_ROW_HEIGHT if len(lines) == 2 else ROW_HEIGHT


def make_pages(target, day, today, upcoming, upcoming_days):
    heading = "Tomorrow" if upcoming_days == 1 else "Next %d days" % upcoming_days
    groups = []
    for view, rows in enumerate((today, upcoming)):
        date = _date_label(day) if view == 0 else heading
        batch, chunks, used = [], [], 0
        for row in rows:
            lines = _title_lines(target, row[3])
            height = _row_height(lines)
            if used + height > ROWS_HEIGHT:
                chunks.append((view, date, batch))
                batch, used = [], 0
            batch.append((_event_label(row, day, view == 0), lines))
            used += height + ROW_GAP
        chunks.append((view, date, batch))
        groups.append(chunks)
    return [
        group[index]
        for index in range(max(len(groups[0]), len(groups[1])))
        for group in groups if index < len(group)
    ]


def _print(target, label, x, y, font, pen, max_width=114):
    target.font = font
    target.pen = pen
    target.text(_fit(target, label, max_width), vec2(x, y), 1)


def draw(target, pages, index, status, message, offset=(0, 0), name=""):
    dx, dy = offset

    def rect(x, y, width, height, pen):
        target.pen = pen
        target.rectangle(x + dx, y + dy, width, height)

    def text(label, x, y, font, pen, width=114):
        _print(target, label, x + dx, y + dy, font, pen, width)

    view, date, rows = pages[index][:3]
    accent = ACCENTS[view]
    target.pen = BACKGROUND
    target.clear()
    rect(7, 3, 27, 1, accent)
    text("TODAY" if view == 0 else "UPCOMING", 7, 7, HEADING_FONT, accent)
    text(date, 8, 22, DATE_FONT, MUTED)

    if message or not rows:
        rect(6, 36, 116, 68, PANEL)
        heading = message or ("Nothing today" if view == 0 else "No events ahead")
        text(heading, 12, 56, TITLE_FONT, TEXT, 104)
        if message in ("Set a feed URL", "Check feed URL"):
            text("Plugin settings", 12, 73, DATE_FONT, MUTED, 104)
    else:
        y = 35
        for when, lines in rows:
            height = _row_height(lines)
            rect(4, y, 120, height, PANEL)
            rect(7, y + 5, 2, 2, accent)
            text(when, 13, y + 1, TIME_FONT, accent, 108)
            target.pen = TEXT
            if len(lines) == 1:
                target.font = TITLE_FONT
                target.text(lines[0], vec2(7 + dx, y + 10 + dy), 1)
            else:
                target.font = WRAPPED_FONT
                target.text(lines[0], vec2(7 + dx, y + 13 + dy), 1)
                target.text(lines[1], vec2(7 + dx, y + 24 + dy), 1)
            y += height + ROW_GAP

    rect(7, 111, 114, 1, DIVIDER)
    if len(pages) == 2:
        left = 108
        for page in range(2):
            rect(left + page * 8, 118, 5, 3, accent if page == index else DIVIDER)
    else:
        page = "%d/%d" % (index + 1, len(pages))
        target.font = TIME_FONT
        left = 120 - int(target.measure_text(page, 1)[0])
        text(page, left, 114, TIME_FONT, MUTED, 55)
    if name:
        text(name, 8, 114, TIME_FONT, accent, left - 13)
        if status:
            rect(115, 5, 3, 3, MUTED if status == "DEMO" else ACCENTS[1])
    elif status:
        text(status, 8, 114, TIME_FONT, MUTED, 82)
