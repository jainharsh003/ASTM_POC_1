"""Control center for the password-expiry automation: scheduler, closed loop, dashboard."""

from .core import ControlCenter
from .web import create_app

__all__ = ["ControlCenter", "create_app"]
