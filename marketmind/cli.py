from __future__ import annotations

import argparse
import json
import sys

from marketmind.config import Settings
from marketmind.db import DATA_SOURCE, Database
from marketmind.providers.base import ProviderError
from marketmind.services.ingestion import SyncService, build_provider


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="marketmind")
    commands = parser.add_subparsers(dest="command", required=True)

    commands.add_parser("init-db", help="Create the local SQLite schema.")
    commands.add_parser("status", help="Show data provider and database status.")
    sync = commands.add_parser("sync", help="Collect universe and financial data.")
    sync.add_argument("--exchange", help="Exchange code; defaults to configured first exchange.")
    sync.add_argument(
        "--scope",
        choices=("universe", "all"),
        default="all",
        help="'universe' refreshes listings only; 'all' also updates market data.",
    )
    sync.add_argument("--limit", type=int, help="Maximum companies to enrich this run.")

    args = parser.parse_args(argv)
    settings = Settings.from_env()
    database = Database(settings.database_path)
    database.initialize()

    if args.command == "init-db":
        print(f"SQLite database initialized at {settings.database_path}")
        return 0
    if args.command == "status":
        print(
            json.dumps(
                {
                    "database": str(settings.database_path),
                    "provider": DATA_SOURCE,
                    "provider_configured": settings.eodhd_api_token is not None,
                    "exchanges": list(settings.exchanges),
                    "daily_api_credit_usage": database.get_provider_usage(DATA_SOURCE),
                },
                indent=2,
            )
        )
        return 0
    if args.command == "sync":
        exchange = (args.exchange or settings.exchanges[0]).upper()
        if exchange not in settings.exchanges:
            parser.error("exchange must be listed in MARKETMIND_EXCHANGES")
        provider = build_provider(database, settings)
        service = SyncService(database, provider, settings)
        try:
            result = service.run_exchange(exchange, args.scope, args.limit)
        except ProviderError as exc:
            print(f"Sync could not start: {exc}", file=sys.stderr)
            return 2
        print(json.dumps(result, indent=2))
        return 0 if result["status"] == "completed" else 1
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
