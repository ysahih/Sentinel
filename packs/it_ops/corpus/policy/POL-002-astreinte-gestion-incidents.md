---
title: "POL-002 Politique d'astreinte et de gestion des incidents"
format: docx
---
# POL-002 — Politique d'astreinte et de gestion des incidents

_Document synthétique. Lumen Commerce est une entreprise fictive._

| Champ | Valeur |
|---|---|
| ID de la politique | POL-002 |
| Propriétaire | Équipe SRE |
| Approuvée par | VP Engineering |
| Entrée en vigueur | 2026-02-01 |

## 1. Niveaux de sévérité

| Sévérité | Définition |
|---|---|
| SEV1 | Panne majeure : paiement ou commande impossible pour plus de 5 % des clients, ou fuite de données. |
| SEV2 | Dégradation majeure d'une fonction critique ou panne partielle (connexion, paiement pour une partie des clients). |
| SEV3 | Dégradation mineure ou panne d'une fonction non critique (recherche lente, e-mails marketing). |
| SEV4 | Impact négligeable, aucun client affecté de manière visible. |

## 2. Délais de réponse

| Exigence | SEV1 | SEV2 | SEV3 |
|---|---|---|---|
| Accusé de réception de l'alerte | 5 min | 5 min | 30 min |
| Désignation d'un incident commander | 10 min | 20 min | Non requis |
| Première mise à jour de la page de statut | 15 min | 30 min | Non requis |
| Mises à jour suivantes | Toutes les 30 min | Toutes les 30 min | Non requis |
| Escalade au manager d'astreinte si non résolu | 30 min | 60 min | 4 h |

Les délais sont comptés à partir du début de l'impact client ou de la première alerte, selon ce qui survient en premier.

## 3. Gel des déploiements

Pendant un SEV1 actif, tout déploiement est gelé sur les services concernés, jusqu'à la levée par l'incident commander.

## 4. Postmortems et actions correctives

1. Un postmortem sans recherche de coupable est obligatoire pour tout SEV1 et SEV2, et doit être publié sous **5 jours ouvrés**. Il est facultatif pour un SEV3, sauf si la même cause racine s'est déjà produite dans les 90 jours précédents.
2. Chaque action corrective a un responsable (équipe ou rôle) et une échéance.
3. L'échéance maximale des actions correctives est de **30 jours** après l'incident pour un SEV1 et de **45 jours** pour un SEV2.
4. Une cause racine récurrente dans un délai de 90 jours déclenche une revue avec le VP Engineering.

## 5. Organisation de l'astreinte

- Rotations hebdomadaires avec un primaire et un secondaire par équipe propriétaire de service.
- Une personne ne peut pas être d'astreinte primaire plus d'une semaine sur quatre.
- Le passage de relais a lieu le lundi à 10:00 avec revue des incidents ouverts.
