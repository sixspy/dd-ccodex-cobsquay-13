import os
from pathlib import Path

import pytest

TEST_DB = Path(__file__).resolve().parent / "_test_cobsquay.sqlite"


def _remove_db_files() -> None:
    for suffix in ("", "-wal", "-shm", ".log", ".log.quarantine", ".log.tmp"):
        path = Path(str(TEST_DB) + suffix) if suffix else TEST_DB
        if path.exists():
            path.unlink()


@pytest.fixture(autouse=True)
def _isolate_db(monkeypatch):
    _remove_db_files()
    monkeypatch.setenv("COBSQUAY_DB", str(TEST_DB))
    monkeypatch.setenv("COBSQUAY_SESSION_SECRET", "test-secret")
    from cobsquay import db, seed

    db.migrate()
    seed.run_seed(force=True)
    yield
    _remove_db_files()