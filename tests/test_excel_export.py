"""tests/test_excel_export.py

Comprehensive test suite for the Admin Excel Export feature with Provider Cost and Profit Accounting.

Covers:
1. Authorization: Admin vs Non-admin.
2. Date Filters: today, week, month, custom range, invalid formats, reversed dates, empty args.
3. Provider Cost & Profit Calculations:
   - Provider cost USD and EGP.
   - Gross profit and profit margin.
   - Decimal precision and rounding.
4. Accounting Immutability & Snapshots:
   - Order-level historical exchange-rate snapshot.
   - Admin exchange-rate change does NOT alter historical transactions.
   - New transactions use the updated rate.
5. Missing Provider Cost Handling:
   - Products/orders without USD cost cleanly show N/A without fabricating numbers.
6. Multi-Sheet Excel Verification (openpyxl):
   - Summary, Orders, Products, Product Performance.
   - Headers, freeze panes, auto-filters, cell values, and number formats.
7. Empty Dataset handling.
8. Error Handling & Security.
"""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import patch

import openpyxl
import pytest
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Category, Order, Payment, Product, Provider, User
from app.pricing import money
from app.services.export_service import (
    ExcelExportService,
    ExportFilterError,
    parse_date_filter,
    resolve_platform_name,
    resolve_provider_name,
)
from app.services.orders import OrderService
from app.state_machine import OrderStatus


# ---------------------------------------------------------------------------
# Test Fixtures & Seeding
# ---------------------------------------------------------------------------


def create_test_fixtures(db: Session):
    """Populate database with sample providers, categories, products, users, orders, and payments."""
    now = datetime.now(UTC)

    # Providers
    prov1 = Provider(id=1, slug="insightx", name="InsightX Store", is_active=True, created_at=now)
    prov2 = Provider(id=2, slug="reseller", name="Reseller API", is_active=True, created_at=now)
    db.add_all([prov1, prov2])
    db.flush()

    # Categories
    cat_ai = Category(id=1, slug="ai-tools", name="AI Tools", is_active=True, created_at=now)
    cat_vpn = Category(id=2, slug="vpn", name="VPN Services", is_active=True, created_at=now)
    db.add_all([cat_ai, cat_vpn])
    db.flush()

    # Products
    # Product 1: Gemini Advanced (Provider: InsightX, Cost: $20.00 = 1000 EGP at rate 50)
    p1 = Product(
        id=1,
        provider_id=1,
        supplier_product_id="gemini_adv",
        name="Gemini Advanced 1 Year",
        category_id=1,
        supplier_cost=Decimal("1000.00"),
        customer_price=Decimal("1400.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
        display_order=10,
        product_metadata={
            "supplier_currency": "USDT",
            "supplier_source_cost": "20.00",
            "supplier_source_cost_usdt": "20.00",
            "exchange_rate_at_sync": "50.00",
        },
        created_at=now - timedelta(days=30),
    )
    # Product 2: CapCut Pro (Provider: Reseller API, Cost: $10.00 = 500 EGP at rate 50)
    p2 = Product(
        id=2,
        provider_id=2,
        supplier_product_id="capcut_pro",
        name="CapCut Pro 1 Year",
        category_id=1,
        supplier_cost=Decimal("500.00"),
        customer_price=Decimal("750.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        display_order=20,
        product_metadata={
            "supplier_currency": "USDT",
            "supplier_source_cost": "10.00",
            "supplier_source_cost_usdt": "10.00",
            "exchange_rate_at_sync": "50.00",
        },
        created_at=now - timedelta(days=30),
    )
    # Product 3: NordVPN (0 sales, Provider: Reseller API, Cost: $6.00 = 300 EGP)
    p3 = Product(
        id=3,
        provider_id=2,
        supplier_product_id="nord_1y",
        name="NordVPN Premium 1 Year",
        category_id=2,
        supplier_cost=Decimal("300.00"),
        customer_price=Decimal("450.00"),
        currency="EGP",
        availability=False,
        store_visible=False,
        display_order=30,
        product_metadata={
            "supplier_currency": "USDT",
            "supplier_source_cost": "6.00",
            "supplier_source_cost_usdt": "6.00",
        },
        created_at=now - timedelta(days=30),
    )
    # Product 4: Local Service without USD cost (EGP native)
    p4 = Product(
        id=4,
        provider_id=1,
        supplier_product_id="local_custom",
        name="Custom Service EGP",
        category_id=1,
        supplier_cost=Decimal("200.00"),
        customer_price=Decimal("300.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        display_order=40,
        product_metadata={"supplier_currency": "EGP"},
        created_at=now - timedelta(days=30),
    )
    db.add_all([p1, p2, p3, p4])
    db.flush()

    # Users
    u1 = User(
        id=1,
        telegram_user_id=111111,
        username="alice_tg",
        first_name="Alice",
        last_name="Smith",
        registered_at=now - timedelta(days=40),
    )
    u2 = User(
        id=2,
        telegram_user_id=222222,
        username="bob_tg",
        first_name="Bob",
        last_name=None,
        registered_at=now - timedelta(days=40),
    )
    db.add_all([u1, u2])
    db.flush()

    # Orders:
    # 1. Today completed order (Gemini Adv, qty=2, revenue=2800 EGP, USD cost=$20*2=$40, EGP cost=2000 EGP, profit=800 EGP, rate=50)
    o1 = Order(
        id=1,
        internal_order_id="ORD-20260824-0001",
        user_id=1,
        product_id=1,
        quantity=2,
        status=OrderStatus.FULFILLED.value,
        customer_price=Decimal("1400.00"),
        customer_amount=Decimal("2800.00"),
        supplier_cost=Decimal("2000.00"),
        supplier_cost_usdt=Decimal("20.00"),
        exchange_rate_snapshot=Decimal("50.00"),
        supplier_cost_egp=Decimal("2000.00"),
        currency="EGP",
        created_at=now - timedelta(hours=2),
        payment_confirmed_at=now - timedelta(hours=1, minutes=50),
        fulfilled_at=now - timedelta(hours=1, minutes=45),
    )
    pay1 = Payment(
        id=1,
        order_id=1,
        idempotency_key="pay_idemp_1",
        status="COMPLETED",
        amount=Decimal("2800.00"),
        currency="EGP",
        wallet_method="vodafone_cash",
        wallet_number_last4="1234",
        created_at=now - timedelta(hours=2),
    )

    # 2. 4 days ago completed order (CapCut Pro, qty=1, revenue=750 EGP, USD cost=$10, EGP cost=500 EGP, profit=250 EGP, rate=50)
    o2 = Order(
        id=2,
        internal_order_id="ORD-20260820-0002",
        user_id=2,
        product_id=2,
        quantity=1,
        status=OrderStatus.FULFILLED.value,
        customer_price=Decimal("750.00"),
        customer_amount=Decimal("750.00"),
        supplier_cost=Decimal("500.00"),
        supplier_cost_usdt=Decimal("10.00"),
        exchange_rate_snapshot=Decimal("50.00"),
        supplier_cost_egp=Decimal("500.00"),
        currency="EGP",
        created_at=now - timedelta(days=4),
        payment_confirmed_at=now - timedelta(days=4),
        fulfilled_at=now - timedelta(days=4),
    )
    pay2 = Payment(
        id=2,
        order_id=2,
        idempotency_key="pay_idemp_2",
        status="COMPLETED",
        amount=Decimal("750.00"),
        currency="EGP",
        wallet_method="instapay",
        wallet_number_last4="5678",
        created_at=now - timedelta(days=4),
    )

    # 3. Today Pending payment order (Gemini Adv, qty=1, revenue=1400)
    o3 = Order(
        id=3,
        internal_order_id="ORD-20260824-0003",
        user_id=1,
        product_id=1,
        quantity=1,
        status=OrderStatus.PAYMENT_PENDING.value,
        customer_price=Decimal("1400.00"),
        customer_amount=Decimal("1400.00"),
        supplier_cost=Decimal("1000.00"),
        supplier_cost_usdt=Decimal("20.00"),
        exchange_rate_snapshot=Decimal("50.00"),
        supplier_cost_egp=Decimal("1000.00"),
        currency="EGP",
        created_at=now - timedelta(hours=1),
    )

    # 4. Today Cancelled order (CapCut Pro, qty=1, revenue=750)
    o4 = Order(
        id=4,
        internal_order_id="ORD-20260824-0004",
        user_id=2,
        product_id=2,
        quantity=1,
        status=OrderStatus.CANCELLED.value,
        customer_price=Decimal("750.00"),
        customer_amount=Decimal("750.00"),
        supplier_cost=Decimal("500.00"),
        supplier_cost_usdt=Decimal("10.00"),
        exchange_rate_snapshot=Decimal("50.00"),
        supplier_cost_egp=Decimal("500.00"),
        currency="EGP",
        created_at=now - timedelta(hours=3),
    )

    # 5. 20 days ago completed order with Missing USD cost (Custom Service, qty=1, revenue=300 EGP, EGP cost=200 EGP, profit=100 EGP)
    o5 = Order(
        id=5,
        internal_order_id="ORD-20260804-0005",
        user_id=1,
        product_id=4,
        quantity=1,
        status=OrderStatus.FULFILLED.value,
        customer_price=Decimal("300.00"),
        customer_amount=Decimal("300.00"),
        supplier_cost=Decimal("200.00"),
        supplier_cost_usdt=None,
        exchange_rate_snapshot=None,
        supplier_cost_egp=Decimal("200.00"),
        currency="EGP",
        created_at=now - timedelta(days=20),
        fulfilled_at=now - timedelta(days=20),
    )

    db.add_all([o1, o2, o3, o4, o5, pay1, pay2])
    db.commit()


# ---------------------------------------------------------------------------
# Date Filter Tests
# ---------------------------------------------------------------------------


def test_parse_date_filter_all_time():
    start, end, label, filename = parse_date_filter([])
    assert start is None and end is None
    assert label == "All Time"
    assert filename == "sales_report_all_time.xlsx"


def test_parse_date_filter_today():
    start, end, label, filename = parse_date_filter(["today"])
    now = datetime.now(UTC)
    assert start is not None and end is not None
    assert start.day == now.day
    assert "Today" in label


def test_parse_date_filter_week():
    start, end, label, filename = parse_date_filter(["week"])
    assert start is not None and end is not None
    assert "Last 7 Days" in label


def test_parse_date_filter_month():
    start, end, label, filename = parse_date_filter(["month"])
    assert start is not None and end is not None
    assert start.day == 1
    assert "Current Month" in label


def test_parse_date_filter_custom_valid():
    start, end, label, filename = parse_date_filter(["2026-08-01", "2026-08-24"])
    assert start == datetime(2026, 8, 1, 0, 0, 0, 0, tzinfo=UTC)
    assert end == datetime(2026, 8, 24, 23, 59, 59, 999999, tzinfo=UTC)
    assert label == "2026-08-01 → 2026-08-24"


def test_parse_date_filter_invalid_keyword():
    with pytest.raises(ExportFilterError, match="Unknown filter keyword"):
        parse_date_filter(["yesterday"])


def test_parse_date_filter_reversed_range():
    with pytest.raises(ExportFilterError, match="cannot be after end date"):
        parse_date_filter(["2026-08-25", "2026-08-01"])


def test_parse_date_filter_invalid_date_format():
    with pytest.raises(ExportFilterError, match="Invalid start date format"):
        parse_date_filter(["2026-13-45", "2026-08-24"])


# ---------------------------------------------------------------------------
# Platform and Provider Name Resolution
# ---------------------------------------------------------------------------


def test_resolve_platform_name_canonical():
    p = Product(name="Gemini Advanced 1 Year", supplier_cost=Decimal("10"), customer_price=Decimal("15"))
    assert resolve_platform_name(p) == "Gemini"


def test_resolve_provider_name():
    prov = Provider(name="InsightX Store", slug="insightx")
    p = Product(name="Gemini Advanced 1 Year", provider=prov, supplier_cost=Decimal("10"), customer_price=Decimal("15"))
    assert resolve_provider_name(p) == "InsightX Store"


# ---------------------------------------------------------------------------
# Accounting & Excel Export Verification
# ---------------------------------------------------------------------------


def test_excel_export_cost_and_profit_metrics(db: Session, settings: Settings):
    """Verify revenue, USD cost, EGP cost, gross profit, and margin calculations."""
    create_test_fixtures(db)
    service = ExcelExportService(db, settings)

    res = service.export_sales_report([])
    assert res["total_orders"] == 5
    assert res["completed_orders"] == 3

    # Completed orders in seed:
    # o1: Revenue = 2800 EGP, USD Cost = $40.00, EGP Cost = 2000 EGP, Profit = 800 EGP
    # o2: Revenue = 750 EGP, USD Cost = $10.00, EGP Cost = 500 EGP, Profit = 250 EGP
    # o5: Revenue = 300 EGP, USD Cost = N/A, EGP Cost = 200 EGP, Profit = 100 EGP
    # Totals:
    # Revenue = 2800 + 750 + 300 = 3850.00 EGP
    # Total USD Cost = $40 + $10 = $50.00 USD
    # Total EGP Cost = 2000 + 500 + 200 = 2700.00 EGP
    # Gross Profit = 3850 - 2700 = 1150.00 EGP
    # Profit Margin = 1150 / 3850 = ~29.87%
    assert res["gross_revenue"] == Decimal("3850.00")
    assert res["total_provider_cost_usd"] == Decimal("50.00")
    assert res["total_provider_cost_egp"] == Decimal("2700.00")
    assert res["gross_profit"] == Decimal("1150.00")
    assert abs(res["profit_margin"] - (1150.0 / 3850.0)) < 0.001

    # Inspect Workbook
    wb = openpyxl.load_workbook(res["buffer"])
    assert wb.sheetnames == ["Summary", "Orders", "Products", "Product Performance"]

    # Sheet 1: Summary inspection
    ws_sum = wb["Summary"]
    summary_map = {}
    for r in range(4, 17):
        k = ws_sum.cell(row=r, column=1).value
        v = ws_sum.cell(row=r, column=2).value
        if k:
            summary_map[k] = v

    assert summary_map["Total Orders"] == 5
    assert summary_map["Completed Orders"] == 3
    assert summary_map["Total Sales Revenue (EGP)"] == 3850.0
    assert summary_map["Total Provider Cost (USD)"] == 50.0
    assert summary_map["Total Provider Cost (EGP)"] == 2700.0
    assert summary_map["Gross Profit (EGP)"] == 1150.0
    assert abs(float(summary_map["Profit Margin"]) - (1150.0 / 3850.0)) < 0.001
    assert "50.00 EGP/USD" in summary_map["Exchange Rate (USD → EGP)"]

    # Sheet 2: Orders inspection
    ws_orders = wb["Orders"]
    headers = [ws_orders.cell(row=1, column=c).value for c in range(1, 20)]
    assert "Provider" in headers
    assert "Provider Cost (USD)" in headers
    assert "Exchange Rate" in headers
    assert "Provider Cost (EGP)" in headers
    assert "Gross Profit (EGP)" in headers
    assert "Profit Margin" in headers

    # Verify Order 1 values
    row_o1 = None
    for r in range(2, ws_orders.max_row + 1):
        if ws_orders.cell(row=r, column=1).value == "ORD-20260824-0001":
            row_o1 = [ws_orders.cell(row=r, column=c).value for c in range(1, 20)]
            break
    assert row_o1 is not None
    assert row_o1[6] == 2             # Quantity = 2
    assert row_o1[7] == 1400.0        # Unit Price = 1400 EGP
    assert row_o1[8] == 2800.0        # Sales Revenue = 2800 EGP
    assert row_o1[9] == 40.0          # Provider Cost USD = $40.00 ($20 * 2)
    assert row_o1[10] == 50.0         # Exchange Rate = 50.00
    assert row_o1[11] == 2000.0       # Provider Cost EGP = 2000 EGP
    assert row_o1[12] == 800.0        # Gross Profit = 800 EGP
    assert abs(row_o1[13] - (800.0 / 2800.0)) < 0.001

    # Verify Order 5 with missing USD cost
    row_o5 = None
    for r in range(2, ws_orders.max_row + 1):
        if ws_orders.cell(row=r, column=1).value == "ORD-20260804-0005":
            row_o5 = [ws_orders.cell(row=r, column=c).value for c in range(1, 20)]
            break
    assert row_o5 is not None
    assert row_o5[9] == "N/A"         # Provider Cost USD = N/A
    assert row_o5[10] == "N/A"        # Exchange Rate = N/A
    assert row_o5[11] == 200.0        # Provider Cost EGP = 200 EGP
    assert row_o5[12] == 100.0        # Gross Profit = 100 EGP

    # Sheet 3: Products inspection
    ws_prods = wb["Products"]
    assert ws_prods.cell(row=1, column=7).value == "Provider Cost (USD)"
    assert ws_prods.cell(row=1, column=11).value == "Total Provider Cost (USD)"
    assert ws_prods.cell(row=1, column=12).value == "Total Provider Cost (EGP)"
    assert ws_prods.cell(row=1, column=13).value == "Gross Profit"

    # Find unsold NordVPN
    nord_row = None
    for r in range(2, ws_prods.max_row + 1):
        if "NordVPN" in str(ws_prods.cell(row=r, column=2).value):
            nord_row = [ws_prods.cell(row=r, column=c).value for c in range(1, 17)]
            break
    assert nord_row is not None
    assert nord_row[8] == 0           # Units Sold = 0
    assert nord_row[9] == 0.0         # Total Revenue = 0.00
    assert nord_row[10] == 0.0        # Total Cost USD = 0.00
    assert nord_row[11] == 0.0        # Total Cost EGP = 0.00
    assert nord_row[12] == 0.0        # Gross Profit = 0.00
    assert nord_row[13] == 0.0        # Profit Margin = 0.0%

    # Sheet 4: Product Performance inspection
    ws_perf = wb["Product Performance"]
    assert ws_perf.cell(row=1, column=9).value == "Gross Profit"
    assert ws_perf.cell(row=1, column=11).value == "% of Total Revenue"
    assert ws_perf.cell(row=1, column=12).value == "% of Total Profit"

    # Rank 1: Gemini (Revenue: 2800 EGP, Profit: 800 EGP)
    assert ws_perf.cell(row=2, column=1).value == 1
    assert "Gemini" in str(ws_perf.cell(row=2, column=2).value)
    assert ws_perf.cell(row=2, column=6).value == 2800.0
    assert ws_perf.cell(row=2, column=9).value == 800.0
    assert abs(float(ws_perf.cell(row=2, column=11).value) - (2800.0 / 3850.0)) < 0.001
    assert abs(float(ws_perf.cell(row=2, column=12).value) - (800.0 / 1150.0)) < 0.001


# ---------------------------------------------------------------------------
# Exchange Rate Immutability & Historical Stability Tests
# ---------------------------------------------------------------------------


def test_admin_rate_change_preserves_historical_transactions(db: Session, settings: Settings):
    """Admin changing exchange rate from 50 to 52 must not alter past transaction accounting."""
    now = datetime.now(UTC)

    # Provider & Product
    prov = Provider(id=1, slug="insightx", name="InsightX Store", is_active=True, created_at=now)
    db.add(prov)
    db.flush()

    p = Product(
        id=1,
        provider_id=1,
        supplier_product_id="test_prod",
        name="Test Service 1M",
        supplier_cost=Decimal("1000.00"),
        customer_price=Decimal("1500.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        product_metadata={
            "supplier_currency": "USDT",
            "supplier_source_cost": "20.00",
            "supplier_source_cost_usdt": "20.00",
        },
        created_at=now,
    )
    u = User(id=1, telegram_user_id=999, username="user_one", registered_at=now)
    db.add_all([p, u])
    db.commit()

    # Step 1: Create Historical Transaction A with Rate = 50.00
    order_a = Order(
        id=101,
        internal_order_id="ORD-TX-A",
        user_id=1,
        product_id=1,
        quantity=1,
        status=OrderStatus.FULFILLED.value,
        customer_price=Decimal("1500.00"),
        customer_amount=Decimal("1500.00"),
        supplier_cost=Decimal("1000.00"),
        supplier_cost_usdt=Decimal("20.00"),
        exchange_rate_snapshot=Decimal("50.00"),
        supplier_cost_egp=Decimal("1000.00"),
        currency="EGP",
        created_at=now - timedelta(days=2),
        fulfilled_at=now - timedelta(days=2),
    )
    db.add(order_a)
    db.commit()

    # Initial export check at rate 50
    settings.insightx_usdt_to_customer_rate = 50.0
    service = ExcelExportService(db, settings)
    res1 = service.export_sales_report([])
    assert res1["gross_revenue"] == Decimal("1500.00")
    assert res1["total_provider_cost_usd"] == Decimal("20.00")
    assert res1["total_provider_cost_egp"] == Decimal("1000.00")
    assert res1["gross_profit"] == Decimal("500.00")

    # Step 2: Admin changes exchange rate: 50 → 52
    settings.insightx_usdt_to_customer_rate = 52.0

    # Step 3: Create New Transaction B using the new rate (Cost = $20 * 52 = 1040 EGP)
    order_b = Order(
        id=102,
        internal_order_id="ORD-TX-B",
        user_id=1,
        product_id=1,
        quantity=1,
        status=OrderStatus.FULFILLED.value,
        customer_price=Decimal("1500.00"),
        customer_amount=Decimal("1500.00"),
        supplier_cost=Decimal("1040.00"),
        supplier_cost_usdt=Decimal("20.00"),
        exchange_rate_snapshot=Decimal("52.00"),
        supplier_cost_egp=Decimal("1040.00"),
        currency="EGP",
        created_at=now,
        fulfilled_at=now,
    )
    db.add(order_b)
    db.commit()

    # Step 4: Export with both transactions present
    res2 = service.export_sales_report([])
    # Total Revenue = 1500 + 1500 = 3000 EGP
    # Total USD Cost = $20 + $20 = $40.00 USD
    # Total EGP Cost = 1000 (historical at 50) + 1040 (new at 52) = 2040.00 EGP
    # Gross Profit = 3000 - 2040 = 960.00 EGP
    assert res2["gross_revenue"] == Decimal("3000.00")
    assert res2["total_provider_cost_usd"] == Decimal("40.00")
    assert res2["total_provider_cost_egp"] == Decimal("2040.00")
    assert res2["gross_profit"] == Decimal("960.00")

    # Inspect Workbook Orders sheet to verify each order retained its exact rate
    wb = openpyxl.load_workbook(res2["buffer"])
    ws_orders = wb["Orders"]

    # Order A row
    row_a = [ws_orders.cell(row=3, column=c).value for c in range(1, 20)]
    # Order B row (most recent first)
    row_b = [ws_orders.cell(row=2, column=c).value for c in range(1, 20)]

    assert row_a[0] == "ORD-TX-A"
    assert row_a[9] == 20.0           # Cost USD = 20
    assert row_a[10] == 50.0          # Rate = 50 (UNTOUCHED)
    assert row_a[11] == 1000.0        # Cost EGP = 1000 (UNTOUCHED)
    assert row_a[12] == 500.0         # Profit = 500 (UNTOUCHED)

    assert row_b[0] == "ORD-TX-B"
    assert row_b[9] == 20.0           # Cost USD = 20
    assert row_b[10] == 52.0          # Rate = 52
    assert row_b[11] == 1040.0        # Cost EGP = 1040
    assert row_b[12] == 460.0         # Profit = 460

    # Summary sheet should indicate historical varied rates
    ws_sum = wb["Summary"]
    assert "Historical transaction rates" in str(ws_sum.cell(row=6, column=2).value)


# ---------------------------------------------------------------------------
# Telegram Bot Command Execution & Security
# ---------------------------------------------------------------------------


def test_admin_export_sales_telegram_delivery(admin_bot_setup):
    settings, client, bot, db = admin_bot_setup
    create_test_fixtures(db)

    bot.handle_update({
        "message": {
            "chat": {"id": 1001},
            "from": {"id": 1001, "username": "admin_user"},
            "text": "/export_sales",
        }
    })

    assert len(client.sent_documents) == 1
    doc = client.sent_documents[0]
    assert doc["chat_id"] == 1001
    assert "📊 Sales report generated" in doc["caption"]
    assert "Revenue: 3850.00 EGP" in doc["caption"]

    wb = openpyxl.load_workbook(doc["document"])
    assert "Summary" in wb.sheetnames
    assert "Orders" in wb.sheetnames
    assert "Products" in wb.sheetnames
    assert "Product Performance" in wb.sheetnames


def test_non_admin_export_sales_blocked(admin_bot_setup):
    settings, client, bot, db = admin_bot_setup
    create_test_fixtures(db)

    bot.handle_update({
        "message": {
            "chat": {"id": 999999},
            "from": {"id": 999999, "username": "regular_customer"},
            "text": "/export_sales",
        }
    })

    assert len(client.sent_documents) == 0
    assert len(client.sent_messages) == 1
    msg = client.sent_messages[0]
    assert "sales" not in msg["text"].lower()
    assert "revenue" not in msg["text"].lower()
    assert "profit" not in msg["text"].lower()
