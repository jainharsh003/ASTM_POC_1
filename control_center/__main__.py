"""Start everything with one command:

  python -m control_center                 demo mode: simulated clock, fresh sample data
  python -m control_center --mode live     real date, runs at startup and daily at PWEXP_SCHEDULE_HOUR

Then open http://127.0.0.1:8765/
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

parser = argparse.ArgumentParser(description="Password-expiry automation control center")
parser.add_argument("--mode", choices=["demo", "live"], default="demo")
parser.add_argument("--port", type=int, default=8765)
parser.add_argument("--speed", type=float, default=4.0, help="demo: seconds per simulated day")
parser.add_argument("--start-date", type=date.fromisoformat, help="demo: first simulated day (default today)")
parser.add_argument("--keep-data", action="store_true", help="demo: do not reset data on startup")
parser.add_argument("--external-servicenow", action="store_true",
                    help="use PWEXP_SNOW_BASE_URL instead of the built-in ServiceNow stand-in")
parser.add_argument("--no-browser", action="store_true")
args = parser.parse_args()

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)-7s %(name)s: %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("apscheduler").setLevel(logging.WARNING)

app = create_app(
    Settings(),
    mode=args.mode,
    port=args.port,
    embedded_servicenow=not args.external_servicenow,
    demo_start=args.start_date,
    tick_seconds=args.speed,
    reset_on_start=not args.keep_data,
)

url = f"http://127.0.0.1:{args.port}/"
print(f"Control center ({args.mode} mode): {url}")
if not args.no_browser:
    Timer(2.0, lambda: webbrowser.open(url)).start()
uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")
