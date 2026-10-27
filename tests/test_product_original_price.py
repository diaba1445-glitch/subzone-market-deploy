from __future__ import annotations

from decimal import Decimal
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import get_settings
from app.db import get_db
from app.main import app
from app.models import AdminAuditLog, AdminUser, Product, Provider
from app.pricing import money
from app.services.catalog import resolve_final_price


def _create_mock_admin(db) -> AdminUser:
    admin = AdminUser(
        username="test_admin_pricing",
        password_hash="mock_hash",
        telegram_user_id=777888999,
        is_active=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


def _create_mock_provider(db) -> Provider:
    provider = db.get(Provider, 1)
    if not provider:
        provider = Provider(
            id=1,
            slug="insightx",
            name="InsightX",
            is_active=True,
        )
        db.add(provider)
        db.commit()
        db.refresh(provider)
    return provider


def test_product_original_price_model_property(db):
    """Test model-level original_price property parsing and safety guards."""
    p = Product(
        provider_id=1,
        supplier_product_id="test-prop-1",
        name="Adobe Express Premium",
        supplier_cost=Decimal("0.50"),
        customer_price=Decimal("1.00"),
        product_metadata={},
    )
    assert p.original_price is None

    p.product_metadata = {"original_price": "99.99"}
    assert p.original_price == Decimal("99.99")

    # Positive integer string
    p.product_metadata = {"original_price": "100"}
    assert p.original_price == Decimal("100")

    # Zero or negative values should safely yield None
    p.product_metadata = {"original_price": "0"}
    assert p.original_price is None
    p.product_metadata = {"original_price": "-50.00"}
    assert p.original_price is None

    # Invalid string should safely yield None
    p.product_metadata = {"original_price": "invalid_number"}
    assert p.original_price is None


def test_admin_create_and_update_product_original_price(db, settings):
    """Test Admin API creation, update, clearing, and audit logging of original_price."""
    admin = _create_mock_admin(db)
    _create_mock_provider(db)

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: settings
    from app.admin_dependencies import get_current_admin
    app.dependency_overrides[get_current_admin] = lambda: admin

    try:
        client = TestClient(app, base_url="http://localhost:8000")

        # 1. Create product with original_price = 99.99 and customer_price = 1.00
        create_payload = {
            "name": "Adobe Express Premium (Individual) 12mon Link",
            "supplier_cost": 0.50,
            "customer_price": 1.00,
            "original_price": 99.99,
            "store_visible": True,
            "is_active": True,
        }
        res_create = client.post("/api/v1/admin/products", json=create_payload)
        assert res_create.status_code == 201, res_create.text
        data = res_create.json()
        product_id = data["id"]
        assert Decimal(str(data["customer_price"])) == Decimal("1.00")
        assert Decimal(str(data["original_price"])) == Decimal("99.99")

        # Verify audit log
        audit = db.scalar(
            select(AdminAuditLog)
            .where(AdminAuditLog.resource_id == str(product_id), AdminAuditLog.action == "PRODUCT_CREATED")
        )
        assert audit is not None
        assert audit.details.get("original_price") == "99.99"

        # 2. Update product original_price to 120.00
        update_payload = {"original_price": 120.00}
        res_update = client.patch(f"/api/v1/admin/products/{product_id}", json=update_payload)
        assert res_update.status_code == 200, res_update.text
        updated_data = res_update.json()
        assert Decimal(str(updated_data["original_price"])) == Decimal("120.00")

        # 3. Clear original_price using clear_original_price=True
        clear_payload = {"clear_original_price": True}
        res_clear = client.patch(f"/api/v1/admin/products/{product_id}", json=clear_payload)
        assert res_clear.status_code == 200, res_clear.text
        cleared_data = res_clear.json()
        assert cleared_data["original_price"] is None

        # 4. Re-set and clear via original_price = 0
        client.patch(f"/api/v1/admin/products/{product_id}", json={"original_price": 50.00})
        res_clear_zero = client.patch(f"/api/v1/admin/products/{product_id}", json={"original_price": 0})
        assert res_clear_zero.status_code == 200
        assert res_clear_zero.json()["original_price"] is None

    finally:
        app.dependency_overrides.clear()


def test_customer_market_api_original_price_and_invariants(db, settings):
    """Test that customer market endpoints return original_price and financial invariants hold."""
    _create_mock_provider(db)

    # Seed product with customer_price = 1.00 and original_price = 99.99
    product = Product(
        provider_id=1,
        supplier_product_id="adobe-express-1",
        name="Adobe Express Premium (Individual) 12mon Link",
        supplier_cost=Decimal("0.50"),
        customer_price=Decimal("1.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
        product_metadata={"original_price": "99.99"},
    )
    db.add(product)
    db.commit()
    db.refresh(product)

    # Invariant: resolve_final_price MUST be server-authoritative customer_price, not original_price
    effective_selling_price = resolve_final_price(product)
    assert effective_selling_price == Decimal("1.00")
    assert effective_selling_price != product.original_price

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: settings

    try:
        client = TestClient(app, base_url="http://localhost:8000")

        # 1. Test /api/v1/market/products list
        res_list = client.get("/api/v1/market/products")
        assert res_list.status_code == 200, res_list.text
        items = res_list.json()
        matching = [item for item in items if item["id"] == product.id]
        assert len(matching) == 1
        item_data = matching[0]
        assert Decimal(str(item_data["price"])) == Decimal("1.00")
        assert Decimal(str(item_data["original_price"])) == Decimal("99.99")

        # 2. Test /api/v1/market/products/{id} detail
        res_detail = client.get(f"/api/v1/market/products/{product.id}")
        assert res_detail.status_code == 200, res_detail.text
        detail_data = res_detail.json()
        assert Decimal(str(detail_data["price"])) == Decimal("1.00")
        assert Decimal(str(detail_data["original_price"])) == Decimal("99.99")

    finally:
        app.dependency_overrides.clear()


def test_admin_list_products_stock_override_frozen_dataclass_safety(db, settings):
    """Test GET /api/v1/admin/products safely applies stock_override without FrozenInstanceError."""
    admin = _create_mock_admin(db)
    _create_mock_provider(db)

    product = Product(
        provider_id=1,
        supplier_product_id="test-override-prod",
        name="Test Overridden Stock Product",
        supplier_cost=Decimal("0.50"),
        customer_price=Decimal("1.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
        product_metadata={"stock_override": 15},
    )
    db.add(product)
    db.commit()
    db.refresh(product)

    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_settings] = lambda: settings
    from app.admin_dependencies import get_current_admin
    app.dependency_overrides[get_current_admin] = lambda: admin

    try:
        client = TestClient(app, base_url="http://localhost:8000")
        res = client.get("/api/v1/admin/products?page=1&page_size=100&sort_by=display_order&sort_dir=asc")
        assert res.status_code == 200, res.text
        data = res.json()
        items = data["items"]
        matching = [item for item in items if item["id"] == product.id]
        assert len(matching) == 1
        item_data = matching[0]
        assert item_data["stock_override"] == 15
        assert item_data["stock"] == 15
        assert item_data["purchasable_quantity"] == 15
    finally:
        app.dependency_overrides.clear()

