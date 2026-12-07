"""FastAPI app: dashboard + JSON API + embedded mock ticketing system at /servicenow/ + run reports at /reports/."""

from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from mock_servicenow import create_app as create_mock
from password_expiry.bootstrap import build_job
from password_expiry.config import load_config
from password_expiry.settings import Settings
from synthetic_data import scenario_rows, write_csv, write_existing_tickets

from .core import ControlCenter

STATIC = Path(__file__).parent / "static"


def create_app(settings: Settings, *, mode: str = "demo", port: int = 8765, embedded_ticketing: bool = True,
               demo_start: date | None = None, tick_seconds: float = 4.0, reset_on_start: bool = True,
               random_accounts: int = 0, auto_iam: bool = False) -> FastAPI:
    config = load_config(settings.config_path)
    data_dir = Path("data")
    reset_rows = None
    seed = data_dir / "mock_existing_tickets.json"
    if mode == "demo":
        # The demo never touches the live export, ticket log or reports.
        data_dir = data_dir / "demo"
        out_dir = Path("outputs") / "demo"
        config = config.model_copy(deep=True)
        config.source.path = data_dir / "accounts.csv"
        config.output.reports_dir = out_dir / "reports"
        config.notifications.mailbox_dir = out_dir / "mailbox"
        settings = settings.model_copy(update={
            "database_url": f"sqlite:///{(data_dir / 'password_expiry.db').as_posix()}", "accounts_file": None})
        reset_rows = scenario_rows()
        if random_accounts:
            from synthetic_data import random_accounts as make_random

            reset_rows += make_random(random_accounts, demo_start or config.run.run_date or date.today())
        if not config.source.path.exists():
            write_csv(config.source.path, reset_rows)
        seed = data_dir / "mock_existing_tickets.json"
    elif not Path(config.source.path).exists():
        write_csv(config.source.path, scenario_rows())  # first live start: synthetic export
    if not seed.exists():
        write_existing_tickets(seed)

    mock = None
    if embedded_ticketing:
        t = config.ticketing
        mock = create_mock(data_dir / "mock_servicenow.json", settings.itsm_username or t.username,
                           (settings.itsm_password.get_secret_value() if settings.itsm_password
                            else t.password.get_secret_value()), seed)
        settings = settings.model_copy(update={"itsm_base_url": f"http://127.0.0.1:{port}/servicenow"})

    job = build_job(settings, config=config)
    center = ControlCenter(job, settings, mode=mode, demo_start=demo_start, tick_seconds=tick_seconds,
                           auto_iam=auto_iam, mock_store=mock.state.store if mock else None, reset_rows=reset_rows)
    reports_dir = Path(config.output.reports_dir)
    reports_dir.mkdir(parents=True, exist_ok=True)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        center.start()
        if mode == "demo" and reset_on_start:
            center.reset_demo(demo_start)
        yield
        center.shutdown()

    app = FastAPI(title="Service Account Password Expiry - Control Center", lifespan=lifespan)
    app.state.center = center
    if mock is not None:
        app.mount("/servicenow", mock)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    app.mount("/reports", StaticFiles(directory=reports_dir), name="reports")

    def guard(fn, *args):
        try:
            fn(*args)
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return center.state()

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @app.get("/servicenow", include_in_schema=False)
    def ticketing_slash() -> RedirectResponse:
        return RedirectResponse("/servicenow/")

    @app.get("/api/state")
    def state() -> dict:
        return center.state()

    @app.post("/api/run-now")
    def run_now() -> dict:
        return guard(center.run_now, "manual")

    @app.post("/api/demo/step")
    def step() -> dict:
        return guard(center.tick)

    @app.post("/api/demo/play")
    def play() -> dict:
        return guard(center.play)

    @app.post("/api/demo/pause")
    def pause() -> dict:
        return guard(center.pause)

    @app.post("/api/demo/speed")
    def speed(seconds: float) -> dict:
        return guard(center.set_speed, seconds)

    @app.post("/api/demo/reset")
    def reset() -> dict:
        return guard(center.reset_demo, None)

    return app
