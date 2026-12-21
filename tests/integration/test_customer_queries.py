import pytest
from sqlalchemy import insert
from sqlalchemy.orm import Session

from customer_queries import list_customer_page
from models import Customer, HiddenCustomer


@pytest.mark.regression
@pytest.mark.parametrize(("query", "expected"), [
    ("%", [1, 3]),
    ("_", [2, 3]),
    ("%_", [3]),
    ("\\", [4]),
    ("USER", [1, 2, 3, 4, 5]),
    ("이민수", [5]),
    ("민수 이", [5]),
    ("없는 이름", []),
])
def test_search_uses_literal_characters_and_excludes_hidden_customers(sqlite_db, query, expected):
    with sqlite_db.begin() as connection:
        connection.execute(insert(Customer), [
            {"customer_id": customer_id, "customer_name": name, "email": email,
             "created_at": "2026-01-01 00:00:00"}
            for customer_id, name, email in [
                (1, "첫 고객", "user%a@example.test"),
                (2, "둘째 고객", "user_a@example.test"),
                (3, "셋째 고객", "user%_a@example.test"),
                (4, "넷째 고객", "user\\a@example.test"),
                (5, "이 민수", "usera@example.test"),
                (6, "숨김 %_ 고객", "hidden@example.test"),
            ]
        ])
        connection.execute(insert(HiddenCustomer), {"customer_id": 6})

    with Session(sqlite_db) as session:
        result = list_customer_page(session, page=1, q=query, grade="", region="")
        assert result.total == len(expected)
        assert [customer.customer_id for customer in result.customers] == expected
