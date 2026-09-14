# Secrets Management & Data Sanitization Standards

This document establishes the operational policies, storage mechanisms, and sanitization standards governing application secrets and sensitive customer data in Subzone Market.

---

## 1. Secrets Inventory & Classification

Subzone classifies secrets into three risk categories based on the potential impact of exposure:

| Classification | Identifier / Variable | Usage | Storage |
| :--- | :--- | :--- | :--- |
| **Tier 1: Financial & Authority** | `PAYMENT_GATEWAY_SECRET_KEY`<br>`PAYMENT_GATEWAY_WEBHOOK_SECRET`<br>`ADMIN_BOOTSTRAP_PASSWORD` | Digital signature generation, webhook verification, root administrative access | Host Environment / Secret Manager |
| **Tier 2: Infrastructure & Supplier** | `TELEGRAM_BOT_TOKEN`<br>`SUPPORT_BOT_TOKEN`<br>`INSIGHTX_API_KEY`<br>`RESELLER_API_KEY`<br>`ADMIN_API_KEY`<br>`TELEGRAM_MINIAPP_JWT_SECRET` | Telegram Bot API access, wholesale stock purchases, service automation | Host Environment / Secret Manager |
| **Tier 3: Customer PII & Telemetry** | Customer phone numbers<br>Vodafone/Orange Cash wallet numbers<br>Delivered CDK license keys | Payment reconciliation, digital product fulfillment | Database (Hashed/Masked/Restricted) |

---

## 2. Secrets Storage & Injection Rules

1. **Strict 12-Factor Compliance:** Secrets are never hardcoded in source files or static configuration files. All secrets are injected dynamically via operating system environment variables at container startup.
2. **Git Exclusion:** `.env`, `.env.local`, and all variations are explicitly excluded via [.gitignore](file:///d:/subzone_market/.gitignore). Only [.env.example](file:///d:/subzone_market/.env.example) containing sanitized dummy values is tracked in source control.
3. **Database URL Protection:** Database connection strings containing user credentials must never be printed in diagnostic scripts, migration logs, or exception traces.

---

## 3. Automated Log Sanitization Engine

Implemented in [app/logging_config.py](file:///d:/subzone_market/app/logging_config.py), Subzone routes all log output through a custom `JsonFormatter` that applies automated recursive redaction:

```python
SENSITIVE_PARTS = ("key", "token", "secret", "password", "authorization", "credential")

def _redact(value: Any, key: str = "") -> Any:
    if any(part in key.lower() for part in SENSITIVE_PARTS):
        return "[REDACTED]"
    if isinstance(value, dict):
        return {k: _redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact(item, key) for item in value]
    return value
```

### URL Redaction for Telegram Bot API
When HTTP errors occur during Telegram API calls, the URL path typically contains `/bot<token>/sendMessage`. The formatter applies regex replacement before formatting:
```python
msg = re.sub(r"/bot[^/\s]+", "/bot[REDACTED]", msg)
```

### Third-Party HTTP Library Suppression
Libraries like `httpx` and `httpcore` log full outbound request URLs by default at `INFO` level. Subzone forcefully suppresses these loggers to `WARNING`:
```python
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
```

---

## 4. Customer PII Masking Standards

To comply with data privacy best practices and prevent sensitive financial information leakage in shared support chats or administrative interfaces:

- **Mobile Wallets (Vodafone / Orange / Etisalat Cash):** Cash numbers submitted during payment instructions are masked in user-facing confirmation dialogues:
  - Example: `010****5678` (preserving the operator prefix and final 4 digits).
- **License Keys & CDKs:** Serial keys delivered to customers are only shown in one-time fulfillment cards. In administrative audit logs, keys are truncated or hashed.
