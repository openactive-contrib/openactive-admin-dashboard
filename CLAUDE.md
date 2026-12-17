# CLAUDE.md — OpenActive Data Stewards Dashboard

Internal Streamlit app for the ODI tech team. Monitors data health/quality for ~170
OpenActive publishers. **Read-only, with one scoped exception** (the publisher notification
list, hard rule 5). Data arrives from a RESTful API over a daily BigQuery batch — never
present it as live.

`BUILD_BRIEF.md` holds the settled product decisions and the full API contract; do not
re-decide anything settled there. `Data Stewards Dashboard.dc.html` is the approved UI
mockup — match its structure, hierarchy and copy tone using native Streamlit widgets (no
custom JS components).

## Current state

**The whole procedure for adding one — registry entry, page, home-page card, API contract, sample payloads,
tests — is `docs/adding-a-dashboard.md`.** `.claude/skills/add-monitor/SKILL.md` is the
agent entry point and points at that doc; keep the procedure in the doc, not in the skill.

**Only part of the backing API exists.** `dataset_stall`, `single_feed_stall`,
`feed_ingestion_error` and `dataset_future_decline` read the live interim admin API
(`/admin/<slug>-incidents` and
`/admin/<slug>-trend`, `?as_of=` plus `?token=`), and `/admin/summary` is live
too — it sends `null` for the counts its batch
does not compute yet, which the overview shows as "not reported" (see the `/summary`
contract below). `dataset_orphaned_children` reads
`/admin/dataset-orphaned-children-incidents`, which is live, but has **no history at all**:
its `/summary` sparkline is empty and its trend endpoint 404s, so its card is judged on a
declared benchmark rather than on a series (see "Monitor card states").

Three monitors are **not** backed by incidents (see "The backing reads").
`feed_quality` reads the live `/admin/feed-quality`,
a snapshot of every feed's nightly quality assessment with a fleet-wide `summary` block
beside the rows and no history at all. `active_places_coverage` reads two live endpoints —
`/admin/active-places-coverage` for the run's figures and `/admin/active-places-site-mappings`
for the ~10k site-venue pairs behind them, paginated — with no history either and no
`/summary` entry, so it supplies its whole card itself and carries no count on its switch label. Its page
draws a choropleth of `coverage_by_local_authority` below the region chart, and fetches the
pairs only when the steward presses "Load site-venue pairs" (a session flag keeps them through
filter reruns).
`schema_compliance` has **no endpoint of its own**: it joins the quality snapshot with the
live `/admin/feed-custom-properties` — one paginated read of every feed publishing a property
outside the OpenActive vocabulary, with a fleet-wide `summary` block beside the rows — into
one row per feed, judged against the standard's required and recommended fields. It has no
history and no `/summary` entry either. The quality read decides which feeds are on the page,
so its failure is the page's; the custom-property read failing costs only the Properties tab
and the custom-property column, which the page says rather than showing as zero. There is no
"Schema drift" page: that monitor was retired into this one, and `monitors/schema_drift.py`
outlived it as the shaping behind the Properties tab and the join.
`activity_coverage` (the "Activity coverage" page) reads three live endpoints under
`/admin/activity-coverage`: `/summary` (national figures, which also make its overview card),
`/top-activities` (the national top 20, a bar chart) and the bare path (one row per district
and activity, paged, ~5k rows, loaded with the page). Its page draws a UK district map on a
log scale, filtered by activity (a selectbox) and by local authority (the map's own "centre
on" picker), with a table of the same rows below it. A total across activities counts
**activity tags**, not opportunities — an opportunity tagged with two activities counts under
both — and the page says so wherever one is drawn. It is informational, with no history and
no `/summary` entry.

The publisher notification list reads and writes `/admin/publisher-notifications`: stored
steward rows, not the daily batch, so its page names its own source and its reads are cached
for 30 seconds rather than an hour. A row also carries the publisher's own reply to the
notification email, written by a Jira webhook on the API and read-only here: nine fields that
are not on `PublisherNotificationBody`, so a steward's save can never erase one. A reply the
API cannot match to a row is refused and never stored, which is why the page explains that in
words and links out to `STEWARDS_JIRA_QUEUE_URL` instead of listing it.
`docs/publisher-response-form.md` is the full account. Each row also carries three read-only fields the API
computes per publisher when it reads the row and never stores — `typical_opportunities` (the
120-day median of daily future opportunities, Slots included), `opportunity_share` and
`provider` (the catalogue host, shown through `PLATFORM_NAMES` as the Platform column and
filter) — so they are not on `PublisherNotificationBody` and a save never sends them. A missing **trend**
costs only the chart: `repository.fetch_trend_points` swallows the error, so the monitor's own page
still renders its KPIs, filters and table, and the overview falls back to the summary
sparkline. `api/endpoints.py` holds both URL shapes — `contract` (the versioned
`/api/v1/monitors/<id>/...` design) and `admin` — selected by `STEWARDS_API_STYLE`.

Run the app against the live API in dev mode with auth disabled:

```bash
STEWARDS_ENV=dev STEWARDS_DISABLE_AUTH=true uv run streamlit run src/stewards/app.py
```

A weekday Slack digest runs outside the app: `.github/workflows/incident-alerts.yml` runs
`python -m stewards.alerts` at 10:00 `Europe/London`, whose rules are `alerts/checks.CHECKS`
(one `Check` per condition). The runner builds its own admin-style `StewardsClient` and reads
through the uncached `repository._fetch_*` functions, so it never calls `client.get` itself.

A daily job fills the publisher notification list the same way:
`.github/workflows/publisher-notifications.yml` runs `python -m stewards.outreach` at 08:07
`Europe/London`. The decision tree is `outreach/rules.RULES` (one `Rule` per notification
path, with pre-checks naming the rules that take precedence on the same dataset);
`decide.py` applies it, `reconcile.py` turns findings into row creates and updates, and
`__main__.py` writes nothing unless every monitor's latest snapshot (read with no `as_of`,
because the API echoes a requested date back) is today's and every read is complete.
`docs/publisher-notification-job.md` is the full account. The job also writes one note per
row, `Publisher said fixed on <date>`, when a reply says fixed and carries the date; it is
the only part of a reply that reaches a row's notes, and it is written once.

`publisher_notifications.alert_reasons` is **mirrored by the API's `alerts` SQL**
(`Services/Admin/PublisherNotificationsQuery.cs` in openactive-monitor-api), which the
overview's "Past contact threshold" KPI reads. Change one and the other must follow, or the
KPI and the table disagree. The reply alerts — No reply, Needs help, Fix overdue — are on the
dashboard side only until that SQL catches up.

A monthly job records the KPI framework's figures:
`.github/workflows/capture-metrics.yml` runs `python -m stewards.metrics` at 08:00 UTC on the
1st to the 5th, for the month just ended. The endpoints behind those figures keep no history,
so a month nobody captures is lost; the store is a BigQuery table behind
`/admin/metric-snapshots` on the monitoring API, which owns the table and the endpoint while
this repository owns the job. A row is a **source field, not a finished measure**
(`completeness_location`, never "KPI4"), so a definition that changes later is recomputed over
every month already stored. `metrics/measurements.py` builds the rows — including the
volume-weighted completeness the payload does not carry — and `__main__.py` reads what the
store already holds and sends only what is missing, because a measurement may be captured once
and a re-sent month would be refused in full. It reads the public `/summary` as well as
`/admin`, on a second client built from `ANALYTICS_API_TOKEN`: the API gates that surface on
`Api:AccessToken` rather than `Api:AdminToken`, and the two hold different values. That token
is optional — without it the facility count is the one figure missing, named in the run
summary, and the month is still captured. `metrics/backfill.py` recovers
`datasets_crawled`, the one measure with history behind it; it has no workflow and is run by hand on the rare month the capture misses.
`docs/metrics-capture-job.md` is the full account.

The sidebar's **Ecosystem** section (between Overview and Monitors) holds pages about the
ecosystem as a whole rather than faults in it. They are **not monitors**: no registry entry, no
overview card and no count, so `nav.build_navigation` lists them itself. Its one page today
is Ecosystem over time (`views/05_ecosystem_growth.py`, `components/ecosystem_page.py` over the
Streamlit-free `monitors/ecosystem.py`), which reads `/admin/ecosystem-growth-trend?as_of=`
(`repository.fetch_ecosystem_growth`): one row per calendar month, the current one flagged
`in_progress`, with no `/summary` entry. It draws one line chart whose series a multiselect
picks, and the monthly table below it, newest first; a null figure is blank in the table and
omitted from the chart, never a zero. "With future" is charted but not tabled
(`Series.in_table`). Most figures also carry a `*_list` of the datasets behind them; the table keeps to counts, and selecting a month opens those lists in the usual
row pop-up (`row_dialog`), one tab per list. A null list reads "Not computed for this month",
an empty one "None this month".

Also built out: the overview and the publisher notification list. Runbooks are **not** in
the app: they live in `docs/` and are published to GitHub Pages by
`.github/workflows/pages.yml`. The sidebar's Documentation row opens an in-app page
that links out to `STEWARDS_DOCS_URL` in a new tab, with the example notebooks below
it.

Example notebooks live in `notebooks/` at the repository root and open in free Google Colab
from GitHub. `notebooks/notebooks.yaml` lists them; the Reference → Notebooks page
(`components/notebooks_page.py`, over the Streamlit-free `stewards/notebooks.py`) renders
one card per entry with an "Open in Colab" link. It reads no API data, so its header names
the manifest instead of a snapshot (`layout.render_reference_header`). The Docker image
ships only the manifest. A notebook that reads BigQuery signs in with the user's own Google
account via `google.colab.auth.authenticate_user()` — never a service account or key file;
`tests/unit/test_notebooks.py` enforces that, and that every notebook is listed and
committed without outputs. `notebooks/README.md` is the procedure for adding one.

## Stack

- Python 3.12, Streamlit ≥ 1.40 (`st.navigation`, `st.login`, `st.dataframe` selections)
- `httpx` for the API client, `pydantic` v2 for response models, `pandas` for table shaping
- `pydeck` for maps (`st.pydeck_chart`); every other chart is Altair
- `uv` for dependency management, `ruff` for lint+format, `mypy --strict` on `src/`
- `pytest` + `pytest-cov` + `respx` (httpx mocking) for tests

## Layout

```
src/stewards/
  app.py                     settings, auth gate, st.navigation
  config.py                  Settings + load_settings(mapping); Streamlit-free
  auth/google.py             OIDC gate; `decide()` is the pure allowlist decision
  api/client.py              httpx transport: base URL, auth, timeout, retries
  api/endpoints.py           logical read -> path + query, per API shape; Streamlit-free
  api/errors.py              ApiUnavailable | ApiUnauthorized | ApiNotFound | ApiContractError
  api/models.py              pydantic models mirroring the API contract
  api/repository.py          typed function per endpoint (the ONLY caller of client.py)
  alerts/                    the Slack digest: checks.py (the rules), evaluate.py,
                             slack.py (all Streamlit-free), __main__.py (the runner)
  outreach/                  the daily notification job: rules.py (the decision tree),
                             keys.py, decide.py, reconcile.py (all pure), __main__.py
  metrics/                   the monthly metric capture: measurements.py (one response ->
                             rows, pure), __main__.py (the runner), backfill.py (the
                             one-off crawl-figure recovery)
  notebooks.py               the notebook manifest: models, YAML parsing, Colab/GitHub URLs
  geography.py               map boundaries: GeoJSON -> WGS84 Boundaries (code, name,
                             geometry), converting British National Grid on load (OS
                             formulas, no geospatial dependency); bundles the ONS LAD Dec
                             2024 UK set (`assets/uk_lad_2024.geojson`, EPSG:27700, same
                             file as openactive-monitor)
  monitors/registry.py       Monitor / Col / ColKind / RowSpec / RowDetail / Group / Severity
                             / Source + MONITOR_REGISTRY (registry order is card and
                             sidebar order)
  monitors/tile_viz.py       Sparkline | Gauge | Facts — what a monitor's overview card draws
  monitors/thresholds.py     Tone, days_tone, is_past_threshold, status/score/risk tones
  monitors/health.py         trend arithmetic -> CRITICAL/WARNING/HEALTHY, per monitor
  monitors/gauge.py          the same verdict from a fixed benchmark, for a monitor with no series
  monitors/transforms.py     incidents -> Rows -> DataFrame, tone frame, KPIs, filters
  monitors/quality.py        a fleet quality snapshot -> rows, dataset grouping, figures,
                             card and summary charts
  monitors/coverage.py       the third backing read: an estate coverage snapshot plus its
                             paginated rows -> rows, figures, region chart, card
  monitors/schema_drift.py   a custom-property snapshot -> feed rows, figures, property
                             chart and property table. No monitor of its own since the
                             schema drift page was retired into the compliance page
  monitors/schema_compliance.py
                             the fourth backing read: the quality and custom-property
                             snapshots joined -> one row per feed, verdicts, figures, card
  monitors/activity_coverage.py
                             the fifth: national figures, a ranking and district rows ->
                             figures, ranking chart, district map rows, table, card
  monitors/overview.py       tiles, tile state, sidebar labels
  monitors/sections.py       a sidebar section as one page: its checks, which one opens,
                             and the count on each switch label. Streamlit-free
  monitors/publisher_notifications.py
                             the notification list: alert rule, table, filters, KPIs,
                             edit validation, sidebar dot
  monitors/trend.py          30-snapshot series
  monitors/email_draft.py    the publisher email drafts (one incident, or one publisher)
  monitors/ecosystem.py      the ecosystem growth series -> monthly table and chart
                             (not a monitor: no registry entry, no card)
  monitors/choropleth.py     the app's map builder: boundaries + rows keyed by area code ->
                             a pydeck slippy map + Altair legend (any view, not just coverage)
  components/…               theme, surface, layout, nav, filters, incident_table,
                             trend_chart, email_draft, errors, loading, monitor_page,
                             quality_page, coverage_page, schema_compliance_page,
                             overview_page, publisher_notifications_page, notebooks_page, ecosystem_page
                             quality_page, coverage_page, schema_drift_page,
                             activity_coverage_page, overview_page,
                             publisher_notifications_page, notebooks_page, ecosystem_page,
                             map_chart (the map card + theme-built `map_style`)
  views/…                    one short module per page, zero logic. One per sidebar
                             section, not one per monitor
                             (NOT `pages/` — see hard rule 8)
tests/
  unit/                      pure logic: thresholds, registry, transforms, email
  contract/                  respx-backed client + repository tests
  smoke/                     AppTest renders of every page and every error state
  fixtures/                  test-only payload variants (empty, malformed, paginated)
```

## Hard rules

1. **Pages contain no logic.** A page module calls one `render_*_page` component and nothing
   else. All shaping, filtering, derivation and formatting lives in pure functions under
   `monitors/` — that is what the unit tests exercise.
2. **No Streamlit imports in testable logic.** Anything that computes a value must be
   importable and callable without a Streamlit runtime. `monitors/` and
   `config.py` hold that line; `api/repository.py` is the boundary where `st.cache_data`
   starts. If a function needs `st`, it belongs in a component and must be a thin renderer.
3. **No raw dicts past the client boundary.** `api/client.py` returns parsed JSON;
   `api/repository.py` returns pydantic models. Pages and components see models or
   DataFrames. `Incident.detail` is the one untyped field, and it is only ever read through
   the `detail_model` its monitor declares — never with a string key in a page. `Incident`
   folds top-level keys it does not declare into `detail`, so a monitor whose batch reports
   its measurements un-nested still reaches them through that typed path.
4. **Adding a monitor must not touch shared code.** One registry entry + sample payloads +
   one test module, and a view module only if it opens a new sidebar section. If a new monitor forces an edit to `transforms.py` or
   `incident_table.py`, generalise the component instead of special-casing.
5. **Read-only.** No mute, assign, re-crawl, or send-email actions. A copyable email
   draft is the only output; what it says about an incident comes off the registry entry
   (`entity`, `email_fields`, `summary_field`), never a monitor id in the renderer. CSV export was removed from the header on request — do not
   reintroduce a download button without being asked.

   **Two resources are written to, and no others.**

   **The publisher notification list** (`/admin/publisher-notifications`): stewards may PATCH
   and DELETE its rows, and nothing else, and the daily job (`stewards.outreach`) may POST and
   PATCH them. `client.patch` and `client.delete` exist for it alone. PATCH overwrites every
   column, so a save always starts from `PublisherNotification.to_body()` and changes only the
   form's five fields; `problems` goes back exactly as read. Every write clears the list's
   30-second cache. There is no create in the app; only the job creates rows, and it never
   changes stakeholder, contact or date contacted. Its only status changes are setting an
   Open or In progress row to Resolved once every problem on it has cleared, and setting a
   Resolved row back to In progress (contacted) or Open when a problem returns; closing is
   always a steward's decision. A steward may instead set a row to Excluded (a problem that
   will not be fixed, such as a dataset being offboarded): the job never changes such a row,
   and raises nothing for the datasets or incident keys on it until its status changes.

   **The metric snapshot store** (`/admin/metric-snapshots`): the monthly capture job
   (`stewards.metrics`) POSTs a batch of measurements, and nothing else writes there. A
   measurement may be captured once; the API refuses the whole batch with 409 if any of it is
   already stored, and names what clashed in `ApiError.detail`. There is no update or delete
   route, so a period captured wrongly is corrected in BigQuery rather than from here. The app
   only ever reads the series.

   Do not add writes to any other resource without being asked.
6. **Every data page shows the snapshot timestamp** from the API `meta.snapshot_date`, via
   `components.layout.render_header`, which is the whole header bar (crumb, title,
   snapshot). A page that failed to load renders `render_error_header`
   instead — no snapshot line, because there is no snapshot.
7. Secrets only via `.streamlit/secrets.toml` / env. Never commit tokens, never log the API
   token, never log or display a full user email (`auth.google.mask_email`).
8. **The page modules live in `views/`, never `pages/`.** A folder named `pages` beside the
   entrypoint switches Streamlit into v1 multipage mode, where every page file becomes its
   own entrypoint — a deep link then runs the page script directly and never executes
   `app.py`, silently bypassing the auth gate. `tests/smoke/test_pages.py` guards this.

## Configuration

Env vars, or a `[stewards]` section in `.streamlit/secrets.toml` (env wins). See
`.streamlit/secrets.toml.example`.

| Variable | Meaning |
|---|---|
| `STEWARDS_API_BASE_URL` | Required live API base URL |
| `STEWARDS_API_TOKEN` | Token for the API; not the user's identity |
| `STEWARDS_API_STYLE` | `contract` (default) or `admin` — which URL shape the deployment speaks |
| `STEWARDS_API_TOKEN_PARAM` | Query parameter the token rides in; empty (default) means a bearer header |
| `STEWARDS_ENV` | `prod` (default) or `dev` |
| `STEWARDS_CONTACT_THRESHOLD_DAYS` | Contact threshold, default 7 |
| `STEWARDS_ALLOWED_DOMAIN` | Google workspace allowlist, default `theodi.org` |
| `STEWARDS_DOCS_URL` | Runbooks site the sidebar links out to, default the project's GitHub Pages URL |
| `STEWARDS_RESPONSE_FORM_URL` | The reply form the publisher email links to; `{reference}` becomes the row id |
| `STEWARDS_JIRA_QUEUE_URL` | Queue that form files into, which the list links out to for replies it never received |
| `STEWARDS_DISABLE_AUTH` | Skip the auth gate; honoured **only** when `STEWARDS_ENV=dev` |

## The backing reads

`Monitor.source` says which read backs a monitor, and therefore which shaping module and
which page renderer it gets. Five exist:

- `Source.INCIDENTS` (the default) — a list of faults that age.
  `repository.fetch_incidents` + `fetch_trend_points`, `monitors/transforms.py`,
  `components/monitor_page.py`.
- `Source.QUALITY` — a snapshot of the whole fleet with a `summary` block beside its rows and
  no history. `fetch_quality`, `monitors/quality.py`, `components/quality_page.py`.
- `Source.COVERAGE` — how much of an external estate the fleet reaches: figures from one read
  and rows from a second, paginated one, and no history either. `fetch_coverage` +
  `fetch_site_mappings`, `monitors/coverage.py`, `components/coverage_page.py`. The rows
  resource has its own name, declared as `Monitor.rows_id`.
- `Source.SCHEMA_COMPLIANCE` — how closely each feed follows the standard. The only read
  with no endpoint of its own: it joins the quality snapshot with the custom-property one,
  under the ids `repository._fetch_schema_compliance` holds, into one row per feed.
  `fetch_schema_compliance`, `monitors/schema_compliance.py`,
  `components/schema_compliance_page.py`, with `monitors/schema_drift.py` shaping the
  custom-property half and the page's Properties tab. The quality read is required; the
  custom-property read failing leaves `SchemaComplianceSnapshot.custom_properties` as `None`
  for the page to explain.
- `Source.ACTIVITY_COVERAGE` — which activities the fleet's opportunities name: national
  figures, a national ranking and paginated district-activity rows, three resources with no
  history. `fetch_activity_summary` + `fetch_top_activities` + `fetch_activity_districts`,
  `monitors/activity_coverage.py`, `components/activity_coverage_page.py`.

None are interchangeable: a quality, coverage or compliance row has no `first_detected`,
`days_open` or `past_threshold`, and folding any into an `Incident` would mean inventing all three; and a
coverage monitor's figures do not arrive beside its rows, so it cannot be one request. Such a
monitor has no trend, no contact threshold, no email draft and no place on the publisher notification list,
and its page puts the snapshot's own figures and charts where the KPIs and the trend chart
would be.
Everything the registry already drove is unchanged: `columns` and `ColKind` format and
RAG-shade the table identically, `filters` become the same selectboxes, and the card's verdict
is a `Health`, so the chip, the tone and the sidebar dot run through untouched code. A
quality, coverage or compliance column path is a plain attribute name (`score`, `dataset_score`,
`match_label`) — there is no `detail.` or `part.` prefix on such a row.
`tests/unit/test_registry.py` is parametrised over all five kinds and skips the checks that
do not apply, keyed off the declared source. `docs/adding-a-dashboard.md` "The backing reads"
is the full account. **Adding a sixth read is not a registry entry** — it is a `Source`
member, a shaping module, a page renderer, both URL shapes, models, repository reads and a
branch in `overview_page.tile_cards`.

## Monitor card states

A card's visualisation is declared per monitor — `Monitor.viz` is a `Sparkline` (the
default), a `Gauge` or `Facts` — and `components.overview_page.tile_chart` dispatches on it.
Adding another is one variant in `monitors/tile_viz.py`, one builder returning
`alt.Chart | None`, and one `case`; switching a card between them is one line in its registry
entry.

`CRITICAL` / `WARNING` / `HEALTHY` / `NO DATA` on an overview card is computed from the
monitor's own daily series, not configured: `monitors/health.py` runs a Theil-Sen slope
(relative to the series' own level, so it is scale-free), a tie-corrected Mann-Kendall
p-value and an Iglewicz-Hoaglin modified z-score for a step change, and the past-threshold
series escalates on top. The overview therefore reads every monitor's trend
(`repository.fetch_monitor_trends`) and falls back to the `/summary` sparkline for a monitor
whose trend endpoint is not deployed. Which way is bad is per monitor: `Monitor.health` is a
`HealthPolicy`, and a monitor whose figure is a volume rather than a fault count declares
`Direction.DOWN_IS_BAD` — every rule runs on the oriented series, so there is no second code
path for it.

A monitor whose figure `/summary` does not describe at all is the other exception:
`viz=Facts()` says the card draws no chart and reads no count, and the monitor hands the whole
card over ready-made as an `overview.TileCard` — headline, a few supporting figures, the note,
the sidebar dot and count, and the verdict. Four monitors do this today.
`monitors.quality.assess_quality` produces `feed_quality`'s `Health` from the fleet average
score on the same bands `thresholds.score_tone` shades the Score column with, so the card and
the table cannot tell different stories. `monitors.coverage.assess_coverage` makes the other
choice deliberately: coverage is a measurement, not a fault queue, so the monitor declares
`Severity.INFORMATIONAL` and the card renders a grey "Info" chip — the one place `severity`
changes behaviour — rather than claiming a RAG verdict there is no defensible number to
support. `monitors.schema_compliance.assess_compliance` makes the opposite choice, and
deliberately: a missing required field breaks the standard, so that monitor declares
`Severity.MEDIUM` and its card carries a RAG chip. Its level is the compliant share on the
same `score_tone` bands, held back from `HEALTHY` while any feed falls short of the key
fields. `overview_page.tile_cards` collects every such card, one branch per source.
support. `monitors.schema_drift.assess_drift` makes the same choice for the same reason: a
custom property is not a fault. `monitors.activity_coverage.assess_activity_coverage` does the
same for the labelled share. `overview_page.tile_cards` collects every such card, one branch
per source.

A monitor with **no series at all** is the other exception: `viz=Gauge(benchmark=…)` makes
`monitors/gauge.assess_benchmark` produce the verdict from that benchmark instead, returning
the same `Health` type so the chip, tone and sidebar dot run through unchanged code. Its
`movement` is always unknown and its `points` zero, so the card claims no trend it cannot
support. `docs/adding-a-dashboard.md` §7 "Card state" is the full account.

## The `/summary` contract

Every count in `BUILD_BRIEF.md` §3 is `int | None`. A deployment sends `null` for a figure
its batch does not compute for that snapshot — the live admin API does exactly this for
`open_incidents` and `past_threshold` — and null is not zero: the KPI reads em dash with no
tone, the tile says "not reported", and the sidebar badge is omitted.
`monitors.overview.format_count` owns that rendering. The overview's "Open incidents" and
"Past contact threshold" KPIs do **not** read `/summary`: they show the publisher notification
list's `open` and `alerts` counts (`/admin/publisher-notifications/summary`), the same figures
as that page's "open" card and its Needs attention column, read tolerantly so a failing list costs
only those two figures. The same applies per monitor inside
`data.monitors` (`count`, `past_threshold_count`, and null points in `sparkline`).

Beyond those counts, `/summary` may send optional `publishers_with_issues_delta`,
`open_incidents_delta` and `past_threshold_delta` (change against the previous snapshot).
They are `int | None` too: absent means the KPI renders with no delta, never a fabricated
zero. `monitors.overview.format_delta` owns the sign convention. The overview draws none of
them today: its KPIs are "Publishers monitored" plus the two notification-list figures, and
the "Publishers with issues" card was removed on request — do not reintroduce it unasked.

## Testing bar

- `pytest` must pass. Coverage on `src/stewards/{monitors,components,api}` ≥ 90%, project
  ≥ 80%. Currently 100% / 99% / 99% and 99% overall.
- Every pure function gets: a happy path, an empty-input case, and one boundary case
  (`days_open == threshold`, zero rows, null score, missing optional field).
- API client tested with `respx` against fixtures — including 401, 500, a timeout, a
  malformed payload and a two-page paginated response. Never hit the network in tests.
- Threshold arithmetic has its own module, `tests/unit/test_thresholds.py`; it is the logic
  most likely to be quietly wrong.
- `tests/unit/test_health.py` owns the trend arithmetic, the other logic most likely to be
  quietly wrong: every rule is asserted at its boundary and the direction parameter is
  asserted to be a mirror of itself rather than a second code path.
- `tests/unit/test_registry.py` parametrises over the whole registry, so every future
  monitor is validated for free — ids, page module, sample payload, resolvable column and
  filter fields, detail model. It covers all four backing reads, skipping whichever checks
  do not apply to the monitor's declared `source`.
- Smoke tests use `AppTest`. `AppTest.from_function` re-executes the function's own source,
  so such a script must import everything it uses and annotate its parameters with builtins
  only (`exc: object`) — a quoted annotation gets unquoted again by ruff's UP037 fix.
- Add a regression test with the bug's payload whenever you fix a data bug.

## Commands

```bash
uv sync --extra dev                                     # install
uv run streamlit run src/stewards/app.py                # see "Current state" for the flags
uv run pytest -q --cov=src/stewards --cov-report=term-missing
uv run ruff check --fix . && uv run ruff format .
uv run mypy src
```

## Conventions

- Type hints everywhere; `from __future__ import annotations`.
- Docstrings only where behaviour is non-obvious — no restating the signature.
- Semantic colours are fixed: red `#C6413B`, amber `#C77F1A`, green `#1F7A4C`,
  grey `#5C6B76`, teal `#0E8F8A` (primary). Defined once in `components/theme.py`; use
  `theme.markdown_colour(tone)` for coloured text rather than inline HTML.
- Copy tone: factual, no exclamation marks, no emoji in UI text. Dates are ISO
  everywhere they describe data (snapshots, incidents). The runbooks on GitHub Pages are
  outside the app and set their own conventions.
- Cache API reads with `@st.cache_data(ttl=3600, show_spinner=False)` at the repository
  layer only; the wrapped `_fetch_*` function stays cache-free so tests call it directly.
  The cache's own spinner renders as a bare line at the top of the page, so pages wrap their
  reads in `components.loading.loading(message)` instead: one centred card, styled in
  `surface.py`, cleared when the reads return. Only reads go inside the block, and each card
  in one run needs its own message (it names the container key).
  `tests/unit/test_loading.py` fails on a cached read with a spinner.
- No page or component builds a URL. `api/endpoints.py` maps each logical read onto a path
  and query per shape; both shapes route every read, and an endpoint a deployment has not
  built yet answers 404, which becomes `ApiNotFound` on the page that needs it.
- Filtering, searching and sorting happen locally over the cached snapshot, not as API query
  params, so the controls respond without a refetch and stay unit-testable.
- The full brand palette lives in `components/theme.py`; `.streamlit/config.toml` mirrors it
  onto Streamlit's own tokens (including `[theme.sidebar]` for the dark sidebar and the
  red/orange/yellow/green/gray/blue slots that back `:red[…]` and the alert boxes).
  `tests/unit/test_theme.py` fails if the two drift apart, so change both or neither, and
  it also fails on any hex inlined outside `theme.py`.
- The page background is the canvas tint; cards are white. Streamlit has no theme token for
  a container's fill, nor a per-element type scale, so `components/surface.py` holds the
  app's **only** stylesheet: card fill plus the header-bar and KPI type scale. Cards opt in
  with `card("name")` — never a bare `st.container(border=True)`. Elements hook the type
  scale through container **keys** (`st-key-*`), never a generated emotion class, and no
  data is ever interpolated into markup.
- `layout.tone_metric(label, value, tone, slug=…, delta=…, sub=…)` renders every KPI. Its
  `slug` must be unique on the page — it becomes the container key. `tone=None` leaves the
  value in body ink, for a figure that is context rather than a state.
- **A sidebar row is a section, not a check.** Each section is named for the question it
  answers (`Group`), and the checks inside it share one page with a switch across them:
  `components/group_page.py` over `monitors/sections.py`, with `registry.GROUP_PAGES`
  mapping a `Group` to its view module and `Monitor.page` reading that mapping. The counts
  ride on the switch labels, so a section row carries no number: one number over several
  checks could only be a total. It carries a dot instead, coloured by the worst state among
  its checks (`sections.attention`). `nav.switch_to` remembers which check to open, so an 
  overview tile still links to one by id.
- Streamlit's built-in sidebar nav takes a plain-text label, so it is hidden
  (`st.navigation(..., position="hidden")`) and `components/nav.render_sidebar` draws the
  grouped sidebar with `st.page_link` plus an icon per row and, where something wants a
  steward, a coloured dot.
- Charts are Altair, built by `monitors/trend.py` and passed their colours by the caller:
  `st.line_chart` cannot draw a dashed series or a transparent plot area. Tile sparklines
  are axis-less; the trend chart is solid teal over dashed red.
- Maps are the one exception to Altair: `monitors/choropleth.choropleth` builds a pydeck
  `Deck` (deck.gl, Streamlit's own element — not a custom component) and
  `components/map_chart.render_map` draws it. The interaction is a web map's: wheel or pinch
  zooms at the cursor, drag pans, double-click zooms in, Streamlit's +/− buttons sit on the
  map; rotation and tilt are off. Vega-Lite cannot do this — it binds wheel/drag only to x/y
  scales, and a map has none. Hover darkens the area and shows its tooltip, which is plain
  text built and formatted in Python (`tooltip_text`), never markup. Colours are computed
  per feature in Python too, and the legend is a small pixel-placed Altair chart (an axis
  would be squeezed to nothing by Streamlit's fit-autosize). The features go to deck.gl as a
  compact `data:` URL: pydeck indents its JSON, which would quadruple the payload. A
  sequential ramp (`theme.COVERAGE_RAMP`) for a measurement, shaded by order of magnitude
  (`choropleth(..., log_scale=True)`) for a count too skewed for a linear one; grey
  (`MAP_NO_DATA`) for a null, never the ramp's low end. `render_map` takes `controls` (filters
  drawn inside the map's fragment) and `after` (content below the map, given its focused area). The basemap is Carto Positron (loaded by the user's browser from
  basemaps.cartocdn.com, no token); its attribution and the boundaries' must be shown
  wherever a map is. "Centre on" and "show the whole map" live in an `st.fragment` and set
  the map's opening view; the map sits in a container keyed on a view revision, so each
  press mounts a fresh map rather than nudging the one the user has moved.
- Use `width="stretch"` / `width="content"`. `use_container_width` is past its removal date.
- Route URLs drop the filename's numeric prefix: `views/10_data_arriving.py` serves
  `/data_arriving`. A link to one check on a section page adds `?check=<id>`, which the page
  consumes on arrival so the switch owns the choice from then on.
- `layout.render_header` requires a `Meta`: every page it serves is backed by the daily
  batch, so the snapshot line is never optional.

## Before you finish a task

Run lint, mypy and the full test suite. State what you did not test and why.
