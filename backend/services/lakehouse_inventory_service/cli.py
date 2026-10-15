from __future__ import annotations

import argparse
import time

from .discovery import discover_receipts
from .store import LakehouseStore
from .worker import run_once
from shared.config.settings import settings


def main() -> None:
    parser = argparse.ArgumentParser(description="MaatiTrace Phase 2A inventory worker")
    parser.add_argument("command", choices=["reconcile", "validate", "run"])
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--interval", type=int, default=5)
    args = parser.parse_args()
    if args.command == "reconcile":
        print(discover_receipts(LakehouseStore(settings.inventory_storage_uri), args.limit))
        return
    if args.command == "validate":
        print(run_once() or {"status": "idle"})
        return
    while True:
        result = run_once()
        if result is None:
            time.sleep(max(1, args.interval))
        else:
            print(result, flush=True)


if __name__ == "__main__":
    main()
