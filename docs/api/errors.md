# API Error Handling & Status Codes

## 1. Error Response Format

All error responses from the Subzone FastAPI backend conform to standard RFC 7807 JSON error envelopes:

```json
{
  "detail": "Descriptive, safe error message explainable to the client"
}
```

---

## 2. HTTP Status Code Conventions

| Status Code | Meaning in Subzone Architecture | Common Scenarios |
| :--- | :--- | :--- |
| `400 Bad Request` | Input syntax or business domain violation. | Promo code expired, invalid wallet carrier prefix, checkout session expired. |
| `401 Unauthorized` | Missing or invalid credentials. | Expired admin session cookie, invalid CSRF token, bad Telegram initData signature. |
| `403 Forbidden` | Authenticated caller lacks permissions. | Account deactivated, Telegram ID not in `ADMIN_TELEGRAM_IDS`. |
| `404 Not Found` | Requested entity does not exist. | Product ID, Category ID, or Order ID not found in database. |
| `409 Conflict` | State machine or concurrency violation. | Attempting invalid order state transition, deleting category with active products, concurrent sync lock. |
| `422 Unprocessable`| Pydantic request schema validation failure. | Missing required field, date range exceeds 366 days, negative quantity. |
| `429 Too Many Requests`| Rate limit threshold breached. | Brute-force login protection triggered (5/min), public rate limit reached. |
| `502 Bad Gateway` | Upstream provider failure. | All configured suppliers failed during catalog sync, payment gateway network failure. |
| `503 Service Unavailable`| Database or schema uninitialized. | Missing database migrations, database connection failure. |
