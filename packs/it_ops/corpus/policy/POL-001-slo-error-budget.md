---
title: "POL-001 Service Level Objectives and Error Budget Policy"
format: docx
---
# POL-001 — Service Level Objectives and Error Budget Policy

_Synthetic document. Lumen Commerce is a fictional company._

| Field | Value |
|---|---|
| Policy ID | POL-001 |
| Owner | SRE team |
| Approved by | VP Engineering |
| Effective | 2026-01-01 |
| Review | Annual |

## 1. Purpose

This policy defines the availability objectives of Lumen Commerce production services, how downtime is counted against them, and what happens when an error budget is exhausted.

## 2. Measurement window

SLOs are measured over a **rolling 30-day window**. Monthly reports use calendar months.

## 3. Availability objectives

| Service | Availability SLO | Error budget per 30 days |
|---|---|---|
| payments-gateway | 99.95 % | 21.6 minutes |
| catalog-search | 99.9 % | 43.2 minutes |
| notification-hub | 99.5 % | 216 minutes |

catalog-search additionally has a latency objective: p95 search latency below 400 ms in 99 % of 5-minute windows.

## 4. Counting downtime

Downtime is derived from incident customer-impact durations recorded in postmortems:

- SEV1 and SEV2: **100 %** of the impact duration counts against the error budget.
- SEV3: **50 %** of the impact duration counts (degraded but available).
- SEV4: not counted.

## 5. Budget consumption thresholds

1. At **75 %** consumption, the owning team reviews reliability risks in the weekly operations review.
2. Above **100 %** consumption, the SLO is **breached**. The owning team stops shipping new features on that service until the rolling 30-day budget is positive again, and the next sprint prioritises reliability work. The breach is reviewed with the VP Engineering.

## 6. Exceptions

Downtime caused by a declared external provider outage still counts against the budget; reliability of dependencies is part of the service design. Planned maintenance announced 7 days in advance is excluded.
