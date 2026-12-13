import re
from datetime import datetime
from sqlite3 import SQLITE_CONSTRAINT_UNIQUE
from typing import Annotated
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Form, HTTPException, Path, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from pydantic import BaseModel
from sqlalchemy import func, insert, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from customer_queries import customer_is_visible, visible_customers
from models import Customer, Employee, HiddenCustomer, Order, Product
from routers.auth import check_form_origin, current_employee, get_session, protected_page, render_page

router = APIRouter(prefix="/customers", tags=["고객"])
PAGE_SIZE = 20
REGION_MAX_LENGTH = 100
GRADES = ("신규", "일반", "VIP")
NOT_FOUND = "고객을 찾을 수 없습니다."
DUPLICATE_EMAIL = "이미 등록된 고객 이메일입니다."
APPROVAL_REQUIRED = "고객 관리 기능은 관리자 승인 후 이용할 수 있습니다."
CustomerId = Annotated[int, Path(ge=1, le=2**63 - 1)]


class CustomerAccessDenied(Exception):
    def __init__(self, response: Response):
        self.response = response


async def customer_access_denied(request: Request, error: CustomerAccessDenied) -> Response:
    return error.response


def require_customer_access(
    request: Request, employee: Employee | None = Depends(current_employee),
) -> Employee:
    if employee is None:
        raise CustomerAccessDenied(protected_page(request, employee, heading="고객 관리"))
    if not employee.customer_access_approved:
        if "application/json" in request.headers.get("accept", "").lower():
            raise HTTPException(403, APPROVAL_REQUIRED, headers={"Cache-Control": "no-store"})
        raise CustomerAccessDenied(render_page(
            request, "page.html", employee, heading="고객 관리",
            status_code=403, error=APPROVAL_REQUIRED,
        ))
    return employee


ApprovedEmployee = Annotated[Employee, Depends(require_customer_access)]


class CustomerForm(BaseModel):
    customer_name: str = ""
    email: str = ""
    phone: str = ""
    address: str = ""
    grade: str = "신규"


@router.get("", response_class=HTMLResponse)
def customers_page(
    request: Request,
    employee: ApprovedEmployee,
    session: Session = Depends(get_session),
    page: Annotated[int, Query(ge=1)] = 1,
    q: Annotated[str, Query(max_length=200)] = "",
    grade: Annotated[str, Query(max_length=20)] = "",
    region: Annotated[str, Query(max_length=REGION_MAX_LENGTH)] = "",
):
    q, grade, region = q.strip(), grade.strip(), region.strip()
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

    total = session.scalar(customers.with_only_columns(func.count(), maintain_column_froms=True))
    total_pages = (total + PAGE_SIZE - 1) // PAGE_SIZE
    page = min(page, max(1, total_pages))
    rows = session.scalars(
        customers.order_by(Customer.customer_id).limit(PAGE_SIZE).offset((page - 1) * PAGE_SIZE)
    ).all()
    return render_page(
        request, "customers.html", employee, customers=rows, total=total,
        page=page, total_pages=total_pages, q=q, grade=grade, region=region,
        grades=GRADES, regions=regions,
    )


def find_customer(session: Session, customer_id: int) -> Customer:
    customer = session.scalar(visible_customers().where(Customer.customer_id == customer_id))
    if customer is None:
        raise HTTPException(404, NOT_FOUND)
    return customer


def render_form(request, employee, fields, customer_id=None, *, error=None, status_code=200):
    return render_page(
        request, "customer_form.html", employee, fields=fields, customer_id=customer_id,
        grades=GRADES, error=error, status_code=status_code,
    )


def save_customer(request, employee, session, fields, customer_id=None):
    fields.customer_name = fields.customer_name.strip()
    fields.email = fields.email.strip().lower()
    if not fields.customer_name or fields.grade not in GRADES or (
        fields.email and not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", fields.email)
    ):
        return render_form(
            request, employee, fields, customer_id, status_code=400,
            error="고객 이름, 등급, 이메일 형식을 확인해 주세요.",
        )

    values = {
        "customer_name": fields.customer_name,
        "email": fields.email or None,
        "phone": fields.phone.strip() or None,
        "address": fields.address.strip() or None,
        "grade": fields.grade,
    }
    try:
        if fields.email:
            # SQLite 고유 제약은 정규화 이전 값에 적용되므로 검사와 저장을 직렬화한다.
            session.connection().exec_driver_sql("BEGIN IMMEDIATE")
            duplicates = select(Customer.customer_id).where(
                func.fold_search_text(Customer.email) == func.fold_search_text(fields.email)
            )
            if customer_id is not None:
                duplicates = duplicates.where(Customer.customer_id != customer_id)
            if session.scalar(duplicates.limit(1)) is not None:
                session.rollback()
                return render_form(
                    request, employee, fields, customer_id, status_code=409, error=DUPLICATE_EMAIL,
                )
        if customer_id is None:
            session.add(Customer(
                **values,
                created_at=datetime.now(ZoneInfo("Asia/Seoul")).strftime("%Y-%m-%d %H:%M:%S"),
            ))
            session.flush()
            total = session.scalar(
                visible_customers().with_only_columns(func.count(), maintain_column_froms=True)
            )
            location = request.url_for("customers_page").include_query_params(
                page=(total + PAGE_SIZE - 1) // PAGE_SIZE
            )
        else:
            result = session.execute(
                update(Customer)
                .where(Customer.customer_id == customer_id, customer_is_visible())
                .values(**values)
            )
            if result.rowcount == 0:
                raise HTTPException(404, NOT_FOUND)
            location = request.url_for("customer_detail", customer_id=customer_id)
        session.commit()
    except IntegrityError as error:
        session.rollback()
        if getattr(error.orig, "sqlite_errorcode", None) != SQLITE_CONSTRAINT_UNIQUE:
            raise
        return render_form(
            request, employee, fields, customer_id, status_code=409, error=DUPLICATE_EMAIL,
        )

    return RedirectResponse(location, status_code=303)


@router.get("/new", response_class=HTMLResponse)
def new_customer(request: Request, employee: ApprovedEmployee):
    return render_form(request, employee, CustomerForm())


@router.post("/new", response_class=HTMLResponse, dependencies=[Depends(check_form_origin)])
def create_customer(
    request: Request,
    fields: Annotated[CustomerForm, Form()],
    employee: ApprovedEmployee,
    session: Session = Depends(get_session),
):
    return save_customer(request, employee, session, fields)


@router.get("/{customer_id}", response_class=HTMLResponse)
def customer_detail(
    customer_id: CustomerId,
    request: Request,
    employee: ApprovedEmployee,
    session: Session = Depends(get_session),
):
    customer = find_customer(session, customer_id)
    orders = session.execute(
        select(Order, Product.product_name)
        .join(Product, Product.product_id == Order.product_id)
        .where(Order.customer_id == customer_id)
        .order_by(Order.ordered_at.desc(), Order.order_id.desc())
    ).all()
    return render_page(request, "customer_detail.html", employee, customer=customer, orders=orders)


@router.get("/{customer_id}/edit", response_class=HTMLResponse)
def edit_customer(
    customer_id: CustomerId,
    request: Request,
    employee: ApprovedEmployee,
    session: Session = Depends(get_session),
):
    return render_form(request, employee, find_customer(session, customer_id), customer_id)


@router.post("/{customer_id}/edit", response_class=HTMLResponse, dependencies=[Depends(check_form_origin)])
def update_customer(
    customer_id: CustomerId,
    request: Request,
    fields: Annotated[CustomerForm, Form()],
    employee: ApprovedEmployee,
    session: Session = Depends(get_session),
):
    find_customer(session, customer_id)
    return save_customer(request, employee, session, fields, customer_id)


@router.post("/{customer_id}/hide", dependencies=[Depends(check_form_origin)])
def hide_customer(
    customer_id: CustomerId,
    request: Request,
    employee: ApprovedEmployee,
    session: Session = Depends(get_session),
):
    visible_id = visible_customers().where(Customer.customer_id == customer_id)
    session.execute(
        insert(HiddenCustomer).from_select(
            [HiddenCustomer.customer_id], visible_id.with_only_columns(Customer.customer_id)
        )
    )
    session.commit()
    return RedirectResponse(request.url_for("customers_page"), status_code=303)
