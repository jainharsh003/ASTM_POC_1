"""Directory adapter: reads service accounts from a CSV or JSON export.

Expected fields (brief section 3.2): account_name, domain, ou, description, application, server,
owner_name, owner_email, password_last_set, password_never_expires, enabled.
An LDAP/AD adapter can replace this later by returning the same SourceRow records.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from ..models import SourceRow


class FileDirectorySource:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def fetch_rows(self) -> list[SourceRow]:
        if not self.path.is_file():
            raise FileNotFoundError(
                f"account source not found: {self.path.resolve()} (run: python scripts/generate_accounts.py)"
            )
        suffix = self.path.suffix.lower()
        if suffix == ".csv":
            with self.path.open(encoding="utf-8-sig", newline="") as handle:
                return [
                    SourceRow(row_id=str(i), values=dict(rec))
                    for i, rec in enumerate(csv.DictReader(handle), start=2)  # line numbers incl. header
                ]
        if suffix == ".json":
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data = data.get("accounts", [])
            return [SourceRow(row_id=str(i), values=dict(rec)) for i, rec in enumerate(data, start=1)]
        raise ValueError(f"unsupported source format: {self.path.suffix} (use .csv or .json)")
