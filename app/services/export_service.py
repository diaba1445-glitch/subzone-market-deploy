"""app/services/export_service.py

Excel export service for Subzone Telegram Store Bot.
Generates multi-sheet .xlsx workbooks containing sales summaries, orders history,
product metrics, and performance rankings with accurate provider cost and profit accounting.
"""

from __future__ import annotations

import io
import logging
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from ..config import Settings
from ..models import Order, Product, Provider, User
from ..pricing import money
from ..state_machine import OrderStatus
from ..telegram_icons import normalize_platform_name

logger = logging.getLogger(__name__)


class ExportFilterError(ValueError):
    """Raised when date filters are invalid or malformed."""
    pass


def resolve_platform_name(product: Product | None) -> str:
    """Resolve a clean, human-readable platform name for a product.

    Uses canonical platform resolution from telegram_icons, falling back to
    category name, provider name, or 'N/A'.
    """
    if not product:
        return "N/A"
    canonical = normalize_platform_name(product.name)
    if canonical:
        return canonical.replace("_", " ").title()
    if product.category and product.category.name:
        return product.category.name
    if product.provider and product.provider.name:
        return product.provider.name
    return "N/A"


def resolve_provider_name(product: Product | None) -> str:
    """Resolve a clean, human-readable supplier/provider name for a product."""
    if not product:
        return "N/A"
    if product.provider and product.provider.name:
        return product.provider.name
    return "N/A"


def parse_date_filter(args: list[str]) -> tuple[datetime | None, datetime | None, str, str]:
    """Parse date filter arguments into (start_dt, end_dt, period_label, filename).

    Supported formats:
    - [] -> All time
    - ["today"] -> Current day (00:00:00 to 23:59:59.999999 UTC)
    - ["week"] -> Last 7 days
    - ["month"] -> Current calendar month
    - ["YYYY-MM-DD", "YYYY-MM-DD"] -> Custom date range

    Raises:
        ExportFilterError: If arguments or dates are malformed or start_date > end_date.
    """
    now = datetime.now(UTC)
    clean_args = [a.strip() for a in args if a.strip()]

    if not clean_args:
        return None, None, "All Time", "sales_report_all_time.xlsx"

    if len(clean_args) == 1:
        keyword = clean_args[0].lower()
        if keyword == "today":
            start_dt = now.replace(hour=0, minute=0, second=0, microsecond=0)
            end_dt = now.replace(hour=23, minute=59, second=59, microsecond=999999)
            date_str = now.strftime("%Y-%m-%d")
            return start_dt, end_dt, f"Today ({date_str})", f"sales_report_{date_str}.xlsx"

        if keyword == "week":
            start_dt = (now - timedelta(days=7)).replace(hour=0, minute=0, second=0, microsecond=0)
            end_dt = now.replace(hour=23, minute=59, second=59, microsecond=999999)
            s_str = start_dt.strftime("%Y-%m-%d")
            e_str = now.strftime("%Y-%m-%d")
            return start_dt, end_dt, f"Last 7 Days ({s_str} → {e_str})", f"sales_report_{s_str}_to_{e_str}.xlsx"

        if keyword == "month":
            start_dt = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            end_dt = now.replace(hour=23, minute=59, second=59, microsecond=999999)
            month_label = now.strftime("%B %Y")
            file_label = now.strftime("%Y_%m")
            return start_dt, end_dt, f"Current Month ({month_label})", f"sales_report_{file_label}.xlsx"

        raise ExportFilterError(
            "⚠️ Unknown filter keyword.\n\n"
            "Supported options:\n"
            "• `/export_sales` (all data)\n"
            "• `/export_sales today`\n"
            "• `/export_sales week`\n"
            "• `/export_sales month`\n"
            "• `/export_sales YYYY-MM-DD YYYY-MM-DD`"
        )

    if len(clean_args) == 2:
        date1_str, date2_str = clean_args[0], clean_args[1]
        try:
            d1 = datetime.strptime(date1_str, "%Y-%m-%d")
        except ValueError:
            raise ExportFilterError(f"⚠️ Invalid start date format: {date1_str!r}. Expected YYYY-MM-DD.")
        try:
            d2 = datetime.strptime(date2_str, "%Y-%m-%d")
        except ValueError:
            raise ExportFilterError(f"⚠️ Invalid end date format: {date2_str!r}. Expected YYYY-MM-DD.")

        if d1 > d2:
            raise ExportFilterError(
                f"⚠️ Invalid date range: start date ({date1_str}) cannot be after end date ({date2_str})."
            )

        start_dt = d1.replace(hour=0, minute=0, second=0, microsecond=0, tzinfo=UTC)
        end_dt = d2.replace(hour=23, minute=59, second=59, microsecond=999999, tzinfo=UTC)
        period_label = f"{date1_str} → {date2_str}"
        filename = f"sales_report_{date1_str}_to_{date2_str}.xlsx"
        return start_dt, end_dt, period_label, filename

    raise ExportFilterError(
        "⚠️ Too many arguments.\n\n"
        "Usage:\n"
        "• `/export_sales`\n"
        "• `/export_sales today`\n"
        "• `/export_sales week`\n"
        "• `/export_sales month`\n"
        "• `/export_sales YYYY-MM-DD YYYY-MM-DD`"
    )


class ExcelExportService:
    """Service responsible for querying sales metrics and creating formatted Excel workbooks."""

    def __init__(self, db: Session, settings: Settings) -> None:
        self.db = db
        self.settings = settings

    def export_sales_report(
        self,
        args: list[str] | None = None,
    ) -> dict[str, Any]:
        """Generate a complete Excel sales report workbook for the given date range filter.

        Returns a dictionary containing:
            - buffer: io.BytesIO containing .xlsx bytes
            - filename: suggested filename string
            - period_label: readable period description
            - total_orders: total order count
            - completed_orders: count of completed orders
            - gross_revenue: total sales revenue Decimal
            - total_provider_cost_usd: total provider cost USD Decimal
            - total_provider_cost_egp: total provider cost EGP Decimal
            - gross_profit: total gross profit Decimal
            - profit_margin: profit margin float
            - currency: primary currency string
        """
        start_dt, end_dt, period_label, filename = parse_date_filter(args or [])

        # 1. Fetch Orders with eager loaded relations (prevents N+1)
        orders_query = (
            select(Order)
            .options(
                joinedload(Order.user),
                joinedload(Order.product).joinedload(Product.provider),
                joinedload(Order.product).joinedload(Product.category),
                joinedload(Order.payment),
            )
            .order_by(Order.created_at.desc())
        )
        if start_dt is not None:
            orders_query = orders_query.where(Order.created_at >= start_dt)
        if end_dt is not None:
            orders_query = orders_query.where(Order.created_at <= end_dt)

        orders = list(self.db.scalars(orders_query).unique())

        # 2. Fetch all Products for catalog-wide metrics
        products_query = (
            select(Product)
            .options(
                joinedload(Product.provider),
                joinedload(Product.category),
            )
            .order_by(Product.display_order.asc(), Product.id.asc())
        )
        products = list(self.db.scalars(products_query).unique())

        # 3. Calculate Summary and Product Metrics
        total_orders_count = len(orders)
        completed_orders_count = 0
        pending_orders_count = 0
        cancelled_orders_count = 0
        total_units_sold = 0
        gross_revenue = Decimal("0.00")
        total_provider_cost_usd = Decimal("0.00")
        total_provider_cost_egp = Decimal("0.00")
        unique_customer_ids: set[int] = set()
        distinct_exchange_rates: set[Decimal] = set()

        # Product sales accumulator: product_id -> dict of metrics
        product_sales: dict[int, dict[str, Any]] = {
            p.id: {
                "units": 0,
                "revenue": Decimal("0.00"),
                "cost_usd": Decimal("0.00"),
                "cost_egp": Decimal("0.00"),
                "profit": Decimal("0.00"),
            }
            for p in products
        }

        # Terminal and in-progress status classifications
        cancelled_statuses = {
            OrderStatus.CANCELLED.value,
            OrderStatus.FAILED.value,
            OrderStatus.REFUNDED.value,
        }
        completed_status = OrderStatus.FULFILLED.value

        for ord_item in orders:
            if ord_item.user_id:
                unique_customer_ids.add(ord_item.user_id)

            qty = ord_item.quantity or 1
            rev_amount = ord_item.customer_amount or Decimal("0.00")

            # Provider Cost EGP snapshot
            if ord_item.supplier_cost_egp is not None:
                cost_egp = money(ord_item.supplier_cost_egp)
            elif ord_item.supplier_cost is not None:
                cost_egp = money(ord_item.supplier_cost)
            else:
                cost_egp = Decimal("0.00")

            # Provider Cost USD & Rate snapshot
            cost_usd_unit = ord_item.supplier_cost_usdt
            rate = ord_item.exchange_rate_snapshot

            if cost_usd_unit is not None:
                cost_usd_total = money(cost_usd_unit * qty)
            elif rate is not None and rate > Decimal("0") and cost_egp > Decimal("0"):
                cost_usd_total = money(cost_egp / rate)
            else:
                cost_usd_total = None

            if ord_item.status == completed_status:
                completed_orders_count += 1
                total_units_sold += qty
                gross_revenue += rev_amount
                total_provider_cost_egp += cost_egp
                if cost_usd_total is not None:
                    total_provider_cost_usd += cost_usd_total
                if rate is not None and rate > Decimal("0"):
                    distinct_exchange_rates.add(rate)

                profit_order = money(rev_amount - cost_egp)

                if ord_item.product_id in product_sales:
                    product_sales[ord_item.product_id]["units"] += qty
                    product_sales[ord_item.product_id]["revenue"] += rev_amount
                    product_sales[ord_item.product_id]["cost_egp"] += cost_egp
                    product_sales[ord_item.product_id]["cost_usd"] += (cost_usd_total or Decimal("0.00"))
                    product_sales[ord_item.product_id]["profit"] += profit_order
                else:
                    product_sales[ord_item.product_id] = {
                        "units": qty,
                        "revenue": rev_amount,
                        "cost_egp": cost_egp,
                        "cost_usd": (cost_usd_total or Decimal("0.00")),
                        "profit": profit_order,
                    }
            elif ord_item.status in cancelled_statuses:
                cancelled_orders_count += 1
            else:
                pending_orders_count += 1

        gross_revenue = money(gross_revenue)
        total_provider_cost_usd = money(total_provider_cost_usd)
        total_provider_cost_egp = money(total_provider_cost_egp)
        gross_profit = money(gross_revenue - total_provider_cost_egp)
        profit_margin = float(gross_profit / gross_revenue) if gross_revenue > Decimal("0") else 0.0

        avg_order_value = (
            money(gross_revenue / Decimal(completed_orders_count))
            if completed_orders_count > 0
            else Decimal("0.00")
        )
        unique_customers_count = len(unique_customer_ids)
        currency = self.settings.default_currency or "EGP"

        # Resolve exchange rate display label for Summary
        if len(distinct_exchange_rates) == 1:
            exchange_rate_display = f"{next(iter(distinct_exchange_rates))} {currency}/USD"
        elif len(distinct_exchange_rates) > 1:
            exchange_rate_display = "Historical transaction rates (varied)"
        else:
            if self.settings.insightx_usdt_to_customer_rate > 0:
                exchange_rate_display = f"{self.settings.insightx_usdt_to_customer_rate} {currency}/USD (Configured rate)"
            else:
                exchange_rate_display = "N/A"

        # 4. Build Workbook using openpyxl
        wb = self._create_workbook(
            period_label=period_label,
            exchange_rate_display=exchange_rate_display,
            total_orders=total_orders_count,
            completed_orders=completed_orders_count,
            pending_orders=pending_orders_count,
            cancelled_orders=cancelled_orders_count,
            total_units_sold=total_units_sold,
            gross_revenue=gross_revenue,
            total_provider_cost_usd=total_provider_cost_usd,
            total_provider_cost_egp=total_provider_cost_egp,
            gross_profit=gross_profit,
            profit_margin=profit_margin,
            avg_order_value=avg_order_value,
            unique_customers_count=unique_customers_count,
            orders=orders,
            products=products,
            product_sales=product_sales,
            currency=currency,
        )

        buffer = io.BytesIO()
        wb.save(buffer)
        buffer.seek(0)

        return {
            "buffer": buffer,
            "filename": filename,
            "period_label": period_label,
            "total_orders": total_orders_count,
            "completed_orders": completed_orders_count,
            "gross_revenue": gross_revenue,
            "total_provider_cost_usd": total_provider_cost_usd,
            "total_provider_cost_egp": total_provider_cost_egp,
            "gross_profit": gross_profit,
            "profit_margin": profit_margin,
            "currency": currency,
        }

    def _create_workbook(
        self,
        *,
        period_label: str,
        exchange_rate_display: str,
        total_orders: int,
        completed_orders: int,
        pending_orders: int,
        cancelled_orders: int,
        total_units_sold: int,
        gross_revenue: Decimal,
        total_provider_cost_usd: Decimal,
        total_provider_cost_egp: Decimal,
        gross_profit: Decimal,
        profit_margin: float,
        avg_order_value: Decimal,
        unique_customers_count: int,
        orders: list[Order],
        products: list[Product],
        product_sales: dict[int, dict[str, Any]],
        currency: str,
    ) -> openpyxl.Workbook:
        wb = openpyxl.Workbook()

        # Styles
        header_fill = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
        header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        bold_font = Font(name="Calibri", size=11, bold=True)
        regular_font = Font(name="Calibri", size=11)
        title_font = Font(name="Calibri", size=14, bold=True, color="1F4E79")
        thin_border_side = Side(style="thin", color="D9D9D9")
        cell_border = Border(
            left=thin_border_side, right=thin_border_side, top=thin_border_side, bottom=thin_border_side
        )

        # -------------------------------------------------------------
        # Sheet 1 — Summary
        # -------------------------------------------------------------
        ws_sum = wb.active
        ws_sum.title = "Summary"
        ws_sum.views.sheetView[0].showGridLines = True

        ws_sum.cell(row=1, column=1, value="SubZone Store — Sales & Performance Report").font = title_font

        generated_at_str = datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S UTC")

        summary_data = [
            ("Report Period", period_label, "@"),
            ("Generated At", generated_at_str, "@"),
            ("Exchange Rate (USD → EGP)", exchange_rate_display, "@"),
            ("Total Orders", total_orders, "#,##0"),
            ("Completed Orders", completed_orders, "#,##0"),
            ("Pending Orders", pending_orders, "#,##0"),
            ("Cancelled / Failed Orders", cancelled_orders, "#,##0"),
            ("Total Units Sold", total_units_sold, "#,##0"),
            ("Total Sales Revenue (EGP)", float(gross_revenue), f"#,##0.00 \"{currency}\""),
            ("Total Provider Cost (USD)", float(total_provider_cost_usd), "#,##0.00 \"USD\""),
            ("Total Provider Cost (EGP)", float(total_provider_cost_egp), f"#,##0.00 \"{currency}\""),
            ("Gross Profit (EGP)", float(gross_profit), f"#,##0.00 \"{currency}\""),
            ("Profit Margin", profit_margin, "0.0%"),
            ("Average Order Value (AOV)", float(avg_order_value), f"#,##0.00 \"{currency}\""),
            ("Unique Customers", unique_customers_count, "#,##0"),
        ]

        ws_sum.cell(row=3, column=1, value="Metric").font = header_font
        ws_sum.cell(row=3, column=1).fill = header_fill
        ws_sum.cell(row=3, column=2, value="Value").font = header_font
        ws_sum.cell(row=3, column=2).fill = header_fill

        for idx, (label, val, num_fmt) in enumerate(summary_data, start=4):
            c1 = ws_sum.cell(row=idx, column=1, value=label)
            c1.font = bold_font
            c1.border = cell_border
            c2 = ws_sum.cell(row=idx, column=2, value=val)
            c2.font = regular_font
            c2.number_format = num_fmt
            c2.border = cell_border

        ws_sum.column_dimensions["A"].width = 32
        ws_sum.column_dimensions["B"].width = 38

        # -------------------------------------------------------------
        # Sheet 2 — Orders
        # -------------------------------------------------------------
        ws_orders = wb.create_sheet(title="Orders")
        ws_orders.views.sheetView[0].showGridLines = True

        order_headers = [
            "Order ID",
            "Customer Telegram ID",
            "Customer Name / Username",
            "Product",
            "Platform",
            "Provider",
            "Quantity",
            "Unit Price",
            "Sales Revenue (EGP)",
            "Provider Cost (USD)",
            "Exchange Rate",
            "Provider Cost (EGP)",
            "Gross Profit (EGP)",
            "Profit Margin",
            "Currency",
            "Payment Status",
            "Order Status",
            "Created At",
            "Completed At",
        ]

        ws_orders.append(order_headers)
        for col_num in range(1, len(order_headers) + 1):
            cell = ws_orders.cell(row=1, column=col_num)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center", vertical="center")

        for ord_item in orders:
            user = ord_item.user
            customer_id = user.telegram_user_id if user else (ord_item.user_id or "N/A")
            customer_name_parts = []
            if user:
                if user.first_name:
                    customer_name_parts.append(user.first_name)
                if user.last_name:
                    customer_name_parts.append(user.last_name)
                if user.username:
                    customer_name_parts.append(f"(@{user.username})")
            customer_display = " ".join(customer_name_parts) if customer_name_parts else f"ID: {customer_id}"

            prod_name = ord_item.product.name if ord_item.product else "N/A"
            platform_name = resolve_platform_name(ord_item.product)
            provider_name = resolve_provider_name(ord_item.product)
            payment_status = ord_item.payment.status if ord_item.payment else "N/A"

            created_at_fmt = ord_item.created_at.strftime("%Y-%m-%d %H:%M:%S") if ord_item.created_at else ""
            completed_at_fmt = ""
            if ord_item.fulfilled_at:
                completed_at_fmt = ord_item.fulfilled_at.strftime("%Y-%m-%d %H:%M:%S")
            elif ord_item.payment_confirmed_at:
                completed_at_fmt = ord_item.payment_confirmed_at.strftime("%Y-%m-%d %H:%M:%S")

            qty = ord_item.quantity or 1
            unit_price = float(ord_item.customer_price) if ord_item.customer_price is not None else 0.0
            sales_rev = float(ord_item.customer_amount) if ord_item.customer_amount is not None else 0.0

            # Cost calculations
            cost_egp_val = ord_item.supplier_cost_egp if ord_item.supplier_cost_egp is not None else ord_item.supplier_cost
            cost_egp = float(cost_egp_val) if cost_egp_val is not None else 0.0

            cost_usd_unit = ord_item.supplier_cost_usdt
            rate_val = ord_item.exchange_rate_snapshot

            if cost_usd_unit is not None:
                cost_usd = float(cost_usd_unit * qty)
            elif rate_val is not None and rate_val > Decimal("0") and cost_egp > 0:
                cost_usd = float(Decimal(str(cost_egp)) / rate_val)
            else:
                cost_usd = "N/A"

            rate_display = float(rate_val) if rate_val is not None else "N/A"

            # Gross profit & margin (completed sales only)
            if ord_item.status == OrderStatus.FULFILLED.value:
                profit_val = float(Decimal(str(sales_rev)) - Decimal(str(cost_egp)))
                margin_val = (profit_val / sales_rev) if sales_rev > 0 else 0.0
            else:
                profit_val = 0.0
                margin_val = 0.0

            row_values = [
                ord_item.internal_order_id or f"ORD-{ord_item.id}",
                customer_id,
                customer_display,
                prod_name,
                platform_name,
                provider_name,
                qty,
                unit_price,
                sales_rev,
                cost_usd,
                rate_display,
                cost_egp,
                profit_val,
                margin_val,
                ord_item.currency or currency,
                payment_status,
                ord_item.status,
                created_at_fmt,
                completed_at_fmt,
            ]
            ws_orders.append(row_values)

            curr_row = ws_orders.max_row
            ws_orders.cell(row=curr_row, column=7).number_format = "#,##0"        # Quantity
            ws_orders.cell(row=curr_row, column=8).number_format = "#,##0.00"     # Unit Price
            ws_orders.cell(row=curr_row, column=9).number_format = "#,##0.00"     # Sales Revenue
            if isinstance(cost_usd, (int, float)):
                ws_orders.cell(row=curr_row, column=10).number_format = "#,##0.00" # Provider Cost USD
            if isinstance(rate_display, (int, float)):
                ws_orders.cell(row=curr_row, column=11).number_format = "#,##0.00" # Exchange Rate
            ws_orders.cell(row=curr_row, column=12).number_format = "#,##0.00"    # Provider Cost EGP
            ws_orders.cell(row=curr_row, column=13).number_format = "#,##0.00"    # Gross Profit EGP
            ws_orders.cell(row=curr_row, column=14).number_format = "0.0%"        # Profit Margin

            for c_idx in range(1, len(row_values) + 1):
                c = ws_orders.cell(row=curr_row, column=c_idx)
                c.font = regular_font
                c.border = cell_border

        ws_orders.freeze_panes = "A2"
        if ws_orders.max_row > 1:
            ws_orders.auto_filter.ref = ws_orders.dimensions

        self._autofit_columns(ws_orders)

        # -------------------------------------------------------------
        # Sheet 3 — Products
        # -------------------------------------------------------------
        ws_products = wb.create_sheet(title="Products")
        ws_products.views.sheetView[0].showGridLines = True

        prod_headers = [
            "Product ID",
            "Product Name",
            "Platform",
            "Provider",
            "Price",
            "Currency",
            "Provider Cost (USD)",
            "Provider Cost (EGP)",
            "Units Sold",
            "Total Revenue",
            "Total Provider Cost (USD)",
            "Total Provider Cost (EGP)",
            "Gross Profit",
            "Profit Margin",
            "Visibility / Status",
            "Created At",
        ]

        ws_products.append(prod_headers)
        for col_num in range(1, len(prod_headers) + 1):
            cell = ws_products.cell(row=1, column=col_num)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center", vertical="center")

        for prod in products:
            stats = product_sales.get(prod.id, {
                "units": 0,
                "revenue": Decimal("0.00"),
                "cost_usd": Decimal("0.00"),
                "cost_egp": Decimal("0.00"),
                "profit": Decimal("0.00"),
            })
            platform_name = resolve_platform_name(prod)
            provider_name = resolve_provider_name(prod)

            # Product current unit provider cost in USD & EGP
            meta = prod.product_metadata or {}
            unit_cost_usd_raw = meta.get("supplier_source_cost_usdt") or meta.get("supplier_source_cost")
            unit_cost_usd = float(Decimal(str(unit_cost_usd_raw))) if unit_cost_usd_raw is not None else 0.0
            unit_cost_egp = float(prod.supplier_cost) if prod.supplier_cost is not None else 0.0

            rev = stats["revenue"]
            profit = stats["profit"]
            margin = float(profit / rev) if rev > Decimal("0") else 0.0

            status_tags = []
            if not prod.is_active:
                status_tags.append("Inactive")
            elif not prod.store_visible:
                status_tags.append("Hidden")
            else:
                status_tags.append("Visible")

            if not prod.availability:
                status_tags.append("Supplier Out of Stock")

            visibility_status = ", ".join(status_tags)
            created_at_fmt = prod.created_at.strftime("%Y-%m-%d %H:%M:%S") if prod.created_at else ""

            row_values = [
                prod.id,
                prod.name,
                platform_name,
                provider_name,
                float(prod.customer_price) if prod.customer_price is not None else 0.0,
                prod.currency or currency,
                unit_cost_usd,
                unit_cost_egp,
                stats["units"],
                float(rev),
                float(stats["cost_usd"]),
                float(stats["cost_egp"]),
                float(profit),
                margin,
                visibility_status,
                created_at_fmt,
            ]
            ws_products.append(row_values)

            curr_row = ws_products.max_row
            ws_products.cell(row=curr_row, column=5).number_format = "#,##0.00"   # Price
            ws_products.cell(row=curr_row, column=7).number_format = "#,##0.00"   # Provider Cost USD
            ws_products.cell(row=curr_row, column=8).number_format = "#,##0.00"   # Provider Cost EGP
            ws_products.cell(row=curr_row, column=9).number_format = "#,##0"      # Units Sold
            ws_products.cell(row=curr_row, column=10).number_format = "#,##0.00"  # Total Revenue
            ws_products.cell(row=curr_row, column=11).number_format = "#,##0.00"  # Total Provider Cost USD
            ws_products.cell(row=curr_row, column=12).number_format = "#,##0.00"  # Total Provider Cost EGP
            ws_products.cell(row=curr_row, column=13).number_format = "#,##0.00"  # Gross Profit
            ws_products.cell(row=curr_row, column=14).number_format = "0.0%"      # Profit Margin

            for c_idx in range(1, len(row_values) + 1):
                c = ws_products.cell(row=curr_row, column=c_idx)
                c.font = regular_font
                c.border = cell_border

        ws_products.freeze_panes = "A2"
        if ws_products.max_row > 1:
            ws_products.auto_filter.ref = ws_products.dimensions

        self._autofit_columns(ws_products)

        # -------------------------------------------------------------
        # Sheet 4 — Product Performance
        # -------------------------------------------------------------
        ws_perf = wb.create_sheet(title="Product Performance")
        ws_perf.views.sheetView[0].showGridLines = True

        perf_headers = [
            "Rank",
            "Product",
            "Platform",
            "Provider",
            "Units Sold",
            "Revenue",
            "Provider Cost (USD)",
            "Provider Cost (EGP)",
            "Gross Profit",
            "Profit Margin",
            "% of Total Revenue",
            "% of Total Profit",
        ]

        ws_perf.append(perf_headers)
        for col_num in range(1, len(perf_headers) + 1):
            cell = ws_perf.cell(row=1, column=col_num)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center", vertical="center")

        # Sort products by revenue descending, then units sold descending, then profit descending
        sorted_products = sorted(
            products,
            key=lambda p: (
                product_sales.get(p.id, {}).get("revenue", Decimal("0.00")),
                product_sales.get(p.id, {}).get("units", 0),
                product_sales.get(p.id, {}).get("profit", Decimal("0.00")),
            ),
            reverse=True,
        )

        for rank, prod in enumerate(sorted_products, start=1):
            stats = product_sales.get(prod.id, {
                "units": 0,
                "revenue": Decimal("0.00"),
                "cost_usd": Decimal("0.00"),
                "cost_egp": Decimal("0.00"),
                "profit": Decimal("0.00"),
            })
            rev = stats["revenue"]
            units = stats["units"]
            cost_usd = stats["cost_usd"]
            cost_egp = stats["cost_egp"]
            profit = stats["profit"]
            margin = float(profit / rev) if rev > Decimal("0") else 0.0

            platform_name = resolve_platform_name(prod)
            provider_name = resolve_provider_name(prod)

            pct_of_total_rev = float(rev / gross_revenue) if gross_revenue > Decimal("0") else 0.0
            pct_of_total_profit = float(profit / gross_profit) if gross_profit > Decimal("0") else 0.0

            row_values = [
                rank,
                prod.name,
                platform_name,
                provider_name,
                units,
                float(rev),
                float(cost_usd),
                float(cost_egp),
                float(profit),
                margin,
                pct_of_total_rev,
                pct_of_total_profit,
            ]
            ws_perf.append(row_values)

            curr_row = ws_perf.max_row
            ws_perf.cell(row=curr_row, column=1).number_format = "#,##0"        # Rank
            ws_perf.cell(row=curr_row, column=5).number_format = "#,##0"        # Units Sold
            ws_perf.cell(row=curr_row, column=6).number_format = "#,##0.00"     # Revenue
            ws_perf.cell(row=curr_row, column=7).number_format = "#,##0.00"     # Provider Cost USD
            ws_perf.cell(row=curr_row, column=8).number_format = "#,##0.00"     # Provider Cost EGP
            ws_perf.cell(row=curr_row, column=9).number_format = "#,##0.00"     # Gross Profit
            ws_perf.cell(row=curr_row, column=10).number_format = "0.0%"        # Profit Margin
            ws_perf.cell(row=curr_row, column=11).number_format = "0.0%"        # % of Total Revenue
            ws_perf.cell(row=curr_row, column=12).number_format = "0.0%"        # % of Total Profit

            for c_idx in range(1, len(row_values) + 1):
                c = ws_perf.cell(row=curr_row, column=c_idx)
                c.font = regular_font
                c.border = cell_border

        ws_perf.freeze_panes = "A2"
        if ws_perf.max_row > 1:
            ws_perf.auto_filter.ref = ws_perf.dimensions

        self._autofit_columns(ws_perf)

        return wb

    @staticmethod
    def _autofit_columns(ws: openpyxl.worksheet.worksheet.Worksheet, min_width: int = 12, max_width: int = 45) -> None:
        """Dynamically adjust column widths based on cell content length."""
        for col in ws.columns:
            max_len = 0
            col_letter = get_column_letter(col[0].column)
            for cell in col:
                val = cell.value
                if val is not None:
                    lines = str(val).split("\n")
                    line_len = max(len(line) for line in lines)
                    if line_len > max_len:
                        max_len = line_len
            ws.column_dimensions[col_letter].width = max(min(max_len + 4, max_width), min_width)
