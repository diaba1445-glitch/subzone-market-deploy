# Provider Routing & Registry

## 1. The Provider Registry Pattern (`app/providers/registry.py`)

Subzone avoids hardcoding supplier classes (`InsightXProvider`, `ResellerAPIProvider`) directly inside fulfillment loops. Instead, all supplier instantiation is mediated by `get_supplier_provider()`:

```python
def get_supplier_provider(provider: ProviderRow, settings: Settings) -> SupplierProvider:
    slug = provider.slug

    if slug == "insightx":
        if not settings.supplier_is_configured():
            raise RuntimeError("InsightX provider is not configured.")
        from .insightx import InsightXProvider
        return InsightXProvider(settings)

    if slug == "reseller":
        if not settings.reseller_is_configured():
            raise RuntimeError("Reseller API provider is not configured.")
        from .reseller import ResellerAPIProvider
        return ResellerAPIProvider(settings)

    raise ValueError(f"Unknown provider slug: {slug!r}.")
```

---

## 2. Order-Level Provider Identity Preservation

```text
[ Customer Buys Product #14 ]
           │
           ▼
[ Product #14 has provider_id = 2 (Reseller API) ]
           │
           ▼
[ Order #SZ-ORD-987 Created ]
           │
           ▼
[ SupplierOrder Created with provider_id = 2 ]
           │
           ▼
[ FulfillmentService / Background Retry Job ]
           │
           ▼
[ Reads SupplierOrder.provider_id -> Resolves ResellerAPIProvider ]
           │
           ▼
[ Orders and Polling Channeled to Reseller API ]
```

### 2.1 Immutability of Provider Linkage
- When an `Order` is paid and fulfillment initiates, `SupplierOrder.provider_id` is stamped from `Product.provider_id`.
- Even if the store later changes the provider for future purchases of that catalog item, existing orders continue to poll and fulfill through the provider that originally took the order.

---

## 3. Registering a New Supplier Provider

To add a new supplier (e.g. `Provider C` / `supplier_c`):
1. Add an Alembic migration inserting a row into `supplier_providers` (`slug="supplier_c"`, `name="Supplier C"`).
2. Implement the `SupplierProvider` protocol interface in `app/providers/supplier_c.py`.
3. Add the provider configuration settings (`SUPPLIER_C_API_KEY`, etc.) to `app/config.py`.
4. Register the slug in `app/providers/registry.py:get_supplier_provider()`.
5. No changes are required in `OrderService`, `FulfillmentService`, or the checkout state machine.
