"""tests/test_excel_export.py

Comprehensive test suite for the Admin Excel Export feature.

Covers:
1. Authorization: Admin vs Non-admin.
2. Date Filters: today, week, month, custom range, invalid formats, reversed dates, empty args.
3. Data Aggregations: Orders, zero-sales products, revenue calculations, AOV, rankings, percentages.
4. Excel Integrity: openpyxl loading, 4 required sheets, headers, freeze panes, auto filter, empty DB.
5. Error Handling: Database failure, Telegram delivery failure, safe user-facing error messages.
"""

from __future__ import annotations

import io
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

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
)
from app.state_machine import OrderStatus
from app.telegram import TelegramBot


# ---------------------------------------------------------------------------
# Helper fixtures & builders
# ---------------------------------------------------------------------------


def create_test_fixtures(db: Session):
    """Populate database with sample providers, categories, products, users, orders, and payments."""
    now = datetime.now(UTC)

    # Provider
    prov1 = Provider(id=1, slug="insightx", name="InsightX Store", is_active=True, created_at=now)
    prov2 = Provider(id=2, slug="reseller", name="Reseller API", is_active=True, created_at=now)
    db.add_all([prov1, prov2])
    db.flush()

    # Category
    cat_ai = Category(id=1, slug="ai-tools", name="AI Tools", is_active=True, created_at=now)
    cat_vpn = Category(id=2, slug="vpn", name="VPN Services", is_active=True, created_at=now)
    db.add_all([cat_ai, cat_vpn])
    db.flush()

    # Products
    # Product 1: ChatGPT Plus (sold multiple times)
    p1 = Product(
        id=1,
        provider_id=1,
        supplier_product_id="cgpt_plus",
        name="ChatGPT Plus 1 Month",
        category_id=1,
        supplier_cost=Decimal("700.00"),
        customer_price=Decimal("850.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
        display_order=10,
        created_at=now - timedelta(days=30),
    )
    # Product 2: Gemini Advanced (sold once)
    p2 = Product(
        id=2,
        provider_id=1,
        supplier_product_id="gemini_adv",
        name="Gemini Advanced 1 Year",
        category_id=1,
        supplier_cost=Decimal("1200.00"),
        customer_price=Decimal("1500.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        display_order=20,
        created_at=now - timedelta(days=30),
    )
    # Product 3: NordVPN (0 sales)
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
        created_at=now - timedelta(days=30),
    )
    db.add_all([p1, p2, p3])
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
    # 1. Today completed order (ChatGPT Plus, qty=2, amount=1700)
    o1 = Order(
        id=1,
        internal_order_id="ORD-20260824-0001",
        user_id=1,
        product_id=1,
        quantity=2,
        status=OrderStatus.FULFILLED.value,
        customer_price=Decimal("850.00"),
        customer_amount=Decimal("1700.00"),
        supplier_cost=Decimal("1400.00"),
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
        amount=Decimal("1700.00"),
        currency="EGP",
        wallet_method="vodafone_cash",
        wallet_number_last4="1234",
        created_at=now - timedelta(hours=2),
    )

    # 2. Yesterday (4 days ago, this week) completed order (Gemini Adv, qty=1, amount=1500)
    o2 = Order(
        id=2,
        internal_order_id="ORD-20260820-0002",
        user_id=2,
        product_id=2,
        quantity=1,
        status=OrderStatus.FULFILLED.value,
        customer_price=Decimal("1500.00"),
        customer_amount=Decimal("1500.00"),
        supplier_cost=Decimal("1200.00"),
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
        amount=Decimal("1500.00"),
        currency="EGP",
        wallet_method="instapay",
        wallet_number_last4="5678",
        created_at=now - timedelta(days=4),
    )

    # 3. Pending payment order (ChatGPT Plus, qty=1, amount=850)
    o3 = Order(
        id=3,
        internal_order_id="ORD-20260824-0003",
        user_id=1,
        product_id=1,
        quantity=1,
        status=OrderStatus.PAYMENT_PENDING.value,
        customer_price=Decimal("850.00"),
        customer_amount=Decimal("850.00"),
        supplier_cost=Decimal("700.00"),
        currency="EGP",
        created_at=now - timedelta(hours=1),
    )

    # 4. Cancelled order (ChatGPT Plus, qty=1, amount=850)
    o4 = Order(
        id=4,
        internal_order_id="ORD-20260824-0004",
        user_id=2,
        product_id=1,
        quantity=1,
        status=OrderStatus.CANCELLED.value,
        customer_price=Decimal("850.00"),
        customer_amount=Decimal("850.00"),
        supplier_cost=Decimal("700.00"),
        currency="EGP",
        created_at=now - timedelta(hours=3),
    )

    # 5. Old completed order (20 days ago, last month or earlier in month) (ChatGPT Plus, qty=1, amount=850)
    o5 = Order(
        id=5,
        internal_order_id="ORD-20260804-0005",
        user_id=1,
        product_id=1,
        quantity=1,
        status=OrderStatus.FULFILLED.value,
        customer_price=Decimal("850.00"),
        customer_amount=Decimal("850.00"),
        supplier_cost=Decimal("700.00"),
        currency="EGP",
        created_at=now - timedelta(days=20),
        fulfilled_at=now - timedelta(days=20),
    )

    db.add_all([o1, o2, o3, o4, o5, pay1, pay2])
    db.commit()


# ---------------------------------------------------------------------------
# Date filter tests
# ---------------------------------------------------------------------------


def test_parse_date_filter_all_time():
    start, end, label, filename = parse_date_filter([])
    assert start is None
    assert end is None
    assert label == "All Time"
    assert filename == "sales_report_all_time.xlsx"


def test_parse_date_filter_today():
    start, end, label, filename = parse_date_filter(["today"])
    now = datetime.now(UTC)
    assert start is not None and end is not None
    assert start.day == now.day
    assert start.hour == 0 and start.minute == 0 and start.second == 0
    assert end.hour == 23 and end.minute == 59 and end.second == 59
    assert "Today" in label
    assert now.strftime("%Y-%m-%d") in filename


def test_parse_date_filter_week():
    start, end, label, filename = parse_date_filter(["week"])
    assert start is not None and end is not None
    assert "Last 7 Days" in label
    assert "_to_" in filename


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
    assert filename == "sales_report_2026-08-01_to_2026-08-24.xlsx"


def test_parse_date_filter_invalid_keyword():
    with pytest.raises(ExportFilterError, match="Unknown filter keyword"):
        parse_date_filter(["yesterday"])


def test_parse_date_filter_reversed_range():
    with pytest.raises(ExportFilterError, match="cannot be after end date"):
        parse_date_filter(["2026-08-25", "2026-08-01"])


def test_parse_date_filter_invalid_date_format():
    with pytest.raises(ExportFilterError, match="Invalid start date format"):
        parse_date_filter(["2026-13-45", "2026-08-24"])

    with pytest.raises(ExportFilterError, match="Invalid end date format"):
        parse_date_filter(["2026-08-01", "2026-99-99"])


def test_parse_date_filter_too_many_args():
    with pytest.raises(ExportFilterError, match="Too many arguments"):
        parse_date_filter(["2026-08-01", "2026-08-24", "extra_arg"])


# ---------------------------------------------------------------------------
# Platform name resolution tests
# ---------------------------------------------------------------------------


def test_resolve_platform_name_canonical(db: Session):
    p = Product(name="Gemini Advanced 1 Year", supplier_cost=Decimal("10"), customer_price=Decimal("15"))
    assert resolve_platform_name(p) == "Gemini"


def test_resolve_platform_name_fallback_category(db: Session):
    cat = Category(slug="utilities", name="Utility Tools")
    p = Product(name="Special Custom Tool", category=cat, supplier_cost=Decimal("10"), customer_price=Decimal("15"))
    assert resolve_platform_name(p) == "Utility Tools"


# ---------------------------------------------------------------------------
# Service and Excel Output Verification
# ---------------------------------------------------------------------------


def test_excel_export_service_all_time_metrics(db: Session, settings: Settings):
    create_test_fixtures(db)
    service = ExcelExportService(db, settings)

    res = service.export_sales_report([])
    assert res["total_orders"] == 5
    assert res["completed_orders"] == 3
    # Completed orders: o1 (1700) + o2 (1500) + o5 (850) = 4050.00
    assert res["gross_revenue"] == Decimal("4050.00")
    assert res["filename"] == "sales_report_all_time.xlsx"

    # Inspect Workbook
    wb = openpyxl.load_workbook(res["buffer"])
    sheet_names = wb.sheetnames
    assert sheet_names == ["Summary", "Orders", "Products", "Product Performance"]

    # Sheet 1: Summary inspection
    ws_sum = wb["Summary"]
    assert ws_sum.cell(row=1, column=1).value == "SubZone Store — Sales & Performance Report"
    assert ws_sum.cell(row=4, column=1).value == "Report Period"
    assert ws_sum.cell(row=4, column=2).value == "All Time"
    assert ws_sum.cell(row=6, column=1).value == "Total Orders"
    assert ws_sum.cell(row=6, column=2).value == 5
    assert ws_sum.cell(row=7, column=1).value == "Completed Orders"
    assert ws_sum.cell(row=7, column=2).value == 3
    assert ws_sum.cell(row=8, column=1).value == "Pending Orders"
    assert ws_sum.cell(row=8, column=2).value == 1
    assert ws_sum.cell(row=9, column=1).value == "Cancelled / Failed Orders"
    assert ws_sum.cell(row=9, column=2).value == 1
    assert ws_sum.cell(row=10, column=1).value == "Total Units Sold"
    # Units: o1 (2) + o2 (1) + o5 (1) = 4 units
    assert ws_sum.cell(row=10, column=2).value == 4
    assert ws_sum.cell(row=11, column=1).value == "Gross Revenue"
    assert ws_sum.cell(row=11, column=2).value == 4050.0
    # AOV: 4050 / 3 = 1350.00
    assert ws_sum.cell(row=12, column=1).value == "Average Order Value (AOV)"
    assert ws_sum.cell(row=12, column=2).value == 1350.0
    assert ws_sum.cell(row=13, column=1).value == "Unique Customers"
    assert ws_sum.cell(row=13, column=2).value == 2

    # Sheet 2: Orders inspection
    ws_orders = wb["Orders"]
    expected_order_headers = [
        "Order ID",
        "Customer Telegram ID",
        "Customer Name / Username",
        "Product",
        "Platform",
        "Quantity",
        "Unit Price",
        "Total Price",
        "Currency",
        "Payment Status",
        "Order Status",
        "Created At",
        "Completed At",
    ]
    actual_order_headers = [ws_orders.cell(row=1, column=i).value for i in range(1, len(expected_order_headers) + 1)]
    assert actual_order_headers == expected_order_headers
    assert ws_orders.max_row == 6  # Header + 5 orders
    assert ws_orders.freeze_panes == "A2"
    assert ws_orders.auto_filter.ref is not None

    # Verify first order row contents
    row2_vals = [ws_orders.cell(row=2, column=i).value for i in range(1, 14)]
    assert "ORD-" in str(row2_vals[0])
    assert row2_vals[8] == "EGP"

    # Sheet 3: Products inspection (includes unsold products with 0 values)
    ws_prods = wb["Products"]
    expected_prod_headers = [
        "Product ID",
        "Product Name",
        "Platform",
        "Price",
        "Currency",
        "Units Sold",
        "Revenue",
        "Visibility / Status",
        "Created At",
    ]
    actual_prod_headers = [ws_prods.cell(row=1, column=i).value for i in range(1, len(expected_prod_headers) + 1)]
    assert actual_prod_headers == expected_prod_headers
    assert ws_prods.max_row == 4  # Header + 3 products
    assert ws_prods.freeze_panes == "A2"

    # Find NordVPN product (0 sales)
    nord_row = None
    for r in range(2, 5):
        if "NordVPN" in str(ws_prods.cell(row=r, column=2).value):
            nord_row = r
            break
    assert nord_row is not None
    assert ws_prods.cell(row=nord_row, column=6).value == 0  # Units Sold = 0
    assert ws_prods.cell(row=nord_row, column=7).value == 0.0  # Revenue = 0.00
    assert "Hidden" in str(ws_prods.cell(row=nord_row, column=8).value)

    # Sheet 4: Product Performance inspection (Ranked by Revenue)
    ws_perf = wb["Product Performance"]
    expected_perf_headers = [
        "Rank",
        "Product",
        "Platform",
        "Units Sold",
        "Revenue",
        "% of Total Revenue",
    ]
    actual_perf_headers = [ws_perf.cell(row=1, column=i).value for i in range(1, len(expected_perf_headers) + 1)]
    assert actual_perf_headers == expected_perf_headers
    assert ws_perf.max_row == 4  # Header + 3 products

    # Rank 1 should be ChatGPT Plus (o1: 1700 + o5: 850 = 2550 EGP)
    assert ws_perf.cell(row=2, column=1).value == 1
    assert "ChatGPT Plus" in str(ws_perf.cell(row=2, column=2).value)
    assert ws_perf.cell(row=2, column=4).value == 3  # Units sold: 2 + 1 = 3
    assert ws_perf.cell(row=2, column=5).value == 2550.0  # Revenue
    # % of total: 2550 / 4050 = ~62.96%
    assert abs(float(ws_perf.cell(row=2, column=6).value) - (2550.0 / 4050.0)) < 0.001

    # Rank 2 should be Gemini Advanced (1500 EGP)
    assert ws_perf.cell(row=3, column=1).value == 2
    assert "Gemini Advanced" in str(ws_perf.cell(row=3, column=2).value)
    assert ws_perf.cell(row=3, column=5).value == 1500.0

    # Rank 3 should be NordVPN (0 EGP, 0.0%)
    assert ws_perf.cell(row=4, column=1).value == 3
    assert "NordVPN" in str(ws_perf.cell(row=4, column=2).value)
    assert ws_perf.cell(row=4, column=5).value == 0.0
    assert ws_perf.cell(row=4, column=6).value == 0.0


def test_excel_export_service_today_filter(db: Session, settings: Settings):
    create_test_fixtures(db)
    service = ExcelExportService(db, settings)

    res = service.export_sales_report(["today"])
    # Today orders in fixture: o1 (completed, 1700), o3 (pending, 850), o4 (cancelled, 850)
    assert res["total_orders"] == 3
    assert res["completed_orders"] == 1
    assert res["gross_revenue"] == Decimal("1700.00")

    wb = openpyxl.load_workbook(res["buffer"])
    ws_orders = wb["Orders"]
    assert ws_orders.max_row == 4  # Header + 3 orders from today


def test_excel_export_empty_database(db: Session, settings: Settings):
    """Empty database generates valid workbook without throwing exceptions."""
    service = ExcelExportService(db, settings)
    res = service.export_sales_report([])
    assert res["total_orders"] == 0
    assert res["completed_orders"] == 0
    assert res["gross_revenue"] == Decimal("0.00")

    wb = openpyxl.load_workbook(res["buffer"])
    assert wb.sheetnames == ["Summary", "Orders", "Products", "Product Performance"]
    ws_sum = wb["Summary"]
    assert ws_sum.cell(row=6, column=2).value == 0
    assert ws_sum.cell(row=11, column=2).value == 0.0


# ---------------------------------------------------------------------------
# Telegram Bot Command & Authorization Tests
# ---------------------------------------------------------------------------


def test_admin_export_sales_command(admin_bot_setup):
    settings, client, bot, db = admin_bot_setup
    create_test_fixtures(db)

    # Admin (ID 1001) runs /export_sales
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
    assert doc["filename"] == "sales_report_all_time.xlsx"
    assert "📊 Sales report generated" in doc["caption"]
    assert "Period: All Time" in doc["caption"]
    assert "Orders: 5" in doc["caption"]
    assert "Revenue: 4050.00 EGP" in doc["caption"]

    # Verify that the sent document is a valid openpyxl workbook
    wb = openpyxl.load_workbook(doc["document"])
    assert "Summary" in wb.sheetnames


def test_admin_export_sales_today_command(admin_bot_setup):
    settings, client, bot, db = admin_bot_setup
    create_test_fixtures(db)

    bot.handle_update({
        "message": {
            "chat": {"id": 1001},
            "from": {"id": 1001, "username": "admin_user"},
            "text": "/export_sales today",
        }
    })

    assert len(client.sent_documents) == 1
    doc = client.sent_documents[0]
    assert "Period: Today" in doc["caption"]
    assert "Orders: 3" in doc["caption"]
    assert "Revenue: 1700.00 EGP" in doc["caption"]


def test_admin_export_sales_invalid_filter_command(admin_bot_setup):
    settings, client, bot, db = admin_bot_setup
    create_test_fixtures(db)

    # Admin runs with invalid keyword
    bot.handle_update({
        "message": {
            "chat": {"id": 1001},
            "from": {"id": 1001, "username": "admin_user"},
            "text": "/export_sales invalid_date",
        }
    })

    # No document sent
    assert len(client.sent_documents) == 0
    # Clean error message sent
    assert len(client.sent_messages) == 1
    msg = client.sent_messages[0]
    assert "⚠️ Unknown filter keyword" in msg["text"]


def test_admin_export_sales_reversed_dates_command(admin_bot_setup):
    settings, client, bot, db = admin_bot_setup
    create_test_fixtures(db)

    bot.handle_update({
        "message": {
            "chat": {"id": 1001},
            "from": {"id": 1001, "username": "admin_user"},
            "text": "/export_sales 2026-08-25 2026-08-01",
        }
    })

    assert len(client.sent_documents) == 0
    assert len(client.sent_messages) == 1
    assert "cannot be after end date" in client.sent_messages[0]["text"]


def test_non_admin_export_sales_blocked(admin_bot_setup):
    """Non-admin users cannot export sales or view any admin data."""
    settings, client, bot, db = admin_bot_setup
    create_test_fixtures(db)

    non_admin_id = 999999
    bot.handle_update({
        "message": {
            "chat": {"id": non_admin_id},
            "from": {"id": non_admin_id, "username": "regular_customer"},
            "text": "/export_sales",
        }
    })

    # No document sent
    assert len(client.sent_documents) == 0
    # Non-admin is sent standard public store menu, not sales data
    assert len(client.sent_messages) == 1
    msg = client.sent_messages[0]
    assert "sales" not in msg["text"].lower()
    assert "revenue" not in msg["text"].lower()
    assert "report" not in msg["text"].lower()


# ---------------------------------------------------------------------------
# Error handling & safety tests
# ---------------------------------------------------------------------------


def test_admin_export_sales_db_failure_handled_safely(admin_bot_setup):
    """Database/generation errors do not leak stack traces to the user."""
    settings, client, bot, db = admin_bot_setup

    with patch.object(ExcelExportService, "export_sales_report", side_effect=RuntimeError("Internal SQL connection lost")):
        bot.handle_update({
            "message": {
                "chat": {"id": 1001},
                "from": {"id": 1001, "username": "admin_user"},
                "text": "/export_sales",
            }
        })

    assert len(client.sent_documents) == 0
    assert len(client.sent_messages) == 1
    msg = client.sent_messages[0]
    assert "⚠️ Failed to generate sales report." in msg["text"]
    # Ensure no internal error details/tracebacks leaked
    assert "Internal SQL" not in msg["text"]
    assert "Traceback" not in msg["text"]


def test_admin_export_sales_telegram_send_failure_handled_safely(admin_bot_setup):
    """Telegram delivery errors are caught and logged without crashing."""
    settings, client, bot, db = admin_bot_setup
    create_test_fixtures(db)

    with patch.object(client, "send_document", side_effect=Exception("Network timeout sending document")):
        bot.handle_update({
            "message": {
                "chat": {"id": 1001},
                "from": {"id": 1001, "username": "admin_user"},
                "text": "/export_sales",
            }
        })

    assert len(client.sent_messages) == 1
    msg = client.sent_messages[0]
    assert "⚠️ Failed to deliver sales report document" in msg["text"]
