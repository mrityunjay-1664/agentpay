# AgentPay — Autonomous Intent-to-Checkout Commerce Agent

A machine-to-machine conversational agent that negotiates, verifies inventory, and initiates secure one-click checkout across multiple merchant APIs.

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        ORCHESTRATOR (LangGraph)                 │
│  State Machine: SEARCH → VERIFY → NEGOTIATE → PAY → FULFILL     │
└─────────────────────────────────────────────────────────────────┘
         │                    │                │
         ▼                    ▼                ▼
┌───────────────┐    ┌───────────────┐  ┌───────────────┐
│  SCRAPER      │    │  MERCHANT     │  │  SETTLEMENT   │
│  AGENT        │    │  API AGENT    │  │  AGENT        │
│               │    │               │  │               │
│ • Playwright  │    │ • REST/GraphQL│  │ • Razorpay    │
│ • Selectors   │    │   adapters    │  │   Smart Links │
│ • Rate limit  │    │ • Inventory   │  │ • UPI Mandate │
│ • Cache       │    │   check       │  │ • Webhook     │
└───────────────┘    └───────────────┘  └───────────────┘
         │                    │                │
         └────────────────────┼────────────────┘
                              ▼
                    ┌───────────────────┐
                    │   REDIS SESSION   │
                    │   STATE STORE     │
                    └───────────────────┘
```

## Features

- **Multi-agent orchestration** using LangGraph for stateful workflows
- **Browser automation** with Playwright for scraping merchant sites
- **Merchant API adapters** for programmatic access (REST, GraphQL, Shopify)
- **Razorpay integration** for Payment Links and UPI Mandates
- **Real-time inventory verification** across multiple merchants
- **Webhook-driven fulfillment** triggered by payment confirmation
- **Session persistence** in Redis with full conversation history
- **REST API** for chat interface and webhook handling
- **React + WhatsApp UI** (planned)

## Quick Start

### Prerequisites

- Python 3.11+
- Redis 7+
- Razorpay account (for payments)

### Installation

```bash
# Clone and navigate
cd projects/agentpay

# Install dependencies
pip install -e .[dev]

# Or with uv (recommended)
uv pip install -e .[dev]

# Install Playwright browsers
playwright install chromium
```

### Configuration

```bash
# Copy example env and configure
cp .env.example .env

# Edit .env with your credentials:
# - RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET, RAZORPAY_WEBHOOK_SECRET
# - REDIS_URL (if not default)
```

### Running

```bash
# Using Docker (recommended)
docker-compose up

# Or locally
uvicorn app.main:app --reload
```

The API will be available at `http://localhost:8000`

### API Endpoints

| Endpoint | Method | Description |
|----------|--------|-------------|
| `/chat` | POST | Send a chat message to the agent |
| `/chat/session` | POST | Create a new session |
| `/chat/session/{id}` | GET | Get session details |
| `/chat/session/{id}/select` | POST | Select products for purchase |
| `/chat/session/{id}/candidates` | GET | Get product candidates |
| `/webhook/razorpay` | POST | Razorpay webhook handler |
| `/health` | GET | Health check |
| `/health/ready` | GET | Readiness check |

### Example Usage

```bash
# Create a session
curl -X POST http://localhost:8000/chat/session \
  -H "Content-Type: application/json" \
  -d '{"user_id": "user123", "intent": "Buy iPhone 15 under 70000"}'

# Chat with the agent
curl -X POST http://localhost:8000/chat \
  -H "Content-Type: application/json" \
  -d '{"message": "I want to buy an iPhone 15", "session_id": "..."}'

# Select products (after seeing candidates)
curl -X POST http://localhost:8000/chat/session/{id}/select \
  -H "Content-Type: application/json" \
  -d '{"product_ids": ["uuid1", "uuid2"]}'
```

## Project Structure

```
agentpay/
├── app/
│   ├── main.py                 # FastAPI application
│   ├── config.py               # Configuration management
│   ├── database.py             # Redis connection pool
│   ├── models/                 # Pydantic models
│   │   ├── session.py          # Session & cart state
│   │   ├── product.py          # Product & inventory
│   │   └── payment.py          # Payment & webhooks
│   ├── services/               # Core services
│   │   ├── redis_service.py    # Session & cache ops
│   │   ├── selector_registry.py # Merchant selectors
│   │   └── cache_service.py    # Product cache
│   ├── agents/                 # Agent implementations
│   │   ├── scraper_agent.py    # Browser automation
│   │   ├── merchant_agent.py   # API adapters
│   │   ├── settlement_agent.py # Razorpay + fulfillment
│   │   └── orchestrator.py     # LangGraph state machine
│   └── api/routes/             # API endpoints
│       ├── chat.py             # Conversational API
│       ├── webhook.py          # Payment webhooks
│       └── health.py           # Health checks
├── selectors/                  # Merchant selector configs
├── ui/                         # Frontend (React, WhatsApp)
├── tests/                      # Test suite
├── scripts/                    # Utility scripts
├── pyproject.toml              # Dependencies
├── docker-compose.yml          # Local development stack
├── Dockerfile                  # Container image
└── .env.example                # Environment template
```

## Development

### Running Tests

```bash
# Unit tests
pytest tests/unit -v

# Integration tests (requires Redis)
pytest tests/integration -v

# All tests
pytest
```

### Code Quality

```bash
# Lint
ruff check .

# Format
ruff format .

# Type check
mypy app/
```

### Adding New Merchants

1. Add selector YAML in `selectors/{merchant}.yaml`
2. Implement adapter in `app/agents/merchant_agent.py` (or use GenericRESTAdapter)
3. Register in merchant agent initialization

## Deployment

### Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `RAZORPAY_KEY_ID` | Yes | Razorpay key ID |
| `RAZORPAY_KEY_SECRET` | Yes | Razorpay key secret |
| `RAZORPAY_WEBHOOK_SECRET` | Yes | Webhook signing secret |
| `REDIS_URL` | Yes | Redis connection URL |
| `ENVIRONMENT` | No | `development`/`staging`/`production` |

### Production Checklist

- [ ] Set `ENVIRONMENT=production`
- [ ] Configure `ALLOWED_ORIGINS` for CORS
- [ ] Set up API keys for authentication
- [ ] Configure Razorpay webhook URL in dashboard
- [ ] Set up SSL/TLS termination
- [ ] Configure Redis persistence
- [ ] Set up monitoring (Prometheus/Grafana)
- [ ] Configure logging aggregation

## Roadmap

- [ ] React chat UI with product cards
- [ ] WhatsApp Business API integration
- [ ] Coupon/discount engine
- [ ] Price history tracking
- [ ] Multi-merchant cart (split orders)
- [ ] Voice interface
- [ ] Scheduled/recurring purchases
- [ ] Analytics dashboard

## Production Status

**Status: Portfolio-Ready (Interview-Ready).** Key architecture implemented with production-grade patterns. All critical gaps addressed in codebase updates (see commits).

| Area | Gap | Why It Matters |
|------|-----|----------------|
| **Merchant Integrations** | Only demo adapter; Amazon/Flipkart scrapers are brittle (no CAPTCHA handling, proxy rotation, session persistence) | Real merchants need stable APIs or robust scraping |
| **Razorpay Testing** | All tests use mocks; never hit real Razorpay sandbox | Can't verify real webhook flows, payment links, mandates |
| **Authentication** | API key middleware exists but no user auth, no session-to-user binding | Multi-tenant fintech needs proper auth |
| **Observability** | Structured logging exists; no metrics, tracing, alerting | Production needs SLOs, error budgets, on-call |
| **Database** | Redis-only sessions; no durable order history, audit trail | Financial systems need ACID, reconciliation |
| **Idempotency** | Webhook has it; `/chat` and other endpoints don't | Duplicate messages = duplicate orders |
| **Reconciliation** | Job exists but never tested against real Razorpay settlements | Daily settlement matching is critical for fintech |
| **CI/CD** | GitHub Actions defined but not wired to real environments | Need automated test → staging → prod |
| **Security** | No input sanitization on all endpoints, secrets in `.env` | Fintech requires PCI DSS awareness |
| **Testing** | No contract tests for merchant adapters, no load testing | Need confidence before real money |

### What Razorpay (or any Fintech) Would Look For

1. **Real Razorpay Integration** — Payment Links + Webhooks + Mandates tested against **sandbox** (not mocks)
2. **Idempotency Everywhere** — Every mutating endpoint (`/chat`, `/checkout`, webhook)
3. **Reconciliation** — Daily job matching Razorpay payouts ↔ orders with discrepancy alerts
4. **Observability** — Structured JSON logs, metrics (latency, error rates), Sentry/equivalent, on-call rotation
5. **Security** — Rate limiting, input validation, secrets management (Vault/AWS Secrets Manager), PCI DSS awareness
6. **Clean Code** — No `print()` in production paths, no dead code, no `datetime.utcnow()` deprecation
7. **Database** — PostgreSQL for orders/payments/users with proper migrations
8. **Auth** — OAuth2/OIDC, JWT, session management, RBAC
9. **Contract Tests** — Merchant adapter contracts, webhook schema validation
10. **Load Testing** — k6/Locust for concurrent sessions

---

## License

MIT