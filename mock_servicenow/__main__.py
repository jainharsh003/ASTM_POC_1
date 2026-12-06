"""Run the mock: python -m mock_servicenow [--port 8765] [--data data/mock_servicenow.json]"""

import argparse
import os
import sys
from pathlib import Path

import uvicorn

from .app import create_app

# pythonw.exe (used when started by Task Scheduler without a console) has no stdout/stderr.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115

parser = argparse.ArgumentParser(description="Local mock ServiceNow")
parser.add_argument("--host", default="127.0.0.1")
parser.add_argument("--port", type=int, default=8765)
parser.add_argument("--data", default="data/mock_servicenow.json", help="JSON file that keeps tickets between restarts")
parser.add_argument("--username", default="admin")
parser.add_argument("--password", default="admin")
args = parser.parse_args()

app = create_app(Path(args.data), args.username, args.password)
print(f"Starting mock ServiceNow on http://{args.host}:{args.port}/  (credentials {args.username}/****)")
uvicorn.run(app, host=args.host, port=args.port, log_level="info")
