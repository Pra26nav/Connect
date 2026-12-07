# Connect — Multi-Tenant Slack Clone Monorepo

## Workspace Layout

- `apps/web` — React 18 + Vite + TypeScript frontend (`@tanstack/react-query`, `zustand`, `@tanstack/react-virtual`)
- `apps/api` — FastAPI + Uvicorn + Motor + Beanie ODM + Redis backend (`connect-api`)
- `apps/worker` — ARQ async Redis worker sharing models with `apps/api` (`connect-worker`)
- `packages/design-tokens` — Plain CSS custom properties (`tokens.css`) with `[data-theme="dark"]` & `prefers-color-scheme: dark`
- `packages/shared-types` — Shared TypeScript interfaces for REST payloads & WebSocket frames
- `packages/tenant-core` — `TenantDocument` & `TenantScopedRepository` strictly enforcing `workspace_id` isolation

## Quick Start (Docker Compose)

1. Copy `.env.example` to `.env`:
   ```bash
   cp .env.example .env
   ```
2. Start all services (MongoDB replica set `rs0`, Redis, MinIO with auto-created bucket, Meilisearch, `api`, `worker`, `web`):
   ```bash
   docker compose up --build
   ```
3. Seed sample data (`acme`, `globex`, 4 users across `owner`/`admin`/`member`/`guest`, public/private channels, and messages):
   ```bash
   docker compose exec api uv run --package connect-api python apps/api/scripts/seed.py
   ```

## Local Development

- **JS/TS (`pnpm`)**:
  ```bash
  pnpm install
  pnpm typecheck
  pnpm dev:web
  ```
- **Python (`uv`)**:
  ```bash
  uv sync --all-packages
  uv run pytest
  uv run --package connect-api python apps/api/scripts/seed.py
  ```
