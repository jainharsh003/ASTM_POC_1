from __future__ import annotations

import pytest

from password_expiry.config import load_config
from synthetic_data import scenario_rows, write_csv
from synthetic_data.harness import DEFAULT_CONFIG, build_harness


@pytest.fixture
def config():
    return load_config(DEFAULT_CONFIG)


@pytest.fixture
def make_harness(tmp_path):
    def factory(rows=None, name="h"):
        folder = tmp_path / name
        folder.mkdir()
        accounts = write_csv(folder / "accounts.csv", scenario_rows() if rows is None else rows)
        return build_harness(folder, accounts)

    return factory
