---
title: "ARCH-001 payments-gateway architecture"
format: md
---
# ARCH-001 — payments-gateway architecture

_Synthetic document. Lumen Commerce is a fictional company._

| Field | Value |
|---|---|
| Document ID | ARCH-001 |
| Service | payments-gateway |
| Owner | Payments Platform team |
| Last updated | 2026-07-01 |

## Responsibilities

payments-gateway authorises and captures card payments for all Lumen Commerce storefronts. It exposes `POST /v2/payments` and `POST /v2/captures` to the checkout front-end and talks to an external card acquirer over mutual TLS.

## Components

- **API pods**: stateless Go service on Kubernetes, 6 replicas by default (autoscaling up to 12).
- **PgBouncer**: transaction pooling between the API pods and the database. `default_pool_size` is 50 server connections; `max_client_conn` is 400.
- **PostgreSQL 15**: one primary and two streaming replicas. Read-only reporting traffic goes to the replicas.
- **Acquirer connector**: outbound calls to the card acquirer, with a 3-second timeout and idempotency keys.

## Connection budget

Each API pod opens at most `db.pool.max_size` client connections (default 40). With 6 replicas this gives 240 client connections towards PgBouncer, multiplexed onto 50 server connections. Peak afternoon traffic needs about 150 client connections.

## Configuration and deployment

- Runtime configuration lives in the `pgw-config` repository and is applied with `cfgctl`. Pool settings are owned jointly with DBRE.
- Releases go through the standard pipeline: build, integration tests, a 5 % canary for 20 minutes, then progressive rollout (see RB-002).

## Dependencies

| Dependency | Type | Failure behaviour |
|---|---|---|
| Card acquirer | External, synchronous | Payment fails; customer can retry |
| PostgreSQL | Internal, synchronous | Payment fails |
| notification-hub | Internal, asynchronous | Receipts delayed; payments unaffected |

## Related runbooks

RB-001 (connection pool exhaustion), RB-002 (deployment rollback).
