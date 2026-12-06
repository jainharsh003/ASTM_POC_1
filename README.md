# ASTM_POC_1: Service-account password automation

Service accounts on the **Account Maintenance** list expire every 90 days. Today a person has to
notice the SharePoint alert, collect the affected accounts and raise a ServiceNow request to IAM by
hand. When that alert was missed, an account came within a day of expiring.

This project runs the whole cycle **unattended, end to end**:

```
 Account Maintenance list ──► filter: team's active accounts only ──► 5 days before expiry?
        ▲                                                                   │
        │                                                                   ▼
 list updated: Last Reset,                                  one ServiceNow request per group
 next expiry, "Last reset: RITM…"                           (catalog item, IAM group, due date,
        ▲                                                    fixed template, timing note)
        │                                                                   │
 automation sees RITM "Closed Complete" ◄── IAM resets the passwords ◄──────┘
```

Every action is recorded (run history, activity log) and the team is notified when a ticket
is raised, completed or fails.

## Start it: one command

```powershell
uv sync --all-extras          # first time only
uv run python -m control_center
```

A browser opens at **http://127.0.0.1:8765/**. One process starts everything:

| Part | What it does |
|---|---|
| **Scheduler** | Runs the automation cycle by itself, with no one at the keyboard |
| **Automation engine** | Sync IAM-completed tickets → update the list → raise due tickets → notify |
| **Dashboard** | Live view: accounts, tickets, activity, notifications, run history, rules in effect |
| **ServiceNow stand-in** | http://127.0.0.1:8765/servicenow/: receives the requests; "Close as IAM" button |

### Demo mode (default): for presenting

A simulated clock advances **one day per tick** (Fast 2s / Normal 4s / Slow 8s per day), so weeks
of operation play out in about a minute. Every start resets to a fresh sample list under `data/demo/`.
Real data is never touched.

Suggested walkthrough (about 3 minutes):

1. **Show the list and the rules.** 20 rows, 16 owned by the team, other teams' `SQL_SVR_*` accounts ignored.
2. **Press "Start automation".**
   - **Day 0:** `svc_batch_sched01` expires in 2 days and its alert was "missed". The automation raises a **catch-up** ticket immediately. This is the near-miss that started the project.
   - **~Day 2:** a simulated IAM engineer closes the ticket. The automation detects it and **updates the list by itself** (new Last Reset, next expiry in ~90 days).
   - **~Day 4/5:** the **10 KANA accounts** reach T−5 and go out as **one** ticket with the 4–6 AM weekday note, plus a separate SSIS ticket. When T−5 falls on a weekend, the ticket goes out the Friday before.
3. **Open ServiceNow** to show the real request: description, timing note, due date, previous RITM.
4. **Point at the KPIs:** *Expired accounts 0*, passwords reset, manual work avoided.
5. Optional: pause, raise a ticket, and press **Close as IAM** yourself in ServiceNow. The next tick picks it up.

Options: `--speed 2`, `--start-date 2026-11-23`, `--keep-data`, `--port 8800`, `--no-browser`.

### Live mode: real operation

```powershell
uv run python -m control_center --mode live
```

Live mode uses the real date. It runs a cycle **at startup**, to catch up after downtime, and then **every day** at
`PWEXP_SCHEDULE_HOUR:PWEXP_SCHEDULE_MINUTE` (default 07:00 America/New_York). It uses `data/account_maintenance.xlsx`
and `data/password_expiry.db`.

To run it **permanently in the background** (starts at logon, restarts if it stops, no console window):

```powershell
powershell -ExecutionPolicy Bypass -File scripts\automation\install_tasks.ps1 -StartNow
powershell -ExecutionPolicy Bypass -File scripts\automation\uninstall_tasks.ps1   # remove
```

## Business rules implemented

| Requirement | Implementation |
|---|---|
| Ticket ~5 days before expiry | `expiry − 5 days`; weekend → previous Friday; holidays configurable. Missed days are caught up and marked URGENT. |
| Only our team's accounts | The Owner must be a team member, **and** the account must not match an exclusion pattern (`SQL_SVR_*`) |
| Accounts expiring together → one ticket | Grouped by expiry date + application (10 KANA accounts → 1 RITM) |
| Different timing notes | Per application: the weekday 4–6 AM EST window (KANA) or "any time" |
| Fixed template | [ticket_description.j2](password_expiry/templates/ticket_description.j2): accounts (username + email), expiry date, timing note, previous RITM |
| Ticket fields | Catalog item *New, or Modify Domain Accounts* · group *Identity & Access Management* · Opened by Jinky Merenciano · Requested for Tiwari Ravikant · Location WAH · Client/LOB · **due date = expiry** |
| No duplicates | Ticket log per account + expiry date; restart-safe |
| Close the loop | Polls RITM state; *Closed Complete* → writes Last Reset / next expiry / `Last reset: RITM…` back to the list; closed without completion → "action needed" alert |
| Resilience | ServiceNow down → failure recorded, team notified, retried next run. List locked → write-back retried. Bad rows are reported, not crashed on. |

Configuration: [config/password_expiry.yaml](config/password_expiry.yaml) (team, exclusions, lead days, profiles,
timing notes, recipients) and `.env` (see [.env.example](.env.example)).

## Command line (also available)

```powershell
uv run python -m password_expiry preview --as-of 2026-11-24   # what would be raised
uv run python -m password_expiry run                          # one full cycle now
uv run python -m password_expiry history                      # ticket log
uv run pytest                                                 # 58 tests
```

## Project layout

```
password_expiry/        core package (this is what merges into the main project)
  rules.py              business rules: pure functions
  engine.py             closed-loop cycle: sync IAM → write back → raise → record → notify
  service.py            read → evaluate → de-duplicate → group → submit
  adapters/             Excel list (SharePoint stand-in, read + write-back), ServiceNow REST client
  store.py              ticket log, runs, events, notifications (tables pwexp_*)
  templating.py, templates/   ticket text
control_center/         scheduler + dashboard + demo clock (python -m control_center)
mock_servicenow/        ServiceNow stand-in (Service Catalog + Table API subset)
scripts/automation/     Windows Task Scheduler install/uninstall
tests/                  58 tests
```

## Going to production

| Step | Change |
|---|---|
| Real ServiceNow (free PDI first: developer.servicenow.com) | `--external-servicenow` plus `PWEXP_SNOW_BASE_URL`, credentials, `PWEXP_SNOW_CATALOG_ITEM_SYS_ID`; match `servicenow_variables` to the catalog item. Reference fields such as *Requested for* usually need sys_ids. |
| Real SharePoint list | Implement `fetch_rows` / `record_resets` with Microsoft Graph (`/sites/{site}/lists/{list}/items`), using an Azure app registration |
| Notifications | `PWEXP_NOTIFY_WEBHOOK_URL` (Teams), or an SMTP/Graph mail notifier |
| Merge into the main project | Call `AutomationEngine(build_service()).cycle(today)` from its scheduler; add the `pwexp_*` tables via Alembic |

## Open points to confirm

- Other App Support owners to add to `team.members`.
- Requested for on SSIS/general tickets (currently Tiwari Ravikant).
- The real email domain for account emails (currently `corp.example.com`).
- Due time on the expiry day (currently 00:00).
