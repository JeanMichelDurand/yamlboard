---
title: "Your logo and colours on the board, light and dark"
description: "Put your company's logo, page colours and chart colours on a yamlboard board from one theme.yml file, in light and dark, with a warning when a contrast is too low to read."
---

# Your logo and colours

Put a `theme.yml` in the reports folder:

```yaml
title: Northwind reports      # the browser tab and the sidebar
logo: logo.svg                # files beside theme.yml
icon: icon.png                # the browser tab's icon
light:
  primary: "#0B6B63"          # main buttons, selected tabs and choices
  background: "#FFFFFF"       # the page, and the charts on it
  panels: "#F0F5F4"           # the sidebar, the inputs, the table headers
  text: "#0B0B0B"
  charts: ["#0F766E", "#C2410C", "#1D4ED8"]
dark:
  logo: logo-white.svg        # in place of the logo above
  primary: "#5EEAD4"
  charts: ["#2DD4BF", "#FB923C", "#60A5FA"]
```

And, for a board that looks like your other tools:

```yaml
fonts:
  text: [brand-regular.woff2, {file: brand-bold.woff2, weight: 700}]
  headings: {file: brand-variable.woff2, weight: 100 900}   # a variable font: its two ends
  code: brand-mono.woff2
corners: small                # none, small, medium, large or full
footer: Data team, internal use
help: {text: Ask the data team, link: "https://help.example.com/reports"}
light:
  borders: "#94A3B8"          # cards, inputs and tables
  scale: ["#E0F2FE", "#0C4A6E"]                                   # the maps: low, high
  states: {good: "#166534", warning: "#854D0E", bad: "#9F1239"}   # a KPI's change, messages
```

Every key is optional: a colour left out is yamlboard's. Write colours in quotes, as `"#rrggbb"`: without them, YAML
takes `#` for a comment.

To keep the file elsewhere, name it: `yamlboard run reports/ --theme brand/theme.yml`, or `YAMLBOARD_THEME`. It is read
when the board starts: restart it to see a change.

## Light, dark or both

| `theme.yml` has | The board is |
|---|---|
| `light`, or neither | Light, for every reader |
| `dark` | Dark, for every reader |
| both | As the reader's system asks; the page's menu (⋮) changes it |

`dark:` with nothing under it gives yamlboard's own dark colours.

## Fonts

A font is a file beside `theme.yml` (`.woff2`, `.woff`, `.ttf` or `.otf`, 1 MB at most, 2 MB for them all), or a list of them, one for each
weight and style. `text` is also the charts' font, and the headings' when they have none.

- Every reader's browser receives the files, before sign-in too: check that the font's licence allows it.
- A file adds a third more than its size to the first page a reader opens, and nothing to the clicks after it (361 kB of
  fonts: 482 kB). Take a `.woff2` with only the letters you need: it is much smaller.
- The boxes of a graph keep their own font: their size is worked out from it.

## The sidebar

`footer` and the text of `help` are shown as they are written, with no Markdown. The link is an `https://`, `http://` or
`mailto:` address, and opens in a new tab.

## The charts

`charts` lists the series' colours in order, for both [chart engines](plotly.md), the graphs and the Gantt charts. With
fewer than eight, yamlboard's own colours follow, but for those too close to yours, then others that differ from them all. A colour set
[in a report](../concepts/views.md) or picked by a reader wins, on both sides: choose one that reads on both.

A line over columns (a share line, or the other measures of `split_first`) takes a colour that is none of the columns', nor
close to one of them; with seven split values or more, the furthest there is left.

A map's colour scale is `scale`, its low end and its high end; without it, the maps keep yamlboard's.

## See it before your readers do

```bash
yamlboard theme reports/
```

opens a page of every control, message, table and chart in your theme, with both chart engines when Plotly is installed,
and the list of its contrasts, those too low first. The data are made up and no database is opened. It listens on this
machine only. With two sides, the page's menu (⋮) shows the other one. Restart it to see a change of the file. The list also
names yamlboard's own pale colours, which `run` leaves out.

## Contrast

`yamlboard run` and `yamlboard validate` warn about a colour that is hard to read, and go on:

```
warn   theme.yml: light: primary #ffd400, which a selected choice is written in, on background #FFFFFF has a contrast of 1.37, under 4.5
```

The limits are those of WCAG 2.2, level AA: 4.5 for a text, 3 for a mark of a chart on the page's background. Checked:
the text, the captions, the primary colour and the links, on the background and on the panels; and each chart colour on
the background; `states`, on the tint a message is written on; and that the two ends of `scale` differ. Not checked: your
logo, `borders`, a colour set in a report, and whether two chart colours can be told apart.

## What it does not do

- No address for an image: each reader's browser would call that host. The files stay in the folder of `theme.yml` or
  under it: the logo shows before sign-in.
- An SVG that does more than draw is refused (a script, an animation, a link, a web page inside, an address outside its
  file, entities), and so is an image that does not read: `yamlboard validate` says why. Export it as a plain SVG. What
  Inkscape or Illustrator keep in it for themselves is left out.
- No CSS of yours: it would break when Streamlit changes, and could hide what the board must show.
- `yamlboard dev`, `yamlboard lite` and the messages of alerts keep yamlboard's look.
- Streamlit's own options still win: a `STREAMLIT_THEME_*` variable or a `--theme.*` option
  ([Streamlit's list](https://docs.streamlit.io/develop/concepts/configuration/theming)), which also set fonts and corners.
  With both sides, name the side: `STREAMLIT_THEME_DARK_PRIMARY_COLOR`, `--theme.dark.primaryColor`. The charts' axes and
  the links follow them; the series' colours and the contrast warnings do not.
