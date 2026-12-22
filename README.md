# BOM Forecast Calendars

7-day weather forecasts shown as all-day events in subscribed calendars, one calendar per location. The data comes from the Australian Bureau of Meteorology (BOM). Currently covers selected locations in Victoria.

Each event looks like this:

```
⛅ 11°/20° Showers increasing
```

Open an event to see the chance of rain, possible rainfall, the longer forecast text, the data source and when BOM issued the forecast.

## How it works

A GitHub workflow runs `build_ics.py` regularly. The script downloads BOM's public forecast for each location and writes one calendar file per location, only saving a file when its forecast has changed. GitHub Pages publishes the files, and a calendar app subscribes to the web address of the one it wants.

If a location's forecast can't be downloaded, the script either uses BOM's Melbourne forecast (where suitable) or keeps the previous file.

## Files

| File | Purpose |
|---|---|
| `build_ics.py` | Downloads the forecasts and builds the calendar files |
| `.github/workflows/update.yml` | The workflow that runs the script |
| `forecasts/forecast_<postcode>.ics` | The calendar files (created automatically) |

## Adding a location

Add a line to `LOCATIONS` near the top of `build_ics.py`, giving the suburb, state, postcode and fallback town (`"Melbourne"`, or `None` for no fallback). Victorian locations only for now.

## Credit

Forecast data © Commonwealth of Australia, Bureau of Meteorology. This is a personal project and isn't affiliated with or endorsed by BOM.
