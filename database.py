"""실행: python database.py — 같은 디렉터리에 customer.db와 테이블을 생성한다."""

from pathlib import Path

from sqlalchemy import create_engine, event, inspect
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker

from models import Base

DB_PATH = Path(__file__).resolve().parent / "customer.db"
engine = create_engine(
    URL.create("sqlite", database=str(DB_PATH)),
    future=True,
)


@event.listens_for(engine, "connect")
def enable_foreign_keys(dbapi_connection, connection_record):
    """SQLite는 연결마다 외래 키 검사를 활성화해야 한다."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, future=True)


def init_db():
    """기존 데이터를 유지하며 누락된 테이블과 인증 칼럼을 추가한다."""
    with engine.connect() as connection:
        schema = inspect(connection)
        expected_tables = {table.name for table in Base.metadata.tables.values()}
        if expected_tables.issubset(schema.get_table_names()) and any(
            column["name"] == "password_hash" for column in schema.get_columns("employees")
        ):
            return

    with engine.begin() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        Base.metadata.create_all(bind=connection)
        columns = inspect(connection).get_columns("employees")
        if not any(column["name"] == "password_hash" for column in columns):
            connection.exec_driver_sql("ALTER TABLE employees ADD COLUMN password_hash TEXT")


if __name__ == "__main__":
    init_db()
    print(f"DB 생성 완료: {DB_PATH}")
    print(f"테이블: {', '.join(inspect(engine).get_table_names())}")
