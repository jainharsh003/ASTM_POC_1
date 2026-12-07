# ASTM_POC_1: Service account password expiry automation

A daily job that finds service accounts whose passwords expire within **14 days** (expired ones included) and raises **exactly one** correctly filled password-reset ticket per account to the **IAM-Operations** queue. It also notifies the owner and writes a run log plus a CSV/HTML summary report.

Built to the brief *Service Account Password Expiry POC*. Everything runs locally on **synthetic data and mock systems**: made-up names, `example.com` / `example.local` only, dummy credentials. No real passwords are reset (out of scope).

```
directory export ─► validate ─► OU / disabled / never-expires ─► 90-day expiry, ≤14 days? ─► P1-P4
     ─► duplicate check (correlation ID <account>_<expiry> vs OPEN tickets) ─► create IAM ticket ─► email owner
     ─► run log + CSV/HTML report (every account listed, expired highlighted, no-owner flagged, warnings)
```

Design note: [docs/DESIGN.md](docs/DESIGN.md). Test evidence (actual vs expected, multiple runs, volume): [docs/TEST_EVIDENCE.md](docs/TEST_EVIDENCE.md).

## Setup (once)

Needs Python 3.12 and [uv](https://docs.astral.sh/uv/).

```powershell
uv sync --all-extras
uv run python scripts/generate_accounts.py      # data/accounts.csv (10 scenario accounts + 5 data-quality rows)
                                                # data/mock_existing_tickets.json (IAM0001001 open, IAM0000950 closed)
```

## Demo (for presenting)

```powershell
uv run python -m control_center
```

This opens **http://127.0.0.1:8765/**: a dashboard with a simulated clock starting at the brief's run date **2026-12-07**, the mock ticketing system at `/servicenow/`, and every run report at `/reports/`. Demo data lives in `data/demo/` and `outputs/demo/`, and is reset on each start.

Suggested walkthrough (you play the IAM engineer; nothing is resolved automatically):

1. **Run next day** (day 1, 2026-12-07). The section 3.3 results appear:
   - 5 tickets: P4 svc_crm_sync; P4 svc_monitoring with no owner, routed to `IAM-ServiceAccounts-Unassigned` and flagged; P3 svc_backup_agent; P2 svc_sql_reporting; P1 svc_ftp_transfer, expired and highlighted.
   - svc_hr_interface is skipped because IAM0001001 is open. The closed IAM0000950 does not block svc_backup_agent.
   - svc_old_portal (disabled) and svc_legacy_app (never expires) are listed with no ticket.
   - 5 data-quality warnings are logged and the run continues.
2. Click a **ticket number** (for example IAM0001006) to open it in the **IAM portal**. It shows every detail: the ticket fields, the service account (domain, application, server, OU, password last set, expiry, days left, owner), the full description and the activity history.
3. In the portal: **Start work**, then **Request password reset**. This is simulated: no password is generated or shown, and it updates `password_last_set` in the demo export. Then **Resolve ticket** with resolution notes.
4. Back on the dashboard, **Run next day**:
   - The reset account is now outside the window, so it gets no new ticket.
   - Tickets you haven't worked are skipped as duplicates.
   - A ticket resolved *without* a reset is raised again (closed tickets don't block).
5. Keep stepping days. svc_payroll_batch enters the window on 2026-12-13 and gets its P4 ticket.

Options: `--auto-iam` (IAM resets and resolves automatically, hands-free), `--speed 2` (seconds per simulated day), `--random 300` (add random accounts for volume), `--start-date`, `--keep-data`.

## Command line (the job itself)

Start the mock ticketing system in one terminal:

```powershell
uv run python -m mock_servicenow                 # IAM portal: http://127.0.0.1:8765/servicenow/
```

Then in another:

```powershell
uv run python -m password_expiry run                         # run date from config (2026-12-07)
uv run python -m password_expiry run --run-date 2026-12-10   # any date
uv run python -m password_expiry run --dry-run               # evaluate + report, create nothing
uv run python -m password_expiry simulate --days 7           # consecutive daily runs from the run date
uv run python -m password_expiry history                     # tickets created so far
uv run python -m password_expiry schedule --run-now          # daily scheduler in the foreground
```

Outputs:

- `outputs/logs/password_expiry.log`: the run log.
- `outputs/reports/run-<date>-<time>.csv|.html`: the summary report.
- `outputs/mailbox/<ticket>_<account>.eml`: owner notifications. Set `notifications.smtp_host` to send through MailHog/SMTP instead.

## Test data

```powershell
uv run python scripts/generate_accounts.py --no-data-quality      # only the 10 scenario accounts (brief 3.3)
uv run python scripts/generate_accounts.py --random 300           # + 300 random accounts (volume)
uv run python scripts/generate_accounts.py --random 500 --only-random --out data/accounts_500.csv
```

Data-quality cases included by default: missing date, invalid date format, duplicate `account_name`, invalid owner email, and an account outside the service-account OU.

## Tests and evidence

```powershell
uv run pytest                              # unit + scenario + volume tests
uv run python scripts/run_scenarios.py     # regenerates docs/TEST_EVIDENCE.md (33 checks)
```

## Configuration

`config/password_expiry.yaml` holds everything the brief lists:

- threshold (14) and max password age (90)
- priority bands and the service-account OU
- run date (`null` = today)
- ticketing endpoint, table, field names and dummy credentials
- assignment and default groups, category, short-description template and footer
- notification sender and mailbox

Environment overrides use the `PWEXP_` prefix (see `.env.example`). Real credentials only ever go there, never in the repo.

## Run unattended on Windows

```powershell
powershell -ExecutionPolicy Bypass -File scripts\automation\install_tasks.ps1    # starts at logon, live mode
powershell -ExecutionPolicy Bypass -File scripts\automation\uninstall_tasks.ps1
```

Live mode runs once at startup and then daily at `PWEXP_SCHEDULE_HOUR:PWEXP_SCHEDULE_MINUTE`. Set `run.run_date: null` so it uses the real date.

## Merging into the main project

The `password_expiry` package has no web dependency. The host project calls:

```python
from password_expiry import build_job, resolve_run_date

job = build_job()                         # or build_job(source=..., gateway=..., mailer=..., store=...)
report = job.run(resolve_run_date(job.config))
```

Bring `password_expiry/`, `config/password_expiry.yaml` and the `pwexp_*` tables (via a migration). `mock_servicenow/`, `synthetic_data/` and `control_center/` are POC/demo tooling.

## Layout

```
password_expiry/      job, rules, parsing, ticket template, adapters (CSV/JSON source, ServiceNow Table API), store, reports
mock_servicenow/      mock ticketing system (Table API subset, IAM numbers, seeded tickets)
synthetic_data/       scenario accounts + expected results, data-quality rows, random generator, test harness
control_center/       scheduler + dashboard (demo clock, simulated IAM)
scripts/              generate_accounts.py, run_scenarios.py, Windows task install
docs/                 DESIGN.md, TEST_EVIDENCE.md
tests/                pytest suite
```
