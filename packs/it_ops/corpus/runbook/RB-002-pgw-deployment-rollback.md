---
title: "RB-002 payments-gateway: deployment rollback"
format: md
---
# RB-002 — payments-gateway: deployment rollback

_Synthetic document. Lumen Commerce is a fictional company._

| Field | Value |
|---|---|
| Runbook ID | RB-002 |
| Service | payments-gateway |
| Owner | Payments Platform team |
| Last reviewed | 2026-04-03 |
| Related | ARCH-001, POL-002 |

## When to use

Use this runbook for any SEV1 or SEV2 on payments-gateway that starts within 60 minutes of a production deployment. The most recent deployment is the primary suspect until proven otherwise.

## Procedure

1. Identify the release: `deployctl history payments-gateway --limit 5`.
2. Freeze deployments for the service: `deployctl freeze payments-gateway --reason <incident-id>`. During a SEV1, POL-002 requires a freeze on every affected service.
3. Roll back to the previous release **within 15 minutes of detection**: `deployctl rollback payments-gateway --to previous`. Do not attempt a forward fix during a SEV1 unless rollback is impossible (for example a non-reversible database migration); that decision belongs to the incident commander and must be written in the incident channel.
4. Verify that the error rate is back to its pre-deployment baseline for 15 minutes.
5. Keep the freeze until a postmortem owner has been assigned, then lift it with `deployctl unfreeze payments-gateway`.

## Canary policy

Every payments-gateway release goes through a 5 % canary for 20 minutes with automated analysis of error rate and authorisation success rate. Skipping the canary is only allowed for emergency changes and requires written approval from the VP Engineering, recorded in the release ticket.
