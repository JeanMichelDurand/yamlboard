---
title: "Search a long list of values"
description: "Let readers find a filter's or a parameter's value among millions by typing a few letters: choices in the report's YAML, the columns shown, row-level security, and the PostgreSQL indexes that keep it fast."
---

# Search a long list of values

A filter lists the first 500 values of its field. For a longer list, give the field `choices`: the reader types a few
letters, and the database finds the values that have them. A parameter can have [the same box](#on-a-parameter).

```yaml
result_columns:
  - name: customer
    filterable: true
    choices: {}            # searched in the report's own rows
```

Without a `sql`, each search runs the report's SQL. For a large table, or to search by a name and keep an id, write the list:

```yaml
  - name: point_id
    label: Measurement point
    filterable: true
    choices:
      sql: select id, description, unit, area from points
      value: id                    # what the filter keeps
      label: description           # what is read first
      show: [unit]                 # beside it
      search: {description: anywhere, id: start}
      narrowed_by: {area: area}    # a column of the list: the field whose filter narrows it
```

Only the values chosen in the other filter narrow the list, not *Exclude*, *Contains* or a range.

Every key is in [the reference](../reference/report-yaml.md#choices). `yamlboard validate` and `yamlboard check` check the list with the report.

## What the reader sees

- *Search* in the filter. Choices show from the third letter (`min_length`), 20 at most (`limit`): past that, *More than 20: keep typing*. A value
  that is exactly what was typed comes first, if its column is searched.
- The choices are ticked, by mouse or with Tab and Space. What is chosen stays under the list through other searches.
- On Streamlit 1.64 or later, the search starts as the reader stops typing. On an older one, and in yamlboard lite, it starts on Enter, and the box
  says so.
- The filter shows the label and the value. A value that is *not in the list* still filters: it may not exist, be out of the list as
  another filter narrows it, or not be this reader's to see. The page does not say which.
- Links and saved views hold the values, not the labels.

## On a parameter

For a value that the SQL itself needs, for instance to read one point of a very large table, give the same `choices` to a parameter. Its `sql` is
required:

```yaml
sql: select * from measures where point_id in (:point)
parameters:
  - name: point
    label: Measurement point
    required: true
    multiple: true                 # several may be ticked
    choices:
      sql: select id, description, area from points
      value: id
      label: description
      search: {description: anywhere, id: start}
      narrowed_by: {area: area}    # a column of the list: another parameter
```

- The search is above the other parameters. What is ticked applies with *Run*, so that a tick is never a query on the report's rows. The list of a
  parameter that another one narrows follows a value ticked there at once, and a value typed there after *Run*.
- Without `multiple`, a tick takes the place of the one before, and the SQL writes `= :point`.
- With `multiple`, the SQL writes `IN (:point)` or `NOT IN (:point)`, and the parameter is `required`. Each value is bound apart, 1,000 at most. For a list that may
  be left empty, use a field's filter. A `request:` to an API cannot take one.
- `default` takes a value or a list. So do an alert's `parameters`. In an address and with `-p`, several are a JSON list: `-p 'point=["S1/A","S1/B"]'`.
- When the other parameter changes, what is chosen stays, marked *not in the list* if it is no longer there.
- On a [dashboard](../concepts/board.md), the chart uses the parameter's default.

## Who sees which choices

The list is data: whoever may open the report may search all of it. If the report binds a [reader's values](../concepts/row-level-security.md),
the list must bind them too, or the report does not load:

```yaml
      sql: select id, description from points where site in (:reader_sites)
```

Only the columns of `value`, `label` and `show` can be searched, as a hidden one could be guessed letter by letter.

The [run log](run-log.md) has the length of what was typed, never its text. The [audit trail](audit-trail.md) has one `read` a tab for each list.

## Keep it fast

A search starts after a tenth of a second without a key, from the third letter on: measured, up to 3.8 searches a word, and 3.6 for someone who types fast, each followed by
a lookup of the exact value when there are more choices than listed. On a database that bills each query, or that
yamlboard cannot stop, raise `min_length`. A longer `limit` takes longer to draw: 50 choices, about 40 ms more than 20.

What is found is kept as the report's results are: for its `cache`, or until the [version of the data](cache.md#lists-that-are-searched) changes. Two readers
with other rights never share it.

A search stops after 5 seconds, or after the datasource's [`timeout`](query-timeout.md) if that is shorter. On PostgreSQL, DuckDB and SQLite, a search is stopped when its reader types more. On the
others, the next one waits for it.

**PostgreSQL** needs one index for each column searched, made for the way it is searched:

```sql
create extension if not exists pg_trgm;
create index on points using gin (description gin_trgm_ops);   -- description: anywhere
create index on points (lower(id) text_pattern_ops);           -- id: start
create index on points (id);                                   -- the labels of what is chosen, unless id is the key
```

Measured on PostgreSQL 16 with 2 million rows, the database alone: 1 ms for a rare word with the first index, 332 ms without any; 0.2 ms for
the start of an id with the second, 319 ms without. Keep `min_length` at 3: two letters took 896 ms even with the index. On a view, the
indexes go on its tables, and serve only if the view shows the column as it is.

**DuckDB and SQLite** read the whole list each time: on 2 million rows, up to 275 ms for DuckDB and 282 ms for SQLite. That needs no index.

**Other databases** were not measured. If a search is slow there, or billed by what it reads, keep a copy of the list in a small
database, and name it: `datasource: catalogue`.
