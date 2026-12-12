# Deploying the free demo

The public demo runs on free tiers only. No service in this setup asks for a payment card.

| Part | Service | Free tier used |
|---|---|---|
| API, web interface, embeddings | Hugging Face Space (Docker, CPU basic) | 2 vCPU, 16 GB RAM; sleeps after 48 h without visits |
| Postgres with pgvector | Neon | One project, 1 GB storage (December 2026) |
| Chat model | Gemini API (`gemini-3.5-flash-lite`) | Free tier with per-minute and per-day request quotas |

One container runs everything except the database. [`deploy/huggingface/Dockerfile`](../deploy/huggingface/Dockerfile) builds the usual image and adds Ollama, serving only the bge-m3 embedding model on CPU. The model is downloaded at build time. At start, [`start.sh`](../deploy/huggingface/start.sh) runs the migrations, loads the sample documents of both packs in the background (unchanged files are skipped), and starts the API on port 7860.

## Demo settings

The image sets these defaults:

- `SENTINEL_ENV=prod`, so access control is required;
- `SENTINEL_ANONYMOUS_ROLE=viewer`, so visitors can ask questions and browse but cannot upload, start agent tasks, change alerts or approve actions;
- `SENTINEL_RATE_LIMIT_PER_MINUTE=10`, counted per client address;
- the MCP HTTP endpoint is off.

The free Gemini quota is shared by every visitor. When it runs out, questions fail with a "rate limited" error until the quota resets.

## Steps

1. **Database.** Create a Neon project and copy its connection string (`postgresql://…?sslmode=require&channel_binding=require`). Sentinel adapts the string for its drivers, so paste it as it is. The migrations create the `vector` extension.
2. **Space.** On Hugging Face, create a Space with the Docker SDK and the free CPU hardware. Under *Settings → Variables and secrets*, add these secrets:
   - `SENTINEL_DATABASE_URL`: the Neon connection string;
   - `SENTINEL_GEMINI_API_KEY`: a Gemini API key;
   - `SENTINEL_API_TOKENS`: optional, one or more entries made with `uv run python -m app.cli new-token NAME ROLE`, to use uploads, agent tasks and approvals yourself.
3. **Upload.** Create a Hugging Face access token with write access, then run:

   ```bash
   HF_TOKEN=hf_... deploy/huggingface/push.sh <user>/<space>
   ```

   The script sends the files of the current commit (never `.env` or local data), with the demo Dockerfile and the Space description in place of the repository's own. The Space then builds the image and starts it. The first start embeds the sample documents and extracts their fields with Gemini, which takes several minutes at 10 requests per minute.

## Updating

Commit, then run `push.sh` again. Files removed from the repository are removed from the Space too.

## Limits

- Free-tier limits change. Check them before relying on these numbers: Neon refuses writes past its storage cap rather than billing, and Hugging Face can limit how many free CPU Spaces run at once.
- The Space sleeps after two days without visits. The next visit waits for it to start again (about a minute, plus a check of the sample documents).
- CPU embeddings make each question take a few seconds longer than on a laptop with Ollama.
- A public Space shows its files. Uploading it publishes the source code, even while the GitHub repository is private.
