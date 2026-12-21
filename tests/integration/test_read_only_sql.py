import sqlite3

import pytest

import dashboard_questions


pytestmark = pytest.mark.regression


@pytest.mark.parametrize(("sql", "error"), [
    ("SELECT withdrawn_at FROM customers", "no such column"),
    ('SELECT "withdrawn_at" FROM customers', "no such column"),
    ("SELECT COUNT(*) FROM withdrawn_customers", "no such table"),
])
def test_schema_is_validated_before_running_select(sqlite_db, monkeypatch, sql, error):
    statements = []

    class RecordingConnection(sqlite3.Connection):
        def execute(self, statement, parameters=()):
            statements.append(statement)
            return super().execute(statement, parameters)

    def recording_connection(path):
        return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, factory=RecordingConnection)

    monkeypatch.setattr(dashboard_questions, "open_read_only", recording_connection)
    with pytest.raises(sqlite3.OperationalError, match=error):
        dashboard_questions.execute_select(sql)
    assert statements == [f"EXPLAIN QUERY PLAN {sql}"]


def test_read_only_sql_accepts_normalized_select_with_comments_and_ctes(sqlite_db):
    assert dashboard_questions.execute_select("select 1;")[1] == [(1,)]
    columns, rows, truncated = dashboard_questions.execute_select(
        " ; -- 설명\n /* 주석 */  with sample as (select 'a;b' as value) "
        'select value as "문자열" from sample; ; -- 끝'
    )
    assert columns == ["문자열"]
    assert rows == [("a;b",)]
    assert not truncated


@pytest.mark.parametrize("sql", [
    "/* 주석 */ update customers set customer_name = '테스트'",
    "WITH sample AS (SELECT 1) DELETE FROM customers",
    "SELECT 1; DROP TABLE customers",
    "SELECT password_hash FROM employees",
    "PRAGMA query_only = OFF",
])
def test_read_only_sql_rejects_mutation_and_credential_reads(sqlite_db, sql):
    with pytest.raises((ValueError, sqlite3.DatabaseError)):
        dashboard_questions.execute_select(sql)
    with sqlite_db.connect() as connection:
        assert connection.exec_driver_sql("SELECT COUNT(*) FROM customers").scalar_one() == 0


def test_runtime_schema_covers_new_table_and_sales_fields(sqlite_db):
    with sqlite_db.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE extra_report (report_id INTEGER PRIMARY KEY, report_date TEXT)")
    tables = {table["table"]: {column["name"] for column in table["columns"]}
              for table in dashboard_questions.read_schema()}
    assert tables["extra_report"] == {"report_id", "report_date"}
    assert "created_at" in tables["customers"]
    assert {"ordered_at", "quantity", "unit_price_at_order"} <= tables["orders"]


@pytest.mark.parametrize(("count", "truncated"), [(199, False), (200, False), (201, True)])
def test_select_result_limit(sqlite_db, count, truncated):
    columns, rows, was_truncated = dashboard_questions.execute_select(
        f"WITH RECURSIVE numbers(n) AS (SELECT 1 UNION ALL "
        f"SELECT n + 1 FROM numbers WHERE n < {count}) SELECT n FROM numbers"
    )
    assert columns == ["n"]
    assert rows == [(number,) for number in range(1, min(count, 200) + 1)]
    assert was_truncated is truncated
