# NetSpace IPAM

**Intelligent IP Address Management & VLSM Subnet Planning Platform.**

A full-stack IPAM tool: authoritative backend calculation engine (FastAPI +
SQLAlchemy + Alembic) with a React + TypeScript frontend. Every allocation,
validation and report is computed server-side — the UI is a thin client.

## Features

- **Subnet calculator** — IPv4/IPv6 properties, usable hosts, wildcard,
  class/scope, required-prefix lookups, split and summarize (supernetting) tools.
- **VLSM planner** — largest-first, aligned first-fit allocation with growth
  percentages, reserved addresses, VLANs and **gateway-pinned subnets**;
  preview → save as plan → activate (transactional commit to inventory).
- **IPAM inventory** — networks, subnets, tracked IP addresses, departments;
  containment / alignment / overlap validation on every write, full audit trail,
  utilization meters, reservations/release and per-resource history.
- **Allocation plans** — saved, recalculatable, previewable plans with
  draft → active → archived lifecycle and conflict detection on activation.
- **Reports** — CSV, Excel (XLSX) and PDF exports plus print-optimized views.
- **Dashboard** — utilization meters, near-capacity warnings, conflict list,
  recent activity.
- **Automation inventory** — site registry, site-scoped VLANs, devices and
  interfaces with IP-to-interface assignments, and hashed, scoped machine
  tokens for automation clients (API only; see `docs/API.md`).
- **Authentication and roles** — every inventory, planning, report and
  dashboard read requires sign-in; bearer-token login, viewer/operator/admin
  permissions, admin-only user administration, optional Neon Auth sign-in.
  Login and Neon session exchange are rate limited per client IP, shared
  across workers through Redis when `NETSPACE_REDIS_URL` is set.

## Screenshots

Shown with the enterprise demo dataset (`backend/scripts/seed_enterprise.py`).

![Dashboard: network utilization, address space and recent activity](docs/screenshots/dashboard.png)

| | |
| --- | --- |
| ![Network detail with computed properties and subnets](docs/screenshots/network-detail.png) | ![VLSM planner preview for 192.168.10.0/24](docs/screenshots/vlsm-planner.png) |
| Network detail: computed properties, subnets, utilization and lifecycle status | VLSM planner: department requirements and the previewed allocation |
| ![Active allocation plan with allocations and remaining ranges](docs/screenshots/allocation-plan.png) | ![Dashboard in the dark theme](docs/screenshots/dashboard-dark.png) |
| Allocation plan: allocations, remaining ranges, exports and lifecycle actions | Dark theme |

## Quick start (local development)

Backend (terminal 1):

```bash
cd backend
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
alembic upgrade head
python scripts/create_admin.py                        # first account; prompts for a password
uvicorn app.main:app --port 8000
```

Every page needs a signed-in account, so create one first (or load the demo
dataset below, which creates `admin`, `operator` and `viewer`).

Frontend (terminal 2):

```bash
cd frontend
npm install
npm run dev            # http://localhost:5173 (proxies /api to :8000;
                       # set NETSPACE_BACKEND_URL for another port)
```

Optional — load the realistic enterprise demo dataset (multi-site topology,
VLANs, tracked IPs, plans; backs up and resets the dev DB):

```bash
cd backend
NETSPACE_SEED_ADMIN_PASSWORD='choose-a-password' \
NETSPACE_SEED_OPERATOR_PASSWORD='choose-a-password' \
NETSPACE_SEED_VIEWER_PASSWORD='choose-a-password' \
.venv/bin/python scripts/seed_enterprise.py
# Windows: set the same variables, then .venv\Scripts\python.exe scripts/seed_enterprise.py
# see docs/DATA.md for dataset contents and account handling
```

## Optional: Neon (PostgreSQL + Managed Auth)

The app runs on SQLite out of the box. To use the Postgres store and managed
identity, link the Neon project (`neon link`) and copy the injected variables
into `backend/.env` as `NETSPACE_DATABASE_URL` (pooled URL) plus
`NEON_AUTH_BASE_URL` / `NEON_AUTH_JWKS_URL`; set `VITE_NEON_AUTH_URL` in
`frontend/.env.local`. Run migrations with the **direct** (unpooled) URL, then
open `/neon-signin`. Details: `docs/ARCHITECTURE.md` (Known constraints →
Neon).

## Quick start (Docker)

```bash
export NETSPACE_AUTH_SECRET="$(openssl rand -hex 32)"   # or put it in ./.env
docker compose up --build
# frontend  → http://localhost:8080
# backend   → http://localhost:8000  (docs at /docs)
```

The stack runs the backend, the frontend, and Redis for login rate limits
shared across workers. Running the backend with more than one worker outside
compose? Set `NETSPACE_REDIS_URL`; without it each worker keeps its own count.
Create the first account inside the backend container with
`docker compose exec backend python scripts/create_admin.py`.

### Published images

Each release tag builds and publishes two images to GitHub Container Registry
(`.github/workflows/publish-images.yml`), tagged with the version and `latest`.
The workflow then adds these pull commands to the tag's GitHub Release,
creating the release with generated notes if it does not exist yet:

```bash
docker pull ghcr.io/kiamamartin/netspace-ipam-backend:1.1.4
docker pull ghcr.io/kiamamartin/netspace-ipam-frontend:1.1.4
```

The frontend's nginx forwards `/api` to a host named `backend` on port 8000,
so run both on one network with the backend reachable under that name, and
give the backend the same environment as in `docker-compose.yml`
(`NETSPACE_AUTH_SECRET` at least). The backend applies database migrations
when it starts. Releases and their notes are on the
[GitHub Releases page](https://github.com/kiamamartin/netspace-ipam/releases).

## Verification

```bash
make release-check                          # backend pytest -q (255 tests) + ruff,
                                            # frontend tsc + vite build + oxlint
# with the backend and vite dev running (SMOKE_BASE defaults to :5173):
cd frontend && SMOKE_USER=admin SMOKE_PASS='...' npm run test:ui
                                            # headless-browser smoke test (27 checks)
cd frontend && SMOKE_USER=admin SMOKE_PASS='...' npm run test:a11y
                                            # axe-core WCAG 2.x A/AA audit, 7 pages
make verify                                 # adds pip check, lockfile and secrets gates;
                                            # its health gate needs a running backend
```

Two Redis tests run only when `NETSPACE_TEST_REDIS_URL` points at a Redis
server, and the concurrency suite runs on PostgreSQL when
`NETSPACE_TEST_POSTGRES_URL` is set; otherwise they are skipped or use SQLite.

## Repository layout

```
backend/            FastAPI app, VLSM engine, Alembic migrations, tests
frontend/           React + TS app (Vite): Ark UI design system, light/dark
                    themes, print stylesheet, oxlint, UI smoke test
docker-compose.yml  One-command stack (backend + frontend + Redis + volume)
docs/               API reference, architecture, user guide, runbooks,
                    demo data, docs maintenance policy
DELIVERY.md         Delivery report: acceptance criteria & verification
```

See `docs/API.md` for the endpoint reference, `docs/ARCHITECTURE.md` for the
full-stack architecture, `docs/USER-GUIDE.md` for using the app,
`docs/RUNBOOKS.md` for operations, and `DELIVERY.md` for the
acceptance/verification report and release history. `docs/README.md` defines how those docs are kept current.
