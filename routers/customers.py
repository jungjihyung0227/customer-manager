from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from models import Employee
from routers.auth import current_employee, protected_page

router = APIRouter(prefix="/customers", tags=["고객"])


@router.get("", response_class=HTMLResponse)
def customers_page(request: Request, employee: Employee | None = Depends(current_employee)):
    return protected_page(request, employee, heading="고객 관리")
