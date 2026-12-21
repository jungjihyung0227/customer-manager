import pytest

from models import Order


@pytest.mark.parametrize(("quantity", "unit_price", "expected"), [
    (1, 0, 0),
    (1, 999, 999),
    (3, 2500, 7500),
    (100, 1_000_000, 100_000_000),
])
def test_order_amount_uses_price_at_time_of_order(quantity, unit_price, expected):
    order = Order(quantity=quantity, unit_price_at_order=unit_price)
    assert order.total_amount == expected
