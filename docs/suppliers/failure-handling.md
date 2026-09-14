# Supplier Failure Handling & Error Recovery

## 1. Domain Exception Hierarchy (`app/providers/base.py`)

All supplier adapters inherit from `ProviderError` and classify errors into actionable failure modes:

```text
                        ProviderError (RuntimeError)
                                    │
       ┌────────────────────┬───────┴────────────┬────────────────────┐
       ▼                    ▼                    ▼                    ▼
ProviderNotConfigured  ProviderContractError  AuthenticationError  InsufficientBalanceError
                                                 (Bad API Key)     (Terminal/Review)
                                                                      │
                                                        ┌─────────────┴─────────────┐
                                                        ▼                           ▼
                                                 InvalidInputError          InvalidProductError
                                              (Customer Input Review)       (Catalog Outdated)
```

---

## 2. Failure Classification Matrix

| Exception Class | HTTP / Provider Trigger | Order State Transition | Operator Action Required | Automatic Retry? |
| :--- | :--- | :--- | :--- | :--- |
| `InsufficientBalanceError` | "Balance $X < required $Y" | `FULFILLMENT_REVIEW` | Top up supplier balance, then click "Retry Fulfillment" in Admin Dashboard. | **NO** (Terminal until topped up) |
| `InvalidInputError` | "Invalid email / account" | `FULFILLMENT_REVIEW` (`awaiting_input_correction = True`) | Customer is sent an interactive correction prompt via Telegram to update details. | **NO** (Awaits customer input) |
| `AuthenticationError` | HTTP 401 / 403 Invalid API Key | `FULFILLMENT_REVIEW` | Rotate / fix provider API key in `.env` and restart service. | **NO** (Configuration failure) |
| `InvalidProductError` | Product ID not found | `FULFILLMENT_REVIEW` | Run `/sync` or update provider product mapping in catalog. | **NO** |
| `httpx.TimeoutException` | Network drop / API slow | Remains in `FULFILLMENT_PROCESSING` | None; periodic worker automatically re-checks status on next iteration. | **YES** (Exponential backoff) |

---

## 3. The `FULFILLMENT_REVIEW` State

Orders that fail due to non-retryable provider conditions transition to `OrderStatus.FULFILLMENT_REVIEW`:
1. **Safety**: Prevents automated loops from burning supplier balances or hammering rate-limited APIs.
2. **Customer Visibility**: The customer sees `Under Review` with an informative message rather than a confusing failure.
3. **Operator Resolution**:
   - For balance issues: Admin tops up funds and hits `/orders/{id}/retry`.
   - For input issues: Customer resubmits valid email/details via `/orders` &rarr; `correction_prompt:{id}`, transitioning the order back to `FULFILLMENT_PENDING`.
   - If unresolvable: Admin can execute a controlled state transition to `REFUND_PENDING` or `CANCELLED` with a mandatory audit reason.
