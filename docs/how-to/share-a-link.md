---
title: "Share a filtered view"
description: "The board's page address holds a report's or a dashboard's filters, period and parameters, so a copied link reopens the same filtered view; values the report no longer allows are left out with a notice."
---

# Share a filtered view

Copy the page address and send it. The link opens the board on the same report, chart, groups and measures, and on
the same **filters**, **period** and **parameters**. The board writes them in the address as they change, so there
is no button to press.

`report` is the report, as the list names it: `report=Sales`. When no report here has that name, or not for this reader, the first one
opens, with a notice. Each setting is a query parameter named after the report's id:

| Parameter | Holds | Example |
|---|---|---|
| `<id>:filters` | The filters, as JSON | `sales:filters=[{"field":"region","op":"in","values":["West"]}]` |
| `<id>:period:<start>` | A range's period, by name | `sales:period:start=last_month`, or `custom` |
| `<id>:param:<name>` | A parameter's value; ISO-8601 for a date | `sales:param:start=2026-01-01` |

Only what differs from the report's YAML is written: a report opened as it is has a short address. With the
`custom` period, the range's two dates go in as parameters.

A filter with hundreds of values makes a long address. Some proxies refuse a request line over about
8 KB: for such a view, send a saved view file instead.

## A dashboard

A dashboard's address holds its name, and what its reader changed above the grid:

| Parameter | Holds | Example |
|---|---|---|
| `dashboard` | The dashboard, as the list names it | `dashboard=Overview` |
| `period` | The period, by name; `none`: each chart's own | `period=last_month` |
| `from`, `to` | The two days, with `period=custom` | `period=custom&from=2026-01-01&to=2026-01-31` |
| `grain` | The date step: `minute`, `hour`, `day`, `week`, `month`, `quarter`, `year`; `none`: each chart's own | `grain=week` |
| `filter:<field>` | The values of one of its filters, as JSON; two days for a date; `[]`: not filtered | `filter:region=["West"]` |

A list in `filter:<field>` means "is one of". Any other JSON value is reserved, and left out today. `none` is reserved too: no period and no
grain will have this name.

What is as in the dashboard's file is not written: an address made before 1.16, with the name alone, opens as it did. The settings of one
chart, the layout and the colours are not in the address: download the dashboard for these. A link only sets the filters that the dashboard
has, on fields its reports let this reader filter, with 1,000 values at most in each. The rest is left out, with a notice. When the dashboard is not
there, or not for this reader, another one opens as its file says, with a notice.

A report's address, or a dashboard's, holds the values picked: the browser's history has them, and so may the log of a proxy in front of the
board. yamlboard does not log the address; its [run log](run-log.md) has the values of each query, as for any filter.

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
