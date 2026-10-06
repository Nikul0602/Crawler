# CrawlMaster — Implementation Plan (from Project Analysis Report)

**Source:** [PROJECT_ANALYSIS_REPORT.md](file:///d:/YT/Crawler/docs/reports/PROJECT_ANALYSIS_REPORT.md)
**Coverage:** all 80 findings (S1–S10, A1–A10, C1–C11, D1–D7, P1–P6, F1–F10, M1–M8, R1–R6, T1–T6, H1–H6) plus report sections 3–5, **plus the new scope item J1–J14: complete removal of the legacy IT Job crawler (Phase J)**. A traceability matrix is at the end (§13).

> [!IMPORTANT]
> Findings keep their report IDs. Every item has a **Solution idea**, the **files** it touches, and a **Done when** check. Phases are ordered by dependency: do not start a phase before the "Depends on" items are finished.

---

## 0. Phase Overview

| Phase | Theme | Report priority | Depends on | Size |
|---|---|---|---|---|
| 0 | Foundations & quick wins | P0 | — | S |
| **J** | **Legacy IT Job crawler removal (new)** | **P0 (scope reduction)** | 0 | S |
| 1 | Security hardening | P0 | 0 | L |
| 2 | Persistence safety (no schema change) | P0 | 0 | S |
| 3 | Backend refactor & single config | P1 | 0, **J**, 1 | L |
| 4 | Crawl-engine improvements | P1/P2 | 3 | L |
| 5 | Database migration & report history | P1 | 3 | L |
| 6 | API redesign (SSE, logs, pagination) | P1 | 3, 5 | M |
| 7 | Frontend | P1/P2 | 1 (auth), 6 | L |
| 8 | CLI cleanup | P2 | **J**, 3, 4 | S |
| 9 | Testing, lint, CI | P2 (starts in Phase 0) | runs alongside every phase | M |
| 10 | Docs, packaging, deployment | P2 | J, 1–8 | S |
| 11 | Extra recommendations | P2 | J, 4, 5, 6 | M |

> [!IMPORTANT]
> **Phase J runs immediately after Phase 0 and before Phases 1 and 3.** Removing the job feature first means no effort is spent securing, refactoring, testing, or documenting code that is going away. It also deletes work items from other phases (see §J.4).

Sizes: S ≈ ≤2 days, M ≈ 3–5 days, L ≈ 1–2 weeks. Estimates assume one developer.

```mermaid
flowchart LR
  P0[0 Foundations] --> PJ[J IT job removal]
  P0 --> P1[1 Security]
  P0 --> P2[2 Persistence safety]
  PJ --> P3[3 Refactor]
  P1 --> P3
  P2 --> P3
  P3 --> P4[4 Crawl engine]
  P3 --> P5[5 SQLite + history]
  P5 --> P6[6 API]
  P1 --> P7[7 Frontend]
  P6 --> P7
  P4 --> P8[8 CLI]
  PJ --> P8
  P7 --> P10[10 Docs/Deploy]
  P8 --> P10
  P5 --> P11[11 Extras]
  P9[9 Tests/CI - continuous] -.-> P0
```

---

## Phase 0 — Foundations & Quick Wins

Goal: make builds reproducible and remove clutter so later work is safe.

### 0.1 Dependencies (R1–R6)
| ID | Solution idea | Files | Done when |
|---|---|---|---|
| R1 | Replace `dotenv>=0.9.9` with `python-dotenv`. Call `load_dotenv()` once at the top of `main.py` and `backend/paths.py` so secrets come from `.env` (used by S6). | [requirements.txt](file:///d:/YT/Crawler/requirements.txt), [main.py](file:///d:/YT/Crawler/main.py) | `pip install` works; `JINA_API_KEY` in `.env` is visible via `os.getenv` |
| R2 | Run `grep` for `openai`, `jinja2`, `rich` (already shown unused). Decision: **remove `openai`**; **keep `jinja2`** only if F6 uses server-side templates; **keep `rich`** only if M6 adopts it. Otherwise remove. Record the decision in the PR. | requirements | `pip check` clean; no unused packages listed |
| R3 | Move to `pyproject.toml` with pinned lock file (`uv lock` or `pip-compile`). Keep a generated `requirements.lock`. | new `pyproject.toml` | Fresh venv installs identical versions |
| R4 | Split into runtime and dev groups: `[project.optional-dependencies] dev = [pytest, pytest-asyncio, pytest-cov, playwright==1.62.0, pytest-playwright==0.9.0, respx, ruff, mypy]`. Keep `requirements-dev.txt` generated for people not using extras. | pyproject, requirements-dev.txt | Production install does not pull Playwright test tooling |
| R5 | Change `uvicorn` to `uvicorn[standard]` (needed for SSE/WebSocket in Phase 6). | pyproject | `uvloop`/`httptools` installed |
| R6 | Declare `requires-python = ">=3.11"` (code uses `X \| None` syntax and `asyncio.to_thread`). Verify with CI matrix 3.11–3.13. | pyproject | Install on 3.10 fails with a clear message |

> [!NOTE]
> `crawl4ai`, `scrapling`, `playwright` all pin their own browser versions. Check that `playwright==1.62.0` (dev) does not conflict with the version `crawl4ai` requires before locking (R3/R4). If it does, loosen the dev pin.

### 0.2 Repo hygiene quick wins
| ID | Solution idea | Done when |
|---|---|---|
| A9 | Delete empty [link_discoverer.py](file:///d:/YT/Crawler/backend/extraction/link_discoverer.py) (verify no import first). | `grep link_discoverer` returns nothing |
| T4 | Delete `tests/logs.txt`; add `tests/*.txt`, `*.log` to `.gitignore`. | File gone, ignored |
| H3 | Move `IMPLEMENTATION_FOLLOW_UP_AUDIT.md` to `docs/reports/`; fix README links. | Repo root has only code/config/README |
| H6 | Add `.gitattributes` (`* text=auto eol=lf`; `*.bat text eol=crlf`). Run one normalization commit (`git add --renormalize .`) **separately** so history diffs stay readable. | No mixed line endings |
| D6 (prep) | Add `crawl_state.json` to `.gitignore` check (already ignored per README); stop writing it in Phase 8 (M8). | — |

### 0.3 Pytest config (T1)
Replace [pytest.ini](file:///d:/YT/Crawler/pytest.ini) with:
```ini
[pytest]
testpaths = tests
asyncio_mode = auto
addopts = -p no:cacheprovider -ra --strict-markers
markers =
    e2e: browser (Playwright) tests
    slow: long-running tests
    network: touches real network (skipped by default)
filterwarnings =
    error::DeprecationWarning:backend.*
```
Mark `test_frontend_xss.py` as `e2e`. **Done when:** `pytest` from repo root collects only `tests/`, and unknown markers fail.

---

## Phase J — Legacy IT Job Crawler Removal (J1–J14)

**Why:** CrawlMaster began as an IT-job crawler and was rebuilt as a universal website crawler. The job feature is now redundant, adds a second CLI mode, a second data model, a 269-line extractor, ~40 lines of keyword config and its own docs. It is also the cause of several report findings (M1, C11, parts of M3). **Goal: delete the feature completely, leave the universal crawler untouched, and leave no dead references.**

### J.1 Impact inventory (what exists today)

Verified by searching `backend/`, `frontend/`, `tests/`, `main.py`, `README.md`, `docs/`.

| # | Artifact | Location | Action |
|---|---|---|---|
| 1 | `ITJobExtractor` (269 lines; HTML + text job parsing, IT keyword filter, dedupe) | [job_extractor.py](file:///d:/YT/Crawler/backend/extraction/job_extractor.py) | **Delete file** |
| 2 | `JobListing` dataclass (+ emoji `__str__`) | [models.py:49-78](file:///d:/YT/Crawler/backend/core/models.py#L49-L78) | **Delete class**; fix docstring on line 1 and the "legacy JobListing flow" comment on line 82 |
| 3 | `it_keywords`, `it_department_keywords` ("IT Job Keywords" block) | [config.py:66-102](file:///d:/YT/Crawler/backend/core/config.py#L66-L102) | **Delete fields**; reword `.job-listing` example comment on line 28 and the "legacy PipelineConfig" comment on lines 105–107 |
| 4 | `--mode jobs` branch in `main()` | [main.py:425-429](file:///d:/YT/Crawler/main.py#L425-L429) | **Delete branch** |
| 5 | `run_job_crawl`, `_output_text`, `_output_json` (job printing) | [main.py:269-387](file:///d:/YT/Crawler/main.py#L269-L387) | **Delete functions** |
| 6 | "Legacy Job Crawler Options" argument group: `--disable-browser`, `--disable-jina`, `--jina-key`, `--all-jobs`, `--jobs-output` | [main.py:120-147](file:///d:/YT/Crawler/main.py#L120-L147) | `--all-jobs`, `--jobs-output` **delete**; the other three → see J5 decision |
| 7 | `jobs` in `--mode` choices and help/description/docstring text | main.py lines 2, 10–11, 42, 47, 53–55 | **Edit text** |
| 8 | Imports used only by job mode (`json`, `datetime`, `JobListing`, `ITJobExtractor`, `CrawlPipeline` inside `run_job_crawl`) | main.py | **Remove** if unused after deletion (check with `ruff F401`) |
| 9 | `CrawlPipeline.print_report()` (only caller is `run_job_crawl`; verify with `grep print_report`) | [pipeline.py:135-164](file:///d:/YT/Crawler/backend/core/pipeline.py#L135-L164) | Delete **or** reuse for `--verbose` failure diagnostics (J6) |
| 10 | README: intro sentence (line 7), structure text "…and jobs" (line 64), whole "Legacy IT job mode" section (lines 139–147) | [README.md](file:///d:/YT/Crawler/README.md) | **Edit/delete** |
| 11 | Historical docs mentioning the pipeline origin | `docs/plans`, `docs/reports` | **Leave unchanged** (history); note removal in CHANGELOG |
| 12 | Tests | `tests/` | **No existing test uses the job feature.** `test_no_fetch_guard.py` uses `"https://example.com/api/jobs"` only as a sample URL for the no-fetch guard — leave as is, but confirm it still passes |
| 13 | Frontend (HTML/JS/CSS), REST API, `data/*.json`, `output/` | — | **Nothing to remove.** The dashboard never exposed the job mode; job mode printed to the terminal only and wrote no files, so there is **no data migration** |
| 14 | Dependencies | requirements | **None become unused**: `beautifulsoup4`/`lxml` are still used by `content_extractor`, `meta_extractor`, `stage_httpx` |

> [!NOTE]
> The generic names "job" in `task_manager` / `schedule_manager` / `crawls.html` mean *crawl job* (a queued crawl), not IT jobs. They are **not** part of this removal.

### J.2 Work items

| ID | Task | Solution idea | Done when |
|---|---|---|---|
| **J1** | Safety net | Before touching code: `git tag pre-job-removal` and work on branch `chore/remove-it-job-crawler`. Run `pytest` and `python -m compileall -q backend tests` to record a green baseline. Search for outside consumers: scripts/cron/Task Scheduler entries calling `--mode jobs`, notebooks, docs. Confirm `data/schedules.json` and `data/tasks.json` hold only normal crawl requests (they do: the schedule `config` has only max_pages/depth/time/delay/concurrent/no_robots). | Tag exists; baseline green; no external caller found (or owner informed) |
| **J1a** | Reusable-code audit | Before deletion, review `job_extractor.py`, `CrawlPipeline.print_report`, and shared model/config code for generic logic that belongs in the universal crawler. Preserve generic behavior only by moving it to an existing universal module or a narrowly named helper with tests. Do not copy the IT extractor into an archive module or plugin; the rollback tag is the archive. Record the disposition of HTML parsing, URL joining, deduplication, pipeline diagnostics, and structured-data handling in the implementation notes. | Every candidate snippet has a disposition (reuse, already covered, or delete); no useful generic behavior is lost; no IT-specific code is retained in active code |
| **J2** | Delete the extractor | `git rm backend/extraction/job_extractor.py`. Then `grep -rn "job_extractor\|ITJobExtractor" .` must only match `main.py` (removed in J5) and docs. | File gone; no import of it remains |
| **J3** | Remove the model | In `models.py` delete `JobListing` (lines 49–78) and retitle the module docstring to `"""Data models for the crawl pipeline and website reports."""`. Rename the section banner on line 82 to "Website crawl models" and drop "does NOT affect legacy JobListing flow". Keep `StageResult`, `CrawlAttempt`, `CrawlResponse`, `PageData`, `WebsiteReport` unchanged (JSON export/checkpoint schemas stay byte-compatible). | `grep JobListing` → 0 hits in code; existing checkpoints still load |
| **J4** | Remove IT keyword config | In `config.py` delete `it_keywords` and `it_department_keywords` (the "IT Job Keywords" block). Reword the `crawl4ai_wait_for` comment example to `".main-content"`. Rename the banner at lines 105–107 to "Crawler config". **Safety check:** `PipelineConfig` is only ever built with named arguments (see `server.py` `_async_crawl_task`, `main.py`), never from stored JSON, so removing fields cannot break persisted data. | `PipelineConfig()` still constructs; no `it_` fields remain |
| **J5** | Simplify the CLI | (a) `--mode` choices become `["crawl", "server"]` (default `crawl`). (b) Make `--mode jobs` fail **helpfully**: use a custom `type=` callable that raises `argparse.ArgumentTypeError("The IT job mode was removed in v<N>. Use '--mode crawl' (see CHANGELOG), or check out tag pre-job-removal.")` for the value `jobs`. (c) Delete `--all-jobs`, `--jobs-output`. (d) **Decision on `--disable-browser`, `--disable-jina`, `--jina-key`:** today they are wired **only** into job mode, so the universal CLI crawl cannot toggle stages at all (it builds `PipelineConfig(timeout=…)` only). *Recommended (Option A):* keep them, rename the argument group to **"Fetch pipeline options"**, and wire them into `run_universal_crawl`'s `PipelineConfig` (`enable_crawl4ai/scrapling = not disable_browser`, `enable_jina = not disable_jina`); read the Jina key from env `JINA_API_KEY` first and treat `--jina-key` as a deprecated fallback (a key on the command line is visible in the process list; ties to S6). *Option B:* delete all three and rely on dashboard settings only. (e) Delete `run_job_crawl`, `_output_text`, `_output_json`, and the `elif args.mode == "jobs"` branch. (f) Update the module docstring (remove the "Legacy IT Job Crawl" usage block), `description=`, and the `url`/`--mode` help strings. (g) Remove now-unused imports (`json`, `datetime`). | `python main.py --help` has no "job" text; `python main.py x --mode jobs` exits 2 with the guidance message; crawl and server modes unchanged |
| **J6** | `print_report` | If no caller remains, delete `CrawlPipeline.print_report`. *Alternative:* keep it and call it under `--verbose` when a page fails, so users still see per-stage attempt details (pairs with C5). Pick one in the PR; do not leave an unused method. | No unused public method left |
| **J7** | Terminology clean-up | Replace "Universal Website Crawler", "legacy", "new — does NOT affect legacy…" wording in `main.py`, `models.py`, `config.py`, `orchestrator.py` docstrings with plain "CrawlMaster website crawler". The `crawl` mode stays the default; no code behaviour changes. | `grep -i legacy backend main.py` only matches genuinely legacy things (e.g. the root `crawl_state.json` checkpoint, D6) |
| **J8** | README rewrite | Line 7: remove "legacy IT-job extraction". Line 64: "Content, contacts, and metadata". Delete the **"Legacy IT job mode"** section (lines 139–147). In "CLI usage" retitle "Universal website crawl" to "Website crawl" and add the "Fetch pipeline options" table (if J5 Option A). Update the repo-structure tree (no `job_extractor.py`). Add a short **"Removed features"** note pointing to the CHANGELOG. | README has no job mode; the H2 docs-check script (Phase 10) passes |
| **J9** | Regression tests (add, don't just delete) | New `tests/test_cli.py`: (1) `--mode jobs` is rejected with the guidance text and exit code 2; (2) `--help` output contains none of `job`, `IT role`; (3) `--mode crawl` and `--mode server` still parse. New `tests/test_job_removal_guard.py`: `importlib.util.find_spec("backend.extraction.job_extractor") is None`; `not hasattr(backend.core.models, "JobListing")`; `not hasattr(PipelineConfig(), "it_keywords")`. These guard against accidental re-introduction. | New tests pass; baseline tests unchanged and green |
| **J10** | Static and runtime verification | Run: `git grep -niE "joblisting|itjobextractor|it_keywords|it_department|job_extractor|is_it_role|all-jobs|jobs-output|run_job_crawl|--mode jobs" -- . ":!docs" ":!CHANGELOG.md"` → **no output**; `ruff check --select F401,F811` clean; `python -m compileall -q backend tests`; `pytest`; smoke-run `python main.py https://example.com --max-pages 3` and the dashboard (`--mode server`) incl. one crawl via UI and one scheduled run. | All commands pass; a 3-page crawl completes with identical output format |
| **J11** | Dependency check | After removal run `deptry` (or `pip-extra-reqs`) to confirm no package became unused because of this change. Expected: none (see J.1 row 14). Combine with R2 decisions. | Report attached to PR |
| **J12** | Docs & history | Add a `CHANGELOG.md` entry (**Removed**, breaking): "IT job crawler (`--mode jobs`, `--all-jobs`, `--jobs-output`, `ITJobExtractor`, `JobListing`, `it_keywords`) removed. Use `--mode crawl`; JSON-LD `JobPosting` data, if present, is already captured in `structured_data`." Bump the version (minor on 0.x, otherwise major). Leave `docs/plans` and `docs/reports` as historical records; add one line to `IMPLEMENTATION_SUMMARY.md` if it describes job mode. | CHANGELOG entry merged; version bumped |
| **J13** | Optional capability replacement (no code kept) | Users who still need job data can get it from a normal crawl: `data.json` → `pages[].structured_data[]` already stores JSON-LD, which many career sites expose as `"@type": "JobPosting"`. Document a 5-line `jq` / Python snippet in the README "Recipes" section. Anything fancier can become an **extractor plugin** later (Phase 11 plugin hooks) without touching core. | Snippet documented and tested once against a sample `data.json` |
| **J14** | Release & rollback | Merge as a single PR (so it can be reverted in one step); tag release; keep tag `pre-job-removal` permanently as the rollback / archive point. | PR merged; tag pushed |

### J.3 Order of execution
`J1 → J1a → J2 → J3 → J4 → J5 → J6 → J7 → J8 → J9 → J10 → J11 → J12 → J13 → J14` (single short branch, ≈ 1 day). Run `pytest` after J1a and J2–J5, since the audit and each deletion should leave the repo importable.

### J.4 Knock-on changes to other phases (already applied in this document)

| Original item | Change |
|---|---|
| **C11** (public `extract()` API for `ITJobExtractor`) | **Superseded** — nothing to expose because the class is deleted (J2) |
| **M1** (clean the `--all-jobs` dead code) | **Superseded** — the whole branch is deleted (J5) |
| **M3 / M4** | Reference only `crawl` mode; `jobs` mode wording removed |
| **M6 / M7** | Apply to the single remaining crawl output path |
| **T2** `test_extractors.py` | No job fixtures; J9 tests added instead |
| **Phase 11 – Plugin hooks** | No longer "port `ITJobExtractor` as first plugin"; ships with no built-in plugins and an optional `schema_org` example |
| **Phase 3 (A1/A3)** | Smaller surface: `main.py` constructs one pipeline path only |
| **R2** | Unchanged, but re-verify unused packages after J11 |

### J.5 Definition of Done for Phase J
- No code, config, test, README or dashboard reference to the IT job feature remains (J10 grep is empty).
- Universal crawl and dashboard behave exactly as before (same `data.json`, `report.md`, `summary.json` shapes; old checkpoints still resume).
- `--mode jobs` fails with a clear, documented message.
- The J1a reusable-code audit is recorded, with generic behavior preserved or explicitly shown to be already covered elsewhere.
- Rollback tag `pre-job-removal` exists; CHANGELOG records the breaking change.

### J.6 Post-removal reformation of CrawlMaster

Phase J is a product-scope change as well as a deletion phase. After it is complete, the universal website crawler is the only supported crawl workflow and must be treated as the canonical architecture for all later phases.

| Area | Reformation required | Result |
|---|---|---|
| Product identity | Describe CrawlMaster as a universal website crawler; remove claims that it extracts IT jobs as a built-in feature. | One clear product purpose in the README, CLI help, dashboard, and release notes. |
| CLI | Keep only `crawl` and `server` modes. Move any retained fetch-stage controls into the universal crawl path or remove them intentionally. | No second execution path, duplicate output code, or job-only flags. |
| Core models | Keep `PageData`, `WebsiteReport`, `CrawlResponse`, and checkpoint-compatible fields. Remove `JobListing` and job-only configuration without changing universal crawl report schemas. | A smaller shared model layer with backward-compatible universal crawl data. |
| Extraction | Treat content, metadata, contacts, links, media, and structured data as the supported extraction surface. Do not replace the deleted job extractor with another built-in domain-specific extractor. | Domain-neutral extraction remains the core capability. |
| API and dashboard | Verify that tasks, schedules, reports, settings, and frontend terminology refer only to crawl tasks. Preserve generic “job” wording only where it means a queued crawl task. | No accidental IT-job assumptions in user-facing flows. |
| Future extensibility | If specialized extraction is needed later, use the planned extractor/plugin interface rather than restoring IT-job code in core. | Optional capabilities stay isolated from the universal crawler. |
| Operations and data | Confirm existing tasks, schedules, checkpoints, and reports continue to load; no IT-job data migration is needed because the removed mode did not create dashboard task records. | Safe upgrade with an explicit compatibility boundary. |

#### Reformed architecture gate

Before Phase 1 and the later refactor phases begin, confirm that:

1. There is one crawl orchestration path: the universal website crawler.
2. `main.py`, `backend/core/`, `backend/extraction/`, README, and CLI help contain no built-in IT-job feature references.
3. Universal crawl output schemas and old universal checkpoints remain compatible.
4. Any remaining use of “job” is explicitly a generic crawl-task term.
5. Later plans do not reintroduce `ITJobExtractor`, `JobListing`, IT keyword configuration, or a job-specific CLI mode.

---

## Phase 1 — Security Hardening (S1–S10)

### S1 — Safe bind address
- **Solution idea:** Add `--host` (default `127.0.0.1`) and `--port` (default `8000`) to the CLI; `run_server()` passes them to `uvicorn.run`. Print a warning banner when the host is not loopback and auth is disabled. Update the printed URL to match.
- **Files:** [main.py](file:///d:/YT/Crawler/main.py) (lines 395–416), README.
- **Done when:** `python main.py --mode server` is unreachable from another machine; `--host 0.0.0.0` works only with auth enabled (otherwise it refuses to start, see S2).

### S2 — Authentication / authorization
- **Solution idea (stage 1, simple):** a static **API token** from env `CRAWLMASTER_TOKEN`. FastAPI dependency `require_auth` on an `APIRouter` that wraps all `/api/*` routes. Accept `Authorization: Bearer …` or an `HttpOnly; SameSite=Strict` session cookie set by `POST /api/auth/login`. Constant-time compare (`hmac.compare_digest`). If the token is unset and host is loopback, auth is off (dev mode); if host is not loopback, startup fails.
- **Stage 2 (optional later):** multi-user with hashed passwords (argon2) stored in SQLite (Phase 5) and roles (viewer/operator/admin). Destructive routes (delete report/task/schedule, settings, clear-checkpoint) require operator+.
- **Files:** new `backend/api/auth.py`; [server.py](file:///d:/YT/Crawler/backend/api/server.py); a `login.html` page (Phase 7).
- **Done when:** unauthenticated `curl /api/tasks` → 401; page routes redirect to `/login`; tests cover 401/200 and timing-safe compare.

### S3 — Full SSRF protection (the largest item)
- **Solution idea:** one reusable module `backend/core/net/safe_url.py` with `is_public_url(url)` and an **SSRF-safe httpx transport** that:
  1. resolves the host itself, rejects non-global IPs, then **connects to the resolved IP** (with the `Host`/SNI header preserved). This closes DNS rebinding because validation and connection use the same address;
  2. sets `follow_redirects=False` and follows redirects manually, running the check on **every hop** (max 5);
  3. is used by `stage_httpx`, `stage_curl_tls`/`stage_curl_rotated` (these use curl_cffi: do a pre-flight resolve + redirect handling in a wrapper, same check on each hop), `stage_jina` (validate the target before sending it upstream), `RobotsChecker`, `SitemapParser`.
  - **Orchestrator:** call `is_public_url()` before `queue.add` for discovered links, sitemap entries, and nav-discovery URLs.
  - **Browser stages (Crawl4AI/Scrapling):** a browser can't use the custom transport, so (a) pre-validate the URL, (b) register a Playwright route handler (`page.route("**/*")`) that blocks requests to non-public IPs where the framework allows it, and (c) document the residual risk. If neither is possible for a stage, disable that stage when "strict SSRF mode" is on.
  - Add a setting `allow_private_targets` (default **False**) for legitimate internal crawling; the CLI exposes `--allow-private` (see M3).
- **Files:** `backend/core/net/` (new), all of `backend/stages/*.py`, `discovery/robots_parser.py`, `discovery/sitemap_parser.py`, `crawler/orchestrator.py`, `services/url_validator.py`.
- **Done when:** tests prove: redirect to `127.0.0.1` is blocked; hostname that resolves to a public IP at validation and a private IP at connect time is blocked (fake resolver); sitemap containing `http://169.254.169.254/` is dropped.

### S4 — Re-validate on rerun
- **Solution idea:** call `validate_crawl_url(original["url"])` in `rerun_task` and return 422 on failure. Reuse the same helper used by the schedule path (`build_crawl_request`) to prevent drift.
- **Files:** [server.py:662-686](file:///d:/YT/Crawler/backend/api/server.py#L662-L686).
- **Done when:** a task whose URL became private (DNS changed) cannot be re-run.

### S5 — Stronger address classification
- **Solution idea:** rewrite `_blocked_address`:
  ```python
  addr = ipaddress.ip_address(value)
  if getattr(addr, "ipv4_mapped", None): addr = addr.ipv4_mapped
  if getattr(addr, "sixtofour", None): addr = addr.sixtofour or addr   # 6to4
  return not addr.is_global or addr in CGNAT_NET   # 100.64.0.0/10
  ```
  Keep the host deny-list (`localhost`, `metadata.google.internal`, `*.internal`, `*.local`). Also reject decimal/octal/hex IP forms (`2130706433`, `0x7f.1`) by normalising with `socket.inet_aton`-style parsing before the check, and validate **all** `getaddrinfo` results (already done).
- **Files:** [url_validator.py](file:///d:/YT/Crawler/backend/services/url_validator.py).
- **Done when:** parametrized tests for `::ffff:127.0.0.1`, `100.64.0.1`, `[::1]`, `0x7f000001`, `169.254.169.254` all fail validation.

### S6 — Secrets out of plaintext JSON
- **Solution idea:** read `JINA_API_KEY` from env/`.env` first; the settings UI shows "managed by environment" when set. If the user still enters it in the UI, store it via `keyring` (OS credential store) with a file fallback encrypted by `cryptography.Fernet` using a key from `CRAWLMASTER_SECRET_KEY`. **Migration step:** on startup, if `settings.json` contains a plaintext `jina_api_key`, move it to the new store and delete it from the file.
- **Files:** [settings_manager.py](file:///d:/YT/Crawler/backend/services/settings_manager.py), `.env.example` (H4).
- **Done when:** `data/settings.json` never contains a secret; masked-return behaviour is unchanged.

### S7 — CSRF, CORS, security headers
- **Solution idea:** middleware that adds `Content-Security-Policy` (`default-src 'self'; img-src 'self' data:; style-src 'self'` — requires removing inline `style=` attributes, tracked in F6), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin`. CORS: no wildcard; same-origin only unless `CRAWLMASTER_CORS_ORIGINS` is set. CSRF: cookie sessions use `SameSite=Strict` and every state-changing request must carry a custom header (`X-Requested-With`) or a double-submit token; Bearer-token requests are exempt.
- **Rollout tip:** start CSP in `Content-Security-Policy-Report-Only` mode, fix violations, then enforce.
- **Done when:** headers present on all responses; a cross-origin `POST /api/crawl` from a test page is rejected.

### S8 — Resource-exhaustion limits
- **Solution idea:** a global `asyncio.Semaphore(MAX_ACTIVE_CRAWLS)` (setting, default 2) in the crawl runner (Phase 3); extra tasks stay `Queued` (the status already exists). Cap the queue length (e.g. 50 queued) and return 429 beyond that. Per-IP rate limiting with `slowapi` (e.g. 30 write requests/min). Per-task caps already exist (max_pages ≤ 5000); also cap total response size per page (e.g. 5 MB) in the stages.
- **Done when:** starting 10 crawls runs only N at once; the 51st queued request gets 429.

### S9 — Local notification icon
- **Solution idea:** change `icon:` in [app.js:260](file:///d:/YT/Crawler/frontend/scripts/app.js#L260) to `/static/assets/logo.png`.
- **Done when:** no requests to third-party domains appear in the browser network tab (also required by CSP in S7).

### S10 — Jina privacy
- **Solution idea:** (1) default `enable_jina` to **False** for new installs; (2) add a visible warning under the toggle in `settings.html`; (3) never send URLs that fail the S3 public-URL check; (4) document the data flow in the README security section.
- **Done when:** fresh `settings.json` has Jina off; README and UI text present.

---

## Phase 2 — Persistence Safety (before the DB migration)

These are small, high-value fixes to the current JSON store. They stay valid even after Phase 5, because SQLite will reuse the same logic.

### D1 — Throttle progress writes
- **Solution idea:** keep live progress (`progress`, `pages_crawled`) in an in-memory dict `live_progress[task_id]`; `GET /api/tasks` merges it into the response. Only persist on status changes and at most once every ~2–5 s (time-based debounce inside `TaskManager.update_task` for the progress-only keys). Always flush on terminal states.
- **Files:** [task_manager.py](file:///d:/YT/Crawler/backend/services/task_manager.py), [server.py](file:///d:/YT/Crawler/backend/api/server.py) `progress_callback`.
- **Done when:** a 200-page crawl causes ≤ ~1 write per 2 s (measure with a counter test).

### D2 — Task retention
- **Solution idea:** settings `task_retention_days` (default 30) and `task_retention_max` (default 500). Run cleanup at startup and daily from the scheduler loop; never delete active tasks. Add `POST /api/tasks/cleanup`.
- **Done when:** old terminal tasks are pruned; active ones remain.

### D5 — Corruption handling
- **Solution idea:** `read_json_safe` distinguishes **missing file** (return default) from **corrupt file** (log `exception`, copy to `<name>.corrupt-<timestamp>`, then return default). Managers expose a `degraded` flag so `/healthz` (P5) reports it. Before each atomic write, keep one rolling backup `<name>.bak`.
- **Files:** [storage.py](file:///d:/YT/Crawler/backend/services/storage.py).
- **Done when:** test writes garbage into `tasks.json`; the app starts, creates a `.corrupt-*` copy, and logs an error.

### D7 — Active domains include Queued
- **Solution idea:** use `ACTIVE_STATUSES` in `get_active_domains()` so a report cannot be deleted while a queued crawl targets the same domain.
- **Done when:** unit test with a Queued task asserts the domain is returned.

### D6 — Move the CLI checkpoint (see also M8)
- **Solution idea:** default CLI checkpoint becomes `data/checkpoints/cli_<domain>.json`; on first run, if the legacy `crawl_state.json` exists and its `domain` matches, migrate (move) it; otherwise leave it and print a hint. Update `/api/system/storage` and `clear-checkpoint` accordingly.
- **Done when:** the repo root no longer gets a `crawl_state.json`.

---

## Phase 3 — Backend Architecture (A1–A10)

> Do this as a **pure refactor** first (no behaviour change, tests green at every step), then layer features.

### A5 — Single source of defaults *(do first)*
- **Solution idea:** `backend/core/defaults.py` with a frozen dataclass `CrawlDefaults` (max_pages, max_depth, max_time, delay, concurrent, max_discovered_urls, timeout, grace_seconds, limits as `LIMITS = {"max_pages": (1, 5000), …}`). `main.py` argparse defaults, `CrawlRequest` Field bounds, `SettingsManager.DEFAULT_SETTINGS`/limits, `rerun_task`, `build_crawl_request` all import from it.
- **Done when:** `grep "200\|1.5"` finds the defaults in exactly one module.

### A3 — Orchestrator takes `CrawlerConfig`
- **Solution idea:** `CrawlOrchestrator(config: CrawlerConfig, pipeline_config: PipelineConfig | None = None, checkpoint_file=…)`. Keep a deprecated kwargs shim for one release to avoid breaking tests. Remove the double copy of fields in `main.py` and `server.py`.
- **Done when:** `main.py` and the runner each construct the orchestrator in ≤ 3 lines.

### A4 — Expose hard-coded values
- **Solution idea:** add `max_discovered_urls`, `timeout`, `cancellation_grace_seconds` to `CrawlRequest` (optional), settings, and `get_effective_pipeline_config()` (`"timeout": 30` is currently hard-coded at [settings_manager.py:131](file:///d:/YT/Crawler/backend/services/settings_manager.py#L131)). Persist them in `request_config` so rerun reproduces the crawl.
- **Done when:** changing timeout in Settings changes `PipelineConfig.timeout` of the next crawl.

### A6 — Rename duplicate `cancellation` modules
- **Solution idea:** `core/cancellation.py` → `core/cancellation_utils.py` (helpers: `CancellationRequested`, `await_with_cancellation`, `raise_if_cancelled`); `services/cancellation.py` → `services/worker_registry.py` (registries). Use `git mv`, update imports, optionally leave a one-line re-export stub for a single release.
- **Done when:** no two modules share a basename.

### A1 — Split `server.py`
Target layout (from report §4):
```text
backend/api/app.py            FastAPI factory, lifespan, middleware
backend/api/deps.py           dependency providers (managers, auth)
backend/api/schemas.py        CrawlRequest, Schedule*Request, SettingsUpdateRequest (+ response models)
backend/api/routes/{crawl,tasks,reports,schedules,settings,system,pages}.py
backend/services/scheduler.py     Scheduler class
backend/services/crawl_runner.py  _run_crawl_worker, _async_crawl_task, publish_report()
backend/api/server.py             thin shim: `from backend.api.app import app` (keeps `uvicorn backend.api.server:app` working)
```
Steps: (1) move schemas, (2) move scheduler, (3) move runner + report publishing, (4) one router per tag, (5) shim. Run `pytest` after each. Keep helper `validate_run_at_local`, `build_crawl_request` in a `schedule_utils` module.
- **Done when:** no file in `backend/api` exceeds ~300 lines; `tests/test_server_startup.py` and `test_api.py` still pass unmodified.

### A2 — Run crawls without thread-per-crawl
- **Solution idea:** run `orchestrator.crawl()` as a normal coroutine on the main event loop, bounded by the S8 semaphore. This removes `background_crawl_task` and per-thread `asyncio.run`. Risk: sync/CPU-heavy extraction (BeautifulSoup/lxml, regex) would block the loop → wrap extraction in `await asyncio.to_thread(...)` (or a `ProcessPoolExecutor` for heavy pages). Prerequisite check: confirm Crawl4AI/Scrapling/Playwright work on the Proactor loop in the server process (they already needed that fix). If a stage proves loop-hostile, fall back to a bounded `ThreadPoolExecutor` runner (same semaphore) instead of an unbounded thread per crawl.
- **Done when:** one event loop in the process; cancel and shutdown tests (`test_cancellation.py`) still pass; CPU profile shows loop lag < 100 ms during a crawl.

### A7 — Dependency injection instead of import-time singletons
- **Solution idea:** create managers in `lifespan` and store them on `app.state`; routes receive them via `Depends(get_task_manager)` etc. Managers keep their constructors (they already accept `storage_file`/`lock`), so tests can pass a temp dir without monkeypatching modules. Keep module-level aliases only inside the compatibility shim until tests are migrated.
- **Done when:** importing `backend.api.app` performs no disk I/O; `conftest.py` no longer patches module globals.

### A8 — Replace deprecated event-loop policy
- **Solution idea:** remove `set_event_loop_policy` calls from `server.py`, `main.py`, and `background_crawl_task`. On Windows run uvicorn with `loop="asyncio"` and a `loop_factory` that returns `asyncio.ProactorEventLoop` (Python 3.12+: `uvicorn.run(..., loop="none")` inside `asyncio.Runner(loop_factory=…)`). Put the logic in one function `backend/core/runtime.py::run_async(coro)`. Test on 3.13 with warnings as errors.
- **Done when:** no `DeprecationWarning` on Python ≥ 3.14 dev builds; Playwright stages still launch on Windows.

### A10 — Error reporting in the crawl runner
- **Solution idea:** use `logger.exception` in the `except` block; store structured fields on the task: `error`, `error_code` (e.g. `ssrf_blocked`, `timeout`, `all_stages_failed`, `internal`), `error_detail` (truncated traceback hash/last line, never the full traceback to the browser). Define an `ErrorCode` enum in `core/models.py`.
- **Done when:** a forced exception shows a stack trace in the log and a code in the API.

---

## Phase 4 — Crawl Engine (C1–C11)

| ID | Solution idea | Files | Done when |
|---|---|---|---|
| **C1** | `StageMemory` per domain (in `CrawlPipeline`): stores `preferred_stage` and `failed_stages` with a TTL. On success, record the stage; next page starts there, then falls back to others in the original order. If a stage fails N consecutive times (default 3) on a domain, skip it for T minutes. Reset on cancel/crawl end. Add `--no-stage-memory` for debugging. | [pipeline.py](file:///d:/YT/Crawler/backend/core/pipeline.py) | Test: after 3 failures of stage 1, page 4 starts at stage 2 |
| **C2** | Pipeline reads `result.attempts[-1].status_code`: 404/410 → return failure immediately with `error_code=not_found`; 401/403 → try one more browser-grade stage, then stop. Everything else keeps full fallback. Make the list configurable. | pipeline.py, stages | A 404 page costs 1 request, not 6 |
| **C3** | `RetryPolicy`: on 429/503 honour `Retry-After` (cap 60 s), else exponential backoff with jitter (1, 2, 4 s, max 3 tries) **before** falling to the next stage, and slow the domain limiter (C4) down. | new `core/retry.py`, stages | Test with `respx` returning 429 twice then 200 |
| **C4** | A process-wide `DomainRateLimiter` keyed by registered domain (shared across orchestrators), configured with the max of the user delay and robots crawl-delay. Replace `_respect_rate_limit` in the orchestrator. | new `crawler/rate_limiter.py`, [orchestrator.py](file:///d:/YT/Crawler/backend/crawler/orchestrator.py) | Two tasks on one domain never exceed 1 request per delay |
| **C5** | Build `failed_urls[].attempts` from `response.attempts` (`stage_name`, `status_code`, `error_message`, `duration`); set `error_code` (C2/A10). Show in the report UI and CSV. | orchestrator `_process_page`, models, exporters | Failed-URL entries list per-stage reasons |
| **C6** | (a) store `etag`/`last_modified` and a SHA-256 `content_hash` per `PageData`; (b) on re-crawl send `If-None-Match`/`If-Modified-Since` where the stage supports it, reuse prior page on 304 (needs D4 history); (c) dedupe pages with identical `content_hash` (keep the canonical URL, record aliases). | models, stages, orchestrator, exporters | Duplicate-content URLs collapse into one page with aliases |
| **C7** | Write each `PageData` to `pages.jsonl` as it completes; keep in memory only the aggregates (counters, sets of emails/phones, social map) plus a light index `{url, title, depth, words}`. `report_manager` already uses `ijson` for streaming, so the exporters read the JSONL. Checkpoint then stores offsets instead of full pages. | orchestrator, checkpoint, exporters, report_manager | Peak memory for a 5000-page crawl stays flat (measure with `tracemalloc` in a test) |
| **C8** | Move platform signals into data (`platforms.yaml`/dict registry) with rules: meta generator, header hints (`X-Powered-By`), path patterns, JS globals; return `{name, confidence, evidence}`. Keep the current substring rules as the baseline. | orchestrator → new `extraction/platform_detector.py` | Existing detection tests pass; new signals added via data only |
| **C9** | Explicit robots policy: 404 → allow all; 5xx/timeouts → **fail-closed for 24 h with retry** (RFC 9309 says treat as disallow) unless setting `robots_fail_open=true`; configurable `user_agent` (default `CrawlMaster/x.y (+contact-url)`), used for robots matching and for requests where the stage allows. | [robots_parser.py](file:///d:/YT/Crawler/backend/discovery/robots_parser.py), config | Tests for 404/500/timeouts |
| **C10** | Add `include_patterns`, `exclude_patterns` (regex/glob lists, validated and length-limited to avoid ReDoS), `allow_subdomains: bool`, `strip_query_params: list[str]|"all"|None` to `CrawlRequest`, config, settings and the UI Advanced panel (F4). Apply in `URLQueue.add` (single choke point). | `url_queue.py`, `url_utils.py`, schemas | Tests: exclude `/blog/*`, subdomain on/off |
| **C11** | ~~Add a public `extract()` API to `ITJobExtractor`.~~ **SUPERSEDED by Phase J** (J2, J5): the job extractor is deleted instead of refactored, so no work is needed here. Kept in the list so the original 80 findings stay traceable. | — | Closed by Phase J (`job_extractor.py` removed, `main.py` no longer references private extractor methods) |

> [!NOTE]
> C9 note: failing closed on robots 5xx is the RFC-conformant behaviour but can surprise users; ship it behind the explicit `robots_fail_open` setting and describe it in the README.

---

## Phase 5 — SQLite Persistence & Report History (D2–D4 full)

### D3 — Move tasks, schedules, settings to SQLite
- **Solution idea:** `backend/services/db.py` using SQLAlchemy/`sqlmodel` with SQLite (WAL mode, `busy_timeout`). Tables: `tasks`, `schedules`, `settings(key, value_json)`, `reports(id, task_id, domain, path, created_at, summary_json)`, `task_logs` (P6), `schema_migrations`. Manager classes keep their public methods (so routes/tests don't change), only the storage layer changes. Use **Alembic** (or a tiny numbered-SQL migration runner) for migrations.
- **Migration:** one-time importer reads `data/{tasks,schedules,settings}.json`, inserts rows, renames files to `*.migrated`. Idempotent. Keep JSON backend selectable by env `CRAWLMASTER_STORAGE=json` for one release as a rollback path.
- **Concurrency:** replace `global_claim_lock` semantics with `BEGIN IMMEDIATE` transactions for the schedule-claim flow (check active → claim → create task), keeping the in-process lock as a fast path. Keep the "single process" note, but SQLite now makes multi-process safe for claims.
- **Done when:** all existing manager tests pass against SQLite; import from real `data/*.json` produces identical API output; claim race test (threads) passes.

### D2 (final form)
Retention becomes SQL (`DELETE … WHERE completed_at < …`) plus VACUUM weekly.

### D4 — Report history
- **Solution idea:** layout `output/<domain>/<task_id>/{data.json|pages.jsonl, report.md, summary.json}` plus `output/<domain>/latest` (symlink on POSIX, `latest.json` pointer on Windows, since symlinks need privileges). `reports` table indexes every run. Publishing: write into `_tmp_<task_id>`, `os.replace` to the final dir, then update the pointer (atomic) — this replaces the current backup/rename dance in `_async_crawl_task`. API: `GET /api/reports/{domain}` returns latest (unchanged); new `GET /api/reports/{domain}/runs`, `GET /api/reports/{domain}/runs/{task_id}`, and `DELETE` for a single run. Retention: keep last N runs per domain (setting, default 10). Migration: move existing `output/<domain>/*` into `output/<domain>/legacy/` and register as one run.
- **Done when:** two crawls of one domain leave two runs; deleting the latest promotes the previous; active-crawl guard still blocks deletion.

---

## Phase 6 — API Design (P1–P6)

| ID | Solution idea | Done when |
|---|---|---|
| **P1** | Keep `/api/tasks/{id}`; make `/api/status/{id}` an alias with `Deprecation: true` + `Link: rel="successor-version"` headers, `deprecated=True` in OpenAPI. Remove in the release after the frontend stops using it (grep `scripts/*.js`). | Alias flagged; frontend uses `/api/tasks/{id}` only |
| **P2** | `/api/tasks`: add `status`, `since` (ISO), `limit`, `offset`/`cursor`, return `X-Total-Count`. Add `GET /api/events` **SSE** (`text/event-stream`) emitting `task_updated` events (id, status, progress, pages) and heartbeat comments every 15 s; honour `Last-Event-ID`. Frontend uses SSE and falls back to polling (F2). Auth via cookie (EventSource cannot set headers). | Dashboard updates with no polling requests |
| **P3** | Mount routers under `/api/v1` (keep `/api/*` as aliases for one release). Define Pydantic `response_model`s: `TaskOut`, `ScheduleOut`, `ReportSummaryOut`, `SettingsOut`, `StorageOut`, `ErrorOut`. Standard error envelope `{error: {code, message}}`. | `/docs` shows typed responses; no `dict` returns left in routes |
| **P4** | Validate `task_id` as `UUID` (`task_id: UUID` path type) in `clear_task_checkpoint` and all `{task_id}` routes; validate `{domain}` with a strict hostname regex in report routes (the manager already guards, add 422 at the edge). Resolve the checkpoint path and assert it stays inside `CHECKPOINTS_DIR`. | `..%2f..` returns 422 |
| **P5** | `GET /healthz` (liveness, no auth), `GET /readyz` (storage reachable, scheduler alive, degraded flag from D5, disk space). `GET /metrics` (Prometheus via `prometheus-client`): active crawls, queued, pages/sec, stage success/fail counters, request latency; protected by auth/token. | Endpoints return 200; metrics scrape works |
| **P6** | A `TaskLogHandler` (logging.Handler) bound via `contextvars` task_id, writes to a per-task ring buffer (e.g. last 1000 lines) and, on terminal states, persists to `task_logs`/`data/logs/<task_id>.log`. `GET /api/tasks/{id}/logs?after=<seq>` (JSON) and `…/logs/stream` (SSE). Redact secrets (API keys, tokens) in the formatter. | Logs viewer (F1) shows live lines; secrets are redacted |

---

## Phase 7 — Frontend (F1–F10)

Depends on: auth (S2), SSE/logs (P2, P6), CSP rules (S7).

| ID | Solution idea | Files | Done when |
|---|---|---|---|
| **F1** | Implement: **View Logs** → right-side drawer using P6 (live tail, copy, download). **More Options** → menu (Re-run, Cancel, Delete, View report, Copy URL, Download JSON). **Bell** → a notification centre listing finished/failed crawls from this session (persisted in `localStorage`, max 50) with unread badge. No `alert()` left. | `app.js`, `crawls.html`, `styles.css` | No "coming soon" text anywhere |
| **F2** | Read `polling_interval` from `/api/settings` (0 = off); prefer SSE (P2) and use polling as fallback; pause when `document.hidden`, resume on `visibilitychange` with an immediate fetch; exponential backoff on errors. | `app.js`, `utils.js` | Setting changes cadence; hidden tab makes no requests |
| **F3** | Central `apiFetch()` in `utils.js`: checks `res.ok`, parses error envelope (P3), throws `ApiError`; a `toast(type, msg)` component; the form shows field-level errors (422 detail). Handle 401 by redirecting to `/login`. | `utils.js`, all page scripts | Invalid URL shows a red toast with the server message |
| **F4** | "Advanced options" collapsible panel on the home form: pages, depth, time, delay, concurrency, respect robots, include/exclude patterns, subdomains (C10). Prefill from Settings; send only changed fields. | `index.html`, `app.js` | Request payload matches the panel values |
| **F5** | Ask for notification permission only on a user click ("Enable desktop notifications" in Settings / bell menu). | `app.js`, `settings.html` | No permission prompt on first load |
| **F6** | Shared layout: use Jinja2 (already a dependency, decision from R2) with `base.html` (sidebar, header, theme toggle) and per-page blocks; render server-side from `_serve_html`. Replace `innerHTML` template strings with DOM builders / `<template>` elements and `textContent`; delete inline `style="…"` attributes in favour of classes (needed for CSP, S7). Keep `escapeHtml` only where HTML strings remain; extend `test_frontend_xss.py`. | `pages/*.html` → `templates/`, all scripts | Layout defined once; CSP enforced without `'unsafe-inline'` |
| **F7** | `STATUS_META` map in `utils.js`: `{Queued, Running, CancellationRequested, Cancelled, Completed, Failed, CancellationTimedOut}` → `{label, class, colorVar}`; use in all tables; add CSS variables per status for light/dark. | `utils.js`, `styles.css` | Every backend status renders a distinct, accessible badge |
| **F8** | Server settings are the source of truth. `localStorage` is only a first-paint cache to avoid a flash; at load an inline-free bootstrap script (external file) applies the cached theme, then reconciles with the server value; `system` follows `prefers-color-scheme`. | `utils.js`, `settings.js` | Changing theme on one device syncs after reload |
| **F9** | Add `aria-label` to icon buttons, `role="dialog"`, `aria-modal`, focus trap + `Esc` to close + return focus, `aria-live="polite"` for toasts and progress, visible focus styles, colour contrast ≥ 4.5:1, table headers with `scope`. Verify with axe via Playwright (`@axe-core/playwright` or `axe-playwright-python`). | pages, styles | Axe reports 0 serious/critical issues on each page |
| **F10** | Cache-busting: the template helper appends `?v=<app_version or file mtime hash>` to `/static` URLs; serve static with `Cache-Control: public, max-age=31536000, immutable` for versioned assets. Optional: minify with `esbuild` in release builds (not required in dev). | `app.py`, templates | Changing a JS file invalidates caches automatically |

**New pages/components required by other phases:** `login.html` (S2), logs drawer (P6), run-history selector on reports (D4), settings fields (A4, C9, C10, S8, D2, S10 warning).

---

## Phase 8 — CLI `main.py` (M1–M8)

| ID | Solution idea | Done when |
|---|---|---|
| **M1** | ~~Refactor the `--all-jobs` branch.~~ **SUPERSEDED by Phase J (J5):** the entire job mode, including the dead variables, the `IE` alias and the private-method calls, is deleted. | Closed by Phase J; no `all_jobs`/`extractor_all`/`IE` left in `main.py` |
| **M2** | Remove duplicate `import sys`/`asyncio` inside `run_server`; the Windows loop code moves to `core/runtime.py` (A8). | Lint clean (ruff F811) |
| **M3** | Call `validate_crawl_url` (and normalise) in `crawl` mode (the only URL-taking mode after Phase J); `--allow-private` overrides (S3 setting); exit 2 with a clear message on invalid input. | `python main.py http://127.0.0.1` fails unless flagged |
| **M4** | Add `--host`, `--port` (S1), `--log-file`, `--checkpoint PATH`, `--config FILE` (optional TOML), `--user-agent` (C9), plus scope flags `--include`, `--exclude`, `--allow-subdomains` (C10). | `--help` lists them; each tested |
| **M5** | Exit codes: `0` success, `1` crawl produced 0 pages, `2` bad arguments/URL, `3` partial (stop reason `time_budget`/`page_limit` with failures > threshold) – documented. `130` on Ctrl+C after saving the checkpoint. | Exit-code tests via `subprocess` |
| **M6** | **Decision:** adopt `rich` (progress bar, summary table, `RichHandler` for logging, auto-fallback to plain text when not a TTY or `--no-color`). If rejected, remove `rich` from dependencies (R2). | Output unchanged when piped |
| **M7** | Extract `ReportPublisher.publish(report, base_dir, formats)` in `services/report_publisher.py` (atomic tmp → replace, summary.json, history layout from D4); both server runner and CLI call it. | One implementation; CLI output lands in `output/<domain>/<run>/…` |
| **M8** | Per-domain CLI checkpoint (D6), `--resume` loads it, `--fresh` deletes it first; clear message when no checkpoint exists. | Resume works per domain; root has no state file |

---

## Phase 9 — Testing, Lint, CI (T1–T6) — continuous

- **T1:** done in Phase 0.3.
- **T2 — new test modules** (use `respx` for httpx stages, a local `http.server`/FastAPI fixture "test site" for end-to-end crawls, and fake resolvers for SSRF):
  - `test_url_queue.py` (dedup, depth, priority, limits, restore/snapshot)
  - `test_checkpoint.py` (v1/v2 load, corrupt file, atomic save)
  - `test_orchestrator.py` (stop reasons, cancellation, resume, rate limiting, scope rules)
  - `test_pipeline.py` (fallback order, stage memory C1, status short-circuit C2, cancel)
  - `test_stages_*.py` (one per stage, mocked)
  - `test_extractors.py` (content/contact/meta; fixtures of saved HTML — no job fixtures after Phase J)
  - `test_cli.py`, `test_job_removal_guard.py` (Phase J, J9)
  - `test_exporters.py` (markdown/json golden files)
  - `test_robots_sitemap.py` (C9 policy matrix, nested sitemaps, gzip)
  - `test_ssrf.py` (S3/S5), `test_auth.py` (S2), `test_security_headers.py` (S7)
  - `test_storage_corruption.py` (D5), `test_task_throttle.py` (D1), `test_db_migration.py` (D3)
  - `test_report_history.py` (D4), `test_sse.py`/`test_logs.py` (P2/P6)
  - e2e (`-m e2e`): crawl through UI, axe a11y (F9), XSS (extend existing)
- **T3:** `pytest-cov` with `--cov=backend --cov-fail-under=70` raised 5 points per phase to a final target of 80%. Exclude browser-only stage glue via `# pragma: no cover` sparingly.
- **T5:** `.github/workflows/ci.yml`: matrix Python 3.11/3.12/3.13 × ubuntu/windows; jobs: `lint` (ruff check + ruff format --check), `types` (mypy on `backend/core`, `services`, `api`; gradual), `test` (unit with coverage), `e2e` (Playwright, nightly or on label), `audit` (`pip-audit`), `build` (Docker, H5).
- **T6:** `pyproject.toml` `[tool.ruff]` (line-length 100; rules E,F,I,B,UP,S,ASYNC,SIM), `[tool.mypy]`, `.pre-commit-config.yaml` (ruff, ruff-format, trailing whitespace, end-of-file, check-yaml, `detect-secrets`).

**Done when:** CI is green on a fresh clone; coverage gate enforced; pre-commit installed instructions are in CONTRIBUTING.

---

## Phase 10 — Docs & Deployment (H1–H6)

| ID | Solution idea | Done when |
|---|---|---|
| **H1** | After S1/S2 land, rewrite the README "Security and deployment notes": default loopback, auth, how to expose safely (reverse proxy + TLS), SSRF model, Jina data flow (S10). | README matches code behaviour |
| **H2** | Script `scripts/check_docs.py` (run in CI) that verifies every path listed in the README "Repository structure" exists and that each documented API route exists in OpenAPI. Fix any broken entries now (confirm that `docs/plans/implementation_plan.md`, `execution_plan.md` and the three reports exist; update the tree for new layout of Phase 3/7). | CI fails on README drift |
| **H3** | Done in Phase 0.2. | — |
| **H4** | Add `LICENSE` (ask the owner: MIT/Apache-2.0/proprietary — **decision needed**), `CONTRIBUTING.md` (setup, tests, pre-commit, commit style), `CHANGELOG.md` (Keep-a-Changelog; start at current version), `.env.example` listing `CRAWLMASTER_TOKEN`, `CRAWLMASTER_SECRET_KEY`, `JINA_API_KEY`, `CRAWLMASTER_RELOAD`, `CRAWLMASTER_CORS_ORIGINS`, `CRAWLMASTER_STORAGE`, `MAX_ACTIVE_CRAWLS`. | Files present and linked from README |
| **H5** | `Dockerfile` (multi-stage; base `mcr.microsoft.com/playwright/python` matching the Playwright version; non-root user; `HEALTHCHECK` → `/healthz`; volume `/app/data`, `/app/output`), `docker-compose.yml` (service, volumes, env file, `shm_size: 1gb` for Chromium), `.dockerignore` (venv, data, output, .git). | `docker compose up` serves the dashboard on loopback |
| **H6** | Done in Phase 0.2. | — |

---

## Phase 11 — Additional Recommendations (Report §5)

| Item | Solution idea | Depends on |
|---|---|---|
| **Observability** | `structlog` or `logging` JSON formatter; `contextvars` `task_id`, `domain`, `stage` injected in every record by a `logging.Filter`; `LOG_FORMAT=json|text`; rotating file handler (`--log-file`, M4). | P6, M4 |
| **Politeness** | Configurable UA with contact URL (C9), global per-domain throttle (C4), respect `Retry-After` (C3), optional `max requests/host/min` guard. | C3, C4, C9 |
| **Export formats** | `exporters/csv_export.py` (pages, contacts) and `xlsx_export.py` (`openpyxl`, optional extra), `sitemap_export.py` (valid `sitemap.xml` of crawled 200 pages, split at 50k URLs). Add to `/download?format=csv\|xlsx\|sitemap` and the Reports UI. | D4 |
| **Crawl diffing** | `services/diff.py`: compare two runs by `content_hash` (C6) and normalised URL → new / removed / changed (title, meta description, canonical, word count, status). `GET /api/reports/{domain}/diff?from=<run>&to=<run>` and a Reports UI tab. | D4, C6 |
| **Plugin hooks** | `extraction/registry.py` with `@register_extractor(name)` and entry-point group `crawlmaster.extractors`; interface `Extractor.applies(page) -> bool`, `.extract(page) -> dict`; results stored in `page.extras[name]`. **No built-in plugins ship** (the IT job extractor is deleted in Phase J, not ported). Include one small optional example plugin, `schema_org`, that lifts JSON-LD types (e.g. `JobPosting`, `Product`) from `structured_data` into `page.extras`, as a template for users who want domain-specific extraction (see J13). | A3, J (J13) |

---

## 12. Execution Order (suggested sprints)

| Sprint | Contents |
|---|---|
| 1 | Phase 0 (R1–R6, A9, T1, T4, H3, H6), **Phase J (J1–J14, ≈1 day, merge first)**, Phase 2 (D1, D5, D7, D6) |
| 2 | Phase 1: S1, S2, S4, S5, S6, S9, S10 |
| 3 | Phase 1: S3, S7, S8 (+ tests T2 for SSRF/auth) |
| 4 | Phase 3: A5, A3, A4, A6, A9 done, then A1, A7 |
| 5 | Phase 3: A2, A8, A10; Phase 4: C1–C5 |
| 6 | Phase 4: C6–C10 (C11 closed by Phase J); Phase 8 (M2–M8; M1 closed by Phase J) |
| 7 | Phase 5: D3, D2, D4 |
| 8 | Phase 6 (P1–P6) |
| 9 | Phase 7 (F1–F10) |
| 10 | Phase 9 completion (coverage/CI gates), Phase 10, Phase 11 |

## 12.1 Risks & Mitigations

| Risk | Mitigation |
|---|---|
| Refactor (A1/A2/A7) breaks scheduler/cancellation races | Pure-refactor commits; keep existing tests unchanged and green; add race tests before moving code |
| SSRF connect-by-IP breaks TLS/SNI or HTTP/2 | Preserve `Host` and SNI via transport `extensions={"sni_hostname": host}`; integration test against a real HTTPS site in `-m network` |
| Browser stages can't be fully SSRF-protected | Pre-validate + Playwright route filter + "strict mode" that disables them; document residual risk |
| SQLite migration loses data | Idempotent importer, keep `*.migrated` copies, JSON fallback switch for one release, backup before migrate |
| CSP breaks the UI | Report-Only first; F6 removes inline styles before enforcement |
| Dependency lock conflicts (crawl4ai vs playwright pins) | Resolve in R3/R4 first; separate dev pins if needed |
| Robots fail-closed surprises users | Setting + README note (C9) |
| Auth locks out the owner | Token printed once at first start; recovery documented (`CRAWLMASTER_TOKEN` env) |
| A hidden user/script still calls `--mode jobs` | J1 consumer search, helpful error message (J5b), CHANGELOG + permanent tag `pre-job-removal` (J12, J14) |
| Removing job code breaks shared code by accident | Only 3 symbols are removed (`ITJobExtractor`, `JobListing`, `it_*` config); `PageData`/`WebsiteReport`/`PipelineConfig` stage fields untouched; baseline tests + J10 smoke crawl + J9 guard tests; old checkpoints loaded in a test |
| Removing `--disable-browser/--disable-jina/--jina-key` removes the only CLI way to toggle stages | Option A in J5 keeps and generalises them to crawl mode |
| Documentation drifts after removal | J8 README edit + H2 docs-check script in CI |

## 12.2 Open Decisions (need owner input)

1. **License** (H4): MIT / Apache-2.0 / proprietary?
2. **Auth model** (S2): static token only, or full multi-user with roles?
3. **`rich` and `jinja2`** (R2/M6/F6): adopt (recommended) or remove?
4. **Process model** (A2): crawls on the main loop (recommended) or bounded worker pool?
5. **Report history retention** (D4): default of 10 runs per domain OK?
6. **Jina default** (S10): off by default OK (behaviour change for existing users)?
7. **API versioning** (P3): is a one-release `/api` alias window acceptable?
8. **CLI stage flags** (J5): keep `--disable-browser`, `--disable-jina`, `--jina-key` as crawl-mode options (Option A, recommended) or delete them (Option B)?
9. **`print_report`** (J6): delete, or reuse for `--verbose` failure diagnostics?
10. **Versioning/rollback** (J12, J14): version bump size for the breaking removal, and is a permanent `pre-job-removal` tag sufficient (vs. a long-lived archive branch)?
11. **JobPosting recipe** (J13): document the JSON-LD `structured_data` recipe in the README, or drop job-related content entirely?

---

## 13. Traceability Matrix (every report item → plan location)

| Report ID | Plan section | | Report ID | Plan section |
|---|---|---|---|---|
| S1 | Phase 1 – S1 | | C1 | Phase 4 – C1 |
| S2 | Phase 1 – S2 | | C2 | Phase 4 – C2 |
| S3 | Phase 1 – S3 | | C3 | Phase 4 – C3 |
| S4 | Phase 1 – S4 | | C4 | Phase 4 – C4 |
| S5 | Phase 1 – S5 | | C5 | Phase 4 – C5 |
| S6 | Phase 1 – S6 | | C6 | Phase 4 – C6 |
| S7 | Phase 1 – S7 | | C7 | Phase 4 – C7 |
| S8 | Phase 1 – S8 | | C8 | Phase 4 – C8 |
| S9 | Phase 1 – S9 | | C9 | Phase 4 – C9 |
| S10 | Phase 1 – S10 | | C10 | Phase 4 – C10 |
| A1 | Phase 3 – A1 | | C11 | Phase 4 – C11 (superseded by Phase J – J2, J5) |
| A2 | Phase 3 – A2 | | D1 | Phase 2 – D1 |
| A3 | Phase 3 – A3 | | D2 | Phase 2 – D2, Phase 5 – D2 |
| A4 | Phase 3 – A4 | | D3 | Phase 5 – D3 |
| A5 | Phase 3 – A5 | | D4 | Phase 5 – D4 |
| A6 | Phase 3 – A6 | | D5 | Phase 2 – D5 |
| A7 | Phase 3 – A7 | | D6 | Phase 2 – D6, Phase 8 – M8 |
| A8 | Phase 3 – A8 | | D7 | Phase 2 – D7 |
| A9 | Phase 0.2 – A9 | | P1–P6 | Phase 6 |
| A10 | Phase 3 – A10 | | F1–F10 | Phase 7 |
| M1–M8 | Phase 8 (M1 superseded by Phase J – J5) | | R1–R6 | Phase 0.1 |
| T1 | Phase 0.3, Phase 9 | | T2, T3, T5, T6 | Phase 9 |
| T4 | Phase 0.2 | | H1, H2, H4, H5 | Phase 10 |
| H3, H6 | Phase 0.2 | | Report §3 (P0/P1/P2 list) | §0 overview + §12 sprints |
| Report §4 (target structure) | Phase 3 – A1 | | Report §5 (extras) | Phase 11 |
| **New scope: remove IT job crawler** | **Phase J (J1–J14)** | | Plugin hooks (§5) | Phase 11, reformed per J.4 |

### Report §3 priority list → plan mapping
| §3 item | Plan |
|---|---|
| 1 Auth + loopback | S1, S2 |
| 2 Full SSRF | S3, S4, S5 |
| 3 Concurrency limit + rate limit | S8 |
| 4 Fix requirements | R1–R6 |
| 5 Secrets via env | S6 |
| 6 Throttle writes, corruption backup | D1, D5 |
| 7 Split server.py | A1 |
| 8 Single config | A3, A5 |
| 9 Stage memory/short-circuit/backoff | C1–C3 |
| 10 SQLite + retention | D2, D3 |
| 11 SSE + task logs | P2, P6, F1 |
| 12 Frontend errors/polling/advanced | F2–F4 |
| 13 Report history | D4 |
| 14 Tests/coverage/CI | Phase 9 |
| 15 Scope controls | C10 |
| 16 Stream to disk, ETag | C7, C6 |
| 17 Docker, health/metrics | H5, P5 |
| 18 Shared layout, a11y, status map | F6, F7, F9 |
| 19 CLI cleanup | J5 (replaces M1), M2–M6 |
| New: remove IT job crawler | Phase J (J1–J14) |

## 14. Plan-level Definition of Done
- All 80 report findings closed or explicitly deferred with a reason in `CHANGELOG.md`.
- CI green (lint, types, tests ≥ 80% coverage, e2e, audit).
- Fresh install via Docker or `pip install -e .[dev]` works from the README alone.
- Security checklist passes: auth on, loopback default, SSRF tests, CSP enforced, no secrets in `data/`.
- README, `.env.example`, and OpenAPI reflect actual behaviour (H2 check in CI).
- IT job crawler fully removed (Phase J DoD): J10 grep empty, guard tests present, rollback tag `pre-job-removal` exists.
