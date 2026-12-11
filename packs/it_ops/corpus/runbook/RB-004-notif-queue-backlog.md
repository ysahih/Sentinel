---
title: "RB-004 notification-hub: outbound queue backlog"
format: md
---
# RB-004 — notification-hub: outbound queue backlog

_Synthetic document. Lumen Commerce is a fictional company._

| Field | Value |
|---|---|
| Runbook ID | RB-004 |
| Service | notification-hub |
| Owner | Messaging team |
| Last reviewed | 2026-10-20 |
| Related | ARCH-002, POL-002 |

## Symptoms

- Alert `notif-outbound-depth`: queue `notif.outbound` deeper than 50,000 messages, or oldest message older than 10 minutes.
- One-time passwords (OTP) and order confirmations delivered late.

## Procedure

1. Check the provider error-rate dashboard. Primary providers: SignalWave (SMS) and MailRelay (email). Secondary SMS provider: TextNimbus.
2. If a provider's error rate is above 20 % for 5 minutes, fail over to the secondary provider: `notifctl provider failover sms --to backup`.
3. Prioritise transactional traffic (OTP, order and payment confirmations) over marketing: `notifctl priority set transactional`.
4. Scale consumers up to 40 pods: `kubectl -n messaging scale deploy/notif-consumer --replicas=40`.
5. If OTP delivery is delayed by more than 15 minutes, inform Customer Support through the `#support-escalations` channel.
6. After recovery, let the backlog drain. Marketing messages older than 24 hours are discarded automatically.

## Prerequisites

The secondary provider's credentials must be valid at all times. They are stored in the secrets manager under `messaging/textnimbus` and must be tested monthly.
