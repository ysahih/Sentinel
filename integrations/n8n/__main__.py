"""``python -m integrations.n8n env|credentials|export|check``, for the Makefile n8n targets."""

import argparse
import json
import os
import sys
from pathlib import Path

from integrations.n8n.checks import check_directory
from integrations.n8n.envfile import prepare, read_env
from integrations.n8n.workflow_files import (
    credential_ids,
    export_archive,
    load_stubs,
    render_credentials,
)

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m integrations.n8n")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("env", help="fill in the .env values the n8n profile needs")
    sub.add_parser(
        "credentials",
        help="read n8n's credential export on stdin; print the stubs to import, filled from env",
    )
    sub.add_parser("export", help="read an n8n export tar on stdin into workflows/")
    sub.add_parser("check", help="look for leaked secrets and broken rules in the n8n files")
    args = parser.parse_args(argv)
    env_path = ROOT / ".env"
    if args.command == "env":
        for note in prepare(env_path, ROOT / ".env.example"):
            print(note, file=sys.stderr)
    elif args.command == "credentials":
        env = {**(read_env(env_path) if env_path.exists() else {}), **os.environ}
        existing = credential_ids(sys.stdin.read())
        rendered, untouched = render_credentials(
            load_stubs(HERE / "credentials.json"), env, existing
        )
        for name in untouched:
            print(f"kept {name!r} as it is in n8n: its variables are not set", file=sys.stderr)
        json.dump(rendered, sys.stdout)
    elif args.command == "check":
        problems = check_directory(HERE)
        for problem in problems:
            print(problem, file=sys.stderr)
        if problems:
            return 1
        print("n8n files: no problem found", file=sys.stderr)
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
