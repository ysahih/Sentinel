---
title: "PM-2026-034 payments-gateway connection pool exhaustion after config change"
format: pdf
---
# Postmortem PM-2026-034 — payments-gateway connection pool exhaustion after a configuration change

_Synthetic document. Lumen Commerce is a fictional company._

| Field | Value |
|---|---|
| Incident ID | PM-2026-034 |
| Date | 2026-09-08 |
| Service | payments-gateway |
| Severity | SEV2 |
| Customer impact | 48 minutes (14:09–14:57 CEST) |
| Root cause category | Configuration |
| Incident commander | Payments Platform on-call |
| Status | Action items in progress |

## Summary

A configuration change merged as part of a cost-optimisation effort reduced `db.pool.max_size` from 40 to 10 for payments-gateway. Under afternoon traffic the pool saturated and 23 % of payment requests failed with `connection pool timeout` for 48 minutes. The change was deployed at 14:02 and reverted at 14:47.

## Customer impact

About 4,100 payment attempts failed. Most customers retried successfully after recovery; 312 orders were abandoned.

## Timeline (CEST)

| Time | Event |
|---|---|
| 14:02 | Config change to `db.pool.max_size` (40 to 10) propagated to production. |
| 14:09 | Alert `pgw-db-pool-saturation` fires; customer impact starts. |
| 14:14 | On-call acknowledges and declares SEV2. |
| 14:20 | On-call starts RB-001 at step 5 and terminates long-running queries; no improvement. |
| 14:38 | On-call scales payments-gateway from 6 to 9 replicas while database CPU is at 82 %. Error rate increases. |
| 14:41 | First status page update published. |
| 14:44 | A second engineer notices the config commit from 14:02. |
| 14:47 | `cfgctl rollback pgw-config` executed. |
| 14:57 | Pool utilisation under 80 % for 10 minutes; incident mitigated. |

<!-- pagebreak -->

## Root cause

The pool size reduction was reviewed only by the author's team and not by DBRE, although RB-001 states that any production pool sizing change requires DBRE review. With 6 replicas and a pool of 10, the service could hold only 60 client connections, below the roughly 150 needed at afternoon peak.

## Contributing factors

- The responder did not check recent configuration changes (RB-001 step 3) and went straight to query termination.
- The scale-out at 14:38 was performed with database CPU above the 70 % limit set by RB-001 step 6, which worsened contention.
- DBRE was not paged at the 30-minute mark (14:39) as required by the RB-001 escalation rule.
- The pool dashboard did not show configuration change markers.

## What went well

- Acknowledgement within 5 minutes.
- Rollback took effect quickly once the cause was identified.

## Action items

| # | Action | Owner | Due | Status |
|---|---|---|---|---|
| 1 | Require DBRE approval (CODEOWNERS) for pool settings in `pgw-config` | Payments Platform team | 2026-10-08 | Done |
| 2 | Add configuration change annotations to the pgw-db-pool dashboard | SRE team | 2026-10-15 | Done |
| 3 | Add a config lint rule rejecting `db.pool.max_size` below 20 | Payments Platform team | 2026-10-31 | In progress |
