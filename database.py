"""실행: python database.py — 같은 디렉터리에 customer.db와 테이블을 생성한다."""

from argparse import ArgumentParser
from pathlib import Path

from sqlalchemy import create_engine, event, inspect, update
from sqlalchemy.engine import URL
from sqlalchemy.orm import sessionmaker

from models import Base, Employee

DB_PATH = Path(__file__).resolve().parent / "customer.db"
engine = create_engine(
    URL.create("sqlite", database=str(DB_PATH)),
    future=True,
)


@event.listens_for(engine, "connect")
def configure_sqlite_connection(dbapi_connection, connection_record):
    """SQLite 연결마다 외래 키 검사를 설정한다."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, future=True)
EMPLOYEE_COLUMN_TYPES = {
    "password_hash": "TEXT",
    "customer_access_approved": "BOOLEAN",
}


def init_db():
    """기존 데이터를 유지하며 누락된 테이블과 인증 칼럼을 추가한다."""
    with engine.connect() as connection:
        schema = inspect(connection)
        expected_tables = {table.name for table in Base.metadata.tables.values()}
        if expected_tables.issubset(schema.get_table_names()) and EMPLOYEE_COLUMN_TYPES.keys() <= {
            column["name"] for column in schema.get_columns("employees")
        }:
            return

    with engine.begin() as connection:
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        Base.metadata.create_all(bind=connection)
        columns = {column["name"] for column in inspect(connection).get_columns("employees")}
        for name, sql_type in EMPLOYEE_COLUMN_TYPES.items():
            if name not in columns:
                connection.exec_driver_sql(f"ALTER TABLE employees ADD COLUMN {name} {sql_type}")


def approve_customer_access(email: str) -> bool:
    with SessionLocal.begin() as session:
        result = session.execute(
            update(Employee)
            .where(Employee.email == email.strip().lower(), Employee.is_active == 1,
                   Employee.password_hash.is_not(None))
            .values(customer_access_approved=True)
        )
        return result.rowcount == 1


if __name__ == "__main__":
    parser = ArgumentParser()
    parser.add_argument("--approve-customer-access", metavar="EMAIL")
    args = parser.parse_args()
    init_db()
    if args.approve_customer_access is not None:
        if not approve_customer_access(args.approve_customer_access):
            raise SystemExit("가입을 완료한 활성 직원 계정을 찾을 수 없습니다.")
        print("고객 관리 접근을 승인했습니다.")
    else:
        print(f"DB 초기화 완료: {DB_PATH}")
        print(f"테이블: {', '.join(inspect(engine).get_table_names())}")
