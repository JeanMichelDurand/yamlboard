---
title: "Accessibility: what was checked, what works, what does not"
description: "The accessibility of a yamlboard board: how it was audited against WCAG 2.2 AA with axe-core and a keyboard, what a keyboard and a screen reader can use, and the problems left."
---

# Accessibility

yamlboard claims no conformance to WCAG. This page says what was checked, how, and what is left.

## Without a mouse, or without seeing the charts

- **A chart's numbers.** The *Table* icon of a chart, a map, a graph or a Gantt chart opens them as a table, on a report
  and in a dashboard (its first 500 rows). With `split_first`, a row group is one row: a column for each split value, then the
  other measures once.
- **Filters.** A click on a chart filters the report; the *Filters* button does the same from the keyboard: Enter opens it and goes in,
  Escape closes it and comes back to the button.
- **The detail.** Tab goes from a column to the next. Enter on its title sorts every row: ascending, descending, unsorted. Enter
  on the magnifier opens its filter, Escape closes it. The *Sort* icon sorts by several columns.
- **The dashboard editor.** Tab to a chart: the arrows move it, Shift and the arrows size it, Delete removes it. Each change
  is said to a screen reader. The buttons above the grid do the same.
- **Colours.** [`theme.yml`](../how-to/theme.md) sets them, warns about a contrast that is too low, and offers a dark side.

## What was checked

On 30 December 2026, with Streamlit 1.64.0, in Chromium, light and dark, in yamlboard's own colours:

| Page | States |
|---|---|
| Report | chart (Vega and Plotly), detail, pivot and SQL, Gantt chart, the filters, colours, download and table opened |
| Dashboard | a dashboard, its editor |
| Report editor | the dialog of `yamlboard run --edit` |
| Sign-in | the page with two providers |

- **axe-core 4.14.1**, its rules for WCAG 2.0, 2.1 and 2.2, levels A and AA. A program finds only part of the problems,
  and it could not decide on some contrasts, a text over a picture for instance.
- **The keyboard**: the order of the stops, the focus in sight, sorting and filtering the detail, opening a table, moving,
  sizing and removing a chart in the editor, and leaving the report editor's grid.
- **The names** the browser gives to the buttons and the charts.
- **A window 320 pixels wide**: the report and the dashboard do not scroll sideways. A chart's legend could be cut; since 1.16 it wraps, with Vega-Lite.

Not checked: a real screen reader, a reader with a disability, Firefox and Safari, a phone, text spacing, a zoom of 200%,
the map itself (its table was), the dev app, yamlboard lite, and the page of the identity provider.

## What was fixed

- The detail sorted and filtered with a mouse only (2.1.1).
- A chart had no equivalent but its download, and a Vega chart was named "Vega visualization" (1.1.1).
- A button with an icon alone was named by it: "filter_alt icon" (4.1.2, 2.4.6).
- Every page had the same title in the browser (2.4.2).
- A value that is a link was told from the others by its colour alone, in the detail (1.4.1).
- Under 4.5:1 (1.4.3): the axes' labels in light, and the green, red, yellow and orange texts of messages in the sidebar; in
  dark, the red and blue ones, and a link in a warning.

## What is left

From Streamlit, which yamlboard cannot change:

- The sidebar has `aria-expanded`, which its role does not allow: the one fault axe-core reports on every page (4.1.2).
- The name of a button starts with that of its icon: "login Sign in with Google".
- The other panels that a button opens are drawn at the end of the page: the keyboard goes through what is between.
- The button that folds the sidebar is named "keyboard_double_arrow_left".
- A button without a border darkens under the pointer: 4.09:1 in dark.
- A Plotly chart has no name of its own: its title is just above it.
- The pivot and the report editor's fields are drawn on a canvas. They have a hidden table for screen readers, not tried with one.

From yamlboard:

- Three of the default chart colours in light are under 3:1 on white (green, yellow and pink), and a stacked chart tells its series by
  colour alone: use the *Table* icon, or set `charts` in `theme.yml`.
- A map's groups open with a click only: use its table, or the filters.
- The Quick colours are named by their code, `#2a78d6`.

A problem not in this list is worth [an issue](https://github.com/JeanMichelDurand/yamlboard/issues).
