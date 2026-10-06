# IT Job Crawler Removal — Reusable-Code Audit

This audit is performed before Phase J deletes the legacy IT-job crawler.

| Candidate | Disposition | Reason |
|---|---|---|
| BeautifulSoup HTML parsing in `job_extractor.py` | Delete | The active universal content extractors already parse page HTML; the selectors and field mapping are specific to job cards. |
| `urljoin` link resolution | Already covered | Universal discovery and link extraction already normalize relative links. |
| Job-title and IT-keyword heuristics | Delete | These encode the removed IT-job feature and do not belong in the universal crawler. |
| Title-based job deduplication | Delete | The crawler deduplicates URLs/pages through its queue and discovery layer; job-title deduplication is domain-specific. |
| `CrawlPipeline.print_report` | Delete | Its only caller is the removed job CLI path. Stage attempts remain available through `CrawlResponse` and pipeline logging. |
| `PageData.structured_data` | Preserve unchanged | JSON-LD is already captured by the universal crawler and is the supported replacement for domain-specific job data. |
| `CrawlResponse`, `CrawlAttempt`, and `WebsiteReport` | Preserve unchanged | These are shared universal crawl/report models and are not job-specific. |

The rollback tag `pre-job-removal` is the archive for the deleted implementation. No
IT-specific extractor is copied into an active archive module or plugin.
