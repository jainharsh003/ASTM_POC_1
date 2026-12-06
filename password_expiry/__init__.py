"""Service-account password-expiry automation.

Raises one ServiceNow IAM password-reset ticket per group of the team's accounts
about N days (default 5) before they expire.

Host-project entry point:
    from password_expiry import run_once
    report = run_once()                 # today, live
    report = run_once(as_of, dry_run=True)
"""

from .bootstrap import build_service, run_once
from .engine import AutomationEngine, CycleResult
from .models import RunReport
from .service import PasswordExpiryService
from .settings import Settings

__all__ = [
    "AutomationEngine",
    "CycleResult",
    "PasswordExpiryService",
    "RunReport",
    "Settings",
    "build_service",
    "run_once",
]
__version__ = "0.1.0"
