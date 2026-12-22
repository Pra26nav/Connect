# Connect — Multi-Tenant Real-Time Workspace Platform

![CI](https://img.shields.io/badge/CI-GitHub%20Actions-2088FF?logo=github-actions&logoColor=white)
![Tenant Isolation](https://img.shields.io/badge/Isolation-Pooled%20MongoDB%20%2B%20Redis-10B981)
![Lighthouse Performance](https://img.shields.io/badge/Lighthouse%20Perf-100-0CCE6B?logo=lighthouse&logoColor=white)
![Lighthouse Accessibility](https://img.shields.io/badge/Lighthouse%20A11y-91-0CCE6B?logo=lighthouse&logoColor=white)
![Lighthouse Best Practices](https://img.shields.io/badge/Best%20Practices-96-0CCE6B?logo=lighthouse&logoColor=white)
![axe-core WCAG 2.0 AA](https://img.shields.io/badge/axe--core-0%20WCAG%202.0%20AA%20Violations-4F46E5)
![pytest](https://img.shields.io/badge/pytest-35%20passed-10B981)
![Playwright E2E](https://img.shields.io/badge/Playwright-5%20passed-2EAD33)
![PWA Offline-First](https://img.shields.io/badge/PWA-Workbox%20%2B%20IndexedDB-5A0FC8)

Connect is a multi-tenant Slack clone built as a unified monorepo with **React 18 + TypeScript + TanStack Virtual/Query** (`apps/web`), **FastAPI + Beanie + Motor** (`apps/api`), **ARQ async Redis workers** (`apps/worker`), **strict pooled tenant isolation** (`packages/tenant-core`), **CSS design tokens** (`packages/design-tokens`), and **shared REST/WS contracts** (`packages/shared-types`).

---

## System Architecture

```mermaid
flowchart TB
    subgraph Client["apps/web (React 18 · Vite · PWA)"]
        UI["3-Pane Responsive UI · Canvas · Huddles\nTanStack Virtual (10k+ msgs)"]
        TQ["TanStack Query Cache\n+ Optimistic UI"]
        IDB["IndexedDB Outbox (idb)\n+ Workbox Service Worker"]
        WSClient["Native WebSocket Client\n(Exp Backoff + last_seq + WebRTC Signaling)"]
        UI <--> TQ
        TQ <--> IDB
        TQ <--> WSClient
    end

    subgraph Edge["Tenant Resolution & Security"]
        TRM["TenantResolutionMiddleware\nSubdomain / X-Workspace-Slug\n60s Redis Slug Cache"]
        RBAC["JWT Claims + Argon2 + httpOnly Refresh\nO(1) Role Matrix · HMAC Webhooks · SHA-256 API Keys"]
    end

    subgraph API["apps/api (FastAPI + Uvicorn)"]
        REST["REST Gateway\nCursor Pagination · SSE AI Streams · Canvas · Presign"]
        WSGW["WebSocket Gateway\nDynamic Room Pub/Sub · Huddle Relay · Canvas Locks"]
        RL["Redis Token Bucket\nLua Script Rate Limiter"]
    end

    subgraph Worker["apps/worker (ARQ Async Python)"]
        Jobs["Search Sync · Link Unfurl (SSRF-safe)\nRAG Embeddings · Digests · scheduled_msgs Poller"]
    end

    subgraph Data["Data & Infra Services"]
        Mongo[("MongoDB 7 Replica Set (rs0)\nTenantDocument · Canvas · Time-Series · TTL")]
        Redis[("Redis 7\nPub/Sub · Presence TTL · Typing\nHuddle Rooms · Slug/Theme Cache · Rate Limits")]
        MinIO[("MinIO (S3)\nPresigned Direct PUT/GET")]
        Meili[("Meilisearch\nworkspace_id Scoped Index")]
        FAISS[("Per-Tenant FAISS\nVector Indexes")]
        Coturn[("coturn (Optional Profile)\nSTUN / TURN Relay")]
    end

    Client -->|HTTPS / SSE| Edge
    Client <-->|WSS| Edge
    Client <-.->|ICE / WebRTC Audio| Coturn
    Edge --> REST
    Edge --> WSGW
    REST --> RL
    REST <--> Mongo
    REST <--> Redis
    REST -->|Presign URL| MinIO
    Client -->|Direct PUT/GET| MinIO
    REST <--> Meili
    REST <--> FAISS
    WSGW <-->|"ch:ws_id:ch_id · huddle_sig:..."| Redis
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
|   ├── Audio Huddle Bar (<=4 peers WebRTC + RMS Active Speaker)        |
|   ├── Per-Channel Canvas Drawer (Markdown/Checklists + Block Locks)   |
|   └── Runtime :root Theme Injection & Hand-Coded SVG Admin Analytics  |
+----------------------+-------------------------------+----------------+
                       | HTTPS / SSE / Direct MinIO    | WSS (/ws?token=)
                       v                               v
+-----------------------------------------------------------------------+
| TenantResolutionMiddleware (Subdomain / X-Workspace-Slug -> Redis 60s)|
+-----------------------------------------------------------------------+
| apps/api (FastAPI)                  | apps/worker (ARQ)               |
|  ├── REST, Canvas OCC & SSE RAG     |  ├── Meilisearch Document Sync  |
|  ├── Dynamic Redis Pub/Sub Rooms    |  ├── SSRF-Safe Link Unfurling   |
|  ├── Huddle WebRTC Signal Relay     |  ├── FAISS Chunk Embeddings     |
|  └── HMAC Webhooks & Hashed APIKeys |  └── scheduled_msgs Cron Poller |
+--------+-------------------+--------+--------+------------+-----------+
         |                   |                 |            |
         v                   v                 v            v
   [MongoDB rs0]         [Redis 7]        [MinIO S3]   [Meilisearch]
```

---

## Feature Demos & Verification Results

> **Note:** Placeholder GIF paths below can be populated under `docs/assets/` from local recordings.

| Feature Showcase | Preview Placeholder | Highlights |
| :--- | :--- | :--- |
| **Real-Time Threads, Reactions & Virtual Timeline** | `![Real-Time Chat Demo](docs/assets/demo-realtime-chat.gif)` | 10,000+ virtualized rows, exact scroll anchoring, sticky date & unread dividers, threads, 60fps pop reactions |
| **Offline-First PWA & Smart Scheduling** | `![Offline Outbox & Send Later Demo](docs/assets/demo-offline-schedule.gif)` | Workbox SW shell, `idb` outbox queue flush via `client_msg_id`, Send Later picker, cross-device draft sync |
| **Slash Commands, AI Catch Me Up & Ask Workspace** | `![AI RAG & Slash Commands Demo](docs/assets/demo-ai-commands.gif)` | `/poll` live voting, `/remind`, `/giphy`, SSE streaming summaries & tenant-scoped FAISS citations |
| **Runtime Tenant Theming & SVG Analytics** | `![Admin Analytics & Theme Demo](docs/assets/demo-admin-analytics.gif)` | Zero-rerender `:root` CSS variable overrides, DAU & hourly heatmap SVGs, HMAC webhooks & scoped API keys |
| **Audio Huddles & Collaborative Channel Canvas** | `![Huddles & Canvas Demo](docs/assets/demo-huddles-canvas.gif)` | Up to 4 participants per channel with TURN/STUN config, per-block Canvas locks, optimistic version conflict banner |

### Observed Verification Results (Local & CI Gates)

| Check / Suite | Command | Observed Result |
| :--- | :--- | :--- |
| **Python Lint (`ruff`)** | `.venv\Scripts\ruff.exe check packages apps` | **All checks passed** (`0` lint errors) |
| **Backend & Worker Suite (`pytest`)** | `.venv\Scripts\python.exe -m pytest -v` | **35 passed** across `packages/tenant-core/tests`, `apps/api/tests`, and `apps/worker/tests` |
| **JS Typecheck & PWA Build** | `pnpm -r typecheck && pnpm --filter @connect/web build` | **Exited 0** (`design-tokens`, `shared-types`, `web` built + Workbox SW generated) |
| **Playwright E2E + `axe-core`** | `pnpm --filter @connect/web test:e2e` | **5 passed**, **0 WCAG 2.0 A/AA violations** across auth screen, main shell, active HuddleBar, CanvasDrawer, and AdminAnalyticsModal |
| **Lighthouse CI (`lighthouserc.json`)** | `lhci collect && lhci assert --config=lighthouserc.json` | **Passed all assertions** on `vite preview` (`Performance: 100`, `Accessibility: 91`, `Best Practices: 96`, `SEO: 82`) |

### Tenant Isolation Proof Summary

Cross-tenant isolation is verified automatically on every change in:
- `packages/tenant-core/tests/test_tenant_core.py`: asserts `TenantDocument` rejects missing/empty `workspace_id` and `TenantScopedRepository` blocks mismatched inserts/updates/deletes and `$set`/`$unset` mutations targeting `workspace_id`.
- `apps/api/tests/test_tenant_isolation.py` & `test_demo_and_api_aliases.py`: verifies every tenant compound index begins with `workspace_id` and proves Workspace 1 users receive `403`/`404` and zero records when targeting Workspace 2 channels, messages, or aliases.
- `apps/api/tests/test_ws_gateway.py` & `test_huddles.py`: proves cross-workspace WebSocket handshakes fail with `4403`, forged `workspace_id` frames return `TENANT_MISMATCH`, and neither `message.created` nor targeted `huddle.offer`/`huddle.answer`/`huddle.ice` signaling leaks across workspaces or private channels.
- `apps/api/tests/test_canvas.py`, `test_search.py`, `test_ai_rag.py`, & `test_integrations_scheduling.py`: proves `ChannelCanvas` OCC/locks, Meilisearch queries, per-tenant FAISS indexes, HMAC webhooks, and hashed API keys stay strictly confined to `workspace_id`.

---

## Design Decisions

### 1. Cursor Pagination on `_id` (Never `skip()`)
High-volume channels accumulate tens of thousands of messages, where offset pagination (`skip(N).limit(50)`) degrades from O(1) to O(N). Connect paginates backward strictly on MongoDB's monotonic primary key (`_id < ObjectId(before_id)`) backed by compound index:
- `(workspace_id: 1, channel_id: 1, _id: -1)` (`idx_workspace_channel_cursor`)

This provides **O(log N + page_size)** seek latency at any scroll depth while keeping upward prepends immune to live inserts shifting offsets. On the client (`apps/web/src/components/MessageList.tsx`), `useLayoutEffect` + `ResizeObserver` anchor `scrollTop` by exact `scrollHeight` deltas so upward infinite scroll never jumps.

### 2. Atomic `last_seq` Unread Counters
Instead of running `COUNT(*)` per channel, each `Channel` stores a monotonically incremented `last_seq` updated atomically via `find_one_and_update({ _id, workspace_id }, { $inc: { last_seq: 1 } }, return_document=AFTER)`. Each `ChannelMember` tracks `last_read_seq` updated via `IntersectionObserver`, giving **O(1)** unread counts (`max(0, channel.last_seq - member.last_read_seq)`) and deterministic WebSocket catch-up replay (`channel.subscribe` / `resume` with `last_seq`).

### 3. Redis Pub/Sub Dynamic Room Filtering
`PubSubRoomManager` (`apps/api/src/connect_api/ws/pubsub.py`) subscribes an API worker node to `ch:{workspace_id}:{channel_id}` **only when the first local socket enters that room** and unsubscribes immediately when the last local socket leaves. Targeted WebRTC huddle signaling uses `huddle_sig:{workspace_id}:{channel_id}:{user_id}` with workspace + user verification in `_dispatch_local`. Ephemeral state (`presence:{workspace_id}:{user_id}` 45s TTL, 3s throttled typing, huddle room participants) stays in Redis only.

### 4. Pooled Tenant Isolation (`tenant-core`)
Connect uses a **pooled multi-tenant architecture** enforced across middleware slug resolution (60s Redis cache), `TenantScopedRepository` mandatory `workspace_id` injection, `workspace_id`-leading compound indexes on every tenant collection, and scoped Search / FAISS / Webhook / API key enforcement.

---

## Monorepo Layout

```text
├── apps/
│   ├── api/            # FastAPI, Beanie ODM, WS Pub/Sub Gateway, Huddles, Canvas, AI RAG
│   ├── web/            # React 18, Vite, TanStack Query/Virtual, Workbox PWA, Playwright E2E
│   └── worker/         # ARQ worker (Meilisearch sync, SSRF-safe unfurl, RAG, scheduled_msgs)
├── packages/
│   ├── design-tokens/  # CSS custom properties (tokens.css) + light/dark themes
│   ├── shared-types/   # Shared TypeScript REST & WebSocket contracts
│   └── tenant-core/    # TenantDocument, TenantScopedRepository & TenantResolutionMiddleware
├── infra/
│   └── loadtest/       # k6 5,000+ concurrent WebSocket load test (ws_load.js)
├── .github/workflows/  # CI pipeline (pytest isolation, Playwright + axe-core, Lighthouse CI)
├── docker-compose.yml  # MongoDB rs0, Redis, MinIO, Meilisearch, api, worker, web, optional coturn
└── lighthouserc.json   # Lighthouse CI thresholds
```

---

## Quick Start

### Docker Compose

```bash
cp .env.example .env
docker compose up --build
# Optional WebRTC TURN server for audio huddles:
# docker compose --profile huddle up --build
```

Seed the sample workspaces (`acme`, `globex`), 4 users (`owner`, `admin`, `member`, `guest`), public/private channels, and starter messages:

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
