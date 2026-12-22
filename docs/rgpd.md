# Données personnelles et RGPD

Ce guide s'adresse au responsable de traitement qui déploie Sentinel et à son DPO. Il décrit ce que le logiciel stocke, ce qu'il fait des données personnelles et ce qui reste à votre charge. Ce n'est pas un avis juridique.

Décisions techniques : [ADR 0007](adr/0007-privacy.md) (en anglais). Sécurité : [security.md](security.md).

## Où se trouvent les données

Tout est dans une seule base PostgreSQL. Sentinel n'envoie aucune télémétrie.

| Donnée | Table | Peut contenir des données personnelles |
|---|---|---|
| Fichier d'origine, passages, champs extraits | `document_files`, `chunks`, `documents` | Oui, celles des documents |
| Travaux en attente ou terminés | `jobs` | Oui : nom du fichier, et contenu jusqu'à la fin du traitement |
| Traces de l'agent | `agent_runs`, `agent_steps`, tables `checkpoint*` | Oui : la tâche demandée et les extraits lus |
| Alertes | `alerts` | Possible, dans le message |
| Preuves d'effacement | `erasures` | Non : identifiants techniques, empreinte du fichier, compteurs, nom du jeton |

Les questions posées dans l'interface ne sont pas enregistrées. Les tâches confiées à l'agent le sont.

## Ce que voit le modèle

- **Modèle local (Ollama), par défaut** : aucune donnée ne quitte votre infrastructure.
- **Modèle hébergé (Gemini)** : le fournisseur reçoit les passages utiles à la réponse. Les identifiants reconnus sont remplacés avant l'envoi par des étiquettes comme `[EMAIL_1]`, puis rétablis dans la réponse. La table de correspondance reste en mémoire, le temps d'un appel.

| Identifiant | Vérification |
|---|---|
| Adresse e-mail | Format |
| Téléphone français ou international | Format |
| IBAN | Clé modulo 97 |
| Numéro de sécurité sociale (NIR) | Clé modulo 97, Corse comprise |
| Carte bancaire | Clé de Luhn |

`SENTINEL_PRIVACY_MASKING` vaut `auto` (masquer pour un fournisseur hébergé), `always` ou `never`.

> **Limite importante.** Les noms, adresses postales et informations de santé ne sont pas détectés. C'est une pseudonymisation partielle, pas une anonymisation : le texte envoyé reste une donnée personnelle. Pour des documents sensibles, utilisez un modèle local.

## Répondre aux demandes des personnes

Ces actions demandent le rôle `approver`.

**Droit d'accès (article 15).** Retrouver où une personne apparaît, par son nom ou un identifiant. Un numéro est retrouvé quelle que soit son écriture : `06 12 34 56 78` trouve `+33 6 12 34 56 78`.

```bash
curl -X POST localhost:8000/packs/qhse/privacy/search -H "Authorization: Bearer $TOKEN" \
  -H 'content-type: application/json' -d '{"term": "06 12 34 56 78"}'
```

**Droit à l'effacement (article 17).** Supprimer un document et ses copies, en une seule transaction : fichier, passages, alertes, travaux, exécutions de l'agent qui l'ont lu et leurs points de reprise.

```bash
curl -X POST localhost:8000/packs/qhse/documents/<id>/erasure -H "Authorization: Bearer $TOKEN"
```

La réponse est une preuve d'effacement, consultable ensuite avec `GET /packs/qhse/erasures`. Le même fichier est ensuite refusé, même renommé, pour qu'un dossier surveillé ou un webhook ne le réintroduise pas. Si l'agent est en train de lire le document, la demande est refusée (409) : réessayez quand il a fini.

`DELETE /documents/<id>` existe toujours pour l'usage courant. Il ne supprime ni les traces ni les alertes : ne l'utilisez pas pour une demande d'effacement.

**Rectification (article 16).** Déposez la version corrigée sous le même nom de fichier : elle remplace la précédente.

## Durées de conservation

Sans réglage, rien n'est supprimé automatiquement. Fixez une durée, en jours :

```bash
SENTINEL_RETENTION_RUNS_DAYS=90    # exécutions de l'agent terminées
SENTINEL_RETENTION_JOBS_DAYS=30    # travaux terminés
```

Le worker applique ces durées toutes les heures. Pour vérifier avant d'activer : `python -m app.cli purge --dry-run`. Les exécutions qui attendent une validation ne sont jamais purgées. La durée de vie des documents eux-mêmes dépend de votre politique : elle n'est pas automatisée.

## Décisions automatisées (article 22)

L'agent ne modifie rien seul. Chaque écriture est suspendue jusqu'à ce qu'une personne l'approuve ou la refuse. La décision et son auteur sont conservés avec l'exécution.

## Ce qui reste à votre charge

- La base légale, l'information des personnes et l'inscription au registre des traitements (article 30).
- L'analyse d'impact (AIPD) si vos documents contiennent des données de santé ou portent sur la surveillance de salariés. Des rapports d'accident du travail en contiennent souvent.
- Le contrat de sous-traitance (article 28) avec l'hébergeur et, le cas échéant, le fournisseur du modèle. Vérifiez aussi le pays de traitement et si l'offre gratuite autorise la réutilisation des données.
- Les sauvegardes de la base : un effacement ne les modifie pas.
- Les copies hors de Sentinel : boîte mail, dossier surveillé, messages envoyés par n8n vers Discord ou Slack.

### Modèle de ligne pour le registre

| Champ | Proposition à adapter |
|---|---|
| Finalité | Recherche et suivi dans la documentation interne |
| Personnes concernées | Salariés et tiers cités dans les documents |
| Catégories de données | Identité, coordonnées professionnelles, faits rapportés |
| Destinataires | Utilisateurs autorisés ; fournisseur du modèle s'il est hébergé |
| Conservation | Documents : à définir. Traces de l'agent : 90 jours. Travaux : 30 jours |
| Mesures de sécurité | Rôles et jetons, journal des approbations, masquage, effacement tracé |
