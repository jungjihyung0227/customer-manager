from pathlib import Path

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.engine import URL

import dashboard_questions
import database


@pytest.fixture
def sqlite_db(tmp_path, monkeypatch):
    engine = create_engine(URL.create("sqlite", database=str(tmp_path / "integration.db")))
    event.listen(engine, "connect", database.configure_sqlite_connection)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(dashboard_questions, "DB_PATH", Path(engine.url.database))
    try:
        database.init_db()
        yield engine
    finally:
        engine.dispose()
