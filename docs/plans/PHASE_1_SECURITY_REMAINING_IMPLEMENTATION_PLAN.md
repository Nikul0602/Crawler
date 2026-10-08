# CrawlMaster — Remaining Phase 1 Security Implementation Plan

**Status:** Planned
**Parent phase:** Phase 1 — Security Hardening
**Related findings:** S3, S7, S8

> In this document, **S3 means security finding S3: full SSRF protection**. It
> does not refer to AWS S3 or cloud storage.

## 1. Current security work already implemented

The following protections are already present and covered by the current test
suite:

- Loopback server binding by default.
- Refusal of non-loopback binding without `CRAWLMASTER_TOKEN`.
- Bearer-token and secure-cookie authentication.
- CSRF checks for cookie-authenticated state-changing requests.
- Security response headers and configurable CORS origins.
- Private, loopback, link-local, metadata, mapped-IPv4, and integer-IP checks.
- DNS-result validation before crawl requests.
- Redirect checks in HTTPX, robots, and sitemap requests.
- Per-client write rate limiting.
- Five-megabyte response-size limits.
- Jina disabled by default and secrets loaded from environment/encrypted storage.

Current validation baseline: 90 non-e2e tests pass. Browser e2e tests must be
rerun after the remaining changes.

## 2. Remaining objectives

### 2.1 Pinned-IP HTTP transport

Create one reusable transport in `backend/core/net/` that:

1. Parses and validates the URL.
2. Resolves the hostname once.
3. Rejects every non-global resolved address.
4. Connects to the selected approved IP instead of resolving the hostname again.
5. Preserves the original `Host` header.
6. Preserves TLS SNI and certificate verification for the original hostname.
7. Exposes the final connected address for security-focused tests/logging.

The transport must support HTTP and HTTPS and must not disable certificate
verification. Use a small adapter around the supported HTTP client transport;
do not duplicate resolver logic in individual stages.

**Done when:** a fake resolver returning a public IP during validation and a
private IP during a later lookup cannot cause a private connection, and HTTPS
requests preserve the original hostname for SNI/certificate validation.

### 2.2 One redirect policy for every backend

Create a shared redirect helper with:

- Maximum of five redirects.
- Validation of every `Location` target before the next request.
- Rejection of non-HTTP(S), credentials-bearing, private, loopback, link-local,
  metadata, and non-global destinations.
- Relative redirect resolution against the current URL.
- Preservation of the original URL for report output.

Apply it to:

- HTTPX.
- `curl_cffi` TLS.
- `curl_cffi` rotated profiles.
- Jina request handling.
- Robots fetching.
- Sitemap fetching.
- Scrapling.
- Crawl4AI/browser navigation.

Where a backend cannot provide a safe manual redirect hook, disable automatic
redirects and treat an unsafe or unsupported redirect as a failed stage rather
than silently following it.

**Done when:** a public URL redirecting to `127.0.0.1`,
`169.254.169.254`, `[::1]`, or a private DNS name is rejected by every backend.

### 2.3 Browser-stage request filtering

Add a shared browser route-policy callback used by Crawl4AI, Scrapling, and
navigation discovery:

- Validate the initial URL before browser startup.
- Intercept every document, subresource, and redirect request.
- Allow only HTTP(S) requests passing the public-address policy.
- Abort unsafe requests.
- Prevent browser navigation from escaping the allowed crawl scope where the
  existing scope policy requires same-domain behavior.
- Record blocked requests in structured stage diagnostics without exposing
  sensitive headers or tokens.

**Done when:** browser pages cannot request local files, loopback services,
cloud metadata endpoints, or private redirect targets.

### 2.4 Rate-limit and response-limit hardening

Replace the current process-local write limiter with a clearly documented
policy:

- Exclude login from the general write bucket, but apply a separate failed-login
  limit.
- Make the per-client limit configurable through
  `WRITE_REQUESTS_PER_MINUTE`.
- Return `429` with a stable error envelope.
- Ensure cleanup of expired client buckets.
- Enforce response-size limits while streaming where the backend supports it,
  instead of only checking after the complete body is buffered.
- Apply the limit consistently to browser, HTTP, curl, Jina, robots, and
  sitemap responses.

**Done when:** oversized responses are aborted before unbounded buffering and
the 31st configured write request in a minute receives `429`.

### 2.5 Authenticated dashboard smoke test

Add a repeatable local smoke test that:

1. Starts the server on loopback with `CRAWLMASTER_TOKEN`.
2. Confirms `/api/tasks` returns `401` without credentials.
3. Confirms an invalid login returns `401`.
4. Logs in with the configured token.
5. Confirms the secure, HttpOnly, SameSite cookie is set.
6. Confirms authenticated API access succeeds.
7. Confirms an unauthenticated page request redirects to `/login`.
8. Confirms a same-origin state-changing request succeeds with CSRF protection.
9. Confirms a cross-origin state-changing request is rejected.
10. Confirms all security headers are present.

Run this using the project virtual environment and a temporary data directory.

## 3. Proposed implementation order

1. Add transport-level tests and fake resolver fixtures.
2. Implement the pinned-IP HTTP transport.
3. Move all HTTPX/robots/sitemap requests to the shared transport.
4. Add the shared redirect policy and migrate curl/Jina requests.
5. Add browser route filtering for Crawl4AI, Scrapling, and navigation discovery.
6. Convert response-size checks to bounded streaming where supported.
7. Separate failed-login limiting from general write limiting.
8. Add the authenticated dashboard smoke test.
9. Run unit, non-e2e, e2e, and security-focused suites.
10. Update the main implementation plan and README security section with final
    behavior and known limitations.

## 4. Required tests

Add or extend:

- `tests/test_ssrf.py`
  - private and reserved address matrix;
  - IPv4-mapped IPv6;
  - integer and hexadecimal IPv4 forms;
  - DNS rebinding fake resolver;
  - redirect chain validation;
  - maximum redirect count;
  - preserved Host/SNI behavior.
- `tests/test_safe_transport.py`
  - HTTP and HTTPS pinned-IP requests;
  - certificate hostname preservation;
  - connection address assertions.
- `tests/test_browser_ssrf.py`
  - blocked browser request and redirect fixtures.
- `tests/test_security.py`
  - failed-login limiter;
  - rate-limit reset/expiry;
  - response-size rejection;
  - authenticated page/API smoke coverage.
- Existing e2e frontend tests after security middleware changes.

## 5. Acceptance criteria

This remaining plan is complete only when:

- No crawl backend can follow an unvalidated redirect.
- No crawl backend can connect to a private or metadata address through DNS
  rebinding.
- TLS SNI and certificate validation remain correct for HTTPS domains.
- Browser subrequests are filtered by the same SSRF policy.
- Response bodies are bounded before untrusted content can exhaust memory.
- Authenticated and unauthenticated dashboard behavior is tested end to end.
- Existing universal crawl, scheduler, cancellation, checkpoint, and report
  tests remain green.
- `git diff --check`, compilation, non-e2e tests, e2e tests, and security tests
  all pass.

## 6. Risks and rollback

- **TLS/SNI regression:** retain a compatibility fallback behind a test-only
  switch; never disable certificate verification in production.
- **Browser false positives:** start with report-only diagnostics for blocked
  subresources, then enforce blocking after fixtures pass.
- **Performance:** cache DNS results only for the lifetime of one request chain;
  never reuse validation across unrelated crawl requests.
- **Compatibility:** if a backend cannot safely enforce the policy, disable that
  backend by default rather than allowing an unsafe fallback.
- **Rollback:** preserve the existing `pre-job-removal` tag and create a new
  Phase 1 checkpoint/tag before transport changes.
