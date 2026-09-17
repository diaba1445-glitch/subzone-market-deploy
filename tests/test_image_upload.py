from __future__ import annotations

import io
import os
from pathlib import Path
from decimal import Decimal
import pytest
from unittest.mock import patch
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.config import Settings
from app.db import get_db
from app.main import app, public_rate_limiter, admin_api_rate_limiter, login_rate_limiter
from app.models import AdminUser, Product, Category, User, UserWallet, WalletTransaction
from app.services.admin_auth import hash_password


@pytest.fixture(autouse=True)
def reset_rate_limiters():
    public_rate_limiter.reset()
    admin_api_rate_limiter.reset()
    login_rate_limiter.reset()
    yield
    public_rate_limiter.reset()
    admin_api_rate_limiter.reset()
    login_rate_limiter.reset()


@pytest.fixture()
def test_admin(db) -> AdminUser:
    admin = db.scalar(select(AdminUser).where(AdminUser.username == "uploadadmin"))
    if not admin:
        admin = AdminUser(
            username="uploadadmin",
            email="uploadadmin@example.com",
            password_hash=hash_password("SecretUpload123!"),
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
    csrf = client.get("/api/v1/admin/auth/csrf").json()["csrf_token"]
    resp = client.post(
        "/api/v1/admin/auth/login",
        json={"username": "uploadadmin", "password": "SecretUpload123!"},
    )
    assert resp.status_code == 200
    csrf_cookie = client.cookies.get("subzone_csrf_token")
    client._csrf = csrf_cookie or csrf
    return client


def _h(client) -> dict:
    return {"X-CSRF-Token": getattr(client, "_csrf", "")}


# Minimal valid image byte headers
PNG_HEADER = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15c4"
JPEG_HEADER = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xdb"
WEBP_HEADER = b"RIFF\x1a\x00\x00\x00WEBPVP8 \x0e\x00\x00\x00\x30\x01\x00\x9d\x01\x2a\x01\x00\x01\x00"


def test_valid_image_uploads(auth_client):
    """Test valid PNG, JPEG, and WebP uploads succeed, store to disk, and are statically retrievable."""
    # 1. PNG
    png_file = ("test.png", io.BytesIO(PNG_HEADER), "image/png")
    resp = auth_client.post("/api/v1/admin/upload/image", files={"file": png_file}, headers=_h(auth_client))
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["url"].startswith("/uploads/")
    assert data["url"].endswith(".png")
    assert data["filename"].endswith(".png")
    assert data["size"] == len(PNG_HEADER)

    # Verify file exists on disk
    upload_path = Path("uploads") / data["filename"]
    assert upload_path.exists()
    assert upload_path.read_bytes() == PNG_HEADER

    # Verify GET /uploads/{filename} serves the file
    static_resp = auth_client.get(data["url"])
    assert static_resp.status_code == 200
    assert static_resp.content == PNG_HEADER

    # 2. JPEG
    jpeg_file = ("photo.jpg", io.BytesIO(JPEG_HEADER), "image/jpeg")
    resp_jpeg = auth_client.post("/api/v1/admin/upload/image", files={"file": jpeg_file}, headers=_h(auth_client))
    assert resp_jpeg.status_code == 200
    data_jpeg = resp_jpeg.json()
    assert data_jpeg["url"].endswith(".jpg")

    # 3. WEBP
    webp_file = ("banner.webp", io.BytesIO(WEBP_HEADER), "image/webp")
    resp_webp = auth_client.post("/api/v1/admin/upload/image", files={"file": webp_file}, headers=_h(auth_client))
    assert resp_webp.status_code == 200
    data_webp = resp_webp.json()
    assert data_webp["url"].endswith(".webp")


def test_invalid_mime_types(auth_client):
    """Test rejecting unsupported MIME types (.txt, .exe, application/json) with 400 Bad Request."""
    # .txt
    txt_file = ("notes.txt", io.BytesIO(b"Hello world"), "text/plain")
    resp = auth_client.post("/api/v1/admin/upload/image", files={"file": txt_file}, headers=_h(auth_client))
    assert resp.status_code == 400
    assert "Unsupported image format" in resp.json()["detail"]

    # .exe
    exe_file = ("malware.exe", io.BytesIO(b"MZ\x90\x00"), "application/x-msdownload")
    resp_exe = auth_client.post("/api/v1/admin/upload/image", files={"file": exe_file}, headers=_h(auth_client))
    assert resp_exe.status_code == 400

    # spoofed extension with bad MIME
    bad_mime = ("image.png", io.BytesIO(b"not an image"), "application/pdf")
    resp_bad = auth_client.post("/api/v1/admin/upload/image", files={"file": bad_mime}, headers=_h(auth_client))
    assert resp_bad.status_code == 400


def test_empty_file_rejected(auth_client):
    """Test empty upload is rejected with 400."""
    empty_file = ("empty.png", io.BytesIO(b""), "image/png")
    resp = auth_client.post("/api/v1/admin/upload/image", files={"file": empty_file}, headers=_h(auth_client))
    assert resp.status_code == 400
    assert "empty" in resp.json()["detail"].lower()


def test_path_traversal_and_filename_sanitization(auth_client):
    """Test that original filename with path traversal attempts cannot escape uploads/."""
    malicious_filename = "../../../etc/passwd.png"
    file_payload = (malicious_filename, io.BytesIO(PNG_HEADER), "image/png")
    resp = auth_client.post("/api/v1/admin/upload/image", files={"file": file_payload}, headers=_h(auth_client))
    assert resp.status_code == 200
    data = resp.json()

    # The stored filename must NOT contain path traversal characters
    assert ".." not in data["filename"]
    assert "/" not in data["filename"]
    assert "\\" not in data["filename"]
    # Filename must be 32 hex chars + .png (UUID hex)
    stem = Path(data["filename"]).stem
    assert len(stem) == 32
    int(stem, 16)  # Should parse cleanly as hex


def test_miniapp_url_normalization():
    """Test get_effective_miniapp_url correctly handles /market and removes duplicate/spurious segments."""
    s1 = Settings(telegram_miniapp_url="https://store.example.com")
    assert s1.get_effective_miniapp_url() == "https://store.example.com/market"

    s2 = Settings(telegram_miniapp_url="https://store.example.com/market")
    assert s2.get_effective_miniapp_url() == "https://store.example.com/market"

    s3 = Settings(telegram_miniapp_url="https://store.example.com/market/market")
    assert s3.get_effective_miniapp_url() == "https://store.example.com/market"

    s4 = Settings(telegram_miniapp_url="https://store.example.com/wallet")
    assert s4.get_effective_miniapp_url() == "https://store.example.com/market"


def test_storefront_stock_sorting(client, db):
    """Test get_market_products returns in-stock products first, out-of-stock items at bottom."""
    # Ensure category exists
    cat = db.scalar(select(Category).limit(1))
    if not cat:
        cat = Category(name="Test Digital Products", slug="test-digital")
        db.add(cat)
        db.commit()

    # Create 3 products:
    # Prod 1: display_order 10, in stock (stock_override 5)
    # Prod 2: display_order 20, OUT of stock (stock_override 0)
    # Prod 3: display_order 30, in stock (stock_override 20)
    p1 = Product(
        provider_id=1,
        supplier_product_id="sort_test_1",
        name="Sort Test 1 In Stock",
        supplier_cost=Decimal("50.00"),
        customer_price=Decimal("75.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
        display_order=10,
        category_id=cat.id,
        product_metadata={"stock_override": 5},
    )
    p2 = Product(
        provider_id=1,
        supplier_product_id="sort_test_2",
        name="Sort Test 2 Out of Stock",
        supplier_cost=Decimal("50.00"),
        customer_price=Decimal("75.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
        display_order=20,
        category_id=cat.id,
        product_metadata={"stock_override": 0},
    )
    p3 = Product(
        provider_id=1,
        supplier_product_id="sort_test_3",
        name="Sort Test 3 In Stock",
        supplier_cost=Decimal("50.00"),
        customer_price=Decimal("75.00"),
        currency="EGP",
        availability=True,
        store_visible=True,
        is_active=True,
        display_order=30,
        category_id=cat.id,
        product_metadata={"stock_override": 20},
    )
    db.add_all([p1, p2, p3])
    db.commit()

    resp = client.get(f"/api/v1/market/products?category_id={cat.id}")
    assert resp.status_code == 200
    items = resp.json()

    test_items = [i for i in items if i["id"] in {p1.id, p2.id, p3.id}]
    assert len(test_items) == 3
    # P1 (in stock) must be first, P3 (in stock) must be second, P2 (out of stock) must be last!
    assert test_items[0]["id"] == p1.id
    assert test_items[1]["id"] == p3.id
    assert test_items[2]["id"] == p2.id
    assert test_items[2]["in_stock"] is False or test_items[2]["available_quantity"] <= 0


def test_telegram_client_send_photo_from_local_disk(tmp_path):
    from pathlib import Path
    from app.telegram import TelegramClient
    from app.config import Settings
    import httpx

    # Create dummy image in a temp uploads dir
    dummy_upload_dir = tmp_path / "uploads"
    dummy_upload_dir.mkdir(parents=True, exist_ok=True)
    test_img = dummy_upload_dir / "my_pic.webp"
    test_img.write_bytes(b"RIFF\x00\x00\x00\x00WEBPtestbytes")

    settings = Settings(upload_dir=str(dummy_upload_dir), telegram_bot_token="dummy_token")
    client = TelegramClient(settings)

    with patch.object(client.client, "post") as mock_post:
        mock_resp = httpx.Response(
            status_code=200,
            json={"ok": True, "result": {"message_id": 999}},
            request=httpx.Request("POST", "http://test"),
        )
        mock_post.return_value = mock_resp

        # Call with full URL pointing to /uploads/my_pic.webp
        result = client.send_photo(
            telegram_user_id=12345,
            photo=f"https://genuine-serenity-production.up.railway.app/uploads/my_pic.webp",
            caption="Test caption",
        )
        assert result == {"message_id": 999}
        mock_post.assert_called_once()
        # Verify it was sent as multipart files containing the actual disk bytes!
        call_kwargs = mock_post.call_args[1]
        assert "files" in call_kwargs
        assert "photo" in call_kwargs["files"]
        filename, content, mime = call_kwargs["files"]["photo"]
        assert filename == "photo.webp"
        assert content == b"RIFF\x00\x00\x00\x00WEBPtestbytes"
        assert mime == "image/webp"


def test_telegram_client_send_photo_404_detection():
    from app.telegram import TelegramClient, TelegramApiError
    from app.config import Settings
    import httpx

    settings = Settings(telegram_bot_token="dummy_token")
    client = TelegramClient(settings)

    with patch("httpx.Client.get") as mock_get:
        mock_get.return_value = httpx.Response(
            status_code=404,
            request=httpx.Request("GET", "https://example.com/missing.webp"),
        )
        with pytest.raises(TelegramApiError) as excinfo:
            client.send_photo(
                telegram_user_id=12345,
                photo="https://example.com/missing.webp",
                caption="Test",
            )
        assert "HTTP 404 Not Found" in str(excinfo.value)
        assert "missing.webp" in str(excinfo.value)


def test_image_database_recovery_on_disk_loss(auth_client, db):
    """Test that if an uploaded file is wiped from disk (container redeploy), it is restored from DB."""
    webp_content = b"RIFF\x00\x00\x00\x00WEBPtestrecoverybytes"
    file_payload = ("product.webp", io.BytesIO(webp_content), "image/webp")
    resp = auth_client.post("/api/v1/admin/upload/image", files={"file": file_payload}, headers=_h(auth_client))
    assert resp.status_code == 200
    data = resp.json()
    filename = data["filename"]
    disk_file = Path("uploads") / filename
    assert disk_file.is_file()

    # Simulate container rebuild: wipe the file from disk!
    disk_file.unlink()
    assert not disk_file.is_file()

    # Request the file via GET /uploads/{filename}
    get_resp = auth_client.get(f"/uploads/{filename}")
    assert get_resp.status_code == 200
    assert get_resp.content == webp_content
    # Verify it was restored to disk
    assert disk_file.is_file()


def test_legacy_missing_image_recovery(auth_client):
    """Test that legacy missing image URLs (like 855b9849bdc84e2595e1a9528d4845e5.webp) recover with default banner."""
    legacy_fn = "non_existent_legacy_asset.webp"
    disk_file = Path("uploads") / legacy_fn
    if disk_file.exists():
        disk_file.unlink()

    resp = auth_client.get(f"/uploads/{legacy_fn}")
    assert resp.status_code == 200
    assert len(resp.content) > 0
    assert "image/" in resp.headers.get("content-type", "")
    assert disk_file.is_file()


