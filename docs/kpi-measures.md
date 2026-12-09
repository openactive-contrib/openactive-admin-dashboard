---
title:  KPI measures, page and report.
---

#  KPI measures, page and report.

The KPI framework has 20 measures that the dashboard can source: 8 KPIs and 12 critical
measures (CMs). Their definitions come from `docs/metric-definitions.md` in the monitoring
API repository. This page explains how the dashboard works them out and reports them.

## How it fits together

1. **Capture.** On the 1st–5th of each month, `python -m stewards.metrics` stores the figures
   for the month just ended in the metric snapshot store. See the
   [metric capture job]({% link metrics-capture-job.md %}).
2. **Register.** `src/stewards/metrics/register.py` lists every measure once: which stored
   fields it reads, how they combine, its unit, target and baseline. Nothing else defines a
   measure, so the report and the KPI page cannot disagree.
3. **Evaluate.** `src/stewards/metrics/evaluate.py` turns stored rows into one figure per
   measure for a month, with the change from the month before and whether it is on target.
4. **Report.** `src/stewards/metrics/report.py` builds the Markdown, the CSV and the Slack
   message from those results. The KPI page offers the Markdown and CSV as downloads; the
   capture job posts the Slack message once the month is stored.

Everything reads only the store, never the live endpoints, so a past month always shows the same figures.

## Tracked measures

| Ref | Reads | Combine | Target |
|---|---|---|---|
| KPI1 | `total_future_opportunity_items` | value | – |
| KPI4 | the nine `completeness_*_weighted` fields | mean | ≥ 90% |
| KPI6 | `data_quality.required_properties_completeness` | value | ≥ 95% |
| KPI7 | `labelled_percentage` | value | ≥ 100% |
| CM1 | `github.requests_last_six_months` | value | – |
| CM2 | `github.merge_days_last_six_months` | value, in days (lower is better) | – |
| CM5 | `completeness_accessibility_support_weighted` | value | – |
| CM6 | `summary.feeds` | value | – |
| CM7 | `publishers_monitored` | value | – |
| CM8 | `activities_offered` | value | – |
| CM9 | `analytics_summary.number_of_facilities` | value | – |
| CM13 | the three `past_threshold_*` counts | sum (lower is better) | – |

**KPI1** counts every future item across the assessed feeds, so a facility's bookable time
slots count one each. OpenActive's public dashboard shows an **Opportunities** figure that
counts one per session, class, event or facility use instead — not the spots or time slots
available — so it comes to roughly a tenth of KPI1: about 678,000 against 7.1 million for
November 2026. Neither is wrong; they answer different questions. The KPI1 card can show
either, through the **Count** control described below.

The public figure is context, not a measure. It has no target, no baseline, and no place in
the report or the CSV, and it is defined in `monitors/kpis.py` (`COMPARISONS`) rather than in
the register — a stand-in measure built there so the card can draw the second figure with the
same functions it draws the first one with. It reads
`analytics_summary.number_of_opportunities`, which the monthly capture already stores.

**KPI6** is the completeness of the required properties from the API's data quality
summary, weighted by items. It replaced the dashboard's own "feeds missing no required
field" share, so its history starts from November 2026.

**CM1** counts dataset addition requests opened in the six months to the end of the month.
**CM2** is the mean days from opened to merged over requests merged in those six months.
The definition asks for time from approval, but the API records no approval time, so CM2
runs from when the request was opened. Neither has a target yet.

**CM5** is the share of future opportunities whose `accessibility_support` field is filled
in, weighted by volume. The definition asks for accessibility information *in any field*,
which needs API work; this one field is the closest figure available today. Its monthly
change shows whether it is improving, and share × KPI1 gives a count if one is needed.

## Not tracked yet

The other eight measures are listed on the KPI page and in the Markdown report with the reason they are missing:

- **Blocked** (no data exists yet): KPI2, KPI3, KPI5, KPI11, CM16, CM19.
- **Needs a list** (needs a maintained list to count against): CM3, CM4.

To start tracking one, capture its fields in `measurements.py`, then give its register
entry `Status.TRACKED`, its fields and a combine method. The register tests check that
every tracked field is one the capture stores.

## Rules

- **Missing is not zero.** If any field a measure needs was not captured, or is null, or a
  ratio's denominator is 0, the measure shows as "—".
- **Newest capture wins** when a field was stored more than once for a month.
- **Updated** shows the oldest snapshot date among the inputs, so stale data shows up.
- **On target** respects direction. CM2 and CM13 count down.

## The KPI page

**Ecosystem → KPIs** on the dashboard shows one month at a time; pick it from the month
list. Only months with at least one tracked figure are offered, so the crawl-only months
recovered by the backfill do not appear.

There are two tabs, **KPIs** and **Critical measures**, with one card per tracked measure.
Every card has the same rows, and the history button is pinned to the foot of each card,
so a card with a control in its header still lines up with its neighbours:

| Row | Shows |
|---|---|
| Ref and badge | The framework ref, and **On target**, **Below target** or **No data yet**. A measure with no target has no badge. While a card is showing another count, the ref reads `Public` instead |
| Count | Only on a measure that can be counted another way, in place of the badge. Picks which figure the whole card shows — the ref, the value, the change, the bar, the target, the date and the history all follow it. Only KPI1 has one |
| Value | This month's figure, or "—" when it was not recorded |
| Scope | One line naming the other count, shown only while that is the one on display |
| Change | The change since last month: green when it is good news, red when not. CM13 counts down, so a fall is green |
| Progress bar | How close the figure is to its target. Empty when there is no target or no figure |
| Target | The target and how far there is to go, or "No target set" |
| Updated | The date of the data behind the figure |
| View history | A pop-up with the figure month by month, as a chart and a table |

The measures not tracked yet are listed below the cards, with the reason for each.

The **Download** menu next to the month picker offers:

- **History (CSV)**: every month so far, for a spreadsheet.
- **Report (Markdown)**: the chosen month's tables, to paste into a document.

## Outputs

| Output | What it holds | Where |
|---|---|---|
| Slack | Each tracked measure with its change, flagged when off target, and a link to the page | Posted monthly after capture (coming next) |
| Markdown | KPI and CM tables, and the not-tracked list | Download on the KPI page |
| CSV | One row per month, one column per tracked measure | Download on the KPI page |

The CSV has one row per month and one column per tracked measure. Missing values are
blank. Nothing keeps a file: the page builds each download from the store when you click, so it is always current.

## Open questions

- KPI7: use the labelled or the linked percentage.
- KPI4: does the 90% target apply to all nine fields or the four core ones.
- Restate the KPI4 (73% → 46.6%) and CM13 baselines on the new definitions.