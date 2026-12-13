from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from customer_queries import visible_customers
from models import Customer, Employee
from routers.auth import current_employee, get_session, protected_page, render_page

router = APIRouter(prefix="/customers", tags=["고객"])
PAGE_SIZE = 20
REGION_MAX_LENGTH = 100
GRADES = ("신규", "일반", "VIP")
APPROVAL_REQUIRED = "고객 관리 기능은 관리자 승인 후 이용할 수 있습니다."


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
