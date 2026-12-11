---
title: "ARCH-002 Lumen Commerce platform overview"
format: md
---
# ARCH-002 — Lumen Commerce platform overview

_Synthetic document. Lumen Commerce is a fictional company._

| Field | Value |
|---|---|
| Document ID | ARCH-002 |
| Owner | SRE team |
| Last updated | 2026-10-01 |

## Services and owners

| Service | Purpose | Owning team | On-call rotation |
|---|---|---|---|
| payments-gateway | Card authorisation and capture | Payments Platform team | `pgw-primary` |
| catalog-search | Product search and autocomplete | Search team | `search-primary` |
| notification-hub | Email, SMS and push notifications (OTP, receipts, marketing) | Messaging team | `messaging-primary` |

The Platform team owns shared infrastructure: Kubernetes clusters, cert-manager and the internal message broker `msg-broker-internal`. The SRE team owns observability, SLO reporting and the incident process. DBRE owns PostgreSQL and PgBouncer.

## catalog-search

A search cluster of 6 to 12 data nodes holds the product index (about 2.1 million documents). Full reindexes are needed after schema changes and must run between 22:00 and 06:00 CET. A cache of the 10,000 most frequent queries backs the degraded mode.

## notification-hub

Producers publish to `msg-broker-internal`. Consumers read the `notif.outbound` queue and call external providers: SignalWave (primary SMS), TextNimbus (secondary SMS) and MailRelay (email). Transactional messages (OTP, order and payment confirmations) have a direct path to the providers that bypasses the broker, so a broker outage only affects marketing and push notifications.

## Cross-cutting

- Certificates: internal certificates are issued by cert-manager with 90-day validity (see RB-005).
- Observability: metrics, logs and traces are collected centrally; every alert must link to a runbook.
- Incident process: severity, response times and postmortem rules are defined in POL-002; SLOs in POL-001.
