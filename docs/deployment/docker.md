# Containerization & Docker Compose Architecture

This document provides a technical walkthrough of the Docker containerization setup, entrypoint lifecycle, volume management, and multi-service orchestration for Subzone Market.

---

## 1. Dockerfile Analysis

The primary application container is defined in [Dockerfile](file:///d:/subzone_market/Dockerfile):

```dockerfile
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

COPY requirements.txt pyproject.toml ./
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

EXPOSE 8000
CMD ["sh", "-c", "python scripts/widen_alembic_version.py && alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000"]
```

### Key Design Decisions:
- **Base Image:** `python:3.12-slim` minimizes image size (~150MB) while maintaining full standard library and C-extension compatibility.
- **Layer Caching:** `requirements.txt` and `pyproject.toml` are copied and installed before copying application code. Subsequent code updates rebuild in seconds without reinstalling packages.
- **Entrypoint Script Sequence:**
  1. `python scripts/widen_alembic_version.py`: Alters `alembic_version.version_num` to `VARCHAR(128)` to prevent string truncation during schema migrations.
  2. `alembic upgrade head`: Applies all pending database migrations automatically.
  3. `exec uvicorn app.main:app`: Replaces the shell process (`exec`) so OS signals (`SIGTERM`, `SIGINT`) are handled directly by Uvicorn for graceful shutdown.

---

## 2. Docker Compose Orchestration

Defined in [docker-compose.yml](file:///d:/subzone_market/docker-compose.yml):

```yaml
services:
  subzone:
    build: .
    env_file: .env
    environment:
      DATABASE_URL: sqlite:////app/data/subzone.db
    ports:
      - "8000:8000"
    volumes:
      - subzone-data:/app/data
    restart: unless-stopped

  subzone-support:
    build: .
    command: python -m app.support_entrypoint
    env_file: .env
    environment:
      DATABASE_URL: sqlite:////app/data/subzone.db
    volumes:
      - subzone-data:/app/data
    restart: unless-stopped
    depends_on:
      - subzone

volumes:
  subzone-data:
```

### Multi-Service Topology Breakdown:
- **`subzone` (Web & Store Bot):** Runs the FastAPI ASGI server, OpenAPI documentation, webhook receivers, and the Store Bot long-polling background task.
- **`subzone-support` (Dedicated Support Worker):** Uses the exact same base image but overrides `command` with `python -m app.support_entrypoint`. This completely isolates the Support Bot polling loop from the web process, preventing Telegram update conflicts.
- **Shared Persistent Volume (`subzone-data`):** When running on SQLite, both containers share `/app/data/subzone.db`. SQLite WAL mode enables concurrent read/write operations safely.

---

## 3. Operational Docker Commands

### Build and Start Containers
```bash
# Build images and start services in background
docker compose up -d --build

# Inspect running containers
docker compose ps

# Follow container logs
docker compose logs -f subzone
docker compose logs -f subzone-support
```

### Executing Ad-hoc Commands Inside Container
```bash
# Run Alembic migrations manually
docker compose exec subzone alembic current
docker compose exec subzone alembic history

# Run automated tests inside container
docker compose exec subzone pytest tests/test_catalog_and_security.py
```

### Stop and Teardown
```bash
# Stop containers gracefully
docker compose down

# Stop and remove persistent data volumes (CAUTION: destroys SQLite DB)
docker compose down -v
```
