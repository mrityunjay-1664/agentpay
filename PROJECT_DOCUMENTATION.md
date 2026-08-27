# AgentPay — Complete Project Documentation

**Version:** 0.1.0  
**Last Updated:** 2026-08-23  
**Status:** Production-Ready Core (MVP Complete)

---

## 📋 Executive Summary

AgentPay is an **autonomous multi-agent commerce platform** that enables conversational, intent-to-checkout shopping across multiple merchants. Users interact via natural language (chat/WhatsApp), and the system autonomously searches products, verifies inventory, negotiates prices, generates payment links, and triggers fulfillment — all without manual navigation of e-commerce sites.

### Core Value Proposition
- **Conversational Commerce**: "I want iPhone 15 under 70k" → autonomous end-to-end checkout
- **Multi-Merchant Aggregation**: Searches Amazon, Flipkart, Shopify stores simultaneously
- **Real-Time Verification**: Live inventory + price checks before payment
- **Secure Payments**: Razorpay Smart Links + UPI Mandates with webhook-driven fulfillment
- **Agentic Architecture**: LangGraph state machine with saga-based rollback

---

## 🏗️ System Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        CLIENT LAYER                             │
│  ┌─────────────────┐         ┌─────────────────┐              │
│  │  React Web UI   │         │  WhatsApp Bot   │              │
│  │  (Planned)      │         │  (Planned)      │              │
│  └────────┬────────┘         └────────┬────────┘              │
└───────────┼───────────────────────────┼───────────────────────┘
            │                           │
            ▼                           ▼
┌─────────────────────────────────────────────────────────────────┐
│                      API GATEWAY (FastAPI)                      │
│  ┌─────────────┐  ┌─────────────┐  ┌─────────────┐            │
│  │   /chat     │  │ /webhook    │  │  /health    │            │
│  │  Sessions   │  │  Razorpay   │  │  Ready/Live │            │
│  └─────────────┘  └─────────────┘  └─────────────┘            │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │ Middleware: JWT Auth │ Sliding Window Rate Limit       │   │
│  └─────────────────────────────────────────────────────────┘   │
└────────────────────────────────┬────────────────────────────────┘
                                 │
                                 ▼
┌─────────────────────────────────────────────────────────────────┐
│                  ORCHESTRATOR (LangGraph)                       │
│  State Machine: INIT → SEARCH → VERIFY → NEGOTIATE → PAY        │
│                      → FULFILL → COMPLETE/FAIL                  │
│  ┌─────────────────────────────────────────────────────────┐   │
│  │  Saga Execution: execute_checkout_saga()                │   │
│  │  - prepare_cart → process_payment → finalize_order      │   │
│  │  - On failure: reverse compensation (release_cart)      │   │
│  └─────────────────────────────────────────────────────────┘   │
└──────────┬───────────────────────────┬─────────────────────────┘
           │                           │                           │
           ▼                           ▼                           ▼
┌──────────────────┐        ┌──────────────────┐        ┌──────────────────┐
│  SCRAPER AGENT   │        │ MERCHANT AGENT   │        │ SETTLEMENT AGENT │
│  ┌────────────┐  │        │ ┌────────────┐   │        │ ┌────────────┐   │
│  │Playwright  │  │        │ │REST/GraphQL│   │        │ │ Razorpay   │   │
│  │Stealth     │  │        │ │Adapters    │   │        │ │ Smart Links│   │
│  │Selectors   │  │        │ │Inventory   │   │        │ │ UPI Mandate│   │
│  │Rate Limit  │  │        │ │Cart Ops    │   │        │ │ Webhooks   │   │
│  └────────────┘  │        │ └────────────┘   │        │ └────────────┘   │
└──────────────────┘        └──────────────────┘        └──────────────────┘
           │                           │                           │
           └───────────────────────────┼───────────────────────────┘
                                       ▼
┌─────────────────────────────────────────────────────────────────┐
│                    STATE & DATA LAYER                           │
│  ┌─────────────────────┐  ┌─────────────────────────────────┐  │
│  │ Redis (Primary)     │  │ PostgreSQL (Planned)            │  │
│  │ - Session State     │  │ - Orders & Payments             │  │
│  │ - Rate Limits (SS)  │  │ - Product Catalog               │  │
│  │ - Cache (Products)  │  │ - User Profiles                 │  │
│  │ - Idempotency Keys  │  │ - Audit Logs                    │  │
│  │ - Distributed Locks │  │                                 │  │
│  └─────────────────────┘  └─────────────────────────────────┘  │
└─────────────────────────────────────────────────────────────────┘
```

---

## 🧩 Component Deep Dive

### 1. Orchestrator Agent (`app/agents/orchestrator.py`)

**Purpose:** Central state machine coordinating all sub-agents via LangGraph.

**State Flow:**
```python
INIT → SEARCHING → VERIFYING → NEGOTIATING → PAYMENT_PENDING 
    → FULFILLING → COMPLETED
                    ↘ FAILED (with compensation)
```

**Key Functions:**
- `search_node()`: Parallel product search across scraper + merchant APIs
- `verify_node()`: Real-time inventory verification (top 10 candidates)
- `negotiate_node()`: Coupon/discount application (mock: 5% first-time)
- `payment_node()`: Razorpay Payment Link / UPI Mandate generation
- `fulfill_node()`: Triggered by webhook, places merchant orders
- `confirm_node()`: Final user confirmation with order details

**Saga Execution (`execute_checkout_saga`):**
```python
async def execute_checkout_saga(session, customer_data):
    completed_steps = []
    try:
        # Step 1: Reserve inventory / create draft order
        order_result = await adapter.place_order(cart_items, address, ref)
        completed_steps.append(("place_order", merchant_id, result))
        
        # Step 2: Create payment link
        payment_link = await settlement.create_payment_link(...)
        completed_steps.append(("create_payment_link", link_id, result))
        
        return {"status": "payment_pending", "payment_link": ...}
    except Exception as e:
        # COMPENSATION: Reverse in LIFO order
        for step_name, ref, result in reversed(completed_steps):
            if step_name == "place_order":
                await adapter.release_cart(cart_items, payment_reference)
        raise CheckoutSagaError(...)
```

### 2. Scraper Agent (`app/agents/scraper_agent.py`)

**Purpose:** Browser automation for sites without public APIs (Amazon, Flipkart).

**Architecture:**
- **Lazy Playwright Import**: Loads only when `ENABLE_PLAYWRIGHT=true`
- **Selector Registry**: YAML-based CSS/XPath selectors per merchant
- **Stealth Mode** (feature-flagged):
  - Navigator webdriver spoofing
  - Chrome runtime mocking
  - Plugin array faking
  - Language/platform spoofing
  - Permissions API override
- **Rate Limiting**: Per-domain RPM from selector config
- **Caching**: Search results + product details + inventory (TTL-based)

**Selector Configuration** (`selectors/*.yaml`):
```yaml
# selectors/amazon.yaml
merchant: "amazon"
base_url: "https://www.amazon.in"
selectors:
  search_results: "[data-component-type='s-search-result']"
  product_title: "h2 a span"
  product_price: ".a-price-whole"
  product_rating: "[aria-label*='stars']"
  product_url: "h2 a"
detail_selectors:
  price: "#corePriceDisplay_desktop_feature_div .a-price-whole"
  stock: "#availability span"
  title: "#productTitle"
rate_limit:
  requests_per_minute: 30
```

**Anti-Bot Features:**
- Randomized delays between requests
- Exponential backoff with jitter on failures
- Rotating user agents (configurable)
- Proxy support (configurable)
- Session persistence with cookies

### 3. Merchant Agent (`app/agents/merchant_agent.py`)

**Purpose:** Programmatic API access to merchant backends.

**Adapter Pattern:**
```python
class MerchantAdapter(ABC):
    @abstractmethod
    async def search(self, query, filters, max_results) -> ProductSearchResult
    @abstractmethod
    async def get_product(self, product_id) -> Product
    @abstractmethod
    async def check_inventory(self, product_id, quantity) -> InventoryCheckResult
    @abstractmethod
    async def place_order(self, cart_items, address, payment_ref) -> dict
    @abstractmethod  # NEW: Saga compensation
    async def release_cart(self, cart_items, payment_ref) -> dict
```

**Implemented Adapters:**
1. **GenericRESTAdapter** — Configurable via JSON/OpenAPI
2. **ShopifyAdapter** — Shopify Admin API (draft orders, variants)

**Features:**
- Per-merchant authentication (Bearer, API Key)
- Response parsing with fallback field names
- Inventory caching (60s TTL)
- Parallel multi-merchant search
- Automatic retry with exponential backoff

### 4. Settlement Agent (`app/agents/settlement_agent.py`)

**Purpose:** Payment processing + fulfillment orchestration.

**Razorpay Integration:**
```python
# Payment Link (one-time)
payment_link = razorpay.payment_link.create({
    "amount": amount_paise,
    "currency": "INR",
    "customer": {"name", "email", "contact"},
    "upi_link": True,
    "expire_by": timestamp,
    "notes": {"session_id": "...", "user_id": "..."},
    "callback_url": "https://domain.com/webhook/razorpay"
})

# UPI Mandate (recurring)
mandate = razorpay.mandate.create({
    "amount": amount,
    "frequency": "monthly",
    "customer": {...},
    "max_amount": cap,
    "start_at": now,
    "expire_at": future
})
```

**Webhook Handling:**
- HMAC-SHA256 signature verification
- Event idempotency (Redis `SET NX` with 24h TTL)
- Actions: `fulfill`, `retry`, `refund_confirmed`, `fulfill_recurring`

**Fulfillment:**
```python
async def trigger_fulfillment(session, payment_action):
    # Calls merchant_agent.place_order() for each item
    # Updates session.fulfillment_status
    # Transitions to COMPLETED
```

### 5. Redis Service (`app/services/redis_service.py`)

**Core Operations:**
- **Session Management**: `save_session`, `get_session`, `delete_session`, `extend_ttl`
- **Generic Cache**: `set_cache`, `get_cache`, `delete_cache` (JSON + Pydantic)
- **Sliding Window Rate Limiting** (Sorted Sets):
  ```python
  # ZREMRANGEBYSCORE (remove expired)
  # ZCARD (count in window)
  # ZADD (add current request with timestamp score)
  # EXPIRE (window + 1s buffer)
  ```
- **Idempotency Keys**: Atomic `SET NX` for webhook deduplication
- **Inventory Reservation**: Lua script for atomic DECRBY
- **Pub/Sub**: Real-time updates channel

### 6. API Routes

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/chat` | POST | Main conversational endpoint |
| `/chat/session` | POST | Create new session |
| `/chat/session/{id}` | GET | Get session state |
| `/chat/session/{id}/select` | POST | Select products for checkout |
| `/chat/session/{id}/candidates` | GET | View search results |
| `/webhook/razorpay` | POST | Payment webhook (HMAC + idempotency) |
| `/webhook/razorpay/test` | POST | Dev webhook testing |
| `/health` | GET | Basic health |
| `/health/ready` | GET | Dependency checks |
| `/health/live` | GET | Liveness probe |

---

## ⚙️ Configuration

### Environment Variables (`.env`)

```bash
# App
APP_NAME=AgentPay
APP_VERSION=0.1.0
DEBUG=true
ENVIRONMENT=development

# Server
HOST=0.0.0.0
PORT=8000
RELOAD=true

# Redis
REDIS_URL=redis://localhost:6379/0
REDIS_MAX_CONNECTIONS=20

# Session
SESSION_TTL_SECONDS=3600
SESSION_KEY_PREFIX=agentpay:session:

# Cache
CACHE_TTL_SECONDS=300
CACHE_KEY_PREFIX=agentpay:cache:

# Razorpay (REQUIRED)
RAZORPAY_KEY_ID=rzp_test_xxx
RAZORPAY_KEY_SECRET=xxx
RAZORPAY_WEBHOOK_SECRET=xxx
RAZORPAY_BASE_URL=https://api.razorpay.com/v1

# Scraper
SCRAPER_HEADLESS=true
SCRAPER_TIMEOUT=30.0
SCRAPER_USER_AGENT=Mozilla/5.0...
SCRAPER_RATE_LIMIT_RPM=30
SCRAPER_STEALTH_MODE=false      # Feature flag
SCRAPER_PROXY=                  # Optional proxy

# Feature Flags
MOCK_MODE=false
ENABLE_PLAYWRIGHT=true
ENABLE_MERCHANT_APIS=true
ENABLE_RAZORPAY=true

# Security
API_KEY_HEADER=X-API-Key
ALLOWED_ORIGINS=["*"]
```

### Feature Flags
| Flag | Default | Purpose |
|------|---------|---------|
| `MOCK_MODE` | false | Skip external calls for testing |
| `ENABLE_PLAYWRIGHT` | true | Browser automation |
| `ENABLE_MERCHANT_APIS` | true | API adapter layer |
| `ENABLE_RAZORPAY` | true | Payment processing |
| `SCRAPER_STEALTH_MODE` | false | Enhanced anti-bot |

---

## 📦 Project Structure

```
agentpay/
├── app/
│   ├── main.py                 # FastAPI app + lifespan
│   ├── config.py               # Pydantic Settings
│   ├── database.py             # Redis connection pool
│   ├── models/
│   │   ├── session.py          # AgentSession, Cart, CartItem, SessionState
│   │   ├── product.py          # Product, ProductSearchResult, Inventory
│   │   └── payment.py          # PaymentLink, UPIMandate, CustomerDetails
│   ├── services/
│   │   ├── redis_service.py    # Session, cache, rate limit, inventory
│   │   ├── selector_registry.py # YAML selector loading
│   │   └── cache_service.py    # Product/inventory cache layer
│   ├── agents/
│   │   ├── orchestrator.py     # LangGraph state machine + saga
│   │   ├── scraper_agent.py    # Playwright + stealth
│   │   ├── merchant_agent.py   # Adapter pattern + release_cart
│   │   └── settlement_agent.py # Razorpay + webhooks
│   └── api/
│       ├── routes/
│       │   ├── chat.py         # Conversational endpoints
│       │   ├── webhook.py      # Payment callbacks
│       │   └── health.py       # Health checks
│       └── middleware/
│           ├── auth.py         # API Key auth
│           └── rate_limit.py   # Sliding window middleware
├── selectors/                  # Merchant CSS selectors
│   ├── amazon.yaml
│   ├── flipkart.yaml
│   └── generic.yaml
├── tests/
│   ├── conftest.py             # Shared fixtures
│   ├── unit/
│   │   ├── test_models.py      # 10 model tests
│   │   └── test_services.py    # 9 service tests
│   └── integration/            # (Empty - for future)
├── scripts/
│   └── dev.py                  # Dev server with init
├── ui/                         # Frontend (planned)
│   ├── react/
│   └── whatsapp/
├── pyproject.toml              # Dependencies + config
├── docker-compose.yml          # Local stack
├── Dockerfile                  # Production image
├── .env.example                # Template
└── README.md                   # Documentation
```

---

## 🧪 Testing

### Unit Tests (19 passing)
```bash
# Run all
pytest tests/unit -v

# Models (10 tests)
pytest tests/unit/test_models.py -v

# Services (9 tests)
pytest tests/unit/test_services.py -v
```

**Coverage:**
- Session state transitions (valid/invalid)
- Cart calculations
- Product ↔ CartItem conversion
- Payment models
- Redis session/cache/rate-limit operations
- Selector registry loading
- Cache service search/product operations

### Manual Verification
```bash
# Start Redis
docker-compose up -d redis

# Start app
uvicorn app.main:app --reload

# Test endpoints
curl http://localhost:8000/health
curl http://localhost:8000/health/ready

# Create session
curl -X POST http://localhost:8000/chat/session \
  -H "Content-Type: application/json" \
  -d '{"user_id": "test", "intent": "iPhone 15"}'

# Chat
curl -X POST http://localhost:8000/chat \
  -H "Content-Type: application/json" \
  -d '{"message": "iPhone 15 128GB", "session_id": "..."}'
```

---

## 🐳 Deployment

### Docker (Recommended)
```bash
# Development
docker-compose up

# Production
docker build -t agentpay .
docker run -p 8000:8000 --env-file .env agentpay
```

### docker-compose.yml Services
```yaml
services:
  redis:
    image: redis:7-alpine
    ports: ["6379:6379"]
    volumes: [redis_data:/data]
    command: redis-server --appendonly yes
  
  app:
    build: .
    ports: ["8000:8000"]
    env_file: .env
    depends_on: [redis]
```

### Production Checklist
- [ ] `ENVIRONMENT=production`
- [ ] `DEBUG=false`
- [ ] `RELOAD=false`
- [ ] Real Razorpay credentials
- [ ] `ALLOWED_ORIGINS` restricted
- [ ] API keys configured
- [ ] SSL/TLS termination (nginx/Cloudflare)
- [ ] Redis persistence (AOF/RDB)
- [ ] PostgreSQL for durable orders (planned)
- [ ] Monitoring (Prometheus + Grafana)
- [ ] Log aggregation

---

## 🔐 Security Features

| Layer | Implementation |
|-------|----------------|
| **Webhook Auth** | HMAC-SHA256 (Razorpay) + constant-time compare |
| **Idempotency** | Redis `SET NX` with 24h TTL per event |
| **Rate Limiting** | Sliding window (sorted sets) per IP+UA |
| **API Auth** | Optional API Key header middleware |
| **Session Security** | UUIDv4 session IDs, Redis TTL (1h) |
| **Input Validation** | Pydantic models on all endpoints |
| **Secrets** | Environment variables only (`.env` gitignored) |

---

## 🚧 Known Limitations / Future Work

| Area | Current State | Planned |
|------|---------------|---------|
| **Database** | Redis-only (ephemeral) | PostgreSQL for orders/users |
| **Multi-merchant cart** | Single merchant per order | Split orders across merchants |
| **Coupon engine** | Mock 5% discount | Real coupon API integration |
| **Price history** | Not tracked | Price tracking + alerts |
| **WhatsApp UI** | Placeholder | WhatsApp Business API |
| **React UI** | Placeholder | Product cards + checkout flow |
| **Observability** | Basic logs | OpenTelemetry + structured JSON |
| **Tests** | Unit only | Integration + E2E + contract |
| **Proxy pool** | Single proxy config | Rotating residential proxies |
| **CAPTCHA solving** | Not implemented | 2Captcha/Anti-Captcha integration |

---

## 🚀 Quick Start

```bash
# 1. Clone & enter
cd projects/agentpay

# 2. Configure
cp .env.example .env
# Edit .env with Razorpay keys

# 3. Install deps
pip install -e .[dev]
playwright install chromium

# 4. Start Redis
docker-compose up -d redis

# 5. Run
uvicorn app.main:app --reload

# 6. Test
curl http://localhost:8000/health/ready
```

---

## 📚 Key Dependencies

| Package | Version | Purpose |
|---------|---------|---------|
| `fastapi` | 0.115+ | API framework |
| `uvicorn` | 0.52+ | ASGI server |
| `pydantic` | 2.10+ | Validation + settings |
| `pydantic-settings` | 2.3+ | Env config |
| `redis` | 5.0+ | Async Redis client |
| `langgraph` | 1.2+ | State machine |
| `langgraph-checkpoint-redis` | 0.5+ | Persistent checkpoints |
| `razorpay` | 2.0+ | Payment SDK |
| `playwright` | 1.62+ | Browser automation |
| `httpx` | 0.27+ | Async HTTP client |
| `tenacity` | 8.3+ | Retry logic |
| `pytest` | 9.1+ | Testing |
| `ruff` | 0.16+ | Linting/formatting |

---

## 📝 API Examples

### Create Session
```bash
curl -X POST http://localhost:8000/chat/session \
  -H "Content-Type: application/json" \
  -d '{"user_id": "user123", "intent": "Buy iPhone 15 under 70000"}'
```

### Chat Message
```bash
curl -X POST http://localhost:8000/chat \
  -H "Content-Type: application/json" \
  -d '{"message": "iPhone 15 128GB blue", "session_id": "uuid-here"}'
```

### Select Products
```bash
curl -X POST http://localhost:8000/chat/session/{id}/select \
  -H "Content-Type: application/json" \
  -d '{"product_ids": ["uuid1", "uuid2"]}'
```

### View Candidates
```bash
curl http://localhost:8000/chat/session/{id}/candidates
```

### Webhook Payload (Razorpay)
```json
{
  "event": "payment.captured",
  "payload": {
    "payment": {
      "entity": {
        "id": "pay_xxx",
        "order_id": "order_xxx",
        "amount": 6999900,
        "currency": "INR",
        "method": "upi",
        "notes": {"session_id": "uuid", "user_id": "user123"}
      }
    }
  }
}
```

---

## 🎯 Next Steps for Production

1. **Add PostgreSQL** — Durable order/payment storage
2. **Implement React UI** — Product cards, cart, checkout flow
3. **WhatsApp Integration** — Business API webhook + session mapping
4. **Coupon Engine** — Real discount APIs + price history
5. **Observability** — OpenTelemetry traces, structured logs, metrics
6. **Load Testing** — k6/Locust for concurrent sessions
7. **CI/CD** — GitHub Actions: lint → test → build → deploy
8. **Security Audit** — Penetration test, dependency scan

---

## 📄 License

MIT License — See `LICENSE` file (to be added)

---

**Document Version:** 1.0  
**Generated:** 2026-08-23  
**Project Path:** `/c/Users/Mrity/.claude/obsidian-vault/projects/agentpay/`