"""고객 관리 실습 모델. 날짜는 YYYY-MM-DD HH:MM:SS 형식의 TEXT로 저장한다."""

from sqlalchemy import Boolean, CheckConstraint, Column, ForeignKey, Index, Integer, Text
from sqlalchemy.orm import declarative_base, relationship

Base = declarative_base()


class Customer(Base):
    __tablename__ = "customers"
    __table_args__ = (
        CheckConstraint("grade IN ('VIP', '일반', '신규')", name="ck_customer_grade"),
    )

    customer_id = Column(Integer, primary_key=True, comment="고객 식별자")
    customer_name = Column(Text, nullable=False, comment="고객명")
    email = Column(Text, unique=True, nullable=True, comment="고객 이메일")
    phone = Column(Text, nullable=True, comment="전화번호: 앞자리 0 보존")
    address = Column(Text, nullable=True, comment="주소")
    grade = Column(Text, nullable=False, server_default="신규", comment="고객 등급: VIP, 일반, 신규")
    created_at = Column(Text, nullable=False, comment="고객 등록 시각")

    orders = relationship("Order", back_populates="customer", passive_deletes="all")


class HiddenCustomer(Base):
    __tablename__ = "hidden_customers"

    customer_id = Column(Integer, ForeignKey("customers.customer_id"), primary_key=True)


class Product(Base):
    __tablename__ = "product"
    __table_args__ = (
        CheckConstraint("unit_price >= 0", name="ck_product_price"),
        CheckConstraint("stock_quantity >= 0", name="ck_product_stock"),
        CheckConstraint("is_active IN (0, 1)", name="ck_product_active"),
    )

    product_id = Column(Integer, primary_key=True, comment="상품 식별자")
    product_name = Column(Text, nullable=False, comment="상품명")
    category = Column(Text, nullable=False, comment="상품 분류")
    unit_price = Column(Integer, nullable=False, comment="현재 판매 단가: 원")
    stock_quantity = Column(Integer, nullable=False, server_default="0", comment="현재 재고 수량")
    is_active = Column(Integer, nullable=False, server_default="1", comment="판매 여부: 0 또는 1")
    created_at = Column(Text, nullable=False, comment="상품 등록 시각")

    orders = relationship("Order", back_populates="product", passive_deletes="all")


class Employee(Base):
    __tablename__ = "employees"
    __table_args__ = (
        CheckConstraint("is_active IN (0, 1)", name="ck_employee_active"),
    )

    employee_id = Column(Integer, primary_key=True, comment="직원 식별자")
    employee_name = Column(Text, nullable=False, comment="직원명")
    email = Column(Text, nullable=False, unique=True, comment="직원 이메일")
    department = Column(Text, nullable=False, comment="소속 부서")
    hired_at = Column(Text, nullable=False, comment="입사 시각")
    is_active = Column(Integer, nullable=False, server_default="1", comment="재직 여부: 0 또는 1")
    password_hash = Column(Text, nullable=True)
    customer_access_approved = Column(Boolean, nullable=True)

    orders = relationship("Order", back_populates="employee", passive_deletes="all")


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint("quantity >= 1", name="ck_order_quantity"),
        CheckConstraint("unit_price_at_order >= 0", name="ck_order_price"),
        CheckConstraint(
            "status IN ('pending', 'paid', 'shipped', 'completed', 'cancelled')",
            name="ck_order_status",
        ),
        Index("ix_orders_customer_ordered_at", "customer_id", "ordered_at"),
        Index("ix_orders_product_id", "product_id"),
        Index("ix_orders_employee_id", "employee_id"),
        Index("ix_orders_ordered_at", "ordered_at"),
    )

    order_id = Column(Integer, primary_key=True, comment="주문 식별자")
    customer_id = Column(Integer, ForeignKey("customers.customer_id", ondelete="RESTRICT"), nullable=False, comment="주문 고객")
    product_id = Column(Integer, ForeignKey("product.product_id", ondelete="RESTRICT"), nullable=False, comment="주문 상품")
    employee_id = Column(Integer, ForeignKey("employees.employee_id", ondelete="RESTRICT"), nullable=False, comment="담당 직원")
    quantity = Column(Integer, nullable=False, comment="주문 수량: 1 이상")
    unit_price_at_order = Column(Integer, nullable=False, comment="주문 당시 상품 단가: 원")
    status = Column(Text, nullable=False, comment="주문 상태")
    ordered_at = Column(Text, nullable=False, comment="주문 시각")

    customer = relationship("Customer", back_populates="orders")
    product = relationship("Product", back_populates="orders")
    employee = relationship("Employee", back_populates="orders")

    @property
    def total_amount(self):
        """중복 저장하지 않고 수량과 주문 당시 단가로 계산한 주문 금액."""
        return self.quantity * self.unit_price_at_order
