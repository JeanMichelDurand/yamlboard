---
title: "Share a filtered view"
description: "The board's page address holds a report's filters, period and parameters, so a copied link reopens the same filtered view; values the report no longer allows are left out with a notice."
---

# Share a filtered view

Copy the page address and send it. The link opens the board on the same report, chart, groups and measures, and on
the same **filters**, **period** and **parameters**. The board writes them in the address as they change, so there
is no button to press.

Each setting is a query parameter named after the report's id:

| Parameter | Holds | Example |
|---|---|---|
| `<id>:filters` | The filters, as JSON | `sales:filters=[{"field":"region","op":"in","values":["West"]}]` |
| `<id>:period:<start>` | A range's period, by name | `sales:period:start=last_month`, or `custom` |
| `<id>:param:<name>` | A parameter's value; ISO-8601 for a date | `sales:param:start=2026-01-01` |

Only what differs from the report's YAML is written: a report opened as it is has a short address. With the
`custom` period, the range's two dates go in as parameters.

A filter with hundreds of values makes a long address. Some proxies refuse a request line over about
8 KB: for such a view, send a saved view file instead.

## A link the report no longer allows

A report changes after a link is sent: a field is removed, a column is no longer filterable, a type changes. The
board reads each value against the report as it is now. A value that does not fit is left out, and a notice above
the chart lists what was left out and why. The rest of the link applies. The notice shows once, and the address is
written again without the bad values.

## Row-level security

A link never carries a reader's [row-level security](../concepts/row-level-security.md) values. Those come only from
the reader's sign-in. A `reader_…` name in the address is ignored, and a filter in a link only narrows the rows the
reader may see: a link opened by someone else shows that person's own rows.

The browser also keeps each report's choices in local storage. A link that sets a filter, a period or a
parameter wins over all the stored ones: what it does not set is as the report opens.
