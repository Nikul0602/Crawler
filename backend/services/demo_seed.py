"""Idempotent sample data seeder for read-only demo mode."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

from backend.core.models import PageData, WebsiteReport
from backend.exporters.json_export import export_json
from backend.exporters.markdown_report import generate_markdown_report
from backend.services.storage import write_json_atomic

DEMO_DOMAIN = "demo.example.com"


def seed_demo_data(task_manager, output_dir: Path) -> bool:
    """Seed one sample report and completed task when stores are empty.

    Returns True when sample data was created, False when skipped.
    """
    existing_reports = [
        p for p in output_dir.iterdir()
        if p.is_dir() and not p.name.startswith("_")
    ] if output_dir.exists() else []
    if existing_reports or task_manager.get_all_tasks():
        return False

    finished = datetime.now(timezone.utc)
    started = finished - timedelta(seconds=18)
    report = WebsiteReport(
        domain=DEMO_DOMAIN,
        base_url=f"https://{DEMO_DOMAIN}",
        site_title="CrawlMaster Sample Site",
        platform="static-html",
        language="en",
        crawl_started=started.isoformat(),
        crawl_finished=finished.isoformat(),
        crawl_stopped_reason="queue_empty",
        total_urls_found=2,
        total_pages_crawled=2,
        failed_pages=0,
        total_words=118,
        total_images=1,
        all_emails=["hello@example.com"],
        all_phones=[],
        all_addresses=["Sample City, Example Country"],
        social_media={"github": "https://github.com/Nikul0602/Crawler"},
        navigation_links=[
            f"https://{DEMO_DOMAIN}/",
            f"https://{DEMO_DOMAIN}/docs",
        ],
        pages=[
            PageData(
                url=f"https://{DEMO_DOMAIN}/",
                page_title="Welcome — CrawlMaster Sample Site",
                crawled_at=started.isoformat(),
                depth=0,
                headings={"h1": ["CrawlMaster Sample Report"], "h2": ["Overview"]},
                paragraphs=[
                    "This pre-seeded sample report lets visitors explore CrawlMaster's dashboard, SEO extraction, contact aggregation, and exports in read-only demo mode."
                ],
                images=[{"src": f"https://{DEMO_DOMAIN}/hero.png", "alt": "Sample hero", "title": ""}],
                internal_links=[f"https://{DEMO_DOMAIN}/docs"],
                external_links=["https://github.com/Nikul0602/Crawler"],
                emails=["hello@example.com"],
                addresses=["Sample City, Example Country"],
                social_links={"github": "https://github.com/Nikul0602/Crawler"},
                meta_description="Sample homepage used in CrawlMaster read-only demo mode.",
                og_title="CrawlMaster Sample Site",
                canonical_url=f"https://{DEMO_DOMAIN}/",
                language="en",
                raw_text="CrawlMaster Sample Report Overview This pre-seeded sample report lets visitors explore CrawlMaster's dashboard, SEO extraction, contact aggregation, and exports in read-only demo mode.",
                word_count=62,
                fetch_stage="crawl4ai",
            ),
            PageData(
                url=f"https://{DEMO_DOMAIN}/docs",
                page_title="Architecture — CrawlMaster Sample Site",
                crawled_at=finished.isoformat(),
                depth=1,
                headings={"h1": ["Six-Stage Fallback Pipeline"], "h2": ["Security"]},
                paragraphs=[
                    "CrawlMaster falls back through Crawl4AI, Scrapling, Jina Reader, curl-cffi TLS, rotated profiles, and HTTPX while enforcing SSRF URL and redirect validation."
                ],
                internal_links=[f"https://{DEMO_DOMAIN}/"],
                meta_description="Pipeline overview for the CrawlMaster sample report.",
                canonical_url=f"https://{DEMO_DOMAIN}/docs",
                language="en",
                raw_text="Six-Stage Fallback Pipeline Security CrawlMaster falls back through Crawl4AI, Scrapling, Jina Reader, curl-cffi TLS, rotated profiles, and HTTPX while enforcing SSRF URL and redirect validation.",
                word_count=56,
                fetch_stage="httpx_plain",
            ),
        ],
    )

    report_dir = output_dir / DEMO_DOMAIN
    report_dir.mkdir(parents=True, exist_ok=True)
    export_json(report, str(report_dir))
    generate_markdown_report(report, str(report_dir))
    write_json_atomic(
        report_dir / "summary.json",
        {
            "domain": report.domain,
            "base_url": report.base_url,
            "site_title": report.site_title,
            "platform": report.platform,
            "language": report.language,
            "crawl_started": report.crawl_started,
            "crawl_finished": report.crawl_finished,
            "crawl_stopped_reason": report.crawl_stopped_reason,
            "total_urls_found": report.total_urls_found,
            "total_pages_crawled": report.total_pages_crawled,
            "failed_pages": report.failed_pages,
            "total_words": report.total_words,
            "total_images": report.total_images,
            "email_count": len(report.all_emails),
            "phone_count": len(report.all_phones),
        },
    )

    task_id = task_manager.create_task(
        url=report.base_url,
        request_config={"max_pages": 200, "max_depth": 5, "no_robots": False},
        target_domain=DEMO_DOMAIN,
    )
    task_manager.update_task(
        task_id,
        status="Completed",
        progress=100,
        pages_crawled=report.total_pages_crawled,
        total_pages=report.total_pages_crawled,
        started_at=started.isoformat(),
        completed_at=finished.isoformat(),
        duration="00:18",
        report_domain=DEMO_DOMAIN,
    )
    return True
