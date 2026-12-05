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
    """없는 테이블과 인덱스를 생성한다. 기존 데이터는 유지한다."""
    Base.metadata.create_all(bind=engine)


if __name__ == "__main__":
    init_db()
    print(f"DB 생성 완료: {DB_PATH}")
    print(f"테이블: {', '.join(inspect(engine).get_table_names())}")
