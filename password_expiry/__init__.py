"""Service account password expiry automation.

Runs daily, finds service accounts whose passwords expire within the threshold (14 days),
and raises one correctly filled password-reset ticket per account to the IAM queue, with a
correlation-ID duplicate check, owner notification, run log and summary report.

Host-project entry point:
    from password_expiry import build_job, resolve_run_date
    job = build_job()
    report = job.run(resolve_run_date(job.config))
"""

from .bootstrap import build_job, resolve_run_date
from .job import PasswordExpiryJob
from .models import Outcome, RunReport

__all__ = ["Outcome", "PasswordExpiryJob", "RunReport", "build_job", "resolve_run_date"]
__version__ = "0.2.0"
