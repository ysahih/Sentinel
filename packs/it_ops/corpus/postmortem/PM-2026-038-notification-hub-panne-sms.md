---
title: "PM-2026-038 notification-hub : panne du fournisseur SMS et retard des OTP"
format: pdf
---
# Postmortem PM-2026-038 — notification-hub : panne du fournisseur SMS et retard des OTP

_Document synthétique. Lumen Commerce est une entreprise fictive._

| Champ | Valeur |
|---|---|
| ID de l'incident | PM-2026-038 |
| Date | 2026-09-18 |
| Service | notification-hub |
| Sévérité | SEV2 |
| Durée de l'impact client | 210 minutes (09:40–13:10 CEST) |
| Catégorie de cause racine | Dépendance externe |
| Incident commander | Astreinte équipe Messaging |
| Statut | Actions en cours |

## Résumé

Le 18 septembre 2026, le fournisseur SMS principal SignalWave a subi une panne partielle : 65 % des envois échouaient. La file `notif.outbound` a atteint 380 000 messages. Les codes OTP de connexion ont été livrés avec jusqu'à 2 heures de retard, empêchant de nombreux clients de se connecter. La bascule vers le fournisseur secondaire TextNimbus a échoué pendant plus de deux heures car la clé d'API de TextNimbus avait expiré.

## Impact client

Environ 41 000 OTP retardés ; 12 % des tentatives de connexion abandonnées. Les commandes déjà authentifiées n'ont pas été affectées.

## Chronologie (CEST)

| Heure | Événement |
|---|---|
| 09:40 | Début des erreurs chez SignalWave ; début de l'impact. |
| 09:46 | Alerte `notif-outbound-depth` ; accusé de réception à 09:50. |
| 10:05 | Tentative de bascule vers TextNimbus (RB-004 étape 2) : échec, clé d'API expirée. |
| 10:40 | Le support client est informé des retards d'OTP. |
| 11:10 | Priorisation du trafic transactionnel activée (RB-004 étape 3). |
| 12:10 | Nouvelle clé d'API TextNimbus obtenue auprès du fournisseur. |
| 12:15 | Bascule vers TextNimbus réussie. |
| 13:10 | File résorbée, délais de livraison normaux ; fin de l'impact. |

<!-- pagebreak -->

## Cause racine

La cause directe est la panne de SignalWave, une dépendance externe. L'impact a été prolongé par l'impossibilité de basculer : la clé d'API du fournisseur secondaire avait expiré le 2 septembre 2026 et le test mensuel des identifiants prévu par RB-004 n'avait pas été réalisé depuis juin.

## Facteurs contributifs

- La priorisation transactionnelle (étape 3) n'a été activée qu'après 90 minutes.
- Le support client a été informé 60 minutes après le début des retards d'OTP, alors que RB-004 demande de l'informer dès que le retard dépasse 15 minutes.
- Aucune alerte n'existait sur l'expiration des clés d'API des fournisseurs.

## Ce qui a bien fonctionné

- La communication avec SignalWave a permis d'obtenir rapidement un diagnostic.

## Actions correctives

| # | Action | Responsable | Échéance | Statut |
|---|---|---|---|---|
| 1 | Rotation et test mensuel automatisé des identifiants du fournisseur secondaire | Équipe Messaging | 2026-10-18 | Terminée |
| 2 | Exercice trimestriel de bascule de fournisseur SMS | Équipe SRE | 2026-12-18 | Ouverte |
| 3 | Alerte d'expiration des clés d'API des fournisseurs (J-30) | Équipe Plateforme | 2026-10-31 | Terminée |
