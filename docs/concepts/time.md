---
title: "Dates, times and grains"
description: "How yamlboard handles dates and times: ISO-8601 in UTC everywhere, and how a time grain is picked from the period a chart covers."
---

# Dates, times and grains

## UTC and ISO-8601

This is how a board counts unless its `board.yml` sets a [time zone](../how-to/time-zone.md). With one, instants are still bound and
kept in UTC; days, weeks, months and "today" are counted there.

The backend works in UTC only, and every date or time it accepts is ISO-8601. The board labels its date pickers
*(UTC)*; the same holds for the library and the command line.

- **In.** A day is `YYYY-MM-DD`. A timestamp is `YYYY-MM-DDTHH:MM[:SS[.ffffff]]` followed by `Z` or `±HH:MM`, and is
  converted to UTC. A time without a zone, `01/03/2026`, `2026-3-1` or a space instead of `T` is refused with an
  error naming the parameter. A day given to a timestamp is its midnight UTC.
- **Inside.** Values are bound as UTC, and every database session runs in UTC, so `current_date`, `now()` and
  `date_trunc('day', …)` mean UTC whatever the server's zone. Store `timestamp` (without zone) columns in UTC;
  yamlboard cannot tell otherwise.
- **Out.** Result timestamps are UTC. The CSV and JSON downloads write `YYYY-MM-DDTHH:MM:SSZ` and `YYYY-MM-DD`; the
  chart's time axis is UTC, not the browser's zone.

## Grains

A date grouped on rows or columns is cut into periods by a grain, one of the field's `grains`: `minute`, `hour`,
`day`, `week`, `month`, `quarter`, `year`, or `all` (minute to year on a `timestamp`, day to year on a `date`).
Its default follows the period the result covers: the **finest grain with at most 60 periods**, else the coarsest
allowed. With `grains: all`:

| Period shown | Default grain |
|---|---|
| up to 1 hour | minute |
| up to 2½ days | hour |
| up to 2 months | day |
| up to about 14 months | week |
| up to 5 years | month |
| up to 15 years | quarter |
| longer | year |

Periods are counted on the calendar, not by length (60 days from mid-January touch 3 months), and weeks are ISO
weeks, Monday to Sunday, unless the board's [`board.yml`](../how-to/region.md) says another first day. The period shown is the report's date range on that field (`ranges` with its `field`),
else its range written in the SQL, narrowed by a *between* or a *period* filter on the field. With no such range, the default is
the `view` grain, else the field's first grain. On the board, a new period resets the grain to its default; a grain
a reader picks holds until then.

## Partial periods

*Hide partial periods* (or `view.hide_partial: true`) leaves out the periods the result holds only part of, which
read lower than the others for want of time: on *One month to today* by day, the first day when the range starts mid-day,
and today. The report, a dashboard's chart, an emailed dashboard and an HTML file say how many groups are left out: *2 partial
hidden*.
