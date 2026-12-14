# Deploying the free demo

The public demo, at [sentinel-75wy.onrender.com/ui](https://sentinel-75wy.onrender.com/ui/), runs on free tiers only. None of these services asks for a payment card.

| Part | Service | Free tier used |
|---|---|---|
| API and web interface | Render web service (Docker) | 512 MB RAM, 0.1 CPU; sleeps after 15 minutes without traffic |
| Postgres with pgvector | Neon | One project, 1 GB storage |
| Chat and embeddings | Gemini API (`gemini-3.5-flash-lite`, `gemini-embedding-001`) | Free tier, with per-minute and per-day quotas for each model |

Free-tier terms change. These figures were checked in December 2026.

## Why the demo uses Gemini embeddings

Locally, Sentinel embeds text with bge-m3 through Ollama. That model needs about 2 GB of memory, more than any free host without a card offers. Hugging Face Spaces used to provide 16 GB for free, but Docker Spaces now need a paid plan. The demo therefore uses `gemini-embedding-001`, truncated to the same 1,024 dimensions, so the database schema is unchanged.

With it, hybrid search reaches recall@8 of 1.0 on both packs (MRR 0.93 on it-ops, 0.92 on qhse); see [evals.md](evals.md#demo-embeddings). A database is tied to one embedding model: vectors from two models cannot be compared, so switching models means re-indexing the documents.

## Demo settings

[`render.yaml`](../render.yaml) sets:

- `SENTINEL_ENV=prod`, so access control is required;
- `SENTINEL_ANONYMOUS_ROLE=viewer`, so visitors can ask questions and browse, but cannot upload, start agent tasks, change alerts or approve actions;
- `SENTINEL_RATE_LIMIT_PER_MINUTE=10`, counted per client address (`FORWARDED_ALLOW_IPS` makes the server trust Render's proxy for `X-Forwarded-For`);
- the MCP HTTP endpoint is off.

All visitors share the free Gemini quota. Once it runs out, questions fail with a "rate limited" error until the quota resets.

## Steps

1. **Database.** Create a Neon project. Under *Connect*, turn off connection pooling and copy the connection string. Sentinel adapts the `sslmode` and `channel_binding` parameters for its drivers, so paste the string as it is.
2. **Sample data.** Load both packs into Neon from your machine, with the same embedding model the service will use:

   ```bash
   SENTINEL_DATABASE_URL='<neon string>' \
   SENTINEL_LLM_PROVIDER=gemini \
   SENTINEL_EMBEDDING_PROVIDER=gemini SENTINEL_EMBEDDING_MODEL=gemini-embedding-001 \
   uv run sh -c 'alembic upgrade head && python -m app.cli ingest-samples'
   ```

   The documents are loaded once, from here, and not at each start of the service: a second process would not fit in 512 MB.
3. **Service.** Sign in to Render with GitHub and give it access to the repository. Create a *Blueprint* from the repository; Render reads `render.yaml` and asks for the three secrets:
   - `SENTINEL_DATABASE_URL`: the Neon connection string;
   - `SENTINEL_GEMINI_API_KEY`: a Gemini API key;
   - `SENTINEL_API_TOKENS`: entries made with `uv run python -m app.cli new-token NAME ROLE`, for your own uploads, agent tasks and approvals.

Render then builds the image from the `Dockerfile`, runs the migrations and starts the service. Each push to `main` deploys again.

## Limits

- The service sleeps after 15 minutes without traffic, and the next visit waits about a minute for it to start.
- Each answer needs one embedding call and one chat call to Gemini, so answers take a few seconds.
- Neon refuses writes beyond its storage cap instead of billing for them.
