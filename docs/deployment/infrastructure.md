# Infrastructure, Reverse Proxies & Cloud Hosting

This document details infrastructure provisioning, reverse proxy configurations, edge routing, and cloud deployment strategies for Subzone Market across Railway, Coolify, and self-hosted VPS environments.

---

## 1. Hosting Architecture Options

Subzone is containerized and infrastructure-agnostic, capable of deploying to managed PaaS environments or bare-metal Linux servers:

```mermaid
flowchart LR
    Cloudflare[Cloudflare DNS & Edge SSL] --> Proxy[Reverse Proxy: Nginx / Traefik]
    
    subgraph Hosting Options
        Railway[Option A: Railway Cloud PaaS]
        Coolify[Option B: Coolify Self-Hosted PaaS]
        VPS[Option C: Docker Compose on VPS]
    end

    Proxy --> Hosting Options
```

### 1.1 Option A: Railway Cloud PaaS (Reference Production)
- **Web Service:** Deploys root `Dockerfile`. Automatically maps `$PORT` to port 8000.
- **Support Worker:** Deploys a second service from the same repo with custom start command: `python -m app.support_entrypoint`.
- **Frontend Service:** Deploys `admin-dashboard` subdirectory with Node.js Nixpacks builder.
- **Database:** Managed Railway PostgreSQL instance with private network linking.

### 1.2 Option B: Coolify / Self-Hosted VPS
- Deployable via Git repository tracking using [docker-compose.yml](file:///d:/subzone_market/docker-compose.yml).
- Coolify manages automated Let's Encrypt SSL certificates and container restarts.

---

## 2. Ingress & Reverse Proxy Configuration (Nginx Reference)

When operating behind an Nginx reverse proxy, the following configuration ensures correct IP forwarding, SSL offloading, and long-polling stability:

```nginx
server {
    listen 80;
    server_name api.subzone.cloud admin.subzone.cloud;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl http2;
    server_name api.subzone.cloud;

    ssl_certificate /etc/letsencrypt/live/subzone.cloud/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/subzone.cloud/privkey.pem;

    # Security Headers
    add_header X-Content-Type-Options nosniff always;
    add_header X-Frame-Options DENY always;
    add_header X-XSS-Protection "1; mode=block" always;

    # Client IP Passthrough
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;

    # FastAPI Backend Reverse Proxy
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        
        # Extended timeouts for webhook and polling handlers
        proxy_connect_timeout 60s;
        proxy_send_timeout 60s;
        proxy_read_timeout 60s;
    }
}
```

---

## 3. Reverse Proxy Invariants & IP Forwarding

1. **`X-Forwarded-For` Integrity:** The application rate limiters rely on the client remote IP. The reverse proxy must strip untrusted client headers and prepend the verified peer IP.
2. **`X-Forwarded-Proto`:** In production, the reverse proxy must pass `X-Forwarded-Proto: https` so FastAPI recognizes requests as secure. This is essential for proper evaluation of `admin_cookie_secure=True`.
3. **Timeouts:** Long-polling handlers and webhook verification queries require read timeouts of at least 60 seconds to prevent reverse proxy premature connection terminations (`504 Gateway Timeout`).
