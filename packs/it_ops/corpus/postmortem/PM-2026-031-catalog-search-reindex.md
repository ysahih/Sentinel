---
title: "PM-2026-031 catalog-search latency during business-hours reindex"
format: pdf
---
# Postmortem PM-2026-031 — catalog-search latency during a business-hours reindex

_Synthetic document. Lumen Commerce is a fictional company._

| Field | Value |
|---|---|
| Incident ID | PM-2026-031 |
| Date | 2026-08-27 |
| Service | catalog-search |
| Severity | SEV3 |
| Customer impact | 130 minutes (11:30–13:40 CEST) |
| Root cause category | Capacity |
| Incident commander | Search team on-call |
| Status | Action items closed |

## Summary

On 27 August 2026 a full reindex of the product catalogue was started at 11:30, during business hours, after a schema change to the product index. The reindex pushed JVM heap usage on the data nodes above 90 %. Search p95 latency rose to 2.4 seconds and roughly 6 % of search requests timed out. Browsing and checkout were not affected. The incident lasted 130 minutes.

## Customer impact

Search remained available but slow. Conversion from search sessions dropped by an estimated 9 % during the window. No data was lost.

## Timeline (CEST)

| Time | Event |
|---|---|
| 11:30 | A developer triggers a full reindex from the admin console after a schema change. |
| 11:36 | Alert `search-latency-p95` fires; on-call acknowledges at 11:41. |
| 11:41–12:05 | On-call investigates query patterns; the alert did not link to RB-003. |
| 12:05 | Degraded mode enabled (`catalog.search.cache_fallback`), latency partly improves. |
| 12:45 | A search engineer joins and pauses the reindex (`searchctl reindex pause`). |
| 13:10 | Heap back under 75 %; two extra data nodes added. |
| 13:40 | p95 below 400 ms for 15 minutes; degraded mode disabled, incident closed. |

<!-- pagebreak -->

## Root cause

The full reindex doubled the memory footprint of the active shards while serving production traffic. The cluster was sized for peak traffic only, not for peak traffic plus a reindex. The admin console allowed reindexes at any time, contrary to the scheduling rule in RB-003 (22:00–06:00 CET).

## Contributing factors

- The latency alert did not contain a link to RB-003, so the on-call engineer did not apply step 3 (pause the reindex) for 70 minutes.
- Index size had grown 40 % since the last capacity review.

## What went well

- Degraded mode reduced customer impact as soon as it was enabled.

## Action items

| # | Action | Owner | Due | Status |
|---|---|---|---|---|
| 1 | Add the runbook link to every catalog-search alert | SRE team | 2026-09-10 | Done |
| 2 | Block full reindex triggers between 08:00 and 20:00 CET in searchctl and the admin console | Search team | 2026-09-30 | Done |
| 3 | Capacity review including reindex headroom | Search team | 2026-10-31 | Done |
