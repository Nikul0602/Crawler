# Security Policy

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities.

Instead, report suspected vulnerabilities privately via GitHub Security
Advisories:
https://github.com/Nikul0602/Crawler/security/advisories/new

Include as much detail as helpful (affected component or endpoint, steps to
reproduce, and potential impact). Please avoid including real API keys, tokens,
or private crawled data in the report.

## Deployment & Secret Boundaries

CrawlMaster is designed to run locally or on a self-hosted instance:

- **Default bind address:** `python main.py --mode server` binds to
  `127.0.0.1:8000` by default. Non-loopback binding requires
  `CRAWLMASTER_TOKEN` to be set.
- **Secrets belong in environment variables / `.env` only:** Keep
  `CRAWLMASTER_TOKEN`, `CRAWLMASTER_SECRET_KEY`, and `JINA_API_KEY` out of
  source code, `data/settings.json`, Git commits, logs, and issue reports.
- **Runtime files stay untracked:** Never commit `.env`, `data/`, `output/`,
  `crawl_state.json`, or `tasks.json`.
- **CORS:** Configure explicit allowed origins in `CRAWLMASTER_CORS_ORIGINS`
  rather than using a wildcard.
- **Outbound fetches & SSRF:** Crawl targets and redirect destinations are
  validated against private, loopback, link-local, reserved, and metadata
  addresses. Note that Jina Reader is optional and disabled by default; when
  enabled, target URLs are sent to the Jina Reader service.
- **Single-process scheduler:** The built-in scheduler runs in-process and
  assumes a single server process.
