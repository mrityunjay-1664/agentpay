// k6 Load Testing Scenarios for AgentPay
// Run with: k6 run k6-scenarios.js
// Or with specific scenario: k6 run --scenario smoke k6-scenarios.js

import http from 'k6/http';
import { check, sleep } from 'k6';
import { Rate, Trend, Counter } from 'k6/metrics';

// Custom metrics
const errorRate = new Rate('error_rate');
const apiLatency = new Trend('api_latency');
const checkoutLatency = new Trend('checkout_latency');
const webhookLatency = new Trend('webhook_latency');
const totalRequests = new Counter('total_requests');
const successfulCheckouts = new Counter('successful_checkouts');
const failedCheckouts = new Counter('failed_checkouts');

// Test configuration
export const options = {
  scenarios: {
    // Smoke test - quick validation
    smoke: {
      executor: 'constant-vus',
      vus: 5,
      duration: '30s',
      tags: { test_type: 'smoke' },
    },

    // Load test - normal expected load
    load: {
      executor: 'ramping-vus',
      startVUs: 10,
      stages: [
        { duration: '2m', target: 50 },   // Ramp up
        { duration: '5m', target: 50 },   // Steady state
        { duration: '2m', target: 100 },  // Stress
        { duration: '2m', target: 0 },    // Ramp down
      ],
      tags: { test_type: 'load' },
    },

    // Stress test - beyond normal capacity
    stress: {
      executor: 'ramping-vus',
      startVUs: 10,
      stages: [
        { duration: '1m', target: 50 },
        { duration: '3m', target: 100 },
        { duration: '2m', target: 200 },
        { duration: '2m', target: 300 },
        { duration: '2m', target: 0 },
      ],
      tags: { test_type: 'stress' },
    },

    // Spike test - sudden traffic burst
    spike: {
      executor: 'ramping-vus',
      startVUs: 10,
      stages: [
        { duration: '30s', target: 10 },
        { duration: '30s', target: 200 },  // Sudden spike
        { duration: '30s', target: 10 },
        { duration: '1m', target: 0 },
      ],
      tags: { test_type: 'spike' },
    },

    // Soak test - long duration
    soak: {
      executor: 'constant-vus',
      vus: 50,
      duration: '30m',
      tags: { test_type: 'soak' },
    },
  },

  thresholds: {
    // Global thresholds
    http_req_duration: ['p(95)<2000', 'p(99)<5000'],
    http_req_failed: ['rate<0.05'],
    error_rate: ['rate<0.05'],

    // Per-scenario thresholds
    'http_req_duration{test_type:smoke}': ['p(95)<1000'],
    'http_req_duration{test_type:load}': ['p(95)<2000'],
    'http_req_duration{test_type:stress}': ['p(95)<5000'],
    'http_req_duration{test_type:spike}': ['p(95)<10000'],

    // Custom metrics
    'error_rate': ['rate<0.05'],
    'successful_checkouts': ['count>0'],
  },

  // Test data
  env: {
    BASE_URL: __ENV.BASE_URL || 'http://localhost:8000',
    RAZORPAY_WEBHOOK_SECRET: __ENV.RAZORPAY_WEBHOOK_SECRET || 'test_secret',
  },
};

// Test data
const testUsers = Array.from({ length: 100 }, (_, i) => ({
  user_id: `load_test_user_${i}`,
  email: `loadtest${i}@example.com`,
  phone: `99999${String(i).padStart(5, '0')}`,
}));

const testProducts = [
  { name: 'iPhone 15 Pro', intent: 'Buy iPhone 15 Pro under 150000' },
  { name: 'MacBook Air M3', intent: 'Buy MacBook Air M3 under 120000' },
  { name: 'Samsung Galaxy S24', intent: 'Buy Samsung Galaxy S24 under 100000' },
  { name: 'Sony WH-1000XM5', intent: 'Buy Sony headphones under 30000' },
  { name: 'Nike Air Max', intent: 'Buy Nike Air Max under 15000' },
];

// Helper functions
function getRandomUser() {
  return testUsers[Math.floor(Math.random() * testUsers.length)];
}

function getRandomProduct() {
  return testProducts[Math.floor(Math.random() * testProducts.length)];
}

function getHeaders(token = null) {
  const headers = {
    'Content-Type': 'application/json',
    'Accept': 'application/json',
  };
  if (token) {
    headers['Authorization'] = `Bearer ${token}`;
  }
  return headers;
}

function checkResponse(res, expectedStatus = 200, customChecks = {}) {
  const checks = {
    'status is correct': (r) => r.status === expectedStatus,
    'response time < 5s': (r) => r.timings.duration < 5000,
    ...customChecks,
  };
  const result = check(res, checks);
  errorRate.add(!result);
  return result;
}

// ============================================================================
// Scenario 1: Search Flow
// ============================================================================
export function searchFlow() {
  const user = getRandomUser();
  const product = getRandomProduct();

  // 1. Create session
  const sessionRes = http.post(
    `${__ENV.BASE_URL}/chat/session`,
    JSON.stringify({
      user_id: user.user_id,
      intent: product.intent,
    }),
    { headers: getHeaders() }
  );

  checkResponse(sessionRes, 200, {
    'session created': (r) => r.json('session_id') !== undefined,
  });

  const sessionId = sessionRes.json('session_id');
  if (!sessionId) return;

  // 2. Send chat message
  const chatRes = http.post(
    `${__ENV.BASE_URL}/chat`,
    JSON.stringify({
      message: product.intent,
      session_id: sessionId,
    }),
    { headers: getHeaders() }
  );

  checkResponse(chatRes, 200, {
    'chat responded': (r) => r.json('message') !== undefined,
    'candidates returned': (r) => Array.isArray(r.json('data.candidates')),
  });

  // 3. Get candidates
  const candidatesRes = http.get(
    `${__ENV.BASE_URL}/chat/session/${sessionId}/candidates`,
    { headers: getHeaders() }
  );

  checkResponse(candidatesRes, 200, {
    'candidates fetched': (r) => r.json('candidates') !== undefined,
  });

  const candidates = candidatesRes.json('candidates');
  if (!candidates || candidates.length === 0) return;

  // 4. Select first candidate
  const selectRes = http.post(
    `${__ENV.BASE_URL}/chat/session/${sessionId}/select`,
    JSON.stringify({ product_ids: [candidates[0].product_id] }),
    { headers: getHeaders() }
  );

  checkResponse(selectRes, 200, {
    'product selected': (r) => r.json('data.payment.payment_url') !== undefined,
  });

  const paymentUrl = selectRes.json('data.payment.payment_url');
  apiLatency.add(selectRes.timings.duration);
  totalRequests.add(1);

  return { sessionId, paymentUrl };
}

// ============================================================================
// Scenario 2: Checkout Flow (with mock payment)
// ============================================================================
export function checkoutFlow() {
  const searchResult = searchFlow();
  if (!searchResult || !searchResult.paymentUrl) return;

  // In real test, user would click payment link and complete payment
  // Here we simulate webhook callback
  const sessionId = searchResult.sessionId;

  // Simulate webhook (in real test, this would be triggered by Razorpay)
  const webhookPayload = {
    entity: 'event',
    account_id: 'acc_test',
    event: 'payment.captured',
    contains: ['payment'],
    payload: {
      payment: {
        entity: {
          id: `pay_load_${Date.now()}`,
          amount: 10000,
          currency: 'INR',
          status: 'captured',
          order_id: null,
          method: 'upi',
          notes: { session_id: sessionId, user_id: 'load_test_user' },
        },
      },
    },
    created_at: Math.floor(Date.now() / 1000),
  };

  // Sign webhook
  const webhookSecret = __ENV.RAZORPAY_WEBHOOK_SECRET || 'test_secret';
  const crypto = require('crypto');
  const body = JSON.stringify(webhookPayload);
  const signature = crypto
    .createHmac('sha256', webhookSecret)
    .update(body)
    .digest('hex');

  // Send webhook
  const webhookRes = http.post(
    `${__ENV.BASE_URL}/webhook/razorpay`,
    body,
    {
      headers: {
        'Content-Type': 'application/json',
        'X-Razorpay-Signature': signature,
      },
    }
  );

  checkResponse(webhookRes, 200, {
    'webhook processed': (r) => r.status === 200,
  });

  // Check fulfillment
  const sessionRes = http.get(
    `${__ENV.BASE_URL}/chat/session/${sessionId}`,
    { headers: getHeaders() }
  );

  checkResponse(sessionRes, 200, {
    'order completed': (r) => r.json('state') === 'completed',
  });

  checkoutLatency.add(sessionRes.timings.duration);
  totalRequests.add(1);

  if (sessionRes.json('state') === 'completed') {
    successfulCheckouts.add(1);
  } else {
    failedCheckouts.add(1);
  }
}

// ============================================================================
// Scenario 3: High Concurrency Webhook Handling
// ============================================================================
export function webhookLoad() {
  const sessionId = `test_${Date.now()}_${Math.random().toString(36).substr(2, 9)}`;

  const webhookPayload = {
    entity: 'event',
    account_id: 'acc_test',
    event: 'payment.captured',
    contains: ['payment'],
    payload: {
      payment: {
        entity: {
          id: `pay_${Date.now()}`,
          amount: 10000,
          currency: 'INR',
          status: 'captured',
          order_id: null,
          method: 'upi',
          notes: { session_id: sessionId, user_id: 'load_test' },
        },
      },
    },
    created_at: Math.floor(Date.now() / 1000),
  };

  const webhookSecret = __ENV.RAZORPAY_WEBHOOK_SECRET || 'test_secret';
  const crypto = require('crypto');
  const body = JSON.stringify(webhookPayload);
  const signature = crypto.createHmac('sha256', webhookSecret).update(body).digest('hex');

  const webhookRes = http.post(
    `${__ENV.BASE_URL}/webhook/razorpay`,
    JSON.stringify(webhookPayload),
    {
      headers: {
        'Content-Type': 'application/json',
        'X-Razorpay-Signature': signature,
      },
    }
  );

  checkResponse(webhookRes, 200);
  webhookLatency.add(webhookRes.timings.duration);
  totalRequests.add(1);
}

// ============================================================================
// Main VU Function - Routes to different scenarios based on tag
// ============================================================================
export default function () {
  const scenario = __SCENARIO || 'search';

  switch (scenario) {
    case 'search':
      searchFlow();
      break;
    case 'checkout':
      checkoutFlow();
      break;
    case 'webhook':
      webhookLoad();
      break;
    default:
      searchFlow();
  }

  // Think time between requests
  sleep(Math.random() * 2 + 0.5);
}

// ============================================================================
// Setup and Teardown
// ============================================================================
export function setup() {
  console.log('Starting AgentPay load test...');
  console.log(`Base URL: ${__ENV.BASE_URL}`);
  console.log(`Test type: ${__SCENARIO}`);
  return { startTime: Date.now() };
}

export function teardown(data) {
  const duration = (Date.now() - data.startTime) / 1000;
  console.log(`Test completed in ${duration.toFixed(2)}s`);
  console.log('Check metrics for detailed results');
}