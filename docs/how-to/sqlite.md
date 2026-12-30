---
title: "Use SQLite with yamlboard"
description: "Report on a SQLite database with yamlboard: the datasource URL, how dates must be stored, and the median and map requirements."
---

# SQLite

SQLite comes with Python: no extra.

```yaml
# reports/datasources.yml
lite: "sqlite:///data/app.sqlite"
```

- **Dates are text.** Store them `YYYY-MM-DD` or `YYYY-MM-DD HH:MM:SS`, in UTC: the form values are bound in and the
  grains return. SQLite has no session zone; its date functions are UTC already.
  The dev app drafts a text column as `date` or `timestamp` when every value of the preview is
  written that way or NULL; an empty text (`''`) keeps it text.
- **`median`**, `p90` and `p95` need SQLite 3.47 or later built with its percentile functions (Python 3.14's is). Without it, a field that lists no
  `measures` offers none; do not list one of them there.
- **A column holds any type**, whatever its table says. A text in a field declared `number` counts as 0 in a sum or an
  average, and is above every number in a `max`, which [the board refuses to draw](../concepts/fields.md): write NULL in
  its place in the report's SQL (`CASE WHEN typeof(amount) IN ('integer', 'real') THEN amount END`).
- **The map** needs SQLite's math functions (`floor`).
- A `.db`, `.sqlite` or `.sqlite3` file that starts with SQLite's header, given to the dev app (`yamlboard dev --url data/app.db`), opens as SQLite, read-only.
