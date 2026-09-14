# Automated Testing Suite & QA Architecture

This document provides a comprehensive overview of the testing methodology, directory layout, pytest fixtures, and test execution procedures across Subzone Market.

---

## 1. Test Suite Architecture

Subzone maintains an extensive test suite comprising **69 test modules and over 1,180 automated test cases** located in [tests/](file:///d:/subzone_market/tests/).

```mermaid
flowchart TD
    Pytest[pytest Test Runner] --> Conftest[tests/conftest.py - Fixtures & In-Memory DB]
    Conftest --> UnitTests[Unit Tests: Pricing, Margin, Currency]
    Conftest --> IntegrationTests[Integration Tests: Order State Machine, Webhooks]
    Conftest --> BotTests[Bot Tests: Command Dispatch, Menus, HTML Escaping]
    Conftest --> AdminTests[Admin Tests: RBAC, CSRF, Audit Logs]
    Conftest --> SupplierTests[Supplier Tests: InsightX, Reseller, Fallback]
```

---

## 2. Test Module Directory Map

| Functional Domain | Primary Test Files | Scope & Assertions |
| :--- | :--- | :--- |
| **Pricing & Margin Engine** | `test_pricing.py`<br>`test_checkout_profitability.py`<br>`test_pricing_settings.py` | Mathematical correctness of markups, exchange rate snapshots, fee additions, and fail-closed guards. |
| **Orders & Webhook Lifecycle** | `test_orders_and_webhooks.py`<br>`test_payment_cancellation.py`<br>`test_cancelled_order_late_webhook.py` | 12-state order state machine, idempotency of payment webhooks, late payment handling. |
| **Telegram Store Bot** | `test_telegram_commands.py`<br>`test_telegram_ui.py`<br>`test_telegram_html_safety.py`<br>`test_telegram_icons.py` | Command routing, menu button generation, HTML sanitization, custom emoji manifest resolution. |
| **Web Admin Auth & RBAC** | `test_admin_auth.py`<br>`test_admin_telegram_auth.py`<br>`test_admin_phase2a_biz_rules.py` | Double-Submit CSRF verification, 90s login ticket single-use burn, superadmin role checks. |
| **Wholesale Suppliers** | `test_insightx_provider.py`<br>`test_reseller_provider.py`<br>`test_preflight_supplier_balance.py` | Provider A/B adapters, error parsing, preflight balance checks, dynamic provider routing. |
| **Promotions & Raffles** | `test_promocodes.py`<br>`test_campaign_engine.py`<br>`test_giveaway_lifecycle_phase1f.py` | CSPRNG commit-reveal raffle engine, single-use promo code limits, giveaway ticket allocations. |
| **Support Bot Relay** | `test_support_relay.py` | Forum topic creation, bidirectional customer-agent message forwarding, ticket closure. |

---

## 3. Core Pytest Fixtures (`tests/conftest.py`)

- **`db_session`:** An isolated SQLite database session created in memory or via a temporary test database file. Automatically rolls back transactions after each test function.
- **`client`:** A FastAPI `TestClient` pre-configured with dependency overrides for `get_db` and `get_settings`.
- **`mock_settings`:** Factory fixture yielding mock `Settings` instances with custom operational rates or toggles.
- **`mock_supplier_api`:** Intercepts outbound HTTP requests to InsightX or Reseller APIs, returning deterministic JSON fixtures.
- **`rate_limiter_reset`:** Automatically invokes `RateLimiter.reset()` to prevent cross-test rate limit starvation.

---

## 4. Test Execution Runbooks

### 4.1 Run All Tests
```bash
pytest
```

### 4.2 Run Specific Domain Test Suite
```bash
# Test pricing engine
pytest tests/test_pricing.py tests/test_checkout_profitability.py -v

# Test admin authentication and CSRF guards
pytest tests/test_admin_auth.py tests/test_admin_telegram_auth.py -v

# Test campaign engine and raffle verifiability
pytest tests/test_campaign_engine.py -v
```

### 4.3 Run with Coverage Reporting
```bash
pytest --cov=app --cov-report=term-missing
```

---

## 5. Testing Best Practices & Invariants

1. **Zero Real Customer Data:** Never use real customer phone numbers, live Telegram user IDs, or production API keys in test fixtures. Use synthetic test generators.
2. **Deterministic Time:** Tests involving time-sensitive logic (login tickets, promo expiration) should mock `utc_now` or use explicit fixed delta intervals.
3. **No Unhandled Warnings:** Code changes must not produce uncaught `DeprecationWarning` or `ResourceWarning` during test execution.
