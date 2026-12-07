"""Generate synthetic service-account data (made-up names, example.com / example.local only).

  python scripts/generate_accounts.py                       10 scenario accounts + data-quality rows -> data/accounts.csv
  python scripts/generate_accounts.py --no-data-quality     only the 10 scenario accounts (brief 3.3)
  python scripts/generate_accounts.py --random 300          scenarios + data-quality + 300 random accounts
  python scripts/generate_accounts.py --random 500 --only-random --out data/accounts_500.csv

Also writes data/mock_existing_tickets.json (IAM0001001 open, IAM0000950 closed) for the mock ticketing system.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from synthetic_data import RUN_DATE, random_accounts, scenario_rows, write_csv, write_existing_tickets  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default="data/accounts.csv")
    parser.add_argument("--random", type=int, default=0, metavar="N", help="add N random accounts (200-500 for volume)")
    parser.add_argument("--only-random", action="store_true", help="random accounts only, no scenario rows")
    parser.add_argument("--no-data-quality", action="store_true", help="leave out the data-quality rows")
    parser.add_argument("--run-date", type=date.fromisoformat, default=RUN_DATE,
                        help="random password dates are spread over the 100 days before this date")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--tickets", default="data/mock_existing_tickets.json")
    args = parser.parse_args()

    rows = [] if args.only_random else scenario_rows(data_quality=not args.no_data_quality)
    if args.random:
        rows += random_accounts(args.random, args.run_date, args.seed)
    path = write_csv(args.out, rows)
    tickets = write_existing_tickets(args.tickets)
    print(f"Wrote {len(rows)} accounts to {path}")
    print(f"Wrote mock existing tickets to {tickets}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
