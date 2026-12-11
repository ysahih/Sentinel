---
title: "RB-001 payments-gateway: database connection pool exhaustion"
format: md
---
# RB-001 — payments-gateway: database connection pool exhaustion

_Synthetic document. Lumen Commerce is a fictional company._

| Field | Value |
|---|---|
| Runbook ID | RB-001 |
| Service | payments-gateway |
| Owner | Payments Platform team |
| Last reviewed | 2026-06-12 |
| Related | ARCH-001, POL-002 |

## Symptoms

- Alert `pgw-db-pool-saturation`: client connections at the configured pool maximum for more than 3 minutes.
- p99 latency of `POST /v2/payments` above 2 seconds.
- HTTP 5xx rate above 1 % with errors `connection pool timeout`.

## Procedure

1. Acknowledge the page within 5 minutes and declare a severity according to POL-002. Open the incident channel `#inc-<date>-pgw`.
2. Confirm the symptoms on the dashboard **pgw-db-pool**: active client connections, waiting clients, and PgBouncer server connections.
3. **Check recent changes first.** List commits to the `pgw-config` repository in the last 24 hours, with particular attention to `db.pool.max_size` and the PgBouncer settings `default_pool_size` and `max_client_conn`. If a change correlates with the start of the incident, go directly to step 4.
4. Revert the configuration change: `cfgctl rollback pgw-config --to <last-good-sha>`. Propagation to all pods takes about 3 minutes.
5. If no recent change explains the saturation, look for long-running queries: `SELECT pid, now() - query_start AS age, query FROM pg_stat_activity WHERE state = 'active' ORDER BY age DESC;`. With approval from the incident commander, terminate queries older than 5 minutes with `pg_terminate_backend(pid)`.
6. Scale out the API only if database CPU is **below 70 %**: `kubectl -n payments scale deploy/payments-gateway --replicas=9`. Scaling out while the database is saturated increases contention and is forbidden.
7. Verify recovery: pool utilisation below 80 % and 5xx rate below 0.1 % for 10 consecutive minutes before declaring the incident mitigated.
8. Post an update in the incident channel and on the status page at the frequency required by POL-002.

## Escalation

If the incident is not mitigated within 30 minutes, page the Database Reliability (DBRE) on-call through the `dbre-primary` rotation. Any change to pool sizing in production requires DBRE review.
