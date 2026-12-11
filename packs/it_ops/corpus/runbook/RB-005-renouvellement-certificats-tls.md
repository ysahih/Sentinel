---
title: "RB-005 Renouvellement et expiration des certificats TLS"
format: md
---
# RB-005 — Renouvellement et expiration des certificats TLS

_Document synthétique. Lumen Commerce est une entreprise fictive._

| Champ | Valeur |
|---|---|
| ID du runbook | RB-005 |
| Périmètre | Tous les services (certificats internes) |
| Propriétaire | Équipe Plateforme |
| Dernière revue | 2026-03-18 |

## Contexte

Les certificats internes sont émis par l'autorité de certification interne via **cert-manager**. Leur validité est de 90 jours et le renouvellement automatique est déclenché à J-30. Des alertes sont émises à J-21 et à J-7 si un certificat n'a pas été renouvelé.

Tout certificat géré hors cert-manager est une exception : il doit être inscrit dans le **registre des exceptions** avec un propriétaire et une date d'expiration, sans quoi aucune alerte n'est émise.

## Procédure en cas de certificat expiré

1. Identifier le ou les certificats concernés : `certctl list --expiring --within 0d`.
2. Renouveler manuellement : `certctl renew <nom-du-certificat>`.
3. Redémarrer les consommateurs qui ne rechargent pas les certificats à chaud. Le broker de messages interne (`msg-broker-internal`) nécessite un redémarrage progressif (rolling restart) de ses trois nœuds.
4. Vérifier la chaîne de certificats : `openssl s_client -connect <hôte>:<port> -showcerts`.
5. Ouvrir un ticket pour analyser l'échec du renouvellement automatique, ou pour migrer le certificat vers cert-manager s'il s'agissait d'une exception.

## Prévention

Une revue trimestrielle du registre des exceptions est réalisée par l'équipe Plateforme.
