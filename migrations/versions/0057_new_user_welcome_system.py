"""Add New User Welcome configuration table and customer welcome seen flag.

Revision ID: 0057_new_user_welcome_system
Revises: 0056_payout_attempt_binance_order_id
Create Date: 2026-10-02

Modifies:
    - users:
        - add new_user_welcome_seen BOOLEAN NOT NULL DEFAULT FALSE
        - initialize existing users with new_user_welcome_seen = TRUE so existing
          customers never receive the welcome message unexpectedly.
Creates:
    - new_user_welcome_configs:
        - singleton configuration table storing welcome toggle, message HTML,
          media reference, and optional action buttons.
        - seeds canonical initial default content (is_enabled = FALSE).
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0057_new_user_welcome_system"
down_revision = "0056_payout_attempt_binance_order_id"
branch_labels = None
depends_on = None

DEFAULT_WELCOME_MESSAGE: str = (
    "💳 <b>أكتر من حد سألنا طريقة الدفع بتتم إزاي؟</b> 👀\n\n"
    "عشان تكون الخطوات واضحة للجميع، دي طريقة الدفع بالتفصيل في الصورة 👆\n\n"
    "<b>باختصار:</b>\n\n"
    "1️⃣ افتح الـ <b>Store</b> واختار المنتج.\n\n"
    "2️⃣ حدد الكمية واضغط <b>Proceed to Payment</b>.\n\n"
    "3️⃣ اختار المحفظة واكتب رقمها، ثم اضغط <b>Confirm &amp; Request Payment</b>.\n\n"
    "4️⃣ هتوصلك رسالة <b>طلب سحب</b> على رقم المحفظة.\n\n"
    "5️⃣ اطلب <code>*9*1#</code> من نفس خط المحفظة.\n\n"
    "6️⃣ أدخل <b>الرقم السري للمحفظة</b> لتأكيد العملية.\n\n"
    "7️⃣ بعد نجاح الدفع، انتظر تأكيد الطلب واستلام المنتج تلقائيا. ⚡\n\n"
    "<i>بيتم سحب ثمن المنتج + 5ج رسوم عملية السحب</i>\n\n"
    "⚠️ <b>مهم:</b>\n"
    "متشاركش الرقم السري للمحفظة مع أي شخص، ولو تم خصم المبلغ بالفعل متدفعش مرة تانية.\n\n"
    "📌 <b>الصورة فوق فيها الخطوات بالترتيب وبالتفصيل.</b>"
)

DEFAULT_WELCOME_IMAGE: str = "/uploads/subzone_welcome_default.webp"


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    # 1. Add new_user_welcome_seen to users table
    if "users" in existing_tables:
        cols = {col["name"] for col in inspector.get_columns("users")}
        if "new_user_welcome_seen" not in cols:
            with op.batch_alter_table("users") as batch_op:
                batch_op.add_column(
                    sa.Column(
                        "new_user_welcome_seen",
                        sa.Boolean(),
                        server_default=sa.false(),
                        nullable=False,
                    )
                )
            # CRITICAL: Existing users MUST NOT receive the welcome message retroactively.
            # Mark all existing user records as seen = TRUE.
            users_table = sa.table(
                "users",
                sa.column("new_user_welcome_seen", sa.Boolean),
            )
            conn.execute(users_table.update().values(new_user_welcome_seen=True))

    # 2. Create new_user_welcome_configs singleton table
    if "new_user_welcome_configs" not in existing_tables:
        op.create_table(
            "new_user_welcome_configs",
            sa.Column("id", sa.Integer(), nullable=False, primary_key=True),
            sa.Column(
                "is_enabled",
                sa.Boolean(),
                server_default=sa.false(),
                nullable=False,
            ),
            sa.Column("message_text", sa.Text(), nullable=False),
            sa.Column("image_url", sa.String(500), nullable=True),
            sa.Column("button_text", sa.String(100), nullable=True),
            sa.Column("button_url", sa.String(500), nullable=True),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("CURRENT_TIMESTAMP"),
                nullable=False,
            ),
            sa.Column(
                "updated_at",
                sa.DateTime(timezone=True),
                server_default=sa.text("CURRENT_TIMESTAMP"),
                nullable=False,
            ),
            sa.Column(
                "updated_by",
                sa.String(255),
                server_default="system",
                nullable=False,
            ),
            sa.PrimaryKeyConstraint("id"),
        )

        # Seed singleton configuration row with initial default content
        welcome_table = sa.table(
            "new_user_welcome_configs",
            sa.column("id", sa.Integer),
            sa.column("is_enabled", sa.Boolean),
            sa.column("message_text", sa.Text),
            sa.column("image_url", sa.String),
            sa.column("button_text", sa.String),
            sa.column("button_url", sa.String),
            sa.column("updated_by", sa.String),
        )
        op.bulk_insert(
            welcome_table,
            [
                {
                    "id": 1,
                    "is_enabled": False,
                    "message_text": DEFAULT_WELCOME_MESSAGE,
                    "image_url": DEFAULT_WELCOME_IMAGE,
                    "button_text": None,
                    "button_url": None,
                    "updated_by": "system",
                }
            ],
        )


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    existing_tables = set(inspector.get_table_names())

    if "new_user_welcome_configs" in existing_tables:
        op.drop_table("new_user_welcome_configs")

    if "users" in existing_tables:
        cols = {col["name"] for col in inspector.get_columns("users")}
        if "new_user_welcome_seen" in cols:
            with op.batch_alter_table("users") as batch_op:
                batch_op.drop_column("new_user_welcome_seen")
