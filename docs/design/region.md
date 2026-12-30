# Regional settings: numbers, dates, currency, first day of the week

Status: accepted, 2026-12-30, for yamlboard 1.14, with the recommended answers, which the owner may still change. Built so far:
`board.yml`, the first day of the week, numbers and dates, currencies ([guide](../how-to/region.md)). "Tried" means a throwaway page or query run that day in one
Linux container (Streamlit 1.64, headless Chromium, DuckDB, SQLite).

Two different things carry this name. **How a figure is written** (*1,234.5* or *1 234,5*) changes nothing in it. **The first day
of the week** changes the totals of every chart by week. The second one decides where the settings live.

## Decisions

1. **A file of its own, `board.yml`, in the reports folder**, found as `access.yml` is:

    ```yaml
    region: fr-FR            # sets the lines below; each can also be written alone
    numbers: "1 234,56"
    dates: "31/12/2026"
    first_day: monday
    ```

    Not `theme.yml`: a theme can be given from elsewhere (`--theme`), and only `run` reads it. `alert`, `send`, `sql`, `export`,
    `check` and `test` must count the same weeks as the page, so all of them read this file, and no option replaces it. The time zone goes
    there too. A report already named `board.yml` stays a report.
2. **Without the file nothing changes**: same SQL, same pages, byte for byte.
3. **On screen and in emails only.** CSV and JSON files, addresses, the audit trail and the logs keep plain numbers and ISO dates.
   An Excel file holds real numbers and dates, which Excel writes its own way.
4. **Who wins**: the reader's own choice where there is one today (*Separators*), then the report, then `board.yml`, then the
   language, then what yamlboard writes today.
5. **The first day of the week is the board's alone.** Two reports of one dashboard that cut weeks differently would show two
   totals for the same week.
6. **A currency belongs to a field, never to the board**: `currency: EUR` on an amount. The region only says how it is written
   (*€1,234.50*, *1 234,50 €*). A board's currency would put the wrong sign on the first report in dollars, and nobody would see it.

## Weeks

Every database already starts its week on Monday (`dialects.py`). Another first day moves the date, cuts, and moves it back:
`trunc(week, x + n days) - n days`, with *n* = 1 for Sunday and 2 for Saturday. One method of the dialect, written per database. Tried
on DuckDB and SQLite for Monday, Saturday and Sunday, on 120 instants around a new year: right each time. The others are not tried;
CI runs PostgreSQL, MariaDB and Oracle. TimescaleDB's `time_bucket` takes an origin instead.

In Python, the same rule goes in `times.period_start`, `period_index` and `period_starts`, which fill the gaps of a chart and
give an alert its *last week*. One test compares Python and SQL on every database, for each first day.

- **Names.** `2026-W10` is ISO's week, from a Monday. A week that starts on another day has no name that everyone reads the same way, so it is
  named by its first day: `2026-03-01`, in the board's date order.
- **What someone already saved** (an address, a filter from a click) holds two dates: it keeps its old days, and says so by
  them. No silent change.
- **SQL written in a report** is not touched: a `date_trunc('week', …)` in it still starts on Monday. `validate` cannot tell for
  sure; the guide says it.

## Where each figure is written

| Where | How |
|---|---|
| Vega charts | `config.locale` of the chart. Tried: axes follow it |
| Plotly charts | `separators`, and `tickformat` for dates. Tried: axes follow them |
| Detail and pivot tables, KPI cards, emails, Gantt, graphs, maps | our own text: one function in place of the `f"{v:,}"` of today |
| A chart's labels | Weeks, months and days are text on a bar chart: they must still sort in time order, so the order comes from the dates, not from the text |
| The date box | Streamlit writes day, month and year in the three usual orders |

**A number typed in a filter is read as the board writes it.** Today `1,234` typed on a number means 1.234, although the page writes one
thousand two hundred and thirty-four that way (`query.search_filter` takes a lone comma for a decimal one). With `numbers:` set, there is
one reading: the board's. Without it, today's stays, as addresses may hold it.

## What this does not do

- **The calendar's first day follows the reader's browser.** Streamlit has no option for it. On a Sunday board, a French browser shows a
  Monday calendar; the days picked are right.
- **Dates typed in a filter stay ISO** (`2026-03-04`): *03/04* would mean two days.
- **A few small tables** (`st.dataframe`) are drawn by Streamlit. Which of them can follow the board is to be seen while building.
- The dev app and lite keep today's formats.

## For the owner to decide

1. `board.yml` rather than keys of `theme.yml` (decision 1). *Recommended.*
2. Currency on the field, none for the board (decision 6). *Recommended.* The roadmap's line says "currency" without saying whose.
3. A Sunday week named by its first day (*Weeks*), rather than by a number. *Recommended.*

## Order of work

1. `board.yml` and the first day of the week, on every database: the part that changes totals, alone in its patch.
2. Numbers and dates on screen and in emails.
3. The currency of a field.
4. The time zone, with a design of its own.
