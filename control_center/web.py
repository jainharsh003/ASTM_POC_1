"""FastAPI app: dashboard + JSON API + embedded ServiceNow stand-in at /servicenow/."""

from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from mock_servicenow import create_app as create_mock_servicenow
from password_expiry.settings import Settings

from .core import ControlCenter

STATIC = Path(__file__).parent / "static"


def create_app(
    settings: Settings,
    *,
    mode: str = "demo",
    port: int = 8765,
    embedded_servicenow: bool = True,
    demo_start: date | None = None,
    tick_seconds: float = 4.0,
    reset_on_start: bool = True,
) -> FastAPI:
    data_dir = Path("data")
    if mode == "demo":
        # Demo never touches the real list or ticket log.
        data_dir = data_dir / "demo"
        settings = settings.model_copy(update={
            "accounts_file": data_dir / "account_maintenance.xlsx",
            "database_url": f"sqlite:///{(data_dir / 'password_expiry.db').as_posix()}",
        })
    mock = None
    if embedded_servicenow:
        mock = create_mock_servicenow(data_dir / "mock_servicenow.json",
                                      settings.snow_username, settings.snow_password.get_secret_value())
        settings = settings.model_copy(update={"snow_base_url": f"http://127.0.0.1:{port}/servicenow"})

    center = ControlCenter(settings, mode=mode, demo_start=demo_start, tick_seconds=tick_seconds,
                           mock_store=mock.state.store if mock else None)

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        center.start()
        if mode == "demo" and reset_on_start:
            center.reset_demo(demo_start)
        yield
        center.shutdown()

    app = FastAPI(title="Password Expiry Control Center", lifespan=lifespan)
    app.state.center = center
    if mock is not None:
        app.mount("/servicenow", mock)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    def guard(fn, *args):
        try:
            fn(*args)
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return center.state()

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html")

    @app.get("/servicenow", include_in_schema=False)
    def servicenow_slash() -> RedirectResponse:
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
