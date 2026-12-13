from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response

from models import Employee
from routers.auth import current_employee, protected_page, render_page

router = APIRouter(prefix="/customers", tags=["고객"])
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
def customers_page(request: Request, employee: ApprovedEmployee):
    return protected_page(request, employee, heading="고객 관리")
