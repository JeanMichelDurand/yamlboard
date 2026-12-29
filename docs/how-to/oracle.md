---
title: "Use Oracle Database with yamlboard"
description: "Connect yamlboard to Oracle Database 12c or later without an Oracle client: the oracle extra, the service-name URL and upper-case name folding."
---

# Oracle

```bash
pip install "yamlboard[oracle]"                   # oracledb in thin mode: no Oracle client to install
```

```yaml
# reports/datasources.yml
ora: "oracle+oracledb://reporting:${ORA_PASSWORD}@db:1521/?service_name=ORCLPDB1"
```

Oracle 12c or later is needed (the paging uses `FETCH NEXT … ROWS`). Notes:

- Unquoted names fold to upper case; a field `name` matches its column ignoring case anyway.
- Time grains use `TRUNC(…, 'IW')` and so on: weeks start on Monday, as on the other databases.
- Sessions run in UTC (`ALTER SESSION`).
- A `TIMESTAMP WITH TIME ZONE` arrives without its zone, as the driver drops it: select `sys_extract_utc(col)`. In a
  report that [joins several datasources](join-datasources.md) such a column is refused.
- Use a read-only account: grant `select` on the views the reports read.

A report on Oracle's active session history by wait class, with colours per value, is
[`examples/reports/ash_activity.yml`](https://github.com/JeanMichelDurand/yamlboard/blob/main/examples/reports/ash_activity.yml).

To try yamlboard against a throwaway Oracle, the test suite uses `gvenzl/oracle-free:23-slim-faststart` (see
[Development](../development.md)).
