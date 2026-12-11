---
title: "PM-2026-049 notification-hub : certificat TLS expiré sur le broker interne"
format: pdf
---
# Postmortem PM-2026-049 — notification-hub : certificat TLS expiré sur le broker interne

_Document synthétique. Lumen Commerce est une entreprise fictive._

| Champ | Valeur |
|---|---|
| ID de l'incident | PM-2026-049 |
| Date | 2026-11-02 |
| Service | notification-hub |
| Sévérité | SEV3 |
| Durée de l'impact client | 35 minutes (08:15–08:50 CET) |
| Catégorie de cause racine | Certificat |
| Incident commander | Astreinte équipe Messaging |
| Statut | Actions en cours |

## Résumé

Le certificat TLS du broker de messages interne `msg-broker-internal` a expiré le 2 novembre 2026 à 08:15. Les consommateurs de notification-hub ne pouvaient plus se connecter au broker : les e-mails marketing et les notifications push ont été suspendus pendant 35 minutes. Les messages transactionnels (OTP, confirmations de commande), qui passent par un chemin direct, n'ont pas été affectés ; l'incident a donc été classé SEV3.

## Chronologie (CET)

| Heure | Événement |
|---|---|
| 08:15 | Expiration du certificat ; début de l'impact. |
| 08:22 | Alerte sur le taux d'erreurs TLS des consommateurs ; accusé de réception à 08:25. |
| 08:30 | Certificat expiré identifié (RB-005 étape 1). |
| 08:38 | Renouvellement manuel (RB-005 étape 2). |
| 08:50 | Redémarrage progressif des trois nœuds du broker terminé (RB-005 étape 3) ; fin de l'impact. |

<!-- pagebreak -->

## Cause racine

Le certificat avait été créé manuellement en 2025 lors de la migration du broker et n'avait jamais été placé sous cert-manager. Il ne figurait pas non plus dans le registre des exceptions exigé par RB-005 ; aucune alerte J-21 ou J-7 n'a donc été émise.

## Facteurs contributifs

- La revue trimestrielle du registre des exceptions ne détecte que les certificats déjà inscrits.
- Le redémarrage progressif du broker a pris 12 minutes.

## Ce qui a bien fonctionné

- Application correcte et rapide des étapes 1 à 4 de RB-005.
- La séparation des chemins transactionnels a limité l'impact.

## Actions correctives

| # | Action | Responsable | Échéance | Statut |
|---|---|---|---|---|
| 1 | Migrer le certificat du broker interne vers cert-manager | Équipe Plateforme | 2026-11-30 | Terminée |
| 2 | Inventaire de tous les certificats servis en interne, comparé à cert-manager et au registre des exceptions | Équipe SRE | 2026-12-15 | En cours |
