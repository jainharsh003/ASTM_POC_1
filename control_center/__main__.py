"""Start everything with one command:

  python -m control_center                 demo: simulated clock from 2026-12-07, synthetic data, fresh each start
  python -m control_center --mode live     runs at startup and daily at PWEXP_SCHEDULE_HOUR (run date from config)

Then open http://127.0.0.1:8765/   (mock ticketing system: /servicenow/, run reports: /reports/)
"""

import argparse
import logging
import os
import sys
import webbrowser
from datetime import date
from threading import Timer

import uvicorn

from password_expiry.settings import Settings

from .web import create_app

if sys.stdout is None:  # started by pythonw / Task Scheduler
    sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115

parser = argparse.ArgumentParser(description="Service account password expiry: control center")
parser.add_argument("--mode", choices=["demo", "live"], default="demo")
parser.add_argument("--port", type=int, default=8765)
parser.add_argument("--speed", type=float, default=4.0, help="demo: seconds per simulated day")
parser.add_argument("--start-date", type=date.fromisoformat, help="demo: first simulated day (default: config run date)")
parser.add_argument("--random", type=int, default=0, metavar="N", help="demo: add N random accounts to the scenarios")
parser.add_argument("--auto-iam", action="store_true",
                    help="demo: IAM resets and resolves tickets automatically (default: you do it in the IAM portal)")
parser.add_argument("--keep-data", action="store_true", help="demo: do not reset data on startup")
parser.add_argument("--external-ticketing", action="store_true",
                    help="use PWEXP_ITSM_BASE_URL instead of the built-in mock ticketing system")
parser.add_argument("--no-browser", action="store_true")
args = parser.parse_args()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
for noisy in ("httpx", "apscheduler"):
    logging.getLogger(noisy).setLevel(logging.WARNING)

app = create_app(Settings(), mode=args.mode, port=args.port, embedded_ticketing=not args.external_ticketing,
                 demo_start=args.start_date, tick_seconds=args.speed, reset_on_start=not args.keep_data,
                 random_accounts=args.random, auto_iam=args.auto_iam)

url = f"http://127.0.0.1:{args.port}/"
print(f"Control center ({args.mode} mode): {url}")
if not args.no_browser:
    Timer(2.0, lambda: webbrowser.open(url)).start()
uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
