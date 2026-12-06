from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from password_expiry.config import AppConfig, load_config
from password_expiry.models import Account, SourceRow

ROOT = Path(__file__).resolve().parents[1]
CONFIG_PATH = ROOT / "config" / "password_expiry.yaml"


@pytest.fixture
def config() -> AppConfig:
    return AppConfig.model_validate(
        {
            "ticket": {"opened_by": "Alex Rivera", "lead_days": 5},
            "team": {"name": "App Support", "members": ["Alex Rivera", "Priya Nair"]},
            "eligibility": {"active_statuses": ["Active"], "exclude_account_patterns": ["SQL_SVR_*"]},
            "email_domains": {"CORP": "corp.example.com"},
            "timing_notes": {"window": "Reset weekdays 4-6 AM EST.", "anytime": "Reset any time."},
            "profiles": [
                {
                    "key": "kana",
                    "match": {"account_patterns": ["svc_kana_*"], "description_keywords": ["KANA"]},
                    "short_description": "Password Reset for KANA L&E Service Accounts",
                    "timing": "window",
                    "requested_for": "Alex Rivera",
                    "client_lob": "KANA L&E",
                }
            ],
            "default_profile": {
                "key": "general",
                "short_description": "Password Reset for App Support Service Accounts",
                "timing": "anytime",
                "requested_for": "Alex Rivera",
            },
        }
    )


@pytest.fixture
def repo_config() -> AppConfig:
    return load_config(CONFIG_PATH)


def make_account(name: str = "svc_kana_le01", expiry: date = date(2026, 11, 29), **overrides) -> Account:
    data = {
        "row_id": "2",
        "account_name": name,
        "domain": "CORP",
        "status": "Active",
        "expiration_date": expiry,
        "owners": ["Alex Rivera"],
        "description": "",
    }
    data.update(overrides)
    return Account(**data)


def make_row(row_id: str, name: str, expiry: date | None, owners: str = "Alex Rivera", **extra) -> SourceRow:
    values = {
        "Account Name": name,
        "Domain": "CORP",
        "Status": extra.pop("status", "Active"),
        "Last Reset": None,
        "Password Policy Expiration": "90 days",
        "Expiration Date": expiry,
        "Owner": owners,
        "Description": extra.pop("description", ""),
    }
    values.update(extra)
    return SourceRow(row_id=row_id, values=values)
