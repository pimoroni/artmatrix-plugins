"""Wall Calendar for the Pimoroni Art Matrix."""

import json
import network
import os
import time

import timezones
from easing import easeInOutCubic
from plugin_config import plugin_config
# The firmware imports plugins by absolute file path.
ical = __import__(__name__ + "/ical")
feed = __import__(__name__ + "/feed")
layout = __import__(__name__ + "/layout")

CONFIG_PATH = "/lib/plugins/wall_calendar/config.json"
PAGE_MS = 7000
SLIDE_MS = 1500
MAX_UPCOMING_DAYS = 30
SHIFT_MS = 120000
SHIFTS = ((0, 0), (2, 1), (-1, 2), (-2, -1), (1, -2), (2, -1), (-2, 1))
DEMO_DAY = (2026, 12, 10, 0, 0, 0, 0, 0)

# Common IDs used by feeds that leave out VTIMEZONE. Their rules come from
# the firmware's time zone choices, including its daylight-saving rules.
ZONE_KEYS = {
    "UTC": "utc", "Etc/UTC": "utc", "GMT": "utc",
    "America/Los_Angeles": "pacific", "America/Vancouver": "pacific",
    "America/Denver": "mountain", "America/Edmonton": "mountain",
    "America/Phoenix": "arizona", "America/Chicago": "central",
    "America/Winnipeg": "central", "America/New_York": "eastern",
    "America/Toronto": "eastern", "America/Halifax": "atlantic",
    "America/St_Johns": "newfoundland", "America/Anchorage": "alaska",
    "Pacific/Honolulu": "hawaii", "Europe/London": "uk",
    "Europe/Paris": "central_europe", "Europe/Berlin": "central_europe",
    "Europe/Amsterdam": "central_europe", "Europe/Rome": "central_europe",
    "Europe/Madrid": "central_europe", "Europe/Helsinki": "eastern_europe",
    "Asia/Tokyo": "japan", "Asia/Shanghai": "china", "Asia/Singapore": "china",
    "Asia/Kolkata": "india", "Australia/Sydney": "sydney",
    "Australia/Melbourne": "sydney", "Australia/Brisbane": "brisbane",
    "Australia/Perth": "china", "Pacific/Auckland": "nz",
}

DEFAULTS = {
    "feed_url": "", "calendar_name": "",
    "second_feed_url": "", "second_calendar_name": "",
    "third_feed_url": "", "third_calendar_name": "",
    "mode": "demo",
    "upcoming_days": ical.DEFAULT_UPCOMING_DAYS,
    "page_transition": "slide",
}
FIELDS = (
    ("feed_url", "calendar_name"),
    ("second_feed_url", "second_calendar_name"),
    ("third_feed_url", "third_calendar_name"),
)


def _day_count(value):
    try:
        return max(1, min(MAX_UPCOMING_DAYS, int(value)))
    except (TypeError, ValueError, OverflowError):
        return ical.DEFAULT_UPCOMING_DAYS


settings = plugin_config("wall_calendar", DEFAULTS)
upcoming_days = _day_count(settings["upcoming_days"])
page_transition = "instant" if settings["page_transition"] == "instant" else "slide"
demo = settings["mode"] != "live"


def _title(value):
    safe = "".join(char for char in value if ord(char) >= 32)
    return " ".join(safe.split())[:18]


def _html(value):
    return value.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")


def process_config(form):
    # Password fields are intentionally blank when the settings page is rendered.
    saved = dict(settings)
    clear = form.get("clear_url")
    if clear == "1":  # Older firmware page submissions used this value.
        clear = "feed_url"
    if any(clear == url_field for url_field, _ in FIELDS):
        saved[clear] = ""
    else:
        for url_field, name_field in FIELDS:
            url = form.get(url_field, "").strip()
            if url:
                feed.parse_url(url)
                saved[url_field] = url
            if name_field in form:
                saved[name_field] = _title(form[name_field])
        if "upcoming_days" in form:
            saved["upcoming_days"] = _day_count(form["upcoming_days"])
        if "page_transition" in form:
            saved["page_transition"] = "instant" if form["page_transition"] == "instant" else "slide"
        saved["mode"] = "demo" if "demo" in form else "live"
    temp_path = CONFIG_PATH + ".part"
    with open(temp_path, "w") as file:
        json.dump(saved, file)
    os.rename(temp_path, CONFIG_PATH)


def _zone_offset(tzid, local):
    key = ZONE_KEYS.get(tzid)
    if key is None:
        raise ValueError("Unknown calendar time zone")
    for zone in timezones.ZONES:
        if zone[0] == key:
            _, _, minutes, rule = zone
            break
    else:
        raise ValueError("Unknown calendar time zone")
    if rule is None:
        return minutes * 60
    year = time.gmtime(local)[0]
    forward, back, in_utc = timezones.RULES[rule]
    offset = minutes * 60
    start = timezones.changeover(year, forward, minutes, in_utc) + offset + 3600
    end = timezones.changeover(year, back, minutes, in_utc) + offset + 3600
    summer = start <= local < end if start < end else local >= start or local < end
    return offset + 3600 if summer else offset


DEMO_ROWS = (
    (
        ((0, None, "Recycle day"), (0, 540, "Market run"), (0, 1110, "Pizza night")),
        ((1, 960, "Swim lesson"), (2, None, "Road trip"), (4, 1140, "Book club")),
    ),
    (
        ((0, None, "Library books"), (0, 630, "School fair"), (0, 1020, "Board games")),
        ((1, 660, "Bike ride"), (3, None, "Beach day"), (5, 900, "Piano lesson")),
    ),
    (
        ((0, None, "Garden day"), (0, 720, "Lunch out"), (0, 1050, "Movie night")),
        ((1, 600, "Library visit"), (2, None, "Camping"), (5, 1080, "Dinner out")),
    ),
)


def _demo_rows(day, index):
    groups = []
    for events in DEMO_ROWS[index]:
        rows = []
        for offset, minute, title in events:
            if offset > upcoming_days:
                continue
            date = day + offset * ical.DAY
            if minute is None:
                rows.append((date, date + ical.DAY, True, title))
            else:
                start = date + minute * 60
                rows.append((start, start + 3600, False, title))
        groups.append(rows)
    return groups


class CalendarSource:
    def __init__(self, index):
        url_field, name_field = FIELDS[index]
        self.index = index
        self.title = _title(settings[name_field])
        self.title_html = _html(self.title)
        self.has_url = bool(settings[url_field])
        self.fetcher = None
        if self.has_url and not demo:
            try:
                self.fetcher = feed.CalendarFeed(settings[url_field])
            except ValueError:
                pass
        self.calendar = None
        self.partial = False
        self.day = self.zone = None
        self.pages = []
        self.status = self.message = ""
        self.sync_status = "Demo mode" if demo else ("Waiting to sync" if self.has_url else "No feed URL")

    def _agenda(self, day, zone, source):
        if demo:
            today, upcoming = _demo_rows(day, self.index)
            partial = False
        elif source is not None:
            today, upcoming, partial = ical.agenda(source, day, timezones.utc_offset, _zone_offset, upcoming_days)
        else:
            today, upcoming, partial = [], [], False
        self.pages = layout.make_pages(screen, day, today, upcoming, upcoming_days)
        self.day, self.zone, self.partial = day, zone, partial

    def update(self, day, zone, valid_clock, online):
        changed = self.day != day or self.zone != zone
        if self.fetcher is not None and valid_clock:
            incoming = self.fetcher.update(online, day)
            if incoming is not None:
                try:
                    self._agenda(day, zone, incoming)
                except (ValueError, OverflowError, MemoryError):
                    self.fetcher.failed()
                else:
                    self.calendar = incoming
                    self.fetcher.synced()
                    changed = True
        if self.day != day or self.zone != zone:
            self._agenda(day, zone, self.calendar)

        if demo:
            self.status, self.message, self.sync_status = "DEMO", "", "Demo mode"
        elif self.fetcher is None:
            self.status = ""
            self.message = "Check feed URL" if self.has_url else "Set a feed URL"
            self.sync_status = self.message
        elif not valid_clock:
            self.status, self.message, self.sync_status = "", "Syncing clock", "Syncing clock"
        else:
            state = self.fetcher.status
            self.status = state.upper() or ("PARTIAL" if self.partial else "")
            self.message = (state or "Connecting") if self.calendar is None else ""
            synced = "Calendar synced. Some events could not be shown." if self.partial else "Calendar synced"
            self.sync_status = self.message or state or synced
        return changed


primary, secondary, tertiary = (CalendarSource(index) for index in range(len(FIELDS)))
sources = [source for source in (primary, secondary, tertiary) if source.has_url] or [primary]
wlan = network.WLAN(network.STA_IF) if any(source.fetcher is not None for source in sources) else None
pages = []
page_number = 0
page_elapsed = 0
shift_elapsed = 0
shift_number = 0
last_frame = None
slide_elapsed = None
slide_buffers = None
slide_keys = [None, None]


def _rebuild_rotation():
    global pages, page_number, page_elapsed
    current = pages[page_number] if pages else None
    pages = [
        source.pages[index] + (source,)
        for index in range(max(len(source.pages) for source in sources))
        for source in sources if index < len(source.pages)
    ]
    if current in pages:
        page_number = pages.index(current)
    else:
        page_number = min(page_number, len(pages) - 1)
        page_elapsed = 0


def _draw_page(target, index):
    source = pages[index][3]
    title = source.title if source.has_url else ""
    if not title and len(sources) > 1:
        title = "Calendar %d" % (source.index + 1)
    layout.draw(target, pages, index, source.status, source.message, SHIFTS[shift_number], title)


def _prepare_page(slot, index):
    source = pages[index][3]
    key = index, len(pages), pages[index], source.status, source.message, shift_number
    if slide_keys[slot] != key:
        _draw_page(slide_buffers[slot], index)
        slide_keys[slot] = key


def _prepare_slide():
    global slide_buffers
    if page_transition != "slide" or len(pages) < 2:
        return
    if slide_buffers is None:
        try:
            slide_buffers = (image(screen.width, screen.height), image(screen.width, screen.height))
        except MemoryError:
            slide_buffers = ()
    if slide_buffers:
        _prepare_page(0, page_number)
        _prepare_page(1, (page_number + 1) % len(pages))


def _next_page():
    global page_number, page_elapsed, slide_elapsed
    if page_transition == "slide" and slide_buffers and len(pages) > 1:
        slide_elapsed = 0
    page_number = (page_number + 1) % len(pages)
    page_elapsed = 0


def _finish_slide():
    global slide_elapsed, slide_buffers
    slide_elapsed = None
    slide_buffers = (slide_buffers[1], slide_buffers[0])
    slide_keys[0], slide_keys[1] = slide_keys[1], slide_keys[0]


def _render():
    if page_transition != "slide" or not slide_buffers or len(pages) < 2:
        _draw_page(screen, page_number)
    elif slide_elapsed is None:
        screen.blit(slide_buffers[0], vec2(0, 0))
    else:
        distance = int(screen.width * easeInOutCubic(slide_elapsed / SLIDE_MS) + 0.5)
        screen.blit(slide_buffers[0], vec2(-distance, 0))
        screen.blit(slide_buffers[1], vec2(screen.width - distance, 0))


def update():
    global page_elapsed, shift_number, shift_elapsed, last_frame, slide_elapsed
    tick = time.ticks_ms()
    elapsed = 0 if last_frame is None else time.ticks_diff(tick, last_frame)
    last_frame = tick
    if not 0 < elapsed < 500:
        elapsed = 0
    shift_elapsed += elapsed
    if shift_elapsed >= SHIFT_MS:
        shift_number = (shift_number + 1) % len(SHIFTS)
        shift_elapsed -= SHIFT_MS

    # Keep download and parsing work out of the short animation.
    if slide_elapsed is None:
        now = time.time()
        valid_clock = time.gmtime(now)[0] >= 2025
        zone = timezones.zone()[0] if valid_clock else None
        date = timezones.localtime()[:3] + (0, 0, 0, 0, 0) if valid_clock else DEMO_DAY
        day = time.mktime(date)
        online = wlan is not None and wlan.isconnected()
        changed = False
        for source in sources:
            changed |= source.update(day, zone, valid_clock, online)
        if changed:
            _rebuild_rotation()
        _prepare_slide()
        page_elapsed += elapsed
        if page_elapsed >= PAGE_MS:
            _next_page()
    else:
        slide_elapsed += elapsed
        if slide_elapsed >= SLIDE_MS:
            _finish_slide()

    _render()
