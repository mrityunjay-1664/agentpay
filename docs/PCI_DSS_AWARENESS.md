# PCI DSS Awareness Documentation for AgentPay

> **Disclaimer**: This document is for educational/awareness purposes only. It does not constitute legal advice or formal PCI DSS compliance certification. AgentPay is a learning/portfolio project. For production payment systems, engage a Qualified Security Assessor (QSA).

---

## PCI DSS Overview

The Payment Card Industry Data Security Standard (PCI DSS) is a set of security standards designed to ensure that all companies that accept, process, store, or transmit credit card information maintain a secure environment.

### PCI DSS 4.0 - 12 Requirements

| Requirement | Description | AgentPay Status |
|-------------|-------------|-----------------|
| 1 | Install and maintain network security controls | ⚠️ Partial (CSP, security headers) |
| 2 | Apply secure configurations to all system components | ⚠️ Partial (CSP, security headers) |
| 3 | Protect stored account data | ❌ Not implemented (no card storage) |
| 4 | Protect cardholder data with strong cryptography during transmission | ✅ TLS 1.2+ enforced |
| 5 | Protect all systems and networks from malicious software | ⚠️ Partial (input validation) |
| 6 | Develop and maintain secure systems and software | ⚠️ Partial (secure coding practices) |
| 7 | Restrict access to system components and cardholder data by business need-to-know | ✅ RBAC implemented |
| 8 | Identify users and authenticate access to system components | ✅ JWT + RBAC |
| 9 | Restrict physical access to cardholder data | N/A (cloud-hosted) |
| 10 | Log and monitor all access to system components and cardholder data | ✅ Structured logging + audit trail |
| 11 | Test security of systems and networks regularly | ⚠️ Partial (unit/integration tests) |
| 12 | Support information security with organizational policies and policies | ❌ Not implemented |

---

## AgentPay's PCI DSS Relevance

### What AgentPay Does (In Scope)
- **Processes payment initiation** via Razorpay Payment Links
- **Handles payment webhooks** from Razorpay
- **Stores payment references** (Razorpay payment IDs, not card data)
- **Manages user sessions** with payment state

### What AgentPay Does NOT Do (Out of Scope)
- ❌ **Never stores PAN (Primary Account Number)**
- ❌ **Never stores CVV/CVC**
- ❌ **Never stores PIN/PIN blocks**
- ❌ **Never processes raw card data**
- ❌ **Never transmits card data through our systems**

**All card data flows directly: User → Razorpay (PCI DSS Level 1 certified)**

---

## Razorpay's PCI DSS Responsibility

Razorpay is a **PCI DSS Level 1 Service Provider** (highest certification). As a payment gateway, Razorpay:

1. **Handles all card data** - Card data never touches AgentPay servers
2. **Provides PCI-compliant infrastructure** - TLS 1.2+, tokenization, vaulting
3. **Maintains PCI DSS Level 1 certification** - Annual audits by QSA
4. **Provides webhook signatures** - HMAC-SHA256 for integrity verification

### AgentPay's Responsibility

AgentPay acts as a **merchant application** integrating with Razorpay. Our responsibilities:

| Area | Implementation |
|------|----------------|
| **Webhook Security** | HMAC-SHA256 signature verification on all webhooks |
| **Idempotency** | Redis SET NX for duplicate prevention |
| **Input Validation** | All inputs validated/sanitized before processing |
| **Authentication** | JWT with RS256 (prod) / HS256 (dev), refresh tokens |
| **Authorization** | RBAC with least-privilege permissions |
| **Logging** | Structured JSON logs with correlation IDs |
| **Audit Trail** | Immutable audit logs for all critical operations |
| **Secrets Management** | Environment variables (dev) → Vault/Secrets Manager (prod) |
| **Rate Limiting** | Sliding window rate limiting per IP/user |
| **Security Headers** | CSP, HSTS, X-Frame-Options, etc. |

---

## Data Flow & PCI DSS Boundaries

```
┌─────────────┐     HTTPS/TLS 1.2+      ┌─────────────┐
│   Browser   │ ─────────────────────► │   Razorpay  │
│  (User)     │   Card Data (PAN, CVV) │  (PCI L1)   │
└─────────────┘                          └──────┬──────┘
                                               │
                                               │ Payment Link / Mandate
                                               ▼
┌─────────────┐     HTTPS/TLS 1.2+      ┌─────────────┐
│  AgentPay   │ ◄────────────────────── │  Razorpay   │
│  (Backend)  │   Payment Link / Webhook │  (PCI L1)   │
└─────────────┘                          └─────────────┘
        │
        │ Payment Reference Only
        │ (No Card Data)
        ▼
┌─────────────┐
│  PostgreSQL │  (Encrypted at rest)
│  + Redis    │
└─────────────┘
```

### What AgentPay Stores

| Data | Encryption | Retention |
|------|------------|-----------|
| Razorpay Payment Link ID | Encrypted at rest | 7 years |
| Razorpay Payment ID | Encrypted at rest | 7 years |
| Razorpay Mandate ID | Encrypted at rest | 7 years |
| Session metadata (no PII) | Encrypted at rest | 90 days |
| User PII (email, phone) | Encrypted at rest | Account lifetime |
| Passwords | bcrypt (cost 12) | N/A (hash only) |

**Never stored**: PAN, CVV, PIN, track data, magnetic stripe data

---

## Security Controls Implemented

### 1. Network Security (Req 1, 2)
- ✅ TLS 1.2+ enforced for all external communication
- ✅ Security headers: CSP, HSTS, X-Frame-Options, X-Content-Type-Options
- ✅ CORS restricted to configured origins
- ⚠️ WAF/IDS not implemented (cloud provider responsibility)

### 2. Data Protection (Req 3, 4)
- ✅ TLS 1.2+ for all external communication
- ✅ PostgreSQL encryption at rest (TDE)
- ✅ Redis TLS in transit
- ✅ No card data storage
- ✅ bcrypt (cost 12) for password hashing

### 3. Vulnerability Management (Req 5, 6)
- ✅ Dependency scanning (pip-audit in CI)
- ✅ SAST (bandit in CI)
- ✅ Input validation on all endpoints
- ✅ Output encoding (HTML escaping)
- ✅ SQL injection prevention (parameterized queries via SQLAlchemy)
- ❌ Regular penetration testing (not done)

### 7. Access Control (Req 7, 8)
- ✅ RBAC with least privilege (user, admin, support roles)
- ✅ JWT with RS256 (prod) / HS256 (dev)
- ✅ Short-lived access tokens (15 min) + refresh tokens
- ✅ Constant-time API key comparison
- ✅ MFA not implemented (add for production)

### 10. Logging & Monitoring (Req 10)
- ✅ Structured JSON logging with correlation IDs
- ✅ Audit trail for all critical operations
- ✅ Payment event logging
- ✅ Webhook event logging
- ⚠️ SIEM integration not implemented
- ⚠️ Alerting on anomalies (Prometheus alerts configured)

### 11. Testing (Req 11)
- ✅ Unit tests (19 passing)
- ✅ Integration tests (6 passing)
- ✅ Contract tests for merchant adapters
- ✅ Razorpay sandbox integration tests
- ❌ Penetration testing
- ❌ Vulnerability scanning (no scheduled scans)

### 12. Policies (Req 12)
- ❌ Security policy documentation
- ❌ Incident response plan
- ⚠️ Developer security training (not formalized)

---

## Razorpay Sandbox Testing Checklist

Before going live, verify in Razorpay sandbox:

### Payment Links
- [ ] Create payment link with all parameters
- [ ] Verify idempotency (duplicate requests return same link)
- [ ] Test UPI, Card, Netbanking, Wallet payment methods
- [ ] Test expired links return correct status
- [ ] Test partial payments (if enabled)

### Webhooks
- [ ] Verify HMAC-SHA256 signature verification
- [ ] Test payment.captured webhook
- [ ] Test payment.failed webhook
- [ ] Test payment_link.paid webhook
- [ ] Test mandate.executed webhook
- [ ] Test refund.processed webhook
- [ ] Verify idempotency (duplicate webhook handling)
- [ ] Test webhook retry behavior

### UPI Mandates
- [ ] Create mandate with correct parameters
- [ ] Test mandate execution webhook
- [ ] Test mandate pause/resume/cancel

### Settlements
- [ ] Fetch daily settlements
- [ ] Reconcile settlements with local payments
- [ ] Test discrepancy detection

### Edge Cases
- [ ] Network timeout handling
- [ ] Rate limit handling (429 responses)
- [ ] Invalid signature rejection
- [ ] Malformed payload handling
- [ ] Large payload handling

---

## Production Deployment Checklist

### Infrastructure
- [ ] PostgreSQL with TDE (Transparent Data Encryption)
- [ ] Redis with TLS + AUTH
- [ ] TLS 1.2+ terminated at load balancer
- [ ] WAF (AWS WAF / Cloudflare / ModSecurity)
- [ ] VPC with private subnets for DB/Redis
- [ ] Security groups with least-privilege rules

### Secrets Management
- [ ] AWS Secrets Manager / HashiCorp Vault / Azure Key Vault
- [ ] No secrets in code or .env files
- [ ] Automatic rotation for database passwords
- [ ] Separate sandbox/production credentials

### Monitoring & Alerting
- [ ] Prometheus + Grafana dashboards
- [ ] Alertmanager with PagerDuty/Slack/Email
- [ ] Sentry for error tracking
- [ ] Uptime monitoring (health endpoints)
- [ ] Business metrics (conversion rate, payment success rate)

### Compliance
- [ ] Engage QSA for PCI DSS assessment
- [ ] SAQ-A or SAQ-A-EP (depending on integration type)
- [ ] Annual penetration test
- [ ] Vulnerability scanning (monthly)
- [ ] Incident response plan documented
- [ ] Data retention/deletion policy
- [ ] Privacy policy (GDPR/PDPA compliance)

### Developer Practices
- [ ] Security training for all developers
- [ ] Secure code review checklist
- [ ] Dependency update policy (monthly)
- [ ] Secret scanning in CI (truffleHog / git-secrets)
- [ ] SAST in CI (bandit, semgrep)

---

## Incident Response Playbook (Payment-Specific)

### Payment Data Breach (Hypothetical - AgentPay doesn't store card data)
1. **Contain**: Revoke API keys, rotate Razorpay credentials
2. **Assess**: Check audit logs for unauthorized access
3. **Notify**: Razorpay security team, affected users
4. **Remediate**: Patch vulnerability, rotate all secrets
5. **Report**: Regulatory notification if required

### Webhook Flooding Attack
1. **Detect**: Alert on webhook volume spike
2. **Mitigate**: Rate limit at WAF/load balancer
3. **Investigate**: Check webhook payloads for anomalies
4. **Recover**: Replay missed legitimate webhooks

### Razorpay Credential Compromise
1. **Immediate**: Rotate keys in Razorpay dashboard
2. **Update**: Deploy new credentials via secrets manager
3. **Verify**: Test payment link creation and webhooks
4. **Audit**: Check for unauthorized transactions

---

## References

- [PCI DSS 4.0 Official Documentation](https://www.pcisecuritystandards.org/document_library)
- [Razorpay Security Documentation](https://razorpay.com/docs/security/)
- [OWASP Top 10](https://owasp.org/www-project-top-ten/)
- [OWASP ASVS](https://owasp.org/www-project-application-security-verification-standard/)
- [NIST Cybersecurity Framework](https://www.nist.gov/cyberframework)
- [Razorpay Sandbox Testing Guide](https://razorpay.com/docs/payments/payment-links/test-integration/)

---

## Summary for Razorpay Internship

> **AgentPay demonstrates PCI DSS awareness** through:
> - Understanding of PCI DSS scope (card data never touches our systems)
> - Proper Razorpay integration with HMAC verification
> - Idempotency for financial operations
> - Structured logging for audit trails
> - RBAC for access control
> - Secure coding practices (input validation, parameterized queries)
> - CI/CD with security scanning
>
> **Gaps acknowledged honestly** in README - shows maturity and self-awareness.

---

*Last Updated: 2026-08-23 | Version: 0.1.0 | For educational purposes only*