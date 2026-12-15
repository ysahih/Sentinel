"""``python -m integrations.n8n env|credentials|export``, used by the Makefile's n8n targets."""

import argparse
import json
import os
import sys
from pathlib import Path

from integrations.n8n.envfile import prepare, read_env
from integrations.n8n.workflow_files import export_archive, load_stubs, render_credentials

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m integrations.n8n")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("env", help="fill in the .env values the n8n profile needs")
    sub.add_parser("credentials", help="print the credential stubs with values from the env")
    sub.add_parser("export", help="read an n8n export tar on stdin into workflows/")
    args = parser.parse_args(argv)
    env_path = ROOT / ".env"
    if args.command == "env":
        for note in prepare(env_path, ROOT / ".env.example"):
            print(note, file=sys.stderr)
    elif args.command == "credentials":
        env = {**(read_env(env_path) if env_path.exists() else {}), **os.environ}
        stubs = load_stubs(HERE / "credentials.json")
        rendered = render_credentials(stubs, env)
        skipped = sorted({stub["name"] for stub in stubs} - {item["name"] for item in rendered})
        for name in skipped:
            print(f"skipped {name!r}: its variables are not set", file=sys.stderr)
        json.dump(rendered, sys.stdout)
    else:
        archive = sys.stdin.buffer.read()
        if not archive:
            print("n8n exported nothing: does it hold any workflow?", file=sys.stderr)
            return 1
        stubs = load_stubs(HERE / "credentials.json")
        for name in export_archive(archive, stubs, HERE / "workflows"):
            print(f"wrote workflows/{name}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
