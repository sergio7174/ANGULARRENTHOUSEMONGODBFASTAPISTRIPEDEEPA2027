<h1 align="center">NEXT HOUSE RENTING WITH DEEP AGENT</h1>
<h4 align="center">Full-stack house rental application with Stripe Checkout &amp; Webhooks, LangGraph HITL Agent, Security Hardening, Observability, Docker Compose, and GitHub Actions CI</h4>
<h4 align="center">Built with Next.js / Angular, TypeScript, Python FastAPI, MongoDb, Stripe, OpenTelemetry, Pino, LangSmith, Docker, and LangGraph</h4>

<p align="center">
  <a href="#-configuration--setup">Configuration &amp; Setup</a> •
  <a href="#-key-features">Key Features</a> •
  <a href="#-stripe-checkout--webhook-flow">Stripe Payments</a> •
  <a href="#-core-agent-features--architecture">AI Helper Agent</a> •
  <a href="#-security-hardening--debugging">Security &amp; Debugging</a> •
  <a href="#-observability-logging-tracing--llm-traces">Observability</a> •
  <a href="#-docker--github-actions-ci">Docker &amp; CI</a> •
  <a href="#-technologies-used-">Technologies Used</a> •
  <a href="#-screenshots">Screenshots</a> •
  <a href="#-author">Author</a>
</p>

![Status project](https://img.shields.io/badge/STATUS-Active%20Development-GREEN?style=for-the-badge)

## 🔌 Technologies Used ✔️

![Angular.js](https://img.shields.io/badge/Angular.js-000000?style=for-the-badge&logo=nextdotjs&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![Python](https://img.shields.io/badge/Python%203.13-3776AB?style=for-the-badge&logo=python&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-2496ED?style=for-the-badge&logo=docker&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-007ACC?style=for-the-badge&logo=typescript&logoColor=white)
![MongoDb](https://img.shields.io/badge/MongoDb-4169E1?style=for-the-badge&logo=postgresql&logoColor=white)
![Stripe](https://img.shields.io/badge/Stripe-008CDD?style=for-the-badge&logo=stripe&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?style=for-the-badge&logo=docker&logoColor=white)
![GitHub Actions](https://img.shields.io/badge/GitHub%20Actions-2088FF?style=for-the-badge&logo=githubactions&logoColor=white)
![Bootstrap](https://img.shields.io/badge/Bootstrap-7952B3?style=for-the-badge&logo=bootstrap&logoColor=white)
![Zod](https://img.shields.io/badge/Zod-3E67B1?style=for-the-badge&logo=zod&logoColor=white)
![OpenTelemetry](https://img.shields.io/badge/OpenTelemetry-000000?style=for-the-badge&logo=opentelemetry&logoColor=white)
![Pino](https://img.shields.io/badge/Pino-92A500?style=for-the-badge&logo=node.js&logoColor=white)
![LangSmith](https://img.shields.io/badge/LangSmith-1C3C3C?style=for-the-badge&logo=langchain&logoColor=white)
![OpenRouter](https://img.shields.io/badge/OpenRouter-6366F1?style=for-the-badge&logo=openai&logoColor=white)

---

## 🛠️ Tech Stack &amp; Architecture

- **Frontend (`:3000` / `:4200`)**: Next.js / Angular web client, React / TypeScript, Redux Toolkit / Signals, Bootstrap / CSS Modules, `PayNowButton`, `/booking/success` &amp; `/booking/cancel` pages, `AiChatWidget` with HITL interactive cards, and server `instrumentation.ts`.
- **Backend API (`:3001` in `backend-pg-python/`)**: Python 3.13 + FastAPI + SQLAlchemy (`psycopg`) handling house listings (`houses`), bookings (`booking_details` in `houserent_pg`), admin/owner/tenant workflows, Stripe Checkout (`POST /api/payments/create-checkout-session`), session verification (`GET /api/payments/verify-session`), and raw-body Stripe webhook processing (`POST /api/payments/webhook`).
- **AI Helper &amp; Agent Service (`:5155`)**: Python 3.13, FastAPI (SSE streaming &amp; `/api/agent/turn`), LangGraph / Deep Agents with tenant-scoped thread IDs (`scopedThreadId`), `MemorySaver` checkpointer keyed on `thread_id`, `interrupt()` / `Command({ resume })`, `httpx`, and `pytest` + `pytest-asyncio`.
- **Database**: PostgreSQL (`houserent_pg`) managed with SQLAlchemy / Drizzle migrations, storing relational tables (`users`, `houses`, `booking_details`) with native PostgreSQL enums (`payment_status`, `last_payment_status`), integer primary keys, foreign key constraints, and payment tracking fields (`payment_status`, `last_payment_status`, `stripe_session_id`, `paid_at`, `last_payment_date`, `updated_at`).

---

## 📸 Screenshots

📸
<br>
<img src="./SYSTEM IMAGES/ADMINDASHBOARD01.jpg" alt="project screenshot01" />
<img src="./SYSTEM IMAGES/ADMINDASHBOARD02.jpg" alt="project screenshot02" />
<img src="./SYSTEM IMAGES/ADMINDASHBOARD03.jpg" alt="project screenshot03" />
<img src="./SYSTEM IMAGES/ADMINDASHBOARD04.jpg" alt="project screenshot04" />
<img src="./SYSTEM IMAGES/MAINDASBOARD.jpg" alt="project screenshot05" />
<img src="./SYSTEM IMAGES/OWNERDASBOARD01.jpg" alt="project screenshot06" />
<img src="./SYSTEM IMAGES/OWNERDASBOARD02.jpg" alt="project screenshot07" />
<img src="./SYSTEM IMAGES/OWNERDASBOARD03.jpg" alt="project screenshot08" />
<img src="./SYSTEM IMAGES/OWNERDASBOARD04.jpg" alt="project screenshot09" />
<img src="./SYSTEM IMAGES/OWNERDASBOARD05.jpg" alt="project screenshot10" />
<img src="./SYSTEM IMAGES/OWNERDASBOARD06withagent.jpg" alt="project screenshot11" />
<img src="./SYSTEM IMAGES/TENANTDASBOARD01.jpg" alt="project screenshot12" />
<img src="./SYSTEM IMAGES/TENANTDASBOARD02.jpg" alt="project screenshot13" />
<img src="./SYSTEM IMAGES/TENTANTDASHBTRIPEPAGE.jpg" alt="project screenshot14" />
<img src="./SYSTEM IMAGES/TENTANTDASHBTRIPEPAYMENTCOMPLETE.jpg" alt="project screenshot15" />

<br>

---

## 🔑 Key Features

- **Role-Based Rental Workflows**: Support for Tenant, Owner, and Admin flows—browsing and managing houses, bookings, maintenance requests, and accounts.
- **Stripe Checkout &amp; Idempotent Webhooks**: Creates Stripe Checkout sessions from booking/house pricing, redirects via `PayNowButton`, handles `/booking/success` and `/booking/cancel`, verifies `Stripe-Signature` using raw request bodies (`await request.body()`), checks `session.payment_status == "paid"`, and prevents duplicate updates on retries.
- **LangGraph HITL Agent (`scopedThreadId` + `interrupt()` / `Command({ resume })`)**: Isolates threads per tenant (`<tenantId>::<threadId>`), pauses before write actions (`create_booking`, `create_house_listing`) for explicit human approval or rejection, and logs structured domain IDs (`scopedThreadId`, `bookingId`, `houseCode`) without dumping raw payloads.
- **Security Policy &amp; Validation**: Enforces Pydantic / Zod / positive-integer ID checks across routes and services, restricts CORS origins, and redacts sensitive headers (`authorization`, `cookie`, `stripe-signature`) in logs.
- **Structured Logging, Distributed Tracing &amp; Debugging**: Combines structured logs (`pino` / `pino-http` / FastAPI logs), OpenTelemetry `traceId`/`spanId` context injection, LangSmith tracing metadata (`tenant_id`, `raw_thread_id`, `is_resume`), and local VS Code / terminal debugging workflows.
- **Containerized Local Run (`Docker Compose`) &amp; Automated CI (`GitHub Actions`)**: Runs services cleanly via `docker compose up --build` and validates changes on `push` and `pull_request` to `main`.

---

## 💳 Stripe Checkout &amp; Webhook Flow

1. **Create Session (`POST /api/payments/create-checkout-session`)**: Looks up the tenant's target booking (`ORDER BY booked_at DESC`), resolves the matching `House` (`house_id`), computes `unit_amount` in cents, creates the Stripe Checkout Session with `metadata: { bookingId }`, saves `stripe_session_id` and `updated_at` in `booking_details`, and returns `{ url, sessionId }`.
2. **Frontend Redirect &amp; Return Pages**: The frontend calls the backend and redirects to Stripe Checkout, returning to `/booking/success?session_id={CHECKOUT_SESSION_ID}` (calling `GET /api/payments/verify-session`) or `/booking/cancel?booking_id=...`.
3. **Webhook Verification &amp; Idempotency (`POST /api/payments/webhook`)**: Reads the raw request body (`await request.body()`), verifies `Stripe-Signature` via `STRIPE_WEBHOOK_SECRET`, confirms `session.payment_status == "paid"`, and updates `booking_details` in `houserent_pg` (`stripe_session_id`, `last_payment_status = 'Completed'`, `payment_status = 'paid'`, `last_payment_date`, `paid_at`, `updated_at`) with explicit PostgreSQL enum casts.

For local webhook forwarding with Stripe CLI:

```powershell
stripe listen --events checkout.session.completed --forward-to localhost:8000/api/payments/webhook

```
---
```
🤖 Core Agent Features & Architecture

    Tenant-Isolated Checkpointed Threads: Builds scopedThreadId from tenant context and raw thread_id so conversations and interrupted states stay isolated across tenants.

    Human-in-the-Loop (HITL) Approval / Rejection: High-impact write tools (create_booking, create_house_listing) interrupt execution and resume via Command({ resume }) upon user approval or rejection in the frontend chat widget or API client.

    Observability Metadata: Attaches tenant_id, raw_thread_id, and is_resume to LangSmith runs while keeping logs focused on domain IDs and counts.

```
---
```
🛡️ Security Hardening & Debugging

    Middleware & Router Order: Mounts FastAPI routers cleanly with raw Stripe webhook signature verification, JSON/form parsing, structured validation, and explicit CORS origin configuration.

    Input Validation: Validates IDs and query/body parameters with Pydantic schemas and positive-integer checks, returning structured 400 / 404 responses on invalid inputs.

    Secret Hygiene: All .env files are excluded via .gitignore; only .env.example with placeholder values is committed to version control.

    Local Debugging: Runs FastAPI with uvicorn (--reload), serves the frontend locally, and inspects live API/SQL logs alongside browser DevTools network and console diagnostics.
```
---
```
📡 Observability (Logging, Tracing & LLM Traces)

    Structured Logs & pino-http: Logs structured request/response details and service outcomes (info, warn, error) with automatic redaction of authorization, cookie, and stripe-signature.

    OpenTelemetry (instrumentation.ts): Registers tracing instrumentation to inject active traceId and spanId values into logs and export spans when OTEL_EXPORTER_OTLP_ENDPOINT is configured.

    LangSmith (LANGSMITH_TRACING=true): Captures LangGraph node execution, tool calls, HITL interrupts/resumes, and tenant/thread metadata.

```
---
```
⚙️ Configuration & Setup

    Copy .env.example to .env in backend-pg-python/ and populate your local credentials:

Fragmento de código

# Server & PostgreSQL Database (houserent_pg)
MODE="DEVELOPMENT"
DATABASE_URL="postgresql+psycopg://postgres:postgres@localhost:5432/houserent_pg"
JWT_SECRETKEY="replace_with_a_strong_random_secret"
CLIENT_URL="http://localhost:4200"
FRONTEND_URL="http://localhost:4200"

# Stripe Payments
STRIPE_SECRET_KEY="sk_test_your_stripe_secret_key"
STRIPE_WEBHOOK_SECRET="whsec_your_stripe_webhook_secret"

# LLM Providers & Agent Tenant Config
OPENAI_API_KEY="sk-proj-your_openai_api_key"
OPENROUTER_API_KEY="sk-or-v1-your_openrouter_api_key"
DEFAULT_TENANT_ID="default-tenant"

# Observability (Logging, OpenTelemetry & LangSmith)
LOG_LEVEL="info"
OTEL_SERVICE_NAME="nexthouserenting-fastapi-backend"
# OTEL_EXPORTER_OTLP_ENDPOINT="http://localhost:4318"
LANGSMITH_TRACING="true"
LANGSMITH_API_KEY="lsv2_your_langsmith_api_key"
LANGSMITH_PROJECT="nexthouserenting-agent"

    Install dependencies and run locally:

PowerShell

# Backend FastAPI (:3001)
cd backend-pg-python
pip install -r requirements.txt
uvicorn app.main:app --reload --host 0.0.0.0 --port 3001

# Frontend
cd ../renthouseappsignals
npm install
npm start
```
---
```
🐳 Docker & GitHub Actions CI

    Docker Compose: Builds and runs the PostgreSQL (houserent_pg), FastAPI backend (:3001), and frontend (:4200 / :3000) services together:

PowerShell

docker compose up --build

```
---
```
GitHub Actions CI (.github/workflows/main.yml): Runs PostgreSQL 18 service checks, SQL migrations, backend-pg build/lint/tests, renthouseappsignals Angular 18 production build, and docker compose config / build validation on pushes and pull requests.

```
---
```
👤 Author

    Sergio Moncada — Full-Stack & AI Agent Developer 2027

```
