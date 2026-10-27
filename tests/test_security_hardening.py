from starlette.requests import Request

from app.main import _extract_customer_key, settings
from app.security import extract_client_ip
from app.services.customer_auth import create_customer_session_token, get_token_secret


def _req(headers: dict[str, str]) -> Request:
    scope = {
        "type": "http",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        "client": ("10.0.0.1", 1234),
    }
    return Request(scope)


def test_client_ip_ignores_spoofed_first_forwarded_entry():
    assert extract_client_ip(_req({"x-forwarded-for": "6.6.6.6, 203.0.113.9"})) == "203.0.113.9"


def test_client_ip_falls_back_to_connection_host():
    assert extract_client_ip(_req({})) == "10.0.0.1"


def test_fake_bearer_token_gets_no_rate_limit_key():
    assert _extract_customer_key(_req({"authorization": "Bearer made-up-token"})) is None


def test_valid_bearer_token_keys_by_user():
    token = create_customer_session_token(111, 7, get_token_secret(settings))
    assert _extract_customer_key(_req({"authorization": f"Bearer {token}"})) == "mkt:7"
