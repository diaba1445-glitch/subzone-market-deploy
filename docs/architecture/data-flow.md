# End-to-End Data Flows

## 1. Customer Purchase & Checkout Flow

```mermaid
sequenceDiagram
    autonumber
    actor Customer as Telegram Customer
    participant Bot as Telegram Bot / Mini App
    participant OrderSvc as OrderService
    participant Pricing as Pricing Engine
    participant DB as Relational Database
    participant Gate as Sha7nawy Gateway

    Customer->>Bot: Select Product & Quantity ("Buy Now")
    Bot->>OrderSvc: start_checkout(user_id, product_id, quantity)
    OrderSvc->>DB: Check & invalidate previous active sessions
    OrderSvc->>DB: Insert CheckoutSession (state="ACTIVE", expires_in=15m)
    
    alt Product requires Buyer Inputs (e.g. Team Invite email)
        Bot->>Customer: Prompt for required fields sequentially
        Customer->>Bot: Submit input text (e.g. email)
        Bot->>DB: Update CheckoutSession.collected_inputs
    end

    Customer->>Bot: Choose Payment Method (e.g. Vodafone Cash) & enter Wallet Number
    Bot->>OrderSvc: complete_checkout(session_id, wallet_method, wallet_number)
    
    OrderSvc->>Pricing: calculate_price() & verify is_profitable
    Pricing-->>OrderSvc: Return validated PriceBreakdown
    
    OrderSvc->>DB: Create Order (status="PENDING_PAYMENT", snapshot financial values)
    OrderSvc->>DB: Create Payment (status="PENDING", idempotency_key)
    
    OrderSvc->>Gate: POST /api/v2/payment/create (public key, order_id, wallet, amount)
    Gate-->>OrderSvc: Return reference, transaction_id, payment instructions
    
    OrderSvc->>DB: Update Payment with gateway_reference, transaction_id
    OrderSvc->>DB: Update Order status to "PAYMENT_CREATED"
    OrderSvc-->>Bot: Render Transfer Instructions & Wallet Target Number
    Bot-->>Customer: Display Payment Details & Confirmation Countdown
```

---

## 2. Payment Verification & Webhook Flow

```mermaid
sequenceDiagram
    autonumber
    participant Gate as Sha7nawy Gateway
    participant Webhook as FastAPI Webhook Endpoint
    participant PaySvc as PaymentService
    participant DB as Relational Database
    participant Fulfill as FulfillmentService
    participant Notif as NotificationService
    participant Customer as Customer Telegram Chat

    alt Webhook Delivery
        Gate->>Webhook: POST /webhooks/payment (JSON payload + x-sha7nawy-signature-256)
        Webhook->>Webhook: Verify HMAC-SHA256 signature (PAYMENT_GATEWAY_SECRET_KEY)
        Webhook->>PaySvc: process_webhook(payload, raw_body, headers)
    else Periodic Status Polling Fallback
        participant Job as Periodic Jobs Worker
        Job->>PaySvc: get_payment_status(payment_id)
        PaySvc->>Gate: GET /api/v2/payment/info/{reference} (secret key)
        Gate-->>PaySvc: Return verified status ("completed" / "failed")
    end

    PaySvc->>DB: Record PaymentEvent (idempotency check on event_id / delivery)
    PaySvc->>Gate: GET /api/v2/payment/info/{reference} (Status-verification with secret key)
    Gate-->>PaySvc: Confirm transaction amount, reference, and "completed" status

    PaySvc->>DB: Update Payment status to "COMPLETED"
    PaySvc->>DB: Transition Order status to "PAYMENT_CONFIRMED"
    PaySvc->>DB: Insert PaymentTransaction ledger entry
    PaySvc->>Fulfill: fulfill_order(order_id)
    
    Fulfill->>DB: Transition Order status to "FULFILLMENT_PROCESSING"
    Fulfill-->>Customer: (Proceed to Fulfillment Flow)
```

---

## 3. Order Fulfillment & Delivery Flow

```mermaid
sequenceDiagram
    autonumber
    participant Fulfill as FulfillmentService
    participant Registry as ProviderRegistry
    participant Supplier as Supplier API (InsightX / Reseller)
    participant DB as Relational Database
    participant Notif as NotificationService
    participant Customer as Customer Telegram Chat
    participant AdminGroup as Support Telegram Group

    Fulfill->>DB: Lock Order row (prevent concurrent fulfillment)
    Fulfill->>Registry: get_supplier_provider(order.product.provider_id)
    Registry-->>Fulfill: Return active provider instance

    Fulfill->>DB: Create SupplierOrder (status="PENDING", idempotency_key)
    Fulfill->>Supplier: create_order(product_id, qty, collected_inputs, idempotency_key)

    alt Success (Model A — Synchronous Delivery)
        Supplier-->>Fulfill: HTTP 200: {"status": "completed", "codes": ["KEY-12345"]}
        Fulfill->>DB: Update SupplierOrder status="COMPLETED", delivery_result={"codes": [...]}
        Fulfill->>DB: Transition Order status to "FULFILLED", set fulfilled_at
        Fulfill->>DB: Insert SupplierTransaction ledger entry
        
        Fulfill->>Notif: deliver_digital_product(customer_id, delivery_result)
        Notif-->>Customer: Send activation code(s) & instructions
        
        Fulfill->>Notif: enqueue_purchase_notification(order_id)
        Notif-->>AdminGroup: Post sale notification to General topic thread
    else Supplier Reports Insufficient Balance
        Supplier-->>Fulfill: HTTP 400/402: "Balance $5.00 < required $22.50"
        Fulfill->>DB: Transition Order status to "FULFILLMENT_REVIEW"
        Fulfill->>DB: Set Order.failure_reason = "insufficient_supplier_balance"
        Fulfill-->>AdminGroup: Alert operators to top up supplier balance
    else Supplier Reports Invalid Buyer Input
        Supplier-->>Fulfill: HTTP 422: "Invalid email domain"
        Fulfill->>DB: Transition Order status to "FULFILLMENT_REVIEW"
        Fulfill->>DB: Set Order.awaiting_input_correction = True
        Fulfill-->>Customer: Send prompt to correct input details
    end
```

---

## 4. Supplier Synchronization & Decoupled Catalog Approval Flow

```mermaid
sequenceDiagram
    autonumber
    participant Worker as Background Sync / Admin Trigger
    participant Registry as ProviderRegistry
    participant Supplier as Supplier API
    participant CatSvc as CatalogService
    participant DB as Relational Database
    actor Admin as Store Administrator

    Worker->>Registry: get_supplier_provider(provider_row)
    Worker->>Supplier: get_products()
    Supplier-->>Worker: Return external products list

    Worker->>CatSvc: sync(provider_row)
    loop For each external product
        CatSvc->>DB: Upsert ResourceProduct (isolated staging table)
        CatSvc->>DB: Compare with existing official Product record
        
        alt New Product Detected
            CatSvc->>DB: Insert CatalogChange (change_type="NEW_PRODUCT", status="PENDING")
        else Supplier Cost Changed
            CatSvc->>DB: Insert CatalogChange (change_type="PRICE_CHANGE", status="PENDING")
        else Metadata / Description Changed
            CatSvc->>DB: Insert CatalogChange (change_type="PRODUCT_UPDATE", status="PENDING")
        else Product No Longer Available
            CatSvc->>DB: Insert CatalogChange (change_type="PRODUCT_DISABLE", status="PENDING")
        end
    end

    Note over DB,Admin: Customer store continues serving current official Product catalog

    Admin->>DB: Review pending CatalogChange entries via Admin Dashboard
    alt Admin Approves Change
        Admin->>CatSvc: approve_change(change_id)
        CatSvc->>DB: Apply proposed_data to official Product row
        CatSvc->>DB: Recalculate suggested_price & verify profit margin
        CatSvc->>DB: Mark CatalogChange status="APPROVED", record reviewer ID
    else Admin Rejects Change
        Admin->>CatSvc: reject_change(change_id)
        CatSvc->>DB: Mark CatalogChange status="REJECTED", record review note
    end
```

---

## 5. Support Message Relay Flow

```mermaid
sequenceDiagram
    autonumber
    actor Customer as Customer (Private Telegram Chat)
    participant SuppWorker as Support Bot Polling Worker
    participant DB as Relational Database
    participant TG as Telegram Bot API
    actor Admin as Support Agent (Telegram Group Topic)

    Customer->>TG: Send message to Support Bot
    TG->>SuppWorker: getUpdates returns customer message
    SuppWorker->>DB: Lookup or create SupportConversation (status="OPEN")
    
    opt If Forum Topic not created yet
        SuppWorker->>TG: createForumTopic(chat_id=SUPPORT_CHAT_ID, name=CustomerName)
        TG-->>SuppWorker: Return message_thread_id
        SuppWorker->>DB: Update SupportConversation.support_topic_id
    end

    SuppWorker->>TG: copyMessage(from=CustomerChat, to=SUPPORT_CHAT_ID, thread=support_topic_id)
    TG-->>SuppWorker: Return support_message_id
    SuppWorker->>DB: Insert SupportMessage (direction="INBOUND", support_chat_id, support_message_id, customer_telegram_id)

    Admin->>TG: Reply to relayed message inside Support Group Topic
    TG->>SuppWorker: getUpdates returns admin reply update
    SuppWorker->>DB: Lookup SupportMessage by (support_chat_id, reply_to_message_id)
    SuppWorker-->>DB: Found matching customer_telegram_id

    SuppWorker->>TG: copyMessage(from=SUPPORT_CHAT_ID, to=customer_telegram_id)
    SuppWorker->>DB: Insert SupportMessage (direction="OUTBOUND", support_message_id, customer_telegram_id)
    TG-->>Customer: Display agent reply in private chat
```
