---
title: Documentation
---

Reference material for the OpenActive Data Stewards dashboard — the internal view of feed
health across the OpenActive publishers. The dashboard reports what is broken; these pages
say what to do about it.

## Contributing

- [Adding a dashboard]({% link adding-a-dashboard.md %}) — the end-to-end procedure for a
  new monitor: registry entry, page, home-page card, API contract, sample data and tests.
- [Deployment]({% link deployment.md %}) — the container image, the GHCR-to-Azure
  pipeline, and the manual set-up behind it.

## Runbooks

- [Single-feed stalls]({% link single-feed-stalls-runbook.md %}) — a feed whose `modified`
  timestamp stops advancing while the endpoint still returns 200.
- [Publisher notification list]({% link publisher-notification-list.md %}) — who needs
  contacting about open problems, and how to record that you did.
- [Publisher notification job]({% link publisher-notification-job.md %}) — the daily job
  that fills the notification list, and the rules it raises problems by.
- [Publisher reply form]({% link publisher-response-form.md %}) — how a publisher answers a
  notification email, and where their answer shows on the list.
- [Metric capture job]({% link metrics-capture-job.md %}) — the monthly job that records
  the KPI framework's figures, because the endpoints behind them keep no history.

Figures in the dashboard come from a daily BigQuery batch, so every page there states the
snapshot date it was built from.
