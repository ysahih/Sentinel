---
title: "PM-2026-055 payments-gateway pool saturation after PgBouncer upgrade"
format: pdf
---
# Postmortem PM-2026-055 — payments-gateway pool saturation after a PgBouncer upgrade

_Synthetic document. Lumen Commerce is a fictional company._

| Field | Value |
|---|---|
| Incident ID | PM-2026-055 |
| Date | 2026-11-24 |
| Service | payments-gateway |
| Severity | SEV2 |
| Customer impact | 41 minutes (19:03–19:44 CET) |
| Root cause category | Configuration |
| Incident commander | Payments Platform on-call |
| Status | Action items open |

## Summary

During a planned PgBouncer upgrade, the new configuration template reset `default_pool_size` from 50 to the template default of 20. At the evening peak, server connections saturated and 17 % of payment requests failed for 41 minutes. This is the second configuration-related pool incident on payments-gateway in less than three months (see PM-2026-034).

## Timeline (CET)

| Time | Event |
|---|---|
| 18:30 | PgBouncer upgrade completed with the new template. |
| 19:03 | Alert `pgw-db-pool-saturation` fires; impact starts. |
| 19:06 | On-call acknowledges and declares SEV2. |
| 19:15 | Following RB-001 step 3, on-call sees the PgBouncer config change on the dashboard annotations. |
| 19:24 | First status page update. |
| 19:29 | `default_pool_size` restored to 50 with `cfgctl rollback`. |
| 19:44 | Pool utilisation under 80 % for 10 minutes; incident mitigated. |

<!-- pagebreak -->

## Root cause

The upgrade used a generic configuration template instead of the payments-gateway values. The lint rule from PM-2026-034 (action item 3) was still in progress and, as designed, only covered `db.pool.max_size`, not PgBouncer settings.

## Contributing factors

- PgBouncer upgrades were not covered by the DBRE approval rule because the template lives in a separate repository.
- The upgrade was scheduled at 18:30, 30 minutes before the evening peak.

## What went well

- The dashboard annotations added after PM-2026-034 let the on-call engineer find the change in 12 minutes.
- RB-001 was followed in order, including the 10-minute verification at step 7.

## Action items

| # | Action | Owner | Due | Status |
|---|---|---|---|---|
| 1 | Extend the pool lint rule to PgBouncer `default_pool_size` and `max_client_conn` | Payments Platform team | 2026-12-20 | Open |
| 2 | Move the PgBouncer template under the DBRE CODEOWNERS rule | DBRE team | 2026-12-10 | Open |
| 3 | Forbid database infrastructure changes within 2 hours of the evening peak | SRE team | 2027-01-15 | Open |
