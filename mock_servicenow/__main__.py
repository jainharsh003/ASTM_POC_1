"""Run the mock ticketing system standalone:

  python -m mock_servicenow [--port 8765]

Serves under /servicenow (same base_url as config/password_expiry.yaml): http://127.0.0.1:8765/servicenow/
"""

import argparse
import os
import sys
from datetime import date
from pathlib import Path

import uvicorn
from fastapi import FastAPI
from fastapi.responses import RedirectResponse

from .app import DEFAULT_SEED, create_app

if sys.stdout is None:  # pythonw.exe has no console
    sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115

parser = argparse.ArgumentParser(description="Local mock ticketing system (ServiceNow Table API)")
parser.add_argument("--host", default="127.0.0.1")
parser.add_argument("--port", type=int, default=8765)
parser.add_argument("--data", default="data/mock_servicenow.json", help="JSON file that keeps tickets between restarts")
parser.add_argument("--seed", default=str(DEFAULT_SEED), help="existing tickets loaded on first start / reset")
parser.add_argument("--username", default="poc_automation")
parser.add_argument("--password", default="poc-dummy-password")
parser.add_argument("--accounts", default="data/accounts.csv",
                    help="synthetic directory export updated when IAM requests a password reset in the portal")
parser.add_argument("--business-date", type=date.fromisoformat,
                    help="date used for resets and ticket dates (default: config run date, else today)")
args = parser.parse_args()


def business_date() -> date:
    if args.business_date:
        return args.business_date
    try:
        from password_expiry.config import load_config

        return load_config("config/password_expiry.yaml").run.run_date or date.today()
    except Exception:
        return date.today()


portal = create_app(Path(args.data), args.username, args.password, Path(args.seed))
store = portal.state.store
store.clock = business_date
try:
    from password_expiry.config import load_config

    _policy = load_config("config/password_expiry.yaml").policy
    store.max_age_days, store.threshold_days = _policy.max_password_age_days, _policy.threshold_days
except Exception:
    pass
if Path(args.accounts).is_file():
    from synthetic_data import set_password_last_set

    store.password_reset_handler = lambda account, day: set_password_last_set(args.accounts, account, day)

outer = FastAPI()
outer.mount("/servicenow", portal)


@outer.get("/", include_in_schema=False)
def root() -> RedirectResponse:
    return RedirectResponse("/servicenow/")


print(f"Mock IAM portal on http://{args.host}:{args.port}/servicenow/")
uvicorn.run(outer, host=args.host, port=args.port, log_level="info")
