from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import Select, func, or_, select
from sqlalchemy.orm import Session

from models import Customer, HiddenCustomer

PAGE_SIZE = 20
REGION_MAX_LENGTH = 100


@dataclass(frozen=True)
class CustomerPage:
    customers: Sequence[Customer]
    regions: Sequence[str]
    total: int
    page: int
    total_pages: int


def customer_is_visible():
    hidden = select(HiddenCustomer.customer_id).where(
        HiddenCustomer.customer_id == Customer.customer_id
    )
    return ~hidden.exists()


def visible_customers():
    """숨김 고객을 제외한 고객 조회를 반환한다."""
    return select(Customer).where(customer_is_visible())


def count_customers(session: Session, customers: Select) -> int:
    return session.execute(
        customers.with_only_columns(func.count(), maintain_column_froms=True)
    ).scalar_one()


def customer_page_count(total: int) -> int:
    return (total + PAGE_SIZE - 1) // PAGE_SIZE


def list_customer_page(
    session: Session, *, page: int, q: str, grade: str, region: str,
) -> CustomerPage:
    # SQLite의 기본 드라이버는 SELECT만으로 읽기 트랜잭션을 시작하지 않는다.
    connection = session.connection()
    if not connection.connection.driver_connection.in_transaction:
        connection.exec_driver_sql("BEGIN")

    customers = visible_customers()
    address_region = func.customer_region(Customer.address)
    regions = session.scalars(
        customers.with_only_columns(address_region)
        .where(func.length(address_region) <= REGION_MAX_LENGTH)
        .distinct()
        .order_by(address_region)
    ).all()

    if q:
        customers = customers.where(or_(
            func.customer_name_contains(Customer.customer_name, q) == 1,
            func.instr(func.fold_search_text(Customer.email), func.fold_search_text(q)) > 0,
        ))
    if grade:
        customers = customers.where(Customer.grade == grade)
    if region:
        customers = customers.where(address_region == region)

    total = count_customers(session, customers)
    total_pages = customer_page_count(total)
    page = min(page, max(1, total_pages))
    rows = session.scalars(
        customers.order_by(Customer.customer_id).limit(PAGE_SIZE).offset((page - 1) * PAGE_SIZE)
    ).all()
    return CustomerPage(rows, regions, total, page, total_pages)
