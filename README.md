# BOM Forecast in Apple Calendar

A 7-day weather forecast for Melbourne, shown as all-day events in a subscribed calendar for Apple devices. The data comes from the Australian Bureau of Meteorology (BOM). Currently works for 3165, VIC only with a fallback to Melbourne.

Each event looks like this:

```
⛅ 11°/20° Showers increasing
```

Open an event to see: the chance of rain, possible rainfall, the longer forecast text and when BOM issued the forecast.

## How it works

A GitHub workflow runs `build_ics.py` regularly. The script downloads BOM's public 3165 forecast and writes `forecast.ics`, only saving the file when the forecast has changed. GitHub Pages publishes the file, and a calendar app subscribes to its web address.

## Files

| File | Purpose |
|---|---|
| `build_ics.py` | Downloads the forecast and builds the calendar file |
| `.github/workflows/update.yml` | The workflow that runs the script |
| `forecast.ics` | The calendar file (created automatically) |

## Credit

Forecast data © Commonwealth of Australia, Bureau of Meteorology. This is a personal project and isn't affiliated with or endorsed by BOM.
