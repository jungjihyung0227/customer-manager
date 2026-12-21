import pytest

from customer_queries import customer_page_count
from database import customer_name_contains, customer_region, fold_search_text


@pytest.mark.parametrize(("value", "expected"), [
    (None, None),
    ("", ""),
    ("USER@EXAMPLE.TEST", "user@example.test"),
    ("Straße", "strasse"),
    ("CAFÉ", "café"),
    ("Cafe\u0301", "café"),
    ("이민수", "이민수"),
    ("A_%", "a_%"),
])
def test_fold_search_text(value, expected):
    assert fold_search_text(value) == expected


@pytest.mark.parametrize(("name", "query", "matches"), [
    ("이 민수", "이민수", True),
    ("이민수", "민수 이", True),
    ("민수 이", "이민수", True),
    ("이\t민수", "이 민수", True),
    ("김지영", "지영", True),
    ("Alice Smith", "ali", True),
    ("Alice Smith", "smith alice", True),
    ("Straße", "STRASSE", True),
    ("Café", "cafe\u0301", True),
    ("이민수", "김민수", False),
    ("이민수", "%", False),
    ("Alice Smith", "_", False),
    ("고객 %_ 테스트", "%_", True),
])
def test_customer_name_matches_partial_literal_search(name, query, matches):
    assert customer_name_contains(name, query) is matches


@pytest.mark.parametrize(("address", "expected"), [
    (None, None),
    ("", None),
    (" \t ", None),
    ("서울특별시 강남구", "서울특별시"),
    ("  제주특별자치도\t제주시", "제주특별자치도"),
    ("경기도", "경기도"),
    ("부산광역시\n해운대구", "부산광역시"),
])
def test_customer_region_uses_first_address_component(address, expected):
    assert customer_region(address) == expected


@pytest.mark.parametrize(("total", "pages"), [
    (0, 0),
    (1, 1),
    (19, 1),
    (20, 1),
    (21, 2),
    (39, 2),
    (40, 2),
    (41, 3),
    (9_999, 500),
    (10_000, 500),
    (10_001, 501),
])
def test_customer_page_count_at_page_boundaries(total, pages):
    assert customer_page_count(total) == pages
