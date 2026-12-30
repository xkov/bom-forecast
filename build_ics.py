#!/usr/bin/env python3
"""Builds 7-day BOM forecast calendars, one all-day event per day.

Writes forecasts/forecast_<postcode>.ics for each entry in LOCATIONS.

Source 1: BOM's newer place/grid JSON API (suburb-level, undocumented).
Source 2: BOM anonymous FTP précis XML for Melbourne (official, fallback for
locations that have a fallback town).
"""
import datetime as dt
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

# ---- locations: one line each (suburb, state, postcode, fallback town) -----
# VIC only for now. The fallback town is used if the suburb API fails. Use
# None where Melbourne's forecast would be wrong: the old file is then kept.
LOCATIONS = [
    ("Bentleigh East", "VIC", "3165", "Melbourne"),
    ("Brunswick", "VIC", "3056", "Melbourne"),
    ("Bendigo", "VIC", "3550", None),
    ("Anglesea", "VIC", "3230", None),
    ("Melbourne", "VIC", "3000", "Melbourne"),
    ("Glen Huntly", "VIC", "3163", "Melbourne"),
]
OUT_DIR = "forecasts"
SUBURB = STATE = FALLBACK_TOWN = None  # set for each location by main()

TZ = ZoneInfo("Australia/Melbourne")
# Try BOM's suburb-level API first; on any failure use the Melbourne FTP feed.
# Set to False to skip the suburb API and always use the FTP feed.
USE_NEW_API = True
DAYS_TO_SHOW = 8  # today + 7 days ahead, as the BOM app shows
API = "https://api.bom.gov.au/apikey/v1"
# Browser-style headers: BOM's site tends to refuse obvious scripts.
UA = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/124.0.0.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-AU,en;q=0.9",
    "Referer": "https://weather.bom.gov.au/",
}
RETRY_WAITS = [3, 10]  # seconds to wait before retry 1, 2

# ---- icon remapping: edit freely ------------------------------------------
EMOJI = {
    "sunny": "☀️", "clear": "🌙", "mostly_sunny": "🌤️",
    "partly_cloudy": "⛅", "cloudy": "☁️", "hazy": "🌫️", "light_haze": "🌫️",
    "fog": "🌫️", "dusty": "🌫️", "frost": "❄️", "windy": "💨", "wind": "💨",
    "drizzle": "🌦️", "light_rain": "🌦️", "light_shower": "🌦️",
    "shower": "🌧️", "heavy_shower": "🌧️", "rain": "🌧️",
    "storm": "⛈️", "snow": "🌨️", "cyclone": "🌀", "tropical_cyclone": "🌀",
}
FALLBACK_EMOJI = "🌡️"
# BOM FTP précis forecast-icon-code -> descriptor
FTP_CODES = {
    "1": "sunny", "2": "clear", "3": "partly_cloudy", "4": "cloudy",
    "6": "hazy", "8": "light_rain", "9": "windy", "10": "fog", "11": "shower",
    "12": "rain", "13": "dusty", "14": "frost", "15": "snow", "16": "storm",
    "17": "light_shower", "18": "heavy_shower", "19": "cyclone",
}


def get(url):
    """Fetch a URL, retrying a few times on temporary-looking failures."""
    import time
    import urllib.error
    last = None
    for attempt in range(len(RETRY_WAITS) + 1):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            last = e
            if e.code not in (403, 429, 500, 502, 503, 504):
                raise
        except (urllib.error.URLError, TimeoutError) as e:
            last = e
        if attempt < len(RETRY_WAITS):
            wait = RETRY_WAITS[attempt]
            print(f"Request failed ({last!r}); retrying in {wait}s",
                  file=sys.stderr)
            time.sleep(wait)
    raise last


def local_date(date_utc, zone):
    """BOM 'date_utc' is the UTC instant of local midnight -> local date."""
    utc = dt.datetime.fromisoformat(date_utc.replace("Z", "+00:00"))
    return (utc.astimezone(zone) + dt.timedelta(hours=12)).date()


def first_sentence(text):
    if not text:
        return None
    return re.split(r"(?<=[.!?])\s", text.strip())[0].rstrip(".") or None


def mm(v):
    return f"{v:.1f}".rstrip("0").rstrip(".")


def try_get(url):
    """get() that logs the failing address instead of raising."""
    try:
        return json.loads(get(url))
    except Exception as e:
        print(f"FAILED {e!r}: {url}", file=sys.stderr)
        return None


def daily_texts(aac, tz, zone, *keys):
    """{local date: text} for one area, from the first of `keys` present."""
    q = urllib.parse.urlencode({"aac": aac, "timezone": tz})
    resp = try_get(f"{API}/forecasts/texts?{q}")
    out = {}
    for d in ((resp or {}).get("fcst") or {}).get("daily", []):
        sa = ((d.get("atm") or {}).get("surf_air") or {})
        w = sa.get("weather") or {}
        t = next((w[k] for k in keys if w.get(k)), None)
        if t and d.get("date_utc"):
            out[local_date(d["date_utc"], zone)] = t
    return out


def fetch_area_texts(place, tz, zone):
    """(long text, short précis) per local date (best effort)."""
    pid = place["id"]
    base = f"{API}/locations/places/details/place/{pid}"
    extra = urllib.parse.urlencode({
        "filter": "nearby_type:bom_stn,elevation:300,"
                  "capability:SENSOR_TEMPERATURE_DB,match_coastal_status:true",
        "radius": 100000, "nearby_limit": 10, "timezone": tz})
    details = None
    for url in (base, f"{base}?{extra}"):
        resp = try_get(url)
        if resp and resp.get("place"):
            details = resp["place"]
            break
    hier = (details or {}).get("location_hierarchy") or {}
    print("HIERARCHY:", json.dumps(
        {k: hier.get(k) for k in ("metropolitan", "precis_fcst")},
        ensure_ascii=False))
    metro = hier.get("metropolitan") or []
    # The short précis comes from the local précis area (e.g. Moorabbin).
    local = hier.get("precis_fcst") or {}
    precis = {}
    if local.get("aac"):
        precis = daily_texts(local["aac"], tz, zone, "precis_text")
        print("PRECIS AREA:", local, f"({len(precis)} days)")
    # Prefer the plain "Melbourne" area; skip warning-only areas.
    areas = sorted(
        (m for m in metro if "warning" not in m.get("description", "").lower()),
        key=lambda m: m.get("description", "").lower() != "melbourne")
    if local:
        areas.append(local)
    for area in areas:
        if not area.get("aac"):  # some places have a blank area code
            continue
        # Melbourne areas use metropolitan_text; regional towns use
        # locality_text.
        out = daily_texts(area["aac"], tz, zone,
                          "metropolitan_text", "locality_text")
        if out:
            print("TEXT AREA:", area)
            return out, precis
    return {}, precis


def from_new_api():
    q = urllib.parse.urlencode({
        "name": f"{SUBURB} {STATE}", "limit": 5, "website-sort": "true",
        "include-states": "true", "include-districts": "true"})
    cands = json.loads(get(
        f"{API}/locations/places/autocomplete?{q}"))["candidates"]
    place = next((c for c in cands if c.get("type") == "place"
                  and c.get("state") == STATE
                  and c["name"].lower() == SUBURB.lower()), None)
    if place is None:
        raise RuntimeError(f"{SUBURB} not found in BOM place search")
    grid = place["gridcells"]["forecast"]
    tz = place.get("timezone") or TZ.key
    zone = ZoneInfo(tz)
    print("PLACE:", place["id"], grid, tz)

    q = urllib.parse.urlencode({"timezone": tz})
    resp = json.loads(get(
        f"{API}/forecasts/daily/{grid['x']}/{grid['y']}?{q}"))
    issued = parse_time((resp.get("meta") or {}).get("issue_time_utc"))
    daily = (resp.get("fcst") or {}).get("daily") or []
    # DEBUG: show what BOM sent (see Actions log)
    print("RAW BOM META:", json.dumps(resp.get("meta"), ensure_ascii=False))
    print("RAW BOM DAY 1:", json.dumps(daily[:1], ensure_ascii=False))

    try:
        texts, precis = fetch_area_texts(place, tz, zone)
    except Exception as e:  # long text is a bonus; don't fail the build
        print(f"Area text unavailable ({e!r})", file=sys.stderr)
        texts, precis = {}, {}

    days = []
    for d in daily:
        date = local_date(d["date_utc"], zone)
        sa = (d.get("atm") or {}).get("surf_air") or {}
        precip = sa.get("precip") or {}
        lines = []
        if precip.get("any_probability_percent") is not None:
            lines.append(
                f"Chance of rain: {round(precip['any_probability_percent'])}%")
        amounts = []
        for k, v in precip.items():
            m = re.fullmatch(r"exceeding_(\d+)percentchance_total_mm", k)
            if m and v:
                amounts.append((int(m.group(1)), v))
        for pct, v in sorted(amounts, reverse=True):
            lines.append(f"{pct}% chance of at least {mm(v)} mm")
        long_text = texts.get(date)
        notes = "\n".join(filter(None, ["\n".join(lines), long_text]))
        code = (sa.get("weather") or {}).get("icon_code")
        icon = FTP_CODES.get(str(code)) if code is not None else None
        days.append((date, sa.get("temp_max_cel"), sa.get("temp_min_cel"),
                     icon, precis.get(date) or first_sentence(long_text), notes))
    return days, f"{place['name']} (BOM API)", issued


def from_ftp():
    import ftplib
    import io
    import xml.etree.ElementTree as ET
    buf = io.BytesIO()
    with ftplib.FTP("ftp.bom.gov.au", timeout=60) as ftp:
        ftp.login()
        ftp.retrbinary("RETR /anon/gen/fwo/IDV10450.xml", buf.write)
    root = ET.fromstring(buf.getvalue())
    issued = parse_time(root.findtext("amoc/issue-time-utc"))
    long_text = {}
    for area in root.iter("area"):
        if area.get("type") != "location" and \
                FALLBACK_TOWN in (area.get("description") or ""):
            for p in area.findall("forecast-period"):
                for t in p.findall("text"):
                    if t.get("type") in ("forecast", "precis") and t.text:
                        long_text.setdefault(p.get("index"), t.text)
    for area in root.iter("area"):
        if area.get("type") == "location" and \
                area.get("description") == FALLBACK_TOWN:
            days = []
            for p in area.findall("forecast-period"):
                date = dt.datetime.fromisoformat(
                    p.get("start-time-local")).date()
                vals = {e.get("type"): e.text
                        for e in p.findall("element")}
                tmax = vals.get("air_temperature_maximum")
                tmin = vals.get("air_temperature_minimum")
                icon = FTP_CODES.get(vals.get("forecast_icon_code", ""))
                texts = {t.get("type"): t.text for t in p.findall("text")}
                parts = []
                if texts.get("probability_of_precipitation"):
                    parts.append("Chance of rain: "
                                 + texts["probability_of_precipitation"])
                if vals.get("precipitation_range"):
                    parts.append("Possible rainfall: "
                                 + vals["precipitation_range"])
                notes = "\n".join(filter(None, [
                    "\n".join(parts),
                    long_text.get(p.get("index")) or texts.get("precis")]))
                days.append((date, float(tmax) if tmax else None,
                             float(tmin) if tmin else None, icon,
                             texts.get("precis"), notes))
            return days, f"{FALLBACK_TOWN} (BOM FTP précis)", issued
    raise RuntimeError(f"{FALLBACK_TOWN} not found in IDV10450.xml")


def parse_time(text):
    """Parse an ISO timestamp from BOM into an aware datetime, or None."""
    if not text:
        return None
    try:
        t = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return None


def issued_text(issued):
    """e.g. '5:00 pm AEDT' (with a date added if not issued today)."""
    if issued is None:
        return None
    t = issued.astimezone(TZ)
    h = t.hour % 12 or 12
    clock = f"{h}:{t.minute:02d} {'am' if t.hour < 12 else 'pm'} {t.tzname()}"
    if t.date() != dt.datetime.now(TZ).date():
        clock = f"{t:%a} {t.day} {t:%b}, {clock}"
    return clock


def fmt(t):
    return "–" if t is None else f"{round(t)}°"


def esc(s):
    return (s.replace("\\", "\\\\").replace(";", "\\;")
             .replace(",", "\\,").replace("\r", "").replace("\n", "\\n"))


def fold(line):
    """Fold long lines at 74 bytes (iCalendar requires <= 75)."""
    out, cur, size = [], "", 0
    for ch in line:
        n = len(ch.encode("utf-8"))
        if size + n > 74:
            out.append(cur)
            cur, size = " ", 1
        cur += ch
        size += n
    out.append(cur)
    return "\r\n".join(out)


def footer(notes, source, issued):
    out = (notes + "\n\n") if notes else ""
    out += "Data: " + source
    when = issued_text(issued)
    if when:
        out += "\nForecast updated: " + when
    return out


def is_complete(day):
    """A forecast day with both temperatures and an icon or some detail."""
    _, tmax, tmin, icon, _, notes = day
    return (tmax is not None and tmin is not None
            and not (icon is None and not notes))


def build(days, source, issued, calname):
    today = dt.datetime.now(TZ).date()
    days = sorted({d[0]: d for d in days}.values())
    days = [d for d in days if d[0] >= today]
    # BOM adds the newest day (day 8) later than the rest, so early in the
    # day it can arrive empty. Hide any future day that isn't complete yet;
    # it appears automatically once BOM issues it.
    days = [d for d in days if d[0] == today or is_complete(d)]
    days = days[:DAYS_TO_SHOW]
    # Match the BOM app: once today's minimum has passed, BOM drops it,
    # so show tonight's low (the next day's minimum) instead.
    if len(days) > 1 and days[0][2] is None:
        d = days[0]
        days[0] = (d[0], d[1], days[1][2], d[3], d[4], d[5])
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    slug = SUBURB.lower().replace(" ", "-")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0",
             "PRODID:-//bom-forecast//EN", "CALSCALE:GREGORIAN",
             f"X-WR-CALNAME:{calname}", f"X-WR-TIMEZONE:{TZ.key}",
             "REFRESH-INTERVAL;VALUE=DURATION:PT1H",
             "X-PUBLISHED-TTL:PT1H"]
    for date, tmax, tmin, icon, text, notes in days:
        temps = "/".join(fmt(t) for t in (tmin, tmax) if t is not None) or "–"
        text = (text or "").strip().rstrip(".")
        title = f"{EMOJI.get(icon, FALLBACK_EMOJI)} {temps} {text}".rstrip()
        nxt = date + dt.timedelta(days=1)
        lines += ["BEGIN:VEVENT",
                  f"UID:bom-forecast-{date:%Y%m%d}@{slug}",
                  f"DTSTAMP:{stamp}",
                  f"DTSTART;VALUE=DATE:{date:%Y%m%d}",
                  f"DTEND;VALUE=DATE:{nxt:%Y%m%d}",
                  f"SUMMARY:{esc(title)}",
                  f"DESCRIPTION:{esc(footer(notes, source, issued))}",
                  "TRANSP:TRANSPARENT", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold(l) for l in lines) + "\r\n"


def write_if_changed(path, ics, source):
    """Keep the file stable if only the timestamp would change."""
    strip = lambda s: "\n".join(l for l in s.splitlines()
                                if not l.startswith("DTSTAMP"))
    try:
        with open(path, encoding="utf-8") as f:
            if strip(f.read()) == strip(ics):
                print(f"No change: {path}")
                return
    except FileNotFoundError:
        pass
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(ics)
    print(f"Wrote {path} from {source}")


def build_location(postcode):
    days = None
    if USE_NEW_API:
        try:
            days, source, issued = from_new_api()
            assert days
        except Exception as e:
            print(f"BOM API failed ({e!r}); using FTP", file=sys.stderr)
            days = None
    if not days:
        if FALLBACK_TOWN is None:
            raise RuntimeError("no forecast from BOM API and no fallback")
        days, source, issued = from_ftp()
    ics = build(days, source, issued, f"BOM Forecast {SUBURB}")
    write_if_changed(f"{OUT_DIR}/forecast_{postcode}.ics", ics, source)


def main():
    global SUBURB, STATE, FALLBACK_TOWN
    os.makedirs(OUT_DIR, exist_ok=True)
    failed = []
    for SUBURB, STATE, postcode, FALLBACK_TOWN in LOCATIONS:
        try:
            build_location(postcode)
        except Exception as e:  # one bad location mustn't stop the others
            print(f"{SUBURB} failed: {e!r}", file=sys.stderr)
            failed.append(SUBURB)
    if failed:
        sys.exit("Failed: " + ", ".join(failed))


if __name__ == "__main__":
    main()
