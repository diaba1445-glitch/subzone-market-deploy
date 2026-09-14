# AI Coding Agent Operational Manual & Safe Zones

This document serves as the official operating standard for AI coding agents (Antigravity, Cascade, Copilot, Claude Code) collaborating on the Subzone Market codebase.

---

## 1. Core Operating Principles

1. **AI Code is Untrusted Until Verified:** Every generated change must be verified against automated unit tests and active code contracts before concluding a task.
2. **Minimal & Scoped Changes:** Prefer the smallest possible edit that satisfies the user prompt. Do not perform speculative refactoring, format entire files, or reorganize unaffected components.
3. **Source of Truth First:** Base all logic on actual inspected code in `app/` and database migrations in `migrations/`. Do not assume models, columns, or APIs exist without verification.
4. **Zero Secret Exposure:** Never read, echo, or log production or local `.env` files, connection strings, or private keys.

---

## 2. High-Risk "Danger Zones" Matrix

Certain subsystems in Subzone Market have strict financial and operational invariants. AI agents must exercise heightened care when modifying these files:

| Subsystem / File | Invariants & Danger Rules |
| :--- | :--- |
| [app/pricing.py](file:///d:/subzone_market/app/pricing.py)<br>[app/services/checkout.py](file:///d:/subzone_market/app/services/checkout.py) | **Server-Authoritative Pricing (BR-001, BR-004, BR-010):**<br>- Never accept price, total, or discount amounts from client requests.<br>- Always compute prices on the server.<br>- Never bypass `GATEWAY_FEE_FAIL_CLOSED` or rate checks.<br>- All orders must capture immutable rate and fee snapshots. |
| [app/state_machine.py](file:///d:/subzone_market/app/state_machine.py)<br>[app/models.py](file:///d:/subzone_market/app/models.py#OrderStatus) | **Order Lifecycle State Machine (BR-002, BR-014):**<br>- Adhere strictly to the 12 canonical states and `ALLOWED_TRANSITIONS`.<br>- Never transition an order to `FULFILLED` without verifying `PAID` status.<br>- Never allow customer-initiated cancellation of paid orders. |
| [app/main.py](file:///d:/subzone_market/app/main.py)<br>[app/support_entrypoint.py](file:///d:/subzone_market/app/support_entrypoint.py) | **Telegram Process Separation (BR-019):**<br>- Store Bot runs inside FastAPI lifespan.<br>- Support Bot runs strictly as an isolated daemon.<br>- Never configure `SUPPORT_BOT_TOKEN` in the web process to avoid HTTP 409 conflict loops. |
| [migrations/versions/](file:///d:/subzone_market/migrations/versions/) | **Alembic Schema Invariants:**<br>- Always run `scripts/widen_alembic_version.py` prior to migration operations.<br>- Migrations must be strictly additive with nullable fields or database defaults.<br>- Never delete or rename existing database columns without backward-compatible aliases. |
| [app/admin_dependencies.py](file:///d:/subzone_market/app/admin_dependencies.py) | **Security & CSRF Protection (BR-015, BR-018):**<br>- Never disable `_validate_csrf` on mutation routes.<br>- Service account endpoints must strictly reject browser session cookies.<br>- Use `hmac.compare_digest` for all string/token comparisons. |

---

## 3. Pre-Completion Verification Checklist for AI Agents

Before declaring any coding task complete, an AI agent must run and report the outcome of:
1. **Type & Lint Checks:** Confirm no syntax or import errors.
2. **Domain Automated Tests:**
   ```bash
   pytest tests/test_catalog_and_security.py tests/test_pricing.py -v
   ```
3. **Working Tree Cleanliness:** Verify `git status --short` contains only files directly scoped to the prompt.
