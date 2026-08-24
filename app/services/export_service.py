"""app/services/export_service.py

Excel export service for Subzone Telegram Store Bot.
Generates multi-sheet .xlsx workbooks containing sales summaries, orders history,
product metrics, and performance rankings for store administrators.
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
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from ..config import Settings
from ..models import Order, Payment, Product, Provider, User
from ..pricing import money
from ..state_machine import OrderStatus
from ..telegram_icons import normalize_platform_name

logger = logging.getLogger(__name__)


class ExportFilterError(ValueError):
    """Raised when date filters are invalid or malformed."""
    pass


def resolve_platform_name(product: Product) -> str:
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
            - gross_revenue: total revenue Decimal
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
        unique_customer_ids: set[int] = set()

        # Product sales accumulator: product_id -> {"units": int, "revenue": Decimal}
        product_sales: dict[int, dict[str, Any]] = {
            p.id: {"units": 0, "revenue": Decimal("0.00")} for p in products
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

            if ord_item.status == completed_status:
                completed_orders_count += 1
                units = ord_item.quantity or 0
                amount = ord_item.customer_amount or Decimal("0.00")
                total_units_sold += units
                gross_revenue += amount

                if ord_item.product_id in product_sales:
                    product_sales[ord_item.product_id]["units"] += units
                    product_sales[ord_item.product_id]["revenue"] += amount
                else:
                    # In case product was deleted or unlisted
                    product_sales[ord_item.product_id] = {
                        "units": units,
                        "revenue": amount,
                    }
            elif ord_item.status in cancelled_statuses:
                cancelled_orders_count += 1
            else:
                pending_orders_count += 1

        gross_revenue = money(gross_revenue)
        avg_order_value = (
            money(gross_revenue / Decimal(completed_orders_count))
            if completed_orders_count > 0
            else Decimal("0.00")
        )
        unique_customers_count = len(unique_customer_ids)
        currency = self.settings.default_currency or "EGP"

        # 4. Build Workbook using openpyxl
        wb = self._create_workbook(
            period_label=period_label,
            total_orders=total_orders_count,
            completed_orders=completed_orders_count,
            pending_orders=pending_orders_count,
            cancelled_orders=cancelled_orders_count,
            total_units_sold=total_units_sold,
            gross_revenue=gross_revenue,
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
            "currency": currency,
        }

    def _create_workbook(
        self,
        *,
        period_label: str,
        total_orders: int,
        completed_orders: int,
        pending_orders: int,
        cancelled_orders: int,
        total_units_sold: int,
        gross_revenue: Decimal,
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
        sub_header_fill = PatternFill(start_color="D9E1F2", end_color="D9E1F2", fill_type="solid")
        sub_header_font = Font(name="Calibri", size=11, bold=True, color="1F4E79")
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
            ("Total Orders", total_orders, "#,##0"),
            ("Completed Orders", completed_orders, "#,##0"),
            ("Pending Orders", pending_orders, "#,##0"),
            ("Cancelled / Failed Orders", cancelled_orders, "#,##0"),
            ("Total Units Sold", total_units_sold, "#,##0"),
            ("Gross Revenue", float(gross_revenue), f"#,##0.00 \"{currency}\""),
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

        ws_sum.column_dimensions["A"].width = 30
        ws_sum.column_dimensions["B"].width = 35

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
            "Quantity",
            "Unit Price",
            "Total Price",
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
            # Customer presentation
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
            platform_name = resolve_platform_name(ord_item.product) if ord_item.product else "N/A"
            payment_status = ord_item.payment.status if ord_item.payment else "N/A"

            created_at_fmt = ord_item.created_at.strftime("%Y-%m-%d %H:%M:%S") if ord_item.created_at else ""
            completed_at_fmt = ""
            if ord_item.fulfilled_at:
                completed_at_fmt = ord_item.fulfilled_at.strftime("%Y-%m-%d %H:%M:%S")
            elif ord_item.payment_confirmed_at:
                completed_at_fmt = ord_item.payment_confirmed_at.strftime("%Y-%m-%d %H:%M:%S")

            row_values = [
                ord_item.internal_order_id or f"ORD-{ord_item.id}",
                customer_id,
                customer_display,
                prod_name,
                platform_name,
                ord_item.quantity,
                float(ord_item.customer_price) if ord_item.customer_price is not None else 0.0,
                float(ord_item.customer_amount) if ord_item.customer_amount is not None else 0.0,
                ord_item.currency or currency,
                payment_status,
                ord_item.status,
                created_at_fmt,
                completed_at_fmt,
            ]
            ws_orders.append(row_values)

            # Apply row formatting
            curr_row = ws_orders.max_row
            ws_orders.cell(row=curr_row, column=6).number_format = "#,##0"
            ws_orders.cell(row=curr_row, column=7).number_format = "#,##0.00"
            ws_orders.cell(row=curr_row, column=8).number_format = "#,##0.00"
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
            "Price",
            "Currency",
            "Units Sold",
            "Revenue",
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
            stats = product_sales.get(prod.id, {"units": 0, "revenue": Decimal("0.00")})
            platform_name = resolve_platform_name(prod)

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
                float(prod.customer_price) if prod.customer_price is not None else 0.0,
                prod.currency or currency,
                stats["units"],
                float(stats["revenue"]),
                visibility_status,
                created_at_fmt,
            ]
            ws_products.append(row_values)

            curr_row = ws_products.max_row
            ws_products.cell(row=curr_row, column=4).number_format = "#,##0.00"
            ws_products.cell(row=curr_row, column=6).number_format = "#,##0"
            ws_products.cell(row=curr_row, column=7).number_format = "#,##0.00"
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
            "Units Sold",
            "Revenue",
            "% of Total Revenue",
        ]

        ws_perf.append(perf_headers)
        for col_num in range(1, len(perf_headers) + 1):
            cell = ws_perf.cell(row=1, column=col_num)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center", vertical="center")

        # Sort products by revenue descending, then units sold descending
        sorted_products = sorted(
            products,
            key=lambda p: (
                product_sales.get(p.id, {}).get("revenue", Decimal("0.00")),
                product_sales.get(p.id, {}).get("units", 0),
            ),
            reverse=True,
        )

        for rank, prod in enumerate(sorted_products, start=1):
            stats = product_sales.get(prod.id, {"units": 0, "revenue": Decimal("0.00")})
            rev = stats["revenue"]
            units = stats["units"]
            platform_name = resolve_platform_name(prod)

            pct_of_total = float(rev / gross_revenue) if gross_revenue > 0 else 0.0

            row_values = [
                rank,
                prod.name,
                platform_name,
                units,
                float(rev),
                pct_of_total,
            ]
            ws_perf.append(row_values)

            curr_row = ws_perf.max_row
            ws_perf.cell(row=curr_row, column=1).number_format = "#,##0"
            ws_perf.cell(row=curr_row, column=4).number_format = "#,##0"
            ws_perf.cell(row=curr_row, column=5).number_format = "#,##0.00"
            ws_perf.cell(row=curr_row, column=6).number_format = "0.0%"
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
                    # Treat multiline content by taking longest line
                    lines = str(val).split("\n")
                    line_len = max(len(line) for line in lines)
                    if line_len > max_len:
                        max_len = line_len
            ws.column_dimensions[col_letter].width = max(min(max_len + 4, max_width), min_width)
