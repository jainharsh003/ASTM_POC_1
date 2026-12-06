"""Excel export of the SharePoint 'Account Maintenance' list: the local stand-in for SharePoint.

Reads rows, and after IAM resets a password writes back Last Reset, Expiration Date and
'Last reset: RITMxxxxxxx' in Description, as the team does by hand today.
In production the same two methods are implemented against Microsoft Graph.
"""

from __future__ import annotations

import re
import threading
from datetime import datetime, timedelta
from pathlib import Path

from openpyxl import load_workbook

from ..config import ColumnMap
from ..models import ResetRecord, SourceRow
from ..parsing import parse_policy_days
from ..ports import WriteBackError

_LAST_RESET_RE = re.compile(r"Last reset:\s*RITM\d+", re.IGNORECASE)


class ExcelAccountSource:
    def __init__(self, path: str | Path, sheet_name: str | None = None, columns: ColumnMap | None = None) -> None:
        self.path = Path(path)
        self.sheet_name = sheet_name
        self.columns = columns or ColumnMap()
        self._lock = threading.Lock()

    def _missing(self) -> FileNotFoundError:
        return FileNotFoundError(
            f"account list not found: {self.path.resolve()} (run: python scripts/generate_sample_data.py)"
        )

    def fetch_rows(self) -> list[SourceRow]:
        if not self.path.is_file():
            raise self._missing()
        with self._lock:
            workbook = load_workbook(self.path, read_only=True, data_only=True)
            try:
                sheet = workbook[self.sheet_name] if self.sheet_name else workbook.active
                rows = sheet.iter_rows(values_only=True)
                header = next(rows, None)
                if header is None:
                    return []
                columns = [str(h).strip() if h is not None else "" for h in header]
                result: list[SourceRow] = []
                for index, values in enumerate(rows, start=2):  # Excel row numbers
                    if values is None or all(v is None or str(v).strip() == "" for v in values):
                        continue
                    record = {col: val for col, val in zip(columns, values, strict=False) if col}
                    result.append(SourceRow(row_id=str(index), values=record))
                return result
            finally:
                workbook.close()

    def record_resets(self, resets: list[ResetRecord], policy_days_default: int = 90) -> list[str]:
        if not resets:
            return []
        if not self.path.is_file():
            raise self._missing()
        with self._lock:
            try:
                workbook = load_workbook(self.path)
            except PermissionError as exc:
                raise WriteBackError(f"cannot open {self.path.name}: {exc}") from exc
            sheet = workbook[self.sheet_name] if self.sheet_name else workbook.active
            header = {
                str(c.value).strip().casefold(): c.column for c in sheet[1] if c.value is not None
            }

            def col(name: str) -> int:
                try:
                    return header[name.strip().casefold()]
                except KeyError as exc:
                    raise WriteBackError(f"column '{name}' not found in {self.path.name}") from exc

            c = self.columns
            c_name, c_domain = col(c.account_name), col(c.domain)
            c_reset, c_exp, c_policy, c_desc = col(c.last_reset), col(c.expiration_date), col(c.policy), col(c.description)

            index = {
                (
                    str(sheet.cell(r, c_name).value or "").strip().casefold(),
                    str(sheet.cell(r, c_domain).value or "").strip().casefold(),
                ): r
                for r in range(2, sheet.max_row + 1)
            }
            not_found: list[str] = []
            for reset in resets:
                r = index.get((reset.account_name.casefold(), reset.domain.casefold()))
                if r is None:
                    not_found.append(reset.account_name)
                    continue
                days = parse_policy_days(sheet.cell(r, c_policy).value) or policy_days_default
                reset_dt = datetime.combine(reset.reset_on, datetime.min.time())
                sheet.cell(r, c_reset).value = reset_dt
                sheet.cell(r, c_exp).value = reset_dt + timedelta(days=days)
                sheet.cell(r, c_reset).number_format = sheet.cell(r, c_exp).number_format = "mm/dd/yyyy"
                desc = str(sheet.cell(r, c_desc).value or "")
                marker = f"Last reset: {reset.ritm_number}"
                if _LAST_RESET_RE.search(desc):
                    desc = _LAST_RESET_RE.sub(marker, desc, count=1)
                else:
                    desc = f"{desc} | {marker}" if desc else marker
                sheet.cell(r, c_desc).value = desc
            try:
                workbook.save(self.path)
            except PermissionError as exc:
                raise WriteBackError(
                    f"cannot save {self.path.name} (is it open in Excel?): {exc}"
                ) from exc
            finally:
                workbook.close()
            return not_found
