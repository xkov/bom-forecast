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
OUT = "forecast.ics"
API = "https://api.weather.bom.gov.au/v1"
UA = {"User-Agent": "Mozilla/5.0 (personal calendar forecast script)"}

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
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def from_app_api():
    q = urllib.parse.urlencode({"search": SUBURB})
    hits = json.loads(get(f"{API}/locations?{q}"))["data"]
    hit = next((h for h in hits if h.get("state") == STATE
                and h["name"].lower() == SUBURB.lower()), None)
    if hit is None:
        raise RuntimeError(f"{SUBURB} not found in BOM search")
    gh = hit["geohash"][:6]
    data = json.loads(get(f"{API}/locations/{gh}/forecasts/daily"))["data"]
    days = []
    for d in data:
        # 'date' is the UTC instant of local midnight -> convert to local date
        utc = dt.datetime.fromisoformat(d["date"].replace("Z", "+00:00"))
        local = utc.astimezone(TZ)
        date = (local + dt.timedelta(hours=12)).date()  # robust to DST edges
        days.append((date, d.get("temp_max"), d.get("temp_min"),
                     d.get("icon_descriptor"), d.get("short_text")))
    return days, f"{hit['name']} (BOM app API)"


def from_ftp():
    import ftplib
    import io
    import xml.etree.ElementTree as ET
    buf = io.BytesIO()
    with ftplib.FTP("ftp.bom.gov.au", timeout=60) as ftp:
        ftp.login()
        ftp.retrbinary("RETR /anon/gen/fwo/IDV10450.xml", buf.write)
    root = ET.fromstring(buf.getvalue())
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
                days.append((date, float(tmax) if tmax else None,
                             float(tmin) if tmin else None, icon,
                             texts.get("precis")))
            return days, f"{FALLBACK_TOWN} (BOM FTP précis)"
    raise RuntimeError("Melbourne not found in IDV10450.xml")


def fmt(t):
    return "–" if t is None else f"{round(t)}°"


def esc(s):
    return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")


def build(days, source):
    today = dt.datetime.now(TZ).date()
    days = sorted({d[0]: d for d in days}.values())
    days = [d for d in days if d[0] >= today][:7]
    # Match the BOM app: once today's minimum has passed, BOM drops it,
    # so show tonight's low (the next day's minimum) instead.
    if len(days) > 1 and days[0][2] is None:
        d = days[0]
        days[0] = (d[0], d[1], days[1][2], d[3], d[4])
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0",
             "PRODID:-//bom-forecast//EN", "CALSCALE:GREGORIAN",
             "X-WR-CALNAME:BOM Forecast", f"X-WR-TIMEZONE:{TZ.key}",
             "REFRESH-INTERVAL;VALUE=DURATION:PT1H",
             "X-PUBLISHED-TTL:PT1H"]
    for date, tmax, tmin, icon, text in days:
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
                  f"DESCRIPTION:{esc('Source: ' + source)}",
                  "TRANSP:TRANSPARENT", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


def main():
    try:
        days, source = from_app_api()
        assert days
    except Exception as e:
        print(f"App API failed ({e!r}); falling back to FTP", file=sys.stderr)
        days, source = from_ftp()
    ics = build(days, source)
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
