# Refunds & Financial Reconciliation

## 1. The Refund Lifecycle

Refunds occur when an order cannot be fulfilled, when a customer overpays, or when an administrative return is approved:

```mermaid
stateDiagram-v2
    [*] --> FULFILLED: Order Delivered
    [*] --> FAILED: Fulfillment Permanently Blocked
    [*] --> CANCELLED: Late Payment Arrived Post-Cancellation
    
    FULFILLED --> REFUND_PENDING: Admin Initiates Refund
    FAILED --> REFUND_PENDING: Paid Order Unfulfillable
    CANCELLED --> REFUND_PENDING: Merchant Approves Return of Funds
    
    REFUND_PENDING --> REFUNDED: Funds Transferred & Recorded
    REFUND_PENDING --> FAILED: Gateway Reversal Failed
    
    REFUNDED --> [*]
```

---

## 2. Refund Transaction Ledger (`app/models.py:RefundTransaction`)

When an order transitions to `REFUNDED`, a ledger row is created in `refund_transactions`:

```python
class RefundTransaction(Base):
    __tablename__ = "refund_transactions"

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), nullable=False)
    payment_id: Mapped[int] = mapped_column(ForeignKey("payments.id"), nullable=False)
    amount: Mapped[Decimal] = mapped_column(money, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)  # COMPLETED | FAILED
    gateway_refund_id: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
```

---

## 3. Financial Reporting Impact

In financial aggregations (`app/admin/analytics.py` and `app/api.py:finance_summary`):
- **Gross Revenue**: Sum of customer amounts across `FULFILLED`, `REFUND_PENDING`, and `REFUNDED`.
- **Refunds Total**: `SUM(refund_transactions.amount)` where `status == "COMPLETED"`.
- **Net Revenue**: `gross_revenue - payment_fees - refunds`.
- **Estimated Net Profit**: `SUM(order.net_profit) - refunds`.
