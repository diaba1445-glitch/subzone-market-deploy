# Database Architecture Overview

## 1. Engine & Connection Management (`app/db.py`)

Subzone utilizes SQLAlchemy 2.0 with unified Declarative Base mapping:

```python
class Base(DeclarativeBase):
    pass

def _engine_kwargs(url: str) -> dict:
    if url.startswith("sqlite"):
        return {"connect_args": {"check_same_thread": False}}
    return {"pool_pre_ping": True}

engine = create_engine(settings.database_url, future=True, **_engine_kwargs(settings.database_url))
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
```

---

## 2. Environment Parity & Migration Workflow

| Environment | Supported Engine | Connection URL Example | Migration Enforcement |
| :--- | :--- | :--- | :--- |
| **Local Development** | SQLite | `sqlite:///./subzone.db` | `alembic upgrade head` |
| **Test Suite** | In-Memory SQLite | `sqlite://` (via `StaticPool`) | `Base.metadata.create_all()` in `conftest.py` |
| **Production** | PostgreSQL | `postgresql://user:pass@host:5432/subzone` | Container startup runs `alembic upgrade head` |

### 2.1 The Version Column Widening Step (`scripts/widen_alembic_version.py`)
Because Subzone features 30 migrations with descriptive naming conventions, migration identifiers exceed Alembic's default 32-character `version_num` column in SQLite/PostgreSQL.
- The startup script `scripts/widen_alembic_version.py` executes before `alembic upgrade head`, ensuring `alembic_version.version_num` is widened to `VARCHAR(128)`.

---

## 3. Session Lifecycles & Scoping

1. **FastAPI Web Requests**: Managed by dependency injection `get_db()`. Sessions automatically commit or rollback upon response completion and close cleanly in a `finally:` block.
2. **Background Tasks (`app/jobs.py`)**: Instantiates dedicated, short-lived `SessionLocal()` instances per iteration. Sessions are closed immediately after operations to prevent connection pool exhaustion.
