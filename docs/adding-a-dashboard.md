---
title: Adding a dashboard
tags: [contributing, monitors, dashboard]
owner: Data Infrastructure
updated: 2026-09-16
sensitivity: internal
---

How to add a new monitor dashboard to the Data Stewards app: its own page, a card on the
home page, a sidebar badge, tests, and either a live API endpoint or bundled sample data so
the page can be reviewed before the endpoint exists.

This page is the whole procedure. It is written to be followed end to end by a person or by
an agent, in order, without reading the rest of the codebase first.

## What a dashboard is here

Every dashboard in this app is a **monitor**: a named check that produces **incidents**. An
incident is one publisher (usually one feed) failing that check, carrying an age in days and
a status. Everything a monitor page shows — header, blurb, three KPIs, trend chart, filters,
RAG-shaded table, email draft — is rendered by shared components driven off a single
registry entry.

So adding a dashboard is **not** writing a page. It is declaring a monitor and supplying its
data. The complete file list, for any new monitor:

| File | Change |
|---|---|
| `src/stewards/monitors/registry.py` | one `Monitor(...)` entry, appended to `MONITOR_REGISTRY` — the whole declaration |
| `src/stewards/api/sample_data/<id>_incidents.json` | new: payload for sample-data mode, and the test fixture |
| `src/stewards/api/sample_data/<id>_trend.json` | new: 30-snapshot series for the chart |
| `src/stewards/api/sample_data/summary.json` | append a `MonitorCount` for the new id — this is what makes the home-page card and the sidebar badge real |
| `tests/unit/test_<id>.py` | happy path, empty input, threshold boundary |
| *(a quality monitor instead)* | `<id>_quality.json` in place of the two payloads above, and no `summary.json` entry — see "The backing reads" |
| *(a coverage monitor instead)* | `<id>_coverage.json` and `<id>_mappings.json`, and no `summary.json` entry — same section |
| *(a compliance monitor instead)* | no payload of its own, and no `summary.json` entry: it reuses the payloads of the two reads it joins — same section |
| `src/stewards/api/models.py` *(only if the monitor has `detail` fields)* | a `DetailModel` subclass |
| `src/stewards/monitors/email_draft.py` *(optional)* | a check-specific observation sentence |

Plus the fleet-wide test expectations listed in step 10, which a new monitor changes by
definition.

If a new monitor forces an edit to `monitors/transforms.py`, `components/incident_table.py`
or any other shared module, that is a signal the shared code is not general enough.
Generalise the component instead of special-casing the monitor. That rule is what keeps
eight dashboards from becoming eight one-off pages.

**Not every page is a monitor.** The sidebar's Ecosystem section holds pages about the
ecosystem as a whole — Ecosystem over time is the first — which judge nothing: no incidents, no verdict, no
home-page card and no count. Such a page is not a registry entry. It is a model, an
endpoint in both URL shapes, a repository read, a Streamlit-free shaping module under
`monitors/`, a page renderer under `components/`, a view stub, and one line in
`nav.build_navigation` that lists it under `ECOSYSTEM_SECTION`. `monitors/ecosystem.py` and
`components/ecosystem_page.py` are the pattern to copy.

## The backing reads

Most monitors report **incidents**, and everything below assumes that shape. Three other
shapes exist, declared as `source=` on the registry entry:

- `Source.QUALITY` — a **quality snapshot**: one row per feed carrying this snapshot's
  measurements, a fleet-wide `summary` block beside the rows, and no history at all.
- `Source.COVERAGE` — a **coverage snapshot**: how much of an external estate the fleet
  reaches. Its figures and its rows are *two* endpoints — one object of totals and a
  paginated list of rows — and it has no history either.
- `Source.SCHEMA_COMPLIANCE` — a **join**, and the only read with no endpoint of its own. It
  reads the quality snapshot and the custom-property snapshot under the ids
  `repository._fetch_schema_compliance` holds, and matches them into one row per feed. The
  quality read decides which feeds exist; the custom-property read only adds to them, so its
  failure costs a column and a tab rather than the page.

None of the four are interchangeable. A quality row and a coverage row both lack
`first_detected`, `days_open` and `past_threshold`, and folding either into an `Incident`
would mean inventing all three. A coverage monitor is not a quality monitor because its
figures do not arrive beside its rows, so it cannot be one request and its rows must page.
A compliance monitor is neither, because no single endpoint reports what it shows.

So a non-incident monitor swaps the parts of the app that depend on an incident ageing, and
keeps everything else:

| | `Source.INCIDENTS` (default) | `Source.QUALITY` | `Source.COVERAGE` | `Source.SCHEMA_COMPLIANCE` |
|---|---|---|---|---|
| Read | `incidents` + `trend` | `quality` (one request; see §2) | `coverage` + `coverage_mappings` (paged) | another monitor's `quality` + another's `properties` (paged) |
| Shaping | `monitors/transforms.py` | `monitors/quality.py` | `monitors/coverage.py` | `monitors/schema_compliance.py`, over `quality.py` and `schema_drift.py` |
| Page | `components/monitor_page.py` | `components/quality_page.py` | `components/coverage_page.py` | `components/schema_compliance_page.py` |
| Above the table | 3 KPIs, then the trend chart | 5 figures off the `summary` block, then 4 summary charts | 4 figures off the `headline` block, then the regional chart | 6 figures off the rows, then the key-field chart |
| Table | incidents, worst-first on `sort_field` | feeds, grouped by dataset | rows, worst-first on `sort_field`, a key's own rows together | feeds, least compliant first, in a Feeds tab beside a Properties tab |
| Threshold toggle | "Past threshold only" | "Issues only" | "Primary pairs only" | "Not passing only" |
| Row selection | the publisher email draft | the feed's own assessment | the row's own evidence | the feed's verdict, key fields, vocabularies and custom properties |
| Contact queue | included | never | never | never |
| Card | `Sparkline` or `Gauge` off `/summary` | `Facts` — the monitor supplies the card, verdict included | `Facts`, the same way | `Facts`, the same way |
| Sample payload | `<id>_incidents.json`, `<id>_trend.json` | `<id>_quality.json` | `<id>_coverage.json`, `<id>_mappings.json` | none of its own: the two it joins |
| Extra registry field | — | — | `rows_id`, naming the rows' own resource | — |

What is unchanged is everything the registry already drove: `columns` and `ColKind` format
and RAG-shade the table exactly as they do an incident table, `filters` become the same
selectboxes, `thresholds.py` supplies every tone, and the card's verdict is a `Health`, so
the chip, the tone and the sidebar dot run through the code every other monitor uses. A
column path on a quality, coverage or compliance row is a plain attribute name — `score`,
`dataset_score`, `match_label` — because every figure such a row reports is on the row; there
is no `detail.` or `part.` prefix to learn.

`tests/unit/test_registry.py` is parametrised over all four kinds and skips whichever checks
do not apply, keyed off the declared source, so the next monitor of any shape is validated
the moment it lands.

Two further reads exist beyond the table: `Source.SCHEMA_DRIFT` (see CLAUDE.md) and
`Source.ACTIVITY_COVERAGE`. An **activity coverage** monitor reads three resources with no
history — national figures (`activity_summary`), the nationally ranked activities
(`top_activities`, one page of `repository.TOP_ACTIVITY_LIMIT`) and one row per local
authority district and activity (`activity_districts`, paged) — shaped by
`monitors/activity_coverage.py` and drawn by `components/activity_coverage_page.py`: three
figures, the ranking chart, the UK district map with its activity filter, and the table
beneath it. Its rows count *activity tags*: an opportunity tagged with two activities appears 3under both, so any total across activities is labelled "activity tags", never
"opportunities". Its card is `Facts`, informational like the Active Places card. Sample
payloads are `<id>_summary.json`, `<id>_top_activities.json` and `<id>_districts.json`.


**Adding a fifth read is not a registry entry.** It is a `Source` member, a shaping module
under `monitors/`, a page renderer under `components/`, endpoint functions for *both* URL
shapes, models, repository reads and a branch in `overview_page.tile_cards`. Only reach for
one when the data genuinely cannot be any of the existing ones — as `COVERAGE` could not, because its
rows page and its figures come from somewhere else.

A read can also be retired. `Source.SCHEMA_DRIFT` backed a monitor of its own until its page
became the compliance page's Properties tab: the registry entry, the page renderer, the view
and the `tile_cards` branch went, the shaping module stayed under its old name, and the
endpoint kept its slug because the join still reads it.

The rest of this page is the incident procedure. Where a step differs for a quality monitor
it says so.

## 1. Decide the monitor's shape

Settle these before writing anything. Every one of them is a field on the registry entry.

| Decision | Field | Notes |
|---|---|---|
| Backing read | `source` | `Source.INCIDENTS` (default), `Source.QUALITY`, `Source.COVERAGE` or `Source.SCHEMA_COMPLIANCE`. See "The backing reads" above; it decides which read, which shaping module and which page renderer the monitor gets. |
| Rows resource | `rows_id` | `COVERAGE` only: the rows' own id, because they are a second endpoint with a name of their own and no suffix rule would produce it. |
| Machine id | `id` | snake_case. **It is the API path segment**: `/monitors/<id>/incidents`. It also names the sample payloads and keys the sidebar badge. |
| Display name | `name` | Sentence case, e.g. `Zero future opportunities`. Used on the page, the tile and the sidebar. |
| Group | `group` | `Group.AVAILABILITY`, `Group.CONTENT` or `Group.COVERAGE`. Sets the sidebar section and the page breadcrumb (`"<group> monitor"`). |
| Severity | `severity` | `CRITICAL`, `HIGH`, `MEDIUM`, `INFORMATIONAL`. Only `INFORMATIONAL` changes behaviour: its tile stays grey while non-zero instead of going amber. |
| Blurb | `blurb` | 2–3 factual sentences: what the check looks at, and what it deliberately excludes. Must be longer than 80 characters and contain no exclamation mark (asserted). |
| Unit noun | `unit` | The noun under the tile count, e.g. `feeds at zero`. |
| Columns | `columns` | The table, in order. See the column kinds below. |
| Detail fields | `detail_model` | The typed view of `Incident.detail`. Omit for a monitor with no extra fields. |
| Contact threshold | `threshold_days` | Days before an incident is contact-due. Default 7. `days_open == threshold_days` **is** past threshold. A monitor measuring a snapshot rather than an ageing fault reports no `days_open` at all; the `DAYS` column then reads em dash and carries no tone. |
| Health policy | `health` | Which way is bad, and how fast counts as bad, for the home-page card state. The default reads a rising incident count as deterioration; a monitor whose figure is a volume declares `HealthPolicy(direction=Direction.DOWN_IS_BAD, clear_level=None)`. See "Card state" below. |
| Card visualisation | `viz` | `Sparkline()` (default) draws the monitor's own daily series. `Gauge(benchmark=…)` draws this snapshot's figure against a fixed reference, for a monitor the batch reports no history for. See "Card state" below. |
| Table rows | `rows` | `None` (default) is one table row per incident. `RowSpec("detail.<list field>", ItemModel)` explodes each incident into one row per item of that list, addressable as `part.<name>`. |
| Row detail table | `row_detail` | `RowDetail(field, title, caption, columns)` shows a second table in the row pop-up when a row is selected, read from a detail list with `part.<name>` columns. Add `count_field` for a caption saying `{count}` where the API reports only the worst few items. |
| Incident noun | `entity` | What one incident *is*, in publisher-facing copy: `"feed"` (default) or `"dataset"`. It picks the noun in the email's sentences and the subject's fallback. |
| Email identity | `email_fields` | `(label, field)` pairs naming the incident in the publisher email. The default names a feed; a dataset-level monitor names its dataset. |
| Table order | `sort_field` | The field the table is ordered by, descending, then publisher name. Defaults to `days_open`, which suits a monitor whose incidents age; one that measures a volume orders by the volume, e.g. `part.orphan_count`. |
| Headline KPI | `kpi_sum_field` | `None` (default) makes the first KPI a count of incidents. Set it to make the KPI the **sum** of that field — the headline figure for a monitor that measures a quantity rather than counting faults. |
| Filters | `filters` | One selectbox per `FilterSpec`; options are the distinct values in the snapshot. A `part.<name>` field filters the breakdown rows. |
| KPI labels | `kpi_labels` | Three labels: count, publishers affected, past threshold. |
| Queue summary field | `summary_field` | Which field identifies the row in the email draft's subject line. Defaults to `feed_name`. It also joins the page's search haystack, so a monitor identified by something other than a feed name is searchable by it. |
| Threshold toggle | `has_threshold_filter` | `True` (default) adds the "Past threshold only" toggle to the filter row. Set `False` for an informational monitor where the threshold means nothing. |
| Threshold help | `threshold_help` | Help text on that toggle. The default names the day count, which only makes sense for a monitor whose incidents have an age. |
| Schedule | `schedule` | Free text shown as a meta chip, e.g. `daily 04:00 UTC · suppress 1 day`. |
| Query name | `query` | The BigQuery/API query identifier, shown in the page footer for provenance. |
| Page module | *(none)* | Not declared. `Monitor.page` is a property: the view module of the section the monitor's `group` names, from `registry.GROUP_PAGES`. |

`Monitor.extras` also exists but is not consumed by any component today. Leave it empty.

### Column kinds

`ColKind` decides both the formatting and the `st.column_config` widget. Never write
`column_config` in a page.

| Kind | Renders as | RAG-shaded |
|---|---|---|
| `TEXT` | plain text, em dash when empty | no |
| `MONO` | plain text (monospace intent) | no |
| `NUMBER` | integer, `NumberColumn` | no |
| `DATE` | ISO date | no |
| `DAYS` | `12d`, coloured against `threshold_days` | yes |
| `PERCENT` / `SCORE` | `ProgressColumn` 0–100 | yes (green ≥ 80, amber ≥ 60, else red) |
| `RISK` | `ProgressColumn` 0–100, where **high is bad** | yes (red ≥ 50, amber ≥ 20, else green) |
| `SPARKLINE` | `LineChartColumn` from `Incident.trend` | no |
| `STATUS` | humanised status label | yes |
| `LINK` | `LinkColumn` showing `feed ↗`, or `Col.link_text` where that is the wrong noun | no |

The first column must have `primary=True` (asserted), and column labels must be unique
within a monitor (asserted).

`RISK` exists because `PERCENT`/`SCORE` shade a *quality* figure, where high is good. A share
of something broken needs the opposite shading, or a wholly orphaned dataset renders green.

### Field paths

A `Col.field`, a `FilterSpec.field`, `sort_field` and `kpi_sum_field` all read the same three
kinds of path:

| Path | Reads |
|---|---|
| `days_open` | an attribute of `Incident` |
| `detail.<name>` | a field of the monitor's `detail_model` |
| `part.<name>` | a field of the item the row was exploded from, where the monitor declares `rows` |

A `part.<name>` path on a row with no breakdown item — an incident the batch reported without
one — falls back to `detail.<name>`. A dataset reported without a breakdown therefore produces
exactly one row carrying its own dataset-level figures, rather than a row of blanks; and
because it is one row, a `kpi_sum_field` total counts it once. Name the two models' fields
alike for this to work.

The API's measurements do not have to arrive nested under `detail`. `Incident` folds any
top-level key it does not itself declare into `detail`, so a monitor whose batch reports
`orphan_count` beside `publisher_name` reaches it as `detail.orphan_count` with no change to
any shared model. A key present in both wins from `detail`.

## 2. The API contract

The app is a **client only** — no BigQuery SDK, no SQL, no direct database access. All four
reads are already implemented generically in `api/repository.py`, so a new monitor normally
needs **no new client code**: it reuses the per-monitor incidents and trend reads with its
own id.

### Two URL shapes

`api/endpoints.py` maps each logical read onto a path and query. Which shape a deployment
speaks is `STEWARDS_API_STYLE`; no page or component ever builds a URL.

| Logical read | `contract` (default) | `admin` (the interim API) |
|---|---|---|
| fleet summary | `GET /api/v1/summary` | `GET /admin/summary?as_of=<date>` |
| incidents | `GET /api/v1/monitors/<id>/incidents?page=1&page_size=500` | `GET /admin/<id-with-hyphens>-incidents?as_of=<date>&page=1&page_size=500` |
| trend | `GET /api/v1/monitors/<id>/trend?days=30` | `GET /admin/<id-with-hyphens>-trend?as_of=<date>` (singular, and it picks its own window) |
| quality snapshot | `GET /api/v1/monitors/<id>/quality` | `GET /admin/<id-with-hyphens>?as_of=<date>` (no suffix: the snapshot is the resource) |
| coverage snapshot | `GET /api/v1/monitors/<id>/coverage` | `GET /admin/<id-with-hyphens>?as_of=<date>` (no suffix, same reason) |
| coverage rows | `GET /api/v1/monitors/<id>/mappings?page=1&page_size=1000` | `GET /admin/<rows-id-with-hyphens>?as_of=<date>&page=1&page_size=1000` |

So under `admin`, `single_feed_stall` reads `/admin/single-feed-stall-incidents`: the path
is derived from the monitor id, and a new monitor needs no routing change. `as_of` is the
snapshot to answer for and defaults to today, which is the snapshot the daily batch has
just written.

**An endpoint a deployment has not built yet answers 404**, which becomes `ApiNotFound` and
renders as "registered in the dashboard but its endpoint is not live in this deployment" on
the page that needs it. The rest of the app is unaffected: the switch labels simply carry no
counts, and every other page still loads. Both shapes route all four reads, so shipping an
endpoint is the only step — there is no app change to make afterwards.

The token rides in an `Authorization: Bearer` header unless `STEWARDS_API_TOKEN_PARAM`
names a query parameter to carry it instead (the admin API takes `?token=`). It is never
logged: every error message names the path, which carries no query string.

| Logical read | Used by | Repository function |
|---|---|---|
| fleet summary | overview KPIs, home-page cards, sidebar badges | `fetch_summary()` |
| incidents | the monitor page table | `fetch_incidents(id)` |
| trend | the monitor page chart | `fetch_trend(id)` |
| trend, every monitor | the home-page card states and the sidebar badge tones | `fetch_monitor_trends(ids)` |
| quality snapshot | a quality monitor's whole page | `fetch_quality(id)` |
| quality summary, every quality monitor | their home-page cards and sidebar badges | `fetch_quality_summaries(ids)` |
| coverage snapshot | a coverage monitor's figures and chart | `fetch_coverage(id)` |
| coverage rows | that monitor's table | `fetch_site_mappings(id, rows_id)` |
| coverage snapshot, every coverage monitor | their home-page cards | `fetch_coverage_snapshots(ids)` |
| the compliance join | that page's rows, figures and both tabs | `fetch_schema_compliance()` |
| the compliance join, every compliance monitor | their home-page cards | `fetch_schema_compliance_snapshots(ids)` |

Every response is an envelope: `{"data": ..., "meta": {...}}`.

```json
"meta": {
  "snapshot_date": "2026-08-21",
  "generated_at": "2026-08-21T06:12:04Z",
  "total": 9,
  "page": 1,
  "page_size": 500
}
```

`meta.snapshot_date` is mandatory on every data endpoint: every page states the snapshot it
was built from, because the data is a daily batch and must never read as live.

### Incidents

`data` is an array of incidents. Unknown keys are ignored; every optional field may be
`null`.

| Field | Type | Required | Notes |
|---|---|---|---|
| `monitor_id` | string | yes | Must equal the registry `id` (asserted against the payload). |
| `publisher_id` | string | yes | Identity for the distinct-publisher KPI. |
| `publisher_name` | string | yes | Searchable. |
| `first_detected` | date | yes | ISO. |
| `days_open` | int | yes | The API owns this figure; the app only classifies it. |
| `past_threshold` | bool | yes | The API owns this too. The app does not recompute it for filtering or KPIs. |
| `status` | string | yes | See the status vocabulary below. |
| `feed_id`, `feed_name`, `feed_type`, `feed_url` | string | no | Feed-level monitors set these; publisher-level ones leave them null. |
| `consecutive_days` | int | no | For checks with a suppression window. |
| `last_contacted` | date | no | Drives the queue's "already contacted" KPI. |
| `quality_score` | number | no | For `SCORE` columns. Fractional values are expected (`72.1`). |
| `trend` | array of numbers | no | The row sparkline. Individual points may be `null`; a null is dropped from the drawn line rather than plotted as a zero, because `st.column_config.LineChartColumn` renders the whole cell as text if the list is not all numbers. |
| `detail` | object | no | Monitor-specific. The only untyped field — see step 4. |

Paging: `_fetch_incidents` follows `meta.total` at `page_size=500` up to 20 pages and
returns one merged snapshot. Filtering, searching and sorting then happen locally over that
snapshot, so the controls respond without a refetch.

Status vocabulary the app already colours and labels:

| Tone | Tokens |
|---|---|
| red | `contact_due`, `not_contacted`, `overdue` |
| grey | `open` — the admin API's only status; it tracks detection, not the contact conversation |
| amber | `awaiting_reply`, `contacted`, `monitoring` |
| green | `resolved`, `on_target` |
| grey | `new` |

An unrecognised token still renders — de-slugged, in grey — so a new status will not break
a page. If it is a status the fleet will use routinely, add it to `monitors/thresholds.py`
with a test.

### Trend

```json
{"data": [{"date": "2026-07-23", "open_count": 9, "past_threshold_count": 4}], "meta": {...}}
```

Roughly 30 points, one per snapshot. Out-of-order points are sorted before charting. An
empty array renders "No trend history", not an error.

### Summary — this is what puts the card on the home page

`/summary` carries one entry per monitor in `data.monitors`:

```json
{"monitor_id": "zero_future", "count": 14, "past_threshold_count": 3,
 "sparkline": [9, 10, 12, 12, 13, 14, 14]}
```

The home-page card and the sidebar badge come from this entry matched to the registry by
`monitor_id`. A registered monitor the API does not report yet shows as a zero/green card
rather than disappearing — that is deliberate, so a registry entry landing before its
endpoint is visible instead of silently missing.

`count` and `past_threshold_count` may be `null`, meaning the batch did not compute that
figure for this snapshot. That is not the same as zero: the card reads em dash and grey
with a "not reported" note, and gets no sidebar badge. Send zero only when the figure is
genuinely zero. Null points in `sparkline` are dropped from the line, as on a row trend.

The card's **state** is judged on the monitor's daily series, so the overview reads
`/monitors/<id>/trend` for every registered monitor as well. A monitor whose trend endpoint
is not deployed yet is judged on the `sparkline` in this entry instead — seven points are
enough for a verdict, thirty are better — and one missing trend endpoint costs that
monitor's history, not the page.

### The quality snapshot

For a `Source.QUALITY` monitor only. One request, no paging: the `summary` block describes
the same fleet as `data`, and a second page would leave the two disagreeing.

```json
{
  "data": [
    {
      "feed_id": "…", "feed_url": "…", "feed_type": "Slot", "feed_version": "V2.0",
      "is_regular": true, "dataset_url": "…", "dataset_name": "…",
      "publisher_id": "pub_x", "publisher_name": "X",
      "status": "OK", "grade": "Gold", "score": 92.7,
      "num_future_opportunity_items": 3477,
      "completeness": {"location": 100, "activities": null},
      "warnings": [], "errors": [],
      "missing_required_fields": {"FacilityUse": ["activity"]},
      "last_assessed": "2026-08-21T01:56:24Z"
    }
  ],
  "summary": {
    "total_feeds": 460, "feeds_scored": 258, "feeds_ok": 346,
    "feeds_with_warnings": 37, "feeds_with_errors": 77, "datasets_with_errors": 37,
    "average_score": 74.0, "median_score": 92.7,
    "score_buckets": [{"lower": 80, "upper": 100, "feed_count": 137}],
    "completeness": {"location": {"average": 95.1, "feeds_reporting": 263}},
    "status_breakdown": [{"value": "OK", "feed_count": 346, "dataset_count": 158}],
    "grade_breakdown": [{"value": "Gold", "feed_count": 149, "dataset_count": 124}]
  },
  "meta": {"snapshot_date": "2026-08-21", "generated_at": "…", "total": 460}
}
```

Every field is optional and every one may be `null`, for the reason `/summary` gives: a
figure the batch did not compute is not a zero. An unreported figure renders as em dash with
no tone, an unreported collection renders as nothing rather than raising, and a feed the
assessment could not score sorts after every scored one rather than as a zero. `status` is
`OK`, `WARNING` or `ERROR`; the vocabulary is case-insensitive, so these sit beside the
incident tokens in `monitors/thresholds.py` without a second code path.

Which figures reach the page:

- `summary` alone fills the five KPIs, the four charts and the whole of the overview card.
  The table never moves them: they describe the fleet the batch assessed, and a filter
  narrowing the rows must not appear to change what was assessed.
- `data` fills the table. `monitors/quality.py` derives what the API does not send: the feed's
  short name from the last segment of `feed_url`, the dataset's mean score (which orders the
  table and keeps a dataset's feeds together), the mean of the reported completeness fields,
  and the issue count.

### The coverage snapshot and its rows

For a `Source.COVERAGE` monitor only. **Two** requests: one object of figures, and the rows
behind it, paginated at `page_size=1000` and merged inside `repository._fetch_site_mappings`
exactly as incidents are.

```json
// GET /admin/active-places-coverage
{
  "data": {
    "run_date": "2026-08-21",
    "source": {"active_places_data_version": "…", "geography_scope": "England",
               "excluded_kinds": ["Slot"]},
    "parameters": {"buffer_metres": 200.0, "postcode_max_metres": 1000.0,
                   "name_max_metres": 500.0},
    "headline": {"coverage_pct": 26.4, "sites_total": 27857, "sites_matched": 7351,
                 "sites_missing": 20506, "local_authorities": 296, "venues_total": 16405,
                 "venues_matched": 7840, "venues_unmatched": 8565,
                 "venues_unmatched_pct": 52.2, "pairs": 10034},
    "coverage_by_region": [{"region_name": "London", "sites_total": 2826,
                            "sites_matched": 1110, "sites_missing": 1716,
                            "coverage_pct": 39.3}],
    "coverage_by_local_authority": [{"local_authority_code": "E07000063",
                                     "local_authority_name": "Lewes", "sites_total": 62,
                                     "sites_matched": 2, "sites_missing": 60,
                                     "coverage_pct": 3.2, "oa_venues": 6,
                                     "oa_venues_unmatched": 4}]
  },
  "meta": {"snapshot_date": "2026-08-21", "generated_at": "…", "total": 1}
}
```

```json
// GET /admin/active-places-site-mappings?page=1&page_size=1000
{
  "data": [
    {"site_id": "1042120", "site_name": "…", "postcode": "TA6 6AW",
     "local_authority_name": "Somerset", "ownership_type_group": "Education",
     "ap_facility_count": 6, "oa_location_names": ["…"], "oa_dataset_urls": ["…"],
     "oa_publisher_names": ["…"], "oa_postal_codes": ["…"], "oa_kinds": ["SessionSeries"],
     "oa_opportunity_count": 122, "distance_metres": 20.4,
     "match_method": "spatial_and_postcode", "name_similarity": null,
     "is_primary_for_venue": true, "is_mutual_best": true}
  ],
  "meta": {"snapshot_date": "2026-08-21", "generated_at": "…", "page": 1,
           "page_size": 1000, "total": 10034}
}
```

Every field is optional and every one may be `null`, for the reason `/summary` gives: a
figure the batch did not compute is not a zero. An unreported figure renders as em dash with
no tone, and a row reporting none sorts after every row that does rather than as a zero.

Which figures reach the page:

- `headline` alone fills the four figures and the whole of the overview card. The table never
  moves them: they describe the estate the batch measured, and a filter narrowing the rows
  must not appear to change what was measured. Its `pairs` count is the exception and is not
  modelled: the caption above the table already states how many rows there are, and two
  figures for the same thing read as a bug the moment a filter moves one of them.
- `coverage_by_region` fills the bar chart, and `coverage_by_local_authority` the map below
  it, joined to the bundled ONS boundaries on `local_authority_code` (a code the boundaries
  do not carry is named in the map's caption, not dropped silently). The other breakdowns the
  payload carries — ownership, management, facility type — are deliberately not modelled
  yet: a field earns a line in `api/models.py` when something draws it.
- the rows fill the table, fetched only once the steward presses "Load site-venue pairs":
  most visits are for the figures and the map, and ten thousand rows over ten pages is the
  slow part of the page. `monitors/coverage.py` derives what the API does not send: the
  venue's display name, the joined publisher and kind cells, the match channel's prose label
  and the similarity as a percentage.

#### Adding a map to a view

Any view with a figure per area can draw one; nothing in the map code knows about coverage.
Build plain rows keyed by area code, then:

```python
# monitors/<view>.py — pure
def my_map(snapshot, boundaries, style, focus=None) -> Choropleth | None:
    return choropleth.choropleth(
        boundaries.only(prefixes=("E",)),
        rows, code_key="local_authority_code", value_field="coverage_pct",
        tooltip=(TooltipField("coverage_pct", "Coverage", ".1f", "%"),
                 TooltipField("sites_total", "Active Places sites", ",")),
        style=style, focus=focus,
    )

# components/<view>_page.py — thin
style = map_chart.map_style("Coverage %")
map_chart.render_map(key, title, lambda focus: my_map(snapshot, boundaries, style, focus),
                     areas=<the boundaries drawn>, height=style.height,
                     attribution=boundaries.attribution, empty_message=…)
```

The tooltip is the area's name then one `Title: value` line per `TooltipField`, formatted
with a Python format spec; a missing figure reads "Not reported". Test the row-shaping and
the `choropleth` call against a synthetic boundary set; only `render_map` is in the
component. Another boundary set is a `geography.BoundarySet` beside `UK_LAD_2024`: a WGS84
GeoJSON (no `crs`) is used as it is, a British National Grid one is converted on load, and
any other CRS is refused.

The rows endpoint has its own name, so the registry entry declares `rows_id`. Deriving a
suffix from the monitor id would point the read at a path that does not exist.

`choropleth(..., log_scale=True)` shades by order of magnitude, for a count too skewed for a
linear ramp (district activity totals run from 1 to tens of thousands); the legend then
labels whole powers of ten as counts (1, 10, 100, 1k). `map_chart.render_map` takes
`controls`, drawn under the title inside the map's fragment (a filter that recolours the
map), and `after`, drawn below the card in the same fragment and handed the area the map is
centred on (a table narrowed to it). The activity coverage page uses both: its local
authority filter *is* the map's "centre on" picker, so the map and the table cannot disagree.

### The activity coverage reads

| Read | Admin path | Contract path |
|---|---|---|
| National figures | `/admin/<slug>/summary` | `/monitors/<id>/summary` |
| Ranking | `/admin/<slug>/top-activities?page=1&page_size=20` | `/monitors/<id>/top-activities` |
| District rows (paged, ≤1000) | `/admin/<slug>` | `/monitors/<id>/districts` |

The summary is `{activity_opportunities, labelled_opportunities, labelled_percentage,
activities_offered, vocabulary_size}` (plus `linked_*`, which the page deliberately leaves
out). A ranking row is `{rank, activity, activity_id, opportunity_count, district_count}`; a
district row is `{district_code, district_name, region_name, country_name, activity,
activity_id, opportunity_count}`. `region_name` is null outside England, where ONS regions do
not exist, and the row then takes its nation as its region. The summary failing costs the
page; the ranking or the rows failing costs only their own section.

### Publisher notification list

`/admin/publisher-notifications` holds stored steward rows, one per publisher, each carrying
its problems as incident-shaped JSON. A new monitor needs nothing here unless it should
alert: add a `Check` to `alerts/checks.CHECKS` and both the Slack digest and the list's
alert rule pick it up. Its email wording comes from `_OBSERVATIONS` as usual.

The daily notification job (`stewards.outreach`) writes the rows. A monitor joins it with a
`Rule` in `outreach/rules.RULES`; see `docs/publisher-notification-job.md`. Its incidents
need `dataset_url` (in `detail` or top level) so pre-checks can link them to the same
dataset, and a feed-level incident needs `feed_id`.

### Failure handling

Already implemented; do not add try/except in a page. `api/client.py` maps outcomes onto
typed errors and `components/errors.py` renders each one:

| Outcome | Error |
|---|---|
| timeout, connection failure, `5xx` | `ApiUnavailable` |
| `401`, `403` | `ApiUnauthorized` |
| `404` | `ApiNotFound` |
| other `4xx`, non-JSON body, shape mismatch | `ApiContractError` |

Reads are cached with `@st.cache_data(ttl=3600)` at the repository layer only — the batch
refreshes once a day, so there is no refresh button.

## 3. Registry entry

Add the `Monitor` and append it to `MONITOR_REGISTRY` in
`src/stewards/monitors/registry.py`. Registry order is the order of the sidebar and of the
home-page cards.

```python
ZERO_FUTURE = Monitor(
    id="zero_future",
    name="Zero future opportunities",
    group=Group.CONTENT,
    severity=Severity.HIGH,
    blurb=(
        "Feeds that parse cleanly but contain no opportunity starting after the snapshot "
        "date. These pass every availability check while being invisible to consumers, so "
        "they are reported separately from stalls and endpoint failures."
    ),
    unit="feeds at zero",
    detail_model=ZeroFutureDetail,
    columns=(
        Col("publisher_name", "Publisher", ColKind.TEXT, primary=True),
        Col("feed_name", "Feed", ColKind.MONO),
        Col("detail.future_count", "Future items", ColKind.NUMBER),
        Col("detail.last_nonzero", "Last non-zero", ColKind.DATE),
        Col("days_open", "Days at zero", ColKind.DAYS),
        Col("trend", "Recent trend", ColKind.SPARKLINE),
        Col("status", "Status", ColKind.STATUS),
        Col("feed_url", "Endpoint", ColKind.LINK, help="Opens the publisher's feed endpoint"),
    ),
    filters=(
        FilterSpec("feed_type", "Feed type"),
        FilterSpec("status", "Status"),
    ),
    query="monitor_zero_future_v1",
    kpi_labels=("feeds at zero", "publishers affected", "past threshold"),
)

MONITOR_REGISTRY: tuple[Monitor, ...] = (
    SINGLE_FEED_STALL,
    FEED_INGESTION_ERROR,
    ZERO_FUTURE,
)
```

A `Col.field` is either an attribute of `Incident` or `detail.<name>`. Nothing else. There is
nothing to register in `app.py`: `components/nav.py` builds the sidebar by iterating
`MONITOR_REGISTRY` and grouping on `Monitor.group`.

## 4. Detail model, if the monitor has detail fields

`Incident.detail` is the one untyped field in the contract, and it is only ever read through
the detail model its monitor declares — never with a string key in a page. Add a subclass in
`src/stewards/api/models.py`:

```python
class ZeroFutureDetail(DetailModel):
    future_count: int | None = None
    last_nonzero: date | None = None
```

Every field optional with a default. Unknown keys are ignored and missing keys default, so a
detail field the API has not started sending yet renders as an em dash instead of raising.
This is the only edit to a shared module that adding a monitor may make, and it is purely
additive.

## 5. The page: usually nothing to write

A sidebar row is a **section**, not a check. Each section asks one question, and the checks
inside it answer it from different angles, so they share one page with a switch across them:
`components/group_page.py` over the Streamlit-free `monitors/sections.py`. `registry.GROUP_PAGES`
maps a `Group` to its view module, and `Monitor.page` reads that mapping.

So a monitor joining a section that already exists writes **no page at all**. Declaring
`group=Group.CONTENT` puts it on "Is the data sound?", one more option on that page's switch,
with its count on the label.

A monitor that needs a **new** section adds a `Group` member, a `GROUP_PAGES` entry, and a
four-line view module:

```python
from stewards.components.group_page import render_group_page
from stewards.monitors.registry import Group

render_group_page(Group.CONTENT)
```

Conventions that matter:

- The file lives in `views/`, **never** in a folder named `pages/`. A `pages/` folder beside
  `app.py` switches Streamlit into v1 multipage mode, where every page file becomes its own
  entrypoint — a deep link would then run the page script directly and bypass the auth gate.
  `tests/smoke/test_pages.py` guards this.
- The numeric prefix is stripped from the route: `views/20_data_sound.py` serves
  `/data_sound`. A link to one check adds `?check=<id>`, which the page consumes on arrival;
  `alerts/slack.page_url` builds exactly that.
- Prefix ranges keep the sidebar order: `00–09` cross-cutting (overview, publisher
  notification list), then one per section. Leave gaps.

## 6. The email draft, if the default sentence is not good enough

Selecting a table row opens a copyable publisher email — the app's only output. It works for
a new monitor with no changes: `monitors/email_draft.py` falls back to a generic
observation ("this feed has been failing the <monitor name> check for N days. First detected
<date>.").

For publisher-facing copy specific to the check, add an entry to `_OBSERVATIONS` keyed by
monitor id, and, if the sentence should cite a detail date or figure rather than
`first_detected`, an `_EVIDENCE_FIELDS` entry naming the detail attribute. Both are
per-monitor lookups with a default, so this is additive. The drafted message is a golden-file
test — update `tests/unit/test_email_draft.py` alongside it.

Everything else in the message comes off the registry entry, so a monitor whose incident is
not a feed does not need new code:

- `entity` picks the noun. A dataset-level monitor sets `entity="dataset"`, and the sentences
  read "this dataset has stopped publishing" rather than calling a whole dataset a feed.
- `email_fields` is the identifying block. The default `Feed` / `Feed type` / `Endpoint` suits
  a feed-level monitor; a dataset-level one declares `Dataset` / `Endpoint` off its own detail
  fields instead of leaving three em dashes in a publisher's inbox.
- The subject names whatever `summary_field` resolves to, falling back to
  `OpenActive <entity>`.
- `First detected` is omitted where the monitor reports no age — see the `Incident` fields
  below. An invented date in a publisher email is worse than an absent one.

## 7. The home-page card and the sidebar badge

Both are automatic. No page code, no layout work:

- `monitors/overview.build_tiles` emits one card per registry entry, in registry order, from
  the matching `/summary` monitor counts plus that monitor's trend series.
- `monitors/overview.nav_badges` emits the count on each section page's switch label, and
  the dot on the section's sidebar row. A monitor with nothing open contributes neither,
  so the sidebar shows only what needs attention.
- Card state and tone come from `monitors/health.assess_monitor` over the daily series — see
  "Card state" below. The sidebar dot reuses the same assessment over the same series, so
  the two can never disagree.
- The card's visualisation is whatever its `viz` declares. `Sparkline()` draws
  `MonitorCount.sparkline`, and fewer than two points draws nothing at all rather than an
  empty axis. `Gauge(benchmark=…)` draws this snapshot's figure against that benchmark.
- The switch label abbreviates a count of 10,000 or more (`784,293` → `784k`), because it is
  a label; the exact figure is on the card.

### Card state

`CRITICAL`, `WARNING`, `HEALTHY` and `NO DATA` are computed, not configured. `monitors/health.py`
holds the arithmetic and nothing else in the app decides a card state:

- **Speed and direction** — the **Theil-Sen slope** of the series (the median of the
  pairwise slopes), divided by the series' own median level to give a rate per day. Being
  relative, the rate is comparable across a monitor counting in single digits and one
  counting in hundreds; `max(level, level_floor)` keeps 0 → 1 → 2 from reading as +100%/day.
- **Confidence** — the **Mann-Kendall** S statistic with its tie correction, as a two-sided
  p-value. Daily counts plateau, so the tie correction is what stops a flat run of equal
  numbers from reading as a trend. Below `min_points` snapshots no trend is claimed at all.
- **Level** — the **Iglewicz-Hoaglin modified z-score** of the latest point against the
  recent median and its median absolute deviation, which catches a step change days before a
  slope can see it. A step must also clear `level_floor` in absolute terms, so one incident
  after a quiet month is not a crisis.

The rules, most severe first: at or beyond `clear_level` is healthy whatever the history did;
then a significant trend in the bad direction at or above `critical_rate` (or an extreme
step) is critical; at or above `warn_rate` (or a lesser step) is a warning; a level above
`clear_level` with no significant movement is a warning; anything else is healthy. The
past-threshold series escalates on top of that: a non-empty backlog is critical unless it is
both trending down and below its own recent range, where it is a warning.

An `INFORMATIONAL` monitor renders a warning as grey "Info" instead of amber — that is the
one place `severity` changes behaviour.

**Direction is a parameter, not a special case.** Every rule runs on the *oriented* series
(the raw value times the direction's sign), so a monitor whose numbers falling is the problem
— a total opportunity count, coverage — declares
`health=HealthPolicy(direction=Direction.DOWN_IS_BAD, clear_level=None)` and gets the same
arithmetic read the other way up. `clear_level=None` says the monitor has no all-clear point:
only its movement can be judged. Tune `warn_rate` and `critical_rate` per monitor if the
defaults (1%/day and 5%/day, roughly a third in a month and a doubling in a fortnight) are
the wrong scale for it.

#### A monitor with no history: the benchmark path

All of the above needs a series. A monitor whose batch reports only this snapshot's number —
an empty `sparkline` and no trend endpoint — has none, and the arithmetic correctly says so:
its card would read `NO DATA` forever, and its chart would draw nothing.

Such a monitor declares `viz=Gauge(benchmark=…)` instead, and `monitors/gauge.py` takes over
both the drawing and the verdict:

- The benchmark sits at the **midpoint** of a track that runs to twice it, so position alone
  says whether the figure is above or below the reference. Past twice the benchmark the bar
  clamps; the caption still states the real multiple.
- `assess_benchmark` returns the same `Health` the trend arithmetic returns, so the chip, the
  tone and the sidebar dot are produced by exactly the code they always were. Bands are
  multiples of the benchmark: above `critical_ratio` is critical, above `warn_ratio` is a
  warning, at or below it is healthy.
- `movement` is always `UNKNOWN` and `points` stays zero. One number carries a level and says
  nothing about direction, so the card renders no trend line it cannot support — the same
  reason a null count is `NO DATA` rather than an all-clear.

**One reference, not two.** A `Gauge` monitor is judged on its benchmark even once its trend
endpoint goes live, so the needle and the chip can never tell different stories. Switching
the entry back to `viz=Sparkline()` is what returns it to trend-based judgement — one line,
and `tests/unit/test_overview.py` asserts both paths so they cannot silently converge.

The form is a meter rather than a dial deliberately: the reader's job is "above or below the
benchmark", which position on a track answers at a glance and at tile size. Adding another
visualisation is one variant in `monitors/tile_viz.py`, one builder returning
`alt.Chart | None`, and one `case` in `components/overview_page.tile_chart`.

#### A monitor `/summary` does not describe: the `Facts` path

A snapshot monitor has no `/summary` entry at all, so there is no count for a card to read
and no sparkline for it to draw. It declares `viz=Facts()` and hands the whole card over
ready-made as an `overview.TileCard` — headline, supporting figures, note, sidebar dot and
count, and verdict — from its own shaping module's `tile_card`. The three non-incident reads all take
this path, and `overview_page.tile_cards` collects them, one branch per source.

The verdict is still a `Health`, so the chip and the tone run through unchanged code. What
each monitor puts in it is its own call: `quality.assess_quality` and
`schema_compliance.assess_compliance` claim a RAG verdict off `thresholds.score_tone`, while
`coverage.assess_coverage` declines to, declares `Severity.INFORMATIONAL` and renders a grey
"Info" chip, because coverage is a measurement rather than a fault queue.

The only thing needed to make the card show real figures is the `/summary` entry for the new
`monitor_id` — from the live API, or from `summary.json` in sample-data mode (next step).

## 8. Sample data

The app ships bundled payloads so it runs and can be reviewed before the API exists:

```bash
STEWARDS_USE_SAMPLE_DATA=true STEWARDS_ENV=dev STEWARDS_DISABLE_AUTH=true \
  uv run streamlit run src/stewards/app.py
```

`api/sample_transport.py` serves `src/stewards/api/sample_data/` through an
`httpx.MockTransport`, resolving paths by file stem:

| Request path | File |
|---|---|
| `…/summary` | `summary.json` |
| `…/monitors/<id>/incidents` | `<id>_incidents.json` |
| `…/monitors/<id>/trend` | `<id>_trend.json` |

A path with no matching file returns 404, which surfaces as `ApiNotFound` on the page. So a
new monitor needs **two new files, and two edits to existing ones**:

1. **`<id>_incidents.json`** — full envelope. Every incident's `monitor_id` must be the new
   id. Cover the cases the tests are required to exercise:
   - one incident past the threshold,
   - one below it,
   - one at exactly `threshold_days` (the boundary that is most likely to be quietly wrong),
   - one with a null optional field and a null/absent `detail` key.
2. **`<id>_trend.json`** — around 30 points ending on the snapshot date.
3. **`summary.json`** — append a `MonitorCount` for the new id to `data.monitors`, with a
   `sparkline` of at least two points. Without this the card renders at zero and the
   overview smoke test that counts one sparkline per monitor fails.

Keep `meta.snapshot_date` at `2026-08-21` across every sample payload: the smoke tests assert
that date, and mixed snapshot dates would make the app contradict itself on screen.

These payloads are also the happy-path contract fixtures for the tests — one copy of each
shape. Test-only variants (empty, malformed, paginated) belong in `tests/fixtures/`.

### A coverage monitor's payloads

Two files, `tests/fixtures/<id>_coverage.json` and `tests/fixtures/<id>_mappings.json`, with
`meta.snapshot_date` at `2026-08-21` like every other fixture. Between them cover: a null
optional figure, a row with an empty list where the API usually sends one, a row carrying
several values in a list field, every value of the monitor's main categorical, both sides of
each boolean the page filters on, and one key with several rows so the grouping and the
toggle are both exercised. Add `<id>_mappings_page1.json` / `_page2.json` if you want the
paging loop asserted, as `active_places_coverage` does. There is no trend file and no
`/summary` entry: the card comes from the snapshot's own figures.

### A quality monitor's payload

One file, `tests/fixtures/<id>_quality.json`, in the envelope above, with `meta.snapshot_date`
at `2026-08-21` like every other fixture. Cover the shapes the page has to survive: every
`status` token, every grade including the null one, a feed with no score, one with a null
completeness field, one carrying an error, one carrying a warning, one with a missing
required field, and a dataset with more than one feed — without it nothing proves the
grouping works. There is no trend file and no `/summary` entry: the card comes from the
snapshot's own `summary` block.

## 9. Switching to the real API

Nothing in the app changes. Point `STEWARDS_API_BASE_URL` at the API, set
`STEWARDS_API_TOKEN`, name the shape it speaks, and drop `STEWARDS_USE_SAMPLE_DATA`. Any
page in sample-data mode renders a banner saying so, so there is no ambiguity about which
mode is on screen.

| Variable | Meaning |
|---|---|
| `STEWARDS_API_BASE_URL` | Required unless sample-data mode is on |
| `STEWARDS_API_TOKEN` | Token for the API; not the user's identity |
| `STEWARDS_API_STYLE` | `contract` (default) or `admin` — see the two shapes above |
| `STEWARDS_API_TOKEN_PARAM` | Query parameter the token rides in; empty means a bearer header |
| `STEWARDS_USE_SAMPLE_DATA` | Serve the bundled payloads instead of calling the API |
| `STEWARDS_CONTACT_THRESHOLD_DAYS` | Fleet contact threshold, default 7 |

Sample-data mode ignores `STEWARDS_API_STYLE` and always speaks `contract`, because that is
the shape the bundled payload files are named for — so a local run pointed at the admin API
keeps every page working when the sample flag goes back on.

Secrets come from the environment or `.streamlit/secrets.toml` only. Never commit a token,
never log one.

A monitor whose data does not fit the per-monitor incidents read needs a new logical read,
and that is a change to shared code: add it to `api/endpoints.py` for **every** shape, add a
cache-free `_fetch_*` plus a cached wrapper in `api/repository.py`, a model in
`api/models.py`, and a `respx`-backed test in `tests/contract/`. Do not call `httpx` from
anywhere but `api/client.py`, and do not build a path anywhere but `api/endpoints.py`.

## 10. Tests

### What you get for free

`tests/unit/test_registry.py` is parametrised over the whole registry, so a new entry is
validated the moment it lands: unique id, page module exists, blurb and unit present,
positive threshold, unique column labels, primary first column, both sample payloads exist,
every `Col.field` and `FilterSpec.field` resolves against the payload, the detail model
validates every payload `detail`, and the payload's `monitor_id` matches the registry.

`tests/smoke/test_pages.py` also asserts, over the whole registry, that every monitor page
lives under `views/` and that the overview renders a card and a sparkline per monitor.

For a quality monitor the same module covers the other half of the registry: the sample
snapshot exists, every column and filter field resolves against it, the sort field reports a
value, and the entry states no contact threshold.

### What you must add

A `tests/unit/test_<id>.py` module. Every pure function gets a happy path, an empty-input
case and one boundary case:

- `to_dataframe(monitor, incidents)` produces the declared columns, in the declared order;
- `days_open == threshold_days` classifies as past threshold, where the monitor reports an
  age at all;
- an empty payload yields an empty frame with the declared columns, not an exception;
- `monitor_kpis` counts incidents, distinct publishers and past-threshold rows;
- the monitor appears in the home-page cards and, if it has queue rows, in the queue union.

For a quality monitor, read that list as: the rows a snapshot expands to, an empty snapshot
yielding an empty frame, a dataset's feeds staying consecutive and ordered, an unscored feed
sorting after a zero-scored one rather than with it, a null summary figure rendering em dash
with no tone, and each chart returning `None` rather than an empty axis when it has nothing
to draw.

### Existing tests you must update

Adding a monitor changes fleet-wide totals, so these hard-coded expectations need editing —
they are the ones that will fail:

| File | What to update |
|---|---|
| `tests/smoke/test_pages.py` | add the new view filename to `PAGES` and `MONITOR_PAGES` |
| `tests/unit/test_overview.py` | `test_sidebar_counts_maps_every_reported_monitor` asserts the exact count dict from `summary.json` |
| `tests/smoke/test_pages.py` | `test_notification_list_hides_closed_rows_by_default` asserts the publishers listed and the stored-source header |

### The bar

`uv run pytest` must pass. Coverage on `src/stewards/{monitors,components,api}` ≥ 90%,
project ≥ 80%. Add a regression test with the offending payload whenever you fix a data bug.

## 11. Runbook

A dashboard reports what is broken; a runbook says what to do about it. Add
`docs/<name>-runbook.md` covering detection, triage sequence, what to tell the publisher and
when to escalate, and link it from `docs/index.md`. Runbooks are not in the app: they live
here and are published to GitHub Pages, and the Documentation page in the app links out
to this site.

## Checklist

- [ ] registry entry appended to `MONITOR_REGISTRY`, `group` naming the right section
- [ ] detail model added to `api/models.py` if the monitor has detail fields
- [ ] a view module only if the monitor opens a new section (otherwise none: it joins an
      existing section page's switch)
- [ ] `<id>_incidents.json` and `<id>_trend.json` in `tests/fixtures/`, with a past-threshold
      row, a below-threshold row, an exactly-at-threshold row and a null optional field
      (a quality monitor ships `<id>_quality.json`; a coverage monitor ships
      `<id>_coverage.json` and `<id>_mappings.json`)
- [ ] `summary.json` carries a `MonitorCount` for the new id, sparkline included
- [ ] home-page card shows the right count, state colour and unit noun
- [ ] `health` policy declared if the monitor's figure is a volume rather than a fault count,
      or if the default rates are the wrong scale for it
- [ ] sidebar badge shows the open count
- [ ] page renders: header with snapshot date, blurb, three KPIs, trend, filters, table
- [ ] selecting a row opens an email draft that names the monitor and the days open
- [ ] `tests/unit/test_<id>.py` added; the fleet-total tests above updated
- [ ] `uv run pytest -q --cov=src/stewards --cov-report=term-missing` green and at the bar
- [ ] `uv run ruff check --fix . && uv run ruff format . && uv run mypy src` clean
- [ ] runbook page added and linked from `docs/index.md`

## Constraints you may not work around

1. **Pages contain no logic.** A page module calls one `render_*_page` component and nothing
   else. All shaping, filtering, derivation and formatting lives in pure functions under
   `monitors/`.
2. **No Streamlit imports in testable logic.** Anything that computes a value must be
   importable without a Streamlit runtime. If a function needs `st`, it belongs in a
   component and must be a thin renderer.
3. **No raw dicts past the client boundary.** `api/client.py` returns parsed JSON;
   `api/repository.py` returns pydantic models. Pages and components see models or
   DataFrames.
4. **Adding a monitor must not touch shared code** beyond an additive detail model. If it
   does, generalise the component.
5. **Read-only.** No mute, assign, re-crawl or send-email actions. A copyable email draft is
   the only output, and no download button goes back into the header.
6. **Every data page states its snapshot date**, via `components.layout.render_header`. A
   page that failed to load renders `render_error_header` instead — no snapshot line,
   because there is no snapshot.
7. **The page module lives in `views/`, never `pages/`.**
8. **Copy tone:** factual, no exclamation marks, no emoji in UI text, ISO dates everywhere
   they describe data.
