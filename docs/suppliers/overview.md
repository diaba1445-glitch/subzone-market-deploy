# Supplier Subsystem Overview

## 1. Multi-Provider Strategy

The Subzone Supplier Subsystem provides an extensible, contract-safe abstraction over external digital product suppliers and resource bots.

```text
                            +──────────────────────────+
                            |  FulfillmentService /    |
                            |  CatalogService          |
                            +────────────┬─────────────+
                                         │
                                         ▼
                            +──────────────────────────+
                            |     ProviderRegistry     |
                            | (app/providers/registry) |
                            +──────┬────────────┬──────+
                                   │            │
                    ┌──────────────┘            └──────────────┐
                    ▼                                          ▼
     +─────────────────────────────+            +─────────────────────────────+
     |      InsightXProvider       |            |     ResellerAPIProvider     |
     |   (Provider A — Slug: 'insightx') |            |  (Provider B — Slug: 'reseller')|
     +──────────────┬──────────────+            +──────────────┬──────────────+
                    │                                          │
                    ▼                                          ▼
     [ InsightX Store API (USDT) ]              [ Reseller API (USD Units) ]
```

---

## 2. Core Architectural Guarantees

1. **Interface Isolation**: Business services (`OrderService`, `FulfillmentService`, `CatalogService`) never perform direct HTTP requests. All communication is channeled through `SupplierProvider` protocols.
2. **Dynamic Order Routing**: Orders store their linked provider ID (`SupplierOrder.provider_id`). When fulfilling, retrying, or polling an order, the system dynamically instantiates the correct provider adapter via `ProviderRegistry`.
3. **Currency Encapsulation**: Each provider encapsulates its own currency conversion rules before delivering values to the core pricing engine.
4. **Resilient Failure Boundaries**: A failure, timeout, or authentication error from one supplier cannot crash other suppliers or prevent sales of products fulfilled by other providers.
