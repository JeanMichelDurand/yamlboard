# The charts on screen first, and a first visit within a second

Status: measured and designed on 2027-01-02, for yamlboard 1.18. All the patches are built, and Plotly's charts are kept; the figures of this page are those of the trials, and
[Load of one replica](../reference/load.md#dashboards) has those of the code as built: 95 openings in 100 within 214 ms.

The target, from the click to the last chart **on screen**: under 200 ms for 95 openings in 100 when the data is ready, never
more than a second.

## What to build, in order

Measured on trial copies, medians, 10 charts of 5 series unless said.

| | Patch | Measured gain | Size |
|---|---|---|---|
| 1 | `TCP_NODELAY` on the server's socket | First visit, 1 chart: 1436 to 746 ms; 10 charts: 1765 to 1226 | XS |
| 2 | Streamlit's "magic" off (`runner.magicEnabled`) | First visit: 746 to 697 ms, 1 chart | XS |
| 3 | The first screen sent whole, then a pause of 80 ms, then the rest | Last chart on screen: 353 to 191 ms, without patch 4 | S |
| 4 | What `charts.fill` makes, kept as the finished charts are | The server's CPU per opening: about 170 to 110 ms. With 40 busy readers, 94% of a CPU to 57% | S |
| 5 | A legend of eight series, the others grey | 100 series, patches 1, 3 and 4 in place: 400 to 321 ms, and the chart has its space back | M |
| 6 | Streamlit's files compressed once and served so | First visit at 20 Mbit/s, 1 chart: 2931 to 1810 ms; nothing on a local network | S |

Patches 3 and 4 with 1, **100 openings**: half within 189 ms, 95 in 100 within **210 ms**, the longest 252. On 1.17.0: 383, 434 and
699. The target is missed by 10 ms on four shared CPUs; with the server held to one CPU, 95 in 100 are
within 0.24 to 0.31 s, from 1 to 30 readers.

**What stays out of reach:** 100 series in each chart (321 ms), and a first visit over a slow link (about 2 s at 20 Mbit/s).

## 1. The charts on screen first

The browser draws everything at once: on 1.17.0 the four charts on screen appear with the six below them. With the data ready, the
server has sent all after 277 ms; the screen is done at 353. The figures below have patch 4 in place, unless said.

**Patch 3.** The page makes and sends the rows of the first screen, sleeps 80 ms, and goes on, a screen at a time. Without the pause
the order alone gives little (332 ms): the browser takes the messages that follow before it draws. At 30 ms, 222; at 50, 189 but
279 for the slowest of 7; at 80, 186; at 120, 191, and the rest comes later.

| Charts, series | 1.17.0: on screen, all | Patches 1, 3 and 4 |
|---|---|---|
| 4, 5 | 196, 196 ms | 207, 207 ms (with a shorter legend limit, which changes nothing at 5 series) |
| 10, 5 | 353, 373 | 186, 360 |
| 20, 5 | 577, 675 | 201, 681 (same note) |
| 10, 100 | 823, 903 | 400, 841 |

**How much is a screen?** Streamlit does not tell. The trial took 900 pixels: on a window 1,440 high, where six charts show, it gained
nothing (361 ms against 367). The page already runs a small script of ours in the browser: it can send the window's height, kept for
the session, with 900 until it is known. It sends the width too: up to 640 pixels, Streamlit puts the charts of a row under each other, and
a screen then holds fewer. On a phone the first dashboard of a visit is cut before that is known, as on a laptop: its first part holds
more charts than it shows.

**Only an opening.** As first built, every run went by screens, and a reader at the bottom of an open dashboard waited for what was above.
The session now remembers which dashboard it has sent the first screen of: on that one, all the charts are drawn together, until another
dashboard or another page is shown. Results in the cache, at the bottom of the page. Medians of 10; two figures are two or three series:

| 20 charts of 5 series | 1.17.0 | By screens at each run | Only at an opening |
|---|---|---|---|
| *Open on the Reports page* of the last one, 2 columns | 126 to 149 ms | 564 to 589 | 126 to 142 |
| The same, 1 column | 128 to 140 | 997 | 125 to 128 |
| *Date step* changed, until the last one is new, 2 columns | 599 to 643 | 699 to 707 | 568 to 602 |
| The same, 1 column | 615 to 651 | 1,063 | 583 to 586 |

The price: a change draws the top of the page no sooner than the rest, as on 1.17.0.

Every chart is still sent, so what reads the whole page keeps working:

- **Printing, PDF:** checked, the same pages as today once the dashboard is there.
- **Keyboard, screen readers:** the charts keep their order in the page (checked). Not tried with a screen reader.
- **HTML export:** built from all the results, after the last one, as today. Not run.
- **Scrolling down at once:** on the code as built, the last of 10 charts comes after 393 ms (1.17.0: 392), the last of 20 after 709 (675): the
  pauses take most of what patch 4 gains. Medians of 20 openings.
- **A page opened lower down, an embedded dashboard:** the same code; not tried. One opened lower waits for the screens above it.

## 2. A first visit

A new browser, one chart, local connection, 7 visits:

| From | To | What | Whose |
|---|---|---|---|
| 0 | 242 ms | The first scripts, the connection | Streamlit's |
| 247 | 463 | The first run of our page: 105 ms on the server, 56 of them Streamlit compiling it | Ours, half avoidable |
| 463 | 647 | The rest of the chart code, asked for when the first chart arrives | Streamlit's |
| 647 | 746 | The chart is drawn | Both |

That is with patch 1. Without it, 1436: **Streamlit 1.64 opens its socket in a way that leaves `TCP_NODELAY` off**, and a file of a few
bytes takes 44 ms instead of 0.6. A visit asks for 145 files. Behind a plain TCP proxy it is the same (1474 and 776 ms). A bare Streamlit page with
one chart takes 506 ms: our share is about 240.

| A new browser | Local | 100 Mbit/s, 10 ms | 20 Mbit/s, 40 ms |
|---|---|---|---|
| 1 chart, patch 1 | 746 ms | 1047 | 2931 |
| 1 chart, with compression too | 735 | 894 | 1810 |
| 10 charts, 1.17.0 | 1765 | - | 3143 |
| 10 charts, patches 1, 2, 3, 4 and 6 | 1000 | - | 2074 |

- **A second is reached** with one chart on a local or a fast network. With ten it is the median, so not 95 in 100. **At 20 Mbit/s it is not reachable
  on Streamlit**: 1.8 MiB remain after compression, 5.25 before.
- Caching headers are right already: a year for every file with a hash in its name.
- **Magic**: Streamlit rewrites and compiles our pages again after the last reader has left. Our pages do not use it (checked in their code).
- The first visitor after a start waits about a second more, while the libraries load. Loading them at the start should remove most of it; not tried.

## 3. Many series

Today, 100 series in a cell of 300 pixels leave **no height at all** to the plot with Vega-Lite (30 names are written, then "71 entries"), and
about a quarter of the chart with Plotly, whose legend scrolls. Eight colours are used in turn, so that twelve or thirteen series share each.

The rule, the same for both engines. Tried on both: the eight largest in colour, the others grey. Points 3 to 5, and the thinner lines
with Vega-Lite, are not tried.

1. **Up to eight series**: as today.
2. **More**: the eight with the largest totals keep a colour and a place in the legend. The others are grey, `#8C8C8C`: 3.4:1 on the light page,
   5.6:1 on the dark one. Lines are thinner and drawn below the coloured ones.
3. **A line says so**: "8 of 100 series named, the largest". Every name is in the tooltip, and in the *Table*.
4. **A colour set by the report or the reader wins** a place among the eight.
5. **The reader picks others** by typing a name, in *This chart's settings*. Not built: today, by giving the value a colour.

It applies to a split chart of one measure; a pie, and several measures, need their own rule.

## 4. Readers per server

`tests/load/dashboards.py` measures it. Every reader opens a dashboard, looks at it 10 seconds on average, and opens another. All but one speak by websocket and draw
nothing; the last is a real Chromium. **Server**: until the last chart on screen has arrived in the browser. **Screen**: until it is drawn. What is
between is the browser's. **Warm**: each dashboard was opened once before. **Cold**: `--cache-ttl 0`.

*A server holds N readers* when, in three runs, 95 openings in 100 are on screen within the target and none fails.

One CPU for the server, 80 seconds, 10 charts of 5 series; 29 to 46 openings seen by the browser on each line:

| Readers | 1.17.0: half, 95 in 100 | CPU | Memory | With patches 1 to 4 | CPU | Memory |
|---|---|---|---|---|---|---|
| 1 | 0.35, 0.36 s | 8% | 256 MiB | 0.22, 0.27 s | 5% | 261 MiB |
| 10 (two runs) | 0.35, 0.41 | 22% | 324 to 327 | 0.21 to 0.22, 0.26 to 0.31 | 13 to 14% | 327 to 329 |
| 20 (two runs) | 0.34 to 0.35, 0.42 to 0.50 | 35% | 353 to 354 | 0.21 to 0.22, 0.26 to 0.29 | 21% | 390 to 391 |
| 30 | 0.35, 0.46 | 48% | 378 | 0.21, 0.24 | 28% | 454 |
| 60 | 0.83, 1.61 | 91% | 433 | 0.23, 0.29 | 54% | 618 |
| 100 | - | - | - | 0.32, 1.13 | 85% | 749 |
| Cold, 1 | - | - | - | 0.29, 0.30 | 23% | 263 |
| Cold, 10 | - | - | - | 0.28, 0.60 | 61% | 356 |

**No number of readers meets 0.2 s on one CPU, not even one.** Within 0.3 s, this server holds about 60 warm, in one run. On the
code as built, three runs a line: 30 within 0.3 s, 60 within 0.44 ([Load of one replica](../reference/load.md#dashboards)).

**Corrected since: what patch 4 keeps is not what made the memory grow.** In the table above it compares servers that did not do the same work. At
the same number of openings, 20 readers and 16 each, the trial took 451 MiB with patch 4 and 439 without. Both grew with each opening, which
was the trial copy's own fault: 1.17.0, and the patch as it was built, level off: after 8, 16, 24, 32 and 40
openings by each of 20 readers, 300, 305, 288, 288 and 295 MiB on 1.17.0; 301, 333, 320, 309 and 326 with the patch. What is kept counts in the 32 MB that finished charts already had as
a limit: 3 to 12 kB for the rows of a usual chart, 45 for 100 series over 13 months.

## Rejected

| | Why |
|---|---|
| Our own chart component, which waits until the chart is near the screen | On top of patch 3: 180 against 186 ms, 372 against 400 with 100 series. For that, 830 KB more code, and Streamlit's theme, menu and full screen to write again. Charts not drawn yet would be missing from a print |
| Charts asked for while scrolling, by fragments or placeholders | Not tried: a round trip at each screen, and the same gap in a print |
| `content-visibility: auto` in the page's style | No gain: 367 ms against 336 |
| Charts on a canvas | 100 series: 332 against 374 ms. Loses the sharp print and the parts a screen reader reads |
| The chart code asked for at once, in the page's head | 85 ms less at best on a local connection, 94 more at 20 Mbit/s |

## Open choices

| | Choice | Recommended |
|---|---|---|
| 1 | Patch 1 wraps a private function of Streamlit, or waits for Streamlit | Wrap it, guarded, with a test that fails when it is gone; and report it to Streamlit |
| 2 | 200 ms: for which dashboards, and on what | Ten charts of up to eight series, on a server with a free CPU; say so beside the promise |
| 3 | Which eight series are named | The largest in what is shown. Their colours can then change with the period: keep the last eight while they are still shown |
| 4 | Patch 6: compress in the board, or leave it to the proxy | In the board: many run without a proxy that does it |
| 5 | Plotly's charts are made again at each opening: 10 of 100 series take 3.4 s on screen, 1.6 s of it CPU of the server | Keep them as Vega-Lite's are, in 1.18. Gain not measured |

## How it was measured

yamlboard 1.17.0 (`c4ba376`), Streamlit 1.64.0, Python 3.13.18, Chromium 159 without a display, window of 1440 by 900, on a cloud virtual machine with 4 CPUs (Intel
Xeon) and 15 GiB. Browser and server share it, except in part 4. DuckDB, 12 months, results ready.

- A click is the choice of another dashboard in the list. A chart is on screen when the frame that holds its last change is painted.
- 7 to 20 openings a figure, 100 where it says so, 2 to 7 visits for a new browser. Differences under about 20 ms mean nothing.
- The slower networks are simulated by the browser, which hides the delay of patch 1: its gain on a real network is not measured.

Not measured: sign-in, a remote database, other browsers, phones, graphics hardware, a server on Windows or macOS, cloud load balancers.
