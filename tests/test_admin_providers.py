from __future__ import annotations

from decimal import Decimal
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from app.db import get_db
from app.main import app
from app.models import AdminUser, Provider
from app.services.admin_auth import hash_password


@pytest.fixture()
def test_admin(db):
    admin = AdminUser(
        username="testprovadmin",
        password_hash=hash_password("SecretProv123!"),
        role="superadmin",
        is_active=True,
    )
    db.add(admin)
    db.commit()
    db.refresh(admin)
    return admin


@pytest.fixture()
def client(db) -> TestClient:
    def _override_get_db():
        yield db

    app.dependency_overrides[get_db] = _override_get_db
    test_client = TestClient(app, base_url="http://localhost:8000")
    yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def auth_client(client, test_admin):
    resp = client.post(
        "/api/v1/admin/auth/login",
        json={"username": "testprovadmin", "password": "SecretProv123!"},
    )
    assert resp.status_code == 200
    return client


@pytest.fixture()
def seed_providers(db):
    p1 = Provider(slug="insightx", name="InsightX Store", is_active=True)
    p2 = Provider(slug="reseller", name="Reseller API", is_active=True)
    db.add_all([p1, p2])
    db.commit()
    return p1, p2


class TestAdminProviderWallets:
    def test_wallets_requires_auth(self, client):
        resp = client.get("/api/v1/admin/providers/wallets")
        assert resp.status_code == 401

    def test_wallets_success_both_providers(self, auth_client, seed_providers, monkeypatch):
        from app.config import Settings
        monkeypatch.setattr(Settings, "supplier_is_configured", lambda self: True)
        monkeypatch.setattr(Settings, "reseller_is_configured", lambda self: True)

        with patch("app.providers.insightx.InsightXProvider.get_balance") as mock_ix, \
             patch("app.providers.reseller.ResellerAPIProvider.get_balance") as mock_res:
            mock_ix.return_value = {"balance": Decimal("150.25"), "balance_usdt": "150.25", "currency": "USDT"}
            mock_res.return_value = {"balance": "42.50", "currency": "RESELLER_NATIVE"}

            resp = auth_client.get("/api/v1/admin/providers/wallets?force_refresh=true")
            assert resp.status_code == 200
            data = resp.json()

            assert "wallets" in data
            assert len(data["wallets"]) == 2

            ix = next(w for w in data["wallets"] if w["slug"] == "insightx")
            assert ix["status"] == "ok"
            assert ix["configured"] is True
            assert Decimal(str(ix["balance"])) == Decimal("150.25")
            assert ix["currency"] == "USDT"
            assert ix["error_message"] is None

            res = next(w for w in data["wallets"] if w["slug"] == "reseller")
            assert res["status"] == "ok"
            assert res["configured"] is True
            assert Decimal(str(res["balance"])) == Decimal("42.50")
            assert res["currency"] == "USD"
            assert res["error_message"] is None

    def test_wallets_egp_conversion(self, auth_client, seed_providers, monkeypatch):
        from app.config import Settings, get_settings
        settings = get_settings()
        monkeypatch.setattr(Settings, "supplier_is_configured", lambda self: True)
        monkeypatch.setattr(Settings, "reseller_is_configured", lambda self: True)
        monkeypatch.setattr(settings, "insightx_usdt_to_customer_rate", 50.0)
        monkeypatch.setattr(settings, "reseller_api_unit_price_egp_rate", 48.0)

        with patch("app.providers.insightx.InsightXProvider.get_balance") as mock_ix, \
             patch("app.providers.reseller.ResellerAPIProvider.get_balance") as mock_res:
            mock_ix.return_value = {"balance": Decimal("100.00"), "currency": "USDT"}
            mock_res.return_value = {"balance": "50.00", "currency": "RESELLER_NATIVE"}

            resp = auth_client.get("/api/v1/admin/providers/wallets?force_refresh=true")
            assert resp.status_code == 200
            data = resp.json()

            ix = next(w for w in data["wallets"] if w["slug"] == "insightx")
            assert Decimal(str(ix["balance_egp"])) == Decimal("5000.00")
            assert Decimal(str(ix["rate_to_egp"])) == Decimal("50.00")

            res = next(w for w in data["wallets"] if w["slug"] == "reseller")
            assert Decimal(str(res["balance_egp"])) == Decimal("2400.00")
            assert Decimal(str(res["rate_to_egp"])) == Decimal("48.00")

    def test_wallets_partial_failure_does_not_crash(self, auth_client, seed_providers, monkeypatch):
        from app.config import Settings
        monkeypatch.setattr(Settings, "supplier_is_configured", lambda self: True)
        monkeypatch.setattr(Settings, "reseller_is_configured", lambda self: True)

        with patch("app.providers.insightx.InsightXProvider.get_balance") as mock_ix, \
             patch("app.providers.reseller.ResellerAPIProvider.get_balance") as mock_res:
            mock_ix.side_effect = RuntimeError("InsightX API is down")
            mock_res.return_value = {"balance": "88.00", "currency": "RESELLER_NATIVE"}

            resp = auth_client.get("/api/v1/admin/providers/wallets?force_refresh=true")
            assert resp.status_code == 200
            data = resp.json()

            ix = next(w for w in data["wallets"] if w["slug"] == "insightx")
            assert ix["status"] == "error"
            assert ix["configured"] is True
            assert ix["balance"] is None
            assert ix["error_message"] == "RuntimeError"

            res = next(w for w in data["wallets"] if w["slug"] == "reseller")
            assert res["status"] == "ok"
            assert Decimal(str(res["balance"])) == Decimal("88.00")

    def test_wallets_unconfigured_provider(self, auth_client, seed_providers, monkeypatch):
        from app.config import Settings
        monkeypatch.setattr(Settings, "supplier_is_configured", lambda self: False)
        monkeypatch.setattr(Settings, "reseller_is_configured", lambda self: True)

        with patch("app.providers.reseller.ResellerAPIProvider.get_balance") as mock_res:
            mock_res.return_value = {"balance": "10.00", "currency": "RESELLER_NATIVE"}

            resp = auth_client.get("/api/v1/admin/providers/wallets?force_refresh=true")
            assert resp.status_code == 200
            data = resp.json()

            ix = next(w for w in data["wallets"] if w["slug"] == "insightx")
            assert ix["status"] == "unconfigured"
            assert ix["configured"] is False
            assert ix["balance"] is None

            res = next(w for w in data["wallets"] if w["slug"] == "reseller")
            assert res["status"] == "ok"
