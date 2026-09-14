# Multi-Provider Catalog Synchronization

## 1. Synchronization Pipeline

Catalog synchronization ingests external supplier inventories and reconciles costs, currencies, and availability.

```text
[ Trigger: Periodic Job (900s) or /sync or POST /api/v1/admin/catalog/sync ]
                                    │
                                    ▼
                 [ Check Catalog Sync Concurrency Lock ]
                 (Raises CatalogSyncLockedError if active)
                                    │
                                    ▼
                 [ Iterate Active Configured Providers ]
                 - InsightX (Provider A)
                 - Reseller API (Provider B)
                                    │
                                    ▼
                 [ Fetch Raw External Products Array ]
                                    │
                                    ▼
             [ Convert Foreign Cost to Customer Currency (EGP) ]
             - InsightX: cost_usdt * INSIGHTX_USDT_TO_CUSTOMER_RATE
             - Reseller: unit_price * RESELLER_API_UNIT_PRICE_EGP_RATE
                                    │
                                    ▼
             [ Upsert ResourceProduct Staging Table ]
                                    │
                                    ▼
             [ Detect Diff against Official Product ]
                                    │
             ┌──────────────────────┴──────────────────────┐
             ▼                                             ▼
       Match Found?                                  No Match Found?
      (Check Price/Info diff)                       (New item from supplier)
             │                                             │
             ▼                                             ▼
  Stage PRICE_CHANGE or                         Stage NEW_PRODUCT
  PRODUCT_UPDATE CatalogChange                  CatalogChange for Admin Review
```

---

## 2. Currency Conversion & Exchange Rates

External suppliers price goods in foreign currencies (USDT or USD). The store sells to Egyptian customers in EGP.

| Provider | External Currency | Required Environment Setting | Fail-Closed Policy |
| :--- | :--- | :--- | :--- |
| **InsightX** | USDT | `INSIGHTX_USDT_TO_CUSTOMER_RATE` | If rate <= 0, synced items are marked unavailable. |
| **Reseller API** | USD / USDT Units | `RESELLER_API_UNIT_PRICE_EGP_RATE` | If rate <= 0, synced items are marked unavailable. |

> [!CAUTION]
> **Zero Currency Cross-Contamination**:
> `INSIGHTX_USDT_TO_CUSTOMER_RATE` must never be reused for Reseller API products. Each supplier provider maintains an independent exchange rate setting.

---

## 3. Concurrency Locking & Protection

To prevent race conditions during large catalog syncs:
- `CatalogService` implements a process-level execution lock.
- If an admin executes `/sync` while the periodic background job is already running, the bot cleanly answers:
  `⏳ Catalog sync is already running. Please wait for it to finish.`
- Does not crash or duplicate staging records.

---

## 4. Execution Channels

1. **Periodic Background Job (`app/jobs.py:38-76`)**:
   - Executes automatically every `CATALOG_SYNC_SECONDS` (default: 900 seconds / 15 minutes).
   - Isolates provider failures: if InsightX fails, Reseller API continues syncing.
2. **Telegram Admin Command (`/sync`)**:
   - `/sync`: Synchronizes all configured active providers.
   - `/sync insightx`: Synchronizes only Provider A.
   - `/sync reseller`: Synchronizes only Provider B.
3. **Web Admin Endpoint**:
   - `POST /api/v1/admin/catalog/sync?provider=insightx`.
   - Returns JSON results summary:
     ```json
     {
       "results": [
         {
           "provider": "insightx",
           "synced": 32,
           "fetched": 32,
           "saleable": 28,
           "unavailable": 4
         }
       ]
     }
     ```
