import sqlite3
from contextlib import closing

from sqlalchemy import create_engine
from sqlalchemy.engine import URL

import database


def test_employee_column_migration_preserves_legacy_rows(tmp_path, monkeypatch):
    engine = create_engine(URL.create("sqlite", database=str(tmp_path / "legacy.db")))
    monkeypatch.setattr(database, "engine", engine)
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE employees (employee_id INTEGER PRIMARY KEY, employee_name TEXT NOT NULL)"
            )
            connection.exec_driver_sql("INSERT INTO employees VALUES (1, '기존 직원')")
        database.init_db()
        database.init_db()
        with engine.connect() as connection:
            row = connection.exec_driver_sql("SELECT * FROM employees").one()
            assert tuple(row) == (1, "기존 직원", None, None)
    finally:
        engine.dispose()


def test_initialized_database_can_start_while_another_connection_holds_write_lock(
    tmp_path, monkeypatch
):
    path = tmp_path / "locked.db"
    engine = create_engine(URL.create("sqlite", database=str(path)), connect_args={"timeout": 0})
    monkeypatch.setattr(database, "engine", engine)
    try:
        database.init_db()
        with closing(sqlite3.connect(path)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            database.init_db()
    finally:
        engine.dispose()
