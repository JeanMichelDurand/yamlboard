---
title: "Link a value to another report"
description: "Make a field's values open another yamlboard report filtered on them: the link key, what the target checks, rights and row-level security, and when a value is not a link."
---

# Link a value to another report

A click on a customer in the orders opens the customer's report, filtered on that customer:

```yaml
# orders.yml
fields:
  - {name: customer_id, type: integer, filterable: true}
  - name: customer
    filterable: true
    link:
      report: customers                        # the `id` of the report to open
      filters: {customer_id: customer_id}      # its field: the field of this report that gives the value
      label: Open the customer                 # optional: said when the link is pointed at
```

```yaml
# customers.yml
id: customers
fields:
  - {name: customer_id, type: integer, filterable: true}
```

- **`filters`**: the fields of the target to filter, which are `filterable` there. Several must all match. They replace the
  filters its view opens with on the same fields; its others stay.
- **`parameters`**: the target's parameters that take a value, `parameters: {order_date: day}`. A range takes both its start
  and its end: `parameters: {start: day, end: day}` opens it on one day.

The value sent can be another field of the same row, shown or not. The target opens on its own period: when it is short,
the rows of an older value are not in it, so give the period's parameters too. What the reader had chosen in the target on
another day does not mix in. With `--store`, it comes back at a later visit until they change something there; without it, the
link's choices replace it as soon as the link opens.

The values are links in the detail table, and in the pivot for the field it groups rows by, without a time grain. A click
opens the target in place in the detail table, in another tab from the pivot. In a [frame of your
application](embed.md), it opens in the frame. Charts, maps, graphs, dashboards and
downloads have no link, nor does a folder imported in the browser, `yamlboard dev` or yamlboard lite.

## Rights

A link is an ordinary address of the board, which gives no right. The target checks it as it checks any address: its own
`rights`, its row-level security, its rules, which filters it allows. Every value is bound, never written in its SQL. A
reader who may not open the target sees plain values: neither the link nor the target's title.

The value is in the address, so in the browser's history and in the logs of a proxy: do not link on a secret.

## When a value is not a link

The target filters on exactly the value shown, or there is no link:

- an empty value, or one of the values the link needs is empty;
- a number with more digits than the address keeps (about 15 with decimals), a timestamp with nanoseconds;
- a time of day for a parameter, whose box holds a day; a text of several lines for a parameter;
- a value the target's rules refuse;
- an address over 4,000 characters.

In the pivot, one such value (an empty one aside) and none of the column is a link. A date linked to a timestamp field
filters on the whole day, in UTC.

`yamlboard validate` refuses a link to a report that does not exist, to a field that is not filterable, to an unknown
parameter, between types that do not match, or to a report whose title another report has too. The board shows no link then, and the
report still opens.
