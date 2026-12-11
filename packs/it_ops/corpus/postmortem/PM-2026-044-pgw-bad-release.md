---
title: "PM-2026-044 payments-gateway EUR authorisation failures after release"
format: pdf
---
# Postmortem PM-2026-044 — payments-gateway EUR authorisation failures after a release

_Synthetic document. Lumen Commerce is a fictional company._

| Field | Value |
|---|---|
| Incident ID | PM-2026-044 |
| Date | 2026-10-09 |
| Service | payments-gateway |
| Severity | SEV1 |
| Customer impact | 62 minutes (10:12–11:14 CEST) |
| Root cause category | Deployment |
| Incident commander | Payments Platform engineering manager |
| Status | Action items in progress |

## Summary

Release `2026.10.09-2` of payments-gateway upgraded the currency rounding library. Amounts in EUR were sent to the card acquirer with three decimal places, and the acquirer rejected them. About 38 % of checkouts failed for 62 minutes. The release skipped the canary stage. The team spent 33 minutes on a forward fix before rolling back.

## Customer impact

Around 9,800 failed checkouts; estimated lost revenue of 410,000 EUR before retries. All markets using EUR were affected; GBP and CHF payments were not.

## Timeline (CEST)

| Time | Event |
|---|---|
| 10:05 | Release `2026.10.09-2` deployed to 100 % of pods; canary skipped (release marked "low risk" by its author). |
| 10:12 | Authorisation success rate alert fires; impact starts. |
| 10:15 | On-call acknowledges, declares SEV1. |
| 10:22 | Engineering manager takes the incident commander role. |
| 10:24 | Status page updated. |
| 10:25 | Team identifies the rounding change and starts a forward fix. |
| 10:40 | An unrelated payments-gateway configuration deploy goes out; no deploy freeze was in place. |
| 10:50 | Forward fix fails canary analysis. |
| 10:58 | Rollback to `2026.10.09-1` started. |
| 11:14 | Authorisation success rate back to baseline for 15 minutes; incident mitigated. |

<!-- pagebreak -->

## Root cause

The new rounding library defaults to banker's rounding with three decimals for some currencies. No contract test checked the amount format sent to the acquirer. The canary, which would have caught the drop in authorisation success within minutes, was skipped without the VP Engineering approval required by RB-002.

## Contributing factors

- RB-002 step 3 requires a rollback within 15 minutes of detection (by 10:27); the team attempted a forward fix instead, without a written incident commander decision.
- RB-002 step 2 and POL-002 require a deployment freeze during a SEV1; no freeze was applied and another deploy happened at 10:40.
- The release pipeline allowed the canary to be skipped with a simple flag.

## What went well

- The status page was updated within the 15 minutes required for a SEV1.
- The rollback itself completed in 16 minutes.

## Action items

| # | Action | Owner | Due | Status |
|---|---|---|---|---|
| 1 | Enforce the canary in the pipeline; skipping requires a signed approval token | Release Engineering | 2026-11-09 | Done |
| 2 | Contract tests for amount formatting per currency against the acquirer sandbox | Payments Platform team | 2026-10-30 | Done |
| 3 | Quarterly rollback drill for payments-gateway | Payments Platform team | 2026-12-15 | In progress |
| 4 | Automatic deploy freeze when a SEV1 is declared | Release Engineering | 2026-11-30 | Open |
