---
title: KPI measures and the monthly report
---

# KPI measures and the monthly report

The KPI framework has 18 measures that the dashboard can source: 8 KPIs and 10 critical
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
| KPI6 | `schema_compliance.feeds_no_missing_required` / `feeds_checked` | ratio | ≥ 95% |
| KPI7 | `labelled_percentage` | value | ≥ 100% |
| CM6 | `summary.feeds` | value | – |
| CM7 | `publishers_monitored` | value | – |
| CM8 | `activities_offered` | value | – |
| CM9 | `analytics_summary.number_of_facilities` | value | – |
| CM13 | the three `past_threshold_*` counts | sum (lower is better) | – |

**KPI6** counts a feed as compliant when it is missing no required field. Under the
pass/warning/fail verdict almost no feed passes, because a Warning is any key field below
60%, so the pass share would not show progress.

## Not tracked yet

The other nine measures are listed in every report with the reason they are missing:

- **Blocked** (no data exists yet): KPI2, KPI3, KPI5, KPI11, CM16, CM19.
- **Needs a list** (needs a maintained list to count against): CM3, CM4.
- **Needs API work**: CM5.

To start tracking one, capture its fields in `measurements.py`, then give its register
entry `Status.TRACKED`, its fields and a combine method. The register tests check that
every tracked field is one the capture stores.

## Rules

- **Missing is not zero.** If any field a measure needs was not captured, or is null, or a
  ratio's denominator is 0, the measure is "n/a".
- **Newest capture wins** when a field was stored more than once for a month.
- **Data from** shows the oldest snapshot date among the inputs, so stale data shows up.
- **On target** respects direction. CM13 counts down.

## Outputs

| Output | What it holds | Where |
|---|---|---|
| Slack | Each tracked measure with its change, flagged when off target, and a link to the page | Posted monthly after capture |
| Markdown | KPI and CM tables, and the not-tracked list | Download on the KPI page |
| CSV | One row per month, one column per tracked measure | Download on the KPI page |

The CSV has one row per month and one column per tracked measure. Missing values are
blank. Nothing keeps a file: the page builds each download from the store when you click, so it is always current.

## Open questions

- KPI7: use the labelled or the linked percentage.
- KPI4: does the 90% target apply to all nine fields or the four core ones.
- Restate the KPI4 (73% → 46.6%) and CM13 baselines on the new definitions.