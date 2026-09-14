# Subzone Market Documentation Hub

Welcome to the central technical and business documentation repository for **Subzone Market**, an enterprise-grade digital goods e-commerce platform operating across the Telegram messaging ecosystem and a modern Next.js administrative web console.

---

## 🗺️ System Map & Documentation Index

### 1. Architecture & System Design (`docs/architecture/`)
- [System Overview](file:///d:/subzone_market/docs/architecture/system-overview.md) — Tech stack, core capabilities, and high-level architectural overview.
- [Architecture & Processes](file:///d:/subzone_market/docs/architecture/architecture.md) — Process topology, lifespan event handlers, and ASGI engine layout.
- [Components Breakdown](file:///d:/subzone_market/docs/architecture/components.md) — FastAPI core, Next.js frontend, adapters, and business services.
- [Data Flow & Sequences](file:///d:/subzone_market/docs/architecture/data-flow.md) — Sequence diagrams for checkout, webhooks, fulfillment, and sync.
- [Integrations Architecture](file:///d:/subzone_market/docs/architecture/integrations.md) — Telegram Bot API, Sha7nawy Cash, InsightX, and Reseller API.
- [Security Boundaries](file:///d:/subzone_market/docs/architecture/security-boundaries.md) — Trust zones, token lifetimes, CSRF tokens, and secret redaction.
- [Business Rules Registry](file:///d:/subzone_market/docs/architecture/business-rules.md) — Authoritative catalog of business rules (BR-001 through BR-025).

### 2. Telegram Bot Subsystem (`docs/bot/`)
- [Bot Overview](file:///d:/subzone_market/docs/bot/overview.md) — Dual-bot architecture: Store Bot vs Support Bot.
- [User Journeys & Flows](file:///d:/subzone_market/docs/bot/user-flows.md) — Customer storefront, self-service order lookup, and admin journeys.
- [Command Matrix](file:///d:/subzone_market/docs/bot/commands.md) — Public and administrative command reference table with side effects.
- [Callback Query Registry](file:///d:/subzone_market/docs/bot/callbacks.md) — Complete inline keyboard callback prefix routing reference.
- [Conversational State Machine](file:///d:/subzone_market/docs/bot/states.md) — In-memory state tracking (`_user_states`, `_admin_states`) and TTLs.
- [UI Menus & Emoji Assets](file:///d:/subzone_market/docs/bot/menus.md) — Chat Menu Button, visual layouts, and custom emoji manifest resolution.
- [Error Handling & Resilience](file:///d:/subzone_market/docs/bot/error-handling.md) — Worker retry loops, Telegram 400/403/429/409 handling.

### 3. Catalog & Synchronization (`docs/catalog/`)
- [Catalog Architecture](file:///d:/subzone_market/docs/catalog/catalog-overview.md) — Decoupled supplier resource vs customer catalog model.
- [Products Subsystem](file:///d:/subzone_market/docs/catalog/products.md) — Product entity, calculated properties, custom pricing, and soft archiving.
- [Categories Subsystem](file:///d:/subzone_market/docs/catalog/categories.md) — Category taxonomy, slug generation, and protected deletion rules.
- [Publishing & Visibility](file:///d:/subzone_market/docs/catalog/publishing.md) — Store visibility, availability flags, and display ordering.
- [Supplier Synchronization](file:///d:/subzone_market/docs/catalog/synchronization.md) — Periodic sync engine, rate conversions, and concurrency locks.
- [Catalog Approval Queue](file:///d:/subzone_market/docs/catalog/approval-system.md) — Two-phase staging, diff computation, and admin approval flow.

### 4. Wholesale Suppliers (`docs/suppliers/`)
- [Supplier Architecture](file:///d:/subzone_market/docs/suppliers/overview.md) — Multi-provider strategy and BaseSupplier adapter protocols.
- [Provider Adapters](file:///d:/subzone_market/docs/suppliers/provider-bots.md) — InsightX (Model A), Reseller API (Provider B), and field asymmetry.
- [Resource Synchronization](file:///d:/subzone_market/docs/suppliers/resource-sync.md) — ResourceProduct staging, diff hashing, and change detection.
- [Provider Routing](file:///d:/subzone_market/docs/suppliers/provider-routing.md) — ProviderRegistry, dynamic order routing, and adapter factories.
- [Supplier Failure Handling](file:///d:/subzone_market/docs/suppliers/failure-handling.md) — Error hierarchy, preflight balance guards, and FULFILLMENT_REVIEW.

### 5. Payments & Gateways (`docs/payments/`)
- [Payments Overview](file:///d:/subzone_market/docs/payments/overview.md) — Financial guarantees, immutable snapshots, and currency standards.
- [Payment Methods](file:///d:/subzone_market/docs/payments/payment-methods.md) — Vodafone Cash, Orange Cash, Etisalat Cash validation & masking.
- [Payment Flow](file:///d:/subzone_market/docs/payments/payment-flow.md) — Payment creation, reference numbers, transfer countdown, and polling.
- [Transaction Lifecycle](file:///d:/subzone_market/docs/payments/transaction-lifecycle.md) — Payment state machine, ledger updates, and idempotency.
- [Verification & Security](file:///d:/subzone_market/docs/payments/verification.md) — HMAC signatures, active verification requests, and replay defense.
- [Failure & Recovery](file:///d:/subzone_market/docs/payments/failure-recovery.md) — Late payment on cancelled orders, underpayments, and timeouts.

### 6. Orders Subsystem (`docs/orders/`)
- [Orders Overview](file:///d:/subzone_market/docs/orders/overview.md) — Order data model, financial snapshots, and immutability rules.
- [Order Lifecycle](file:///d:/subzone_market/docs/orders/lifecycle.md) — 12 canonical states and ALLOWED_TRANSITIONS validation matrix.
- [Fulfillment Engine](file:///d:/subzone_market/docs/orders/fulfillment.md) — CDK key dispatch, Team Invite delivery, and receipt notifications.
- [Order Cancellation](file:///d:/subzone_market/docs/orders/cancellation.md) — Abandoned checkout cleanup and post-payment cancellation lock.
- [Refunds & Disputes](file:///d:/subzone_market/docs/orders/refunds.md) — Refund ledger transactions, status transitions, and revenue deduction.

### 7. Entitlements & Access (`docs/entitlements/`)
- [Entitlements Overview](file:///d:/subzone_market/docs/entitlements/overview.md) — Digital merchandise delivery model vs ongoing entitlements.
- [Access Packs Analysis](file:///d:/subzone_market/docs/entitlements/access-packs.md) — Explicit audit: Access Packs NOT IMPLEMENTED, future design blueprint.
- [Campaign Tickets](file:///d:/subzone_market/docs/entitlements/campaigns.md) — Promotional ticket ledger, raffle eligibility, and claim tracking.
- [Access Control](file:///d:/subzone_market/docs/entitlements/access-control.md) — Telegram User ID ownership, WebApp session JWTs, and admin RBAC.
- [Isolation Rules](file:///d:/subzone_market/docs/entitlements/isolation-rules.md) — Provider isolation, buyer privacy, and support topic segregation.

### 8. Promotions, Loyalty & Pricing (`docs/promotions/`)
- [Promotions Overview](file:///d:/subzone_market/docs/promotions/overview.md) — Marketing architecture, discounts, and customer engagement.
- [Promo Codes Engine](file:///d:/subzone_market/docs/promotions/promo-codes.md) — Percentage, fixed, CDK gift rewards, single-use and margin guards.
- [Promotional Campaigns](file:///d:/subzone_market/docs/promotions/campaigns.md) — Campaign mechanics, ticket issuance, and CSPRNG commit-reveal raffles.
- [Instant Giveaways](file:///d:/subzone_market/docs/promotions/giveaways.md) — Deterministic instant-win tickets, claim cooldowns, and winner broadcasts.
- [Pricing Formulas](file:///d:/subzone_market/docs/promotions/pricing.md) — Canonical pricing math, PricingSettings DB singleton, and breakdown tables.

### 9. Web Admin Dashboard (`docs/admin/`)
- [Admin Overview](file:///d:/subzone_market/docs/admin/overview.md) — Dual-channel administration: In-chat bot vs Next.js dashboard.
- [Dashboard & Analytics](file:///d:/subzone_market/docs/admin/dashboard.md) — Executive KPI cards, 30-day sales overview, and top products.
- [Product Management](file:///d:/subzone_market/docs/admin/product-management.md) — Catalog directory, metadata editor, reordering, and price overrides.
- [Order Management](file:///d:/subzone_market/docs/admin/order-management.md) — Order directory, inspection, manual fulfillment, and state transitions.
- [Customer Management](file:///d:/subzone_market/docs/admin/customer-management.md) — Customer registry, LTV/AOV calculations, and transaction history.
- [Promotions Management](file:///d:/subzone_market/docs/admin/promotions.md) — Announcement banner editor, broadcast drafts, and live bubble preview.
- [Analytics & Reports](file:///d:/subzone_market/docs/admin/analytics.md) — Daily sales ledger, product rankings, and 366-day query bounds.

### 10. Database & Migrations (`docs/database/`)
- [Database Overview](file:///d:/subzone_market/docs/database/overview.md) — Engine setup, connection pooling, and version column widening.
- [Schema Map](file:///d:/subzone_market/docs/database/schema.md) — Schema organization across 5 core functional clusters.
- [Models Catalog](file:///d:/subzone_market/docs/database/models.md) — Complete 45-entity ORM catalog with column types and relationships.
- [Entity Relationships](file:///d:/subzone_market/docs/database/relationships.md) — Mermaid ER diagram and cascade deletion rules.
- [Migrations Register](file:///d:/subzone_market/docs/database/migrations.md) — Comprehensive register of all 30 migrations (0001 to 0030).
- [Indexes & Constraints](file:///d:/subzone_market/docs/database/indexes.md) — Unique constraints, performance indexes, and check constraints.

### 11. REST API Subsystem (`docs/api/`)
- [API Overview](file:///d:/subzone_market/docs/api/overview.md) — Route modularization, CORS, and rate limiting middleware.
- [Endpoints Index](file:///d:/subzone_market/docs/api/endpoints.md) — Complete OpenAPI endpoint directory across Public, Market, and Admin routes.
- [API Authentication](file:///d:/subzone_market/docs/api/authentication.md) — Double-Submit CSRF, one-time login tickets, and JWTs.
- [Error Envelopes](file:///d:/subzone_market/docs/api/errors.md) — Standard HTTP status codes and RFC 7807 error problem details.

### 12. Background Jobs & Workers (`docs/jobs/`)
- [Jobs Overview](file:///d:/subzone_market/docs/jobs/overview.md) — Asyncio cooperative concurrency model vs external queues.
- [Scheduled Jobs](file:///d:/subzone_market/docs/jobs/scheduled-jobs.md) — Periodic job register (sync, fulfillment, payment, giveaway, campaign).
- [Background Workers](file:///d:/subzone_market/docs/jobs/background-workers.md) — Store Bot and Support Bot polling worker lifecycles.
- [Task Queues](file:///d:/subzone_market/docs/jobs/queues.md) — Database-backed task queues and threading locks per order ID.
- [Retry Policies](file:///d:/subzone_market/docs/jobs/retries.md) — Exponential backoff, stale delivery recovery, and terminal review.

### 13. Configuration & Settings (`docs/configuration/`)
- [Environment Variables](file:///d:/subzone_market/docs/configuration/environment.md) — Authoritative matrix of all environment variables, types, and defaults.
- [Feature Flags & Switches](file:///d:/subzone_market/docs/configuration/feature-flags.md) — Fail-closed switches, support toggles, and polling modes.
- [Settings Subsystem](file:///d:/subzone_market/docs/configuration/settings.md) — Pydantic Settings model, custom validators, and DB singleton.

### 14. Security & Hardening (`docs/security/`)
- [Security Overview](file:///d:/subzone_market/docs/security/overview.md) — Defense-in-depth architecture, trust boundaries, and invariants.
- [Authentication Standards](file:///d:/subzone_market/docs/security/authentication.md) — Web session tokens, bcrypt, and login ticket protocol.
- [Authorization & RBAC](file:///d:/subzone_market/docs/security/authorization.md) — Role hierarchies, dependency guards, and CSRF protection.
- [Secrets Management](file:///d:/subzone_market/docs/security/secrets.md) — 12-factor secrets hygiene and automated regex log sanitization.
- [Rate Limiting](file:///d:/subzone_market/docs/security/rate-limiting.md) — Tiered sliding-window rate limiting algorithm and quotas.
- [Threat Model](file:///d:/subzone_market/docs/security/threat-model.md) — STRIDE analysis, attack scenarios, and verified technical mitigations.

### 15. Deployment & Infrastructure (`docs/deployment/`)
- [Development Setup](file:///d:/subzone_market/docs/deployment/development.md) — Local workstation quickstart guide.
- [Staging Environment](file:///d:/subzone_market/docs/deployment/staging.md) — Staging architecture and pre-release validation checklists.
- [Production Deployment](file:///d:/subzone_market/docs/deployment/production.md) — Production topology, specifications, and post-deploy runbooks.
- [Docker Architecture](file:///d:/subzone_market/docs/deployment/docker.md) — Dockerfile analysis and Docker Compose orchestration.
- [Infrastructure & Hosting](file:///d:/subzone_market/docs/deployment/infrastructure.md) — Railway, Coolify, VPS hosting, and Nginx reverse proxy.
- [Rollback Runbooks](file:///d:/subzone_market/docs/deployment/rollback.md) — Code-only vs schema rollbacks and forward-fix strategies.

### 16. Operations & Maintenance (`docs/operations/`)
- [Monitoring & Health](file:///d:/subzone_market/docs/operations/monitoring.md) — Health check endpoints, supplier wallet metrics, and queue tracking.
- [Structured Logging](file:///d:/subzone_market/docs/operations/logging.md) — JSON logging standards, event taxonomy, and log redaction.
- [Troubleshooting Runbooks](file:///d:/subzone_market/docs/operations/troubleshooting.md) — Common operational incident diagnostics and fixes.
- [Incident Response](file:///d:/subzone_market/docs/operations/incident-response.md) — Outage runbooks: gateway outage, supplier downtime, credential leak.
- [Disaster Recovery](file:///d:/subzone_market/docs/operations/backup-recovery.md) — Database backup commands, restoration runbooks, and reconciliation.

### 17. Development & Engineering Guidelines (`docs/development/`)
- [Developer Onboarding](file:///d:/subzone_market/docs/development/setup.md) — Architecture tour, repository directory map, and dependencies.
- [Coding Conventions](file:///d:/subzone_market/docs/development/coding-conventions.md) — Python 3.12 standards, SQLAlchemy 2.0 ORM style, and naming rules.
- [Automated Testing](file:///d:/subzone_market/docs/development/testing.md) — Pytest suite layout, test fixtures, and coverage commands.
- [Alembic Migrations](file:///d:/subzone_market/docs/development/migrations.md) — Migration creation, sequential numbering, and schema evolution.
- [AI Coding Agent Manual](file:///d:/subzone_market/docs/development/ai-agent-guide.md) — Safe zones, high-risk subsystems, and operating invariants.
- [Contribution Guide](file:///d:/subzone_market/docs/development/contribution-guide.md) — Branching models, Conventional Commits, and PR quality gates.

---

## 🔍 Architecture Audit & Comprehensive Review
- **[Comprehensive Technical & Business Architecture Audit Report](file:///d:/subzone_market/docs/DOCUMENTATION-AUDIT.md)** — In-depth audit report detailing codebase findings, architectural strengths, technical debt, security posture, and prioritized recommendations (P0 through P3).
