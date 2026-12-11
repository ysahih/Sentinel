---
title: "RB-003 catalog-search: elevated latency and index rebuilds"
format: md
---
# RB-003 — catalog-search: elevated latency and index rebuilds

_Synthetic document. Lumen Commerce is a fictional company._

| Field | Value |
|---|---|
| Runbook ID | RB-003 |
| Service | catalog-search |
| Owner | Search team |
| Last reviewed | 2026-09-30 |
| Related | ARCH-002, POL-001 |

## Symptoms

- Alert `search-latency-p95`: p95 search latency above 800 ms for 5 minutes.
- JVM heap usage on data nodes above 85 %.

## Procedure

1. Confirm the latency on the **search-latency** dashboard and check whether the issue is global or limited to some shards.
2. Check cluster health with `searchctl health`. Red shards or heap above 85 % indicate memory pressure.
3. If a reindex job is running during business hours (08:00–20:00 CET), pause it immediately: `searchctl reindex pause`. Full reindexes must be scheduled between 22:00 and 06:00 CET.
4. Enable degraded mode, which serves cached results for the most frequent queries: `featurectl enable catalog.search.cache_fallback`.
5. If heap stays above 85 % for 15 minutes, add data nodes (autoscaling maximum: 12 nodes).
6. When p95 latency has stayed below 400 ms for 15 minutes, disable degraded mode and resume any paused reindex outside business hours.

## Notes

Latency incidents count against the catalog-search availability SLO only when they are classified SEV3 or higher (see POL-001 for weighting).
