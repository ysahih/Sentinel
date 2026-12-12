---
title: Sentinel
sdk: docker
app_port: 7860
short_description: Grounded answers and approved agent actions over documents
pinned: false
---

# Sentinel demo

Sentinel answers questions from a set of documents with verified citations, extracts fields from new documents, raises alerts, and runs an agent whose write actions wait for human approval.

This demo loads two packs of synthetic documents: IT operations (runbooks, postmortems, SLO policies) and QHSE (procedures, incident reports, audits). Visitors can ask questions and browse documents, alerts and agent runs. Uploads, agent tasks and approvals need an access token.

Chat uses the free tier of Gemini, and embeddings run on CPU inside this Space, so answers take a few seconds and requests are rate-limited.

Source and documentation: see the project repository.
