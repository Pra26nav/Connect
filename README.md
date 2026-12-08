# Connect — Multi-Tenant Real-Time Workspace Platform

![CI](https://img.shields.io/badge/CI-GitHub%20Actions-2088FF?logo=github-actions&logoColor=white)
![Tenant Isolation](https://img.shields.io/badge/Isolation-Pooled%20MongoDB%20%2B%20Redis-10B981)
![Lighthouse Accessibility](https://img.shields.io/badge/Lighthouse%20A11y-%E2%89%A5%2090-0CCE6B?logo=lighthouse&logoColor=white)
![Lighthouse Performance](https://img.shields.io/badge/Lighthouse%20Perf-%E2%89%A5%2085-0CCE6B?logo=lighthouse&logoColor=white)
![axe-core WCAG 2.0 AA](https://img.shields.io/badge/axe--core-WCAG%202.0%20AA%20Pass-4F46E5)
![PWA Offline-First](https://img.shields.io/badge/PWA-Workbox%20%2B%20IndexedDB-5A0FC8)

Connect is a production-grade, multi-tenant Slack clone built as a unified monorepo with **React 18 + TypeScript + TanStack Virtual/Query** (`apps/web`), **FastAPI + Beanie + Motor** (`apps/api`), **ARQ async Redis workers** (`apps/worker`), **strict pooled tenant isolation** (`packages/tenant-core`), **CSS design tokens** (`packages/design-tokens`), and **shared REST/WS contracts** (`packages/shared-types`).

---

## System Architecture

```mermaid
flowchart TB
    subgraph Client["apps/web (React 18 · Vite · PWA)"]
        UI["3-Pane Responsive UI\nTanStack Virtual (10k+ msgs)"]
        TQ["TanStack Query Cache\n+ Optimistic UI"]
        IDB["IndexedDB Outbox (idb)\n+ Workbox Service Worker"]
        WSClient["Native WebSocket Client\n(Exp Backoff + last_seq Catchup)"]
        UI <--> TQ
        TQ <--> IDB
        TQ <--> WSClient
    end

    subgraph Edge["Tenant Resolution & Security"]
        TRM["TenantResolutionMiddleware\nSubdomain / X-Workspace-Slug\n60s Redis Slug Cache"]
        RBAC["JWT Claims + Argon2 + httpOnly Refresh\nO(1) Role Matrix · HMAC Webhooks · SHA-256 API Keys"]
    end

    subgraph API["apps/api (FastAPI + Uvicorn)"]
        REST["REST Gateway\nCursor Pagination · SSE AI Streams · Presign"]
        WSGW["WebSocket Gateway\nDynamic Room Pub/Sub Filtering"]
        RL["Redis Token Bucket\nLua Script Rate Limiter"]
    end

    subgraph Worker["apps/worker (ARQ Async Python)"]
        Jobs["Search Sync · Link Unfurl (SSRF-safe)\nRAG Embeddings · Digests · scheduled_msgs Poller"]
    end

    subgraph Data["Data & Infra Services"]
        Mongo[("MongoDB 7 Replica Set (rs0)\nTenantDocument · Time-Series · TTL")]
        Redis[("Redis 7\nPub/Sub · Presence TTL · Typing\nSlug/Theme Cache · Rate Limits")]
        MinIO[("MinIO (S3)\nPresigned Direct PUT/GET")]
        Meili[("Meilisearch\nworkspace_id Scoped Index")]
        FAISS[("Per-Tenant FAISS\nVector Indexes")]
    end

    Client -->|HTTPS / SSE| Edge
    Client <-->|WSS| Edge
    Edge --> REST
    Edge --> WSGW
    REST --> RL
    REST <--> Mongo
    REST <--> Redis
    REST -->|Presign URL| MinIO
    Client -->|Direct PUT/GET| MinIO
    REST <--> Meili
    REST <--> FAISS
    WSGW <-->|ch:ws_id:ch_id| Redis
    REST -->|Enqueue| Redis
    Redis --> Worker
    Worker <--> Mongo
    Worker --> Meili
    Worker --> FAISS
```

### ASCII Architecture Overview

```text
+-----------------------------------------------------------------------+
| apps/web (React 18 · Vite · TanStack Query + Virtual · Workbox + idb) |
|   ├── Optimistic Composer (/poll, /remind, /giphy, Send Later, @/#)   |
|   ├── Offline-First IndexedDB Outbox (flushes idempotently on online) |
|   └── Runtime :root Theme Injection & Hand-Coded SVG Admin Analytics  |
+----------------------+-------------------------------+----------------+
                       | HTTPS / SSE / Direct MinIO    | WSS (/ws?token=)
                       v                               v
+-----------------------------------------------------------------------+
| TenantResolutionMiddleware (Subdomain / X-Workspace-Slug -> Redis 60s)|
+-----------------------------------------------------------------------+
| apps/api (FastAPI)                  | apps/worker (ARQ)               |
|  ├── REST & SSE RAG Endpoints       |  ├── Meilisearch Document Sync  |
|  ├── Dynamic Redis Pub/Sub Rooms    |  ├── SSRF-Safe Link Unfurling   |
|  ├── Redis Token-Bucket Lua Limiter |  ├── FAISS Chunk Embeddings     |
|  └── HMAC Webhooks & Hashed APIKeys |  └── scheduled_msgs Cron Poller |
+--------+-------------------+--------+--------+------------+-----------+
         |                   |                 |            |
         v                   v                 v            v
   [MongoDB rs0]         [Redis 7]        [MinIO S3]   [Meilisearch]
```

---

## Feature Demos & Accessibility Scorecards

> **Note:** Replace the placeholder paths below with recorded `.gif` captures under `docs/assets/` after running the seeded stack locally.

| Feature Showcase | Preview Placeholder | Highlights |
| :--- | :--- | :--- |
| **Real-Time Threads, Reactions & Virtual Timeline** | `![Real-Time Chat Demo](docs/assets/demo-realtime-chat.gif)` | 10,000+ virtualized rows, exact scroll anchoring, sticky date & unread dividers, threads, 60fps pop reactions |
| **Offline-First PWA & Smart Scheduling** | `![Offline Outbox & Send Later Demo](docs/assets/demo-offline-schedule.gif)` | Workbox SW shell, `idb` outbox queue flush via `client_msg_id`, Send Later picker, cross-device draft sync |
| **Slash Commands, AI Catch Me Up & Ask Workspace** | `![AI RAG & Slash Commands Demo](docs/assets/demo-ai-commands.gif)` | `/poll` live voting, `/remind`, `/giphy`, SSE streaming summaries & tenant-scoped FAISS citations |
| **Runtime Tenant Theming & SVG Analytics** | `![Admin Analytics & Theme Demo](docs/assets/demo-admin-analytics.gif)` | Zero-rerender `:root` CSS variable overrides, DAU & hourly heatmap SVGs, HMAC webhooks & scoped API keys |

### Automated Quality Gates (CI)

- **Tenant Isolation Gate (`pytest`):** Enforces zero cross-workspace leakage across REST repositories, WebSocket Pub/Sub subscriptions, Meilisearch filters, and FAISS vector queries.
- **E2E & Accessibility (`Playwright` + `axe-core`):** Verifies demo login, multi-workspace switching (`acme` ↔ `globex`), optimistic message send, thread replies, and **0 WCAG 2.0 A/AA violations**.
- **Lighthouse CI (`lighthouserc.json`):** Enforces `accessibility >= 0.90`, `best-practices >= 0.90`, `performance >= 0.85`, and `seo >= 0.80` on the built PWA bundle.

---

## Design Decisions

### 1. Cursor Pagination on `_id` (Never `skip()`)
High-volume Slack channels easily accumulate tens of thousands of messages. Offset pagination (`skip(N).limit(50)`) forces MongoDB to scan and discard `N` index entries on every upward scroll, degrading from O(1) to O(N). Connect paginates message history strictly backward on MongoDB's monotonic primary key (`_id < ObjectId(before_id)`) backed by the compound index:
- `(workspace_id: 1, channel_id: 1, _id: -1)` (`idx_workspace_channel_cursor`)

This guarantees **O(log N + page_size)** seek performance at arbitrary scroll depths while keeping newly prepended messages immune to duplicate/shifted rows when live messages arrive at the tail. On the client (`apps/web/src/components/MessageList.tsx`), `useLayoutEffect` + `ResizeObserver` anchor `scrollTop` by exact `scrollHeight` deltas so upward infinite scroll never jumps.

### 2. Atomic `last_seq` Unread Counters
Computing unread counts via `COUNT(*)` over `messages` for every channel on sidebar load does not scale. Instead:
- Every `Channel` maintains a monotonically increasing `last_seq` integer.
- Each message send atomically increments `last_seq` via MongoDB's `find_one_and_update({ _id, workspace_id }, { $inc: { last_seq: 1 } }, return_document=AFTER)`, eliminating race conditions between concurrent writers and guaranteeing deterministic ordering.
- Each `ChannelMember` tracks `last_read_seq` (updated debounced via `IntersectionObserver` as rows become visible in the viewport).
- Sidebar unread counts are computed in **O(1)** time: `max(0, channel.last_seq - member.last_read_seq)`. `seq` is also used by WebSocket clients to request exact catch-up replay (`channel.subscribe` / `channel.catchup` with `last_seq`) after network drops.

### 3. Redis Pub/Sub Dynamic Room Filtering
Broadcasting every workspace event to every API node wastes memory, CPU, and network bandwidth. Connect's `PubSubRoomManager` (`apps/api/src/connect_api/ws/pubsub.py`) tracks local WebSocket connections per `(workspace_id, channel_id)` on each Uvicorn worker:
- An API node subscribes to Redis Pub/Sub channel `ch:{workspace_id}:{channel_id}` **only when the first local socket subscribes** to that room.
- When the last local socket leaves or disconnects, the API node **immediately unsubscribes** from Redis.
- Ephemeral signals (`presence:{workspace_id}:{user_id}` with 45s TTL and 3s throttled `typing.start` / `typing.stop` events) live strictly in Redis and never touch MongoDB.

### 4. Pooled Tenant Isolation (`tenant-core`)
Rather than managing thousands of separate MongoDB databases (which fragments connection pools and index memory), Connect uses a **pooled multi-tenant architecture** with defense-in-depth at four layers:
1. **Middleware Slug Resolution:** `TenantResolutionMiddleware` extracts the tenant from subdomain (`{slug}.localhost` / `acme.yourapp.com`) or `X-Workspace-Slug` header, resolves `slug -> workspace_id` via a 60s Redis cache, and binds `request.state.workspace_id`.
2. **Repository Guardrails (`packages/tenant-core`):** Every tenant-owned Beanie model inherits from `TenantDocument` and is accessed through `TenantScopedRepository`, which injects `workspace_id` into every `find`, `count`, `update`, and `delete`, rejects mismatched inserts, and blocks `$set`/`$unset` mutations targeting `workspace_id`.
3. **Workspace-Prefixed Compound Indexes:** All tenant compound indexes lead with `workspace_id` so every query stays inside a single tenant's B-tree slice.
4. **Scoped Search, Vector RAG & Integrations:** Meilisearch queries enforce `workspace_id = "<id>" AND channel_id IN [...]`, FAISS vector indexes are partitioned on disk per `workspace_id`, and incoming webhooks / SHA-256 hashed API keys reject cross-workspace requests with `403`.

---

## Monorepo Layout

```text
├── apps/
│   ├── api/            # FastAPI, Beanie ODM, WS Pub/Sub Gateway, AI RAG, Integrations
│   ├── web/            # React 18, Vite, TanStack Query/Virtual, Workbox PWA, Playwright E2E
│   └── worker/         # ARQ worker (Meilisearch sync, SSRF-safe unfurl, RAG, scheduled_msgs)
├── packages/
│   ├── design-tokens/  # CSS custom properties (tokens.css) + light/dark themes
│   ├── shared-types/   # Shared TypeScript REST & WebSocket contracts
│   └── tenant-core/    # TenantDocument, TenantScopedRepository & TenantResolutionMiddleware
├── infra/
│   └── loadtest/       # k6 5,000+ concurrent WebSocket load test (ws_load.js)
├── .github/workflows/  # CI pipeline (pytest isolation, Playwright + axe-core, Lighthouse CI)
├── docker-compose.yml  # MongoDB rs0, Redis, MinIO, Meilisearch, api, worker, web
└── lighthouserc.json   # Lighthouse CI thresholds
```

---

## Quick Start

### Docker Compose (Recommended)

```bash
cp .env.example .env
docker compose up --build
```

Seed the two sample workspaces (`acme` and `globex`), 4 users (`owner`, `admin`, `member`, `guest`), public/private channels, and starter messages:

```bash
docker compose exec api uv run --package connect-api python apps/api/scripts/seed.py
```

Open `http://localhost:5173` and click **Demo Login (Alice · acme)** or any seeded account pill:

| Email | Password | Acme Role | Globex Role |
| :--- | :--- | :--- | :--- |
| `alice@connect.local` | `password123!` | `owner` | `member` |
| `bob@connect.local` | `password123!` | `admin` | `owner` |
| `carol@connect.local` | `password123!` | `member` | `admin` |
| `dave@connect.local` | `password123!` | `guest` | `guest` |

---

## Local Development, Load Testing & CI

### Backend & Worker (`uv`)

```bash
uv sync --all-packages
uv run ruff check packages apps
uv run pytest -v
```

### Frontend & E2E (`pnpm`)

```bash
pnpm install
pnpm -r typecheck
pnpm --filter @connect/web build
pnpm --filter @connect/web test:e2e
```

### WebSocket Load Test (`k6`)

Ensure MongoDB (`rs0`), Redis, `api`, and seeded data are running, then launch 5,000 concurrent WebSocket VUs:

```bash
k6 run -e API_URL=http://localhost:8000 -e WS_URL=ws://localhost:8000 -e TARGET_VUS=5000 infra/loadtest/ws_load.js
```

`ws_load.js` enforces `ws_connect_success > 98%` and tracks `ws_fanout_latency_ms` with a `p(95) < 250ms` threshold.

### Live Two-Tab & Cross-Tenant Smoke Checklist

1. Start the stack and open `http://localhost:5173` in **Tab 1**; click **Demo Login (Alice · acme)** (`POST /api/auth/demo-login`).
2. Open an incognito window / **Tab 2** at `http://localhost:5173`; click **Bob (Admin · acme)** (`#general`) and verify the WebSocket pill shows `Live`.
3. Send a message from **Tab 1**: verify it transitions immediately from `Sending…` to confirmed and appears live in **Tab 2** via Redis Pub/Sub without reloading.
4. Open **Tab 3** at `http://localhost:5173` (or `http://globex.localhost:5173`); click **Bob (Owner · globex)** and verify zero `acme` messages or `#leadership` channels appear (`test_demo_and_api_aliases.py` + `e2e/connect.spec.ts` automate this check).

