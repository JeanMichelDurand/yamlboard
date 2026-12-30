---
title: "Use MariaDB and MySQL with yamlboard"
description: "Connect yamlboard to MariaDB or MySQL: the mariadb extra, the PyMySQL URL, and why a report cannot offer median there."
---

# MariaDB and MySQL

```bash
pip install "yamlboard[mariadb]"                  # PyMySQL
```

```yaml
# reports/datasources.yml
maria: "mariadb+pymysql://reporting:${MARIADB_PASSWORD}@db:3306/warehouse"
mysql: "mysql+pymysql://reporting:${MYSQL_PASSWORD}@db:3306/warehouse"
```

- **No `median`.** MariaDB's `MEDIAN` is a window function only, so a report that offers `median` on a MariaDB or
  MySQL datasource is refused when the board loads; a field that lists no `measures` offers none. Offer `avg` instead.
  `p90` and `p95` are refused too.
- Sessions run in UTC (`SET time_zone = '+00:00'`).
- MySQL 8 with an older PyMySQL (1.1): *'cryptography' package is required* at sign-in. Run
  `pip install -U pymysql`.
- MySQL's `JSON` columns: a filter on one finds nothing. Cast it in the report's SQL: `cast(doc as char) as doc`.
- Use an account with `select` only.
