from __future__ import annotations

from datetime import date
from pathlib import Path

import duckdb
import pytest

from deid.catalog import ROOT, Catalog
from deid.keys import KeyRing
from deid.sample import build

TODAY = date(2026, 12, 1)


@pytest.fixture
def keys() -> KeyRing:
    return KeyRing({"v1": b"k" * 32, "v2": b"q" * 32}, "v2")


@pytest.fixture
def catalog() -> Catalog:
    return Catalog.load()


@pytest.fixture
def warehouse(tmp_path: Path):
    con = duckdb.connect(str(tmp_path / "wh.duckdb"))
    build(con, n=600, seed=3)
    yield con
    con.close()


@pytest.fixture
def studies() -> Path:
    return ROOT / "studies"
