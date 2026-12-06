"""Create data/account_maintenance.xlsx: a stand-in for the SharePoint 'Account Maintenance' list.

Dates are relative to --demo-date (default 2026-11-24) so the demo is repeatable:

  python scripts/generate_sample_data.py
  python -m password_expiry preview --as-of 2026-11-24

Scenarios covered (account names are fictional; owners match the sample ticket):
  10 KANA accounts expiring demo+5      -> ONE ticket, weekday 4-6 AM timing note
   2 SSIS accounts expiring demo+5      -> separate ticket (same date, different application)
   1 SSIS account expiring demo+12      -> not due yet
   1 reporting account expiring demo+2  -> catch-up ticket (missed the 5-day mark)
   2 SQL_SVR accounts, other team       -> never ticketed
   1 disabled account                   -> skipped (inactive)
   1 KANA account expiring demo+40      -> not due yet
   1 row with no dates                  -> reported as a data problem, not a crash
"""

from __future__ import annotations

import argparse
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from control_center.sample_data import write_workbook  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument(
        "--demo-date",
        type=lambda v: date.today() if v == "today" else date.fromisoformat(v),
        default=date(2026, 11, 24),
        help="YYYY-MM-DD or 'today'",
    )
    parser.add_argument("--story", action="store_true", help="lay the data out as the control-center demo story")
    parser.add_argument("--out", type=Path, default=Path("data/account_maintenance.xlsx"))
    args = parser.parse_args()
    write_workbook(args.out, args.demo_date, story=args.story)
    print(f"Wrote {args.out} (demo date {args.demo_date.isoformat()})")


if __name__ == "__main__":
    main()
