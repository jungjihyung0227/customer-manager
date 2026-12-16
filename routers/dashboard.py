import logging
import sqlite3
from datetime import datetime
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

import jwt
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from openai import OpenAIError
from pydantic import BaseModel, Field
from sqlalchemy import Integer, Select, cast, func, select
from sqlalchemy.orm import Session

from customer_queries import count_customers, customer_is_visible, visible_customers
from dashboard_insights import InsightMetrics, generate_insight, issue_insight_snapshot, read_insight_snapshot
from dashboard_questions import MODEL, execute_select, generate_sql, redact_api_key
from database import begin_sqlite_read
from models import Customer, Employee, Order
from report_exports import MAX_REPORT_ROWS, render_csv, render_pdf, render_xlsx
from routers.auth import ApprovedEmployee, check_form_origin, get_session, render_page

router = APIRouter(prefix="/dashboard", tags=["대시보드"])
logger = logging.getLogger(__name__)


class InsightRequest(BaseModel):
    snapshot: str = Field(max_length=4096)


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
    return render_dashboard(request, employee, session)


def render_dashboard(request: Request, employee: Employee, session: Session, *, status_code=200, **context):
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
    insight_snapshot = None
    if status_code == 200:
        insight_snapshot = issue_insight_snapshot(request, InsightMetrics(
            customer_count=customer_count, order_count=order_count,
            revenue=revenue, average_order=average_order,
        ))

    return render_page(
        request, "dashboard.html", employee, customer_count=customer_count,
        order_count=order_count, revenue=revenue, average_order=average_order,
        monthly_revenue=monthly_revenue, model=MODEL, insight_snapshot=insight_snapshot,
        status_code=status_code, **context,
    )


@router.post("/insight", dependencies=[Depends(check_form_origin)])
def dashboard_insight(request: Request, payload: InsightRequest) -> Response:
    headers = {"Cache-Control": "no-store"}
    try:
        metrics = read_insight_snapshot(request, payload.snapshot)
        summary = generate_insight(metrics)
    except (jwt.InvalidTokenError, OpenAIError, ValueError, IndexError) as error:
        logger.info("AI Insight 생략: %s", type(error).__name__)
        return Response(status_code=204, headers=headers)
    return JSONResponse({"summary": summary}, headers=headers)


@router.post("/ask", response_class=HTMLResponse, dependencies=[Depends(check_form_origin)])
def ask_dashboard(
    request: Request,
    employee: ApprovedEmployee,
    question: Annotated[str, Form(max_length=1000)] = "",
    session: Session = Depends(get_session),
):
    question = question.strip()
    if not question:
        return render_dashboard(
            request, employee, session, status_code=400, question_error="질문을 입력해 주세요.",
        )

    sql = None
    try:
        plan = generate_sql(question)
        sql = plan.sql
        if sql is None:
            return render_dashboard(
                request, employee, session, question=question,
                explanation=plan.explanation, question_alternative=plan.alternative,
            )
        columns, rows, truncated = execute_select(sql)
    except (OpenAIError, ValueError, sqlite3.Error, IndexError) as error:
        message = redact_api_key(f"{type(error).__name__}: {error}")
        logger.error("대시보드 질문 오류: %s", message)
        return render_dashboard(
            request, employee, session, status_code=502, question=question,
            generated_sql=sql, question_error=message,
        )

    return render_dashboard(
        request, employee, session, question=question, generated_sql=sql,
        explanation=plan.explanation, result_columns=columns, result_rows=rows, truncated=truncated,
    )


@router.get("/export/{file_format}", response_class=Response)
def export_monthly_revenue(
    file_format: Literal["csv", "xlsx", "pdf"],
    employee: ApprovedEmployee,
    session: Session = Depends(get_session),
):
    month = current_month()
    capped_rows = monthly_revenue_query(month).limit(MAX_REPORT_ROWS).subquery()
    result = session.execute(
        select(capped_rows.c.month, capped_rows.c.revenue, func.sum(capped_rows.c.revenue).over())
        .order_by(capped_rows.c.month)
    ).all()
    rows = [(row.month, row.revenue) for row in result]
    total = result[0][2] if result else 0

    if file_format == "csv":
        content, media_type = render_csv(rows), "text/csv; charset=utf-8"
    elif file_format == "xlsx":
        content = render_xlsx(rows, total)
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        content, media_type = render_pdf(rows, total), "application/pdf"

    filename = f"report_{month[:7]}.{file_format}"
    return Response(content, media_type=media_type, headers={
        "Content-Disposition": f'attachment; filename="{filename}"',
        "Cache-Control": "no-store",
    })
