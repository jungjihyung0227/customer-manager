from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import Integer, Select, cast, func, select
from sqlalchemy.orm import Session

from customer_queries import count_customers, customer_is_visible, visible_customers
from database import begin_sqlite_read
from models import Customer, Order
from routers.auth import ApprovedEmployee, get_session, render_page

router = APIRouter(prefix="/dashboard", tags=["대시보드"])


def current_month():
    return datetime.now(ZoneInfo("Asia/Seoul")).date().replace(day=1).isoformat()


def visible_sales():
    return (
        select(Order.ordered_at, (Order.quantity * Order.unit_price_at_order).label("amount"))
        .join(Customer, Order.customer_id == Customer.customer_id)
        .where(customer_is_visible(), Order.status != "cancelled")
        .subquery()
    )


def monthly_revenue_query(month: str) -> Select:
    sales = visible_sales()
    months = select(func.date(month, "-11 months").label("start")).cte("months", recursive=True)
    months = months.union_all(select(func.date(months.c.start, "+1 month")).where(months.c.start < month))

    order_month = func.substr(sales.c.ordered_at, 1, 7)
    monthly_sales = (
        select(order_month.label("month"), func.sum(sales.c.amount).label("revenue"))
        .where(sales.c.ordered_at >= func.date(month, "-11 months"),
               sales.c.ordered_at < func.date(month, "+1 month"))
        .group_by(order_month)
        .subquery()
    )
    month_label = func.substr(months.c.start, 1, 7)
    return (
        select(month_label.label("month"), func.coalesce(monthly_sales.c.revenue, 0).label("revenue"))
        .select_from(months)
        .outerjoin(monthly_sales, monthly_sales.c.month == month_label)
        .order_by(months.c.start)
    )


@router.get("", response_class=HTMLResponse)
def dashboard_page(
    request: Request,
    employee: ApprovedEmployee,
    session: Session = Depends(get_session),
):
    begin_sqlite_read(session)
    sales = visible_sales()
    customer_count = count_customers(session, visible_customers())
    order_count, revenue, average_order = session.execute(
        select(
            func.count(sales.c.amount),
            func.coalesce(func.sum(sales.c.amount), 0),
            cast(func.round(func.coalesce(func.avg(sales.c.amount), 0)), Integer),
        )
    ).one()
    monthly_revenue = [
        dict(row) for row in session.execute(monthly_revenue_query(current_month())).mappings()
    ]
    return render_page(
        request, "dashboard.html", employee, customer_count=customer_count,
        order_count=order_count, revenue=revenue, average_order=average_order,
        monthly_revenue=monthly_revenue,
    )
