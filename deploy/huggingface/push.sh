#!/bin/sh
# Upload the current commit to a Hugging Face Space, which then builds and runs the demo image.
#   HF_TOKEN=hf_... deploy/huggingface/push.sh <user>/<space>
# Only tracked files are sent (git archive), so .env and local data never leave the machine.
# Files deleted since the last upload are removed from the Space as well.
set -eu
space="${1:?usage: push.sh <user>/<space>}"
: "${HF_TOKEN:?set HF_TOKEN to a Hugging Face token with write access}"
root="$(git rev-parse --show-toplevel)"
stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
git -C "$root" archive HEAD | tar -x -C "$stage"
cp "$root/deploy/huggingface/Dockerfile" "$stage/Dockerfile"
cp "$root/deploy/huggingface/space-card.md" "$stage/README.md"
uvx --from huggingface_hub hf upload "$space" "$stage" . --repo-type space --delete "*" \
    --commit-message "deploy $(git -C "$root" rev-parse --short HEAD)"
