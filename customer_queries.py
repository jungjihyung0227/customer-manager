from sqlalchemy import select

from models import Customer, HiddenCustomer


def customer_is_visible():
    hidden = select(HiddenCustomer.customer_id).where(
        HiddenCustomer.customer_id == Customer.customer_id
    )
    return ~hidden.exists()


def visible_customers():
    """숨김 고객을 제외한 고객 조회를 반환한다."""
    return select(Customer).where(customer_is_visible())
