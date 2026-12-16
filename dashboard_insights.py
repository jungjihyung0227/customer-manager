import json
import os
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from hmac import compare_digest

import jwt
from fastapi import Request
from openai import OpenAI
from pydantic import BaseModel

from dashboard_questions import MODEL
from routers.auth import COOKIE_NAME, TOKEN_ISSUER, jwt_secret

INSIGHT_ISSUER = "customer-manager-dashboard-insight"
INSIGHT_LIFETIME = timedelta(seconds=90)
ACTIONS = {
    "review_orders": "주문 내역과 집계 기간을 확인해 매출 흐름을 점검해 보세요.",
    "review_weekly": "최근 주문을 주 단위로 비교해 매출 변화의 원인을 살펴보세요.",
    "review_customers": "고객별 주문 금액을 비교해 매출이 특정 고객에 집중되는지 점검해 보세요.",
}


class InsightMetrics(BaseModel):
    customer_count: int
    order_count: int
    revenue: int
    average_order: int


def issue_insight_snapshot(request: Request, metrics: InsightMetrics) -> str | None:
    if not os.environ.get("OPENAI_API_KEY"):
        return None
    cookie = getattr(request.state, "renewed_token", None) or request.cookies.get(COOKIE_NAME)
    secret = jwt_secret(request)
    if not cookie or not secret:
        return None
    return jwt.encode(
        {
            "iss": INSIGHT_ISSUER,
            "exp": datetime.now(timezone.utc) + INSIGHT_LIFETIME,
            "session_hash": sha256(cookie.encode()).hexdigest(),
            "metrics": metrics.model_dump(),
        },
        secret,
        algorithm="HS256",
    )


def read_insight_snapshot(request: Request, snapshot: str) -> InsightMetrics:
    cookie = request.cookies.get(COOKIE_NAME)
    secret = jwt_secret(request)
    if not cookie or not secret:
        raise jwt.InvalidTokenError("로그인 세션이 없습니다.")
    jwt.decode(cookie, secret, algorithms=["HS256"], issuer=TOKEN_ISSUER, options={"require": ["exp"]})
    payload = jwt.decode(
        snapshot, secret, algorithms=["HS256"], issuer=INSIGHT_ISSUER,
        options={"require": ["exp", "session_hash", "metrics"]},
    )
    if not compare_digest(payload["session_hash"], sha256(cookie.encode()).hexdigest()):
        raise jwt.InvalidTokenError("대시보드 스냅샷의 세션이 일치하지 않습니다.")
    return InsightMetrics.model_validate(payload["metrics"])


def generate_insight(metrics: InsightMetrics) -> str:
    actions = json.dumps(ACTIONS, ensure_ascii=False)
    with OpenAI(timeout=6, max_retries=0) as client:
        completion = client.chat.completions.create(
            model=MODEL,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "이미 집계된 매출 지표를 바탕으로 아래 행동 제안에서 가장 적합한 하나를 고른다. "
                        "전주 대비와 상위 고객 비중은 제공되지 않는다. 추정하거나 수치를 만들어내지 않는다. "
                        "action 키에 제안의 ID만 넣은 JSON 객체 하나를 반환한다. "
                        f"허용된 제안: {actions}"
                    ),
                },
                {"role": "user", "content": metrics.model_dump_json()},
            ],
            response_format={"type": "json_object"},
            max_completion_tokens=128,
            reasoning_effort="none",
        )
    result = json.loads(completion.choices[0].message.content or "")
    action = result.get("action") if isinstance(result, dict) else None
    if not isinstance(action, str) or action not in ACTIONS or set(result) != {"action"}:
        raise ValueError("지원하는 행동 제안 ID가 아닙니다.")

    return (
        f"전체 매출은 {metrics.revenue:,}원이고 주문은 {metrics.order_count:,}건입니다. "
        "현재 집계에는 전주 대비 변화와 상위 고객의 매출 비중이 포함되어 있지 않습니다. "
        + ACTIONS[action]
    )
