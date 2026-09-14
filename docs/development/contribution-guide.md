# Contribution Guidelines & Git Standards

This document establishes the engineering workflow, Git branching standards, pull request requirements, and code review criteria for Subzone Market.

---

## 1. Branching Strategy & Git Workflow

Subzone utilizes a standard **Git Feature Branch** workflow:

```mermaid
gitGraph
    commit id: "v1.0.0"
    branch feature/add-new-provider
    checkout feature/add-new-provider
    commit id: "feat: add provider C adapter"
    commit id: "test: add provider C unit tests"
    checkout main
    merge feature/add-new-provider id: "Merge PR #42"
    branch fix/pricing-rounding
    checkout fix/pricing-rounding
    commit id: "fix: round financial breakdown"
    checkout main
    merge fix/pricing-rounding id: "Merge PR #43"
```

### Branch Naming Conventions:
- `feature/<short-description>`: New functional capabilities or integrations.
- `fix/<issue-description>`: Bug fixes or security patches.
- `docs/<topic>`: Documentation additions or updates.
- `refactor/<scope>`: Non-functional code reorganizations or performance improvements.

---

## 2. Commit Message Standards (Conventional Commits)

Commit messages must follow the [Conventional Commits](https://www.conventionalcommits.org/) specification:

```text
<type>(<optional scope>): <description>

[optional body]

[optional footer(s)]
```

### Supported Commit Types:
- `feat`: A new user-facing or administrative feature.
- `fix`: A bug fix or patch.
- `docs`: Documentation changes only.
- `test`: Adding or correcting automated tests.
- `refactor`: Code changes that neither fix a bug nor add a feature.
- `chore`: Maintenance tasks, dependency updates, or configuration changes.

### Good Commit Example:
```text
feat(pricing): enforce fail-closed check on unconfigured gateway fee

Add GATEWAY_FEE_FAIL_CLOSED setting to ensure products are marked
unavailable when PAYMENT_GATEWAY_FEE_PERCENT is zero, preventing unbudgeted
operational fee loss.
```

---

## 3. Pull Request Quality Gates

Every pull request submitted for review must satisfy the following criteria:

1. **Automated Test Suite Passing:** All 1,180+ tests must execute successfully:
   ```bash
   pytest
   ```
2. **Test Coverage for New Code:** Every new endpoint, service method, or business rule must be accompanied by tests in `tests/`.
3. **Database Migration Safety:** If the PR introduces a migration:
   - Ensure the version file uses the 4-digit sequential prefix (e.g. `0031_...`).
   - Run `python scripts/widen_alembic_version.py && alembic upgrade head`.
   - Implement both `upgrade()` and `downgrade()` methods.
4. **Clean Working Tree & Zero Secrets:** Verify `git status --short` and inspect git diff to ensure no `.env` values, API tokens, or temporary files are staged.
