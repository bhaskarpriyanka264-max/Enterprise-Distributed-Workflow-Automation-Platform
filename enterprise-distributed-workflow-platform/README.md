# FlowOps — Enterprise Distributed Workflow Automation Platform

A full-stack workflow automation platform built around a FastAPI control plane, PostgreSQL persistence, Redis Streams, independently scalable workers, and a separate interval scheduler. It includes an authenticated web console, workflow designer, execution inspector, event audit log, retries, and health monitoring.

> **Project status:** Local development / portfolio project. The included Docker Compose stack is the intended end-to-end runtime. Before production use, complete the hardening checklist near the end of this document.

## Highlights

- **Distributed architecture:** API, Redis queue, worker service, scheduler service, and PostgreSQL run as separate containers.
- **Event-driven execution:** The API publishes execution messages to a Redis Stream. Consumer-group workers claim messages and acknowledge them after processing.
- **Scheduled automation:** A separate scheduler dispatches enabled interval-based workflows. PostgreSQL row locking prevents duplicate dispatch when multiple scheduler replicas are used.
- **Workflow DSL:** A validated JSON step model supports variable assignment, structured logs, arithmetic, bounded delays, and assertions.
- **Reliability features:** Configurable retries, execution state transitions, progress tracking, persisted step logs, worker message recovery, and service heartbeats.
- **Security baseline:** Passwords are PBKDF2-HMAC-SHA256 hashed; API access uses signed, expiring bearer tokens; all business APIs require authentication.
- **Operations UI:** Responsive dashboard, workflow catalog and editor, run controls, execution history, detailed logs/results, and activity timeline.
- **Test coverage:** Unit tests for the workflow engine and authentication plus an API integration test using SQLite and a mocked queue publisher.

## Architecture

```mermaid
flowchart LR
    U[Operator / Browser] -->|HTTPS in deployment| API[FastAPI API + Web UI]
    API --> DB[(PostgreSQL)]
    API --> Q[(Redis Streams)]
    S[Scheduler service] --> DB
    S --> Q
    Q --> W1[Worker 1]
    Q --> W2[Worker 2..N]
    W1 --> DB
    W2 --> DB
    API -. health / heartbeat .-> Q
    S -. heartbeat .-> Q
    W1 -. heartbeat .-> Q
```

### Services

| Service | Responsibility | Scaling |
|---|---|---|
| `api` | Authentication, workflow CRUD, run requests, dashboard, activity and static UI | Add API replicas behind a reverse proxy |
| `db` | Durable workflow definitions, executions, logs and events | PostgreSQL managed service / HA setup |
| `redis` | Execution stream, consumer group and service heartbeats | Redis managed service / HA setup |
| `worker` | Claims queued work and executes workflow steps | Scale horizontally with `--scale worker=N` |
| `scheduler` | Finds due workflows and enqueues scheduled executions | Can be replicated; row locks avoid duplicate dispatch |

## Quick start (Docker — recommended)

### Requirements

- Docker Engine 24+ (or a compatible recent Docker Desktop release)
- Docker Compose v2
- Ports `8000`, `5432`, and `6379` available (only port `8000` is published to the host by default)

### 1. Configure environment

```bash
cp .env.example .env
```

Edit `.env`. At minimum, change `POSTGRES_PASSWORD`, `APP_SECRET_KEY`, and `ADMIN_PASSWORD`. Keep the password embedded in `DATABASE_URL` synchronized with `POSTGRES_PASSWORD`:

```dotenv
POSTGRES_PASSWORD=your-strong-database-password
DATABASE_URL=postgresql+psycopg://workflow_app:your-strong-database-password@db:5432/workflow_platform
APP_SECRET_KEY=use-a-long-random-secret-value-of-at-least-32-characters
ADMIN_USERNAME=admin
ADMIN_PASSWORD=your-strong-admin-password
```

### 2. Build and start the platform

```bash
docker compose up --build -d
```

The first build downloads the base images and Python packages. Check service health:

```bash
docker compose ps
docker compose logs -f api worker scheduler
```

### 3. Open the application

Visit **http://localhost:8000**.

Default credentials when you have not changed the environment file:

- Username: `admin`
- Password: `ChangeMe123!`

Change these credentials before using the platform outside a local demo environment. The API's interactive documentation is at **http://localhost:8000/docs**.

### 4. Stop the platform

```bash
docker compose down
```

To also delete the PostgreSQL and Redis volumes (this permanently removes local project data):

```bash
docker compose down -v
```

## Run multiple workers

The execution service uses a Redis consumer group, so worker replicas share the same stream and divide queued work:

```bash
docker compose up --build -d --scale worker=3
```

Check the worker logs:

```bash
docker compose logs -f worker
```

The `worker` service has no fixed container name so Compose can create multiple replicas.

## Workflow step reference

A workflow is a JSON array containing **1–50 ordered steps**. The designer provides a sample. You can also paste your own JSON.

### `set` — assign a value

```json
{ "action": "set", "key": "customer", "value": "Acme" }
```

### `log` — append an execution log entry

```json
{ "action": "log", "message": "Processing {{customer}}" }
```

### `math` — calculate a numeric value

```json
{ "action": "math", "key": "invoice_total", "operation": "multiply", "left": "{{unit_price}}", "right": "{{quantity}}" }
```

Operations: `add`, `subtract`, `multiply`, `divide`. Division by zero and non-finite values fail the step.

### `delay` — wait for a bounded number of seconds

```json
{ "action": "delay", "seconds": 2 }
```

The allowed delay is `0`–`30` seconds per step to keep demo workflows bounded.

### `assert` — verify a condition

```json
{ "action": "assert", "key": "invoice_total", "equals": 250, "message": "Invoice total did not match" }
```

A failed assertion fails the execution and enters the retry policy. The optional message overrides the generated assertion message.

### Variable interpolation

Use `{{variable_name}}` in log messages or as a complete operand/value to read the current workflow context. For example, `"left": "{{unit_price}}"` reads the value assigned to `unit_price` by an earlier step. Execution API requests may provide initial variables through `input_data`.

## API overview

All endpoints under `/api` except login require `Authorization: Bearer <access_token>`.

| Method | Endpoint | Description |
|---|---|---|
| `POST` | `/api/auth/login` | Authenticate and receive an access token |
| `GET` | `/api/auth/me` | Current user |
| `GET` | `/api/dashboard` | Platform totals, service heartbeats, recent runs |
| `GET` | `/api/workflows` | List workflow definitions |
| `POST` | `/api/workflows` | Create a workflow |
| `GET` | `/api/workflows/{id}` | Fetch one workflow |
| `PUT` | `/api/workflows/{id}` | Replace/update a workflow definition |
| `DELETE` | `/api/workflows/{id}` | Delete a definition; retain execution history |
| `POST` | `/api/workflows/{id}/run` | Queue a manual execution |
| `GET` | `/api/executions` | List execution summaries; supports `limit` and `status` |
| `GET` | `/api/executions/{id}` | Execution details, logs, input and final context |
| `GET` | `/api/events` | Recent workspace activity |
| `GET` | `/health` | Database and Redis dependency health |

Example login and workflow run using `curl`:

```bash
TOKEN=$(curl -s http://localhost:8000/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"ChangeMe123!"}' | python -c "import sys,json; print(json.load(sys.stdin)['access_token'])")

curl -s http://localhost:8000/api/workflows \
  -H "Authorization: Bearer $TOKEN"

curl -s -X POST http://localhost:8000/api/workflows/1/run \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"input_data":{"request_id":"demo-001"}}'
```

## Local tests

The tests do not require a running PostgreSQL or Redis instance. The API integration test uses an isolated SQLite database and replaces the Redis publisher with a test stub.

```bash
python -m venv .venv
# macOS / Linux
source .venv/bin/activate
# Windows PowerShell
# .venv\Scripts\Activate.ps1
pip install -r requirements.txt
python -m pytest
```

To run the application outside Docker, set `DATABASE_URL` to a reachable PostgreSQL URL and `REDIS_URL` to a reachable Redis URL, then run the three processes in separate terminals:

```bash
uvicorn app.main:app --reload --port 8000
python -m app.worker
python -m app.scheduler
```

For the simplest reproducible end-to-end startup, use Docker Compose as described above.

## Data model

- `users`: login identity and password hash.
- `workflows`: reusable JSON step definition, enablement, interval, next due time and retry policy.
- `executions`: one durable record per manual or scheduled run, with lifecycle state, attempts, progress, context and logs.
- `events`: append-style activity feed for workflow and execution lifecycle events.

## Execution lifecycle

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running: Worker claims message
    running --> succeeded: All steps complete
    running --> queued: Retry available
    running --> failed: No retries left / permanent failure
    succeeded --> [*]
    failed --> [*]
```

## Configuration reference

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | Compose PostgreSQL URL | SQLAlchemy database connection |
| `REDIS_URL` | `redis://redis:6379/0` | Redis connection |
| `APP_SECRET_KEY` | Development fallback | HMAC signing key for access tokens |
| `ADMIN_USERNAME` | `admin` | Bootstrap admin username |
| `ADMIN_PASSWORD` | `ChangeMe123!` | Bootstrap admin password |
| `ACCESS_TOKEN_MINUTES` | `720` | Access-token lifetime |
| `LOG_LEVEL` | `INFO` | Python log level |
| `APP_PORT` | `8000` | Host port published by Compose |

## Production hardening checklist

This repository is designed to be a strong, runnable portfolio project, not a claim of production certification. Before exposing it to real users or sensitive workloads:

1. Terminate TLS at a reverse proxy / ingress and restrict network access to PostgreSQL and Redis.
2. Store secrets in a secret manager; use unique, high-entropy passwords and an `APP_SECRET_KEY` of at least 32 random bytes.
3. Add database migrations (for example, Alembic), backup/restore procedures, and tested retention policies.
4. Add role-based access control, account provisioning, password reset, rate limiting, and audit controls appropriate to your organization.
5. Add structured logs, metrics, tracing, alerting, and queue-lag / dead-letter monitoring.
6. Review worker isolation, workflow quotas, concurrency limits, idempotency requirements, and retry/backoff policies for your workloads.
7. Configure Redis persistence / HA and PostgreSQL HA according to the recovery objectives.
8. Add security review and load / chaos testing for the expected deployment topology.

## Repository layout

```text
enterprise-distributed-workflow-platform/
├── app/
│   ├── static/              # Responsive web console
│   ├── auth.py              # Password hashing and signed bearer tokens
│   ├── config.py            # Environment configuration
│   ├── database.py          # SQLAlchemy engine and session lifecycle
│   ├── events.py             # Audit event helper
│   ├── main.py              # FastAPI routes and UI hosting
│   ├── models.py            # Persistent data models
│   ├── queue.py              # Redis Streams publisher
│   ├── scheduler.py         # Due-workflow dispatcher process
│   ├── worker.py            # Distributed execution consumer
│   └── workflow_engine.py   # Validated workflow step runtime
├── tests/                   # Unit and API integration tests
├── .env.example
├── docker-compose.yml
├── Dockerfile
├── Makefile
├── requirements.txt
└── README.md
```

## License

MIT. See `LICENSE`.
