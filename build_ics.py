#!/usr/bin/env python3
"""Builds forecast.ics (7-day BOM forecast, one all-day event per day).

Source 1: BOM app JSON API (suburb-level, unofficial/undocumented).
Source 2: BOM anonymous FTP précis XML for Melbourne (official, fallback).
"""
import datetime as dt
import json
import sys
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

SUBURB = "Bentleigh East"
STATE = "VIC"
FALLBACK_TOWN = "Melbourne"
TZ = ZoneInfo("Australia/Melbourne")
# BOM's suburb-level app feed currently refuses requests from GitHub (403),
# so it is switched off. Set to True to try it first again.
USE_APP_API = False
OUT = "forecast.ics"
API = "https://api.weather.bom.gov.au/v1"
# Browser-style headers: BOM's site tends to refuse obvious scripts.
UA = {
    "User-Agent": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/124.0.0.0 Safari/537.36"),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-AU,en;q=0.9",
    "Referer": "https://weather.bom.gov.au/",
}
RETRY_WAITS = [5, 20, 45]  # seconds to wait before retry 1, 2, 3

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


def from_app_api():
    q = urllib.parse.urlencode({"search": SUBURB})
    hits = json.loads(get(f"{API}/locations?{q}"))["data"]
    hit = next((h for h in hits if h.get("state") == STATE
                and h["name"].lower() == SUBURB.lower()), None)
    if hit is None:
        raise RuntimeError(f"{SUBURB} not found in BOM search")
    gh = hit["geohash"][:6]
    resp = json.loads(get(f"{API}/locations/{gh}/forecasts/daily"))
    data = resp["data"]
    meta = resp.get("metadata") or {}
    # DEBUG: show what BOM sent (see Actions log)
    print("RAW BOM METADATA:", json.dumps(meta, indent=1, ensure_ascii=False))
    print("RAW BOM DATA:", json.dumps(data[:2], indent=1, ensure_ascii=False))
    issued = parse_time(meta.get("issue_time"))
    days = []
    for d in data:
        # 'date' is the UTC instant of local midnight -> convert to local date
        utc = dt.datetime.fromisoformat(d["date"].replace("Z", "+00:00"))
        local = utc.astimezone(TZ)
        date = (local + dt.timedelta(hours=12)).date()  # robust to DST edges
        rain = d.get("rain") or {}
        amt = rain.get("amount") or {}
        parts = []
        if rain.get("chance") is not None:
            parts.append(f"Chance of rain: {rain['chance']}%")
        if amt.get("max") is not None:
            parts.append(f"Possible rainfall: {amt.get('min') or 0} to "
                         f"{amt['max']} mm")
        notes = "\n".join(filter(None, [
            "\n".join(parts), d.get("extended_text")]))
        days.append((date, d.get("temp_max"), d.get("temp_min"),
                     d.get("icon_descriptor"), d.get("short_text"), notes))
    return days, f"{hit['name']} (BOM API)", issued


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
    raise RuntimeError("Melbourne not found in IDV10450.xml")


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


def build(days, source, issued=None):
    today = dt.datetime.now(TZ).date()
    days = sorted({d[0]: d for d in days}.values())
    days = [d for d in days if d[0] >= today][:7]
    # Match the BOM app: once today's minimum has passed, BOM drops it,
    # so show tonight's low (the next day's minimum) instead.
    if len(days) > 1 and days[0][2] is None:
        d = days[0]
        days[0] = (d[0], d[1], days[1][2], d[3], d[4], d[5])
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0",
             "PRODID:-//bom-forecast//EN", "CALSCALE:GREGORIAN",
             "X-WR-CALNAME:BOM Forecast", f"X-WR-TIMEZONE:{TZ.key}",
             "REFRESH-INTERVAL;VALUE=DURATION:PT1H",
             "X-PUBLISHED-TTL:PT1H"]
    for date, tmax, tmin, icon, text, notes in days:
        temps = "/".join(fmt(t) for t in (tmin, tmax) if t is not None) or "–"
        text = (text or "").strip().rstrip(".")
        title = f"{EMOJI.get(icon, FALLBACK_EMOJI)} {temps} {text}".rstrip()
        nxt = date + dt.timedelta(days=1)
        lines += ["BEGIN:VEVENT",
                  f"UID:bom-forecast-{date:%Y%m%d}@bentleigh-east",
                  f"DTSTAMP:{stamp}",
                  f"DTSTART;VALUE=DATE:{date:%Y%m%d}",
                  f"DTEND;VALUE=DATE:{nxt:%Y%m%d}",
                  f"SUMMARY:{esc(title)}",
                  f"DESCRIPTION:{esc(footer(notes, source, issued))}",
                  "TRANSP:TRANSPARENT", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(fold(l) for l in lines) + "\r\n"


def main():
    days = None
    if USE_APP_API:
        try:
            days, source, issued = from_app_api()
            assert days
        except Exception as e:
            print(f"App API failed ({e!r}); using FTP", file=sys.stderr)
            days = None
    if not days:
        days, source, issued = from_ftp()
    ics = build(days, source, issued)
    # keep file stable if only the timestamp would change
    try:
        old = open(OUT, encoding="utf-8").read()
        strip = lambda s: "\n".join(l for l in s.splitlines()
                                    if not l.startswith("DTSTAMP"))
        if strip(old) == strip(ics):
            print("No change"); return
    except FileNotFoundError:
        pass
    open(OUT, "w", encoding="utf-8", newline="").write(ics)
    print(f"Wrote {OUT} from {source}")


if __name__ == "__main__":
    main()
