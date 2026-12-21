import pytest

from dashboard_questions import (
    DEFAULT_ALTERNATIVE,
    UNANSWERABLE,
    QuestionPlan,
    parse_model_response,
    redact_api_key,
)

VALID_SQL = '{"sql":"  SELECT 1  ","explanation":"  조회 결과입니다.  ","alternative":null}'


@pytest.mark.parametrize("response", [
    VALID_SQL,
    " \n\t" + VALID_SQL,
    "```json\n" + VALID_SQL + "\n```",
    "응답 {설명} " + VALID_SQL + " 끝",
    '{"ignored":true}\n' + VALID_SQL,
])
def test_parse_sql_from_model_response(response):
    assert parse_model_response(response) == QuestionPlan("SELECT 1", "조회 결과입니다.", None)


@pytest.mark.parametrize(("alternative", "expected"), [
    ('"  혹시 신규 고객 수를 물으셨나요?  "', "혹시 신규 고객 수를 물으셨나요?"),
    ('"  "', DEFAULT_ALTERNATIVE),
    ("null", DEFAULT_ALTERNATIVE),
    ("42", DEFAULT_ALTERNATIVE),
])
def test_parse_unavailable_question_with_alternative(alternative, expected):
    response = '{"sql":null,"explanation":"답변할 수 없습니다.","alternative":' + alternative + "}"
    assert parse_model_response(response) == QuestionPlan(None, UNANSWERABLE, expected)


@pytest.mark.parametrize("response", [
    None,
    "",
    '{"sql":',
    '{"explanation":"설명"}',
    '{"sql":"SELECT 1","explanation":" "}',
    '{"sql":42,"explanation":"설명"}',
    '{"sql":" ","explanation":"설명"}',
])
def test_reject_incomplete_model_response(response):
    with pytest.raises(ValueError, match="JSON 객체를 읽을 수 없습니다"):
        parse_model_response(response)


def test_invalid_model_response_logs_diagnostic_without_api_key(monkeypatch, caplog):
    monkeypatch.setenv("OPENAI_API_KEY", "test-only-key")
    with pytest.raises(ValueError):
        parse_model_response("잘못된 응답 test-only-key")
    assert "잘못된 응답 [API 키 가림]" in caplog.text
    assert "test-only-key" not in caplog.text


def test_redaction_preserves_message_when_key_is_unset(monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    assert redact_api_key("조회 오류") == "조회 오류"
