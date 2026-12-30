# Write a report

One file per report, `reports/<id>.yml`. The file below is complete: change it rather than start from nothing.

```yaml
id: sales                        # unique in the folder; dashboards and links use it
title: Sales
description: Paid orders by order date, in euros, tax included. Refunds are not taken off.
owner: Sales operations
datasource: default
parameters:                      # typed by yamlboard, asked for as one period
  - {name: start, label: From, type: date}
  - {name: end, label: To, type: date}
ranges:
  - {start: start, end: end, field: order_date}   # yamlboard applies the period to this field
rules:
  - {param: start, other: end, rule: max_days, value: 366}
sql: |
  select order_id, order_date, region, product, amount
  from orders
  where status = 'paid'
result_columns:
  - {name: order_id, label: Order, measures: [count_distinct]}
  - {name: order_date, label: Date, type: date, filterable: true, groupable_rows: true, grains: [day, week, month]}
  - {name: region, label: Region, filterable: true, groupable: true}
  - {name: product, label: Product, filterable: true, groupable: true}
  - {name: amount, label: Amount, type: number, filterable: true, measures: [sum, avg]}
tests:
  - not_null: [order_id, order_date, amount]
  - unique: [order_id]
  - row_count: {min: 1}
view:
  chart: column-stacked
  rows: [order_date]
  columns: [region]
  measures: [{field: amount, aggregation: sum}]
```

## The SQL

- One row per thing (an order, a ticket), with every column a reader may want to filter or group by. yamlboard adds the
  `group by`, the filters and the period, in the database.
- **A share of rows is an average of 0 and 100**, one per row, and needs no `group by`: it stays right however a reader groups it.
  See `refunds` below.
- Aggregate in the SQL only when no measure of the rows gives the figure, or when the table is too large. Say so in the description: a
  reader who groups it again gets averages of averages.
- Use `sql: |`, so that the query keeps its lines. No `;` at the end.
- Name each column (`count(*) as orders`), and list in `result_columns` those a reader needs.
- When one row joins several (an order and its lines), an amount is repeated and its sum is wrong. Check the grain first.
  Then write one report per grain: amounts by order, quantities by line. An order's amount cannot be split by product without a rule:
  ask for it, never invent one.

```yaml
id: refunds
title: Share of refunded orders
description: Refunded orders, in percent of all orders, cancelled ones included, by the month the order was placed.
parameters:
  - {name: start, label: From, type: date}
  - {name: end, label: To, type: date}
ranges:
  - {start: start, end: end, field: order_date}
rules:
  - {param: start, other: end, rule: max_days, value: 1100}
sql: |
  select order_date, region, status,
         case when status = 'refunded' then 100.0 else 0.0 end as refunded
  from orders
result_columns:
  - {name: order_date, label: Date, type: date, filterable: true, groupable_rows: true, grains: [month, quarter]}
  - {name: region, label: Region, filterable: true, groupable: true}
  - {name: status, label: Status, filterable: true}
  - {name: refunded, label: refunded orders (%), type: number, measures: [avg]}
view:
  chart: line
  rows: [order_date]
  columns: [region]
  hide_partial: true
  measures: [{field: refunded, aggregation: avg}]
```

## The columns

| Key | What it gives |
|---|---|
| `type` | `string` (default), `integer`, `number`, `boolean`, `date` or `timestamp` |
| `filterable: true` | A filter |
| `groupable: true` | Grouping by it, in rows and as the split. `groupable_rows` and `groupable_columns` give one of them |
| `grains` | For a date or a timestamp that is grouped: `day`, `week`, `month`, `quarter`, `year`, and for a timestamp `minute`, `hour` |
| `currency` | On an amount: `EUR`, `USD`. Its sign shows on the amounts, their sums and averages. Nothing is converted |
| `local_time` | On a timestamp, when the board has a `time_zone`: `true` if the column holds that zone's time and no zone, `false` if it is UTC |
| `measures` | What may be computed: `count` and `count_distinct` on any field; `sum`, `avg`, `min`, `max`, `median`, `p90`, `p95` on `integer` and `number` only. `[]`: nothing. **Left out: all that the type allows**, but `p90` and `p95` |
| `visible: false` | Not shown in the table. It is **not** a protection: a reader can still add it. `exclude: true` leaves it out |
| `colors` | `{North: "#2a78d6"}`, in quotes |

- A field without `type` is a text. `sum` on it is refused: give the type.
- An identifier (`order_id`) gets `measures: [count_distinct]`, never `sum`. A numeric one without `measures` offers its sum.
- Personal data (a name, an email address) goes in a report only if the person asked for it.

## A period, and other values the reader gives

Most filters need no parameter: `filterable: true` is enough, and the reader then picks any value.

- **A period on a column of the result**: `parameters`, `ranges` with `field`, as above. The SQL does **not** mention `:start`
  and `:end`. The end day is included, on a timestamp too.
- **A period that must act inside the SQL**, before a `group by` or on a column that is not in the result: leave `field` out, and
  use both parameters in the SQL. Make them `required: true`; then `yamlboard check` needs values for them.
- **Another value inside the SQL**: a parameter of its own, with a `default`.

```yaml
id: late-orders
title: Late orders by region
description: Paid orders that took more days than the limit, by region, over the period. Share of all paid orders.
parameters:
  - {name: start, label: From, type: date, required: true}
  - {name: end, label: To, type: date, required: true}
  - {name: days, label: Late after (days), type: integer, default: 5}
ranges:
  - {start: start, end: end}
sql: |
  select region,
         count(*) as orders,
         100.0 * sum(case when delivery_days > :days then 1 else 0 end) / count(*) as late_percent
  from orders
  where status = 'paid' and order_date between :start and :end
  group by region
result_columns:
  - {name: region, label: Region, filterable: true, groupable: true}
  - {name: orders, label: Orders, type: integer, measures: [sum]}
  - {name: late_percent, label: Late (%), type: number, measures: [max]}
view:
  chart: bar
  rows: [region]
  measures: [{field: late_percent, aggregation: max}]
```

Every parameter declared is used in the SQL or in a range with a `field`, and every `:name` of the SQL is declared: `validate`
refuses the rest.

**The period a report opens on** is the last 7 days, up to today. With a `max_days` rule it is the longest period the rule allows, one
year at most. The rule is also the longest period a reader may pick: with 366 they cannot compare two years, with 1100 they can, and the
report still opens on one year. If the data stops before that, the report opens empty. If it stops a few days before, the change of a `kpi` is wrong. Then say so, and offer the person
`yamlboard run reports --today 2026-08-17`, which sets the board's today.

## The view

What the report opens on. Each field must allow what the view does with it.

| You want | Write |
|---|---|
| A trend | `chart: line` or `column`, `rows: [a date]` |
| Parts over time | `chart: column-stacked`, a date in `rows`, the split in `columns` |
| Shares over time | `chart: column-percent` |
| A ranking | `chart: bar`, `rows: [a category]`, `sort_by_value: true` |
| Shares of a whole | `chart: donut` or `pie`, `rows: [a category]`, few values |
| One number and its change | `chart: kpi`, no `rows` |

- `rows` and `columns` are lists of field names; `measures` is a list of mappings: `{field: amount, aggregation: sum}`. The row
  count is `{field: "*"}`, with the quotes.
- **The time step** of a date follows the period shown: the finest of the field's `grains` that makes 60 steps at most, so weeks
  for six months. With a period, `view.grains` does not change that. To open on months, offer months only: `grains: [month]`. A
  dashboard cell can set its own ([dashboard.md](dashboard.md)).
- Several measures: each may have its own `chart: line` and `axis: secondary`. They are then not split, unless `split_first: true`: the first is split, and the others are lines over it.
- Parts add up for `sum` and counts, not for `avg`, `min`, `max`, `median` or `count_distinct`: a stack or a pie of these is
  drawn as something else.
- `hide_partial: true` leaves out the months, or weeks, that the period holds only part of. Use it for a share or an average over time:
  a first point that rests on two days misleads.
- The board writes a measure as *Sum of* or *Average of*, then the field's `label`: word the label for that, in two or three words, as a card cuts a longer one.
- Filters it opens with: `filters: [{field: region, op: in, values: [North]}]`. The operators are `in`, `not_in`, `between`,
  `not_between`, `is_null`, `not_null`, `contains`, `not_contains`, `period`.
- Axis format: `axes: {primary: {units: thousands, prefix: "€", decimals: 1}}`.

```yaml
id: sales-kpi
title: Sales figures
parameters:
  - {name: start, type: date}
  - {name: end, type: date}
ranges:
  - {start: start, end: end, field: order_date}
sql: select order_id, order_date, amount from orders where status = 'paid'
result_columns:
  - {name: order_date, type: date, filterable: true, groupable_rows: true, grains: [day, month]}
  - {name: amount, label: Amount, type: number, measures: [sum, avg]}
view:
  chart: kpi
  measures:
    - {field: amount, aggregation: sum, good: up}
    - {field: "*"}
```

`good` says which way is green. `kpi: {compare: none}` in the view shows the numbers without their change.

A map, a graph of links and a Gantt chart exist too:
<https://jeanmicheldurand.github.io/yamlboard/docs/concepts/views/>.

## Who sees it

Only when the person asks. Without `access.yml` nobody signs in and every report shows to whoever reaches the board.

- `rights: [finance]` in a report shows it to the holders of `finance`, a right that `access.yml` defines. Without an
  `access.yml` it protects nothing, and `validate` warns.
- One report, different rows per reader: `access.yml` gives each reader values under `reader:`, and the SQL filters with
  `region in (:reader_regions)`, as a plain `and` condition. Never wrap it in an `or`: a reader with no value would see every row.
- Add a test for each rule, `reader: {email: nobody@example.com}` with `row_count: {max: 0}` for one.

```yaml
providers: {google: Google}      # the sign-in; its keys go in .streamlit/secrets.toml
allow:                           # who may open the board
  domains: [example.com]
rights:
  finance:                       # for reports with `rights: [finance]`
    emails: [ana@example.com]
reader:
  regions:                       # for `region in (:reader_regions)`
    - {values: [North], emails: [ben@example.com]}
```

Which people hold which right is the person's decision, never yours. When they gave you the list in writing, write it in
`access.yml.example`, which does nothing, and ask them to check it, rename it `access.yml` and fill in the sign-in. Read
<https://jeanmicheldurand.github.io/yamlboard/docs/concepts/sign-in/> and
<https://jeanmicheldurand.github.io/yamlboard/docs/concepts/row-level-security/> before you touch `access.yml`.

## YAML traps

- A text that holds `: ` or ` #`, or starts with `*`, `&`, `[`, `{`, `%` or `@`, needs quotes: `title: "Sales: north"`.
- `yes`, `no`, `on`, `off` without quotes are booleans, also as a value or a key of `colors`: write `"No"`.
- Colours are quoted: `"#2a78d6"`. Without quotes, `#` starts a comment.
- Two reports cannot have the same `id`, even in different sub-folders.

Every key, its type and its default: <https://jeanmicheldurand.github.io/yamlboard/docs/reference/report-yaml/>.
