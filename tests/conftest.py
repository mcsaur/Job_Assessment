"""Shared fixtures: build the pipeline once per test session into a temp DuckDB file."""
from __future__ import annotations

import dataclasses

import duckdb
import pandas as pd
import pytest

from app.config import get_settings
from app.pipeline import load, model


@pytest.fixture(scope="session")
def settings(tmp_path_factory):
    s = get_settings()
    return dataclasses.replace(s, db_path=tmp_path_factory.mktemp("db") / "test.duckdb")


@pytest.fixture(scope="session")
def raw(settings) -> pd.DataFrame:
    return load.load_raw(settings.data_path)


@pytest.fixture(scope="session")
def frames(settings):
    return model.build_frames(settings)


@pytest.fixture(scope="session")
def invoices(frames) -> pd.DataFrame:
    return frames[0]


@pytest.fixture(scope="session")
def audit(frames) -> pd.DataFrame:
    return frames[1]


@pytest.fixture(scope="session")
def con(settings, frames):
    model.write_db(frames[0], frames[1], settings.db_path)
    c = duckdb.connect(str(settings.db_path), read_only=True)
    yield c
    c.close()
