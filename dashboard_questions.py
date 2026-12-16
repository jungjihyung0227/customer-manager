import json
import logging
import os
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from time import monotonic
from zoneinfo import ZoneInfo

from openai import OpenAI

from database import DB_PATH

MODEL = "gpt-5.4-mini"
RESULT_LIMIT = 200
SQL_LIMIT = 16_384
logger = logging.getLogger(__name__)
SQL_TRIVIA = re.compile(r"(?:\s|;|--[^\n]*(?:\n|$)|/\*.*?\*/)+", re.DOTALL)
SELECT_START = re.compile(r"(?:SELECT|WITH)\b", re.IGNORECASE)
HIDDEN_INSTEAD_OF_WITHDRAWAL = re.compile(
    r"탈퇴(?:한)?(?:\s*(?:고객|회원)(?:\s*수)?)?\s*"
    r"(?:말고|대신(?:에)?|(?:이|가)?\s*아니라)\s*숨김"
)
UNANSWERABLE = "이 데이터로는 답할 수 없습니다."
HIDDEN_CUSTOMER_ALTERNATIVE = "혹시 숨김 처리된 고객 수를 보여드릴까요?"
DEFAULT_ALTERNATIVE = "혹시 신규 고객 수나 주문일 기준 매출을 물으신 건가요?"


@dataclass(frozen=True)
class QuestionPlan:
    sql: str | None
    explanation: str
    alternative: str | None


def open_read_only(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=2)
    connection.execute("PRAGMA query_only = ON")
    return connection


def read_schema() -> list[dict]:
    with closing(open_read_only(DB_PATH)) as connection:
        connection.row_factory = sqlite3.Row
        names = connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
        ).fetchall()
        return [
            {
                "table": row["name"],
                "columns": [dict(column) for column in connection.execute(
                    'SELECT name, type, pk, hidden FROM pragma_table_xinfo(?) ORDER BY cid',
                    (row["name"],),
                )],
                "foreign_keys": [dict(key) for key in connection.execute(
                    'SELECT "from" AS source_column, "table" AS target_table, "to" AS target_column '
                    'FROM pragma_foreign_key_list(?) ORDER BY id, seq',
                    (row["name"],),
                )],
            }
            for row in names
        ]


def redact_api_key(value: str) -> str:
    key = os.environ.get("OPENAI_API_KEY")
    return value.replace(key, "[API 키 가림]") if key else value


def parse_model_response(raw: str | None) -> QuestionPlan:
    decoder = json.JSONDecoder()
    if raw:
        for opening in re.finditer(r"\{", raw):
            try:
                result, _ = decoder.raw_decode(raw, opening.start())
            except json.JSONDecodeError:
                continue
            sql = result.get("sql")
            explanation = result.get("explanation")
            alternative = result.get("alternative")
            if not isinstance(explanation, str) or not explanation.strip():
                continue
            if isinstance(sql, str) and sql.strip():
                return QuestionPlan(sql.strip(), explanation.strip(), None)
            if "sql" in result and sql is None:
                suggestion = alternative.strip() if isinstance(alternative, str) else ""
                return QuestionPlan(None, UNANSWERABLE, suggestion or DEFAULT_ALTERNATIVE)
    logger.error("OpenAI 원문 응답: %s", redact_api_key(raw) if raw else repr(raw))
    raise ValueError("OpenAI 응답에서 sql과 explanation을 담은 JSON 객체를 읽을 수 없습니다.")


def generate_sql(question: str) -> QuestionPlan:
    schema = read_schema()
    today = datetime.now(ZoneInfo("Asia/Seoul")).date().isoformat()
    system = f"""너는 이 앱의 SQLite 조회 SQL 작성기다.
한국 표준시 기준 오늘의 날짜는 {today}이다.
반드시 마크다운, 코드펜스, 백틱, 머리말 없이 순수 JSON 객체 하나만 반환한다.
속성은 sql, explanation, alternative를 사용한다.
답할 수 있으면 sql에 실행 가능한 SQLite SELECT 한 문장을, explanation에 조회 내용을 설명하는 한국어 한 문장을 넣고 alternative는 null로 둔다.
읽기 전용 WITH ... SELECT도 허용한다. 결과를 추측하거나 숫자를 미리 단정하지 않는다.
스키마에 없는 테이블이나 칼럼을 절대 만들지 않는다. 문자는 작은따옴표로, 필요한 식별자와 한국어 별칭은 큰따옴표로 감싼다.
개념을 데이터에서 직접 확인할 수 없으면 sql은 null, explanation은 "이 데이터로는 답할 수 없습니다."로 한다.
alternative에는 실제 스키마로 답할 수 있는 가장 가까운 질문을 "혹시 …?" 형식의 한국어 문장으로 넣는다.
탈퇴가 기록되지 않고 고객 숨김 테이블만 있으면, 탈퇴를 숨김으로 계산하지 말고 숨김 처리된 고객 수를 대안으로 제안한다.
대안은 제안만 하고 사용자가 확인하기 전에는 대안 SQL도 생성하지 않는다.
날짜는 스키마의 실제 등록 시각 또는 주문 시각 칼럼을 쓴다. 기간에는 시작일 포함, 다음 기간 시작일 미포함 범위를 사용한다.
매출은 주문 시점 단가와 수량의 곱을 합산하며, 취소 주문과 숨김 고객의 주문은 제외한다.
일반 고객 수에는 숨김 고객을 포함하지 않는다. 숨김 여부는 스키마의 숨김 고객 테이블을 사용한다.
숨김 고객 수를 명시적으로 물으면 숨김 기록에 있는 고객 수를 조회한다.
집계할 주문이 없으면 합계는 0을 반환한다. 비밀번호 해시 등 인증 비밀은 조회하지 않는다.
실제 SQLite 스키마(JSON)
{json.dumps(schema, ensure_ascii=False)}"""
    with OpenAI(timeout=35, max_retries=0) as client:
        response = client.chat.completions.create(
            model=MODEL,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": question}],
            response_format={"type": "json_object"},
        )
    plan = parse_model_response(response.choices[0].message.content)
    if "탈퇴" in question and not HIDDEN_INSTEAD_OF_WITHDRAWAL.search(question):
        customer_tables = [
            table for table in schema
            if "customer" in table["table"].lower()
            or any(key["target_table"].lower() == "customers" for key in table["foreign_keys"])
        ]
        has_withdrawal_data = any(
            any(term in name.lower() for term in ("withdraw", "unsubscribe", "탈퇴"))
            for table in customer_tables
            for name in (table["table"], *(column["name"] for column in table["columns"]))
        )
        if not has_withdrawal_data:
            has_hidden_customers = any(table["table"].lower() == "hidden_customers" for table in schema)
            alternative = HIDDEN_CUSTOMER_ALTERNATIVE if has_hidden_customers else DEFAULT_ALTERNATIVE
            return QuestionPlan(None, UNANSWERABLE, alternative)
    return plan


def authorize_select(action, table_or_function, column_or_function, database, trigger):
    if action in (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_RECURSIVE):
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_READ:
        if (column_or_function or "").lower() == "password_hash":
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    if action == sqlite3.SQLITE_FUNCTION and column_or_function not in {
        "load_extension", "readfile", "writefile", "fts3_tokenizer",
    }:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def execute_select(sql: str) -> tuple[list[str], list[tuple], bool]:
    if len(sql.encode("utf-8")) > SQL_LIMIT:
        raise ValueError("생성된 SQL이 길이 제한을 초과했습니다.")
    normalized = sql.lstrip("\ufeff")
    prefix = SQL_TRIVIA.match(normalized)
    if prefix:
        normalized = normalized[prefix.end():]
    if not SELECT_START.match(normalized):
        raise ValueError("읽기 전용 SELECT 문만 실행할 수 있습니다.")
    for delimiter in re.finditer(";", normalized):
        end = delimiter.end()
        if sqlite3.complete_statement(normalized[:end]):
            remaining = normalized[end:]
            if remaining and not SQL_TRIVIA.fullmatch(remaining):
                raise ValueError("SQL은 한 문장만 실행할 수 있습니다.")
            normalized = normalized[:end]
            break

    with closing(open_read_only(DB_PATH)) as connection:
        connection.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, False)
        connection.set_authorizer(authorize_select)
        connection.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1_000_000)
        deadline = monotonic() + 2
        connection.set_progress_handler(lambda: int(monotonic() >= deadline), 2000)
        # SQLite가 실제 스키마의 테이블·칼럼과 별칭을 해석한 후에만 SELECT를 실행한다.
        with closing(connection.execute("EXPLAIN QUERY PLAN " + normalized)):
            pass
        cursor = connection.execute(normalized)
        columns = [column[0] for column in cursor.description]
        rows = cursor.fetchmany(RESULT_LIMIT + 1)
    return columns, rows[:RESULT_LIMIT], len(rows) > RESULT_LIMIT
