# BE-TKT-001 — Rate Limiter Bypass & Unbounded Memory Buckets via Unverified Session Cookie

```yaml
ticket_id: BE-TKT-001
lane_id: overnight/be
state: retested
severity: S1
dispute_reference_kind: observable_error
mode: contract_static
task: platform
criterion: security
protocol_version: sw-blind-protocol-v1
contract_version: sw-api-v1
contract_sha256: "64aab44dc8902ef3545fb23ecada86b5eec793dd109bed176046f4106b22c89e"
evidence_environment_mode: fixture
owner: "@builder"
reporter: "@tester"
```

### 1. Reproduction Steps (`steps`)
1. Configure `Settings(RATE_LIMIT_RPM=3)` on loopback FastAPI app (`apps/api/app/deps.py:43-52`, `apps/api/app/security.py:52-79`).
2. Call `GET /api/v1/auth/csrf` once to obtain `sw_csrf_pre` + `csrf_token`.
3. Send 12 consecutive `POST /api/v1/auth/login` requests with invalid passwords (`synthetic_input; not an accuracy measurement`) from the same client IP while rotating an unverified cookie header `Cookie: sw_csrf_pre=<csrf>; sw_session=forged_unauth_token_<i>`.

### 2. Expected Behavior & Basis (`expected & basis`)
- **Expected**: Request #4 from the same client IP must be rejected with `429 rate_limited` + `Retry-After` integer header (`OWASP API4:2023` & `ASVS V2.2.1` anti-automation on Argon2id login), and `SlidingWindowRateLimiter` must prune expired/empty buckets and bound total tracked keys so spoofed headers/cookies cannot exhaust server memory.
- **Basis**: `packages/contracts/openapi.json` (`429 RateLimitedError`), `docs/lanes/be/plan.md` Section 5 ("Per-user & per-IP token-bucket rate limiter").

### 3. Actual Behavior (`actual`)
- `check_rate_limit()` inspects raw `request.cookies.get(settings.session_cookie_name)` *before* session authentication, assigning a fresh bucket `sess:<sha256>` to every forged cookie.
- All 12 brute-force login attempts returned `401` (`0` HTTP `429` responses) and allocated `13` permanent entries in `limiter._buckets`.

### 4. Evidence Reference (`evidence ref`)
- Reproduced via `@tester` independent suite (`apps/api/app/deps.py:46-52`, `apps/api/app/security.py:58-79`).

### 5. Acceptance Criteria for Closure (`acceptance`)
- [x] Enforce client-IP rate-limit bucket on unauthenticated/pre-auth routes (always enforce IP limit on `/api/v1/auth/login` and whenever session cookie is unverified; only key by authenticated `user_id`/`session_id` after DB verification or enforce both IP + user buckets).
- [x] Evict expired empty buckets and bound max bucket count in `SlidingWindowRateLimiter`.
- [x] Add automated security regression test proving rotating forged `Cookie: sw_session=<random>` on `POST /api/v1/auth/login` still triggers `429` + `Retry-After`.
- [x] Independently re-verified `retested` (`PASS`) by `@tester`.

### 6. Retest Verification (`retested`)
- **Verdict**: `PASS` (`uv run --project apps/api pytest -v` -> `23 passed, 1 skipped`; independent `@tester` live loopback `127.0.0.1:8017` + strict OpenAPI scalar fuzzing -> `PASS`; `@learner` live loopback `127.0.0.1:8151..8154` -> `PASS`).
- **Regression Test**: `apps/api/tests/test_ticket_regressions_b2.py`
