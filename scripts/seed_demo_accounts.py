"""Safe local demonstration account seeding script (never commits credentials to Git).

Usage (PowerShell):
  # Option A: Provide explicit local passwords via environment variables
  $env:ROUTEIQ_DEMO_ADMIN_PW = "<your-local-admin-password>"
  $env:ROUTEIQ_DEMO_EXEC_PW  = "<your-local-exec-password>"
  $env:ROUTEIQ_DEMO_OWNER_PW = "<your-local-owner-password>"
  $env:ROUTEIQ_DEMO_AGENT_PW = "<your-local-agent-password>"
  $env:ROUTEIQ_DEMO_GUEST_PW = "<your-local-guest-password>"
  .\.venv\Scripts\python.exe scripts\seed_demo_accounts.py

  # Option B: Generate ephemeral random local-only passwords at runtime
  .\.venv\Scripts\python.exe scripts\seed_demo_accounts.py --generate-local
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import secrets
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from routeiq.db import DEFAULT_DB_PATH  # noqa: E402
from routeiq.migrations import run_migrations  # noqa: E402

ENV_KEYS = (
    ("admin", "admin@routeiq.local", "ROUTEIQ_DEMO_ADMIN_PW"),
    ("executive", "executive@routeiq.local", "ROUTEIQ_DEMO_EXEC_PW"),
    ("hotel_owner", "owner@routeiq.local", "ROUTEIQ_DEMO_OWNER_PW"),
    ("travel_agent", "agent@routeiq.local", "ROUTEIQ_DEMO_AGENT_PW"),
    ("guest", "guest@routeiq.local", "ROUTEIQ_DEMO_GUEST_PW"),
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed local synthetic demo accounts into SQLite.")
    parser.add_argument("--db-path", type=Path, default=REPO_ROOT / DEFAULT_DB_PATH)
    parser.add_argument(
        "--generate-local",
        action="store_true",
        help="Generate ephemeral random local passwords if env vars are not set.",
    )
    args = parser.parse_args()

    generated: list[tuple[str, str, str]] = []
    for role, email, env_var in ENV_KEYS:
        val = os.environ.get(env_var, "").strip()
        if not val:
            if not args.generate_local:
                raise SystemExit(
                    f"Missing environment variable {env_var}. Set all ROUTEIQ_DEMO_*_PW vars or pass --generate-local."
                )
            val = f"Local-{secrets.token_urlsafe(10)}#1"
            os.environ[env_var] = val
            generated.append((role, email, val))

    res = run_migrations(
        args.db_path,
        seed_demo_accounts=True,
        include_india_extended=True,
        include_kaggle_curated=(args.db_path.resolve() == (REPO_ROOT / DEFAULT_DB_PATH).resolve()),
    )
    print(f"Database migrated ({res['table_count']} tables) and synthetic demo accounts seeded at {args.db_path}.")
    if generated:
        print("\nEphemeral local-only demo passwords (do NOT commit or share):")
        for role, email, pw in generated:
            print(f"  {role:14s} | {email:24s} | {pw}")


if __name__ == "__main__":
    main()
